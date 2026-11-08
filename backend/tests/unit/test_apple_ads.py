# SPDX-License-Identifier: AGPL-3.0-only

"""C-10 Apple Ads (P4.12): declaration (Platform API 1.0 only), client secret JWT signing and renewal, access
token trade and renewal, ``X-AP-Context``, reports in 90-day chunks, impression share, search term popularity,
entity snapshots, audit history, ``live_get``, rate limit headers, card, error kinds.

The committed fixture (``tests/fixtures/connectors/apple_ads``, ``fixture_origin: docs``) is what the recorder
writes from the fake API's documented sample (campaign-country days of 2026-01-05..07); it is regenerated
with ``MIA_REGENERATE_FIXTURES=1``. The golden file holds the raw rows it must produce.
"""

import base64
import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest

from mia.connectors.apple_ads import API_VERSION, REPORT_STREAMS, AppleAdsConnector
from mia.connectors.apple_ads.connector import READ_ROLES, account_digits
from mia.connectors.apple_ads.entities import (
    ADGROUPS,
    AUDIT_ENTITY_TYPES,
    CAMPAIGNS,
    KEYWORDS,
    audit_body,
    countries_of,
    detail_path,
    query_body,
    query_page,
)
from mia.connectors.apple_ads.fake import (
    ADGROUP_IOS,
    ADGROUP_SKY,
    CAMPAIGN_IOS,
    CAMPAIGN_SKY,
    DOCS_ACCOUNT,
    KEYWORD_RADAR,
    KEYWORD_WEATHER,
    USER_API,
    USER_OTHER,
    FakeAccount,
    FakeAppleAdsApi,
    docs_credential,
    docs_key,
    docs_sample,
)
from mia.connectors.apple_ads.live import LiveObject, entity_fields
from mia.connectors.apple_ads.reports import (
    CAMPAIGN_COUNTRY_DAILY,
    IMPRESSION_SHARE,
    SEARCH_TERMS_DAILY,
    Account,
    popularity_weeks,
    report_page,
)
from mia.connectors.apple_ads.token import (
    CLIENT_SECRET_LIFETIME,
    AccessTokens,
    sign_client_secret,
)
from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    ConnectionLevel,
    EgressRefused,
    EntityNotFoundError,
    HttpClient,
    PermissionMissing,
    RateLimited,
    RequestRejected,
    TransientError,
    make_client,
)
from mia.connectors.base.card import CardConnector, readable_error
from mia.connectors.base.readonly import ReadOnlyTransport
from mia.connectors.base.recorder import (
    FixtureRedactor,
    RecordingTransport,
    ReplayTransport,
    fixture_document,
    fixture_leaks,
    load_fixture,
    record,
)
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
APPLE_FIXTURE = FIXTURES / "connectors" / "apple_ads" / "2026-01-05_2026-01-07.json"
APPLE_ACLS = FIXTURES / "connectors" / "apple_ads" / "acls_real_shape.json"
APPLE_ENTITIES = FIXTURES / "connectors" / "apple_ads" / "entities_query.json"
APPLE_GOLDEN = FIXTURES / "golden" / "apple_ads" / "raw_campaign_country_daily.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"apple-ads-docs-fixture"
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
LA = "America/Los_Angeles"


class Clock:
    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now


def setup(**fake: object) -> tuple[AppleAdsConnector, FakeAppleAdsApi, Clock]:
    api = FakeAppleAdsApi(accounts=[docs_sample()], **fake)  # type: ignore[arg-type]
    clock = Clock()
    return AppleAdsConnector(docs_credential(), transport=api, now=clock), api, clock


def client_for(connector: AppleAdsConnector, api: FakeAppleAdsApi) -> HttpClient:
    async def no_wait(_: float) -> None:
        return None

    return make_client(connector.egress_domains, api, sleep=no_wait)


def claims_of(secret: str) -> tuple[dict[str, object], dict[str, object]]:
    header, claims, _ = secret.split(".")

    def decode(part: str) -> dict[str, object]:
        decoded: dict[str, object] = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return decoded

    return decode(header), decode(claims)


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_an_account_level_platform_api_ads_source() -> None:
    connector = connector_by_id("apple_ads")
    assert isinstance(connector, AppleAdsConnector)
    assert isinstance(connector, CardConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.ADS,
        AuthType.JWT_ES256,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    assert API_VERSION == "v1"  # Platform API 1.0 only (D-14): no Campaign Management API v5 path
    assert spec.egress_domains == frozenset({"api.ads.apple.com", "appleid.apple.com"})
    assert spec.auth.credential_schema["required"] == [
        "client_id",
        "team_id",
        "key_id",
        "private_key",
        "ad_account_id",
    ]
    assert spec.auth.credential_schema["properties"]["private_key"]["writeOnly"] is True
    assert set(spec.rate_limit.quota_headers) == {"RateLimit-Limit", "RateLimit-Remaining", "RateLimit-Reset"}
    assert [s.name for s in spec.streams] == [
        "campaign_country_daily",
        "search_terms_daily",
        "impression_share",
        "search_term_popularity",
        "campaigns",
        "adgroups",
        "keywords",
        "audit_history",
    ]
    for name in ("campaign_country_daily", "search_terms_daily"):
        declared = spec.stream(name)
        assert (declared.cursor, declared.max_window_days, declared.restatement_days) == (
            Cursor.DATE_WINDOW,
            90,
            7,
        )
        assert (declared.replacement.mode, declared.replacement.scope) == (
            ReplacementMode.REPLACE_SCOPE,
            ("account", "source_date"),
        )
    assert spec.stream("impression_share").max_window_days == 30
    assert spec.stream("audit_history").backfill_depth_days == 180  # Apple keeps 6 months
    for name in ("campaigns", "adgroups", "keywords"):
        assert spec.stream(name).replacement.mode is ReplacementMode.KEYED_UPSERT


def test_declared_rules_match_the_demo_streams() -> None:
    from mia.cli import version_rules
    from mia.demo.generator import VERSION_RULES

    rules = version_rules()
    for name in ("campaign_country_daily", "campaigns"):
        ours, demo = rules[("apple_ads", name)], VERSION_RULES[("apple_ads", name)]
        assert (ours.mode, ours.scope, ours.key) == (demo.mode, demo.scope, demo.key)


def test_no_campaign_management_v5_path_exists() -> None:
    source = Path(__file__).resolve().parents[2] / "mia" / "connectors" / "apple_ads"
    for path in source.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "api.searchads.apple.com" not in text
        assert "/api/v5" not in text


@pytest.mark.parametrize("value", ["", "abc", "12-34", "1" * 21])
def test_a_malformed_ad_account_id_is_an_auth_error(value: str) -> None:
    with pytest.raises(AuthError, match="digits"):
        account_digits(value)


# --- client secret and access tokens ------------------------------------------------------------------------


def test_the_client_secret_is_an_es256_jwt_for_apple_id() -> None:
    secret, expires = sign_client_secret("SEARCHADS.c", "SEARCHADS.t", "kid-1", docs_key(), NOW)
    header, claims = claims_of(secret)
    assert header == {"alg": "ES256", "kid": "kid-1", "typ": "JWT"}
    assert claims == {
        "sub": "SEARCHADS.c",
        "iss": "SEARCHADS.t",
        "aud": "https://appleid.apple.com",
        "iat": int(NOW.timestamp()),
        "exp": int((NOW + CLIENT_SECRET_LIFETIME).timestamp()),
    }
    assert expires - NOW < timedelta(days=180)


def test_the_client_secret_is_renewed_before_it_expires() -> None:
    clock = Clock()
    tokens = AccessTokens.from_credential(docs_credential(), clock)
    first = tokens.client_secret()
    assert tokens.client_secret() == first
    clock.now += CLIENT_SECRET_LIFETIME - timedelta(minutes=30)
    renewed = tokens.client_secret()
    assert renewed != first
    assert claims_of(renewed)[1]["iat"] == int(clock.now.timestamp())
    assert tokens.client_secret_expires_at == clock.now + CLIENT_SECRET_LIFETIME
    assert "BEGIN" not in repr(tokens)


def test_a_credential_without_its_parts_or_with_an_rsa_key_is_an_auth_error() -> None:
    with pytest.raises(AuthError, match="client ID, team ID, key ID"):
        AccessTokens.from_credential({**docs_credential(), "key_id": ""}, Clock())
    with pytest.raises(AuthError, match="private key"):
        AccessTokens.from_credential({**docs_credential(), "private_key": "not a key"}, Clock())


async def test_the_access_token_is_traded_once_and_again_near_expiry() -> None:
    connector, api, clock = setup()
    client = client_for(connector, api)
    await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert api.token_requests == 1
    clock.now += timedelta(minutes=56)  # less than 5 minutes of the hour left
    await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert api.token_requests == 2


async def test_a_refused_access_token_is_traded_anew_once() -> None:
    connector, api, _ = setup()
    client = client_for(connector, api)
    await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    api.revoke()
    rows = await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert len(rows) == 5
    assert api.token_requests == 2


async def test_an_unknown_client_or_a_foreign_key_is_an_auth_error_naming_the_fix() -> None:
    from cryptography.hazmat.primitives.asymmetric import ec

    connector, api, _ = setup()
    api.public_keys = {k: (t, kid, ec.generate_private_key(ec.SECP256R1()).public_key())
                       for k, (t, kid, _) in api.public_keys.items()}  # fmt: skip
    with pytest.raises(AuthError, match="invalid_client"):
        await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)


async def test_every_call_carries_the_ad_account_context() -> None:
    connector, api, _ = setup()
    await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    api_headers = [h for h, u in zip(api.headers_seen, api.seen, strict=True) if "api.ads.apple.com" in u]
    assert api_headers
    assert all(h["X-AP-Context"] == f"adAccountId={DOCS_ACCOUNT}" for h in api_headers)
    assert all(h["Authorization"].startswith("Bearer fake-access-") for h in api_headers)
    assert all(f"api.ads.apple.com/{API_VERSION}/" in u for u in api.seen if "api.ads.apple.com" in u)


# --- reports ---------------------------------------------------------------------------------------------


async def test_campaign_country_rows_carry_apples_spend_taps_and_installs() -> None:
    connector, api, _ = setup()
    rows = await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    first = rows[0]
    assert (first["source_date"], first["campaign_id"], first["country"], first["source_tz"]) == (
        date(2026, 1, 5),
        CAMPAIGN_IOS,
        "TR",
        LA,
    )
    us = rows[1]
    assert (us["spend"], us["currency"], us["impressions"], us["clicks"]) == (
        Decimal("30.500000000"),
        "USD",
        1200,
        60,
    )
    assert (us["installs_reported"], us["tap_installs"], us["view_installs"]) == (20, 18, 2)
    assert (us["new_downloads"], us["redownloads"]) == (17, 3)
    assert rows[-1]["installs_reported"] is None  # Apple reported none: never a computed zero
    [(_, body)] = [b for b in api.bodies_seen if b[0] == "reports/apps/campaigns/query"][:1]
    assert body["timeRange"] == {"start": "2026-01-05", "end": "2026-01-07", "timeZone": "ORTZ",
                                 "granularity": "DAILY"}  # fmt: skip
    assert (body["groupBy"], body["sorting"]) == (["countryOrRegion"], [{"field": "id", "order": "ASC"}])


async def test_reports_page_through_every_row() -> None:
    connector, api, _ = setup(page_size=1)
    rows = await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert len(rows) == 5
    offsets = [b["pagination"]["offset"] for p, b in api.bodies_seen if p.endswith("campaigns/query")]
    assert offsets == [0, 1, 2]


async def test_a_long_window_is_cut_into_90_day_requests(tmp_path: Path) -> None:
    connector, api, _ = setup()
    writer = LakeWriter(tmp_path / "lake")
    records = await connector.pull_window_to_lake(
        client_for(connector, api), writer, CAMPAIGN_COUNTRY_DAILY, date(2025, 7, 1), date(2026, 1, 7)
    )
    spans = [
        (b["timeRange"]["start"], b["timeRange"]["end"])
        for p, b in api.bodies_seen
        if p.endswith("campaigns/query") and b["pagination"]["offset"] == 0
    ]
    assert spans == [("2025-07-01", "2025-09-28"), ("2025-09-29", "2025-12-27"), ("2025-12-28", "2026-01-07")]
    assert [r.status for r in records] == ["empty", "empty", "written"]  # empty windows still replace
    with pytest.raises(ValueError, match="90 days"):
        await connector.read(
            client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, date(2025, 1, 1), date(2025, 6, 1)
        )


async def test_an_empty_window_still_replaces_its_days(tmp_path: Path) -> None:
    connector, api, _ = setup()
    writer = LakeWriter(tmp_path / "lake")
    [record] = await connector.pull_window_to_lake(
        client_for(connector, api), writer, CAMPAIGN_COUNTRY_DAILY, date(2025, 3, 1), date(2025, 3, 3)
    )
    assert (record.rows, record.window_start, record.window_end) == (0, date(2025, 3, 1), date(2025, 3, 3))


def test_backfill_runs_newest_first_from_the_last_90_days() -> None:
    connector = AppleAdsConnector()
    plan = connector.backfill_plan("campaign_country_daily", date(2026, 1, 7))
    assert plan[0] == (date(2025, 10, 10), date(2026, 1, 7))
    assert plan[1][1] == date(2025, 10, 9)
    assert all((b - a).days + 1 <= 90 for a, b in plan)
    assert plan[-1][0] == date(2026, 1, 7) - timedelta(days=730)


async def test_search_terms_keep_keyword_term_and_apples_low_volume_bucket() -> None:
    connector, api, _ = setup()
    rows = await connector.read(client_for(connector, api), SEARCH_TERMS_DAILY, *WINDOW)
    keys = ("adgroup_id", "keyword_id", "keyword", "match_type", "search_term_text", "taps")
    assert [tuple(r[k] for k in keys) for r in rows] == [
        (ADGROUP_IOS, KEYWORD_WEATHER, "weather app", "EXACT", None, 20),
        (ADGROUP_IOS, KEYWORD_WEATHER, "weather app", "EXACT", "weather app", 40),
        (ADGROUP_SKY, None, None, None, "sky map", 9),
    ]  # fmt: skip
    assert all(r["source_tz"] == LA for r in rows)


async def test_search_terms_are_one_query_per_campaign_with_metrics_in_the_window() -> None:
    # P11.21: the real API refuses a search term report without a campaignId filter, with IN or an id sort
    connector, api, _ = setup()
    await connector.read(client_for(connector, api), SEARCH_TERMS_DAILY, *WINDOW)
    asked = [b for p, b in api.bodies_seen if p == "reports/apps/searchterms/query"]
    assert [b["filters"] for b in asked] == [
        [{"field": "campaignId", "operator": "EQUALS", "value": [CAMPAIGN_IOS]}],
        [{"field": "campaignId", "operator": "EQUALS", "value": [CAMPAIGN_SKY]}],
    ]
    assert all("sorting" not in b and b["timeRange"]["timeZone"] == "ORTZ" for b in asked)
    [(_, found)] = [(p, b) for p, b in api.bodies_seen if p == "reports/apps/campaigns/query"]
    assert "granularity" not in found["timeRange"]  # the campaigns of the window, no days
    assert "groupBy" not in found


async def test_reports_send_the_real_body_and_read_result_rows_with_their_total() -> None:
    # P11.21 regression: the v5 body (startTime, selector) is HTTP 400 and the answer is result.rows
    connector, api, _ = setup(page_size=2)
    rows = await connector.read(client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert len(rows) == 5
    for _, body in api.bodies_seen:
        assert not {"startTime", "endTime", "selector", "granularity", "timeZone"} & set(body)
        assert set(body["pagination"]) == {"offset", "pageSize"}
    with pytest.raises(RequestRejected, match="HTTP 400"):
        await connector.report_query(
            client_for(connector, api), "reports/apps/campaigns/query",
            lambda o, n: {"startTime": "2026-01-05", "selector": {"pagination": {"offset": o}}}, 10,
        )  # fmt: skip


def test_a_report_page_reads_result_rows_and_the_total_count() -> None:
    rows = [{"metadata": {"id": 1}}]
    assert report_page({"result": {"rows": rows}, "pagination": {"totalCount": 3}}, "q") == (rows, 3)
    assert report_page({"result": {}, "pagination": {"offset": 0, "pageSize": 0, "totalCount": 0}}, "q") == (
        [],
        0,
    )
    assert report_page({"result": {"rows": rows}, "pagination": {"offset": 0, "pageSize": 1}}, "q") == (
        rows,
        None,
    )
    with pytest.raises(BadResponse, match="no result"):
        report_page({"data": {"reportingDataResponse": {"row": rows}}}, "q")  # the v5 envelope
    with pytest.raises(BadResponse, match="not a list"):
        report_page({"result": {"rows": [1]}}, "q")


async def test_a_day_apple_reports_nothing_for_is_not_a_raw_row() -> None:
    # the real account lists every day of the window; a day without metrics carries only its date
    connector, api, _ = setup()
    rows = await connector.read(
        client_for(connector, api), CAMPAIGN_COUNTRY_DAILY, date(2026, 1, 1), date(2026, 1, 9)
    )
    assert len(rows) == 5
    assert {r["source_date"] for r in rows} == {date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7)}


async def test_impression_share_is_apples_utc_range_in_30_day_requests(tmp_path: Path) -> None:
    connector, api, _ = setup()
    rows = await connector.read(client_for(connector, api), IMPRESSION_SHARE, *WINDOW)
    first = rows[0]
    assert (first["adam_id"], first["search_term"], str(first["share_low"]), str(first["share_high"]),
            first["rank"], first["search_popularity"], first["source_tz"]) == (
        "1500000001", "weather app", "0.210000000", "0.210000000", "1", 4, "UTC")  # fmt: skip
    assert [
        (str(r["share_low"]), str(r["share_high"])) for r in rows if r["search_term"] == "rain radar"
    ] == [
        ("0.910000000", "1.000000000")  # Apple's above-90% bucket, as Apple encodes it
    ]
    [(_, body)] = [
        (p, b) for p, b in api.bodies_seen if "impression-share" in p and b["pagination"]["offset"] == 0
    ]
    assert body["filters"] == [
        {"field": "promotedObjectId", "operator": "IN", "value": ["1500000001", "1500000003"]}
    ]
    assert body["timeRange"] == {
        "start": "2026-01-05",
        "end": "2026-01-07",
        "timeZone": "UTC",
        "granularity": "DAILY",
    }
    assert body["options"] == {"impressionShareReportType": "FIRST_SLOT"}
    await connector.pull_window_to_lake(
        client_for(connector, api), LakeWriter(tmp_path / "lake"), IMPRESSION_SHARE, date(2025, 12, 1),
        date(2026, 1, 7),
    )  # fmt: skip
    spans = [
        (b["timeRange"]["start"], b["timeRange"]["end"])
        for p, b in api.bodies_seen
        if "impression-share" in p and b["pagination"]["offset"] == 0
    ]
    assert spans == [
        ("2026-01-05", "2026-01-07"),
        ("2025-12-31", "2026-01-07"),
    ]  # no app active before 2026-01-05
    found = [b["timeRange"] for p, b in api.bodies_seen if p == "reports/apps/campaigns/query"]
    assert all(t["timeZone"] == "UTC" for t in found)  # the apps of the UTC window


async def test_popularity_is_read_per_country_and_week_on_the_real_shape() -> None:
    connector, api, _ = setup()
    rows = await connector.read_popularity(client_for(connector, api), date(2026, 1, 4), date(2026, 1, 17))
    asked = [b for p, b in api.bodies_seen if "popularity" in p]
    assert [(b["filters"][0]["value"], b["timeRange"]["start"], b["timeRange"]["end"]) for b in asked] == [
        (["GB"], "2026-01-04", "2026-01-10"), (["GB"], "2026-01-11", "2026-01-17"),
        (["TR"], "2026-01-04", "2026-01-10"), (["TR"], "2026-01-11", "2026-01-17"),
        (["US"], "2026-01-04", "2026-01-10"), (["US"], "2026-01-11", "2026-01-17"),
    ]  # fmt: skip
    assert asked[0]["fields"] == ["rankInGenre", "searchPopularity1to100", "searchPopularity1to5"]
    assert asked[0]["timeRange"]["granularity"] == "WEEKLY_SUN_SAT"
    assert [(r["source_date"], r["period_end"], r["country"], r["genre"], r["search_term"], r["rank"],
             r["popularity_1_5"], r["popularity_1_100"]) for r in rows] == [
        (date(2026, 1, 4), date(2026, 1, 10), "GB", "EDUCATION", "sky map", 3, 3, 40),
        (date(2026, 1, 4), date(2026, 1, 10), "TR", "PRODUCTIVITY_UTILITIES", "hava durumu", 1, 5, 90),
        (date(2026, 1, 4), date(2026, 1, 10), "US", "PRODUCTIVITY_UTILITIES", "rain radar", 2, 4, 61),
        (date(2026, 1, 4), date(2026, 1, 10), "US", "PRODUCTIVITY_UTILITIES", "weather app", 1, 5, 88),
        (date(2026, 1, 11), date(2026, 1, 17), "US", "PRODUCTIVITY_UTILITIES", "weather app", 1, 5, 87),
    ]  # fmt: skip


async def test_popularity_pages_until_a_short_page_without_a_total(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mia.connectors.apple_ads.connector.POPULARITY_PAGE", 1)
    connector, api, _ = setup(page_size=1000)
    rows = await connector.read_popularity(client_for(connector, api), date(2026, 1, 4), date(2026, 1, 10))
    assert len(rows) == 4
    us = [
        b["pagination"]["offset"]
        for p, b in api.bodies_seen
        if "popularity" in p and b["filters"][0]["value"] == ["US"]
    ]
    assert us == [0, 1, 2]  # one row asked a page: the empty third page ends the week


def test_popularity_weeks_are_the_sundays_of_the_window() -> None:
    assert popularity_weeks(date(2026, 1, 5), date(2026, 1, 7)) == []
    assert popularity_weeks(date(2026, 1, 4), date(2026, 1, 4)) == [date(2026, 1, 4)]
    assert popularity_weeks(date(2026, 1, 1), date(2026, 1, 28)) == [
        date(2026, 1, 4), date(2026, 1, 11), date(2026, 1, 18), date(2026, 1, 25)
    ]  # fmt: skip


# --- entities, audit history, live_get --------------------------------------------------------------------


async def test_snapshots_carry_budgets_bids_and_countries_across_pages() -> None:
    connector, api, _ = setup(page_size=1)
    client = client_for(connector, api)
    campaigns = await connector.read_entities(client, CAMPAIGNS)
    assert [(c["campaign_id"], str(c["daily_budget"]), c["countries_json"], c["promoted_app_ref"])
            for c in campaigns] == [(CAMPAIGN_IOS, "50.000000000", '["TR","US"]', "1500000001"),
                                    (CAMPAIGN_SKY, "10.000000000", '["GB"]', "1500000003")]  # fmt: skip
    adgroups = await connector.read_entities(client, ADGROUPS)
    assert [
        (a["adgroup_id"], a["bid_strategy"], str(a["default_bid"]), a["search_match"]) for a in adgroups
    ] == [
        (ADGROUP_IOS, "MANUAL_CPT", "1.500000000", False),
        (ADGROUP_SKY, "MAX_CONVERSIONS", "1.000000000", True),
    ]
    keywords = await connector.read_entities(client, KEYWORDS)
    assert [(k["keyword_id"], k["bid"]) for k in keywords] == [
        (KEYWORD_WEATHER, Decimal("2.100000000")),
        ("1300000002", None),
    ]
    assert json.loads(keywords[0]["config_json"])["text"] == "weather app"


PROBED_CAMPAIGN: dict[str, Any] = {
    "id": 1100000101, "name": "Probe", "status": "ENABLED", "promotedObjectId": 1500000101,
    "dailyBudget": {"value": {"amount": "25.5", "currency": "EUR"}},
    "targeting": {"countryOrRegion": {"include": ["de", "AT"]}},
}  # fmt: skip
PROBED_ADGROUP: dict[str, Any] = {
    "id": 1200000101, "campaignId": 1100000101, "name": "Probe exact", "status": "ENABLED",
    "bidStrategy": {"bidStrategyType": "MANUAL_CPT", "bidStrategyGoal": None,
                    "bid": {"amount": "0.75", "currency": "EUR"}},
}  # fmt: skip
PROBED_KEYWORD: dict[str, Any] = {
    "id": 1300000101, "adGroupId": 1200000101, "campaignId": 1100000101, "text": "budget planner",
    "matchType": "EXACT", "status": "ACTIVE", "bid": {"amount": "1.10", "currency": "EUR"},
}  # fmt: skip


def test_entities_parse_the_probed_platform_api_shape() -> None:
    # P11.25 (P11-R0-2): campaigns carry promotedObjectId, dailyBudget.value and targeting.countryOrRegion,
    # ad groups their bid in bidStrategy.bid (an object, not a scalar), keywords their bid in bid
    account = Account("4000001", "Probe", "USD", LA)
    campaign = CAMPAIGNS.parse(PROBED_CAMPAIGN, account)
    assert (campaign["promoted_app_ref"], str(campaign["daily_budget"]), campaign["currency"],
            campaign["countries_json"]) == ("1500000101", "25.500000000", "EUR", '["AT","DE"]')  # fmt: skip
    adgroup = ADGROUPS.parse(PROBED_ADGROUP, account)
    assert (
        adgroup["bid_strategy"],
        str(adgroup["default_bid"]),
        adgroup["currency"],
        adgroup["cpa_goal"],
    ) == (
        "MANUAL_CPT",
        "0.750000000",
        "EUR",
        None,
    )
    keyword = KEYWORDS.parse(PROBED_KEYWORD, account)
    assert (str(keyword["bid"]), keyword["currency"]) == ("1.100000000", "EUR")
    assert countries_of(PROBED_CAMPAIGN) == ["AT", "DE"]
    # live_get reads the same fields (read-back and staleness of the write engine)
    live = entity_fields("campaign", PROBED_CAMPAIGN, "USD")
    assert (str(live["daily_budget"]), live["currency"], live["countries"], live["adam_id"]) == (
        "25.500000000",
        "EUR",
        ["AT", "DE"],
        "1500000101",
    )
    group = entity_fields(
        "adgroup", PROBED_ADGROUP, "USD", LiveObject(PROBED_ADGROUP, keywords=[PROBED_KEYWORD])
    )
    assert (group["bid_strategy"], str(group["default_bid"]), group["keyword_bids_ignored"]) == (
        "MANUAL_CPT",
        "0.750000000",
        False,
    )
    assert group["keyword:EXACT:budget planner"] == {"status": "ACTIVE", "bid": Decimal("1.100000000")}
    word = entity_fields("keyword", PROBED_KEYWORD, "USD", LiveObject(PROBED_KEYWORD, adgroup=PROBED_ADGROUP))
    assert (str(word["bid"]), word["currency"], word["adgroup_bid_strategy"]) == (
        "1.100000000",
        "EUR",
        "MANUAL_CPT",
    )
    smart = {**PROBED_ADGROUP, "bidStrategy": {"bidStrategyType": "MAX_CONVERSIONS"}}
    assert entity_fields("adgroup", smart, "USD")["keyword_bids_ignored"] is True
    with pytest.raises(BadResponse, match=r"bidStrategy\.bid"):
        ADGROUPS.parse({**PROBED_ADGROUP, "bidStrategy": {"bid": "0.75"}}, account)


def test_the_fake_sample_is_in_the_probed_shape() -> None:
    # P11.25: the fake and entities_query.json follow the real account, none of the legacy fields remain
    sample = docs_sample()
    legacy = {"adamId", "dailyBudgetAmount", "countriesOrRegions", "defaultBidAmount", "bidAmount"}
    for row in [*sample.campaigns, *sample.adgroups, *sample.keywords]:
        assert not legacy & set(row), row
    assert all(isinstance(a["bidStrategy"], dict) for a in sample.adgroups)
    assert all("promotedObjectId" in c and "targeting" in c for c in sample.campaigns)


async def test_entities_are_read_through_post_query_in_the_result_envelope() -> None:
    # P11.20: the real Platform API answers GET /v1/campaigns with 404; lists are POST /v1/<entity>/query
    connector, api, _ = setup(page_size=1)
    client = client_for(connector, api)
    for stream in (CAMPAIGNS, ADGROUPS, KEYWORDS):
        await connector.read_entities(client, stream)
    api_urls = [u.split(f"/{API_VERSION}/", 1)[1] for u in api.seen if "api.ads.apple.com" in u]
    assert not [u for u in api_urls if u.split("?")[0] in ("campaigns", "adgroups", "keywords")]
    queries = [(p, b) for p, b in api.bodies_seen if p.endswith("/query")]
    assert {p for p, _ in queries} == {"campaigns/query", "adgroups/query", "keywords/query"}
    for _, body in queries:
        # P11 review r1: the real account refuses sortOrder and a filter's values (HTTP 400)
        assert body["sorting"] == [{"field": "id", "order": "ASC"}]
        assert set(body["pagination"]) == {"offset", "pageSize", "fetchTotalCount"}
        assert body["pagination"]["fetchTotalCount"] is True
    # page by page (the fake serves one object a page) until Apple's totalCount
    assert [b["pagination"]["offset"] for p, b in queries if p == "campaigns/query"] == [0, 1]
    # keywords: one query per ad group, each with its adGroupId filter
    keyword_filters = [b["filters"] for p, b in queries if p == "keywords/query"]
    assert {json.dumps(f) for f in keyword_filters} == {
        json.dumps([{"field": "adGroupId", "operator": "EQUALS", "value": [int(ADGROUP_IOS)]}]),
        json.dumps([{"field": "adGroupId", "operator": "EQUALS", "value": [int(ADGROUP_SKY)]}]),
    }


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"sorting": [{"field": "id", "sortOrder": "ASCENDING"}]}, "sortOrder"),
        ({"filters": [{"field": "campaignId", "operator": "EQUALS", "values": [1]}]}, "values"),
    ],
)
async def test_the_fake_refuses_the_entity_query_keys_the_real_account_refused(
    change: dict[str, Any], field: str
) -> None:
    # P11 review r1: the real account answers sortOrder and values with HTTP 400 REQUEST_UNRECOGNIZED_PROPERTY
    connector, api, _ = setup()
    client = client_for(connector, api)
    body = {**query_body(0, 10), **change}
    with pytest.raises(RequestRejected) as refused:
        await connector.call(client, "POST", "campaigns/query", body=body)
    assert refused.value.status == 400
    answer = json.dumps(refused.value.body)
    assert "REQUEST_UNRECOGNIZED_PROPERTY" in answer
    assert f"[{field}]" in answer


async def test_a_campaigns_negative_keywords_are_asked_with_a_null_ad_group() -> None:
    # P11 review r1: negative-keywords/query needs an adGroupId condition (real account, HTTP 400);
    # a campaign's own negatives are campaignId EQUALS plus adGroupId IS_NULL
    connector, api, _ = setup()
    client = client_for(connector, api)
    with pytest.raises(RequestRejected) as refused:
        await connector.query(client, "negative-keywords", [("campaignId", "EQUALS", [int(CAMPAIGN_IOS)])])
    assert refused.value.status == 400
    assert "adGroupId condition is required" in json.dumps(refused.value.body)
    campaign = await connector.live_get(f"campaign/{CAMPAIGN_IOS}", client)
    assert campaign.fields["negative_keyword:BROAD:free weather"] == "ACTIVE"
    assert "negative_keyword:EXACT:weather news" not in campaign.fields
    asked = [b["filters"] for p, b in api.bodies_seen if p == "negative-keywords/query"]
    assert asked[-1] == [
        {"field": "campaignId", "operator": "EQUALS", "value": [int(CAMPAIGN_IOS)]},
        {"field": "adGroupId", "operator": "IS_NULL"},
    ]


async def test_the_fake_refuses_list_gets_and_keyword_queries_without_an_ad_group() -> None:
    connector, api, _ = setup()
    client = client_for(connector, api)
    with pytest.raises(RequestRejected) as missing:
        await connector.call(client, "GET", "campaigns")
    assert missing.value.status == 404
    with pytest.raises(RequestRejected) as unfiltered:
        await connector.query(client, "keywords")
    assert unfiltered.value.status == 400


def test_a_query_page_reads_result_and_its_total() -> None:
    rows = [{"id": 1}, {"id": 2}]
    assert query_page({"result": rows, "pagination": {"totalCount": 7}}, "q") == (rows, 7)
    assert query_page({"result": {"data": rows, "pagination": {"totalResults": 2}}}, "q") == (rows, 2)
    assert query_page({"result": None}, "q") == ([], None)
    with pytest.raises(BadResponse, match="no result"):
        query_page({"data": rows}, "q")  # the old Campaign Management envelope
    with pytest.raises(BadResponse, match="not a list"):
        query_page({"result": [1, 2]}, "q")


async def test_paging_without_a_total_stops_at_a_short_page() -> None:
    connector, api, _ = setup()
    answers = iter([{"result": [{"id": n} for n in range(1000)]}, {"result": [{"id": 1000}]}])

    async def answer(*_: object, **__: object) -> dict[str, Any]:
        return next(answers)

    connector.call = answer  # type: ignore[method-assign]
    assert len(await connector.query(client_for(connector, api), "campaigns")) == 1001


async def test_an_empty_page_short_of_the_total_fails_the_report_entity_and_audit_reads() -> None:
    # P11.27: one row a page, then an empty page while totalCount still counts every row
    connector, api, _ = setup(page_size=1, serve_until=1)
    client = client_for(connector, api)
    with pytest.raises(TransientError, match="campaigns/query: an empty page after 1 of the 3 rows"):
        await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    with pytest.raises(TransientError, match="campaigns/query: an empty page after 1 of the 2 rows"):
        await connector.query(client, "campaigns")
    with pytest.raises(TransientError, match="change-history/query: an empty page after 1 of the 4 rows"):
        await connector.read_audit(client, *WINDOW)


async def test_a_short_read_is_not_published_and_keeps_the_stored_window(tmp_path: Path) -> None:
    # P11.27: a replace_scope window read short of Apple's total must not replace the stored rows (V-02)
    connector, api, _ = setup(page_size=1)
    writer = LakeWriter(tmp_path / "lake")
    [first] = await connector.pull_window_to_lake(
        client_for(connector, api), writer, CAMPAIGN_COUNTRY_DAILY, *WINDOW
    )
    assert (first.status, first.rows) == ("written", 5)
    files = sorted((tmp_path / "lake").rglob("*.parquet"))
    api.serve_until = 1
    with pytest.raises(TransientError):
        await connector.pull_window_to_lake(
            client_for(connector, api), writer, CAMPAIGN_COUNTRY_DAILY, *WINDOW
        )
    assert sorted((tmp_path / "lake").rglob("*.parquet")) == files


async def test_a_total_is_read_past_short_pages_until_it_is_reached() -> None:
    # P11.27: with a total, a short page is not the end; only reaching totalCount is
    connector, api, _ = setup()
    answers = iter([
        {"result": [{"id": 1}], "pagination": {"totalCount": 3}},
        {"result": [{"id": 2}, {"id": 3}], "pagination": {"totalCount": 3}},
    ])  # fmt: skip

    async def answer(*_: object, **__: object) -> dict[str, Any]:
        return next(answers)

    connector.call = answer  # type: ignore[method-assign]
    assert len(await connector.query(client_for(connector, api), "campaigns")) == 3


async def test_entity_fixture_is_the_recorded_query_exchange_of_the_documented_sample() -> None:
    # P11.20: the fixture follows the query shape; it is recorded through the read-only guard, which
    # lets the entity queries pass and would refuse any write
    api = FakeAppleAdsApi(accounts=[docs_sample()], page_size=1000)
    recording = RecordingTransport(api, FixtureRedactor(salt=FIXED_SALT))
    connector = AppleAdsConnector()
    client = make_client(connector.egress_domains, ReadOnlyTransport(recording, "apple_ads"))
    recorded = [await connector.read_entities(client, s) for s in (CAMPAIGNS, ADGROUPS, KEYWORDS)]
    document = {**fixture_document("apple_ads", recording.exchanges), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        APPLE_ENTITIES.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(APPLE_ENTITIES)
    assert committed == document
    assert fixture_leaks(committed) == []
    urls = [e["request"]["url"].split(f"/{API_VERSION}/", 1)[1] for e in committed["exchanges"]]
    assert {u for u in urls if u.endswith("/query")} == {
        "campaigns/query",
        "adgroups/query",
        "keywords/query",
    }
    assert all("result" in e["response"]["json"] for e in committed["exchanges"])
    replay = AppleAdsConnector()
    replay_client = make_client(replay.egress_domains, ReplayTransport(committed))
    assert [await replay.read_entities(replay_client, s) for s in (CAMPAIGNS, ADGROUPS, KEYWORDS)] == recorded


async def test_a_snapshot_is_one_pull_and_an_unchanged_one_writes_no_file(tmp_path: Path) -> None:
    connector, api, _ = setup()
    writer = LakeWriter(tmp_path / "lake")
    client = client_for(connector, api)
    first = await connector.pull_snapshot_to_lake(client, writer, CAMPAIGNS)
    assert (first.status, first.rows) == ("written", 2)
    assert (await connector.pull_snapshot_to_lake(client, writer, CAMPAIGNS)).status == "unchanged"
    [path] = (tmp_path / "lake").rglob("*.parquet")
    assert pq.read_table(path).column("campaign_id").to_pylist() == [CAMPAIGN_IOS, CAMPAIGN_SKY]


async def test_audit_history_is_read_by_account_days_one_row_per_changed_field() -> None:
    # P11.22: the change history query of the window, then each changed object's detail for its fields
    connector, api, _ = setup()
    rows = await connector.read_audit(client_for(connector, api), date(2026, 1, 6), date(2026, 1, 6))
    assert [
        (r["object_type"], r["object_id"], r["field"], r["old_value"], r["new_value"], r["actor"])
        for r in rows
    ] == [
        ("Keyword", KEYWORD_WEATHER, "bidAmount.amount", "1.8", "2.1", USER_API),
        ("Keyword", KEYWORD_RADAR, "status", "ENABLED", "PAUSED", USER_API),
        ("AdGroup", ADGROUP_SKY, "bidStrategy.bidStrategyType", "MANUAL_CPT", "MAX_CONVERSIONS", USER_OTHER),
        ("AdGroup", ADGROUP_SKY, "status", "ENABLED", "PAUSED", USER_OTHER),
    ]
    sky = rows[2]
    assert sky["source_date"] == date(2026, 1, 6)  # 07:30 UTC on 01-07 is 23:30 on 01-06 in LA
    assert sky["effective_at"] == datetime(2026, 1, 7, 7, 30, tzinfo=UTC)  # no offset in Apple's answer: UTC
    assert (sky["campaign_id"], sky["adgroup_id"], sky["operation"], sky["actor_source"]) == (
        CAMPAIGN_SKY, ADGROUP_SKY, "UPDATE", "CUSTOMER"
    )  # fmt: skip
    assert sky["change_id"] == f"AdGroup.{ADGROUP_SKY}.0a000001-0000-4000-8000-000000000003"
    [(_, body)] = [b for b in api.bodies_seen if b[0] == "change-history/query"]
    assert body == {
        "filters": [
            {"field": "eventTime", "operator": "BETWEEN",
             "value": ["2026-01-06T08:00:00.000Z", "2026-01-07T07:59:59.999Z"]},
            {"field": "entityType", "operator": "IN", "value": list(AUDIT_ENTITY_TYPES)},
        ],
        "sorting": [{"field": "eventTime", "order": "ASC"}],
        "pagination": {"offset": 0, "pageSize": 1000},
    }  # fmt: skip
    # one detail per changed object of the window's events, none for an event outside the account day
    details = [u.split("/v1/", 1)[1] for u in api.seen if "/v1/change-history/" in u and "query" not in u]
    assert details == [
        f"change-history/Keyword.{KEYWORD_WEATHER}.0a000001-0000-4000-8000-000000000002",
        f"change-history/Keyword.{KEYWORD_RADAR}.0a000001-0000-4000-8000-000000000002",
        f"change-history/AdGroup.{ADGROUP_SKY}.0a000001-0000-4000-8000-000000000003",
    ]


async def test_audit_values_parents_and_objects_without_fields_follow_the_real_shape() -> None:
    connector, api, _ = setup()
    rows = await connector.read_audit(client_for(connector, api), date(2026, 1, 7), date(2026, 1, 9))
    by_field = {(r["object_type"], r["field"]): r for r in rows}
    negative = by_field[("NegativeKeyword", "text")]
    # a campaign-level negative keyword: Apple writes adGroupId "0"; a created field had no old value
    parents = (negative["campaign_id"], negative["adgroup_id"])
    values = (negative["old_value"], negative["new_value"])
    assert (*parents, *values) == (CAMPAIGN_IOS, None, None, "free weather")
    countries = by_field[("NegativeKeyword", "targeting.countryOrRegion.include")]
    assert countries["new_value"] == '["TR","US"]'  # several values: a JSON list
    deleted = by_field[("Ad", None)]  # a detail without changed fields is one row with field NULL
    assert (deleted["operation"], deleted["old_value"], deleted["new_value"]) == ("DELETE", None, None)


async def test_the_audit_query_pages_until_apples_total_and_refuses_odd_detail_ids() -> None:
    connector, api, _ = setup(page_size=1)
    rows = await connector.read_audit(client_for(connector, api), *WINDOW)
    assert len({r["change_id"] for r in rows}) == 5  # 4 events, 5 changed objects, one per page
    assert [b["pagination"]["offset"] for p, b in api.bodies_seen if p == "change-history/query"] == [
        0, 1, 2, 3
    ]  # fmt: skip
    with pytest.raises(BadResponse, match="detailId"):
        detail_path("Campaign.1/../../acls")
    assert detail_path("Campaign.1.0a-b") == "change-history/Campaign.1.0a-b"


async def test_the_old_audit_body_is_refused_like_on_the_real_api() -> None:
    connector, api, _ = setup()
    client = client_for(connector, api)
    with pytest.raises(RequestRejected) as missing:
        await connector.call(client, "POST", "change-history/query", body={"pagination": {"offset": 0}})
    assert missing.value.status == 400
    crossing = audit_body(datetime(2026, 1, 6, tzinfo=UTC), datetime(2026, 1, 7, tzinfo=UTC), 0, 10)
    crossing["filters"][1]["value"] = ["CAMPAIGN", "BUDGETORDER"]
    with pytest.raises(RequestRejected):
        await connector.call(client, "POST", "change-history/query", body=crossing)


async def test_live_get_reads_a_campaign_an_ad_group_and_a_keyword() -> None:
    connector, api, _ = setup()
    client = client_for(connector, api)
    campaign = await connector.live_get(f"campaign/{CAMPAIGN_IOS}", client)
    assert (campaign.fields["status"], str(campaign.fields["daily_budget"]), campaign.fields["countries"],
            campaign.fields["budget_level"], campaign.read_at) == (
        "ENABLED", "50.000000000", ["TR", "US"], "campaign", NOW)  # fmt: skip
    adgroup = await connector.live_get(f"adgroup/{ADGROUP_IOS}", client)
    assert (adgroup.fields["bid_strategy"], adgroup.fields["keyword_bids_ignored"]) == ("MANUAL_CPT", False)
    # P9.08: one field per keyword and negative keyword of the ad group (deleted ones left out)
    assert adgroup.fields["keyword:EXACT:weather app"] == {"status": "ACTIVE", "bid": Decimal("2.100000000")}
    assert adgroup.fields["keyword:BROAD:rain radar"] == {"status": "PAUSED", "bid": None}
    assert adgroup.fields["negative_keyword:EXACT:weather news"] == "ACTIVE"
    assert "negative_keyword:BROAD:free weather" not in adgroup.fields
    assert campaign.fields["negative_keyword:BROAD:free weather"] == "ACTIVE"
    keyword = await connector.live_get(f"keyword/{KEYWORD_WEATHER}", client)
    assert (keyword.entity, str(keyword.fields["bid"]), keyword.fields["match_type"]) == (
        f"keyword/{KEYWORD_WEATHER}",
        "2.100000000",
        "EXACT",
    )
    strategy = (keyword.fields["adgroup_bid_strategy"], keyword.fields["keyword_bids_ignored"])
    assert strategy == ("MANUAL_CPT", False)


async def test_live_get_refuses_unknown_ids_wrong_types_and_bad_names() -> None:
    connector, api, _ = setup()
    client = client_for(connector, api)
    with pytest.raises(EntityNotFoundError):
        await connector.live_get("campaign/999", client)
    with pytest.raises(EntityNotFoundError):
        await connector.live_get(f"keyword/{CAMPAIGN_IOS}", client)
    with pytest.raises(ValueError, match="campaign/<id>"):
        await connector.live_get("ad/1", client)


# --- rate limits, card, error kinds ------------------------------------------------------------------------


async def test_rate_limit_remaining_zero_holds_the_next_request_until_the_reset() -> None:
    connector, api, _ = setup(rate_remaining=0, rate_reset=300)
    client = client_for(connector, api)
    with pytest.raises(RateLimited) as caught:  # acls answers Remaining 0 and a reset in 300 s
        await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    # the hold is longer than the inline wait: the scheduler gets the job back instead of Apple's 429
    assert caught.value.retry_after is not None
    assert caught.value.retry_after > timedelta(minutes=4)
    assert api.seen[-1] == f"https://api.ads.apple.com/{API_VERSION}/acls"  # ad-accounts/{id} is held
    assert not [p for p, _ in api.bodies_seen if p.startswith("reports/")]


async def test_card_names_the_account_its_roles_and_the_client_secret_renewal() -> None:
    api = FakeAppleAdsApi(accounts=[docs_sample()])
    card = AppleAdsConnector(transport=api, now=Clock())
    message = (await card.test_connection(docs_credential())).message
    assert "with API Account Read Only: 2 campaign(s); currency USD, time zone America/Los_Angeles" in message
    assert "renews it before it expires (current one valid until 2026-01-11 18:00 UTC)" in message


async def test_an_ad_account_without_a_role_is_a_missing_permission() -> None:
    api = FakeAppleAdsApi(accounts=[docs_sample(), FakeAccount(account_id="4000002")])
    card = AppleAdsConnector(transport=api, now=Clock())
    api.accounts = api.accounts[1:]  # the API user lost the role on the documented account
    with pytest.raises(PermissionMissing, match="API Account Read Only"):
        await card.test_connection(docs_credential())


async def test_the_account_is_read_from_the_real_acls_and_ad_account_shape() -> None:
    # P11.19: the owner's real account (redacted) answers in ``result``, roles beside a nested adAccount,
    # and keeps currency and time zone on GET /v1/ad-accounts/{id}
    document = load_fixture(APPLE_ACLS)
    assert fixture_leaks(document) == []
    connector = AppleAdsConnector()
    account = await connector.account_info(make_client(connector.egress_domains, ReplayTransport(document)))
    assert (account.account_id, account.name, account.currency, account.time_zone, account.roles) == (
        DOCS_ACCOUNT,
        "Example Studio",
        "TRY",
        "Europe/Istanbul",
        ("API Campaign Manager",),
    )


def test_the_fake_answers_acls_in_the_shape_of_the_redacted_fixture() -> None:
    recorded = load_fixture(APPLE_ACLS)["exchanges"]
    acl = recorded[0]["response"]["json"]["result"]["acls"][0]
    account = recorded[1]["response"]["json"]["result"]
    api = FakeAppleAdsApi(accounts=[docs_sample()])

    def result(path: list[str]) -> Any:
        body = api._get(api.accounts[0], path, {}).body
        assert isinstance(body, dict)
        return body["result"]

    fake_acl = result(["acls"])["acls"][0]
    fake_account = result(["ad-accounts", DOCS_ACCOUNT])
    assert set(fake_acl) == set(acl)
    assert set(fake_acl["adAccount"]) == set(acl["adAccount"])
    assert set(account) <= set(fake_account)


@pytest.mark.parametrize("role", READ_ROLES)
async def test_every_read_capable_role_passes_test_and_discovery(role: str) -> None:
    sample = docs_sample()
    sample.roles = [role]
    api = FakeAppleAdsApi(accounts=[sample])
    card = AppleAdsConnector(transport=api, now=Clock())
    message = (await card.test_connection(docs_credential())).message
    assert f"is readable with {role}: 2 campaign(s); currency USD, time zone {LA}" in message
    parts = await card.discover(docs_credential())
    assert parts[0].selector_value == DOCS_ACCOUNT
    assert len(parts) == 3


@pytest.mark.parametrize("roles", [[], ["Limited Access: Read Only"], ["Campaign Group Manager"]])
async def test_test_and_discovery_refuse_a_role_without_api_reads_with_the_same_reason(
    roles: list[str],
) -> None:
    sample = docs_sample()
    sample.roles = roles
    card = AppleAdsConnector(transport=FakeAppleAdsApi(accounts=[sample]), now=Clock())
    with pytest.raises(PermissionMissing) as tested:
        await card.test_connection(docs_credential())
    with pytest.raises(PermissionMissing) as discovered:
        await card.discover(docs_credential())
    assert str(tested.value) == str(discovered.value)
    spec = card.spec
    assert readable_error(tested.value, spec) == readable_error(discovered.value, spec)
    assert "API Account Read Only" in str(tested.value)
    assert (f"holds {roles[0]}" if roles else "has no role") in str(tested.value)


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, AuthError), (403, PermissionMissing), (429, RateLimited), (500, TransientError)],
)
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    connector = AppleAdsConnector()
    with pytest.raises(kind):
        await connector.pull(client_for(connector, FakeAppleAdsApi(status=status)), *WINDOW)


async def test_a_redirect_outside_the_allowlist_is_refused() -> None:
    connector = AppleAdsConnector()
    api = FakeAppleAdsApi(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await connector.pull(client_for(connector, api), *WINDOW)
    assert not any("attacker" in u for u in api.seen)


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    # one page per query: the replay answers equal requests in recording order (a POST body is not matched)
    api = FakeAppleAdsApi(accounts=[docs_sample()], page_size=1000)
    out = await record(AppleAdsConnector(), *WINDOW, tmp_path / "f.json", transport=api, salt=FIXED_SALT)
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        APPLE_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        APPLE_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(APPLE_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"]["Authorization"] == "[REDACTED]" for e in committed["exchanges"])
    assert all(f"api.ads.apple.com/{API_VERSION}/" in e["request"]["url"] for e in committed["exchanges"])


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(APPLE_FIXTURE))
    connector = AppleAdsConnector()
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *WINDOW)
    assert first == [
        ("2026-01-05", f"{CAMPAIGN_IOS}/TR"),
        ("2026-01-05", f"{CAMPAIGN_IOS}/US"),
        ("2026-01-06", f"{CAMPAIGN_IOS}/US"),
        ("2026-01-06", f"{CAMPAIGN_SKY}/GB"),
        ("2026-01-07", f"{CAMPAIGN_IOS}/US"),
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
        APPLE_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        APPLE_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(APPLE_GOLDEN.read_text(encoding="utf-8"))
    assert REPORT_STREAMS[0] is CAMPAIGN_COUNTRY_DAILY
