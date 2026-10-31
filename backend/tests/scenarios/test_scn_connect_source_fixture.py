# SPDX-License-Identifier: AGPL-3.0-only

"""scn_connect_source_fixture (J-02): a source connected end to end against its fixture server.

Each wave-1 connector adds its path here (P4). C-17 ECB exchange rates (P4.02) needs no credential, so its
journey has no card, test or discovery: the stream is pulled from the committed fixture (replayed through the
base client, ``fixture_origin: docs``), written to the lake, and the next warehouse build publishes
``core.fx_rates`` equal to the golden rows, documented in ``meta.datasets``/``meta.columns`` and readable
from any project scope (public reference data). A repeated pull writes no file and changes nothing
(T-02, V-08); a newer pull that corrects or withdraws a rate replaces the days of its window (V-02); a
window without a business day is an explicit empty pull.
"""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb

from mia.connectors.base import make_client
from mia.connectors.base.recorder import ReplayTransport, load_fixture
from mia.connectors.ecb_fx import EcbFxConnector
from mia.connectors.ecb_fx.fake import DOCS_SAMPLE, FakeEcbApi
from mia.lake.writer import LakeWriter
from mia.mcp.sandbox.compiler import Relations, Scope, compile_query
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ECB_FIXTURE = FIXTURES / "connectors" / "ecb_fx" / "2026-01-01_2026-01-09.json"
GOLDEN = FIXTURES / "golden" / "ecb_fx" / "core_fx_rates.json"
WINDOW = (date(2026, 1, 1), date(2026, 1, 9))
RATE_SQL = (
    "SELECT CAST(source_date AS VARCHAR), source_tz, base, quote, CAST(rate AS VARCHAR) "
    "FROM core.fx_rates ORDER BY source_date, base, quote"
)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 10, 15, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def build(data_dir: Path) -> list[tuple[str, ...]]:
    target = data_dir / "mia.duckdb"
    result = rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir())
    )
    assert "raw.ecb_fx__daily_rates" in result.raw_views
    with duckdb.connect(str(target), read_only=True) as conn:
        return [tuple(r) for r in conn.execute(RATE_SQL).fetchall()]


async def test_scn_connect_source_fixture_ecb_fx(data_dir: Path) -> None:
    connector = EcbFxConnector()
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    replay = ReplayTransport(load_fixture(ECB_FIXTURE))

    # first pull from the fixture server → lake → core.fx_rates equal to the golden rows
    [first] = await connector.pull_to_lake(make_client(connector.egress_domains, replay), writer, *WINDOW)
    assert (first.status, first.rows, first.api_version) == ("written", 24, connector.API_VERSION)
    assert (first.window_start, first.window_end) == WINDOW
    golden = [
        (r["source_date"], r["source_tz"], r["base"], r["quote"], r["rate"])
        for r in json.loads(GOLDEN.read_text(encoding="utf-8"))
    ]
    assert build(data_dir) == golden

    target = data_dir / "mia.duckdb"
    with duckdb.connect(str(target), read_only=True) as conn:
        described = conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'core' AND table_name = 'fx_rates' AND column_name = 'rate'"
        ).fetchall()
        assert described == [("rate", "DECIMAL(38,9)")]  # V-04: exact, never a float
        assert conn.execute(
            "SELECT count(*) FROM meta.datasets WHERE dataset = 'core.fx_rates'"
        ).fetchone() == (1,)
        assert conn.execute(
            "SELECT count(*) FROM meta.columns WHERE dataset = 'core.fx_rates'"
        ).fetchone() == (7,)
        # public reference data: a project-scoped agent query reads it without a project filter
        rows = conn.execute(
            "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
            "FROM information_schema.columns WHERE table_schema IN ('core', 'link', 'raw', 'meta') "
            "GROUP BY ALL"
        ).fetchall()
        relations = Relations.from_columns(dict(rows))
        compiled = compile_query(
            "SELECT quote, rate FROM core.fx_rates WHERE source_date = DATE '2026-01-09' ORDER BY quote",
            Scope("any-project"),
            relations,
        )
        assert [q for q, _ in conn.execute(compiled.sql).fetchall()] == ["GBP", "JPY", "TRY", "USD"]

    # the same pull again: no new file, the same rows (T-02, V-08)
    files = sorted((data_dir / "lake").rglob("*.parquet"))
    [again] = await connector.pull_to_lake(make_client(connector.egress_domains, replay), writer, *WINDOW)
    assert (again.status, again.same_as) == ("unchanged", first.pull_id)
    assert sorted((data_dir / "lake").rglob("*.parquet")) == files
    assert build(data_dir) == golden

    # a newer pull of the last two days corrects one rate and withdraws another: it replaces those days only
    corrected = {d: dict(v) for d, v in DOCS_SAMPLE.items()}
    corrected[date(2026, 1, 9)]["USD"] = "1.1690"
    del corrected[date(2026, 1, 8)]["TRY"]
    api = FakeEcbApi(observations=corrected)
    [restated] = await connector.pull_to_lake(
        make_client(connector.egress_domains, api), writer, date(2026, 1, 8), date(2026, 1, 9)
    )
    assert restated.status == "written"
    expected = [r for r in golden if not (r[0] == "2026-01-08" and r[3] == "TRY")]
    expected = [(*r[:4], "1.169000000") if (r[0], r[3]) == ("2026-01-09", "USD") else r for r in expected]
    assert build(data_dir) == expected

    # a weekend window: an explicit empty pull that removes nothing outside it
    [weekend] = await connector.pull_to_lake(
        make_client(connector.egress_domains, api), writer, date(2026, 1, 10), date(2026, 1, 11)
    )
    assert (weekend.status, weekend.rows) == ("empty", 0)
    assert build(data_dir) == expected
