# SPDX-License-Identifier: AGPL-3.0-only

"""P4.08: sign in with the user's own OAuth client (oauth2_user sources, Google Ads).

The panel starts a sign-in for a saved connection (client ID and secret): MIA answers the consent URL with a
PKCE S256 challenge and a one-time state, for a callback on a loopback host or under the public URL only.
The callback page hands back state and code; the code is traded once with the verifier for a refresh token,
which joins the sealed credential (never shown, U-08), and the next connection test reads the account. An
unknown, used or expired state is refused; a refused code is a readable card error without the code.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.google_ads import GoogleAdsConnector
from mia.connectors.google_ads.fake import FakeGoogleAdsApi, docs_credential, docs_sample
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.panel_api.user_oauth import PENDING_TTL
from mia.state.settings import set_public_url
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
CALLBACK = "http://127.0.0.1:8484/oauth/callback"


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def api() -> FakeGoogleAdsApi:
    return FakeGoogleAdsApi(accounts=[docs_sample()])


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def client(data_dir: Path, api: FakeGoogleAdsApi, clock: Clock) -> Iterator[TestClient]:
    app = create_app()
    app.state.source_connectors = {"google_ads": GoogleAdsConnector(transport=api)}
    app.state.clock = clock  # the panel's clock (P17.08: the pending sign-in is a human_links row)
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        yield c


def _post(client: TestClient, path: str, body: object = None) -> Any:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return client.post(path, json=body, headers={CSRF_HEADER: csrf_token(token)})


def _connect(client: TestClient) -> str:
    values = {k: v for k, v in docs_credential().items() if k != "refresh_token"}
    response = _post(client, "/api/sources/google_ads/connections", {"display_name": "Ads", "values": values})
    assert response.status_code == 201, response.text
    detail = response.json()
    assert detail["user_oauth"] is True
    return str(detail["connection"]["connection_id"])


def _start(client: TestClient, connection_id: str, redirect: str = CALLBACK) -> Any:
    return _post(client, f"/api/connections/{connection_id}/oauth/start", {"redirect_uri": redirect})


def test_routes_need_a_session_and_csrf(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.post("/api/connections/c/oauth/start", json={"redirect_uri": CALLBACK}).status_code == 401
        assert c.post("/api/oauth/complete", json={"state": "s", "code": "c"}).status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        assert c.post("/api/oauth/complete", json={"state": "s", "code": "c"}).status_code == 403


def test_sign_in_stores_the_refresh_token_and_the_test_reads_the_account(
    client: TestClient, api: FakeGoogleAdsApi
) -> None:
    connection_id = _connect(client)
    failed = _post(client, f"/api/connections/{connection_id}/test").json()
    assert failed["ok"] is False
    assert "Sign in with Google" in failed["error"]["reason"]

    started = _start(client, connection_id)
    assert started.status_code == 200, started.text
    query = {k: v[0] for k, v in parse_qs(urlsplit(started.json()["authorization_url"]).query).items()}
    assert (query["redirect_uri"], query["code_challenge_method"], query["access_type"]) == (
        CALLBACK,
        "S256",
        "offline",
    )
    code = api.authorize(query["code_challenge"], CALLBACK)  # the user consents; Google redirects back
    done = _post(client, "/api/oauth/complete", {"state": query["state"], "code": code})
    assert done.json() == {"ok": True, "connection_id": connection_id, "error": None}
    # the state is used once
    assert _post(client, "/api/oauth/complete", {"state": query["state"], "code": code}).status_code == 400

    detail = client.get(f"/api/connections/{connection_id}").json()
    assert detail["connection"]["status"] == "untested"
    assert not any(t in client.get(f"/api/connections/{connection_id}").text for t in api.refresh_tokens)
    tested = _post(client, f"/api/connections/{connection_id}/test").json()
    assert tested["ok"] is True, tested
    assert tested["message"].startswith("Account MagicWeather Ads (1234567890) is readable")


def test_a_refused_code_is_a_readable_error_without_the_code(
    client: TestClient, api: FakeGoogleAdsApi
) -> None:
    connection_id = _connect(client)
    query = parse_qs(urlsplit(_start(client, connection_id).json()["authorization_url"]).query)
    result = _post(
        client, "/api/oauth/complete", {"state": query["state"][0], "code": "4/forged-code"}
    ).json()
    assert result["ok"] is False
    assert result["error"]["kind"] == "AuthError"
    assert "sign-in code" in result["error"]["reason"]
    assert "4/forged-code" not in str(result)


def test_an_expired_sign_in_is_refused(client: TestClient, api: FakeGoogleAdsApi, clock: Clock) -> None:
    connection_id = _connect(client)
    query = parse_qs(urlsplit(_start(client, connection_id).json()["authorization_url"]).query)
    code = api.authorize(query["code_challenge"][0], CALLBACK)
    clock.now += PENDING_TTL + timedelta(seconds=1)
    assert _post(client, "/api/oauth/complete", {"state": query["state"][0], "code": code}).status_code == 400


def test_a_started_sign_in_survives_a_restart_and_keeps_only_hashes(
    data_dir: Path, api: FakeGoogleAdsApi
) -> None:
    """P17.08: the pending sign-in is a ``human_links`` row plus a sealed verifier, not process memory."""
    from sqlalchemy import select

    from mia.state import SqliteRecordStore
    from mia.state.human_links import link_hash, sealed_record_id
    from mia.state.schema import human_links
    from mia.vault import Vault

    app = create_app()
    app.state.source_connectors = {"google_ads": GoogleAdsConnector(transport=api)}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        connection_id = _connect(c)
        query = {
            k: v[0]
            for k, v in parse_qs(urlsplit(_start(c, connection_id).json()["authorization_url"]).query).items()
        }
        engine = app.state.state_engine
        with engine.connect() as conn:
            rows = conn.execute(select(human_links)).fetchall()
        assert [(r.purpose, r.subject, r.link_hash) for r in rows] == [
            ("oauth", connection_id, link_hash(query["state"]))
        ]
        assert query["state"] not in str([list(r) for r in rows])  # only the hash is stored (U-08)
        vault = Vault(app.state.master_key.key, SqliteRecordStore(engine))
        assert vault.exists(sealed_record_id(link_hash(query["state"])))
    code = api.authorize(query["code_challenge"], CALLBACK)

    again = create_app()  # a restart between the start and the callback
    again.state.source_connectors = {"google_ads": GoogleAdsConnector(transport=api)}
    with TestClient(again) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        done = _post(c, "/api/oauth/complete", {"state": query["state"], "code": code})
        assert done.json() == {"ok": True, "connection_id": connection_id, "error": None}
        vault = Vault(again.state.master_key.key, SqliteRecordStore(again.state.state_engine))
        assert not vault.exists(sealed_record_id(link_hash(query["state"])))  # the verifier is gone (S-01)
        assert _post(c, "/api/oauth/complete", {"state": query["state"], "code": code}).status_code == 400


def test_an_agent_link_id_is_never_a_sign_in_state(client: TestClient) -> None:
    """The agent's own ``oauth`` link cannot be completed as if it were a started sign-in."""
    from mia.state.human_links import HumanLinkStore

    connection_id = _connect(client)
    link = HumanLinkStore(client.app.state.state_engine).create(  # type: ignore[attr-defined]
        "oauth", principal="token-1", subject=connection_id
    )
    assert _post(client, "/api/oauth/complete", {"state": link.link_id, "code": "c"}).status_code == 400
    assert (
        HumanLinkStore(client.app.state.state_engine).live(  # type: ignore[attr-defined]
            link.link_id, purpose="oauth"
        )
        is not None
    )


@pytest.mark.parametrize(
    "redirect",
    [
        "https://evil.example/oauth/callback",
        "http://192.168.1.5:8484/oauth/callback",
        "http://127.0.0.1:8484/other",
        "http://127.0.0.1:8484/oauth/callback?x=1",
        "http://127.0.0.1/oauth/callback",
        "https://mia.example.com/oauth/callback",  # no public URL configured
    ],
)
def test_the_callback_must_be_loopback_or_the_public_url(client: TestClient, redirect: str) -> None:
    connection_id = _connect(client)
    assert _start(client, connection_id, redirect).status_code == 422


def test_the_public_url_callback_is_accepted(client: TestClient) -> None:
    set_public_url(client.app.state.state_engine, "https://mia.example.com")  # type: ignore[attr-defined]
    connection_id = _connect(client)
    assert _start(client, connection_id, "https://mia.example.com/oauth/callback").status_code == 200


def test_a_source_without_user_oauth_cannot_start(client: TestClient) -> None:
    assert _start(client, "missing").status_code == 404


def test_tiktok_sign_in_trades_the_auth_code_for_the_permanent_token(data_dir: Path) -> None:
    """P6.04: TikTok's advertiser authorization through the same routes; the token is sealed, never shown."""
    from mia.connectors.tiktok_ads import TikTokAdsConnector
    from mia.connectors.tiktok_ads.fake import GOOD_AUTH_CODE, FakeTikTokApi
    from mia.connectors.tiktok_ads.fake import docs_credential as tiktok_credential
    from mia.connectors.tiktok_ads.fake import docs_sample as tiktok_sample

    api = FakeTikTokApi(advertisers=[tiktok_sample()], token="tiktok-permanent-token-0001")  # noqa: S106
    app = create_app()
    tiktok = TikTokAdsConnector(transport=api)
    tiktok.schedulable = True  # P14.08: the shipped card saves no key yet; this test covers the sign-in only
    app.state.source_connectors = {"tiktok_ads": tiktok}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        values = {k: v for k, v in tiktok_credential().items() if k != "access_token"}
        created = _post(
            c, "/api/sources/tiktok_ads/connections", {"display_name": "TikTok", "values": values}
        )
        assert created.status_code == 201, created.text
        assert created.json()["user_oauth"] is True
        connection_id = str(created.json()["connection"]["connection_id"])
        assert (
            "Sign in with TikTok"
            in _post(c, f"/api/connections/{connection_id}/test").json()["error"]["reason"]
        )
        url = _start(c, connection_id).json()["authorization_url"]
        assert url.startswith("https://business-api.tiktok.com/portal/auth?")
        state = parse_qs(urlsplit(url).query)["state"][0]
        done = _post(c, "/api/oauth/complete", {"state": state, "code": GOOD_AUTH_CODE})
        assert done.json() == {"ok": True, "connection_id": connection_id, "error": None}
        assert api.token not in c.get(f"/api/connections/{connection_id}").text  # U-08
        tested = _post(c, f"/api/connections/{connection_id}/test").json()
        assert tested["ok"] is True, tested
        assert tested["message"].startswith("Advertiser MagicWeather TikTok")


def test_google_ads_service_account_connects_without_sign_in_and_enables_writes(
    client: TestClient, api: FakeGoogleAdsApi
) -> None:
    """Google Ads accepts a service account JSON key directly (no browser OAuth sign-in, P4.17)."""
    from mia.connectors.google_play.fake import docs_credential as play_credential
    from mia.connectors.google_play.fake import docs_key

    sa_json = play_credential(docs_key())["service_account_json"]
    # Customer ID alone without OAuth client or service account JSON is refused.
    empty = _post(
        client,
        "/api/sources/google_ads/connections",
        {"display_name": "Ads", "values": {"customer_id": "123-456-7890"}},
    )
    assert empty.status_code == 422

    # Service account JSON tests and saves immediately via /connect.
    values = {"customer_id": "123-456-7890", "service_account_json": sa_json}
    connected = _post(client, "/api/sources/google_ads/connect", {"display_name": "Ads SA", "values": values})
    assert connected.status_code == 200, connected.text
    body = connected.json()
    assert body["ok"] is True, body
    cid = str(body["connection_id"])
    detail = client.get(f"/api/connections/{cid}").json()
    assert detail["user_oauth"] is False
    assert detail["connection"]["needs_sign_in"] is False
    assert detail["connection"]["status"] == "active"
    assert "PRIVATE KEY" not in client.get(f"/api/connections/{cid}").text  # U-08

    # Enabling writes with a service account JSON key works through PUT /writes; without it, 409 stays.
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    refused = client.put(
        f"/api/connections/{cid}/writes",
        json={"values": {"customer_id": "123-456-7890"}},
        headers={CSRF_HEADER: csrf_token(token)},
    )
    assert refused.status_code == 409
    enabled = client.put(
        f"/api/connections/{cid}/writes",
        json={"values": values},
        headers={CSRF_HEADER: csrf_token(token)},
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["connection"]["writes_enabled"] is True
