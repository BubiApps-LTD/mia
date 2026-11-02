# SPDX-License-Identifier: AGPL-3.0-only

"""scn_as_of_query (J-11, P7.06, ADR-0026): querying past state with ``sql_query(as_of=...)``.

An ad account's two days are pulled again and again over two weeks: a first report, a restatement that
changes the spend and drops a country and leaves the second day empty, a stale out-of-order download of the
first revision, a truncated pull (never published) and a later restatement. The warehouse is rebuilt from
the lake and published as a generation (``COPY FROM DATABASE`` carries the ``core_as_of`` macros); then,
over a real socket with panel-issued bearer tokens, the agent asks "what was that day's spend according to
the pull from N days ago":

- ``sql_query(as_of=t)`` on ``core.ad_perf_campaign_country_daily`` returns exactly what the replacement
  oracle (``mia.lake.replacement.resolve``) gives with the complete pulls made up to ``t``, at every pull
  instant and just before it; before the first pull it is empty; at the newest pull it equals plain
  ``core``; the stale download and the truncated pull never show;
- the answer stays in the project (U-09): a project-restricted token never sees the other project's
  campaign on the same account, at any instant;
- provenance comes first and names the instant (U-03);
- "when did it change" is answered from ``hist`` directly, also inside an ``as_of`` query;
- a ``core`` table without version history, the macros by name and a malformed instant are refused.
"""

import socket
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import CallToolResult

from mia.app import create_app
from mia.datadir import WAREHOUSE_FILE
from mia.lake import LakeWriter, PullMeta
from mia.lake.replacement import resolve
from mia.mcp.server import MCP_PATH
from mia.mcp.tokens import TokenStore
from mia.state import open_state, state_path
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.generations import publish_warehouse
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas, rebuild_warehouse

WEATHER, OTHER = "prj-weather", "prj-other"
ACCOUNT, CAMPAIGN, OTHER_CAMPAIGN = "1234567890", "2001", "3001"
DAY1, DAY2 = date(2026, 1, 5), date(2026, 1, 6)
TABLE = "core.ad_perf_campaign_country_daily"
SPEND = (
    f"SELECT campaign_id, source_date, country, spend FROM {TABLE} "  # noqa: S608 - fixed name
    "ORDER BY source_date, campaign_id, country"
)


class DailyClock:
    """One pull a day at 06:00 UTC, starting 2026-01-08."""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 7, 6, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(days=1)
        return self.now


def perf(campaign: str, day: date, country: str, spend: str) -> dict[str, Any]:
    return {
        "source_date": day,
        "source_tz": "America/New_York",
        "campaign_id": campaign,
        "country": country,
        "spend": Decimal(spend),
        "currency": "USD",
        "impressions": 1000,
        "clicks": 10,
        "installs_reported": 3,
    }


@dataclass(frozen=True)
class OraclePull:
    pull_id: str
    scope: Any
    source_revision: Any
    pulled_at: datetime
    complete: bool
    rows: tuple[tuple[Any, Any], ...]


PULLS: Sequence[tuple[str, bool, list[dict[str, Any]]]] = (
    # revision 1: both days, both projects' campaigns on the shared account
    ("r1", True, [perf(CAMPAIGN, DAY1, "US", "10"), perf(CAMPAIGN, DAY1, "DE", "5"),
                  perf(CAMPAIGN, DAY2, "US", "7"), perf(OTHER_CAMPAIGN, DAY1, "US", "50")]),
    # revision 2: day 1 restated, DE gone; day 2 empty (an empty scope)
    ("r2", True, [perf(CAMPAIGN, DAY1, "US", "12"), perf(OTHER_CAMPAIGN, DAY1, "US", "55")]),
    # a stale out-of-order download of revision 1: never wins
    ("r1", True, [perf(CAMPAIGN, DAY1, "US", "10"), perf(CAMPAIGN, DAY1, "DE", "5"),
                  perf(CAMPAIGN, DAY2, "US", "7"), perf(OTHER_CAMPAIGN, DAY1, "US", "50")]),
    # a truncated pull: never published
    ("r9", False, [perf(CAMPAIGN, DAY1, "US", "99")]),
    # revision 3: day 1 restated again, day 2 back
    ("r3", True, [perf(CAMPAIGN, DAY1, "US", "13"), perf(CAMPAIGN, DAY2, "US", "8"),
                  perf(OTHER_CAMPAIGN, DAY1, "US", "56")]),
)  # fmt: skip


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def site(data_dir: Path, master_key_file: Path) -> Iterator[dict[str, Any]]:
    engine = open_state(state_path(data_dir))
    try:
        store = ProjectStore(engine)
        store.create_project("MagicWeather", project_id=WEATHER)
        store.create_project("Other", project_id=OTHER)
        store.add_connection("conn-gads", source="google_ads", level="account", display_name="Google Ads")
        store.bind(WEATHER, "conn-gads", "campaign", CAMPAIGN)
        store.bind(OTHER, "conn-gads", "campaign", OTHER_CAMPAIGN)

        writer = LakeWriter(data_dir / "lake", clock=DailyClock())
        schema = declared_raw_schemas()["google_ads__campaign_country_daily"]
        records = []
        for revision, complete, rows in PULLS:
            meta = PullMeta(
                source="google_ads",
                stream="campaign_country_daily",
                account_id=ACCOUNT,
                window_start=DAY1,
                window_end=DAY2,
                source_revision=revision,
                complete=complete,
            )
            batch = pa.RecordBatch.from_pylist(
                [{f.name: r.get(f.name) for f in schema} for r in rows], schema=schema
            )
            records.append(writer.write_pull(meta, schema, [batch]))
        warehouse = data_dir / WAREHOUSE_FILE
        rebuild_warehouse(
            data_dir / "lake",
            warehouse,
            load_models(models_dir()),
            load_catalog(catalog_dir()),
            store.snapshot(),
        )
        publish_warehouse(warehouse, data_dir, GenerationStore(engine))
        tokens = TokenStore(engine)
        issued = {"all": tokens.create("all").token, "weather": tokens.create("w", projects=[WEATHER]).token}
    finally:
        engine.dispose()
    app = create_app(master_key_path=master_key_file, data_dir=data_dir)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive(), "uvicorn stopped during startup"
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    try:
        yield {"url": f"http://127.0.0.1:{port}{MCP_PATH}", "records": records, **issued}
    finally:
        server.should_exit = True
        thread.join(timeout=10)


async def calls(site: Mapping[str, Any], who: str, batch: list[dict[str, Any]]) -> list[CallToolResult]:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {site[who]}"})
    async with http, Client(streamable_http_client(site["url"], http_client=http)) as client:
        return [await client.call_tool("sql_query", args) for args in batch]


def text(result: CallToolResult) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


def ok(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, text(result)
    assert result.structured_content is not None
    return dict(result.structured_content)


def answer(result: CallToolResult) -> list[tuple[str, str, str, Decimal]]:
    page = ok(result)
    assert page["complete"]
    return [(str(c), str(d), str(k), Decimal(str(s))) for c, d, k, s in page["rows"]]


def oracle(
    records: Sequence[Any], as_of: datetime | None, campaigns: set[str]
) -> list[tuple[str, str, str, Decimal]]:
    pulls = []
    for (revision, complete, rows), record in zip(PULLS, records, strict=True):
        for day in (DAY1, DAY2):
            pulls.append(
                OraclePull(
                    f"{record.pull_id}|{day}",
                    day,
                    revision,
                    record.pulled_at,
                    complete,
                    tuple(
                        ((r["campaign_id"], r["country"]), r["spend"])
                        for r in rows
                        if r["source_date"] == day and r["campaign_id"] in campaigns
                    ),
                )
            )
    core = resolve("replace_scope", pulls, as_of).core
    out = [(key[0], str(day), key[1], Decimal(value)) for (day, key, value) in core]
    return sorted(out, key=lambda r: (r[1], r[0], r[2]))


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


async def test_scn_as_of_query(site: dict[str, Any]) -> None:
    records = site["records"]
    instants: list[datetime] = []
    for record in records:
        instants += [record.pulled_at - timedelta(microseconds=1), record.pulled_at]
    instants.append(records[-1].pulled_at + timedelta(days=15))
    project = {"project": WEATHER, "sql": SPEND}
    portfolio = {"project": "portfolio", "sql": SPEND}

    # project scope, restricted token, at every pull instant and just before it
    results = await calls(site, "weather", [project] + [{**project, "as_of": _iso(t)} for t in instants])
    now = answer(results[0])
    assert now == oracle(records, None, {CAMPAIGN})
    assert now == [(CAMPAIGN, str(DAY1), "US", Decimal("13")), (CAMPAIGN, str(DAY2), "US", Decimal("8"))]
    for moment, result in zip(instants, results[1:], strict=True):
        assert answer(result) == oracle(records, moment, {CAMPAIGN}), moment
    assert answer(results[1]) == []  # before the first pull
    assert answer(results[-1]) == now  # after the newest pull: core
    # "the spend of day 1 according to the pull from 15 days before the last one": revision 1
    assert (CAMPAIGN, str(DAY1), "DE", Decimal("5")) in answer(results[2])
    # the stale download (pull 3) and the truncated pull (pull 4) change nothing: still revision 2
    assert answer(results[6]) == answer(results[8]) == answer(results[4])
    assert all(r[3] != Decimal("99") for res in results for r in answer(res))
    # the other project's campaign never reaches this project, at any instant (U-09)
    assert all(r[0] == CAMPAIGN for res in results for r in answer(res))
    # provenance first, naming the instant (U-03)
    first = text(results[2])
    assert first.startswith(f"provenance: as of {_iso(instants[1])}, {TABLE} (")
    assert ok(results[2])["provenance"]["as_of"] == _iso(instants[1])
    assert ok(results[0])["provenance"]["as_of"] is None

    # the portfolio (token for all projects) sees both campaigns as they were
    both = await calls(
        site,
        "all",
        [{**portfolio, "as_of": _iso(records[0].pulled_at)}, {**portfolio, "as_of": "2026-01-09"}],
    )
    assert answer(both[0]) == oracle(records, records[0].pulled_at, {CAMPAIGN, OTHER_CAMPAIGN})
    # a bare date is its start in UTC: before the 06:00 pull of 2026-01-09, so still revision 1
    assert answer(both[1]) == answer(both[0])

    # "when did it change": hist is read as it is, also inside an as_of query
    history = (
        "SELECT source_revision, valid_from, valid_to FROM hist.ad_perf_campaign_country_daily_versions "  # noqa: S608 - fixed text
        f"WHERE source_date = DATE '{DAY1}' AND country = 'US' AND valid_from IS NOT NULL ORDER BY valid_from"
    )
    plain, inside = await calls(
        site,
        "weather",
        [{"project": WEATHER, "sql": history}, {"project": WEATHER, "sql": history, "as_of": "2026-01-09"}],
    )
    assert ok(plain)["rows"] == ok(inside)["rows"]
    assert [r[0] for r in ok(plain)["rows"]] == ["r1", "r2", "r3"]  # the stale r1 download never won

    # refusals
    refused = await calls(
        site,
        "weather",
        [
            {"project": WEATHER, "sql": "SELECT * FROM core.projects", "as_of": "2026-01-09"},
            {
                "project": WEATHER,
                "sql": "SELECT * FROM core_as_of.ad_perf_campaign_country_daily(TIMESTAMPTZ '2026-01-09')",
            },
            {"project": WEATHER, "sql": SPEND, "as_of": "last week"},
            {"project": WEATHER, "sql": SPEND, "as_of": "2026-01-09'; SELECT 1; --"},
        ],
    )
    assert all(r.is_error for r in refused)
    assert "no version history" in text(refused[0])
    assert "core_as_of" in text(refused[1]) or "rejected" in text(refused[1])
    assert "as_of" in text(refused[2])
    assert "as_of" in text(refused[3])
