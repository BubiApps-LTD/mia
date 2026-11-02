# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.05: entity and configuration history in the ``hist`` layer.

- ``hist.ad_perf_campaign_country_daily_versions`` / ``hist.ad_conversions_daily_versions``: every row of
  every complete pull of an account day, the replacement rule not applied; ``valid_from``/``valid_to`` and
  ``retracted_at`` equal the replacement oracle (``mia.lake.replacement.resolve``) on data with a
  restatement that drops a row, a stale out-of-order download, an empty scope, an unchanged re-pull and a
  truncated pull; the versions with an open interval are exactly ``core``.
- ``hist.ad_entity_changes``: the platform's change events and snapshot diffs side by side; a change seen
  only through snapshots is an interval (``changed_after``, ``observed_at``] without actor or effective time;
  an unchanged snapshot (V-08) extends the old value's observation; the first observation is no change.
- ``hist.product_prices``, ``hist.offerings``, ``hist.paywall_config``, ``hist.app_builds`` (owner decision
  KR4): models over declared configuration streams no connector pulls yet; they build empty, and once a
  snapshot arrives a version per run of equal snapshots with ``valid_from``/``valid_to``.
"""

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
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.config_streams import PENDING_RAW_SCHEMAS
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

CREATED = datetime(2026, 1, 1, tzinfo=UTC)
ACCOUNT, CAMPAIGN = "1234567890", "2001"
META_ACCOUNT, META_CAMPAIGN, META_ADSET = "1001", "9001", "9101"
RC_PROJECT = "proj1a2b3c"
SNAPSHOT = ProjectSnapshot(
    projects=(Project("prj-weather", "MagicWeather", (), None, None, CREATED),),
    connections=(
        Connection("conn-gads", "google_ads", "account", None, "Google Ads", "active", None),
        Connection("conn-meta", "meta_ads", "account", None, "Meta Ads", "active", None),
        Connection("conn-rc", "revenuecat", "project", "prj-weather", "RevenueCat", "active", None),
    ),
    bindings=(
        Binding("prj-weather", "conn-gads", "google_ads", "campaign", CAMPAIGN, "manual"),
        Binding("prj-weather", "conn-meta", "meta_ads", "campaign", META_CAMPAIGN, "manual"),
        Binding("prj-weather", "conn-rc", "revenuecat", "rc_project", RC_PROJECT, "manual"),
    ),
)
DAY1, DAY2 = date(2026, 1, 5), date(2026, 1, 6)
CONFIG_TABLES = ("hist.product_prices", "hist.offerings", "hist.paywall_config", "hist.app_builds")


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 8, 6, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def schema(view: str) -> pa.Schema:
    return declared_raw_schemas()[view]


def filled(s: pa.Schema, row: Mapping[str, Any]) -> dict[str, Any]:
    return {f.name: row.get(f.name) for f in s}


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
    s = schema(f"{source}__{stream}")
    meta = PullMeta(
        source=source,
        stream=stream,
        account_id=account,
        window_start=window[0] if window else None,
        window_end=window[1] if window else None,
        source_revision=revision,
        complete=complete,
    )
    batches = [pa.RecordBatch.from_pylist([filled(s, r) for r in rows], schema=s)] if rows else []
    return writer.write_pull(meta, s, batches)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


def _value(v: Any) -> Any:
    # DuckDB returns 'infinity'::TIMESTAMPTZ as a naive datetime.max
    return INFINITY if isinstance(v, datetime) and v.replace(tzinfo=UTC) == INFINITY else v


def rows(conn: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
    cur = conn.execute(sql)
    names = [d[0] for d in cur.description]
    return [{n: _value(v) for n, v in zip(names, r, strict=True)} for r in cur.fetchall()]


# --- hist.<fact>_versions ----------------------------------------------------------------------------------


def perf(day: date, country: str, spend: str) -> dict[str, Any]:
    return {
        "source_date": day,
        "source_tz": "America/New_York",
        "campaign_id": CAMPAIGN,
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


def test_fact_versions_follow_the_replacement_oracle(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    window = (DAY1, DAY2)
    pulls = [
        # first pull: both days
        (window, "r1", [perf(DAY1, "US", "10"), perf(DAY1, "DE", "5"), perf(DAY2, "US", "7")], True),
        # restatement: day 1 loses DE, day 2 becomes empty
        (window, "r2", [perf(DAY1, "US", "12")], True),
        # a stale out-of-order download of revision 1: never wins
        (window, "r1", [perf(DAY1, "US", "10"), perf(DAY1, "DE", "5"), perf(DAY2, "US", "7")], True),
        # a truncated pull: never published
        (window, "r9", [perf(DAY1, "US", "99")], False),
        # an unchanged re-pull of revision 2 (V-08): wins again with its own time, rows from the holder
        (window, "r2", [perf(DAY1, "US", "12")], True),
    ]
    records = [
        write(writer, "google_ads", "campaign_country_daily", ACCOUNT, r, window=w, revision=rev, complete=c)
        for w, rev, r, c in pulls
    ]
    conn = build(tmp_path)

    versions = rows(
        conn,
        "SELECT * FROM hist.ad_perf_campaign_country_daily_versions ORDER BY pulled_at, source_date, country",
    )
    assert {v["pull_id"] for v in versions} == {r.pull_id for r in records if r.complete}
    assert all(v["pull_id"] != records[3].pull_id for v in versions)

    # the oracle: one scoped pull per (pull, account day), rows keyed by (campaign, country)
    oracle_pulls = []
    for (_, rev, data, complete), rec in zip(pulls, records, strict=True):
        for day in (DAY1, DAY2):
            oracle_pulls.append(
                OraclePull(
                    f"{rec.pull_id}|{day}",  # resolve keys rows by pull_id: one id per scope
                    day,
                    rev,
                    rec.pulled_at,
                    complete,
                    tuple(((CAMPAIGN, r["country"]), r["spend"]) for r in data if r["source_date"] == day),
                )
            )
    expected = resolve("replace_scope", oracle_pulls, None)
    got = {
        (v["source_date"], (v["campaign_id"], v["country"]), v["spend"], v["pull_id"]): v for v in versions
    }
    assert len(got) == len(versions) == len(expected.versions)
    for e in expected.versions:
        v = got[(e.scope, e.key, e.value, e.pull_id.split("|")[0])]
        assert v["valid_from"] == e.valid_from
        assert v["valid_to"] == (None if e.valid_to is None else e.valid_to)
        row = (e.scope, e.key, e.value)
        assert v["retracted_at"] == expected.retracted_at.get(row), (e, v)
        assert v["project_id"] == "prj-weather"
    de = [v for v in versions if v["country"] == "DE"]
    # DE was in core until the revision 2 pull; the stale copy of the same row shares that instant
    assert len(de) == 2
    assert {v["retracted_at"] for v in de} == {records[1].pulled_at}
    assert any(v["valid_to"] == INFINITY for v in versions)

    # the versions with an open interval are core
    columns = (
        "platform, account_id, campaign_id, source_date, source_tz, country, spend, currency, impressions, "
        "clicks, installs_reported, project_id, source_revision, pulled_at, pull_id"
    )
    core = conn.execute(
        f"SELECT {columns} FROM core.ad_perf_campaign_country_daily ORDER BY ALL"  # noqa: S608 - fixed text
    ).fetchall()
    open_versions = conn.execute(
        f"SELECT {columns} FROM hist.ad_perf_campaign_country_daily_versions"  # noqa: S608 - fixed text
        " WHERE valid_to = 'infinity' ORDER BY ALL"
    ).fetchall()
    assert core == open_versions
    assert [r[5] for r in core] == ["US"]
    assert core[0][6] == Decimal("12")


def test_conversion_versions_keep_every_pull(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    row = {
        "source_date": DAY1,
        "source_tz": "UTC",
        "campaign_id": CAMPAIGN,
        "measurement_product": "conversions",
        "action_type": "111",
        "action_name": "purchase",
        "value_count": Decimal("2"),
        "value_amount": Decimal("9.98"),
        "currency": "USD",
    }
    first = write(writer, "google_ads", "conversions_daily", ACCOUNT, [row], window=(DAY1, DAY1))
    second = write(
        writer,
        "google_ads",
        "conversions_daily",
        ACCOUNT,
        [{**row, "value_count": Decimal("3")}],
        window=(DAY1, DAY1),
    )
    conn = build(tmp_path)
    versions = rows(conn, "SELECT * FROM hist.ad_conversions_daily_versions ORDER BY pulled_at")
    assert [(v["pull_id"], v["value_count"]) for v in versions] == [
        (first.pull_id, Decimal("2")),
        (second.pull_id, Decimal("3")),
    ]
    assert versions[0]["valid_to"] == second.pulled_at
    assert versions[0]["retracted_at"] is None
    assert versions[1]["valid_from"] == second.pulled_at
    assert versions[1]["valid_to"] == INFINITY
    core = conn.execute("SELECT pull_id, value_count FROM core.ad_conversions_daily").fetchall()
    assert core == [(second.pull_id, Decimal("3"))]


# --- hist.ad_entity_changes --------------------------------------------------------------------------------


def adset(budget: str, status: str = "ACTIVE") -> dict[str, Any]:
    return {
        "adset_id": META_ADSET,
        "campaign_id": META_CAMPAIGN,
        "adset_name": "US broad",
        "status": status,
        "effective_status": status,
        "daily_budget": Decimal(budget),
        "currency": "USD",
        "source_tz": "UTC",
        "countries_json": '["US"]',
        "config_json": "{}",
    }


def test_entity_changes_union_change_events_and_snapshot_intervals(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    first = write(writer, "meta_ads", "adsets", META_ACCOUNT, [adset("50")])
    same = write(writer, "meta_ads", "adsets", META_ACCOUNT, [adset("50")])  # unchanged (V-08)
    changed = write(writer, "meta_ads", "adsets", META_ACCOUNT, [adset("75", "PAUSED")])
    activity = {
        "source_date": DAY1,
        "source_tz": "UTC",
        "activity_id": "act-hash-1",
        "event_time": "2026-01-05T14:30:00+0000",
        "effective_at": datetime(2026, 1, 5, 14, 30, tzinfo=UTC),
        "application_name": "Ads Manager",
        "actor_name": "Jane Doe",
        "object_type": "CAMPAIGN",
        "object_id": META_ADSET,
        "event_type": "update_ad_set_budget",
        "old_value": "5000",
        "new_value": "7500",
    }
    events = write(writer, "meta_ads", "activities", META_ACCOUNT, [activity], window=(DAY1, DAY1))
    assert same.same_as == first.pull_id
    conn = build(tmp_path)

    changes = rows(conn, "SELECT * FROM hist.ad_entity_changes ORDER BY evidence, field")
    diffs = [c for c in changes if c["evidence"] == "snapshot_diff"]
    assert [(c["field"], c["old_value"], c["new_value"]) for c in diffs] == [
        ("daily_budget", "50.000000000", "75.000000000"),
        ("effective_status", "ACTIVE", "PAUSED"),
        ("status", "ACTIVE", "PAUSED"),
    ]
    for c in diffs:
        # an interval: after the last snapshot with the old value (the unchanged re-pull), up to the first
        # snapshot with the new one; no platform time, no actor
        assert c["changed_after"] == same.pulled_at
        assert c["observed_at"] == changed.pulled_at
        assert c["effective_at"] is None
        assert c["actor"] is None
        assert c["actor_type"] is None
        assert (c["platform"], c["entity_type"], c["entity_id"]) == ("meta_ads", "adset", META_ADSET)
        assert c["campaign_id"] == META_CAMPAIGN
        assert c["project_id"] == "prj-weather"
        assert c["change_ref"] == changed.pull_id
    [event] = [c for c in changes if c["evidence"] == "change_event"]
    assert event["entity_id"] == META_ADSET
    assert event["entity_type"] == "adset"
    assert event["effective_at"] == activity["effective_at"]
    assert event["changed_after"] is None
    assert event["actor"] == "Jane Doe"
    assert event["actor_type"] == "ui"
    assert event["field"] == "update_ad_set_budget"
    assert event["observed_at"] == events.pulled_at
    assert event["project_id"] == "prj-weather"


def test_google_change_event_entity_id_is_the_resource_id(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    event = {
        "source_date": DAY1,
        "source_tz": "UTC",
        "change_event_id": "customers/1234567890/changeEvents/1~2~3",
        "change_date_time": "2026-01-05 09:00:00",
        "effective_at": datetime(2026, 1, 5, 9, tzinfo=UTC),
        "client_type": "GOOGLE_ADS_WEB_CLIENT",
        "user_email": "ops@example.com",
        "resource_type": "CAMPAIGN_BUDGET",
        "resource_name": "customers/1234567890/campaignBudgets/777",
        "operation": "UPDATE",
        "campaign_id": CAMPAIGN,
        "field": "amount_micros",
        "old_value": "50000000",
        "new_value": "75000000",
    }
    write(writer, "google_ads", "change_events", ACCOUNT, [event], window=(DAY1, DAY1))
    conn = build(tmp_path)
    [row] = rows(conn, "SELECT * FROM hist.ad_entity_changes")
    assert (row["entity_type"], row["entity_id"], row["entity_ref"]) == (
        "campaign_budget",
        "777",
        "customers/1234567890/campaignBudgets/777",
    )
    assert row["evidence"] == "change_event"
    assert row["actor_type"] == "ui"


# --- configuration history ---------------------------------------------------------------------------------


def test_configuration_tables_build_empty_over_declared_streams(tmp_path: Path) -> None:
    (tmp_path / "lake").mkdir()
    assert set(PENDING_RAW_SCHEMAS) <= set(declared_raw_schemas())
    conn = build(tmp_path)
    for table in CONFIG_TABLES:
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)  # noqa: S608 - fixed names
    documented = {r[0] for r in conn.execute("SELECT dataset FROM meta.datasets").fetchall()}
    assert set(CONFIG_TABLES) <= documented


def offering(position: int, lookup: str = "default") -> dict[str, Any]:
    return {
        "offering_id": "ofrng123",
        "offering_lookup_key": lookup,
        "offering_display_name": "Default",
        "is_current": True,
        "package_id": "pkge1",
        "package_lookup_key": "$rc_annual",
        "package_position": position,
        "product_id": "prod1",
        "metadata_json": "{}",
        "targeting_json": None,
    }


def test_offerings_version_per_run_of_equal_snapshots(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    v1 = write(writer, "revenuecat", "offerings", RC_PROJECT, [offering(1)])
    write(writer, "revenuecat", "offerings", RC_PROJECT, [offering(1)])  # unchanged: extends v1
    v2 = write(writer, "revenuecat", "offerings", RC_PROJECT, [offering(2)])
    gone = write(writer, "revenuecat", "offerings", RC_PROJECT, [])  # the offering was deleted
    conn = build(tmp_path)
    versions = rows(conn, "SELECT * FROM hist.offerings ORDER BY valid_from")
    assert [(v["package_position"], v["valid_from"], v["valid_to"]) for v in versions] == [
        (1, v1.pulled_at, v2.pulled_at),
        (2, v2.pulled_at, gone.pulled_at),
    ]
    assert {v["project_id"] for v in versions} == {"prj-weather"}
    assert [v["pull_id"] for v in versions] == [v1.pull_id, v2.pull_id]


@pytest.mark.parametrize(
    ("source", "stream", "row", "table"),
    [
        (
            "app_store_connect",
            "price_schedules",
            {
                "app_id": "1500000001",
                "product_id": "annual",
                "territory": "USA",
                "customer_price": Decimal("29.99"),
                "currency": "USD",
                "start_date": DAY1,
            },
            "hist.product_prices",
        ),
        (
            "google_play",
            "base_plan_prices",
            {
                "package_name": "com.example.app",
                "product_id": "pro",
                "base_plan_id": "annual",
                "region_code": "US",
                "price": Decimal("29.99"),
                "currency": "USD",
                "state": "ACTIVE",
            },
            "hist.product_prices",
        ),
        (
            "superwall",
            "paywall_configs",
            {"app_id": "app1", "placement_id": "onboarding", "paywall_id": "pw1", "config_json": "{}"},
            "hist.paywall_config",
        ),
        (
            "adapty",
            "paywall_configs",
            {"app_id": "app1", "placement_id": "onboarding", "paywall_id": "pw1", "paywall_revision": "3"},
            "hist.paywall_config",
        ),
        (
            "app_store_connect",
            "builds",
            {"app_id": "1500000001", "platform": "IOS", "version_string": "2.4.0", "build_number": "310"},
            "hist.app_builds",
        ),
        (
            "google_play",
            "releases",
            {
                "package_name": "com.example.app",
                "track": "production",
                "version_name": "2.4.0",
                "version_code": "310",
                "release_status": "completed",
            },
            "hist.app_builds",
        ),
    ],
)
def test_each_declared_configuration_stream_reaches_its_table(
    tmp_path: Path, source: str, stream: str, row: dict[str, Any], table: str
) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    first = write(writer, source, stream, "acct-1", [row])
    conn = build(tmp_path)
    [version] = rows(conn, f"SELECT * FROM {table}")  # noqa: S608 - fixed names
    assert version["valid_from"] == first.pulled_at
    assert version["valid_to"] == INFINITY
    assert version["pull_id"] == first.pull_id
    assert version["account_id"] == "acct-1"
