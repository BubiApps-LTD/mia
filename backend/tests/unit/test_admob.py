# SPDX-License-Identifier: AGPL-3.0-only

"""C-12 AdMob (P5.04): declaration, the user's own OAuth sign-in with the AdMob read scopes, the network and
mediation reports (micros → amount, account time zone days, warnings), the split of an answer cut at the row
cap (a cut answer is never written, V-02), the account choice, the card, the capability entry, error kinds and
egress.

The committed fixture (``tests/fixtures/connectors/admob``, ``fixture_origin: docs``) is what the recorder
writes from the fake API's documented sample (the network report of 2026-01-05..07); it is regenerated with
``MIA_REGENERATE_FIXTURES=1``. The golden file holds the raw ``network_daily`` rows it must produce.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pyarrow.parquet as pq
import pytest

from mia.connectors.admob import (
    API_VERSION,
    CAPABILITIES,
    MEDIATION_DAILY,
    NETWORK_DAILY,
    AdMobConnector,
    publisher_of,
)
from mia.connectors.admob.fake import (
    DOCS_PUBLISHER,
    SKY_BANNER,
    WEATHER_BANNER,
    WEATHER_REWARDED,
    FakeAccount,
    FakeAdMobApi,
    docs_credential,
    docs_sample,
)
from mia.connectors.admob.oauth import INVALID_GRANT_HINT, SCOPES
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
from mia.connectors.base.card import UserOAuthConnector
from mia.connectors.base.pkce import pkce_pair
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ADMOB_FIXTURE = FIXTURES / "connectors" / "admob" / "2026-01-05_2026-01-07.json"
ADMOB_GOLDEN = FIXTURES / "golden" / "admob" / "raw_network_daily.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"admob-docs-fixture"
NOW = datetime(2026, 1, 10, 18, 30, tzinfo=UTC)
REDIRECT = "http://127.0.0.1:8080/oauth/callback"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def setup(**fake: object) -> tuple[AdMobConnector, FakeAdMobApi]:
    api = FakeAdMobApi(accounts=[docs_sample()], **fake)  # type: ignore[arg-type]
    return AdMobConnector(docs_credential(), transport=api, now=lambda: NOW), api


def read(tmp_path: Path, record_files: object) -> list[dict[str, object]]:
    return [r for f in record_files for r in pq.read_table(tmp_path / f.path).to_pylist()]  # type: ignore[attr-defined]


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_an_account_level_user_oauth_ad_revenue_source() -> None:
    connector = connector_by_id("admob")
    assert isinstance(connector, AdMobConnector)
    assert isinstance(connector, UserOAuthConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.AD_REVENUE,
        AuthType.OAUTH2_USER,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    assert spec.egress_domains == frozenset({"admob.googleapis.com", "oauth2.googleapis.com"})
    assert spec.auth.credential_schema["required"] == ["client_id", "client_secret"]
    assert [s.name for s in spec.streams] == ["network_daily", "mediation_daily"]
    for stream in spec.streams:
        assert stream.cursor is Cursor.DATE_WINDOW
        assert stream.restatement_days == 30  # estimated earnings are finalized later
        assert (stream.replacement.mode, stream.replacement.scope) == (
            ReplacementMode.REPLACE_SCOPE,
            ("account", "source_date"),
        )
        assert "micros" in stream.caveats
        assert "campaign" in stream.caveats
    assert "never added" in spec.stream("mediation_daily").caveats


def test_streams_follow_the_declared_rules() -> None:
    from mia.cli import version_rules
    from mia.lake.compaction import rule_from_spec

    rules = version_rules()
    for stream in AdMobConnector().spec.streams:
        assert rules[("admob", stream.name)] == rule_from_spec(stream.replacement)


def test_capability_entry_says_no_campaign_level_ad_revenue() -> None:
    assert AdMobConnector.CAPABILITIES == CAPABILITIES
    [entry] = CAPABILITIES
    assert (entry["question_type"], entry["status"]) == ("campaign_cohort_ad_revenue", "unavailable")
    assert "campaign" in entry["reason"]
    assert entry["evidence"].startswith("https://developers.google.com/admob/")


def test_a_publisher_id_is_pub_digits() -> None:
    assert publisher_of("accounts/pub-123") == "pub-123"
    with pytest.raises(AuthError, match="not an AdMob publisher ID"):
        publisher_of("ca-app-pub-123~4")


# --- OAuth -------------------------------------------------------------------------------------------------


async def test_sign_in_asks_the_admob_read_scopes_and_trades_the_code_once() -> None:
    connector, api = setup()
    verifier, challenge = pkce_pair()
    url = connector.authorization_url(docs_credential(), REDIRECT, "state-1", challenge)
    query = parse_qs(urlsplit(url).query)
    assert query["scope"] == [" ".join(SCOPES)]
    assert SCOPES == (
        "https://www.googleapis.com/auth/admob.readonly",
        "https://www.googleapis.com/auth/admob.report",
    )
    assert (query["access_type"], query["prompt"], query["code_challenge_method"]) == (
        ["offline"], ["consent"], ["S256"]
    )  # fmt: skip
    code = api.authorize(challenge, REDIRECT)
    stored = await connector.complete_authorization(docs_credential(), code, REDIRECT, verifier)
    assert stored["refresh_token"].startswith("1//fake-admob-refresh-")
    with pytest.raises(AuthError, match="refused the sign-in code"):
        await connector.complete_authorization(docs_credential(), code, REDIRECT, verifier)


async def test_a_refused_refresh_token_names_the_testing_consent_screen_first() -> None:
    connector, _ = setup(revoked=True)
    with pytest.raises(AuthError) as caught:
        await connector.test_connection(docs_credential())
    assert str(caught.value) == INVALID_GRANT_HINT
    assert "'Testing' status" in INVALID_GRANT_HINT


# --- reports -----------------------------------------------------------------------------------------------


async def test_both_reports_are_one_pull_per_window_in_account_days(tmp_path: Path) -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    records = await connector.pull_reports_to_lake(client, LakeWriter(tmp_path, clock=Clock()), *WINDOW)
    assert [
        (r.stream, r.account_id, r.rows, r.window_start, r.window_end, r.api_version) for r in records
    ] == [
        ("network_daily", DOCS_PUBLISHER, 7, *WINDOW, "v1"),
        ("mediation_daily", DOCS_PUBLISHER, 7, *WINDOW, "v1"),
    ]
    assert [r["endpoint"] for r in api.reports] == ["networkReport", "mediationReport"]
    network = read(tmp_path, records[0].files)
    first = network[0]
    assert {k: first[k] for k in ("source_date", "source_tz", "app_name", "ad_unit_id", "ad_unit_name",
                                  "ad_source_id", "ad_source_name", "country", "ad_format", "platform",
                                  "estimated_earnings", "currency", "impressions", "clicks", "ad_requests",
                                  "matched_requests")} == {
        "source_date": date(2026, 1, 5), "source_tz": "America/Los_Angeles", "app_name": "MagicWeather",
        "ad_unit_id": WEATHER_BANNER, "ad_unit_name": "Home banner", "ad_source_id": None,
        "ad_source_name": "AdMob Network", "country": "TR", "ad_format": "BANNER", "platform": "Android",
        "estimated_earnings": Decimal("1.250000000"), "currency": "USD", "impressions": 900, "clicks": 4,
        "ad_requests": 1000, "matched_requests": 950,
    }  # fmt: skip
    assert {r["warnings"] for r in network} == {"DATA_DELAYED"}  # the window holds a delayed day
    mediation = read(tmp_path, records[1].files)
    rewarded = [(r["ad_source_name"], r["estimated_earnings"]) for r in mediation
                if r["ad_unit_id"] == WEATHER_REWARDED]  # fmt: skip
    assert sorted(rewarded) == [
        ("AdMob Network", Decimal("3.400000000")),
        ("Meta Audience Network", Decimal("2.050000000")),
    ]
    assert all(r["ad_source_id"] for r in mediation)


async def test_an_answer_cut_at_the_row_cap_is_split_until_it_fits(tmp_path: Path) -> None:
    """V-02: a cut answer is never written; its window is read again in halves."""
    api = FakeAdMobApi(accounts=[docs_sample()])
    connector = AdMobConnector(docs_credential(), transport=api, now=lambda: NOW, max_report_rows=4)
    client = make_client(connector.egress_domains, api)
    [rec] = await connector.pull_report_to_lake(
        client, LakeWriter(tmp_path, clock=Clock()), NETWORK_DAILY, *WINDOW
    )
    assert rec.rows == 7
    assert [(r["start"], r["end"]) for r in api.reports] == [
        (date(2026, 1, 5), date(2026, 1, 7)),
        (date(2026, 1, 5), date(2026, 1, 6)),
        (date(2026, 1, 5), date(2026, 1, 5)),
        (date(2026, 1, 6), date(2026, 1, 6)),
        (date(2026, 1, 7), date(2026, 1, 7)),
    ]
    tight = AdMobConnector(docs_credential(), transport=api, now=lambda: NOW, max_report_rows=3)
    with pytest.raises(BadResponse, match="exceed the rows one request answers"):
        await tight.pull_report_to_lake(client, LakeWriter(tmp_path / "x"), NETWORK_DAILY, date(2026, 1, 5),
                                        date(2026, 1, 5))  # fmt: skip


async def test_windows_are_split_at_max_window_days() -> None:
    connector = AdMobConnector(transport=FakeAdMobApi())
    api = FakeAdMobApi()
    rows = await connector.pull(
        make_client(connector.egress_domains, api), date(2026, 1, 1), date(2026, 3, 5)
    )
    assert len(rows) == 64 * 2
    assert [(r["start"], r["end"]) for r in api.reports] == [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 3, 3)),
        (date(2026, 3, 4), date(2026, 3, 5)),
    ]


def test_a_metric_that_is_not_an_integer_is_a_bad_response() -> None:
    from mia.connectors.admob.reports import report_rows

    body = [{"header": {"localizationSettings": {"currencyCode": "USD"}}},
            {"row": {"dimensionValues": {"DATE": {"value": "20260105"}},
                     "metricValues": {"ESTIMATED_EARNINGS": {"microsValue": "1.5"}}}},
            {"footer": {"matchingRowCount": "1"}}]  # fmt: skip
    with pytest.raises(BadResponse, match="not an integer"):
        report_rows(NETWORK_DAILY, json.dumps(body), time_zone="UTC", account_currency="USD")
    with pytest.raises(BadResponse, match="no footer"):
        report_rows(MEDIATION_DAILY, json.dumps(body[:2]), time_zone="UTC", account_currency="USD")


# --- account, card, errors, egress -------------------------------------------------------------------------


async def test_the_account_is_the_only_one_reached_or_the_configured_publisher() -> None:
    other = FakeAccount(publisher_id="pub-999", time_zone="Europe/Istanbul", currency="TRY")
    api = FakeAdMobApi(accounts=[docs_sample(), other])
    client = make_client(frozenset({"admob.googleapis.com", "oauth2.googleapis.com"}), api)
    connector = AdMobConnector(docs_credential(), transport=api, now=lambda: NOW)
    with pytest.raises(AuthError, match="reaches 2 AdMob account"):
        await connector.account(client, connector._tokens_for(None))
    chosen = AdMobConnector(docs_credential(publisher_id="pub-999"), transport=api, now=lambda: NOW)
    account = await chosen.account(client, chosen._tokens_for(None))
    assert (account.publisher_id, account.time_zone, account.currency) == (
        "pub-999",
        "Europe/Istanbul",
        "TRY",
    )


async def test_discover_offers_every_ad_unit_with_its_app() -> None:
    connector, _ = setup()
    parts = await connector.discover(docs_credential())
    assert [(p.selector_type, p.selector_value, p.label) for p in parts] == [
        ("ad_unit", WEATHER_BANNER, "MagicWeather (ANDROID) / Home banner (BANNER)"),
        ("ad_unit", WEATHER_REWARDED, "MagicWeather (ANDROID) / Extra forecast (REWARDED)"),
        (
            "ad_unit",
            f"ca-app-{DOCS_PUBLISHER}/2000000001",
            "MagicWeather iOS (IOS) / Between screens (INTERSTITIAL)",
        ),
        ("ad_unit", SKY_BANNER, "PocketSky (ANDROID) / Sky banner (BANNER)"),
    ]


async def test_connection_test_reads_the_account_lists_and_a_report() -> None:
    connector, api = setup()
    message = (await connector.test_connection(docs_credential())).message
    assert message == (
        f"AdMob account {DOCS_PUBLISHER} is readable: 3 app(s), 4 ad unit(s); reporting currency USD, "
        "time zone America/Los_Angeles. Ad revenue by campaign does not come from AdMob."
    )
    assert api.reports[-1]["start"] == date(2026, 1, 9)
    forbidden, _ = setup(forbidden=frozenset({DOCS_PUBLISHER}))
    with pytest.raises(PermissionMissing, match="user role in the AdMob account"):
        await forbidden.test_connection(docs_credential())


@pytest.mark.parametrize(("status", "kind"), [(401, AuthError), (429, RateLimited), (500, TransientError)])
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    connector, api = setup(status=status)
    with pytest.raises(kind):
        await connector.pull_report_to_lake(
            make_client(connector.egress_domains, api),
            LakeWriter(Path("/nonexistent")),
            NETWORK_DAILY,
            *WINDOW,
        )


async def test_redirect_outside_the_allowlist_is_refused() -> None:
    connector, api = setup(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await connector.pull(make_client(connector.egress_domains, api), *WINDOW)
    assert not any("attacker" in u for u in api.seen)


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    api = FakeAdMobApi(accounts=[docs_sample()])
    out = await record(AdMobConnector(), *WINDOW, tmp_path / "f.json", transport=api, salt=FIXED_SALT)
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ADMOB_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        ADMOB_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(ADMOB_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"]["Authorization"] == "[REDACTED]" for e in committed["exchanges"])


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(ADMOB_FIXTURE))
    connector = AdMobConnector(now=lambda: NOW)
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *WINDOW)
    assert [d for d, _ in first] == ["2026-01-05"] * 4 + ["2026-01-06"] * 2 + ["2026-01-07"]
    assert await connector.pull(client, *WINDOW) == first  # T-02
    account = await connector.account(client, connector._tokens_for(None))
    rows = await connector.generate(client, connector._tokens_for(None), account, NETWORK_DAILY, *WINDOW)
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
            for k, v in r.items()
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ADMOB_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        ADMOB_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(ADMOB_GOLDEN.read_text(encoding="utf-8"))
