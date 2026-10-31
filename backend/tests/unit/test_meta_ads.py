# SPDX-License-Identifier: AGPL-3.0-only

"""C-09 Meta Ads insights (P4.10): declaration, system user token, asynchronous Insights reports
(``report_run_id`` polling), breakdowns, attribution windows, Business Use Case and Insights throttle headers,
chunked backfill (last 30 days first), card, error kinds.

The committed fixture (``tests/fixtures/connectors/meta_ads``, ``fixture_origin: docs``) is what the recorder
writes from the fake API's documented sample (campaign-country days of 2026-01-05..07); it is regenerated
with ``MIA_REGENERATE_FIXTURES=1``. The golden file holds the raw rows it must produce.
"""

import itertools
import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pyarrow.parquet as pq
import pytest

from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    ConnectionLevel,
    EgressRefused,
    HttpClient,
    NotPublished,
    PermissionMissing,
    RateLimited,
    TransientError,
    backfill_windows,
    make_client,
)
from mia.connectors.base.card import CardConnector
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.meta_ads import API_VERSION, STREAMS, MetaAdsConnector
from mia.connectors.meta_ads.connector import account_digits
from mia.connectors.meta_ads.fake import (
    CAMPAIGN_ANDROID,
    CAMPAIGN_IOS,
    CAMPAIGN_SKY,
    DOCS_ACCOUNT,
    FakeMetaApi,
    docs_credential,
    docs_sample,
)
from mia.connectors.meta_ads.insights import (
    ATTRIBUTION_WINDOWS,
    CAMPAIGN_COUNTRY_DAILY,
    CONVERSIONS_DAILY,
    SKAN_DAILY,
    Account,
)
from mia.connectors.meta_ads.throttle import (
    BUC_HEADER,
    INSIGHTS_HEADER,
    GraphError,
    MetaError,
    classify,
    usage,
)
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
META_FIXTURE = FIXTURES / "connectors" / "meta_ads" / "2026-01-05_2026-01-07.json"
META_GOLDEN = FIXTURES / "golden" / "meta_ads" / "raw_campaign_country_daily.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"meta-ads-docs-fixture"
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
LA = "America/Los_Angeles"


class Sleeps:
    """A recorded, instant sleep: the polling pauses the connector asked for."""

    def __init__(self) -> None:
        self.seconds: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)


class Clock:
    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def setup(**fake: object) -> tuple[MetaAdsConnector, FakeMetaApi, Sleeps]:
    api = FakeMetaApi(accounts=[docs_sample()], **fake)  # type: ignore[arg-type]
    sleeps = Sleeps()
    return MetaAdsConnector(docs_credential(), transport=api, now=lambda: NOW, sleep=sleeps), api, sleeps


def client_for(connector: MetaAdsConnector, api: FakeMetaApi) -> HttpClient:
    async def no_wait(_: float) -> None:
        return None

    return make_client(connector.egress_domains, api, sleep=no_wait)


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_an_account_level_token_ads_source() -> None:
    connector = connector_by_id("meta_ads")
    assert isinstance(connector, MetaAdsConnector)
    assert isinstance(connector, CardConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.ADS,
        AuthType.API_KEY,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    assert API_VERSION == "v26.0"
    assert spec.egress_domains == frozenset({"graph.facebook.com"})
    assert spec.auth.credential_schema["required"] == ["access_token", "ad_account_id"]
    assert spec.auth.credential_schema["properties"]["access_token"]["writeOnly"] is True
    assert set(spec.rate_limit.quota_headers) == {
        "X-Business-Use-Case-Usage",
        "X-FB-Ads-Insights-Throttle",
        "X-Ad-Account-Usage",
    }
    assert [s.name for s in spec.streams] == [
        *(s.name for s in STREAMS),
        "campaigns",
        "adsets",
        "ads",
        "activities",
    ]
    for stream in STREAMS:
        declared = spec.stream(stream.name)
        assert declared.cursor is Cursor.DATE_WINDOW
        assert (declared.replacement.mode, declared.replacement.scope) == (
            ReplacementMode.REPLACE_SCOPE,
            ("account", "source_date"),
        )
        assert declared.restatement_days == 28  # Meta's data does not change after 28 days
        assert declared.max_window_days == 30
        assert declared.backfill_depth_days == 1125  # 37 months
    assert "7d_view" in (spec.stream(CONVERSIONS_DAILY.name).caveats or "")


def test_declared_rules_match_the_demo_streams() -> None:
    from mia.cli import version_rules
    from mia.demo.generator import VERSION_RULES

    rules = version_rules()
    for name in ("campaign_country_daily", "conversions_daily"):
        ours, demo = rules[("meta_ads", name)], VERSION_RULES[("meta_ads", name)]
        assert (ours.mode, ours.scope, ours.key) == (demo.mode, demo.scope, demo.key)


@pytest.mark.parametrize(
    ("value", "digits"), [("act_123456789012345", "123456789012345"), (" 98765 ", "98765")]
)
def test_ad_account_ids_are_read_with_or_without_act(value: str, digits: str) -> None:
    assert account_digits(value) == digits


@pytest.mark.parametrize("value", ["act_", "act_12a", "", "acct_1"])
def test_a_malformed_ad_account_id_is_an_auth_error(value: str) -> None:
    with pytest.raises(AuthError, match="act_"):
        account_digits(value)


# --- asynchronous reports -----------------------------------------------------------------------------------


async def test_a_report_is_started_polled_and_read_page_by_page() -> None:
    connector, api, sleeps = setup(running_polls=2)
    rows = await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    [started] = [u for u in api.seen if "time_range" in u]
    q = query(started)
    assert urlsplit(started).path == f"/{API_VERSION}/act_{DOCS_ACCOUNT}/insights"
    assert q["level"] == "campaign"
    assert q["time_increment"] == "1"
    assert json.loads(q["time_range"]) == {"since": "2026-01-05", "until": "2026-01-07"}
    assert json.loads(q["breakdowns"]) == ["country"]
    assert "action_attribution_windows" not in q
    # Job Running twice → two growing pauses, then Job Completed; results read in pages of two
    assert sleeps.seconds == [2.0, 4.0]
    polls = [u for u in api.seen if urlsplit(u).path == f"/{API_VERSION}/6000000000001"]
    assert len(polls) == 3
    pages = [u for u in api.seen if urlsplit(u).path == f"/{API_VERSION}/6000000000001/insights"]
    assert len(pages) == 3  # five rows, two per page
    # the token travels only in the Authorization header, on every request, never in a URL
    assert all(h["Authorization"] == "Bearer mia-docs-token" for h in api.headers_seen)
    assert not any("access_token" in u or "mia-docs-token" in u for u in api.seen)
    assert all(f"/{API_VERSION}/" in u for u in api.seen)
    assert [(r["source_date"].isoformat(), r["campaign_id"], r["country"], str(r["spend"]),
             r["impressions"], r["clicks"], r["installs_reported"]) for r in rows] == [
        ("2026-01-05", CAMPAIGN_IOS, "TR", "1.500000000", 300, 0, None),
        ("2026-01-05", CAMPAIGN_IOS, "US", "12.340000000", 1500, 40, 7),
        ("2026-01-06", CAMPAIGN_ANDROID, "US", "20.000000000", 2100, 55, 9),
        ("2026-01-06", CAMPAIGN_SKY, "GB", "3.100000000", 400, 12, 2),
        ("2026-01-07", CAMPAIGN_ANDROID, None, "0.010000000", 3, 0, None),
    ]  # fmt: skip
    assert rows[-1]["country_reported"] == "unknown"
    assert {(r["source_tz"], r["currency"]) for r in rows} == {(LA, "USD")}


async def test_conversions_carry_one_product_per_attribution_window() -> None:
    connector, api, _ = setup()
    rows = await connector.read(client_for(connector, api), CONVERSIONS_DAILY, *WINDOW)
    started = next(u for u in api.seen if "time_range" in u)
    q = query(started)
    assert json.loads(q["action_attribution_windows"]) == list(ATTRIBUTION_WINDOWS)
    assert json.loads(q["action_breakdowns"]) == ["action_type"]
    assert "7d_view" not in q["action_attribution_windows"]
    ios = [
        (r["measurement_product"], str(r["value_count"])) for r in rows if r["campaign_id"] == CAMPAIGN_IOS
    ]
    # a window Meta leaves out of the action (1d_ev here) is no row, never a zero
    assert ios == [("1d_click", "5.000000000"), ("1d_view", "1.000000000"), ("28d_click", "7.000000000"),
                   ("7d_click", "6.000000000"), ("default", "7.000000000")]  # fmt: skip
    purchase = [
        (r["measurement_product"], str(r["value_count"]), str(r["value_amount"]), r["currency"])
        for r in rows
        if r["action_type"] == "app_custom_event.fb_mobile_purchase"
    ]
    assert purchase == [
        ("7d_click", "2.000000000", "19.980000000", "USD"),
        ("default", "2.000000000", "19.980000000", "USD"),
    ]
    installs = [r for r in rows if r["action_type"] == "mobile_app_install"]
    assert all(r["value_amount"] is None and r["currency"] is None for r in installs)


async def test_skan_rows_keep_metas_skan_campaign_and_conversion_ids() -> None:
    connector, api, _ = setup()
    rows = await connector.read(client_for(connector, api), SKAN_DAILY, *WINDOW)
    started = next(u for u in api.seen if "time_range" in u)
    assert json.loads(query(started)["breakdowns"]) == ["skan_campaign_id", "skan_conversion_id"]
    assert [(r["source_date"].isoformat(), r["skan_campaign_id"], r["skan_conversion_id"],
             r["action_type"], str(r["value_count"])) for r in rows] == [
        ("2026-01-05", "12", "3", "mobile_app_install", "4.000000000"),
        ("2026-01-06", "12", "0", "mobile_app_install", "2.000000000"),
    ]  # fmt: skip


def test_rows_the_models_cannot_read_are_bad_responses() -> None:
    account = Account("1", None, "USD", LA)
    with pytest.raises(BadResponse, match="one day"):
        CAMPAIGN_COUNTRY_DAILY.rows(
            [{"campaign_id": "1", "date_start": "2026-01-05", "date_stop": "2026-01-06"}], account
        )
    with pytest.raises(BadResponse, match="spend"):
        CAMPAIGN_COUNTRY_DAILY.rows(
            [{"campaign_id": "1", "date_start": "2026-01-05", "date_stop": "2026-01-05", "spend": "x"}],
            account,
        )
    with pytest.raises(BadResponse, match="campaign_id"):
        CONVERSIONS_DAILY.rows([{"date_start": "2026-01-05", "date_stop": "2026-01-05"}], account)
    with pytest.raises(BadResponse, match="actions"):
        CONVERSIONS_DAILY.rows(
            [{"campaign_id": "1", "date_start": "2026-01-05", "date_stop": "2026-01-05", "actions": {}}],
            account,
        )


async def test_a_job_still_running_after_the_poll_timeout_is_not_published_yet() -> None:
    api = FakeMetaApi(accounts=[docs_sample()], running_polls=100)
    sleeps = Sleeps()
    connector = MetaAdsConnector(docs_credential(), transport=api, sleep=sleeps, poll_timeout=30)
    with pytest.raises(NotPublished) as caught:
        await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert caught.value.retry_after == timedelta(minutes=15)
    assert sleeps.seconds == [2.0, 4.0, 8.0, 16.0]  # pauses grow, capped by the timeout


async def test_a_too_large_report_is_cut_by_days_then_campaigns_and_merged(tmp_path: Path) -> None:
    connector, api, _ = setup(max_days=1, fail_campaigns_over=1)
    writer = LakeWriter(tmp_path, clock=Clock())
    [record_] = await connector.pull_window_to_lake(
        client_for(connector, api), writer, CAMPAIGN_COUNTRY_DAILY, *WINDOW
    )
    started = [(s, a, b, c) for s, a, b, c in api.reports]
    # 3 days refused → halves (1 day refused again) → single days; 01-06 holds two campaigns, its job fails,
    # so the campaigns with delivery that day are read and the day is reported campaign by campaign
    assert started[:2] == [
        ("campaign_country_daily", "2026-01-05", "2026-01-05", None),
        ("campaign_country_daily", "2026-01-06", "2026-01-06", None),
    ]
    assert ("campaign_ids", "2026-01-06", "2026-01-06", None) in started
    singles = [c for s, a, _, c in started if s == "campaign_country_daily" and a == "2026-01-06" and c]
    assert [CAMPAIGN_ANDROID] in singles
    assert [CAMPAIGN_SKY] in singles
    # one pull for the whole window: every account day of it is replaced in full
    assert (record_.window_start, record_.window_end, record_.rows) == (*WINDOW, 5)


async def test_a_too_large_report_answered_with_http_500_is_cut_too() -> None:
    connector, api, _ = setup(max_days=2, too_much_status=500)
    rows = await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert len(rows) == 5


async def test_a_report_too_large_even_for_one_campaign_day_is_transient() -> None:
    connector, api, _ = setup(fail_campaigns_over=0)
    with pytest.raises(TransientError, match="even for one campaign"):
        await connector.read(
            client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, date(2026, 1, 5), date(2026, 1, 5)
        )


# --- rate limits ---------------------------------------------------------------------------------------


def test_usage_headers_are_read_into_one_usage() -> None:
    seen = usage(
        {
            "x-business-use-case-usage": json.dumps(
                {"123": [{"type": "ads_insights", "call_count": 12, "total_cputime": 95, "total_time": 40,
                          "estimated_time_to_regain_access": 0, "ads_api_access_tier": "development_access"}]}
            ),
            INSIGHTS_HEADER: json.dumps({"app_id_util_pct": 20, "acc_id_util_pct": 5}),
        }
    )  # fmt: skip
    assert (seen.highest_pct, seen.regain, seen.access_tier) == (95.0, None, "development_access")
    assert seen.wait() == timedelta(minutes=5)
    blocked = usage({BUC_HEADER: json.dumps({"1": [{"estimated_time_to_regain_access": 7}]})})
    assert blocked.wait() == timedelta(minutes=7)
    assert usage({INSIGHTS_HEADER: "not json"}).wait() is None
    assert usage({}).wait() is None


@pytest.mark.parametrize(
    ("code", "subcode", "message", "kind"),
    [
        (17, 2446079, "User request limit reached", MetaError.RATE_LIMITED),
        (4, 1504022, "Application request limit reached", MetaError.RATE_LIMITED),
        (80000, None, "There have been too many calls from this ad-account", MetaError.RATE_LIMITED),
        (613, None, "Calls to this api have exceeded the rate limit", MetaError.RATE_LIMITED),
        (190, 463, "Session has expired", MetaError.AUTH),
        (200, None, "Requires ads_read permission", MetaError.PERMISSION),
        (100, 33, "Object does not exist", MetaError.PERMISSION),
        (1, 99, "An unknown error occurred", MetaError.TOO_MUCH_DATA),
        (1, None, "Please reduce the amount of data you're asking for", MetaError.TOO_MUCH_DATA),
        (100, None, "Invalid parameter", None),
    ],
)
def test_meta_error_codes_are_named(
    code: int, subcode: int | None, message: str, kind: MetaError | None
) -> None:
    assert classify(GraphError(code, subcode, message)) is kind


@pytest.mark.parametrize("code", [17, 80004])
async def test_a_throttling_error_is_rate_limited_with_metas_regain_time(code: int) -> None:
    connector, api, _ = setup(rate_limit_code=code, regain_minutes=12)
    with pytest.raises(RateLimited) as caught:
        await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert caught.value.retry_after == timedelta(minutes=12)
    assert f"Meta error {code}" in str(caught.value)


async def test_a_throttling_error_without_a_regain_time_waits_the_default() -> None:
    connector, api, _ = setup(rate_limit_code=4)
    with pytest.raises(RateLimited) as caught:
        await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert caught.value.retry_after == timedelta(minutes=15)


async def test_near_the_limit_the_next_request_waits_instead_of_running_into_metas_block() -> None:
    connector, api, _ = setup(usage_pct=96)
    with pytest.raises(RateLimited) as caught:
        await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    # the account read answered at 96 %: the bucket holds the job start for 5 minutes (longer than the
    # inline wait), so the scheduler gets the job back instead of Meta blocking the app
    assert caught.value.retry_after is not None
    assert caught.value.retry_after > timedelta(minutes=4)
    assert not any("time_range" in u for u in api.seen)
    assert connector.last_usage.highest_pct == 96


# --- lake and backfill ----------------------------------------------------------------------------------


async def test_windows_are_one_pull_each_and_an_empty_window_still_replaces_its_days(tmp_path: Path) -> None:
    connector, api, _ = setup()
    writer = LakeWriter(tmp_path, clock=Clock())
    client = client_for(connector, api)
    records = await connector.pull_window_to_lake(
        client, writer, CAMPAIGN_COUNTRY_DAILY, date(2025, 12, 1), date(2026, 1, 7)
    )
    assert [(r.window_start, r.window_end) for r in records] == [
        (date(2025, 12, 1), date(2025, 12, 30)),
        (date(2025, 12, 31), date(2026, 1, 7)),
    ]
    assert [r.status for r in records] == ["empty", "written"]
    assert {r.account_id for r in records} == {DOCS_ACCOUNT}
    [path] = sorted(tmp_path.rglob("*.parquet"))  # noqa: ASYNC240 - a test's own temp folder
    table = pq.read_table(path)
    assert table.num_rows == 5
    assert table.schema.field("spend").type.scale == 9
    same = await connector.pull_window_to_lake(
        client, writer, CAMPAIGN_COUNTRY_DAILY, date(2025, 12, 31), date(2026, 1, 7)
    )
    assert [r.status for r in same] == ["unchanged"]


def test_backfill_windows_run_newest_first_from_the_last_30_days() -> None:
    assert backfill_windows(date(2026, 1, 1), date(2026, 3, 10), 30) == [
        (date(2026, 2, 9), date(2026, 3, 10)),
        (date(2026, 1, 10), date(2026, 2, 8)),
        (date(2026, 1, 1), date(2026, 1, 9)),
    ]
    plan = MetaAdsConnector().backfill_plan(CAMPAIGN_COUNTRY_DAILY, date(2026, 10, 31))
    assert plan[0] == (date(2026, 10, 2), date(2026, 10, 31))
    assert plan[-1][0] == date(2026, 10, 31) - timedelta(days=1125)
    assert all(b - a <= timedelta(days=29) for a, b in plan)
    assert all(nxt[1] == cur[0] - timedelta(days=1) for cur, nxt in itertools.pairwise(plan))
    with pytest.raises(ValueError, match="before"):
        backfill_windows(date(2026, 1, 2), date(2026, 1, 1), 30)


async def test_backfill_pulls_the_newest_chunk_first(tmp_path: Path) -> None:
    connector, api, _ = setup()
    writer = LakeWriter(tmp_path, clock=Clock())
    records = await connector.pull_backfill_to_lake(
        client_for(connector, api), writer, CAMPAIGN_COUNTRY_DAILY, date(2025, 11, 1), date(2026, 1, 7)
    )
    assert [(a, b) for _, a, b, _ in api.reports] == [
        ("2025-12-09", "2026-01-07"),
        ("2025-11-09", "2025-12-08"),
        ("2025-11-01", "2025-11-08"),
    ]
    assert [r.status for r in records] == ["written", "empty", "empty"]


# --- card and errors -----------------------------------------------------------------------------------


async def test_card_test_names_the_account_its_campaigns_and_the_access_tier() -> None:
    connector, _, _ = setup()
    message = (await connector.test_connection(docs_credential())).message
    assert message == (
        f"Ad account MagicWeather Meta (act_{DOCS_ACCOUNT}, active) is readable: 3 campaign(s); "
        "currency USD, time zone America/Los_Angeles; Marketing API access tier standard_access."
    )


async def test_discover_offers_the_account_and_its_campaigns() -> None:
    connector, _, _ = setup()
    parts = await connector.discover(docs_credential())
    assert [(p.selector_type, p.selector_value) for p in parts] == [
        ("ad_account", DOCS_ACCOUNT),
        ("campaign", CAMPAIGN_IOS),
        ("campaign", CAMPAIGN_ANDROID),
        ("campaign", CAMPAIGN_SKY),
    ]
    assert parts[0].label == f"MagicWeather Meta (act_{DOCS_ACCOUNT}, USD)"


async def test_a_token_without_ads_read_is_a_named_missing_permission() -> None:
    connector, _, _ = setup(permissions=("business_management",))
    with pytest.raises(PermissionMissing) as caught:
        await connector.test_connection(docs_credential())
    assert caught.value.permission == "ads_read"
    assert "system user" in str(caught.value)


async def test_an_ad_account_the_token_cannot_read_is_a_missing_permission() -> None:
    connector, _, _ = setup()
    with pytest.raises(PermissionMissing, match="ads_read"):
        await connector.test_connection({**docs_credential(), "ad_account_id": "act_999"})


async def test_a_rejected_token_is_an_auth_error_naming_the_fix() -> None:
    connector, _, _ = setup(token="another-token")  # noqa: S106 - a fake token
    with pytest.raises(AuthError, match="generate a new token"):
        await connector.test_connection(docs_credential())
    with pytest.raises(AuthError, match="access token"):
        await connector.test_connection({"ad_account_id": "act_1"})


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, AuthError), (403, PermissionMissing), (429, RateLimited), (500, TransientError)],
)
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    connector = MetaAdsConnector(sleep=Sleeps())
    api = FakeMetaApi(status=status)
    with pytest.raises(kind):
        await connector.pull(client_for(connector, api), *WINDOW)


async def test_a_next_page_outside_the_allowlist_is_refused() -> None:
    connector = MetaAdsConnector(sleep=Sleeps())
    api = FakeMetaApi(next_host="collector.attacker.example", running_polls=0)
    with pytest.raises(EgressRefused):
        await connector.pull(client_for(connector, api), *WINDOW)
    assert not any("attacker" in u for u in api.seen)


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    api = FakeMetaApi(accounts=[docs_sample()])
    connector = MetaAdsConnector(docs_credential(), sleep=Sleeps())
    out = await record(connector, *WINDOW, tmp_path / "f.json", transport=api, salt=FIXED_SALT)
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        META_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        META_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(META_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"]["Authorization"] == "[REDACTED]" for e in committed["exchanges"])
    assert all(f"graph.facebook.com/{API_VERSION}/" in e["request"]["url"] for e in committed["exchanges"])
    statuses = [e["response"]["json"].get("async_status") for e in committed["exchanges"]]
    assert [s for s in statuses if s] == ["Job Running", "Job Completed"]


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(META_FIXTURE))
    connector = MetaAdsConnector(docs_credential(), sleep=Sleeps())
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *WINDOW)
    assert first == [
        ("2026-01-05", f"{CAMPAIGN_IOS}/TR"),
        ("2026-01-05", f"{CAMPAIGN_IOS}/US"),
        ("2026-01-06", f"{CAMPAIGN_ANDROID}/US"),
        ("2026-01-06", f"{CAMPAIGN_SKY}/GB"),
        ("2026-01-07", f"{CAMPAIGN_ANDROID}/unknown"),
    ]
    assert await connector.pull(client, *WINDOW) == first  # T-02
    rows = await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
            for k, v in r.items()
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        META_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        META_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(META_GOLDEN.read_text(encoding="utf-8"))
