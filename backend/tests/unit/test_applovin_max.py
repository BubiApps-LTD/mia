# SPDX-License-Identifier: AGPL-3.0-only

"""C-13 AppLovin MAX (P5.05): declaration (45-day retention, V-06), Revenue Reporting (paging under a
total sort order, 45-day windows, USD amounts, AppLovin's own eCPM), User-Level Ad Revenue (one pull per UTC
day with every app's aggregated CSV), the refusal of days AppLovin no longer serves, the card, error kinds,
egress, and the missed-day recovery test: the scheduler's daily gap scan re-queues a missed day while
AppLovin still has it and records a day it lost as a permanent gap, never asking AppLovin for it.

The committed fixture (``tests/fixtures/connectors/applovin_max``, ``fixture_origin: docs``) is what the
recorder writes from the fake API's documented sample (Revenue Reporting of 2026-01-05..07); it is regenerated
with ``MIA_REGENERATE_FIXTURES=1``. The golden file holds the raw ``revenue_daily`` rows it must produce.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pyarrow.parquet as pq
import pytest
from sqlalchemy import Engine

from mia.connectors.applovin_max import (
    API_VERSION,
    RETENTION_DAYS,
    REVENUE_STREAM,
    USER_STREAM,
    AppLovinMaxConnector,
)
from mia.connectors.applovin_max.fake import (
    GAID_1,
    IDFA_ZERO,
    IDFV_1,
    SKY_BANNER,
    WEATHER_ANDROID,
    WEATHER_BANNER,
    WEATHER_IOS,
    WEATHER_IOS_INTER,
    WEATHER_REWARDED,
    FakeMaxApi,
    docs_sample,
    extend,
)
from mia.connectors.applovin_max.reports import REVENUE_SCHEMA, USER_SCHEMA
from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    ConnectionLevel,
    EgressRefused,
    PermissionMissing,
    RateLimited,
    TransientError,
    make_client,
    pull_window,
)
from mia.connectors.base.card import UserOAuthConnector
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.registry import connector_by_id
from mia.lake.coverage import ConnectionLake, LakeCoverage
from mia.lake.writer import LakeWriter
from mia.scheduler import BucketPolicy, GapStatus, Job, JobKind, JobQueue, Scheduler
from mia.state import open_state

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
MAX_FIXTURE = FIXTURES / "connectors" / "applovin_max" / "2026-01-05_2026-01-07.json"
MAX_GOLDEN = FIXTURES / "golden" / "applovin_max" / "raw_revenue_daily.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"applovin-max-docs-fixture"
NOW = datetime(2026, 1, 10, 9, 30, tzinfo=UTC)
CREDENTIAL = {"report_key": "mia-docs-report-key-0000", "account_name": "studio"}


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class PullClock:
    """Distinct ``pulled_at`` per lake write, following the scheduler's day."""

    def __init__(self, day: Clock) -> None:
        self._day = day
        self._n = 0

    def __call__(self) -> datetime:
        self._n += 1
        return self._day() + timedelta(microseconds=self._n)


def setup(**fake: object) -> tuple[AppLovinMaxConnector, FakeMaxApi]:
    api = FakeMaxApi(account=docs_sample(), today=NOW.date(), **fake)  # type: ignore[arg-type]
    return AppLovinMaxConnector(CREDENTIAL, transport=api, now=lambda: NOW), api


def read(tmp_path: Path, record_files: object) -> list[dict[str, object]]:
    return [r for f in record_files for r in pq.read_table(tmp_path / f.path).to_pylist()]  # type: ignore[attr-defined]


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_an_account_level_report_key_source_with_45_day_retention() -> None:
    connector = connector_by_id("applovin_max")
    assert isinstance(connector, AppLovinMaxConnector)
    assert not isinstance(connector, UserOAuthConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.AD_REVENUE,
        AuthType.API_KEY,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    assert spec.egress_domains == frozenset(
        {"r.applovin.com", "applovin-externalreports.s3.amazonaws.com", "storage.googleapis.com"}
    )
    assert spec.auth.credential_schema["required"] == ["report_key"]
    assert [s.name for s in spec.streams] == [REVENUE_STREAM, USER_STREAM]
    for stream in spec.streams:
        assert stream.cursor is Cursor.DATE_WINDOW
        assert stream.retention_window_days == RETENTION_DAYS == 45  # V-06
        assert stream.backfill_depth_days == 45
        assert stream.schedule.every <= timedelta(days=1)  # pulled at least daily (V-06)
        assert stream.schedule.publication_tz == "UTC"
        assert (stream.replacement.mode, stream.replacement.scope) == (
            ReplacementMode.REPLACE_SCOPE,
            ("account", "source_date"),
        )
        assert "45" in stream.caveats
        assert "meta.gaps" in stream.caveats
    assert spec.stream(REVENUE_STREAM).restatement_days == 7
    assert spec.stream(USER_STREAM).max_window_days == 1
    assert str(spec.stream(USER_STREAM).schedule.publication_time) == "08:00:00"
    plan = spec.stream(USER_STREAM).plan("conn-max", date(2026, 1, 1))
    assert (plan.retention_days, plan.publication_lag_days) == (45, 1)


def test_streams_follow_the_declared_rules() -> None:
    from mia.cli import version_rules
    from mia.lake.compaction import rule_from_spec

    rules = version_rules()
    for stream in AppLovinMaxConnector().spec.streams:
        assert rules[("applovin_max", stream.name)] == rule_from_spec(stream.replacement)


# --- Revenue Reporting -------------------------------------------------------------------------------------


async def test_revenue_is_one_pull_per_window_in_utc_days_with_usd_and_vendor_ecpm(tmp_path: Path) -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    [rec] = await connector.pull_revenue_to_lake(
        client, LakeWriter(tmp_path, clock=PullClock(Clock())), *WINDOW
    )
    assert (rec.stream, rec.account_id, rec.rows, rec.window_start, rec.window_end, rec.api_version) == (
        REVENUE_STREAM, "studio", 8, *WINDOW, "max"
    )  # fmt: skip
    [request] = api.reports
    query = parse_qs(urlsplit(api.seen[0]).query)
    assert query["columns"] == [
        "day,application,package_name,platform,country,ad_format,network,max_ad_unit_id,max_ad_unit,"
        "impressions,estimated_revenue,ecpm"
    ]
    assert query["format"] == ["json"]
    assert [k for k in query if k.startswith("sort_")] == [
        "sort_day", "sort_package_name", "sort_platform", "sort_max_ad_unit_id", "sort_network",
        "sort_country", "sort_ad_format",
    ]  # fmt: skip
    rows = read(tmp_path, rec.files)
    first = next(
        r for r in rows if r["ad_unit_id"] == WEATHER_REWARDED and r["network"] == "FACEBOOK_NETWORK"
    )
    assert {k: v for k, v in first.items() if k in REVENUE_SCHEMA.names} == {
        "source_date": date(2026, 1, 5), "source_tz": "UTC", "application": "MagicWeather",
        "package_name": WEATHER_ANDROID[0], "platform": "android", "country": "tr", "ad_format": "REWARD",
        "network": "FACEBOOK_NETWORK", "ad_unit_id": WEATHER_REWARDED, "ad_unit_name": "Extra forecast",
        "impressions": 80, "estimated_revenue": Decimal("2.050000000"), "ecpm": Decimal("25.625000000"),
        "currency": "USD",
    }  # fmt: skip
    assert request["limit"] == 10_000


async def test_revenue_pages_follow_limit_and_offset_to_the_last_page(tmp_path: Path) -> None:
    api = FakeMaxApi(account=docs_sample(), today=NOW.date())
    connector = AppLovinMaxConnector(CREDENTIAL, transport=api, now=lambda: NOW, page_rows=3)
    client = make_client(connector.egress_domains, api)
    rows = await connector.revenue(client, *WINDOW)
    assert len(rows) == 8
    assert [(r["offset"], r["limit"]) for r in api.reports] == [(0, 3), (3, 3), (6, 3)]
    full = await AppLovinMaxConnector(CREDENTIAL, transport=api, now=lambda: NOW).revenue(client, *WINDOW)
    assert rows == full


async def test_windows_are_split_at_45_days() -> None:
    connector = AppLovinMaxConnector()
    api = FakeMaxApi(retention_days=None)
    rows = await connector.pull(
        make_client(connector.egress_domains, api), date(2026, 1, 1), date(2026, 3, 5)
    )
    assert len(rows) == 64 * 2
    assert [(r["start"], r["end"]) for r in api.reports] == [
        (date(2026, 1, 1), date(2026, 2, 14)),
        (date(2026, 2, 15), date(2026, 3, 5)),
    ]


def test_a_result_that_is_not_a_number_or_not_code_200_is_a_bad_response() -> None:
    from mia.connectors.applovin_max.reports import revenue_page, revenue_row

    with pytest.raises(BadResponse, match="estimated_revenue is not a number"):
        revenue_row({"day": "2026-01-05", "estimated_revenue": "n/a"})
    with pytest.raises(BadResponse, match="answered code 400"):
        revenue_page(json.dumps({"code": 400, "results": []}))


# --- User-Level Ad Revenue ---------------------------------------------------------------------------------


async def test_user_level_is_one_pull_per_utc_day_with_every_apps_aggregated_csv(tmp_path: Path) -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    records = await connector.pull_user_revenue_to_lake(
        client, LakeWriter(tmp_path, clock=PullClock(Clock())), date(2026, 1, 5), date(2026, 1, 8)
    )
    assert [(r.stream, r.window_start, r.window_end, r.rows) for r in records] == [
        (USER_STREAM, date(2026, 1, 5), date(2026, 1, 5), 5),
        (USER_STREAM, date(2026, 1, 6), date(2026, 1, 6), 2),
        (USER_STREAM, date(2026, 1, 7), date(2026, 1, 7), 1),
        (USER_STREAM, date(2026, 1, 8), date(2026, 1, 8), 0),  # no app had revenue: an explicit empty day
    ]
    # the apps of each day come from one Revenue Reporting request of the window
    assert [r["columns"] for r in api.reports] == [["day", "package_name", "platform"]]
    assert api.user_reports == [
        ("2026-01-05", "com.example.magicweather", "android"),
        ("2026-01-05", "com.example.magicweather.ios", "ios"),
        ("2026-01-05", "com.example.pocketsky", "android"),
        ("2026-01-06", "com.example.magicweather", "android"),
        ("2026-01-06", "com.example.magicweather.ios", "ios"),
        ("2026-01-07", "com.example.magicweather", "android"),
    ]
    user_requests = [u for u in api.seen if "/max/userAdRevenueReport" in u]
    assert all(parse_qs(urlsplit(u).query)["aggregated"] == ["true"] for u in user_requests)
    csv_requests = [u for u in api.seen if "/applovin-externalreports/" in u]
    assert len(csv_requests) == 6
    assert not any("api_key" in u for u in csv_requests)  # the key stays at AppLovin
    day5 = read(tmp_path, records[0].files)
    ios = next(r for r in day5 if r["platform"] == "ios")
    assert {k: v for k, v in ios.items() if k in USER_SCHEMA.names} == {
        "source_date": date(2026, 1, 5), "source_tz": "UTC", "package_name": WEATHER_IOS[0],
        "platform": "ios",
        "ad_unit_id": WEATHER_IOS_INTER, "placement": None, "idfa": IDFA_ZERO, "idfv": IDFV_1,
        "user_id": "u-2001", "impressions": 210, "revenue": Decimal("5.120000000"), "currency": "USD",
    }  # fmt: skip
    rewarded = next(r for r in day5 if r["ad_unit_id"] == WEATHER_REWARDED)
    assert (rewarded["idfa"], rewarded["idfv"], rewarded["placement"]) == (GAID_1, None, "forecast")


def test_the_user_level_csv_is_read_by_column_name() -> None:
    from mia.connectors.applovin_max.reports import user_rows

    body = b"\xef\xbb\xbfRevenue,User Id,Ad Unit ID,Impressions\n0.5,u-1,abc,3\n\n"
    [row] = user_rows(body, date(2026, 1, 5), "com.example.app", "android")
    assert (row["ad_unit_id"], row["user_id"], row["impressions"], row["revenue"], row["idfa"]) == (
        "abc", "u-1", 3, Decimal("0.500000000"), None
    )  # fmt: skip
    with pytest.raises(BadResponse, match="no ad_unit_id column"):
        user_rows(b"Revenue,User Id\n1,u\n", date(2026, 1, 5), "a", "ios")


async def test_a_day_whose_report_fails_is_not_written_and_does_not_stop_the_others(tmp_path: Path) -> None:
    connector, api = setup(outage={date(2026, 1, 6)})
    client = make_client(connector.egress_domains, api)
    writer = LakeWriter(tmp_path, clock=PullClock(Clock()))
    with pytest.raises(Exception, match="HTTP 404"):
        await connector.pull_user_revenue_to_lake(client, writer, *WINDOW)
    coverage = LakeCoverage(tmp_path, {"conn-max": ConnectionLake("applovin_max", ("studio",))})
    assert coverage.covered_days("conn-max", USER_STREAM) == {date(2026, 1, 5), date(2026, 1, 7)}


async def test_a_day_applovin_no_longer_serves_is_never_requested(tmp_path: Path) -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    oldest = NOW.date() - timedelta(days=RETENTION_DAYS)
    for pull in (connector.pull_revenue_to_lake, connector.pull_user_revenue_to_lake):
        with pytest.raises(BadResponse, match="serves only the last 45 days"):
            await pull(client, LakeWriter(tmp_path), oldest - timedelta(days=1), oldest)
    assert api.seen == []
    [rec] = await connector.pull_revenue_to_lake(client, LakeWriter(tmp_path), oldest, oldest)
    assert rec.window_start == oldest
    assert api.refused == []


# --- card, errors, egress ----------------------------------------------------------------------------------


async def test_discover_offers_every_ad_unit_with_revenue_with_its_app() -> None:
    connector, api = setup()
    connector._now = lambda: datetime(2026, 1, 8, 10, tzinfo=UTC)  # the last 7 days hold the sample
    parts = await connector.discover(CREDENTIAL)
    assert [(p.selector_type, p.selector_value, p.label) for p in parts] == [
        ("ad_unit", WEATHER_BANNER, "MagicWeather (android) / Home banner (BANNER)"),
        ("ad_unit", WEATHER_REWARDED, "MagicWeather (android) / Extra forecast (REWARD)"),
        ("ad_unit", WEATHER_IOS_INTER, "MagicWeather iOS (ios) / Between screens (INTER)"),
        ("ad_unit", SKY_BANNER, "PocketSky (android) / Sky banner (BANNER)"),
    ]
    assert (api.reports[-1]["start"], api.reports[-1]["end"]) == (date(2026, 1, 1), date(2026, 1, 7))


async def test_connection_test_reads_the_last_seven_days() -> None:
    connector, _ = setup()
    connector._now = lambda: datetime(2026, 1, 8, 10, tzinfo=UTC)
    message = (await connector.test_connection(CREDENTIAL)).message
    assert message == (
        "AppLovin MAX account studio is readable: 3 app(s) and 4 ad unit(s) with revenue in the last 7 days. "
        "AppLovin keeps report data for 45 days only."
    )
    with pytest.raises(AuthError):
        await connector.test_connection({"report_key": "wrong-key-00000000"})
    with pytest.raises(AuthError, match="Report Key"):
        await connector.test_connection({"report_key": " "})


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, AuthError), (403, PermissionMissing), (429, RateLimited), (500, TransientError)],
)
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    connector, api = setup(status=status)
    with pytest.raises(kind):
        await connector.pull_revenue_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(Path("/nonexistent")), *WINDOW
        )


async def test_redirect_outside_the_allowlist_is_refused() -> None:
    connector, api = setup(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await connector.pull(make_client(connector.egress_domains, api), *WINDOW)
    assert not any("attacker" in u for u in api.seen)


# --- missed-day recovery (V-06) ----------------------------------------------------------------------------

CONNECTED = date(2026, 1, 5)
T0 = datetime(2026, 2, 1, 9, 30, tzinfo=UTC)
UNLIMITED = BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=100)


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    return open_state(tmp_path / "state.sqlite")


def _missing(coverage: LakeCoverage, stream: str, first: date, last: date) -> list[date]:
    covered = coverage.covered_days("conn-max", stream)
    return [
        first + timedelta(days=n)
        for n in range((last - first).days + 1)
        if first + timedelta(days=n) not in covered
    ]


async def test_missed_day_recovery(tmp_path: Path, engine: Engine) -> None:
    """V-06: a day AppLovin could not serve is re-queued by the daily gap scan and filled once it is served
    again; after an outage of MIA longer than 45 days, the days AppLovin lost become permanent gaps in
    ``meta.gaps`` and are never requested, and every day it still holds is filled."""
    account = docs_sample()
    extend(account, date(2026, 1, 8), date(2026, 4, 30))
    clock = Clock(T0)
    api = FakeMaxApi(account=account, today=T0.date())
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=PullClock(clock))
    coverage = LakeCoverage(lake, {"conn-max": ConnectionLake("applovin_max", ("studio",))})
    spec = AppLovinMaxConnector().spec

    async def pull(job: Job) -> None:
        connector = AppLovinMaxConnector(CREDENTIAL, transport=api, now=clock)
        declared = spec.stream(job.stream)
        if job.window_start is not None and job.window_end is not None:
            window: tuple[date, date] | None = (job.window_start, job.window_end)
        else:  # the scheduled pull re-reads from its last covered day (restatement window)
            window = pull_window(
                max(coverage.covered_days(job.source_id, job.stream), default=None),
                restatement_days=declared.restatement_days,
                backfill_depth_days=declared.backfill_depth_days,
                today=clock().date(),
                publication_lag_days=declared.schedule.publication_lag_days,
            )
        if window is not None:
            client = make_client(connector.egress_domains, api)
            await connector.pull_stream_to_lake(client, writer, job.stream, *window)

    plans = [s.plan("conn-max", CONNECTED) for s in spec.streams]
    queue = JobQueue(engine)
    scheduler = Scheduler(
        queue,
        {JobKind.PULL: pull, JobKind.GAP_FILL: pull},
        plans=plans,
        coverage=coverage,
        default_bucket=UNLIMITED,
        max_attempts=1,
        clock=clock,
    )

    async def day(moment: datetime) -> None:
        clock.now = moment
        api.today = moment.date()
        await scheduler.run_once()

    # day 1: the scheduled pulls and the gap fills of the connection date hold every published day but the
    # restatement window, which is left to the next scheduled pull (P11.34); a daily-published stream is
    # pulled again at its next publication moment, not 6 hours later (ADR-0038, P11.45)
    await day(T0)
    await day(T0 + timedelta(hours=6))
    restated = spec.stream(REVENUE_STREAM).restatement_days
    assert _missing(coverage, REVENUE_STREAM, CONNECTED, date(2026, 1, 31)) == [
        date(2026, 1, 31) - timedelta(days=n) for n in range(restated, 0, -1)
    ]
    assert _missing(coverage, USER_STREAM, CONNECTED, date(2026, 1, 31)) == []

    # AppLovin cannot serve the User-Level report of 02-01 for three days: the other days are written
    api.outage = {date(2026, 2, 1)}
    for n in range(1, 4):
        await day(T0 + timedelta(days=n))
    assert _missing(coverage, USER_STREAM, CONNECTED, date(2026, 2, 3)) == [date(2026, 2, 1)]
    assert _missing(coverage, REVENUE_STREAM, CONNECTED, date(2026, 2, 3)) == []  # restatement window re-read
    gap = next(g for g in queue.gaps("conn-max", USER_STREAM) if g.source_date == date(2026, 2, 1))
    assert gap.status is GapStatus.OPEN  # still held by AppLovin: re-queued every day
    assert len([j for j in queue.jobs(kind=JobKind.GAP_FILL) if j.window_start == date(2026, 2, 1)]) >= 2

    # served again: the next daily gap scan fills the day and the scan after closes the gap
    api.outage = set()
    await day(T0 + timedelta(days=4))
    await day(T0 + timedelta(days=5))
    assert _missing(coverage, USER_STREAM, CONNECTED, date(2026, 2, 5)) == []
    assert [g for g in queue.gaps("conn-max") if g.status is GapStatus.OPEN] == []

    # MIA is down for 60 days: AppLovin has dropped every day older than 45 days by the time it runs again
    asked = len(api.seen)
    restart = T0 + timedelta(days=65)  # 2026-04-07
    oldest_held = restart.date() - timedelta(days=RETENTION_DAYS)  # 2026-02-21
    await day(restart)
    await day(restart + timedelta(hours=6))
    assert api.refused == []  # no day AppLovin no longer serves was ever requested
    after = [parse_qs(urlsplit(u).query) for u in api.seen[asked:] if "r.applovin.com" in u]
    asked_days = {q.get("date", q.get("start", [""]))[0] for q in after}
    assert min(asked_days) >= oldest_held.isoformat()
    for stream in (REVENUE_STREAM, USER_STREAM):
        assert _missing(coverage, stream, oldest_held, restart.date() - timedelta(days=1)) == []
        lost = [g.source_date for g in queue.gaps("conn-max", stream) if g.status is GapStatus.PERMANENT]
        assert lost == _missing(coverage, stream, CONNECTED, oldest_held - timedelta(days=1))
        assert lost[0] == date(2026, 2, 6)
        assert lost[-1] == oldest_held - timedelta(days=1)
        assert all(g.status is GapStatus.PERMANENT for g in queue.gaps("conn-max", stream))
    # a permanent gap never reopens and is never requested again
    await day(restart + timedelta(days=1))
    assert api.refused == []
    assert len([g for g in queue.gaps("conn-max") if g.status is GapStatus.PERMANENT]) == 2 * len(lost)


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    api = FakeMaxApi(account=docs_sample())
    out = await record(AppLovinMaxConnector(), *WINDOW, tmp_path / "f.json", transport=api, salt=FIXED_SALT)
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        MAX_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        MAX_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(MAX_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all("api_key=%5BREDACTED%5D" in e["request"]["url"] or "api_key=[REDACTED]" in e["request"]["url"]
               for e in committed["exchanges"])  # fmt: skip


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(MAX_FIXTURE))
    connector = AppLovinMaxConnector(now=lambda: NOW)
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *WINDOW)
    assert [d for d, _ in first] == ["2026-01-05"] * 5 + ["2026-01-06"] * 2 + ["2026-01-07"]
    assert await connector.pull(client, *WINDOW) == first  # T-02
    rows = await connector.revenue(client, *WINDOW)
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
            for k, v in r.items()
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        MAX_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        MAX_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(MAX_GOLDEN.read_text(encoding="utf-8"))
