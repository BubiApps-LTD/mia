# SPDX-License-Identifier: AGPL-3.0-only

"""P4.19: owner accounts are read-only in ``mia dev live-check`` and ``mia dev record``.

Both commands send every request through ``ReadOnlyTransport``: GET/HEAD and the connector's explicit
read-only POSTs pass; any other method or path is refused before it reaches the transport (the fake API
here, the network in real use). Streams that need a write are reported as skipped with the reason.
"""

import contextlib
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from mia.cli import main
from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.app_store_connect.fake import FakeAppStoreConnectApi, docs_sample
from mia.connectors.app_store_connect.fake import docs_credential as asc_credential
from mia.connectors.app_store_connect.fake import docs_key as asc_key
from mia.connectors.base.http import HttpClient, Request, ResponseLike, Transport
from mia.connectors.base.readonly import (
    READ_POSTS,
    WRITE_STREAMS,
    ReadOnlyTransport,
    WriteRefused,
    allowed,
    transport_path,
)
from mia.connectors.base.recorder import RecordingRefused, record
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play.fake import MAGIC_WEATHER, FakeGooglePlayApi
from mia.connectors.google_play.fake import docs_credential as play_credential
from mia.connectors.google_play.fake import docs_key as play_key
from mia.connectors.google_play.fake import docs_sample as play_sample
from mia.connectors.google_play.vitals import CRASH_RATE
from mia.connectors.livecheck import LIVE_ENV, health_report, live_check, render_markdown
from mia.connectors.registry import CONNECTORS

WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
FRESH_APP = "1601234567"  # an app of the ASC docs sample without Analytics Reports requests
WRITES = {"POST", "PUT", "PATCH", "DELETE"}

ASA_INSIGHTS = "https://api.ads.apple.com/v1/insights/apps"


class Spy:
    """Every request that reached the fake API, as ``(method, url)``."""

    def __init__(self, inner: Transport) -> None:
        self.inner = inner
        self.sent: list[tuple[str, str]] = []

    async def __call__(self, request: Request) -> ResponseLike:
        self.sent.append((request.method, request.url))
        return await self.inner(request)

    def methods(self) -> set[str]:
        return {m for m, _ in self.sent}


def env_of(connector_id: str) -> dict[str, str]:
    return {name: "set-for-test" for name in LIVE_ENV[connector_id]}


# --- connectors whose pull reaches a stream that needs a write ---------------------------------------


class AscAnalytics(AppStoreConnectConnector):
    """App Store Connect pulling Analytics Reports: the request listing is a GET, creation is a POST."""

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        await self.ensure_requests(client, self._tokens_for(None), FRESH_APP)
        return []


class PlayReleases(GooglePlayConnector):
    """Google Play reading releases: POST …/edits opens an edit, DELETE removes it."""

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        await self.releases(client, self._tokens_for(None), MAGIC_WEATHER)
        return []


class PlayVitals(GooglePlayConnector):
    """Google Play reading vitals: an allowlisted read POST (``…MetricSet:query``)."""

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        rows = await self.vitals(client, self._tokens_for(None), MAGIC_WEATHER, CRASH_RATE, start, end)
        return [(str(r["source_date"]), "vitals") for r in rows]


def asc() -> tuple[AscAnalytics, Spy]:
    key = asc_key()
    api = FakeAppStoreConnectApi(team=docs_sample(), public_key=key.public_key())
    return AscAnalytics(asc_credential(key), transport=api, now=lambda: NOW), Spy(api)


def play(kind: type[GooglePlayConnector]) -> tuple[GooglePlayConnector, Spy, FakeGooglePlayApi]:
    key = play_key()
    api = FakeGooglePlayApi(developer=play_sample(), public_key=key.public_key())
    return kind(play_credential(key), transport=api, now=lambda: NOW), Spy(api), api


async def test_live_check_never_sends_the_asc_analytics_request_creation() -> None:
    connector, spy = asc()
    result = await live_check(connector, *WINDOW, env=env_of("app_store_connect"), transport=spy)
    assert (result.status, result.error_kind) == ("fail", "WriteRefused")
    assert "/v1/analyticsReportRequests" in (result.error or "")
    assert spy.sent, "the request listing (a GET) still ran"
    assert not spy.methods() & WRITES


async def test_record_never_sends_the_asc_analytics_request_creation(tmp_path: Path) -> None:
    connector, spy = asc()
    with pytest.raises(WriteRefused):
        await record(connector, *WINDOW, tmp_path / "f.json", transport=spy)
    assert not spy.methods() & WRITES
    assert not (tmp_path / "f.json").exists()


async def test_live_check_never_opens_or_deletes_a_play_edit() -> None:
    connector, spy, api = play(PlayReleases)
    result = await live_check(connector, *WINDOW, env=env_of("google_play"), transport=spy)
    assert (result.status, result.error_kind) == ("fail", "WriteRefused")
    assert not spy.methods() & {"PUT", "PATCH", "DELETE"}
    assert not any("/edits" in url for _, url in spy.sent)
    assert api.edits_opened == 0


async def test_record_never_opens_or_deletes_a_play_edit(tmp_path: Path) -> None:
    connector, spy, api = play(PlayReleases)
    with pytest.raises(WriteRefused):
        await record(connector, *WINDOW, tmp_path / "f.json", transport=spy)
    assert not any("/edits" in url for _, url in spy.sent)
    assert not spy.methods() & {"DELETE"}
    assert api.edits_opened == 0


async def test_an_allowlisted_read_post_still_passes(tmp_path: Path) -> None:
    connector, spy, _ = play(PlayVitals)
    result = await live_check(connector, *WINDOW, env=env_of("google_play"), transport=spy)
    assert result.status == "ok", result.error
    assert any(m == "POST" and url.endswith("crashRateMetricSet:query") for m, url in spy.sent)
    assert any(m == "POST" and url == "https://oauth2.googleapis.com/token" for m, url in spy.sent)
    connector, spy, _ = play(PlayVitals)
    out = await record(connector, *WINDOW, tmp_path / "f.json", transport=spy)
    assert out.exists()
    assert any(m == "POST" and url.endswith(":query") for m, url in spy.sent)


async def test_streams_that_need_a_write_are_reported_as_skipped() -> None:
    _, spy = asc()
    result = await live_check(
        AppStoreConnectConnector(asc_credential(asc_key()), transport=spy, now=lambda: NOW),
        *WINDOW,
        env=env_of("app_store_connect"),
        transport=spy,
    )
    assert any(
        s.startswith("analytics_engagement_daily") and "analyticsReportRequests" in s for s in result.skipped
    )
    report = health_report([result], None, date(2026, 1, 10))
    assert report["connectors"][0]["skipped"] == list(result.skipped)
    assert "## Skipped streams (read-only guard)" in render_markdown(report)
    connector, spy, _ = play(GooglePlayConnector)
    plain = await live_check(connector, *WINDOW, env=env_of("google_play"), transport=spy)
    assert plain.status == "ok", plain.error
    assert any(s.startswith("releases:") and "edits" in s for s in plain.skipped)
    assert not spy.methods() & {"PUT", "PATCH", "DELETE"}


# --- every connector's pull passes the guard ---------------------------------------------------------


@pytest.mark.parametrize("factory", CONNECTORS, ids=lambda f: str(getattr(f, "id", f)))
async def test_every_connector_pulls_its_fake_api_through_the_guard(factory: Any, tmp_path: Path) -> None:
    """The allowlist covers every read POST of every connector's pull, under live-check and record."""
    connector = factory()
    host = sorted(connector.egress_domains)[0]
    start = date(2026, 1, 1)
    spy = Spy(connector.contract_api(host))
    result = await live_check(connector, start, start, env=env_of(connector.id), transport=spy)
    assert result.error_kind != "WriteRefused", result.error
    spy_record = Spy(factory().contract_api(host))
    # a binary answer (ASC gzip reports) cannot be redacted: a recorder rule, not the guard
    with contextlib.suppress(RecordingRefused):
        await record(factory(), start, start, tmp_path / "f.json", transport=spy_record)
    for sent in (spy.sent, spy_record.sent):
        assert sent
        assert all(allowed(connector.id, m, url) for m, url in sent)
        assert not {m for m, _ in sent} & {"PUT", "PATCH", "DELETE"}


# --- the guard itself ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("connector_id", "method", "url", "ok"),
    [
        ("app_store_connect", "GET", "https://api.appstoreconnect.apple.com/v1/salesReports?x=1", True),
        ("app_store_connect", "HEAD", "https://api.appstoreconnect.apple.com/v1/apps", True),
        (
            "app_store_connect",
            "POST",
            "https://api.appstoreconnect.apple.com/v1/analyticsReportRequests",
            False,
        ),
        (
            "google_play",
            "POST",
            "https://androidpublisher.googleapis.com/androidpublisher/v3/applications/a/edits",
            False,
        ),
        (
            "google_play",
            "DELETE",
            "https://androidpublisher.googleapis.com/androidpublisher/v3/applications/a/edits/1",
            False,
        ),
        (
            "google_play",
            "POST",
            "https://playdeveloperreporting.googleapis.com/v1beta1/apps/a/anrRateMetricSet:query",
            True,
        ),
        ("google_play", "POST", "https://oauth2.googleapis.com/token", True),
        ("ga4", "POST", "https://analyticsdata.googleapis.com/v1beta/properties/123:runReport", True),
        ("ga4", "POST", "https://analyticsadmin.googleapis.com/v1beta/properties/123/dataStreams", False),
        ("bigquery_bridge", "POST", "https://bigquery.googleapis.com/bigquery/v2/projects/p/jobs", False),
        (
            "google_ads",
            "POST",
            "https://googleads.googleapis.com/v26/customers/1/googleAds:searchStream",
            True,
        ),
        ("google_ads", "POST", "https://googleads.googleapis.com/v26/customers/1/campaigns:mutate", False),
        ("meta_ads", "POST", "https://graph.facebook.com/v26.0/act_1/insights", True),
        ("meta_ads", "POST", "https://graph.facebook.com/v26.0/120330000000000", False),
        ("apple_ads", "PUT", "https://api.ads.apple.com/v1/campaigns/1", False),
        ("apple_ads", "POST", "https://api.ads.apple.com/v1/campaigns/query", True),  # P11.20
        ("apple_ads", "POST", "https://api.ads.apple.com/v1/keywords/query", True),
        ("apple_ads", "POST", "https://api.ads.apple.com/v1/negative-keywords/query", True),
        ("apple_ads", "POST", f"{ASA_INSIGHTS}/impression-share/query", True),  # P11.21
        ("apple_ads", "POST", f"{ASA_INSIGHTS}/search-term-popularity/query", True),
        ("apple_ads", "POST", "https://api.ads.apple.com/v1/change-history/query", True),  # P11.22
        ("apple_ads", "GET", "https://api.ads.apple.com/v1/change-history/Campaign.1.0a-b", True),
        ("apple_ads", "POST", "https://api.ads.apple.com/v1/audit/changes/query", False),
        ("apple_ads", "POST", "https://api.ads.apple.com/v1/insights/search-terms/popularity/query", False),
        ("apple_ads", "POST", "https://api.ads.apple.com/v1/adgroups/1/keywords", False),
        ("apple_ads", "POST", "https://api.ads.apple.com/v1/keywords/bulk-create", False),
        ("apple_ads", "POST", "https://api.ads.apple.com/v1/negative-keywords/bulk-update", False),  # P11.23
        ("superwall", "POST", "https://api.superwall.com/v2/organizations/1/query", True),
        ("revenuecat", "GET", "https://api.revenuecat.com/v1/subscribers/app_user_1", False),
        ("revenuecat", "GET", "https://api.revenuecat.com/v2/projects/p/customers", True),
        ("revenuecat", "POST", "https://oauth2.googleapis.com/token", False),  # not its allowlist
        ("unknown", "POST", "https://api.example/v1/report", False),
        ("ga4", "PATCH", "https://analyticsdata.googleapis.com/v1beta/properties/123:runReport", False),
    ],
)
def test_guard_decisions(connector_id: str, method: str, url: str, ok: bool) -> None:
    assert allowed(connector_id, method, url) is ok


@pytest.mark.parametrize(
    "url",
    [
        "https://api.revenuecat.com./v1/subscribers/new-user",  # trailing-dot host, accepted by egress
        "https://API.RevenueCat.com/v1/subscribers/new-user",
        "https://api.revenuecat.com/v2/../v1/subscribers/new-user",  # HTTPX resolves dot segments
        "https://api.revenuecat.com/v2/./../v1/subscribers",
        "https://api.revenuecat.com/v1/x/%2e%2e/subscribers/new-user",
        "https://api.revenuecat.com/v1/%73ubscribers/new-user",  # percent-encoded unreserved letter
        "https://api.revenuecat.com//v1/subscribers/new-user",
        "https://api.revenuecat.com/V1/Subscribers/new-user",
    ],
)
def test_refused_reads_match_the_url_the_transport_sends(url: str) -> None:
    """P4 review r1: the refusal is checked on the canonical host and path, not the literal string."""
    assert allowed("revenuecat", "GET", url) is False
    assert allowed("revenuecat", "HEAD", url) is False


@pytest.mark.parametrize(
    "url",
    [
        # HTTPX removes the literal ".." with the encoded segment before it and sends
        # /v1/%73ubscribers/new-user; decoding first would resolve /new-user instead.
        "https://api.revenuecat.com/v1/%73ubscribers/%2e%2e/../new-user",
        "https://api.revenuecat.com/v1/%73ubscribers/%2E%2E/../new-user",
        "https://api.revenuecat.com/v1/subscribers/%2e/../new-user",
        "https://api.revenuecat.com/v1/%73ubscribers/x%2f..%2f/../new-user",
        "https://api.revenuecat.com/v1/x/..%2f/../subscribers/new-user",
    ],
)
def test_refused_reads_follow_the_transport_normalization_order(url: str) -> None:
    """P4 review r2: dot segments are resolved the way the transport does before any decoding."""
    assert allowed("revenuecat", "GET", url) is False
    assert allowed("revenuecat", "HEAD", url) is False


@pytest.mark.parametrize(
    ("raw", "sent"),
    [
        ("/v1/%73ubscribers/%2e%2e/../new-user", "/v1/%73ubscribers/new-user"),
        ("/a/./b/../c", "/a/c"),
        ("/a//../b", "/a/b"),
        ("/a/%2e%2e/b", "/a/%2e%2e/b"),
        ("/../a", "/a"),
        ("/a/b/..", "/a"),
    ],
)
def test_transport_path_matches_what_httpx_sends(raw: str, sent: str) -> None:
    import httpx

    assert transport_path(raw) == sent
    assert httpx.Request("GET", "https://example.com" + raw).url.raw_path.decode() == sent


def test_ambiguous_paths_are_refused_for_every_connector() -> None:
    """A path whose decode-first and transport-first readings differ is refused, whatever it matches."""
    asc_api = "https://api.appstoreconnect.apple.com"
    assert allowed("app_store_connect", "GET", f"{asc_api}/v1/a/%2e%2e/../b") is False
    assert allowed("app_store_connect", "GET", f"{asc_api}/v1/a%40b/../c") is True


@pytest.mark.parametrize(
    "url",
    [
        "https://analyticsdata.googleapis.com./v1beta/properties/123:runReport",
        "https://analyticsdata.googleapis.com/v1beta/properties/123/../../../v1beta/properties/1/x:runReport",
        "https://analyticsdata.googleapis.com/v1beta/properties/123:runReport/../../dataStreams",
        "https://analyticsdata.googleapis.com/v1beta/properties/%31%32%33:runReport",
    ],
)
def test_read_posts_pass_only_in_canonical_form(url: str) -> None:
    """A read POST is allowed only when its path is already canonical; a dotted or encoded form is refused."""
    assert allowed("ga4", "POST", url) is False


async def test_a_trailing_dot_next_page_never_reaches_the_inner_transport() -> None:
    async def inner(request: Request) -> ResponseLike:
        raise AssertionError("must not be called")

    guard = ReadOnlyTransport(inner, "revenuecat")
    with pytest.raises(WriteRefused):
        await guard(Request("GET", "https://api.revenuecat.com./v1/subscribers/new-user"))


async def test_a_refused_call_never_reaches_the_inner_transport() -> None:
    reached: list[Request] = []

    async def inner(request: Request) -> ResponseLike:
        reached.append(request)
        raise AssertionError("must not be called")

    guard = ReadOnlyTransport(inner, "google_play")
    with pytest.raises(WriteRefused, match="not a read call of google_play"):
        await guard(
            Request(
                "POST", "https://androidpublisher.googleapis.com/androidpublisher/v3/applications/a/edits?k=s"
            )
        )
    assert reached == []
    assert guard.refused == ["POST androidpublisher.googleapis.com/androidpublisher/v3/applications/a/edits"]


def test_every_table_entry_names_a_registered_connector() -> None:
    ids = {getattr(f, "id", None) for f in CONNECTORS}
    assert set(READ_POSTS) <= ids
    assert set(WRITE_STREAMS) <= ids
    assert all(c.method == "POST" for calls in READ_POSTS.values() for c in calls)


def test_record_cli_prints_the_skipped_streams(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    api = FakeGooglePlayApi(developer=play_sample())

    def factory() -> GooglePlayConnector:
        return GooglePlayConnector(package=MAGIC_WEATHER)

    factory.id = "google_play"  # type: ignore[attr-defined]
    out = tmp_path / "f.json"
    code = main(
        ["dev", "record", "google_play", "--start", "2026-01-05", "--end", "2026-01-07", "--out", str(out)],
        connectors=[factory],
        transport=api,
    )
    assert code == 0, capsys.readouterr().err
    assert "skipped (needs a write, read-only guard): releases:" in capsys.readouterr().out
