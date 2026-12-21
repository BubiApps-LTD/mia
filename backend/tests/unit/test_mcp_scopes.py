# SPDX-License-Identifier: AGPL-3.0-only

"""P16.06 (ADR-0045): the MCP scopes ``configure``, ``secrets`` and ``admin``.

Bearer tokens, OAuth grants, the CLI and the panel token form can grant the three new scopes, and every tool
checks its scope through one helper, ``Caller.require``: ``propose`` implies ``sync`` (ADR-0039) and no
other scope implies another. There is never an ``approve`` scope (U-02). The tool list stays the same for
every token; scope is enforced per call.
"""

import base64
import hashlib
import secrets
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

from mia.app import create_app
from mia.cli import _parser
from mia.mcp.reader import Caller, ReadError
from mia.mcp.server import apply_public_url
from mia.mcp.tokens import SCOPES, TokenStore
from mia.oauth.clients import OAuthClient
from mia.oauth.server import AS_METADATA_PATH, AUTHORIZE_PATH, PRM_PATH, TOKEN_PATH
from mia.oauth.store import DEFAULT_SCOPES
from mia.oauth.store import SCOPES as OAUTH_SCOPES
from mia.panel_api.agents import McpTokenRequest
from mia.state.settings import set_public_url
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
ISSUER = "https://mia.example.test"
RESOURCE = f"{ISSUER}/mcp"
REDIRECT = "https://client.example.test/callback"
CLIENT = OAuthClient("https://client.example.test/meta.json", "Scope Agent", (REDIRECT,))
ALL_SCOPES = ["read", "sync", "propose", "memory", "configure", "secrets", "admin"]  # memory: P18.12


async def _clients(client_id: str) -> OAuthClient | None:
    return CLIENT if client_id == CLIENT.client_id else None


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(), base_url=ISSUER) as test_client:
        app: Any = test_client.app
        app.state.oauth_clients = _clients
        assert (
            test_client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(test_client)}
            ).status_code
            == 201
        )
        test_client.cookies.clear()
        set_public_url(app.state.state_engine, ISSUER)
        apply_public_url(app.state.mcp_server, ISSUER)
        yield test_client


def _authorize(client: TestClient, scope: str) -> dict[str, Any]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {
        "response_type": "code",
        "client_id": CLIENT.client_id,
        "redirect_uri": REDIRECT,
        "state": "st-1",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": scope,
        "resource": RESOURCE,
    }
    page = client.get(AUTHORIZE_PATH, params=params)
    assert page.status_code == 200, page.text
    consent = client.post(
        AUTHORIZE_PATH,
        data={**params, "password": PASSWORD, "decision": "allow"},
        headers={"Origin": ISSUER},
        follow_redirects=False,
    )
    assert consent.status_code == 303, consent.text
    code = parse_qs(urlsplit(consent.headers["location"]).query)["code"][0]
    issued = client.post(
        TOKEN_PATH,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": CLIENT.client_id,
            "code_verifier": verifier,
            "resource": RESOURCE,
        },
    )
    assert issued.status_code == 200, issued.text
    return {"page": page.text, **issued.json()}


async def _tool_names(client: TestClient, caller: Caller) -> list[str]:
    server: Any = client.app.state.mcp_server  # type: ignore[attr-defined]
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return [t.name for t in await server.list_tools()]
    finally:
        auth_context_var.reset(marker)


async def test_new_scopes_are_issued_and_checked_per_call(client: TestClient) -> None:
    assert list(SCOPES) == ALL_SCOPES
    assert list(OAUTH_SCOPES) == ALL_SCOPES
    assert DEFAULT_SCOPES == ("read",)

    # bearer tokens: the three new scopes round-trip through create and verify, in canonical order
    store = TokenStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    issued = store.create("setup agent", scopes=["admin", "secrets", "configure"])
    assert issued.info.scopes == ("configure", "secrets", "admin")
    verified = store.verify(issued.token)
    assert verified is not None
    assert tuple(verified.scopes) == ("configure", "secrets", "admin")

    # OAuth: a client asks for configure and admin and gets a grant with exactly those scopes
    granted = _authorize(client, "configure admin")
    assert granted["scope"] == "configure admin"
    for line in ("configure", "admin"):
        assert f"<li><strong>{line}</strong>" in granted["page"]  # one plain line per requested scope
    assert "<li><strong>read</strong>" not in granted["page"]
    assert client.get(AS_METADATA_PATH).json()["scopes_supported"] == ALL_SCOPES
    assert client.get(PRM_PATH).json()["scopes_supported"] == ALL_SCOPES

    # one helper checks a scope: propose implies sync, nothing else implies anything
    configure = Caller("tok-configure", ("configure",), None)
    with pytest.raises(ReadError, match="no admin scope"):
        configure.require("admin")
    configure.require("configure")
    Caller("tok-propose", ("propose",), None).require("sync")
    for scope in ("read", "sync", "propose", "memory", "secrets"):
        with pytest.raises(ReadError, match=f"no {scope} scope"):
            configure.require(scope)
    admin = Caller("tok-admin", ("admin",), None)
    for scope in ("configure", "secrets", "propose", "memory", "sync", "read"):
        with pytest.raises(ReadError, match=f"no {scope} scope"):
            admin.require(scope)
    with pytest.raises(ValueError, match="unknown scope"):
        admin.require("approve")  # there is no approve scope (U-02)

    # the tool list is the same for a read token and an admin token
    reader = await _tool_names(client, Caller("tok-read", ("read",), None))
    assert reader == await _tool_names(client, admin)
    assert reader

    # the panel form and the CLI offer all seven
    assert McpTokenRequest(name="x", scopes=ALL_SCOPES).scopes == ALL_SCOPES  # type: ignore[arg-type]
    new = ["--scope", "configure", "--scope", "secrets", "--scope", "admin"]
    args = _parser().parse_args(["mcp-token", "create", "--name", "x", *new])
    assert args.scope == ["configure", "secrets", "admin"]
