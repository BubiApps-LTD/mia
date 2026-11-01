# SPDX-License-Identifier: AGPL-3.0-only

"""oauth:test (P10.01, S-03, S-09, ADR-0018): spec conformance of MIA's OAuth 2.1 authorization server.

Runs against the real app with a public HTTPS URL and a fixture client lookup (client registration is P10.02):

- RFC 9728 protected resource metadata for ``<public URL>/mcp`` and RFC 8414 server metadata (S256 only,
  RFC 9207 ``iss`` supported); nothing is published without a public URL;
- ``401`` from ``/mcp`` with ``WWW-Authenticate: Bearer resource_metadata=…`` (``invalid_token`` when a
  token was presented);
- the authorization code flow with PKCE ``S256``: consent is the panel login (password, TOTP when enabled,
  login rate limit), the redirect carries ``code``, ``state`` and ``iss``; errors go back with ``iss`` once
  the client and redirect URI are trusted and are shown otherwise;
- RFC 8707: the resource is checked at the authorization and token endpoints and the access token works only
  for the current resource URL;
- single-use codes (a replay revokes the grant), refresh token rotation (a replay revokes the grant), expiry,
  public and confidential client authentication, scopes; only hashes are stored (U-08).
"""

import base64
import hashlib
import secrets
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine

from mia.app import create_app
from mia.mcp.server import apply_public_url
from mia.oauth.clients import OAuthClient, hash_secret
from mia.oauth.server import AS_METADATA_PATH, AUTHORIZE_PATH, PRM_PATH, TOKEN_PATH
from mia.oauth.store import ACCESS_LIFETIME, CODE_LIFETIME, GrantError, OAuthStore
from mia.panel_api.security import CLIENT_FAILURES, PanelAuth, totp_code
from mia.state.settings import set_public_url

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
ISSUER = "https://mia.example.test"
RESOURCE = f"{ISSUER}/mcp"
REDIRECT = "https://client.example.test/callback"
PUBLIC = OAuthClient("https://client.example.test/meta.json", "Example Agent", (REDIRECT,))
SECRET = "s3cret-of-the-confidential-client"  # noqa: S105 - a fixture secret
CONFIDENTIAL = OAuthClient("pre-registered", "Pre-registered Agent", (REDIRECT,), hash_secret(SECRET))
CLIENTS = {c.client_id: c for c in (PUBLIC, CONFIDENTIAL)}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "oauth", "version": "0"},
    },
}


async def _clients(client_id: str) -> OAuthClient | None:
    return CLIENTS.get(client_id)


def _engine(client: TestClient) -> Engine:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    assert isinstance(engine, Engine)
    return engine


@pytest.fixture
def plain() -> Iterator[TestClient]:
    """The app without a public URL (OAuth off)."""
    with TestClient(create_app(), base_url=ISSUER) as test_client:
        test_client.app.state.oauth_clients = _clients  # type: ignore[attr-defined]
        yield test_client


@pytest.fixture
def client(plain: TestClient) -> TestClient:
    """The app with the admin password set and the public HTTPS URL configured."""
    assert plain.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
    plain.cookies.clear()  # consent never relies on a panel session
    _public_url(plain, ISSUER)
    return plain


def _public_url(client: TestClient, url: str | None) -> None:
    """What the panel's Settings page does: store the URL and refill the MCP Host/Origin allowlist."""
    set_public_url(_engine(client), url)
    apply_public_url(client.app.state.mcp_server, url)  # type: ignore[attr-defined]


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def _auth_params(challenge: str, **overrides: str | None) -> dict[str, str]:
    params: dict[str, str | None] = {
        "response_type": "code",
        "client_id": PUBLIC.client_id,
        "redirect_uri": REDIRECT,
        "state": "st-123",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "read",
        "resource": RESOURCE,
    }
    params.update(overrides)
    return {k: v for k, v in params.items() if v is not None}


def _query(response: Response) -> dict[str, str]:
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    assert location.startswith(REDIRECT + "?")
    return {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}


def _consent(client: TestClient, params: dict[str, str], **form: str) -> Response:
    return client.post(
        AUTHORIZE_PATH,
        data={**params, "password": PASSWORD, "decision": "allow", **form},
        headers={"Origin": ISSUER},
        follow_redirects=False,
    )


def _code(client: TestClient, challenge: str, **overrides: str | None) -> str:
    query = _query(_consent(client, _auth_params(challenge, **overrides)))
    assert query["iss"] == ISSUER
    assert query["state"] == "st-123"
    return query["code"]


def _exchange(client: TestClient, code: str, verifier: str, **extra: str) -> Response:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT,
        "client_id": PUBLIC.client_id,
        "code_verifier": verifier,
        "resource": RESOURCE,
        **extra,
    }
    return client.post(TOKEN_PATH, data=form)


def _tokens(client: TestClient, scope: str = "read") -> dict[str, Any]:
    verifier, challenge = _pkce()
    response = _exchange(client, _code(client, challenge, scope=scope), verifier)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = dict(response.json())
    assert body["token_type"] == "Bearer"  # noqa: S105 - a token type
    assert body["expires_in"] == int(ACCESS_LIFETIME.total_seconds())
    return body


def _mcp(client: TestClient, token: str | None) -> Response:
    headers = dict(MCP_HEADERS)
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return client.post("/mcp", json=INIT, headers=headers)


# --- metadata and the 401 challenge -------------------------------------------------------------------------


def test_nothing_is_published_without_a_public_url(plain: TestClient) -> None:
    for path in (PRM_PATH, AS_METADATA_PATH, AUTHORIZE_PATH):
        assert plain.get(path).status_code == 404
    assert plain.post(TOKEN_PATH, data={"grant_type": "authorization_code"}).status_code == 404
    refused = _mcp(plain, None)
    assert refused.status_code == 401
    assert "resource_metadata" not in refused.headers.get("www-authenticate", "")


def test_protected_resource_metadata_rfc9728(client: TestClient) -> None:
    response = client.get(PRM_PATH)
    assert response.status_code == 200
    body = response.json()
    assert body["resource"] == RESOURCE
    assert body["authorization_servers"] == [ISSUER]
    assert body["scopes_supported"] == ["read", "propose"]
    assert body["bearer_methods_supported"] == ["header"]
    assert (
        client.get("/.well-known/oauth-protected-resource").status_code == 404
    )  # only the path-specific URL


def test_authorization_server_metadata_rfc8414(client: TestClient) -> None:
    body = client.get(AS_METADATA_PATH).json()
    assert body["issuer"] == ISSUER
    assert body["authorization_endpoint"] == ISSUER + AUTHORIZE_PATH
    assert body["token_endpoint"] == ISSUER + TOKEN_PATH
    assert body["response_types_supported"] == ["code"]
    assert body["code_challenge_methods_supported"] == ["S256"]
    assert body["authorization_response_iss_parameter_supported"] is True
    assert set(body["grant_types_supported"]) == {"authorization_code", "refresh_token"}
    assert "none" in body["token_endpoint_auth_methods_supported"]


def test_mcp_401_names_the_resource_metadata(client: TestClient) -> None:
    missing = _mcp(client, None)
    assert missing.status_code == 401
    challenge = missing.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert f'resource_metadata="{ISSUER}{PRM_PATH}"' in challenge
    assert "error=" not in challenge  # RFC 6750 §3.1: no error code when no credentials were sent
    wrong = _mcp(client, "mia_at_" + "x" * 43)
    assert wrong.status_code == 401
    assert 'error="invalid_token"' in wrong.headers["www-authenticate"]
    assert f'resource_metadata="{ISSUER}{PRM_PATH}"' in wrong.headers["www-authenticate"]


# --- authorization endpoint ---------------------------------------------------------------------------------


def test_consent_page_is_the_panel_login(client: TestClient) -> None:
    _, challenge = _pkce()
    page = client.get(AUTHORIZE_PATH, params=_auth_params(challenge))
    assert page.status_code == 200
    assert "Example Agent" in page.text
    assert 'name="password"' in page.text
    assert page.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    wrong = client.post(
        AUTHORIZE_PATH,
        data={**_auth_params(challenge), "password": "not the password", "decision": "allow"},
        follow_redirects=False,
    )
    assert wrong.status_code == 403
    assert "location" not in wrong.headers
    denied = client.post(
        AUTHORIZE_PATH, data={**_auth_params(challenge), "decision": "deny"}, follow_redirects=False
    )
    query = _query(denied)
    assert query["error"] == "access_denied"
    assert query["iss"] == ISSUER
    assert query["state"] == "st-123"
    assert "code" not in query


def test_consent_counts_toward_the_login_rate_limit(client: TestClient) -> None:
    _, challenge = _pkce()
    for _ in range(CLIENT_FAILURES):
        bad = _consent(client, _auth_params(challenge), password="wrong password!")  # noqa: S106
        assert bad.status_code == 403
    limited = _consent(client, _auth_params(challenge))
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0


def test_consent_needs_the_totp_code_when_enabled(client: TestClient) -> None:
    auth = client.app.state.panel_auth  # type: ignore[attr-defined]
    assert isinstance(auth, PanelAuth)
    enrollment = auth.begin_totp()
    step = int(datetime.now(UTC).timestamp()) // 30
    auth.enable_totp(totp_code(enrollment.secret, step - 1))
    _, challenge = _pkce()
    assert 'name="totp_code"' in client.get(AUTHORIZE_PATH, params=_auth_params(challenge)).text
    assert _consent(client, _auth_params(challenge)).status_code == 403
    ok = _consent(client, _auth_params(challenge), totp_code=totp_code(enrollment.secret, step))
    assert "code" in _query(ok)


def test_cross_origin_consent_is_refused(client: TestClient) -> None:
    _, challenge = _pkce()
    response = client.post(
        AUTHORIZE_PATH,
        data={**_auth_params(challenge), "password": PASSWORD, "decision": "allow"},
        headers={"Origin": "https://evil.example.test"},
        follow_redirects=False,
    )
    assert response.status_code == 403
    assert "location" not in response.headers


@pytest.mark.parametrize(
    "overrides",
    [
        {"client_id": "https://unknown.example.test/meta.json"},
        {"client_id": None},
        {"redirect_uri": "https://evil.example.test/callback"},
        {"redirect_uri": REDIRECT + "/extra"},
    ],
)
def test_untrusted_client_or_redirect_is_never_redirected(
    client: TestClient, overrides: dict[str, str]
) -> None:
    _, challenge = _pkce()
    for response in (
        client.get(AUTHORIZE_PATH, params=_auth_params(challenge, **overrides), follow_redirects=False),
        _consent(client, _auth_params(challenge, **overrides)),
    ):
        assert response.status_code == 400
        assert "location" not in response.headers


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"code_challenge": None}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge_method": None}, "invalid_request"),
        ({"scope": "read admin"}, "invalid_scope"),
        ({"resource": "https://other.example.test/mcp"}, "invalid_target"),
        ({"resource": f"{ISSUER}/api"}, "invalid_target"),
    ],
)
def test_authorization_errors_go_back_with_iss(
    client: TestClient, overrides: dict[str, str], error: str
) -> None:
    _, challenge = _pkce()
    response = client.get(AUTHORIZE_PATH, params=_auth_params(challenge, **overrides), follow_redirects=False)
    query = _query(response)
    assert query["error"] == error
    assert query["iss"] == ISSUER
    assert query["state"] == "st-123"
    assert "code" not in query


def test_repeated_parameters_are_refused(client: TestClient) -> None:
    _, challenge = _pkce()
    query = "&".join(f"{k}={v}" for k, v in _auth_params(challenge).items()) + "&scope=propose"
    response = client.get(f"{AUTHORIZE_PATH}?{query}", follow_redirects=False)
    assert response.status_code == 400
    assert "location" not in response.headers


# --- token endpoint -----------------------------------------------------------------------------------------


def test_full_flow_reaches_mcp_with_the_granted_scope(client: TestClient) -> None:
    tokens = _tokens(client)
    assert tokens["scope"] == "read"
    assert _mcp(client, tokens["access_token"]).status_code == 200
    both = _tokens(client, scope="read propose")
    assert both["scope"] == "read propose"
    default_scope = _tokens(client, scope="")
    assert default_scope["scope"] == "read"


def test_pkce_is_enforced(client: TestClient) -> None:
    verifier, challenge = _pkce()
    code = _code(client, challenge)
    other, _ = _pkce()
    assert _exchange(client, code, other).json()["error"] == "invalid_grant"
    code = _code(client, challenge)
    response = client.post(
        TOKEN_PATH,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": PUBLIC.client_id,
        },
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"
    code = _code(client, challenge)
    assert _exchange(client, code, verifier).status_code == 200


def test_code_is_bound_to_redirect_uri_client_and_resource(client: TestClient) -> None:
    verifier, challenge = _pkce()
    code = _code(client, challenge)
    assert _exchange(client, code, verifier, redirect_uri=REDIRECT + "/x").json()["error"] == "invalid_grant"
    code = _code(client, challenge)
    foreign = _exchange(client, code, verifier, resource="https://other.example.test/mcp")
    assert foreign.status_code == 400
    assert foreign.json()["error"] == "invalid_target"
    code = _code(client, challenge)
    stolen = _exchange(
        client, code, verifier, client_id=CONFIDENTIAL.client_id, client_secret=SECRET
    )  # another client presenting the code
    assert stolen.json()["error"] == "invalid_grant"


def test_code_replay_revokes_the_grant(client: TestClient) -> None:
    verifier, challenge = _pkce()
    code = _code(client, challenge)
    first = _exchange(client, code, verifier)
    assert first.status_code == 200
    access = first.json()["access_token"]
    assert _mcp(client, access).status_code == 200
    replay = _exchange(client, code, verifier)
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    assert _mcp(client, access).status_code == 401


def test_refresh_rotates_and_a_replay_revokes_the_grant(client: TestClient) -> None:
    tokens = _tokens(client, scope="read propose")
    refresh = {
        "grant_type": "refresh_token",
        "client_id": PUBLIC.client_id,
        "refresh_token": tokens["refresh_token"],
    }
    widened = client.post(TOKEN_PATH, data={**refresh, "scope": "read propose admin"})
    assert widened.json()["error"] == "invalid_scope"
    rotated = client.post(TOKEN_PATH, data={**refresh, "resource": RESOURCE})
    assert rotated.status_code == 200, rotated.text
    new = rotated.json()
    assert new["refresh_token"] != tokens["refresh_token"]
    assert new["scope"] == "read propose"
    assert _mcp(client, tokens["access_token"]).status_code == 401  # the old access token ended
    assert _mcp(client, new["access_token"]).status_code == 200
    replay = client.post(TOKEN_PATH, data=refresh)
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    assert _mcp(client, new["access_token"]).status_code == 401  # the whole grant is revoked
    after = client.post(TOKEN_PATH, data={**refresh, "refresh_token": new["refresh_token"]})
    assert after.json()["error"] == "invalid_grant"


def test_refresh_can_narrow_but_never_widen(client: TestClient) -> None:
    tokens = _tokens(client)
    refresh = {
        "grant_type": "refresh_token",
        "client_id": PUBLIC.client_id,
        "refresh_token": tokens["refresh_token"],
    }
    assert (
        client.post(TOKEN_PATH, data={**refresh, "scope": "read propose"}).json()["error"] == "invalid_scope"
    )


def test_access_token_is_bound_to_the_resource_url(client: TestClient) -> None:
    access = _tokens(client)["access_token"]
    _public_url(client, "https://moved.example.test")
    moved = client.post(
        "/mcp",
        json=INIT,
        headers={**MCP_HEADERS, "Authorization": f"Bearer {access}", "Host": "moved.example.test"},
    )
    assert moved.status_code == 401
    _public_url(client, None)
    assert _mcp(client, access).status_code == 401  # OAuth off: no OAuth token is admitted


def test_confidential_client_authentication(client: TestClient) -> None:
    verifier, challenge = _pkce()
    params = {"client_id": CONFIDENTIAL.client_id}
    form = {"grant_type": "authorization_code", "redirect_uri": REDIRECT, "code_verifier": verifier}
    code = _code(client, challenge, **params)
    no_secret = client.post(TOKEN_PATH, data={**form, "code": code, "client_id": CONFIDENTIAL.client_id})
    assert no_secret.status_code == 401
    assert no_secret.json()["error"] == "invalid_client"
    wrong = client.post(TOKEN_PATH, data={**form, "code": code}, auth=(CONFIDENTIAL.client_id, "wrong"))
    assert wrong.status_code == 401
    assert "www-authenticate" in wrong.headers
    basic = client.post(TOKEN_PATH, data={**form, "code": code}, auth=(CONFIDENTIAL.client_id, SECRET))
    assert basic.status_code == 200, basic.text
    code = _code(client, challenge, **params)
    post = client.post(
        TOKEN_PATH, data={**form, "code": code, "client_id": CONFIDENTIAL.client_id, "client_secret": SECRET}
    )
    assert post.status_code == 200
    public_with_secret = _exchange(client, _code(client, challenge), verifier, client_secret="anything")  # noqa: S106
    assert public_with_secret.status_code == 401


def test_token_endpoint_refuses_malformed_requests(client: TestClient) -> None:
    base = {"client_id": PUBLIC.client_id}
    assert (
        client.post(TOKEN_PATH, data={**base, "grant_type": "password"}).json()["error"]
        == "unsupported_grant_type"
    )
    assert client.post(TOKEN_PATH, data={**base, "grant_type": "authorization_code"}).json()["error"] == (
        "invalid_request"
    )
    as_json = client.post(TOKEN_PATH, json={**base, "grant_type": "authorization_code", "code": "x"})
    assert as_json.status_code == 400
    assert as_json.json()["error"] == "invalid_request"
    unknown = client.post(
        TOKEN_PATH, data={"client_id": "nobody", "grant_type": "authorization_code", "code": "x"}
    )
    assert unknown.status_code == 401
    assert unknown.json()["error"] == "invalid_client"


def test_only_hashes_are_stored(client: TestClient, data_dir: Path) -> None:
    verifier, challenge = _pkce()
    code = _code(client, challenge)
    tokens = _exchange(client, code, verifier).json()
    dump = "\n".join(sqlite3.connect(data_dir / "state.sqlite").iterdump())
    for value in (code, tokens["access_token"], tokens["refresh_token"]):
        assert value not in dump
        assert hashlib.sha256(value.encode()).hexdigest() in dump


# --- lifetimes (store with a clock) -------------------------------------------------------------------------


def test_codes_and_access_tokens_expire(client: TestClient) -> None:
    now = [datetime(2026, 10, 31, 12, 0, tzinfo=UTC)]
    store = OAuthStore(_engine(client), clock=lambda: now[0])
    verifier, challenge = _pkce()

    def issue() -> str:
        return store.issue_code(
            client_id=PUBLIC.client_id,
            redirect_uri=REDIRECT,
            code_challenge=challenge,
            scopes=("read",),
            resource=RESOURCE,
        )

    late = issue()
    now[0] += CODE_LIFETIME + timedelta(seconds=1)
    with pytest.raises(GrantError, match="expired"):
        store.exchange_code(
            code=late,
            client_id=PUBLIC.client_id,
            redirect_uri=REDIRECT,
            code_verifier=verifier,
            resource=None,
        )
    issued = store.exchange_code(
        code=issue(), client_id=PUBLIC.client_id, redirect_uri=REDIRECT, code_verifier=verifier, resource=None
    )
    seen = store.verify(issued.access_token, RESOURCE)
    assert seen is not None
    assert seen.scopes == ["read"]
    assert seen.resource == RESOURCE
    assert seen.projects is None
    assert store.verify(issued.access_token, "https://other.example.test/mcp") is None
    now[0] += ACCESS_LIFETIME
    assert store.verify(issued.access_token, RESOURCE) is None
    assert "***" in repr(issued)
    assert issued.access_token not in repr(issued)
