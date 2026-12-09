# SPDX-License-Identifier: AGPL-3.0-only

"""C-06 Firebase / GA4 reports (P5.01): declaration, the read-only service-account token, the five default
report definitions through ``runReport`` (pages, windows, cohorts), GA4's thresholding, sampling and
``(other)`` flags on every row (V-05), quota protection from ``returnPropertyQuota``, the card, error kinds
and egress.

The committed fixture (``tests/fixtures/connectors/ga4``, ``fixture_origin: docs``) is what the recorder
writes from the fake API's documented sample (the events report of 2026-01-05..07); it is regenerated with
``MIA_REGENERATE_FIXTURES=1``. The golden file holds the raw ``events_daily`` rows it must produce.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pyarrow.parquet as pq
import pytest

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
)
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.ga4 import API_VERSION, DEFAULT_REPORTS, SCOPES, Ga4Connector, QuotaGuard
from mia.connectors.ga4.fake import (
    DOCS_PROPERTY,
    OTHER_PROPERTY,
    FakeGa4Api,
    docs_credential,
    docs_key,
    docs_sample,
)
from mia.connectors.ga4.reports import (
    COHORT_DAILY,
    EVENTS_DAILY,
    GEO_DAILY,
    GOOGLE_ADS_DAILY,
    report_rows,
    request_body,
    until_next_day,
)
from mia.connectors.google_play.token import TOKEN_URL
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
GA4_FIXTURE = FIXTURES / "connectors" / "ga4" / "2026-01-05_2026-01-07.json"
GA4_GOLDEN = FIXTURES / "golden" / "ga4" / "raw_events_daily.json"
GA4_WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"ga4-docs-fixture"
NOW = datetime(2026, 1, 10, 18, 30, tzinfo=UTC)


class Clock:
    def __init__(self, start: datetime = NOW, step: timedelta = timedelta(minutes=1)) -> None:
        self.now = start
        self.step = step

    def __call__(self) -> datetime:
        self.now += self.step
        return self.now


def setup(**fake: object) -> tuple[Ga4Connector, FakeGa4Api]:
    key = docs_key()
    api = FakeGa4Api(properties=docs_sample(), public_key=key.public_key(), **fake)  # type: ignore[arg-type]
    connector = Ga4Connector(docs_credential(key), transport=api, now=lambda: NOW)
    return connector, api


def credential_of(connector: Ga4Connector) -> dict[str, str]:
    assert connector._credential is not None
    return dict(connector._credential)


def read(tmp_path: Path, record_files: object) -> list[dict[str, object]]:
    return [r for f in record_files for r in pq.read_table(tmp_path / f.path).to_pylist()]  # type: ignore[attr-defined]


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_an_account_level_service_account_analytics_source() -> None:
    connector = connector_by_id("ga4")
    assert isinstance(connector, Ga4Connector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.ANALYTICS,
        AuthType.SERVICE_ACCOUNT,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    assert spec.egress_domains == frozenset(
        {"oauth2.googleapis.com", "analyticsdata.googleapis.com", "analyticsadmin.googleapis.com"}
    )
    assert spec.auth.credential_schema["required"] == ["service_account_json"]
    assert (
        [s.name for s in spec.streams]
        == [*(r.stream for r in DEFAULT_REPORTS), "agent_reports", "skan_cv_schemas"]
        == [
            "events_daily",
            "geo_daily",
            "acquisition_daily",
            "google_ads_daily",
            "cohort_daily",
            "agent_reports",
            "skan_cv_schemas",
        ]
    )
    agent = spec.stream("agent_reports")  # source_query_ga4 (P5.02): one answer per definition and range
    assert (agent.replacement.mode, agent.replacement.scope) == (
        ReplacementMode.REPLACE_SCOPE,
        ("account", "range_start", "range_end"),
    )
    schemas = spec.stream("skan_cv_schemas")  # P6.08: one Admin API snapshot a day
    assert (schemas.cursor, schemas.replacement.mode) == (Cursor.FULL_SNAPSHOT, ReplacementMode.APPEND)
    for stream in spec.streams[:-2]:
        assert stream.cursor is Cursor.DATE_WINDOW
        assert (stream.replacement.mode, stream.replacement.scope) == (
            ReplacementMode.REPLACE_SCOPE,
            ("account", "source_date"),
        )
        assert "thresholded" in stream.caveats
        assert "vendor_computed" in stream.caveats
    assert spec.stream("events_daily").restatement_days == 14
    assert spec.stream("cohort_daily").restatement_days == 14 + 30


def test_streams_follow_the_declared_rules() -> None:
    from mia.cli import version_rules
    from mia.lake.compaction import rule_from_spec

    rules = version_rules()
    for stream in Ga4Connector().spec.streams:
        assert rules[("ga4", stream.name)] == rule_from_spec(stream.replacement)


def test_the_five_default_reports_ask_the_documented_dimensions_and_metrics() -> None:
    assert [(r.report_def_id, r.dimensions, r.metrics) for r in DEFAULT_REPORTS] == [
        ("events_daily", ("date", "eventName", "platform", "appVersion"),
         ("eventCount", "activeUsers", "totalUsers")),
        ("geo_daily", ("date", "countryId", "platform"),
         ("activeUsers", "newUsers", "totalRevenue", "totalAdRevenue")),
        ("acquisition_daily",
         ("date", "firstUserSource", "firstUserMedium", "firstUserCampaignName", "platform"),
         ("newUsers", "activeUsers")),
        ("google_ads_daily", ("date", "firstUserGoogleAdsCampaignName", "countryId"), ("newUsers",)),
        ("cohort_daily", ("cohort", "cohortNthDay", "firstUserCampaignName"), ("cohortActiveUsers",)),
    ]  # fmt: skip


def test_a_day_report_asks_one_date_range_and_a_cohort_report_one_cohort_a_day() -> None:
    body = request_body(GEO_DAILY, date(2026, 1, 5), date(2026, 1, 7), 0, 100)
    assert body["dateRanges"] == [{"startDate": "2026-01-05", "endDate": "2026-01-07"}]
    assert body["returnPropertyQuota"] is True
    assert (body["offset"], body["limit"]) == ("0", "100")
    assert "cohortSpec" not in body
    cohort = request_body(COHORT_DAILY, date(2026, 1, 5), date(2026, 1, 6), 0, 100)
    assert "dateRanges" not in cohort
    assert cohort["cohortSpec"] == {
        "cohorts": [
            {"name": "2026-01-05", "dimension": "firstSessionDate",
             "dateRange": {"startDate": "2026-01-05", "endDate": "2026-01-05"}},
            {"name": "2026-01-06", "dimension": "firstSessionDate",
             "dateRange": {"startDate": "2026-01-06", "endDate": "2026-01-06"}},
        ],
        "cohortsRange": {"granularity": "DAILY", "startOffset": 0, "endOffset": 30},
    }  # fmt: skip


# --- token -------------------------------------------------------------------------------------------------


async def test_token_is_traded_for_the_analytics_readonly_scope_only() -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    tokens = connector._tokens_for(None)
    first = await tokens.bearer(client)
    assert await tokens.bearer(client) == first
    [assertion] = api.assertions
    assert (assertion["claims"]["aud"], assertion["claims"]["scope"]) == (
        TOKEN_URL,
        "https://www.googleapis.com/auth/analytics.readonly",
    )
    assert SCOPES == ("https://www.googleapis.com/auth/analytics.readonly",)


async def test_a_rejected_key_is_an_auth_error() -> None:
    connector, _ = setup(revoked=True)
    with pytest.raises(AuthError, match="rejected the service account key"):
        await connector.test_connection(credential_of(connector))


def test_a_property_id_is_digits() -> None:
    assert Ga4Connector(property_id="properties/312345678").property_id == "312345678"
    with pytest.raises(AuthError, match="not a GA4 property id"):
        Ga4Connector(property_id="G-ABC123")


# --- reports -----------------------------------------------------------------------------------------------


async def test_every_default_report_is_one_pull_per_window_with_property_days(tmp_path: Path) -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    records = await connector.pull_reports_to_lake(
        client, LakeWriter(tmp_path, clock=Clock()), DOCS_PROPERTY, *GA4_WINDOW
    )
    assert [
        (r.stream, r.account_id, r.rows, r.window_start, r.window_end, r.api_version) for r in records
    ] == [
        ("events_daily", DOCS_PROPERTY, 15, *GA4_WINDOW, "v1beta"),
        ("geo_daily", DOCS_PROPERTY, 12, *GA4_WINDOW, "v1beta"),
        ("acquisition_daily", DOCS_PROPERTY, 6, *GA4_WINDOW, "v1beta"),
        ("google_ads_daily", DOCS_PROPERTY, 2, *GA4_WINDOW, "v1beta"),
        ("cohort_daily", DOCS_PROPERTY, 4, *GA4_WINDOW, "v1beta"),
    ]
    assert all(q["returnPropertyQuota"] is True for q in api.queries)
    geo = read(tmp_path, records[1].files)
    revenue = [r for r in geo if r["metric"] == "totalRevenue"]
    assert [(r["source_date"], r["dimensions_json"], r["value"], r["currency"]) for r in revenue] == [
        (date(2026, 1, 5), '{"countryId":"TR","platform":"Android"}', "129.990000", "TRY"),
        (date(2026, 1, 5), '{"countryId":"US","platform":"iOS"}', "0", "TRY"),
        (date(2026, 1, 6), '{"countryId":"TR","platform":"Android"}', "64.99", "TRY"),
    ]
    assert {(r["metric"], r["currency"]) for r in geo if r["metric"] == "newUsers"} == {("newUsers", None)}
    assert {r["source_tz"] for r in geo} == {"Europe/Istanbul"}
    cohort = read(tmp_path, records[4].files)
    assert [(r["source_date"], r["cohort_nth_day"], r["dimensions_json"], r["value"]) for r in cohort] == [
        (date(2026, 1, 5), 0, '{"firstUserCampaignName":"(organic)"}', "10"),
        (date(2026, 1, 5), 0, '{"firstUserCampaignName":"Winter Push"}', "4"),
        (date(2026, 1, 5), 1, '{"firstUserCampaignName":"Winter Push"}', "2"),
        (date(2026, 1, 6), 0, '{"firstUserCampaignName":"Winter Push"}', "6"),
    ]


async def test_thresholding_sampling_and_other_flags_are_on_every_row(tmp_path: Path) -> None:
    """V-05: GA4's report-level warnings travel on every row of the answer."""
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    writer = LakeWriter(tmp_path, clock=Clock())
    flags = {}
    for report in (EVENTS_DAILY, GEO_DAILY, GOOGLE_ADS_DAILY, COHORT_DAILY):
        [rec] = await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, report, *GA4_WINDOW)
        rows = read(tmp_path, rec.files)
        flags[report.report_def_id] = {
            (r["thresholded"], r["sampled"], r["samples_read_count"], r["sampling_space_size"],
             r["other_row_loss"]) for r in rows
        }  # fmt: skip
        if report is EVENTS_DAILY:
            assert {r["dimensions_json"] for r in rows if r["other_row"]} == {
                '{"appVersion":"3.2.1","eventName":"(other)","platform":"Android"}'
            }
    assert flags == {
        "events_daily": {(False, False, None, None, True)},
        "geo_daily": {(False, False, None, None, False)},
        "google_ads_daily": {(True, False, None, None, False)},
        "cohort_daily": {(False, True, 51000, 1200000, False)},
    }


async def test_pages_are_followed_to_the_row_count_and_windows_split() -> None:
    connector = Ga4Connector(transport=FakeGa4Api())
    api = FakeGa4Api()
    rows = await connector.pull(
        make_client(connector.egress_domains, api), date(2026, 1, 1), date(2026, 1, 3)
    )
    assert len(rows) == 6
    assert len(api.queries) == 2  # 3 a page, 6 rows
    assert [q["offset"] for q in api.queries] == ["0", "3"]
    long = await connector.pull(make_client(connector.egress_domains, FakeGa4Api()), date(2026, 1, 1),
                                date(2026, 3, 5))  # fmt: skip
    assert len({d for d, _ in long}) == 64


def test_a_metric_value_that_is_not_a_decimal_is_a_bad_response() -> None:
    answer = {
        "dimensionHeaders": [{"name": n} for n in GOOGLE_ADS_DAILY.dimensions],
        "metricHeaders": [{"name": "newUsers", "type": "TYPE_INTEGER"}],
        "rows": [{"dimensionValues": [{"value": "20260105"}, {"value": "x"}, {"value": "TR"}],
                  "metricValues": [{"value": "NaN"}]}],
        "metadata": {"timeZone": "UTC", "currencyCode": "USD"},
    }  # fmt: skip
    with pytest.raises(BadResponse, match="not a decimal"):
        report_rows(GOOGLE_ADS_DAILY, DOCS_PROPERTY, answer)
    answer["metadata"] = {"currencyCode": "USD"}
    with pytest.raises(BadResponse, match="time zone"):
        report_rows(GOOGLE_ADS_DAILY, DOCS_PROPERTY, answer)


# --- quota protection --------------------------------------------------------------------------------------


async def test_quota_protection_stops_before_the_reserve_and_waits_for_the_reset(tmp_path: Path) -> None:
    """GA4 quota protection: the remaining quota of every answer is tracked; once a budget is at its
    reserve, no further request is sent and the job waits for the hour or the Pacific day to reset."""
    connector, api = setup()
    prop = api.prop(DOCS_PROPERTY)
    assert prop is not None
    prop.remaining["tokensPerHour"] = 4_015  # one request leaves 4,005, the next one 3,995 ≤ the reserve
    client = make_client(connector.egress_domains, api)
    writer = LakeWriter(tmp_path, clock=Clock())
    await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)
    await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, GEO_DAILY, *GA4_WINDOW)
    assert connector.quota.remaining[DOCS_PROPERTY]["tokensPerHour"] == 3_995
    sent = len(api.queries)
    with pytest.raises(RateLimited, match="tokensPerHour") as caught:
        await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, COHORT_DAILY, *GA4_WINDOW)
    assert len(api.queries) == sent  # refused before the request
    assert caught.value.retry_after == timedelta(minutes=30)  # NOW is 18:30 UTC
    # another property keeps its own budget
    await connector.pull_report_to_lake(client, writer, OTHER_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)

    prop.remaining["tokensPerDay"] = 20_005
    connector.quota.remaining.clear()
    await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)
    with pytest.raises(RateLimited, match="daily quota") as daily:
        await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)
    assert daily.value.retry_after == until_next_day(NOW) == timedelta(hours=13, minutes=30)  # 08:00 UTC

    prop.remaining.update(
        tokensPerDay=200_000, tokensPerHour=40_000, potentiallyThresholdedRequestsPerHour=13
    )
    connector.quota.remaining.clear()
    await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, GOOGLE_ADS_DAILY, *GA4_WINDOW)
    with pytest.raises(RateLimited, match="potentiallyThresholdedRequestsPerHour"):
        await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, GOOGLE_ADS_DAILY, *GA4_WINDOW)


async def test_a_quota_observation_expires_at_its_budgets_reset(tmp_path: Path) -> None:
    """P5 review RX-2: an hourly budget observed at its reserve refuses only until the next hour, a daily one
    until midnight Pacific time; after the reset the next request goes out and brings a fresh observation."""
    key = docs_key()
    api = FakeGa4Api(properties=docs_sample(), public_key=key.public_key())
    clock = Clock(step=timedelta(0))
    connector = Ga4Connector(docs_credential(key), transport=api, now=clock)
    prop = api.prop(DOCS_PROPERTY)
    assert prop is not None
    prop.remaining["tokensPerHour"] = 4_005  # one request leaves 3,995 ≤ the 4,000 reserve
    client = make_client(connector.egress_domains, api)
    writer = LakeWriter(tmp_path, clock=Clock())
    await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)
    with pytest.raises(RateLimited, match="tokensPerHour"):
        await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)
    clock.now = datetime(2026, 1, 10, 18, 59, 59, tzinfo=UTC)
    with pytest.raises(RateLimited, match="tokensPerHour"):  # still the same hour
        await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)

    prop.remaining["tokensPerHour"] = 40_000  # GA4 refilled the hour
    clock.now = datetime(2026, 1, 10, 19, 0, 1, tzinfo=UTC)
    sent = len(api.queries)
    await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)
    assert len(api.queries) > sent  # the stale observation no longer blocks; a fresh one replaced it
    assert connector.quota.remaining[DOCS_PROPERTY]["tokensPerHour"] > 4_000

    prop.remaining["tokensPerDay"] = 20_005  # the daily budget at its reserve, observed at 19:00 UTC
    await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)
    clock.now = datetime(2026, 1, 11, 7, 59, 59, tzinfo=UTC)  # 23:59:59 Pacific: the same quota day
    with pytest.raises(RateLimited, match="daily quota"):
        await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)
    prop.remaining["tokensPerDay"] = 200_000
    clock.now = datetime(2026, 1, 11, 8, 0, 1, tzinfo=UTC)  # after midnight Pacific
    await connector.pull_report_to_lake(client, writer, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW)


def test_quota_guard_forgets_each_budget_after_its_own_reset() -> None:
    guard = QuotaGuard()
    answer = {
        "propertyQuota": {
            "tokensPerDay": {"consumed": 5, "remaining": 19_000},
            "tokensPerHour": {"consumed": 5, "remaining": 3_000},
            "concurrentRequests": {"consumed": 0, "remaining": 0},
        }
    }
    guard.observe(DOCS_PROPERTY, answer, NOW)  # 18:30 UTC = 10:30 Pacific
    with pytest.raises(RateLimited, match="daily quota"):
        guard.check(DOCS_PROPERTY, NOW + timedelta(hours=1))  # the hourly one is gone, the daily one not
    with pytest.raises(RateLimited, match="daily quota"):
        guard.check(DOCS_PROPERTY, datetime(2026, 1, 11, 7, 59, tzinfo=UTC))
    guard.check(DOCS_PROPERTY, datetime(2026, 1, 11, 8, 0, tzinfo=UTC))  # midnight Pacific: all expired
    assert DOCS_PROPERTY not in guard.remaining


def test_quota_guard_without_an_answer_lets_the_first_request_through() -> None:
    guard = QuotaGuard()
    guard.check(DOCS_PROPERTY, NOW)
    guard.observe(
        DOCS_PROPERTY, {"propertyQuota": {"tokensPerDay": {"consumed": 5, "remaining": 19_000}}}, NOW
    )
    with pytest.raises(RateLimited):
        guard.check(DOCS_PROPERTY, NOW)
    guard.check(OTHER_PROPERTY, NOW)


# --- card, errors, egress ----------------------------------------------------------------------------------


async def test_discover_offers_every_property_as_a_ga4_property_binding() -> None:
    connector, _ = setup()
    parts = await connector.discover(credential_of(connector))
    assert [(p.selector_type, p.selector_value, p.label) for p in parts] == [
        ("ga4_property", DOCS_PROPERTY, f"MagicWeather - GA4 (properties/{DOCS_PROPERTY})"),
        ("ga4_property", OTHER_PROPERTY, f"PocketSky - GA4 (properties/{OTHER_PROPERTY})"),
    ]


async def test_connection_test_reads_a_report_and_the_quota() -> None:
    connector, _ = setup()
    message = (await connector.test_connection(credential_of(connector))).message
    assert message == (
        "2 GA4 property(ies) visible; reports of MagicWeather - GA4 are readable. "
        "199990 daily quota tokens left."
    )
    connector, _ = setup(forbidden=frozenset({DOCS_PROPERTY, OTHER_PROPERTY}))
    with pytest.raises(PermissionMissing, match="no GA4 property"):
        await connector.test_connection(credential_of(connector))
    connector, api = setup()
    api.forbidden = frozenset({"admin"})
    with pytest.raises(PermissionMissing, match="Viewer role"):
        await connector.test_connection(credential_of(connector))


async def test_a_property_the_key_cannot_read_names_the_viewer_role(tmp_path: Path) -> None:
    connector, api = setup()
    with pytest.raises(PermissionMissing, match="Viewer role"):
        await connector.pull_report_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(tmp_path), "399999999", EVENTS_DAILY,
            *GA4_WINDOW,
        )  # fmt: skip


@pytest.mark.parametrize(("status", "kind"), [(401, AuthError), (429, RateLimited), (500, TransientError)])
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    connector, api = setup(status=status)
    with pytest.raises(kind):
        await connector.pull_report_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(Path("/nonexistent")), DOCS_PROPERTY,
            EVENTS_DAILY, *GA4_WINDOW,
        )  # fmt: skip


async def test_a_token_not_issued_by_google_is_rejected() -> None:
    api = FakeGa4Api(properties=docs_sample())
    connector = Ga4Connector(transport=api)
    tokens = connector._tokens_for(None)
    tokens.static = "forged"
    with pytest.raises(AuthError):
        await connector.run_report(
            make_client(connector.egress_domains, api), tokens, DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW
        )


async def test_redirect_outside_the_allowlist_is_refused() -> None:
    connector, api = setup(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await connector.run_report(
            make_client(connector.egress_domains, api), connector._tokens_for(None), DOCS_PROPERTY,
            EVENTS_DAILY, *GA4_WINDOW,
        )  # fmt: skip
    assert not any("attacker" in u for u in api.seen)


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    api = FakeGa4Api(properties=docs_sample())
    out = await record(
        Ga4Connector(property_id=DOCS_PROPERTY),
        *GA4_WINDOW,
        tmp_path / "f.json",
        transport=api,
        salt=FIXED_SALT,
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        GA4_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        GA4_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(GA4_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"]["Authorization"] == "[REDACTED]" for e in committed["exchanges"])


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(GA4_FIXTURE))
    connector = Ga4Connector(property_id=DOCS_PROPERTY, now=lambda: NOW)
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *GA4_WINDOW)
    assert [d for d, _ in first] == ["2026-01-05", "2026-01-05", "2026-01-05", "2026-01-06", "2026-01-07"]
    assert await connector.pull(client, *GA4_WINDOW) == first  # T-02
    rows = await connector.run_report(
        client, connector._tokens_for(None), DOCS_PROPERTY, EVENTS_DAILY, *GA4_WINDOW
    )
    shown = [{k: (v.isoformat() if isinstance(v, date) else v) for k, v in r.items()} for r in rows]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        GA4_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GA4_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(GA4_GOLDEN.read_text(encoding="utf-8"))
