# SPDX-License-Identifier: AGPL-3.0-only

"""C-08 Google Ads read (P4.08): declaration, the user's OAuth client (PKCE sign-in, refresh token,
``invalid_grant`` hint), GAQL ``searchStream`` with the App campaign filter, conversions by action, SKAN
fields, conversion actions, asset performance, card, error kinds.

The committed fixture (``tests/fixtures/connectors/google_ads``, ``fixture_origin: docs``) is what the
recorder writes from the fake API's documented sample (campaign-country days of 2026-01-05..07); it is
regenerated with ``MIA_REGENERATE_FIXTURES=1``. The golden file holds the raw rows it must produce.
"""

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
    PermissionMissing,
    RateLimited,
    TransientError,
    make_client,
)
from mia.connectors.base.card import CardConnector, UserOAuthConnector
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.google_ads import (
    API_VERSION,
    CHANGE_EVENTS_STREAM,
    DATED_STREAMS,
    SNAPSHOT_STREAMS,
    GoogleAdsConnector,
)
from mia.connectors.google_ads.connector import customer_digits
from mia.connectors.google_ads.fake import (
    DOCS_CLIENT_ID,
    DOCS_CUSTOMER,
    FakeAccount,
    FakeGoogleAdsApi,
    docs_credential,
    docs_sample,
    queries_for,
)
from mia.connectors.google_ads.gaql import (
    APP_FILTER,
    ASSET_PERF_DAILY,
    CAMPAIGN_COUNTRY_DAILY,
    CAMPAIGNS,
    CONVERSION_ACTIONS,
    CONVERSIONS_DAILY,
    SKAN_DAILY,
    stream_results,
)
from mia.connectors.google_ads.oauth import (
    INVALID_GRANT_HINT,
    SCOPE,
    pkce_challenge,
    pkce_pair,
)
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ADS_FIXTURE = FIXTURES / "connectors" / "google_ads" / "2026-01-05_2026-01-07.json"
ADS_GOLDEN = FIXTURES / "golden" / "google_ads" / "raw_campaign_country_daily.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"google-ads-docs-fixture"
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
REDIRECT = "http://127.0.0.1:8484/oauth/callback"


class Clock:
    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def setup(**fake: object) -> tuple[GoogleAdsConnector, FakeGoogleAdsApi]:
    api = FakeGoogleAdsApi(accounts=[docs_sample()], **fake)  # type: ignore[arg-type]
    return GoogleAdsConnector(docs_credential(), transport=api, now=lambda: NOW), api


def files(tmp_path: Path) -> list[Path]:
    return sorted(tmp_path.rglob("*.parquet"))


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_an_account_level_user_oauth_ads_source() -> None:
    connector = connector_by_id("google_ads")
    assert isinstance(connector, GoogleAdsConnector)
    assert isinstance(connector, CardConnector)
    assert isinstance(connector, UserOAuthConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.ADS,
        AuthType.OAUTH2_USER,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    assert spec.egress_domains == frozenset({"googleads.googleapis.com", "oauth2.googleapis.com"})
    assert spec.auth.credential_schema["required"] == ["customer_id"]
    assert "service_account_json" in spec.auth.credential_schema["properties"]
    assert "Testing" in (spec.auth.notice or "")
    assert "7 days" in (spec.auth.notice or "")
    assert [s.name for s in spec.streams] == [s.name for s in SNAPSHOT_STREAMS + DATED_STREAMS] + [
        CHANGE_EVENTS_STREAM
    ]
    for stream in SNAPSHOT_STREAMS:
        declared = spec.stream(stream.name)
        assert declared.cursor is Cursor.FULL_SNAPSHOT
        assert declared.replacement.mode is ReplacementMode.KEYED_UPSERT
    for stream in DATED_STREAMS:
        declared = spec.stream(stream.name)
        assert declared.cursor is Cursor.DATE_WINDOW
        assert (declared.replacement.mode, declared.replacement.scope) == (
            ReplacementMode.REPLACE_SCOPE,
            ("account", "source_date"),
        )
        assert declared.restatement_days == 3


def test_declared_rules_match_the_demo_streams_and_the_models() -> None:
    from mia.cli import version_rules
    from mia.demo.generator import VERSION_RULES
    from mia.lake.compaction import rule_from_spec

    rules = version_rules()
    for stream in GoogleAdsConnector().spec.streams:
        assert rules[("google_ads", stream.name)] == rule_from_spec(stream.replacement)
    # same mode and scope as the demo's streams of the same name (Google reports no source revision)
    for name in ("campaigns", "campaign_country_daily", "conversions_daily"):
        ours, demo = rules[("google_ads", name)], VERSION_RULES[("google_ads", name)]
        assert (ours.mode, ours.scope, ours.key) == (demo.mode, demo.scope, demo.key)


@pytest.mark.parametrize(
    ("value", "digits"),
    [("123-456-7890", "1234567890"), ("1234567890", "1234567890"), (" 123-4567890 ", "1234567890")],
)
def test_customer_ids_are_read_with_or_without_dashes(value: str, digits: str) -> None:
    assert customer_digits(value) == digits


@pytest.mark.parametrize("value", ["12-345-67890", "abc", "12345678901", ""])
def test_a_malformed_customer_id_is_an_auth_error(value: str) -> None:
    with pytest.raises(AuthError, match="10-digit"):
        customer_digits(value)


# --- OAuth -------------------------------------------------------------------------------------------------


def test_pkce_pair_is_s256_of_a_fresh_verifier() -> None:
    verifier, challenge = pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge == pkce_challenge(verifier)
    assert pkce_pair()[0] != verifier
    # RFC 7636 appendix B
    assert (
        pkce_challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
        == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    )


def test_authorization_url_asks_for_an_offline_adwords_grant_with_pkce() -> None:
    url = GoogleAdsConnector().authorization_url(docs_credential(), REDIRECT, "st-1", "chal")
    parts = urlsplit(url)
    q = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    assert q == {
        "client_id": DOCS_CLIENT_ID,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "false",
        "state": "st-1",
        "code_challenge": "chal",
        "code_challenge_method": "S256",
    }
    with pytest.raises(AuthError, match="client ID"):
        GoogleAdsConnector().authorization_url({}, REDIRECT, "st", "c")


async def test_the_code_is_traded_once_with_its_verifier_and_redirect_for_a_refresh_token() -> None:
    connector, api = setup()
    verifier, challenge = pkce_pair()
    code = api.authorize(challenge, REDIRECT)
    with pytest.raises(AuthError, match="sign-in code"):  # wrong verifier
        await connector.complete_authorization(docs_credential(), code, REDIRECT, pkce_pair()[0])
    code = api.authorize(challenge, REDIRECT)
    with pytest.raises(AuthError, match="redirect address"):  # another redirect URI
        await connector.complete_authorization(docs_credential(), code, "http://localhost:1/x", verifier)
    code = api.authorize(challenge, REDIRECT)
    stored = await connector.complete_authorization(docs_credential(), code, REDIRECT, verifier)
    assert set(stored) == {"refresh_token"}
    assert stored["refresh_token"] in api.refresh_tokens
    with pytest.raises(AuthError):  # used once
        await connector.complete_authorization(docs_credential(), code, REDIRECT, verifier)


async def test_access_tokens_are_traded_for_the_refresh_token_and_renewed_before_expiry() -> None:
    clock = [NOW]
    api = FakeGoogleAdsApi(accounts=[docs_sample()])
    connector = GoogleAdsConnector(docs_credential(), transport=api, now=lambda: clock[0])
    client = make_client(connector.egress_domains, api)
    tokens = connector._tokens_for(None)
    first = await tokens.bearer(client)
    assert await tokens.bearer(client) == first
    clock[0] += timedelta(minutes=56)  # less than 5 minutes left
    assert await tokens.bearer(client) != first
    assert [g["grant_type"] for g in api.grants] == ["refresh_token", "refresh_token"]
    assert "developer-token" not in {k.lower() for h in api.headers_seen for k in h}
    secrets = (docs_credential()["refresh_token"], docs_credential()["client_secret"])
    assert not any(secret in repr(tokens) for secret in secrets)


async def test_invalid_grant_names_the_testing_consent_screen_first() -> None:
    connector, _ = setup(revoked=True)
    with pytest.raises(AuthError) as caught:
        await connector.test_connection(docs_credential())
    assert str(caught.value) == INVALID_GRANT_HINT
    assert str(caught.value).index("'Testing'") < str(caught.value).index("Other causes")


async def test_a_wrong_client_and_a_missing_refresh_token_are_auth_errors() -> None:
    connector, _ = setup(client_secret="another")  # noqa: S106 - a fake client secret
    with pytest.raises(AuthError, match="client ID and the client secret"):
        await connector.test_connection(docs_credential())
    connector, _ = setup()
    unsigned = {k: v for k, v in docs_credential().items() if k != "refresh_token"}
    with pytest.raises(AuthError, match="Sign in with Google"):
        await connector.test_connection(unsigned)


# --- GAQL --------------------------------------------------------------------------------------------------


def test_every_campaign_query_filters_app_campaigns_and_day_streams_their_window() -> None:
    assert "advertising_channel_type = 'MULTI_CHANNEL'" in APP_FILTER
    for subtype in ("APP_CAMPAIGN", "APP_CAMPAIGN_FOR_ENGAGEMENT", "APP_CAMPAIGN_FOR_PRE_REGISTRATION"):
        assert f"'{subtype}'" in APP_FILTER
    for stream in DATED_STREAMS:
        query = stream.query(*WINDOW)
        assert APP_FILTER in query
        assert query.endswith("segments.date BETWEEN '2026-01-05' AND '2026-01-07'")
    assert APP_FILTER in CAMPAIGNS.query()
    assert "WHERE" not in CONVERSION_ACTIONS.query()  # every conversion action of the account
    assert "segments.conversion_action" in CONVERSIONS_DAILY.fields
    assert "metrics.sk_ad_network_installs" in SKAN_DAILY.fields
    assert "segments.sk_ad_network_fine_conversion_value" in SKAN_DAILY.fields
    assert ASSET_PERF_DAILY.resource == "ad_group_ad_asset_view"
    with pytest.raises(ValueError, match="window"):
        CAMPAIGN_COUNTRY_DAILY.query()


def test_rows_keep_googles_values_exactly() -> None:
    result = {
        "customer": {"currencyCode": "EUR", "timeZone": "Europe/Berlin"},
        "campaign": {"id": "9"},
        "segments": {"date": "2026-01-05", "geoTargetCountry": "geoTargetConstants/2276"},
        "metrics": {"costMicros": "1234567", "impressions": "10"},  # clicks 0: omitted by the REST encoding
    }
    [row] = CAMPAIGN_COUNTRY_DAILY.rows([result], {"geoTargetConstants/2276": "DE"})
    assert row == {
        "source_date": date(2026, 1, 5),
        "source_tz": "Europe/Berlin",
        "currency": "EUR",
        "campaign_id": "9",
        "geo_target_country": "geoTargetConstants/2276",
        "country": "DE",
        "spend": Decimal("1.234567000"),
        "impressions": 10,
        "clicks": 0,
        "installs_reported": None,
    }
    conversion = {
        "customer": {"currencyCode": "EUR", "timeZone": "Europe/Berlin"},
        "campaign": {"id": "9"},
        "segments": {"date": "2026-01-05", "conversionAction": "customers/1/conversionActions/77"},
        "metrics": {"conversions": 0.333333333333, "allConversionsValue": 2.5},
    }
    rows = CONVERSIONS_DAILY.rows([conversion], {})
    assert [
        (r["measurement_product"], r["action_type"], r["value_count"], r["value_amount"]) for r in rows
    ] == [
        ("all_conversions", "77", Decimal("0E-9"), Decimal("2.500000000")),
        ("conversions", "77", Decimal("0.333333333"), Decimal("0E-9")),
    ]


@pytest.mark.parametrize(
    ("result", "problem"),
    [
        ({"customer": {"timeZone": "UTC"}, "segments": {"date": "2026-01-05"}}, "campaign.id"),
        (
            {"customer": {"timeZone": "UTC"}, "campaign": {"id": "1"}, "segments": {"date": "05.01.2026"}},
            "YYYY-MM-DD",
        ),
        (
            {"customer": {"timeZone": "UTC"}, "campaign": {"id": "1"}, "segments": {"date": "2026-01-05"},
             "metrics": {"costMicros": "1.5"}},
            "integer",
        ),
    ],
)  # fmt: skip
def test_a_row_the_models_cannot_read_is_a_bad_response(result: dict[str, object], problem: str) -> None:
    with pytest.raises(BadResponse, match=problem):
        CAMPAIGN_COUNTRY_DAILY.rows([result], {})


def test_search_stream_answers_are_a_list_of_batches() -> None:
    body = json.dumps([{"results": [{"a": 1}]}, {"results": [{"a": 2}]}, {"requestId": "x"}]).encode()
    assert stream_results(body, "t") == [{"a": 1}, {"a": 2}]
    with pytest.raises(BadResponse):
        stream_results(b"not json", "t")
    with pytest.raises(BadResponse):
        stream_results(b"[1]", "t")


# --- pulls -------------------------------------------------------------------------------------------------


async def test_snapshots_and_day_windows_are_one_pull_each(tmp_path: Path) -> None:
    connector, api = setup()
    writer = LakeWriter(tmp_path, clock=Clock())
    client = make_client(connector.egress_domains, api)
    record = await connector.pull_snapshot_to_lake(client, writer, CAMPAIGNS)
    assert (record.rows, record.window_start, record.account_id) == (3, None, DOCS_CUSTOMER)
    # 40 days with a 31-day maximum: two pulls, the second one empty but still covering its window (V-02)
    records = await connector.pull_window_to_lake(
        client, writer, CAMPAIGN_COUNTRY_DAILY, date(2026, 1, 1), date(2026, 2, 9)
    )
    assert [(r.window_start, r.window_end, r.rows) for r in records] == [
        (date(2026, 1, 1), date(2026, 1, 31), 4),
        (date(2026, 2, 1), date(2026, 2, 9), 0),
    ]
    assert len(queries_for(api, "geo_target_constant")) == 1  # the country constants are read once
    with pytest.raises(ValueError, match="day stream"):
        await connector.pull_snapshot_to_lake(client, writer, CAMPAIGN_COUNTRY_DAILY)
    with pytest.raises(ValueError, match="snapshot stream"):
        await connector.pull_window_to_lake(client, writer, CAMPAIGNS, *WINDOW)


async def test_a_repeated_window_writes_no_file(tmp_path: Path) -> None:
    connector, api = setup()
    writer = LakeWriter(tmp_path, clock=Clock())
    client = make_client(connector.egress_domains, api)
    await connector.pull_window_to_lake(client, writer, CONVERSIONS_DAILY, *WINDOW)
    before = files(tmp_path)
    [again] = await connector.pull_window_to_lake(client, writer, CONVERSIONS_DAILY, *WINDOW)
    assert again.status == "unchanged"
    assert files(tmp_path) == before
    assert pq.read_table(before[0]).column("value_count").type.scale == 9


async def test_a_manager_account_is_read_with_login_customer_id() -> None:
    account = FakeAccount(customer_id="5556667777", rows=docs_sample().rows)
    api = FakeGoogleAdsApi(accounts=[account], managers={"1112223333": {"5556667777"}})
    without = docs_credential("5556667777")
    connector = GoogleAdsConnector(without, transport=api, now=lambda: NOW)
    with pytest.raises(PermissionMissing, match="manager account"):
        await connector.test_connection(without)
    through = docs_credential("5556667777", login_customer_id="111-222-3333")
    message = (await connector.test_connection(through)).message
    assert message.startswith("Account MagicWeather Ads (5556667777) is readable")
    assert {h.get("login-customer-id") for h in api.headers_seen if "login-customer-id" in h} == {
        "1112223333"
    }


async def test_a_manager_account_as_customer_is_refused() -> None:
    api = FakeGoogleAdsApi(accounts=[FakeAccount(manager=True)])
    connector = GoogleAdsConnector(transport=api, now=lambda: NOW)
    with pytest.raises(AuthError, match="manager account"):
        await connector.test_connection(docs_credential())


async def test_discover_offers_the_account_and_its_app_campaigns() -> None:
    connector, _ = setup()
    parts = await connector.discover(docs_credential())
    assert [(p.selector_type, p.selector_value, p.label) for p in parts] == [
        ("ad_account", "1234567890", "MagicWeather Ads (1234567890, USD)"),
        ("campaign", "111", "MW iOS installs (1500000001)"),
        ("campaign", "222", "MW Android purchases (com.example.magicweather)"),
        ("campaign", "333", "PocketSky Android (com.example.pocketsky)"),
    ]


async def test_accessible_customers_are_listed() -> None:
    connector, api = setup(managers={"9998887777": set()})
    client = make_client(connector.egress_domains, api)
    assert await connector.accessible_customers(client, connector._tokens_for(None)) == [
        "1234567890",
        "9998887777",
    ]


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, AuthError), (403, PermissionMissing), (429, RateLimited), (503, TransientError)],
)
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    connector = GoogleAdsConnector(now=lambda: NOW)
    api = FakeGoogleAdsApi(status=status)
    with pytest.raises(kind):
        await connector.pull(make_client(connector.egress_domains, api), *WINDOW)


async def test_a_token_not_issued_by_google_is_rejected() -> None:
    connector = GoogleAdsConnector(now=lambda: NOW)
    api = FakeGoogleAdsApi(accounts=[docs_sample()])
    client = make_client(connector.egress_domains, api)
    tokens = connector._tokens_for(None)
    tokens.static = "forged"
    with pytest.raises(AuthError):
        await connector.read(client, CAMPAIGNS)


async def test_redirect_outside_the_allowlist_is_refused() -> None:
    connector = GoogleAdsConnector(now=lambda: NOW)
    api = FakeGoogleAdsApi(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await connector.pull(make_client(connector.egress_domains, api), *WINDOW)
    assert not any("attacker" in u for u in api.seen)


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    api = FakeGoogleAdsApi(accounts=[docs_sample()])
    out = await record(GoogleAdsConnector(), *WINDOW, tmp_path / "f.json", transport=api, salt=FIXED_SALT)
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ADS_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        ADS_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(ADS_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"]["Authorization"] == "[REDACTED]" for e in committed["exchanges"])
    assert all(f"/{API_VERSION}/customers/" in e["request"]["url"] for e in committed["exchanges"])


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(ADS_FIXTURE))
    connector = GoogleAdsConnector(now=lambda: NOW)
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *WINDOW)
    assert first == [
        ("2026-01-05", "111/geoTargetConstants/2792"),
        ("2026-01-05", "111/geoTargetConstants/2840"),
        ("2026-01-06", "222/geoTargetConstants/2840"),
        ("2026-01-07", "222/-"),
    ]
    assert await connector.pull(client, *WINDOW) == first  # T-02
    rows = await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW, countries={})
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
            for k, v in r.items()
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ADS_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        ADS_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(ADS_GOLDEN.read_text(encoding="utf-8"))


async def test_service_account_json_trades_jwt_assertion_and_reads_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Google Ads accepts a Google Cloud service account JSON key alongside OAuth user sign-in (P4.17)."""
    from mia.connectors.google_ads.connector import ENV_CUSTOMER, ENV_SERVICE_ACCOUNT
    from mia.connectors.google_play.fake import docs_credential as play_credential
    from mia.connectors.google_play.fake import docs_key

    sa_json = play_credential(docs_key())["service_account_json"]
    api = FakeGoogleAdsApi(accounts=[docs_sample()])
    cred = {"service_account_json": sa_json, "customer_id": "123-456-7890"}
    connector = GoogleAdsConnector(cred, transport=api, now=lambda: NOW)
    check = await connector.test_connection(cred)
    assert "MagicWeather Ads (1234567890) is readable" in check.message
    assert any(g.get("grant_type") == "urn:ietf:params:oauth:grant-type:jwt-bearer" for g in api.grants)
    parts = await connector.discover(cred)
    assert any(p.selector_type == "ad_account" and p.selector_value == DOCS_CUSTOMER for p in parts)
    rows = await connector.pull(make_client(connector.egress_domains, api), *WINDOW)
    assert len(rows) == 4

    # Environment-file path used by mia dev live-check / record
    sa_file = tmp_path / "gads-sa.json"
    sa_file.write_text(sa_json, encoding="utf-8")
    monkeypatch.setenv(ENV_SERVICE_ACCOUNT, str(sa_file))
    monkeypatch.setenv(ENV_CUSTOMER, DOCS_CUSTOMER)
    env_conn = GoogleAdsConnector(transport=api, now=lambda: NOW)
    assert env_conn.customer_id() == DOCS_CUSTOMER
    assert len(await env_conn.pull(make_client(env_conn.egress_domains, api), *WINDOW)) == 4
