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
import json
import secrets
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import anyio
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine

from mia.app import create_app
from mia.connectors.base.fetch import RestrictedFetcher
from mia.connectors.base.http import Request as FetchRequest
from mia.connectors.base.http import Response as FetchResponse
from mia.mcp import tokens as tokens_module
from mia.mcp.server import apply_public_url
from mia.mcp.tokens import StateTokenVerifier, TokenStore
from mia.mcp.tools import TOOL_SCOPES
from mia.oauth.cimd import CACHE_TTL, CimdResolver
from mia.oauth.clients import OAuthClient, hash_secret
from mia.oauth.registry import CLIENT_ID_PREFIX, MAX_DYNAMIC_CLIENTS, ClientRegistry, client_lookup
from mia.oauth.server import (
    AS_METADATA_PATH,
    AUTHORIZE_PATH,
    PRM_PATH,
    REGISTER_PATH,
    TOKEN_PATH,
    OAuthTokenVerifier,
)
from mia.oauth.store import ACCESS_LIFETIME, ACCESS_PREFIX, CODE_LIFETIME, SCOPES, GrantError, OAuthStore
from mia.panel_api.security import (
    CLIENT_FAILURES,
    CSRF_HEADER,
    SESSION_COOKIE,
    PanelAuth,
    csrf_token,
    totp_code,
)
from mia.state.projects import ProjectStore
from mia.state.settings import set_oauth_dcr_enabled, set_public_url
from tests._admin_setup import setup_code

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
    assert (
        plain.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(plain)}).status_code
        == 201
    )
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
    # ADR-0039 (sync), ADR-0045 (configure, secrets, admin; P16.06), ADR-0051 (memory; P18.12)
    assert body["scopes_supported"] == ["read", "sync", "propose", "memory", "configure", "secrets", "admin"]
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
    # P16.06, P18.12
    assert body["scopes_supported"] == ["read", "sync", "propose", "memory", "configure", "secrets", "admin"]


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


def test_panel_token_with_an_oauth_like_secret_is_still_verified(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """About 1 in 262,144 panel tokens start with ``mia_at_``; such a token must still reach MCP (P10.08)."""
    forced = "at_" + secrets.token_urlsafe(30)[:40]
    monkeypatch.setattr(f"{tokens_module.__name__}.secrets.token_urlsafe", lambda _n: forced)
    issued = TokenStore(_engine(client)).create("lookalike")
    monkeypatch.undo()
    assert issued.token.startswith(ACCESS_PREFIX)
    assert _mcp(client, issued.token).status_code == 200
    assert _mcp(client, None).status_code == 401
    assert _mcp(client, issued.token[:-1] + ("A" if issued.token[-1] != "A" else "B")).status_code == 401
    # OAuth off (no public URL, so no resource to bind to): the verifier still admits the panel token.
    set_public_url(_engine(client), None)
    verifier = OAuthTokenVerifier(StateTokenVerifier(lambda: _engine(client)), lambda: _engine(client))
    verified = anyio.run(verifier.verify_token, issued.token)
    assert verified is not None
    assert verified.client_id == issued.info.token_id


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


def test_a_replayed_totp_code_keeps_the_project_choice(client: TestClient) -> None:
    """P17 review (R1-1): with TOTP on, the code that opened the project list is used up. Allowing with the
    chosen projects and that same code is refused (no replay), but the answer keeps the choice, so the next
    code completes the consent in one step instead of reopening the list. No project name is shown."""
    ProjectStore(_engine(client)).create_project("Secret Launch", project_id="prj-secret")
    ProjectStore(_engine(client)).create_project("Other", project_id="prj-other")
    auth = client.app.state.panel_auth  # type: ignore[attr-defined]
    assert isinstance(auth, PanelAuth)
    enrollment = auth.begin_totp()
    step = int(datetime.now(UTC).timestamp()) // 30
    auth.enable_totp(totp_code(enrollment.secret, step - 1))
    verifier, challenge = _pkce()
    first = totp_code(enrollment.secret, step)
    listed = _consent(client, _auth_params(challenge), project_access="chosen", totp_code=first)
    assert (listed.status_code, "location" in listed.headers) == (200, False)
    assert 'name="project" value="prj-secret"' in listed.text

    replayed = _consent(
        client, _auth_params(challenge), project_access="chosen", project="prj-secret", totp_code=first
    )
    assert replayed.status_code == 403, replayed.text  # the used code is still refused
    assert "location" not in replayed.headers
    assert 'name="project_access" value="chosen" checked' in replayed.text
    assert '<input type="hidden" name="project" value="prj-secret">' in replayed.text  # the choice is kept
    assert "Secret Launch" not in replayed.text  # still no project named before the password
    assert "prj-other" not in replayed.text

    # the next code, with the form as returned, completes the consent in one step
    query = _query(
        _consent(
            client,
            _auth_params(challenge),
            project_access="chosen",
            project="prj-secret",
            totp_code=totp_code(enrollment.secret, step + 1),
        )
    )
    granted = _exchange(client, query["code"], verifier)
    assert granted.status_code == 200, granted.text
    seen = OAuthStore(_engine(client)).verify(granted.json()["access_token"], RESOURCE)
    assert seen is not None
    assert seen.projects == ["prj-secret"]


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
        ({"scope": "read approve"}, "invalid_scope"),  # admin is a scope since P16.06; approve never
        ({"scope": "memory"}, "invalid_scope"),  # P18.12: memory needs read
        ({"scope": "memory propose"}, "invalid_scope"),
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
    # ADR-0039: a client can ask for sync alone, and the scopes come back in canonical order
    assert _tokens(client, scope="sync")["scope"] == "sync"
    assert _tokens(client, scope="propose sync read")["scope"] == "read sync propose"


META_2026 = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientInfo": {"name": "oauth", "version": "0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def _tool_call(client: TestClient, token: str, name: str, *, headers: bool) -> Response:
    """``tools/call`` as a 2026-07-28 client sends it (``Mcp-Method``/``Mcp-Name``) or a 2025-11-25 one."""
    arguments = {"project": "acme", "repo": "acme/app"}
    if headers:
        version = "2026-07-28"
        params: dict[str, Any] = {"name": name, "arguments": arguments, "_meta": META_2026}
        extra = {"Mcp-Method": "tools/call", "Mcp-Name": name}
    else:
        version = "2025-11-25"
        params = {"name": name, "arguments": arguments}
        extra = {}
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": params},
        headers={**MCP_HEADERS, "Authorization": f"Bearer {token}", "MCP-Protocol-Version": version, **extra},
    )


def test_a_call_without_its_scope_gets_insufficient_scope(client: TestClient) -> None:
    """P16.07 (ADR-0045 step-up): a 2026-07-28 ``tools/call`` names its tool in ``Mcp-Name``, so a token
    without the tool's scope gets HTTP 403 ``insufficient_scope`` naming the scope before dispatch; a
    2025-era call without the headers gets the same text as a tool error."""
    read = _tokens(client)["access_token"]
    refused = _tool_call(client, read, "sync_request", headers=True)
    assert refused.status_code == 403, refused.text
    challenge = refused.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert 'error="insufficient_scope"' in challenge
    assert 'scope="sync"' in challenge
    assert f'resource_metadata="{ISSUER}{PRM_PATH}"' in challenge
    assert refused.json()["error"]["data"] == {"error": "insufficient_scope", "scope": "sync"}  # P24.96
    assert "sync_request needs sync" in refused.json()["error_description"]

    legacy = _tool_call(client, read, "sync_request", headers=False)
    assert legacy.status_code == 200, legacy.text
    result = legacy.json()["result"]
    assert result["isError"] is True
    text = " ".join(c["text"] for c in result["content"])
    assert "this token has no sync scope; sync_request needs sync" in text

    # a scope that implies the needed one passes the check (propose implies sync, ADR-0039), and a tool
    # the token's scope covers is dispatched as before
    propose = _tokens(client, scope="propose")["access_token"]
    assert _tool_call(client, propose, "sync_request", headers=True).status_code == 200
    assert _tool_call(client, read, "projects_list", headers=True).status_code == 200
    # an unknown tool name is left to the SDK (its own error), never a 403
    assert _tool_call(client, read, "no_such_tool", headers=True).status_code == 200

    # one table for every live tool, each scope a real one
    live = {t.name for t in anyio.run(client.app.state.mcp_server.list_tools)}  # type: ignore[attr-defined]
    assert set(TOOL_SCOPES) == live
    assert set(TOOL_SCOPES.values()) <= set(SCOPES)


def test_the_memory_scope_is_offered_and_reaches_nothing_else(client: TestClient) -> None:
    """P18.12 (ADR-0051): the consent page lists ``memory`` in plain words; a ``read memory`` grant is
    refused every tool that needs another scope, ``actions_propose`` included, before dispatch."""
    _, challenge = _pkce()
    page = client.get(AUTHORIZE_PATH, params=_auth_params(challenge, scope="memory read"))
    assert page.status_code == 200, page.text
    assert (
        "<li><strong>memory</strong>: Write project memory notes; changes to confirmed notes wait for your "
        "approval</li>"
    ) in page.text
    granted = _tokens(client, scope="memory read")
    assert granted["scope"] == "read memory"
    token = granted["access_token"]
    refused = _tool_call(client, token, "actions_propose", headers=True)
    assert refused.status_code == 403, refused.text
    assert 'scope="propose"' in refused.headers["www-authenticate"]
    assert "actions_propose needs propose" in refused.json()["error_description"]
    for name, needed in TOOL_SCOPES.items():
        if needed in ("read", "memory"):
            continue
        answer = _tool_call(client, token, name, headers=True)
        assert answer.status_code == 403, (name, answer.text)
        assert f'scope="{needed}"' in answer.headers["www-authenticate"], name
    assert _tool_call(client, token, "projects_list", headers=True).status_code == 200
    # a refresh cannot drop read and keep memory
    refresh = {
        "grant_type": "refresh_token",
        "client_id": PUBLIC.client_id,
        "refresh_token": granted["refresh_token"],
        "resource": RESOURCE,
    }
    assert client.post(TOKEN_PATH, data={**refresh, "scope": "memory"}).json()["error"] == "invalid_scope"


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


def _connections(client: TestClient, token: str, project: str) -> dict[str, Any]:
    """``connections_list`` for ``project`` with an OAuth access token (a project-taking read tool)."""
    return _admin_call(client, token, "connections_list", {"project": project})


def _error_text(result: dict[str, Any]) -> str:
    assert result.get("isError") is True, result
    return " ".join(c["text"] for c in result["content"])


def test_a_grant_restricted_to_one_project_cannot_read_another(client: TestClient) -> None:
    """P17.23 (U-09): the consent page can restrict a grant to chosen projects, as a bearer token can. A
    grant consented for project A reads A, gets "unknown project" for B and cannot use ``portfolio``; after a
    refresh the restriction holds. Without a choice the grant keeps every project (the default)."""
    engine = _engine(client)
    store = ProjectStore(engine)
    store.create_project("Project A", project_id="prj-a")
    store.create_project("Project B <b>", project_id="prj-b")
    _, challenge = _pkce()
    page = client.get(AUTHORIZE_PATH, params=_auth_params(challenge))
    assert 'name="project_access" value="all" checked' in page.text  # default: every project
    # the projects are listed after the password (P17 review r1); "chosen" with none issues no code
    listed = _consent(client, _auth_params(challenge), project_access="chosen")
    assert (listed.status_code, "location" in listed.headers) == (200, False)
    assert 'name="project" value="prj-a"' in listed.text
    assert "Project B &lt;b&gt;" in listed.text  # a project name is escaped
    # an unknown project issues no code
    refused = _consent(client, _auth_params(challenge), project_access="chosen", project="prj-nope")
    assert refused.status_code == 400, refused.text
    assert "location" not in refused.headers

    verifier, challenge = _pkce()
    query = _query(_consent(client, _auth_params(challenge), project_access="chosen", project="prj-a"))
    granted = _exchange(client, query["code"], verifier)
    assert granted.status_code == 200, granted.text
    tokens = granted.json()
    seen = OAuthStore(engine).verify(tokens["access_token"], RESOURCE)
    assert seen is not None
    assert seen.projects == ["prj-a"]

    def holds(access: str) -> None:
        assert _connections(client, access, "prj-a").get("isError") is not True
        assert "unknown project" in _error_text(_connections(client, access, "prj-b"))
        assert "all-projects token" in _error_text(_connections(client, access, "portfolio"))

    holds(tokens["access_token"])
    rotated = client.post(
        TOKEN_PATH,
        data={
            "grant_type": "refresh_token",
            "client_id": PUBLIC.client_id,
            "refresh_token": tokens["refresh_token"],
        },
    )
    assert rotated.status_code == 200, rotated.text
    holds(rotated.json()["access_token"])

    # two chosen projects reach both; no choice keeps every project and the portfolio
    verifier, challenge = _pkce()
    two = client.post(
        AUTHORIZE_PATH,
        data={
            **_auth_params(challenge),
            "password": PASSWORD,
            "decision": "allow",
            "project_access": "chosen",
            "project": ["prj-a", "prj-b"],
        },
        headers={"Origin": ISSUER},
        follow_redirects=False,
    )
    both = _exchange(client, _query(two)["code"], verifier).json()["access_token"]
    assert OAuthStore(engine).verify(both, RESOURCE).projects == ["prj-a", "prj-b"]  # type: ignore[union-attr]
    everything = _tokens(client)["access_token"]
    assert OAuthStore(engine).verify(everything, RESOURCE).projects is None  # type: ignore[union-attr]
    assert _connections(client, everything, "prj-b").get("isError") is not True
    assert _connections(client, everything, "portfolio").get("isError") is not True


def test_the_consent_page_names_no_project_before_the_password(client: TestClient) -> None:
    """P17 review r1 (U-09): the consent page is open to whoever holds a valid authorization request, so it
    lists the projects only after the panel password (and TOTP) was checked, never before."""
    store = ProjectStore(_engine(client))
    store.create_project("Secret Launch", project_id="prj-secret")
    _, challenge = _pkce()
    page = client.get(AUTHORIZE_PATH, params=_auth_params(challenge))
    assert page.status_code == 200, page.text
    assert "Secret Launch" not in page.text
    assert "prj-secret" not in page.text
    assert 'name="project_access" value="chosen"' in page.text  # the choice itself is offered
    # a wrong password, with or without a choice, shows no project either
    for form in ({"password": "wrong"}, {"password": "wrong", "project_access": "chosen"}):
        refused = _consent(client, _auth_params(challenge), **form)
        assert refused.status_code == 403, refused.text
        assert "Secret Launch" not in refused.text
        assert "prj-secret" not in refused.text
    # after the password the owner sees the projects to choose from; no code is issued yet
    listed = _consent(client, _auth_params(challenge), project_access="chosen")
    assert listed.status_code == 200, listed.text
    assert "location" not in listed.headers
    assert 'name="project" value="prj-secret"' in listed.text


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


# --- client registration (P10.02): CIMD, pre-registration, opt-in DCR ---------------------------------------

CIMD_ID = "https://agent.example.test/oauth/client.json"
CIMD_REDIRECT = "https://agent.example.test/callback"
CIMD_DOC: dict[str, Any] = {
    "client_id": CIMD_ID,
    "client_name": "Metadata Agent",
    "redirect_uris": [CIMD_REDIRECT],
    "grant_types": ["authorization_code", "refresh_token"],
    "token_endpoint_auth_method": "none",
}


class _Documents:
    """A fake network for the restricted fetcher: URL -> (status, headers, body); records every request."""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[int, dict[str, str], bytes]] = {}
        self.requests: list[FetchRequest] = []

    def publish(self, url: str, document: object, status: int = 200, **headers: str) -> None:
        body = document if isinstance(document, bytes) else json.dumps(document).encode()
        self.answers[url] = (status, {"Content-Type": "application/json", **headers}, body)

    async def __call__(self, request: FetchRequest) -> FetchResponse:
        self.requests.append(request)
        status, headers, body = self.answers.get(request.url, (404, {}, b""))
        return FetchResponse(status=status, body=body, headers=headers)


@pytest.fixture
def documents() -> _Documents:
    docs = _Documents()
    docs.publish(CIMD_ID, CIMD_DOC)
    return docs


@pytest.fixture
def registry_client(client: TestClient, documents: _Documents) -> TestClient:
    """The app with its real client lookup; CIMD documents come from the fake network."""
    engine = _engine(client)
    cimd = CimdResolver(RestrictedFetcher(documents))
    client.app.state.oauth_clients = client_lookup(lambda: engine, cimd)  # type: ignore[attr-defined]
    return client


def _flow(
    client: TestClient,
    client_id: str,
    redirect: str,
    secret: str | None = None,
) -> Response:
    verifier, challenge = _pkce()
    params = {**_auth_params(challenge, client_id=client_id, redirect_uri=redirect)}
    consent = client.post(
        AUTHORIZE_PATH,
        data={**params, "password": PASSWORD, "decision": "allow"},
        headers={"Origin": ISSUER},
        follow_redirects=False,
    )
    assert consent.status_code == 303, consent.text
    query = {k: v[0] for k, v in parse_qs(urlsplit(consent.headers["location"]).query).items()}
    assert consent.headers["location"].startswith(redirect + "?")
    assert query["iss"] == ISSUER
    form = {
        "grant_type": "authorization_code",
        "code": query["code"],
        "redirect_uri": redirect,
        "client_id": client_id,
        "code_verifier": verifier,
        "resource": RESOURCE,
    }
    if secret is not None:
        form["client_secret"] = secret
    return client.post(TOKEN_PATH, data=form)


def _panel(client: TestClient) -> dict[str, str]:
    """Sign in to the panel; returns the CSRF header of the session."""
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def test_metadata_advertises_cimd_and_dcr_only_when_on(client: TestClient) -> None:
    body = client.get(AS_METADATA_PATH).json()
    assert body["client_id_metadata_document_supported"] is True
    assert "registration_endpoint" not in body
    set_oauth_dcr_enabled(_engine(client), True)
    assert client.get(AS_METADATA_PATH).json()["registration_endpoint"] == ISSUER + REGISTER_PATH


def test_cimd_client_full_flow(registry_client: TestClient, documents: _Documents) -> None:
    _, challenge = _pkce()
    page = registry_client.get(
        AUTHORIZE_PATH, params=_auth_params(challenge, client_id=CIMD_ID, redirect_uri=CIMD_REDIRECT)
    )
    assert page.status_code == 200, page.text
    assert "Metadata Agent" in page.text
    assert "agent.example.test" in page.text  # the consent names the host that published the metadata
    tokens = _flow(registry_client, CIMD_ID, CIMD_REDIRECT)
    assert tokens.status_code == 200, tokens.text
    assert _mcp(registry_client, tokens.json()["access_token"]).status_code == 200
    # the restricted fetcher sent nothing but Accept, and the cache served the later lookups
    assert {r.url for r in documents.requests} == {CIMD_ID}
    assert len(documents.requests) == 1
    assert all(dict(r.headers) == {"Accept": "application/json"} for r in documents.requests)
    assert all(r.method == "GET" and r.content is None for r in documents.requests)


@pytest.mark.parametrize(
    ("name", "client_id", "document"),
    [
        ("id_mismatch", CIMD_ID, {**CIMD_DOC, "client_id": "https://agent.example.test/other.json"}),
        ("client_secret", CIMD_ID, {**CIMD_DOC, "client_secret": "s"}),
        ("secret_auth", CIMD_ID, {**CIMD_DOC, "token_endpoint_auth_method": "client_secret_basic"}),
        ("no_redirects", CIMD_ID, {k: v for k, v in CIMD_DOC.items() if k != "redirect_uris"}),
        ("http_redirect", CIMD_ID, {**CIMD_DOC, "redirect_uris": ["http://agent.example.test/cb"]}),
        ("fragment_redirect", CIMD_ID, {**CIMD_DOC, "redirect_uris": [CIMD_REDIRECT + "#x"]}),
        ("not_object", CIMD_ID, [CIMD_DOC]),
        ("not_json", CIMD_ID, b"<html>"),
        ("too_large", CIMD_ID, {**CIMD_DOC, "pad": "x" * 6000}),
        ("bad_name", CIMD_ID, {**CIMD_DOC, "client_name": "x" * 101}),
        (
            "root_path",
            "https://agent.example.test/",
            {**CIMD_DOC, "client_id": "https://agent.example.test/"},
        ),
        ("dot_segment", "https://agent.example.test/a/../c.json", None),
        ("query", "https://agent.example.test/c.json?x=1", None),
        ("http_id", "http://agent.example.test/c.json", None),
    ],
)
def test_cimd_documents_are_validated(
    registry_client: TestClient, documents: _Documents, name: str, client_id: str, document: object
) -> None:
    if document is not None:
        documents.publish(client_id, document)
    redirect = CIMD_REDIRECT
    _, challenge = _pkce()
    page = registry_client.get(
        AUTHORIZE_PATH, params=_auth_params(challenge, client_id=client_id, redirect_uri=redirect)
    )
    assert page.status_code == 400, name
    assert "unknown client" in page.text
    assert "location" not in page.headers
    if document is None:
        assert documents.requests == []  # an invalid client ID is refused before any fetch


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        (302, {"Location": "https://169.254.169.254/latest/meta-data/"}),
        (301, {"Location": "https://agent.example.test/moved.json"}),
        (500, {}),
        (200, {"Content-Type": "text/html"}),
    ],
)
def test_cimd_fetch_never_follows_redirects(
    registry_client: TestClient, documents: _Documents, status: int, headers: dict[str, str]
) -> None:
    documents.publish(CIMD_ID, CIMD_DOC, status, **headers)
    documents.publish("https://agent.example.test/moved.json", CIMD_DOC)
    _, challenge = _pkce()
    page = registry_client.get(
        AUTHORIZE_PATH, params=_auth_params(challenge, client_id=CIMD_ID, redirect_uri=CIMD_REDIRECT)
    )
    assert page.status_code == 400
    assert [r.url for r in documents.requests] == [CIMD_ID]


def test_cimd_cache_is_bounded_in_time(documents: _Documents) -> None:
    now = [0.0]
    resolver = CimdResolver(RestrictedFetcher(documents), clock=lambda: now[0])
    assert anyio.run(resolver, CIMD_ID) is not None
    assert anyio.run(resolver, CIMD_ID) is not None
    assert len(documents.requests) == 1
    now[0] += CACHE_TTL + 1
    documents.publish(CIMD_ID, {**CIMD_DOC, "client_id": "https://elsewhere.example.test/x"})
    assert anyio.run(resolver, CIMD_ID) is None  # refetched after the TTL; the changed document is refused
    assert len(documents.requests) == 2
    assert anyio.run(resolver, CIMD_ID) is None  # the refusal is cached too
    assert len(documents.requests) == 2


def test_pre_registered_clients_from_the_panel(registry_client: TestClient, data_dir: Path) -> None:
    csrf = _panel(registry_client)
    assert (
        registry_client.post(
            "/api/mcp/oauth/clients", json={"name": "x", "redirect_uris": [REDIRECT]}
        ).status_code
        == 403
    )
    created = registry_client.post(
        "/api/mcp/oauth/clients",
        json={"name": "Claude connector", "redirect_uris": [REDIRECT], "confidential": True},
        headers=csrf,
    )
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "no-store"
    issued = created.json()
    client_id, secret = issued["client"]["client_id"], issued["client_secret"]
    assert client_id.startswith(CLIENT_ID_PREFIX)
    assert issued["client"]["kind"] == "registered"
    assert secret
    section = registry_client.get("/api/mcp/oauth").json()
    assert section["enabled"] is True
    assert section["issuer"] == ISSUER
    assert section["dcr_enabled"] is False
    assert secret not in json.dumps(section)  # never shown again (U-08)
    assert [c["client_id"] for c in section["clients"]] == [client_id]
    dump = "\n".join(sqlite3.connect(data_dir / "state.sqlite").iterdump())
    assert secret not in dump
    assert hashlib.sha256(secret.encode()).hexdigest() in dump

    no_secret = _flow(registry_client, client_id, REDIRECT)
    assert no_secret.status_code == 401
    tokens = _flow(registry_client, client_id, REDIRECT, secret)
    assert tokens.status_code == 200, tokens.text
    access = tokens.json()["access_token"]
    assert _mcp(registry_client, access).status_code == 200
    grants = registry_client.get("/api/mcp/oauth").json()["grants"]
    assert [g["client_id"] for g in grants] == [client_id]

    bad = registry_client.post(
        "/api/mcp/oauth/clients",
        json={"name": "bad", "redirect_uris": ["http://evil.example.test/cb"]},
        headers=csrf,
    )
    assert bad.status_code == 422
    revoked = registry_client.post(f"/api/mcp/oauth/clients/{client_id}/revoke", headers=csrf)
    assert revoked.status_code == 200
    assert revoked.json()["grants"] == []
    assert revoked.json()["clients"][0]["active"] is False
    assert _mcp(registry_client, access).status_code == 401  # its grants went with it
    _, challenge = _pkce()
    refused = registry_client.get(
        AUTHORIZE_PATH, params=_auth_params(challenge, client_id=client_id, redirect_uri=REDIRECT)
    )
    assert refused.status_code == 400
    assert (
        registry_client.post("/api/mcp/oauth/clients/mia_client_nobody/revoke", headers=csrf).status_code
        == 404
    )


def test_panel_revokes_a_cimd_grant(registry_client: TestClient) -> None:
    tokens = _flow(registry_client, CIMD_ID, CIMD_REDIRECT)
    access = tokens.json()["access_token"]
    csrf = _panel(registry_client)
    grants = registry_client.get("/api/mcp/oauth").json()["grants"]
    assert [g["client_id"] for g in grants] == [CIMD_ID]
    answer = registry_client.post(f"/api/mcp/oauth/grants/{grants[0]['grant_id']}/revoke", headers=csrf)
    assert answer.status_code == 200
    assert _mcp(registry_client, access).status_code == 401
    again = registry_client.post(f"/api/mcp/oauth/grants/{grants[0]['grant_id']}/revoke", headers=csrf)
    assert again.status_code == 404


def test_dcr_is_off_by_default_and_opt_in(registry_client: TestClient, data_dir: Path) -> None:
    request = {
        "client_name": "Dynamic Agent",
        "redirect_uris": [REDIRECT],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
    }
    assert registry_client.post(REGISTER_PATH, json=request).status_code == 404
    csrf = _panel(registry_client)
    switched = registry_client.put("/api/mcp/oauth/dcr", json={"enabled": True}, headers=csrf)
    assert switched.json()["dcr_enabled"] is True
    registry_client.cookies.clear()  # registration needs no panel session

    created = registry_client.post(REGISTER_PATH, json=request)
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "no-store"
    body = created.json()
    assert body["client_id"].startswith(CLIENT_ID_PREFIX)
    assert body["redirect_uris"] == [REDIRECT]
    assert body["token_endpoint_auth_method"] == "none"  # noqa: S105 - an auth method name
    assert "client_secret" not in body
    assert _flow(registry_client, body["client_id"], REDIRECT).status_code == 200

    confidential = registry_client.post(REGISTER_PATH, json={"redirect_uris": [REDIRECT]})
    assert confidential.status_code == 201
    secret = confidential.json()["client_secret"]
    assert confidential.json()["client_secret_expires_at"] == 0
    assert confidential.json()["token_endpoint_auth_method"] == "client_secret_basic"  # noqa: S105
    assert secret not in "\n".join(sqlite3.connect(data_dir / "state.sqlite").iterdump())
    assert _flow(registry_client, confidential.json()["client_id"], REDIRECT, secret).status_code == 200

    for bad, error in (
        ({"redirect_uris": ["http://evil.example.test/cb"]}, "invalid_redirect_uri"),
        ({"redirect_uris": []}, "invalid_redirect_uri"),
        (
            {"redirect_uris": [REDIRECT], "token_endpoint_auth_method": "private_key_jwt"},
            "invalid_client_metadata",
        ),
        ({"redirect_uris": [REDIRECT], "grant_types": ["client_credentials"]}, "invalid_client_metadata"),
        ({"redirect_uris": [REDIRECT], "response_types": ["token"]}, "invalid_client_metadata"),
        ({"redirect_uris": [REDIRECT], "scope": "approve"}, "invalid_client_metadata"),  # never a scope
    ):
        refused = registry_client.post(REGISTER_PATH, json=bad)
        assert refused.status_code == 400, bad
        assert refused.json()["error"] == error, bad
    not_json = registry_client.post(REGISTER_PATH, content=b"x", headers={"Content-Type": "text/plain"})
    assert not_json.status_code == 400

    _panel(registry_client)
    listed = registry_client.get("/api/mcp/oauth").json()["clients"]
    assert {c["kind"] for c in listed} == {"dynamic"}
    assert len(listed) == 2
    set_oauth_dcr_enabled(_engine(registry_client), False)
    assert registry_client.post(REGISTER_PATH, json=request).status_code == 404
    # a client registered while DCR was on keeps working until the owner revokes it
    assert _flow(registry_client, body["client_id"], REDIRECT).status_code == 200


def test_dcr_live_clients_are_capped(registry_client: TestClient) -> None:
    set_oauth_dcr_enabled(_engine(registry_client), True)
    registry = ClientRegistry(_engine(registry_client))
    for n in range(MAX_DYNAMIC_CLIENTS):
        registry.register(name=f"c{n}", redirect_uris=[REDIRECT], confidential=False, kind="dynamic")
    refused = registry_client.post(REGISTER_PATH, json={"redirect_uris": [REDIRECT]})
    assert refused.status_code == 400
    assert refused.json()["error"] == "invalid_client_metadata"


# --- P17.22: OAuth clients, grants and DCR over MCP --------------------------------------------------------


def _admin_call(client: TestClient, token: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """``tools/call`` with an agent token; returns the JSON-RPC result (``isError`` on a tool error)."""
    answer = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        headers={**MCP_HEADERS, "Authorization": f"Bearer {token}", "MCP-Protocol-Version": "2025-11-25"},
    )
    assert answer.status_code == 200, answer.text
    result = dict(answer.json()["result"])
    assert "client_secret" not in json.dumps(result)  # U-08: never a secret field, never a secret
    assert "mia_cs_" not in json.dumps(result)
    assert "secret_hash" not in json.dumps(result)
    return result


def _admin_data(client: TestClient, token: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = _admin_call(client, token, name, arguments)
    assert result.get("isError") is not True, result
    data = dict(result["structuredContent"])
    assert next(iter(data)) == "provenance"  # U-03
    return data


def _admin_error(client: TestClient, token: str, name: str, arguments: dict[str, Any]) -> str:
    result = _admin_call(client, token, name, arguments)
    assert result.get("isError") is True, result
    return " ".join(c["text"] for c in result["content"])


def test_oauth_admin_over_mcp_is_tighten_only(registry_client: TestClient, data_dir: Path) -> None:
    """P17.22 (R-MCP, U-08, S-03): an admin agent lists OAuth clients and grants, creates public clients and
    revokes clients and grants over MCP with the panel's code; a confidential client and turning DCR on are
    the human's steps: the tool changes nothing and returns the Agents page link."""
    engine = _engine(registry_client)
    admin = TokenStore(engine).create("admin agent", scopes=["read", "admin"]).token
    reader = TokenStore(engine).create("read agent", scopes=["read"]).token

    # a public client created over MCP runs the authorization flow (no secret exists for it)
    created = _admin_data(
        registry_client,
        admin,
        "oauth_client_create",
        {"name": "Agent made client", "redirect_uris": [REDIRECT]},
    )
    assert created["created"] is True
    public = created["client"]
    assert public["client_id"].startswith(CLIENT_ID_PREFIX)
    assert (public["kind"], public["confidential"], public["active"]) == ("registered", False, True)
    tokens = _flow(registry_client, public["client_id"], REDIRECT)
    assert tokens.status_code == 200, tokens.text
    access = tokens.json()["access_token"]
    assert _mcp(registry_client, access).status_code == 200

    # a confidential client is the human's step: nothing is stored, the Agents page link comes back
    confidential = _admin_data(
        registry_client,
        admin,
        "oauth_client_create",
        {"name": "Secret client", "redirect_uris": [REDIRECT], "confidential": True},
    )
    assert confidential["created"] is False
    assert confidential["client"] is None
    assert confidential["human_step"]["url"] == f"{ISSUER}/agents"
    assert confidential["human_step"]["step"] == "oauth"

    # the list is the panel's section (U-08: no secret, no hash)
    listed = _admin_data(registry_client, admin, "oauth_clients_list", {})
    registry_client.cookies.clear()
    _panel(registry_client)
    panel = registry_client.get("/api/mcp/oauth").json()
    registry_client.cookies.clear()
    assert [c["client_id"] for c in listed["clients"]] == [c["client_id"] for c in panel["clients"]]
    assert [c["client_id"] for c in listed["clients"]] == [public["client_id"]]
    assert [g["grant_id"] for g in listed["grants"]] == [g["grant_id"] for g in panel["grants"]]
    assert (listed["enabled"], listed["issuer"], listed["dcr_enabled"]) == (True, ISSUER, False)
    [grant] = listed["grants"]
    assert grant["client_id"] == public["client_id"]
    assert "clients[].name" in listed["untrusted"]["fields"]

    # a revoked grant's token gets 401; a repeat changes nothing; an unknown grant is a tool error
    revoked = _admin_data(registry_client, admin, "oauth_grant_revoke", {"grant_id": grant["grant_id"]})
    assert revoked["changed"] is True
    assert _mcp(registry_client, access).status_code == 401
    again = _admin_data(registry_client, admin, "oauth_grant_revoke", {"grant_id": grant["grant_id"]})
    assert again["changed"] is False
    assert "unknown grant" in _admin_error(registry_client, admin, "oauth_grant_revoke", {"grant_id": "nope"})

    # DCR on is the human's step: /oauth/register stays 404 and the link comes back; off applies at once
    request = {"redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none"}
    switched = _admin_data(registry_client, admin, "oauth_dcr_set", {"enabled": True})
    assert (switched["changed"], switched["dcr_enabled"]) == (False, False)
    assert switched["human_step"]["url"] == f"{ISSUER}/agents"
    assert registry_client.post(REGISTER_PATH, json=request).status_code == 404
    set_oauth_dcr_enabled(engine, True)  # the human turned it on in the panel
    assert registry_client.post(REGISTER_PATH, json=request).status_code == 201
    off = _admin_data(registry_client, admin, "oauth_dcr_set", {"enabled": False})
    assert (off["changed"], off["dcr_enabled"], off["human_step"]) == (True, False, None)
    assert registry_client.post(REGISTER_PATH, json=request).status_code == 404

    # revoking the client stops it at the authorization endpoint; a repeat changes nothing
    gone = _admin_data(registry_client, admin, "oauth_client_revoke", {"client_id": public["client_id"]})
    assert (gone["changed"], gone["client"]["active"]) == (True, False)
    _, challenge = _pkce()
    refused = registry_client.get(
        AUTHORIZE_PATH, params=_auth_params(challenge, client_id=public["client_id"], redirect_uri=REDIRECT)
    )
    assert refused.status_code == 400
    assert (
        _admin_data(registry_client, admin, "oauth_client_revoke", {"client_id": public["client_id"]})[
            "changed"
        ]
        is False
    )
    assert "unknown client" in _admin_error(
        registry_client, admin, "oauth_client_revoke", {"client_id": "mia_client_nobody"}
    )

    # a token without the admin scope changes nothing; no secret was ever stored for the public client
    for name, arguments in (
        ("oauth_clients_list", {}),
        ("oauth_client_create", {"name": "x", "redirect_uris": [REDIRECT]}),
        ("oauth_dcr_set", {"enabled": False}),
    ):
        assert "no admin scope" in _admin_error(registry_client, reader, name, arguments)
    dump = "\n".join(sqlite3.connect(data_dir / "state.sqlite").iterdump())
    assert "mia_cs_" not in dump
