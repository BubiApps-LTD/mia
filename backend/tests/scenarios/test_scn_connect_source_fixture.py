# SPDX-License-Identifier: AGPL-3.0-only

"""scn_connect_source_fixture (J-02): a source connected end to end against its fixture server.

Each wave-1 connector adds its path here (P4). C-17 ECB exchange rates (P4.02) needs no credential, so its
journey has no card, test or discovery: the stream is pulled from the committed fixture (replayed through the
base client, ``fixture_origin: docs``), written to the lake, and the next warehouse build publishes
``core.fx_rates`` equal to the golden rows, documented in ``meta.datasets``/``meta.columns`` and readable
from any project scope (public reference data). A repeated pull writes no file and changes nothing
(T-02, V-08); a newer pull that corrects or withdraws a rate replaces the days of its window (V-02); a
window without a business day is an explicit empty pull.

C-01 RevenueCat REST path (P4.03): the card's permission test and discovery run against the fake API, the
discovered project is bound to an MIA project, and the nightly scan is replayed from the committed fixture
into the lake. The build publishes ``core.customers``, ``core.subscriptions``, ``core.customer_attributes``,
``core.products`` and the RevenueCat claims of ``link.attribution_claims`` with the bound ``project_id``,
documented in the catalog, contact details hashed for agents and invisible from another project. An
unchanged scan writes no file; a newer scan replaces the project's state; an empty scan empties it.
"""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb

from mia.connectors.base import make_client
from mia.connectors.base.recorder import ReplayTransport, load_fixture
from mia.connectors.ecb_fx import EcbFxConnector
from mia.connectors.ecb_fx.fake import DOCS_SAMPLE, FakeEcbApi
from mia.connectors.revenuecat import RevenueCatConnector
from mia.connectors.revenuecat.fake import FakeRevenueCatApi, docs_sample
from mia.lake.writer import LakeWriter
from mia.mcp.sandbox.compiler import Relations, Scope, compile_query
from mia.mcp.sandbox.exposure import Exposure, Policy
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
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


# --- C-01 RevenueCat REST path (P4.03) ------------------------------------------------------------------

RC_FIXTURE = FIXTURES / "connectors" / "revenuecat" / "proj1ab2c3d4.json"
RC_GOLDEN = FIXTURES / "golden" / "revenuecat" / "raw_scan.json"
RC_PROJECT = "proj1ab2c3d4"
RC_KEY = {"secret_key": "sk_test_abcdefgh12345678"}
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
RC_SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(
        Connection("conn-rc", "revenuecat", "project", "prj-weather", "RevenueCat", "active", None),
    ),
    bindings=(Binding("prj-weather", "conn-rc", "revenuecat", "rc_project", RC_PROJECT, "auto"),),
)
RC_TABLES = (
    "core.customers",
    "core.subscriptions",
    "core.customer_attributes",
    "core.products",
    "link.attribution_claims",
)


def rc_build(data_dir: Path) -> dict[str, int]:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), RC_SNAPSHOT
    )
    with duckdb.connect(str(target), read_only=True) as conn:
        counts = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchall() for t in RC_TABLES}  # noqa: S608
    return {t: rows[0][0] for t, rows in counts.items()}


async def test_scn_connect_source_fixture_revenuecat(data_dir: Path) -> None:
    # the source card: permission test and discovery against the fake API
    card = RevenueCatConnector(transport=FakeRevenueCatApi())
    assert "MagicWeather" in (await card.test_connection(RC_KEY)).message
    [part] = await card.discover(RC_KEY)
    assert (part.selector_type, part.selector_value) == ("rc_project", RC_PROJECT)

    # the nightly scan replayed from the fixture server → lake → core/link
    connector = RevenueCatConnector(RC_KEY)
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    replay = ReplayTransport(load_fixture(RC_FIXTURE))
    first = await connector.pull_to_lake(make_client(connector.egress_domains, replay), writer, RC_PROJECT)
    assert [(r.stream, r.status) for r in first] == [(s, "written") for s in (
        "customers", "subscriptions", "purchases", "customer_attributes", "products")]  # fmt: skip
    assert rc_build(data_dir) == {
        "core.customers": 3,
        "core.subscriptions": 2,
        "core.customer_attributes": 21,
        "core.products": 3,
        "link.attribution_claims": 2,
    }

    golden = json.loads(RC_GOLDEN.read_text(encoding="utf-8"))
    target = data_dir / "mia.duckdb"
    with duckdb.connect(str(target), read_only=True) as conn:
        assert conn.execute(
            "SELECT user_key, project_id FROM core.customers ORDER BY user_key"
        ).fetchall() == [(c["customer_id"], "prj-weather") for c in golden["customers"]]
        assert conn.execute(
            "SELECT subscription_id, status, CAST(total_revenue_usd_gross AS VARCHAR), "
            "current_period_ends_at "
            "FROM core.subscriptions ORDER BY subscription_id"
        ).fetchall() == [
            ("sub1ab2c3d4e5", "active", "9.990000000", datetime(2026, 2, 9, 8, tzinfo=UTC)),
            ("sub6f7g8h9i0j", "expired", "29.990000000", datetime(2026, 1, 4, 7, tzinfo=UTC)),
        ]
        assert conn.execute(
            "SELECT product_id, store_product_id, store, type, period FROM core.products ORDER BY product_id"
        ).fetchall() == [
            ("prod1a2b3c4d5e", "mw_premium_monthly", "app_store", "subscription", "P1M"),
            ("prod6f7g8h9i0j", "mw_premium_annual:base", "play_store", "subscription", "P1Y"),
            ("prodk1l2m3n4o5", "mw_lifetime", "app_store", "non_consumable", None),
        ]
        # contact details and device ids are only in personal_value (S-10)
        personal = conn.execute(
            "SELECT key, value IS NULL, personal_value IS NOT NULL FROM core.customer_attributes "
            "WHERE key IN ('$email', '$gpsAdId', '$displayName', '$mediaSource', 'onboarding_variant') "
            "ORDER BY user_key, key"
        ).fetchall()
        assert personal == [
            ("$email", True, True),
            ("$mediaSource", False, False),
            ("onboarding_variant", False, False),
            ("$gpsAdId", True, True),
            ("$mediaSource", False, False),
            ("$displayName", True, True),
        ]
        # the RevenueCat claims as reported, platform ids only where the source reports them (V-07)
        assert conn.execute(
            "SELECT claim_source, user_key, platform, campaign_id, adset_id, keyword_id, ad_id, "
            "media_source, "
            "campaign, claim_type, claimed_at, project_id FROM link.attribution_claims ORDER BY user_key"
        ).fetchall() == [
            ("revenuecat_attr", "rc-user-001", "apple_ads", "542370539", "542317095", "87675432", "542317136",
             "Apple Search Ads", "Brand US", "click", datetime(2026, 1, 2, 9, tzinfo=UTC), "prj-weather"),
            ("revenuecat_attr", "rc-user-002", None, None, None, None, None, "Facebook Ads", "tr_install_q4",
             None, datetime(2025, 11, 14, 9, tzinfo=UTC), "prj-weather"),
        ]  # fmt: skip
        documented = conn.execute(
            "SELECT dataset FROM meta.datasets WHERE dataset IN "
            "('core.customers', 'core.subscriptions', 'core.customer_attributes', 'core.products', "
            "'link.attribution_claims') ORDER BY dataset"
        ).fetchall()
        assert len(documented) == 5
        catalog = conn.execute(
            "SELECT dataset, column_name, pii_class, mcp_exposure FROM meta.columns"
        ).fetchall()
        exposure = Exposure.from_catalog(catalog)
        assert exposure.of("core.customer_attributes", "personal_value") == "hash"
        assert exposure.of("core.customer_attributes", "value") == "show"

        # project scope: the bound project sees its customers, another project none (U-09)
        rows = conn.execute(
            "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
            "FROM information_schema.columns WHERE table_schema IN ('core', 'link', 'raw', 'meta') "
            "GROUP BY ALL"
        ).fetchall()
        relations = Relations.from_columns(dict(rows), exposure)
        policy = Policy(hash_key="k" * 32)
        mine = compile_query(
            "SELECT key, personal_value FROM core.customer_attributes WHERE key = '$email'",
            Scope("prj-weather"),
            relations,
            policy,
        )
        [(key, hashed)] = conn.execute(mine.sql).fetchall()
        assert key == "$email"
        assert hashed is not None
        assert "@" not in hashed
        other = compile_query("SELECT count(*) FROM core.customers", Scope("prj-other"), relations, policy)
        assert conn.execute(other.sql).fetchall() == [(0,)]

    # the same scan again: no new file, the same rows (T-02, V-08)
    files = sorted((data_dir / "lake").rglob("*.parquet"))
    again = await connector.pull_to_lake(make_client(connector.egress_domains, replay), writer, RC_PROJECT)
    assert {r.status for r in again} == {"unchanged"}
    assert sorted((data_dir / "lake").rglob("*.parquet")) == files

    # a newer scan: one customer gone, a subscription expired → the project's state is the new scan (V-02)
    changed = docs_sample()
    changed[0].customers = changed[0].customers[:2]
    changed[0].subscriptions["rc-user-001"][0].update(status="expired", gives_access=False)
    await connector.pull_to_lake(
        make_client(connector.egress_domains, FakeRevenueCatApi(projects=changed)), writer, RC_PROJECT
    )
    counts = rc_build(data_dir)
    assert (counts["core.customers"], counts["core.customer_attributes"]) == (2, 20)
    with duckdb.connect(str(target), read_only=True) as conn:
        assert conn.execute(
            "SELECT status FROM core.subscriptions WHERE subscription_id = 'sub1ab2c3d4e5'"
        ).fetchall() == [("expired",)]

    # an empty scan (every customer deleted, catalog emptied) empties the project
    empty = docs_sample()
    empty[0].customers, empty[0].products = [], []
    records = await connector.pull_to_lake(
        make_client(connector.egress_domains, FakeRevenueCatApi(projects=empty)), writer, RC_PROJECT
    )
    # purchases were already empty after the previous scan (customer 3 gone): that pull is unchanged
    assert [r.status for r in records] == ["empty", "empty", "unchanged", "empty", "empty"]
    assert rc_build(data_dir) == dict.fromkeys(RC_TABLES, 0)
