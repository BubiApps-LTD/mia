# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.15: versions of the remaining ``core`` facts.

Every ``core`` fact table (store, revenue, MMP, GA4, ad revenue, Apple Ads and Google asset facts, next to
the P7.05 ad facts) has a ``hist.<fact>_versions`` model with ``valid_from``/``valid_to``/``retracted_at``
and so a ``core_as_of.<fact>`` macro; entity snapshots, the RevenueCat customer state and reference data do
not. The versions replay the pulls under each table's declared rule:

- ``replace_scope`` with a source revision (App Store Analytics Reports instances): an instance processed
  later replaces its app day, a stale instance downloaded later never wins, a truncated pull never appears,
  an unchanged re-pull is its own version; intervals and ``retracted_at`` equal ``resolve``;
- ``replace_scope`` over the days a pull has rows for (Play vitals): a pull without rows for a day leaves that
  day's version open;
- ``keyed_upsert`` (RevenueCat export transactions): the revision with the newest ``updated_at`` wins its
  transaction, an older revision pulled later never does;
- cross-feed rules (RevenueCat webhook events): a webhook purchase leaves ``core`` when the export reports
  the transaction, so its version closes then and is retracted at that instant.

Every build of this module and of the connector tests runs the as-of oracle (``tests._versions_oracle``):
at every pull instant the versions valid then equal the ``core`` model run over the pulls made up to then.
"""

import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from mia.lake import LakeWriter, PullMeta
from mia.lake.replacement import INFINITY, resolve
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.asof import AS_OF_SCHEMA
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas
from tests._versions_oracle import check_versions, rebuild_checked

CREATED = datetime(2026, 1, 1, tzinfo=UTC)
APP, VENDOR, RC = "1234567890", "vendor-1", "proj1a2b3c"
SNAPSHOT = ProjectSnapshot(
    projects=(Project("prj-weather", "MagicWeather", (), None, None, CREATED),),
    connections=(
        Connection("conn-asc", "app_store_connect", "account", None, "App Store", "active", None),
        Connection("conn-rc", "revenuecat", "project", "prj-weather", "RevenueCat", "active", None),
    ),
    bindings=(
        Binding("prj-weather", "conn-asc", "app_store_connect", "store_app", APP, "manual"),
        Binding("prj-weather", "conn-rc", "revenuecat", "rc_project", RC, "manual"),
    ),
)
DAY = date(2026, 1, 5)

FACTS = frozenset(
    {
        # P7.05
        "ad_perf_campaign_country_daily",
        "ad_conversions_daily",
        # store
        "store_sales",
        "store_installs_daily",
        "store_engagement_daily",
        "store_vitals_daily",
        "store_reviews",
        # P14.20 Google Play console statistics and the store's own ratings
        "play_stats_daily",
        "store_ratings_daily",
        # revenue
        "revenue_events",
        "transactions",
        "paywall_events",
        "vendor_charts",
        # MMP
        "mmp_installs",
        "mmp_events",
        "mmp_aggregate_daily",
        "ad_apple_attribution_daily",
        # GA4
        "ga4_report_rows",
        "firebase_events",
        # ad revenue
        "ad_revenue_daily",
        "user_ad_revenue",
        # Apple Ads
        "asa_search_terms_daily",
        "asa_impression_share",
        "asa_search_term_popularity",
        # Google asset
        "google_asset_perf_daily",
    }
)
NOT_FACTS = {
    "ad_campaigns": "entity snapshot (hist.ad_entity_changes)",
    "ad_sets": "entity snapshot (hist.ad_entity_changes)",
    "asa_keywords": "entity snapshot (hist.ad_entity_changes)",
    "conversion_actions": "entity snapshot",
    "ad_change_events": "the platforms' own change history (hist.ad_entity_changes)",
    "customers": "RevenueCat REST state snapshot",
    "subscriptions": "RevenueCat REST state snapshot",
    "customer_attributes": "RevenueCat REST state snapshot",
    "products": "RevenueCat REST state snapshot",
    # P14.06 puts core.fx_rates in every generation; docs/data/hist-layer.md lists it as not versioned
    "fx_rates": "ECB reference data, the same rows for every project",
}


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 8, 6, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def write(
    writer: LakeWriter,
    source: str,
    stream: str,
    account: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    window: tuple[date, date] | None = None,
    revision: str | None = None,
    complete: bool = True,
) -> Any:
    s = declared_raw_schemas()[f"{source}__{stream}"]
    meta = PullMeta(
        source=source,
        stream=stream,
        account_id=account,
        window_start=window[0] if window else None,
        window_end=window[1] if window else None,
        source_revision=revision,
        complete=complete,
    )
    data = [{f.name: r.get(f.name) for f in s} for r in rows]
    batches = [pa.RecordBatch.from_pylist(data, schema=s)] if rows else []
    return writer.write_pull(meta, s, batches)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_checked(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


def _value(v: Any) -> Any:
    return INFINITY if isinstance(v, datetime) and v.replace(tzinfo=UTC) == INFINITY else v


def rows(conn: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
    cur = conn.execute(sql)
    names = [d[0] for d in cur.description]
    return [{n: _value(v) for n, v in zip(names, r, strict=True)} for r in cur.fetchall()]


def test_every_core_fact_has_versions_and_an_as_of_macro(tmp_path: Path) -> None:
    conn = build(tmp_path)
    core = {
        r[0]
        for r in conn.execute("SELECT table_name FROM duckdb_tables() WHERE schema_name = 'core'").fetchall()
    }
    versioned = {
        str(r[0]).removesuffix("_versions")
        for r in conn.execute(
            "SELECT table_name FROM duckdb_columns() WHERE schema_name = 'hist'"
            " AND column_name = 'valid_from' AND table_name LIKE '%\\_versions' ESCAPE '\\'"
        ).fetchall()
    }
    assert versioned == FACTS
    # every core table with a source pull is either a fact with versions or deliberately not one
    pulled = {t for t in core if "pull_id" in {r[0] for r in conn.execute(f"DESCRIBE core.{t}").fetchall()}}
    assert pulled - FACTS == set(NOT_FACTS)
    macros = {
        r[0]
        for r in conn.execute(
            "SELECT function_name FROM duckdb_functions() WHERE schema_name = ?", [AS_OF_SCHEMA]
        ).fetchall()
    }
    assert macros == FACTS
    for fact in FACTS:
        cols = rows(conn, f"DESCRIBE hist.{fact}_versions")
        names = [c["column_name"] for c in cols]
        assert {"valid_from", "valid_to", "retracted_at", "pull_id", "pulled_at"} <= set(names), fact


def line(number: int, counts: int, *, territory: str = "US") -> dict[str, Any]:
    return {
        "source_date": DAY,
        "source_tz": "America/Los_Angeles",
        "app_id": APP,
        "report_id": "r-1",
        "report_name": "App Store Discovery and Engagement Standard",
        "instance_id": f"i-{counts}",
        "granularity": "DAILY",
        "processing_date": DAY,
        "line_number": number,
        "privacy_note": "Apple applies privacy thresholds and noise.",
        "fields_json": (
            f'{{"Territory": "{territory}", "Event": "Impression", "Page Type": "Product page", '
            f'"Source Type": "App Store search", "Counts": "{counts}"}}'
        ),
    }


@dataclass(frozen=True)
class OraclePull:
    pull_id: str
    scope: Any
    source_revision: Any
    pulled_at: datetime
    complete: bool
    rows: tuple[tuple[Any, Any], ...]


def test_instances_follow_the_replacement_oracle(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    first = [line(1, 100), line(2, 40, territory="DE")]
    pulls = [
        ("2026-01-06", first, True),
        # processed later: line 1 restated, line 2 dropped
        ("2026-01-07", [line(1, 120)], True),
        # the first instance downloaded again later: never wins
        ("2026-01-06", first, True),
        # truncated: never published
        ("2026-01-09", [line(1, 999)], False),
        # an unchanged re-download of the newest instance: wins again with its own time (V-08)
        ("2026-01-07", [line(1, 120)], True),
    ]
    records = [
        write(writer, "app_store_connect", "analytics_engagement_daily", VENDOR, r, revision=rev, complete=c)
        for rev, r, c in pulls
    ]
    conn = build(tmp_path)
    versions = rows(
        conn, "SELECT * FROM hist.store_engagement_daily_versions ORDER BY pulled_at, line_number"
    )
    assert {v["pull_id"] for v in versions} == {r.pull_id for r in records if r.complete}

    oracle = resolve(
        "replace_scope",
        [
            OraclePull(
                rec.pull_id,
                (APP, DAY),
                rev,
                rec.pulled_at,
                complete,
                tuple((r["line_number"], r["fields_json"]) for r in data),
            )
            for (rev, data, complete), rec in zip(pulls, records, strict=True)
        ],
        None,
    )
    assert len(versions) == len(oracle.versions)
    got = {(v["pull_id"], v["line_number"], v["counts"]): v for v in versions}
    for e in oracle.versions:
        counts = 120 if '"120"' in e.value else 100 if '"100"' in e.value else 40
        v = got[(e.pull_id, e.key, counts)]
        assert (v["valid_from"], v["valid_to"]) == (e.valid_from, e.valid_to)
        assert v["retracted_at"] == oracle.retracted_at.get((e.scope, e.key, e.value))
        assert v["project_id"] == "prj-weather"
    # the dropped DE line: retracted when the later instance won, its stale copy shares that instant
    de = [v for v in versions if v["country"] == "DE"]
    assert len(de) == 2
    assert {v["retracted_at"] for v in de} == {records[1].pulled_at}
    assert next(v for v in de if v["pull_id"] == records[2].pull_id)["valid_from"] is None

    # the oracle itself catches a versions table that keeps a replaced version open
    conn.close()
    broken = tmp_path / "broken.duckdb"
    shutil.copy(tmp_path / "mia.duckdb", broken)
    with duckdb.connect(str(broken)) as w:
        w.execute(
            "UPDATE hist.store_engagement_daily_versions SET valid_to = 'infinity' WHERE valid_to IS NOT NULL"
        )
    with pytest.raises(AssertionError, match="store_engagement_daily"):
        check_versions(broken, ["store_engagement_daily"])

    # and one that loses a replaced version, seen only in the comparison at the instants it was current
    shutil.copy(tmp_path / "mia.duckdb", broken)
    with duckdb.connect(str(broken)) as w:
        w.execute("DELETE FROM hist.store_engagement_daily_versions WHERE valid_to <> 'infinity'")
    with pytest.raises(AssertionError, match=r"store_engagement_daily as of .*only in expected"):
        check_versions(broken, ["store_engagement_daily"])


def tx(updated: datetime, *, refunded: datetime | None = None, price: str = "9.99") -> dict[str, Any]:
    return {
        "source_date": DAY,
        "source_tz": "UTC",
        "store_transaction_id": "T1",
        "original_store_transaction_id": "T1",
        "rc_original_app_user_id": "u1",
        "product_identifier": "pro_monthly",
        "store": "app_store",
        "start_time": datetime(2026, 1, 5, 10, tzinfo=UTC),
        "refunded_at": refunded,
        "updated_at": updated,
        "is_auto_renewable": True,
        "is_trial_period": False,
        "is_trial_conversion": False,
        "is_sandbox": False,
        "renewal_number": 1,
        "purchased_currency": "USD",
        "price_in_purchased_currency": Decimal(price),
        "purchase_price_in_purchased_currency": Decimal("9.99"),
        "export_file": "transactions_2026-01-05.csv",
    }


def test_export_revisions_and_webhook_events_leave_core_when_replaced(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    hook = {
        "source_date": DAY,
        "source_tz": "UTC",
        "event_id": "evt-1",
        "event_type": "INITIAL_PURCHASE",
        "occurred_at": datetime(2026, 1, 5, 10, tzinfo=UTC),
        "app_user_id": "u1",
        "product_id": "pro_monthly",
        "store": "APP_STORE",
        "environment": "PRODUCTION",
        "period_type": "NORMAL",
        "transaction_id": "T1",
        "original_transaction_id": "T1",
        "currency": "USD",
        "price_in_purchased_currency": Decimal("9.99"),
    }
    t_hook = write(writer, "revenuecat", "webhook_events", RC, [hook])
    t1, t2 = datetime(2026, 1, 5, 11, tzinfo=UTC), datetime(2026, 1, 6, 11, tzinfo=UTC)
    newer = write(writer, "revenuecat", "transactions", RC, [tx(t2, refunded=t2, price="0")])
    older = write(writer, "revenuecat", "transactions", RC, [tx(t1)])  # an older revision pulled later
    conn = build(tmp_path)

    events = rows(conn, "SELECT * FROM hist.revenue_events_versions ORDER BY pulled_at, event_id")
    webhook = next(e for e in events if e["observation_source"] == "webhook")
    # the export reports the transaction from the first export pull on: the webhook purchase leaves core
    assert (webhook["valid_from"], webhook["valid_to"]) == (t_hook.pulled_at, newer.pulled_at)
    assert webhook["retracted_at"] == newer.pulled_at
    assert conn.execute(
        "SELECT count(*) FROM core.revenue_events WHERE observation_source = 'webhook'"
    ).fetchone() == (0,)

    txs = rows(conn, "SELECT * FROM hist.transactions_versions ORDER BY pulled_at")
    assert [(t["pull_id"], t["valid_from"], t["valid_to"]) for t in txs] == [
        (newer.pull_id, newer.pulled_at, INFINITY),
        (older.pull_id, None, None),  # the older updated_at never wins, whatever its pull time
    ]
    core = conn.execute("SELECT pull_id, refunded_at IS NOT NULL FROM core.transactions").fetchall()
    assert core == [(newer.pull_id, True)]


def vital(day: date, metric: str, value: str) -> dict[str, Any]:
    return {
        "source_date": day,
        "source_tz": "America/Los_Angeles",
        "package_name": "com.example.weather",
        "metric_set": "crashRateMetricSet",
        "aggregation_period": "DAILY",
        "dimensions_json": "{}",
        "metric": metric,
        "value": value,
    }


def test_vitals_days_are_replaced_only_by_pulls_with_rows_for_them(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    day2 = DAY + timedelta(days=1)
    first = write(writer, "google_play", "vitals_daily", "dev-1", [vital(DAY, "crashRate", "0.01")])
    later = write(writer, "google_play", "vitals_daily", "dev-1", [vital(day2, "crashRate", "0.02")])
    restated = write(
        writer, "google_play", "vitals_daily", "dev-1", [vital(DAY, "userPerceivedCrashRate", "0.005")]
    )
    conn = build(tmp_path)
    versions = rows(conn, "SELECT * FROM hist.store_vitals_daily_versions ORDER BY pulled_at")
    by_pull = {v["pull_id"]: v for v in versions}
    # a pull without rows for a day leaves that day's version open; the restatement replaces it in full
    assert (by_pull[first.pull_id]["valid_from"], by_pull[first.pull_id]["valid_to"]) == (
        first.pulled_at,
        restated.pulled_at,
    )
    assert by_pull[first.pull_id]["retracted_at"] == restated.pulled_at  # crashRate left the day
    assert by_pull[later.pull_id]["valid_to"] == INFINITY
    assert by_pull[restated.pull_id]["valid_to"] == INFINITY
