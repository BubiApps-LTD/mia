# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.13: demo generator v1.

``mia demo`` writes 3 projects, 4 ad networks and 12 months of synthetic pulls into the raw lake through the
real lake writer, registers the project model and writes the seeded known-truths file. ``mia
rebuild-warehouse`` then takes the demo data lake → ``raw`` → ``core`` → catalog. This test plays the
external evaluator: it compares ``core`` with the known truths (MIA itself never computes them) and checks
that every deliberate trap of docs/connectors/testing.md is present. Rebuilds are equal, a repeated ``mia
demo`` writes nothing, and an incremental run equals a rebuild over the same demo pulls.
"""

import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia import cli
from mia.demo.generator import (
    PHANTOM_COUNTRY,
    SUPPRESSED_COUNTRY,
    TRUTHS_FILE,
    _months,
    build_world,
    register_projects,
    write_pulls,
)
from mia.demo.identity import AD_NETWORKS, PROJECT_NAMES, DemoApp, DemoIdentity, build_identity, project_slug
from mia.demo.truths import KnownTruths, loads_known_truths
from mia.demo.window import default_end, window_start
from mia.lake import LakeWriter
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from mia.warehouse import (
    WarehouseBuilder,
    attach_lake,
    catalog_dir,
    load_catalog,
    load_models,
    publish_projects,
    rebuild_warehouse,
)
from mia.warehouse.actions import publish_actions
from mia.warehouse.builder import ALL, Partitions
from mia.warehouse.graph import models_dir

CORE_TABLES = (
    "core.ad_campaigns",
    "core.ad_perf_campaign_country_daily",
    "core.ad_conversions_daily",
    "core.store_installs_daily",
    "core.revenue_events",
)


@dataclass
class Demo:
    folder: Path
    identity: DemoIdentity
    truths: KnownTruths
    db: duckdb.DuckDBPyConnection

    def rows(self, sql: str, params: list[Any] | None = None) -> list[tuple[Any, ...]]:
        return self.db.execute(sql, params).fetchall()


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Demo]:
    folder = tmp_path_factory.mktemp("demo-data")
    assert cli.main(["demo", "--data-dir", str(folder), "--end", "2026-09-30"]) == 0
    assert cli.main(["rebuild-warehouse", "--data-dir", str(folder)]) == 0
    identity = build_identity()
    truths = loads_known_truths((folder / TRUTHS_FILE).read_text(encoding="utf-8"), identity)
    db = duckdb.connect(str(folder / "mia.duckdb"), read_only=True)
    try:
        yield Demo(folder, identity, truths, db)
    finally:
        db.close()


def _app_by_store_ref(identity: DemoIdentity) -> dict[tuple[str, str], DemoApp]:
    """(store, store app key) -> app; the stores are named as the store and revenue tables name them."""
    out: dict[tuple[str, str], DemoApp] = {}
    for app in identity.apps:
        if app.platform == "ios":
            assert app.apple_adam_id is not None
            assert app.bundle_id is not None
            out[("app_store_connect", app.apple_adam_id)] = app
            out[("app_store", app.bundle_id)] = app
        else:
            assert app.play_package is not None
            out[("google_play", app.play_package)] = app
            out[("play_store", app.play_package)] = app
    return out


# --- shape and the end-to-end path --------------------------------------------------------------------------


def test_demo_flows_lake_to_core_to_catalog(demo: Demo) -> None:
    datasets = {r[0] for r in demo.rows("SELECT dataset FROM meta.datasets")}
    assert set(CORE_TABLES) <= datasets
    for table in CORE_TABLES:
        assert demo.rows(f"SELECT count(*) FROM {table}")[0][0] > 0, table  # noqa: S608
    documented = demo.rows(
        "SELECT count(*) FROM meta.columns WHERE dataset = 'core.ad_perf_campaign_country_daily'"
    )[0][0]
    assert documented == 15
    raw_views = {r[0] for r in demo.rows("SELECT view_name FROM duckdb_views() WHERE schema_name = 'raw'")}
    assert {f"{n}__campaign_country_daily" for n in AD_NETWORKS} <= raw_views
    assert {
        "app_store_connect__installs_daily",
        "google_play__installs_daily",
        "revenuecat__events",
    } <= raw_views


def test_three_projects_four_networks_twelve_months(demo: Demo) -> None:
    projects = {r[0] for r in demo.rows("SELECT project_id FROM core.projects")}
    assert projects == {p.project_id for p in demo.identity.projects}
    assert len(projects) == 3
    networks = {r[0] for r in demo.rows("SELECT DISTINCT platform FROM core.ad_perf_campaign_country_daily")}
    assert networks == set(AD_NETWORKS)
    first, last = demo.rows(
        "SELECT min(source_date), max(source_date) FROM core.ad_perf_campaign_country_daily"
    )[0]
    assert (first, last) == (date(2025, 10, 1), date(2026, 9, 30))
    months = demo.rows(
        "SELECT count(DISTINCT date_trunc('month', source_date)) FROM core.store_installs_daily"
    )
    assert months[0][0] == 12


def test_known_truths_are_seeded_not_computed(demo: Demo) -> None:
    text = (demo.folder / TRUTHS_FILE).read_text(encoding="utf-8")
    assert '"computed_by_mia": false' in text
    assert demo.truths.seed == demo.identity.seed
    assert demo.truths.spend
    assert demo.truths.installs
    assert demo.truths.cohort_revenue
    # the truths never enter the warehouse
    tables = {r[0] for r in demo.rows("SELECT table_name FROM duckdb_tables()")}
    assert not any("truth" in t for t in tables)


# --- consistency with the known truths ----------------------------------------------------------------------


def test_core_spend_equals_the_seeded_spend(demo: Demo) -> None:
    core = {
        (platform, campaign, day, country): (amount, currency, tz)
        for platform, campaign, day, country, amount, currency, tz in demo.rows(
            "SELECT platform, campaign_id, source_date, country, sum(spend), any_value(currency),"
            " any_value(source_tz) FROM core.ad_perf_campaign_country_daily GROUP BY ALL"
        )
    }
    truth = {
        (s.source, s.campaign_id, s.source_date, s.country): (s.amount, s.currency, s.source_tz)
        for s in demo.truths.spend
    }
    assert core == truth
    currencies = {s.currency for s in demo.truths.spend}
    zones = {s.source_tz for s in demo.truths.spend}
    assert currencies == {"USD", "EUR", "TRY"}
    assert len(zones) >= 4


def test_restatement_drops_rows_and_truncated_pull_is_never_published(demo: Demo) -> None:
    pulls = LakeWriter(demo.folder / "lake").pulls(stream="campaign_country_daily")
    revisions = Counter(p.source_revision for p in pulls)
    assert revisions["2"] == len(demo.identity.ad_accounts)
    phantom = demo.rows(
        f"SELECT count(*) FROM raw.meta_ads__campaign_country_daily WHERE country = '{PHANTOM_COUNTRY}'"  # noqa: S608
    )[0][0]
    assert phantom > 0
    in_core = demo.rows(
        f"SELECT count(*) FROM core.ad_perf_campaign_country_daily WHERE country = '{PHANTOM_COUNTRY}'"  # noqa: S608
    )
    assert in_core[0][0] == 0
    truncated = [p for p in pulls if not p.complete]
    assert len(truncated) == 1
    assert truncated[0].files  # kept in the lake ...
    assert (
        demo.rows(
            "SELECT count(*) FROM core.ad_perf_campaign_country_daily WHERE pull_id = $1",
            [truncated[0].pull_id],
        )[0][0]
        == 0
    )  # ... never published
    unchanged = [p for p in pulls if p.status == "unchanged"]
    assert len(unchanged) == 1
    assert unchanged[0].files == ()  # V-08: no file for unchanged content


def test_store_installs_match_truth_with_suppression_and_reinstalls(demo: Demo) -> None:
    apps = _app_by_store_ref(demo.identity)
    per_day: dict[tuple[str, date], int] = defaultdict(int)
    per_country: dict[tuple[str, date, str], int] = {}
    for store, ref, day, country, count in demo.rows(
        "SELECT source, store_app_ref, source_date, country, first_time_installs"
        " FROM core.store_installs_daily"
    ):
        per_day[(apps[(store, ref)].app_id, day)] += count
        per_country[(apps[(store, ref)].app_id, day, country)] = count
    truth_day: dict[tuple[str, date], int] = defaultdict(int)
    for t in demo.truths.installs:
        truth_day[(t.app_id, t.install_date)] += t.count
    assert {k: v for k, v in per_day.items() if v} == {k: v for k, v in truth_day.items() if v}
    # privacy suppression: some App Store countries are folded into ZZ, so per-country counts differ
    assert any(k[2] == SUPPRESSED_COUNTRY for k in per_country)
    differs = [
        t
        for t in demo.truths.installs
        if t.count and per_country.get((t.app_id, t.install_date, t.country)) != t.count
    ]
    assert differs
    platform = {a.app_id: a.platform for a in demo.identity.apps}
    assert {platform[t.app_id] for t in differs} == {"ios"}
    # reinstalls are reported next to first-time installs and never inside them
    reinstalls = demo.rows(
        "SELECT sum(redownloads), sum(install_events - first_time_installs) FROM core.store_installs_daily"
    )[0]
    assert reinstalls[0] > 0
    assert reinstalls[1] > 0


def test_network_claims_overlap_and_stay_below_true_installs(demo: Demo) -> None:
    by_key = demo.identity.apps_by_source_key()
    campaign_app = {
        (c.source, c.campaign_id): by_key[(c.source, c.promoted_key)].app_id
        for c in demo.identity.campaigns
        if c.promoted_key is not None
    }
    truth = {(t.app_id, t.install_date, t.country): t.count for t in demo.truths.installs}
    # P22.04: the S2 and S5 campaigns over-claim on purpose (view-through, modelled installs; demo-story §2)
    ads = demo.truths.stories["ads"]
    over = {
        (ads[k]["source"], ads[k]["campaign_id"]): (
            date.fromisoformat(ads[k]["from_date"]),
            date.fromisoformat(ads[k].get("to_date", ads["periods"]["s2"]["to_date"])),
        )
        for k in ("s2", "s5")
    }
    claimed: dict[tuple[str, date, str], int] = defaultdict(int)
    suppressed = 0
    over_claims = 0
    for platform, campaign, day, country, claim in demo.rows(
        "SELECT platform, campaign_id, source_date, country, installs_reported"
        " FROM core.ad_perf_campaign_country_daily"
    ):
        app = campaign_app.get((platform, campaign))
        if app is None:
            continue
        if claim is None:
            suppressed += 1
            assert platform == "apple_ads"
            continue
        span = over.get((platform, campaign))
        if span is not None and span[0] <= day <= span[1]:
            over_claims += claim > truth[(app, day, country)]
        else:
            # consistent: one claim never exceeds the real installs
            assert claim <= truth[(app, day, country)]
        claimed[(app, day, country)] += claim
    assert suppressed > 0
    assert over_claims > 0
    assert any(n > truth[k] for k, n in claimed.items())  # claims of several networks overlap
    products = demo.rows(
        "SELECT platform, measurement_product, sum(value_count) FROM core.ad_conversions_daily GROUP BY ALL"
    )
    by_product = {(p, m): n for p, m, n in products}
    assert by_product[("google_ads", "modeled")] >= by_product[("google_ads", "observed")] > 0
    assert by_product[("meta_ads", "aem")] >= by_product[("meta_ads", "skan")] > 0


def test_core_claims_and_paying_users_equal_the_seeded_truths(demo: Demo) -> None:
    """P11.11: the networks' claims per campaign-country-day and the paying users per project are seeded."""
    core = {
        (platform, campaign, day, country): claim
        for platform, campaign, day, country, claim in demo.rows(
            "SELECT platform, campaign_id, source_date, country, installs_reported"
            " FROM core.ad_perf_campaign_country_daily"
        )
    }
    truth = {
        (s.source, s.campaign_id, s.source_date, s.country): s.installs_claimed for s in demo.truths.spend
    }
    assert core == truth
    assert any(c is None for c in truth.values())
    users = {
        project: (int(n), int(matched))
        for project, n, matched in demo.rows(
            "SELECT r.project_id, count(DISTINCT r.user_key), count(DISTINCT c.user_key)"
            " FROM core.revenue_events AS r LEFT JOIN link.attribution_claims AS c ON c.user_key = r.user_key"
            " WHERE r.user_key IS NOT NULL GROUP BY ALL"
        )
    }
    seeded = {u.project_id: (u.users, u.users_with_attribution) for u in demo.truths.paying_users}
    assert users == seeded
    assert all(n > matched > 0 for n, matched in seeded.values())


def test_cohort_revenue_matches_truth_with_late_refunds(demo: Demo) -> None:
    apps = _app_by_store_ref(demo.identity)
    cohort: dict[tuple[date, str, int, str, str], Decimal] = defaultdict(Decimal)
    rows = demo.rows(
        "SELECT store, store_app_ref, timezone('UTC', first_seen_at), timezone('UTC', occurred_at),"
        " country, currency, price, event_type, user_key"
        " FROM core.revenue_events"
    )
    late_refunds = missing_ids = 0
    for store, ref, first_seen, occurred, country, currency, price, kind, user in rows:
        day = first_seen.date()
        cohort[(day, apps[(store, ref)].app_id, (occurred.date() - day).days, country, currency)] += price
        if kind == "refund":
            assert price < 0
            late_refunds += 1
        missing_ids += user is None
    truth = {
        (c.cohort_date, c.app_id, c.day_offset, c.country, c.currency): c.amount
        for c in demo.truths.cohort_revenue
    }
    assert dict(cohort) == truth
    assert late_refunds > 0
    assert missing_ids > 0
    assert any(c.amount < 0 for c in demo.truths.cohort_revenue)
    assert {c.currency for c in demo.truths.cohort_revenue} == {"USD", "EUR", "TRY", "BRL", "JPY"}
    # late refunds of monthly plans; the habit app's annual plan is refunded within days on purpose (P22.02,
    # story S4), so this trap is checked on the monthly products
    refund_gap = demo.rows(
        "SELECT min(r.occurred_at - p.first_seen_at) FROM core.revenue_events AS r"
        " JOIN core.revenue_events AS p USING (provider, account_id, product_id)"
        " WHERE r.event_type = 'refund' AND p.event_type = 'initial_purchase'"
        " AND r.product_id LIKE '%monthly%'"
        " AND p.first_seen_at = r.first_seen_at"
        " AND p.store_app_ref = r.store_app_ref AND p.store = r.store"
    )[0][0]
    assert refund_gap >= timedelta(days=30)


def test_project_ids_come_from_bindings_and_some_campaigns_stay_unassigned(demo: Demo) -> None:
    by_key = demo.identity.apps_by_source_key()
    for platform, campaign, ref, project in demo.rows(
        "SELECT platform, campaign_id, promoted_app_ref, project_id FROM core.ad_campaigns"
    ):
        if ref is None:
            assert project is None, campaign  # web traffic: unassigned
        else:
            assert project == by_key[(platform, ref)].project_id
    for table in ("core.store_installs_daily", "core.revenue_events"):
        assert demo.rows(f"SELECT count(*) FROM {table} WHERE project_id IS NULL")[0][0] == 0  # noqa: S608
    assert (
        demo.rows(
            "SELECT count(DISTINCT project_id) FROM core.ad_perf_campaign_country_daily"
            " WHERE project_id IS NOT NULL"
        )[0][0]
        == 3
    )


def test_demo_connections_have_readable_names(demo: Demo) -> None:
    # P13.32: the panel shows these names; never a raw source key or a project ID
    engine = open_state(state_path(demo.folder))
    try:
        connections = ProjectStore(engine).snapshot().connections
    finally:
        engine.dispose()
    names = {c.connection_id: c.display_name for c in connections}
    assert names["conn-app_store_connect"] == "Demo Studio · App Store Connect"
    assert names["conn-google_play"] == "Demo Studio · Google Play"
    assert names["conn-meta_ads"] == "Demo Studio · Meta Ads"
    assert names[f"conn-revenuecat-{project_slug(PROJECT_NAMES[1])}"] == f"RevenueCat · {PROJECT_NAMES[1]}"
    for c in connections:
        assert c.source not in c.display_name, c.display_name
        assert "prj-" not in c.display_name, c.display_name


# --- determinism, idempotency and rebuild equality ----------------------------------------------------------


def _differences(conn: duckdb.DuckDBPyConnection, other: Path, names: tuple[str, ...]) -> dict[str, int]:
    """Rows that differ between the tables of ``conn`` and the same tables of the warehouse file ``other``.

    Compared inside DuckDB (EXCEPT ALL both ways), so TIMESTAMPTZ values never round-trip through Python.
    """
    conn.execute(f"ATTACH '{other}' AS other (READ_ONLY)")
    try:
        out = {}
        for n in names:
            row = conn.execute(
                f"SELECT (SELECT count(*) FROM (FROM {n} EXCEPT ALL FROM other.{n}))"  # noqa: S608
                f" + (SELECT count(*) FROM (FROM other.{n} EXCEPT ALL FROM {n}))"
            ).fetchone()
            out[n] = row[0] if row else -1
        return out
    finally:
        conn.execute("DETACH other")


def test_world_is_deterministic_per_seed() -> None:
    a, b = build_world(months=2), build_world(months=2)
    assert [(p.pull_id, p.pulled_at, p.rows) for p in a.pulls] == [
        (p.pull_id, p.pulled_at, p.rows) for p in b.pulls
    ]
    assert a.truths == b.truths
    other = build_world(7, months=2)
    assert {p.pull_id for p in other.pulls}.isdisjoint({p.pull_id for p in a.pulls})


def test_repeated_demo_writes_nothing_and_rebuild_is_equal(demo: Demo, tmp_path: Path) -> None:
    lake = demo.folder / "lake"
    before = sorted(p.relative_to(lake) for p in lake.rglob("*") if p.is_file())
    assert cli.main(["demo", "--data-dir", str(demo.folder)]) == 0
    after = sorted(p.relative_to(lake) for p in lake.rglob("*") if p.is_file())
    assert before == after
    engine = open_state(state_path(demo.folder))
    try:
        snapshot = ProjectStore(engine).snapshot()
    finally:
        engine.dispose()
    graph = load_models(models_dir())
    again = rebuild_warehouse(lake, tmp_path / "again.duckdb", graph, load_catalog(catalog_dir()), snapshot)
    assert again.report.waiting == ()
    with duckdb.connect(str(again.path), read_only=True) as conn:
        assert _differences(conn, demo.folder / "mia.duckdb", graph.order) == dict.fromkeys(graph.order, 0)


def test_incremental_run_over_demo_pulls_equals_a_rebuild(tmp_path: Path) -> None:
    world = build_world(months=3)
    cut = len(world.pulls) // 2
    folder = tmp_path / "data"
    folder.mkdir()
    lake = folder / "lake"
    engine = open_state(state_path(folder))
    try:
        store = ProjectStore(engine)
        register_projects(store, world)
        snapshot = store.snapshot()
    finally:
        engine.dispose()
    graph = load_models(models_dir())
    write_pulls(lake, world.pulls[:cut])
    with duckdb.connect(str(tmp_path / "incremental.duckdb")) as conn:
        attach_lake(conn, lake)
        publish_projects(conn, snapshot)
        publish_actions(conn)  # P9.16: core.mia_actions, empty without applied actions
        WarehouseBuilder(graph).build(conn)
        written, _ = write_pulls(lake, world.pulls[cut:])
        changes: dict[str, Partitions] = {}
        later = {p.pull_id: p for p in world.pulls[cut:]}
        for record in written:
            view = f"raw.{record.source}__{record.stream}"
            days = {r["source_date"] for r in later[record.pull_id].rows if "source_date" in r}
            if not days:
                changes[view] = ALL
            elif changes.get(view) is not ALL:
                current = changes.get(view, set())
                assert isinstance(current, set)
                changes[view] = current | days
        attach_lake(conn, lake)
        report = WarehouseBuilder(graph).run(conn, changes)
        assert report.partitions  # partition-local models recomputed only the new days
    full = rebuild_warehouse(lake, tmp_path / "full.duckdb", graph, None, snapshot)
    with duckdb.connect(str(tmp_path / "incremental.duckdb"), read_only=True) as conn:
        assert _differences(conn, full.path, graph.order) == dict.fromkeys(graph.order, 0)


# --- P20.06: the window ends yesterday, `end` pins it -------------------------------------------------------


def test_window_ends_on_end_and_no_pull_lies_after_the_next_midnight() -> None:
    end = date(2026, 12, 20)
    world = build_world(end=end)
    assert (world.start, world.end) == (date(2025, 12, 21), end)
    days = {d for p in world.pulls for r in p.rows if isinstance(d := r.get("source_date"), date)}
    assert (min(days), max(days)) == (date(2025, 12, 21), end)
    ceiling = datetime(2026, 12, 21, tzinfo=UTC)
    assert max(p.pulled_at for p in world.pulls) == ceiling
    assert all(p.pulled_at <= ceiling for p in world.pulls)
    # the moved pulls keep the generator's order: a restatement and a re-pull still come after the first pull
    order = [(p.pulled_at, p.pull_id) for p in world.pulls]
    assert order == sorted(order)
    assert len(set(order)) == len(order)
    assert world.truths.window == (date(2025, 12, 21), end)
    again = build_world(end=end)
    assert [(p.pull_id, p.pulled_at, p.meta, p.rows) for p in world.pulls] == [
        (p.pull_id, p.pulled_at, p.meta, p.rows) for p in again.pulls
    ]


@pytest.mark.parametrize(
    ("end", "start", "last_month"),
    [
        (date(2026, 12, 20), date(2025, 12, 21), (date(2026, 12, 1), date(2026, 12, 20))),
        (date(2026, 3, 1), date(2025, 3, 2), (date(2026, 3, 1), date(2026, 3, 1))),  # one-day last month
        (date(2028, 2, 29), date(2027, 3, 1), (date(2028, 2, 1), date(2028, 2, 29))),  # leap day
        (date(2027, 1, 1), date(2026, 1, 2), (date(2027, 1, 1), date(2027, 1, 1))),  # year turn
        (date(2026, 3, 31), date(2025, 4, 1), (date(2026, 3, 1), date(2026, 3, 31))),  # clamped day of month
    ],
)
def test_window_boundaries(end: date, start: date, last_month: tuple[date, date]) -> None:
    assert window_start(end, 12) == start
    months = _months(start, end)
    assert months[0][0] == start
    assert months[-1] == last_month
    covered = sum((b - a).days + 1 for a, b in months)
    assert covered == (end - start).days + 1  # no gap, no overlap


@pytest.mark.parametrize(
    ("now", "end"),
    [
        (datetime(2026, 12, 21, 0, 0, 30, tzinfo=UTC), date(2026, 12, 20)),
        (datetime(2026, 12, 20, 23, 59, 59, tzinfo=UTC), date(2026, 12, 19)),
        # a local clock past midnight is still the previous UTC day
        (datetime(2026, 12, 21, 1, 30, tzinfo=timezone(timedelta(hours=3))), date(2026, 12, 19)),
    ],
)
def test_default_end_is_yesterday_in_utc(now: datetime, end: date) -> None:
    assert default_end(now) == end
    assert build_world(months=1, clock=lambda: now).end == end


# --- P22.02: budgets ----------------------------------------------------------------------------------------


def test_build_world_stays_within_its_budgets() -> None:
    """public-readiness-demo-brand-tasks.md#story-dates: <= 5 s, <= 450 pulls, <= 250,000 rows.

    Here the 5 s is the generator's own CPU time (process time): in the parallel K1/K2 lanes the wall clock
    measured other processes (P24 review r1: 5.86 s and 7.99 s wall for about 3.5 s of CPU). The spec's 5 s
    wall-clock limit is held by tests/perf/test_demo_generator_budget.py, which K2 runs alone (P24.77)."""
    started = time.process_time()
    world = build_world(end=date(2026, 9, 30))
    elapsed = time.process_time() - started
    assert elapsed <= 5.0, elapsed
    assert len(world.pulls) <= 450
    assert sum(len(p.rows) for p in world.pulls) <= 250_000
    assert world.truths.stories  # the reference window holds the story
