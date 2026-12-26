# SPDX-License-Identifier: AGPL-3.0-only

"""scn_oauth_remote_client (P10.03, S-03, S-09, ADR-0018): a remote MCP client connects over OAuth 2.1.

The service runs for real (uvicorn) with the demo data set and the public HTTPS URL ``https://mia.example.test``;
the client side talks to it as ``https://mia.example.test`` (a transport routes that name to the local socket
and keeps the ``Host`` header), and CIMD documents come from a fixture network behind the restricted fetcher.

1. The MCP SDK's own OAuth client (the code path remote connectors follow) starts without a token: ``/mcp``
   answers ``401`` with ``resource_metadata``, the client discovers RFC 9728 and RFC 8414 metadata, uses its
   Client ID Metadata Document as ``client_id``, sends the owner to the consent page (the panel password),
   checks ``state`` and the RFC 9207 ``iss``, exchanges the code with PKCE and the RFC 8707 resource and
   calls tools with the token it got (``read sync propose``: what the metadata offers).
2. A client pre-registered in the panel asks for ``read`` only, by hand over HTTP (confidential client).
3. The SDK grant is refreshed down to ``read``.

A read-only token reads the demo data, but **every** tool that is not read-only (checked against
``tools/list``) needs its own scope (``propose``, ``sync``, ``memory``, ``configure``, ``secrets``, ``admin``;
never ``read``, P18.12) and is refused with nothing changed: no proposal, no sync job.
A 2026-07-28 call is refused with HTTP 403 ``insufficient_scope`` before dispatch (P16.07, ADR-0045).
The token with the propose scope gets past that check. No approve or execute tool is ever listed (U-02).
Revoking the grant in the panel ends the remote client's access.
"""

import base64
import hashlib
import json
import secrets
import socket
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import anyio.to_thread
import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import (
    AuthorizationCodeResult,
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthToken,
)
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult

from mia.app import create_app
from mia.cli import main
from mia.connectors.base.fetch import RestrictedFetcher
from mia.connectors.base.http import Request as FetchRequest
from mia.connectors.base.http import Response as FetchResponse
from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES, project_slug
from mia.mcp import docgen
from mia.mcp.server import MCP_PATH, apply_public_url
from mia.mcp.tools import TOOL_SCOPES, forbidden_tool_names
from mia.oauth.cimd import CimdResolver
from mia.oauth.registry import client_lookup
from mia.oauth.server import AS_METADATA_PATH, AUTHORIZE_PATH, PRM_PATH, TOKEN_PATH
from mia.oauth.store import ACCESS_PREFIX
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.settings import set_public_url
from tests._admin_setup import setup_code_at

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
ISSUER = "https://mia.example.test"
RESOURCE = f"{ISSUER}{MCP_PATH}"
PUZZLE = ADS_PROJECT_ID
AD_TABLE = "core.ad_perf_campaign_country_daily"

AGENT_ID = "https://agent.example.test/oauth/client.json"
AGENT_REDIRECT = "https://agent.example.test/callback"
AGENT_DOC: dict[str, Any] = {
    "client_id": AGENT_ID,
    "client_name": "Remote Agent",
    "redirect_uris": [AGENT_REDIRECT],
    "grant_types": ["authorization_code", "refresh_token"],
    "token_endpoint_auth_method": "none",
}
CONNECTOR_REDIRECT = "https://connector.example.test/oauth/callback"

NO_PROPOSE = "no propose scope"
# The refusal a read-only token gets per write tool (sync_request needs sync or propose, ADR-0039).
NO_SCOPE: dict[str, str] = {
    "actions_propose": NO_PROPOSE,
    "actions_cancel": NO_PROPOSE,
    "sync_request": "no sync scope",
    "connection_test": "no sync scope",  # P16.04
    "connection_credential_link": "no secrets scope",  # P16.11
    "setup_step": "no configure scope",  # P16.13
    "setup_admin_link": "no configure scope",  # P16.15
    "connection_create": "no configure scope",  # P17.04
    "connection_update": "no configure scope",  # P17.05
    "stream_set": "no configure scope",  # P17.05
    "stream_history_retry": "no sync scope",  # P17.06
    "connection_discover": "no configure scope",  # P17.07
    "bindings_set": "no configure scope",  # P17.07
    "connection_disconnect": "no admin scope",  # P17.09
    "connection_writes_disable": "no configure scope",  # P17.09
    "project_create": "no configure scope",  # P17.11
    "project_update": "no configure scope",  # P17.11
    "project_delete": "no admin scope",  # P17.12
    "app_add": "no configure scope",  # P17.13
    "app_update": "no configure scope",  # P17.13
    "app_remove": "no configure scope",  # P17.13
    "project_repo_add": "no configure scope",  # P17.14
    "project_repo_update": "no configure scope",  # P17.14
    "project_repo_remove": "no configure scope",  # P17.14
    "repo_read_deny_set": "no admin scope",  # P17.15
    "cv_schema_add": "no configure scope",  # P17.16
    "cv_schema_remove": "no configure scope",  # P17.16
    "unassigned_assign": "no configure scope",  # P17.17
    "settings_set": "no admin scope",  # P17.18
    "token_revoke": "no admin scope",  # P17.20
    "mcp_token_create": "no admin scope",  # P17.21
    "oauth_client_create": "no admin scope",  # P17.22
    "oauth_client_revoke": "no admin scope",  # P17.22
    "oauth_grant_revoke": "no admin scope",  # P17.22
    "oauth_dcr_set": "no admin scope",  # P17.22
    "guardrails_set": "no admin scope",  # P17.24
    "actions_undo_propose": NO_PROPOSE,  # P17.26
    "action_verify_manual": NO_PROPOSE,  # P17.26
    "actions_review_link": NO_PROPOSE,  # P17.27
    "backup_create": "no admin scope",  # P17.28
    "warehouse_rebuild": "no admin scope",  # P17.29
    "lake_compact": "no admin scope",  # P17.29
    "person_purge": "no admin scope",  # P17.30
    **dict.fromkeys(  # P18.13
        (
            "memory_write",
            "memory_edit",
            "memory_log",
            "memory_archive",
            "memory_restore",
            "memory_revert",
            "memory_delete",
            "memory_import",  # P19.07
        ),
        "no memory scope",
    ),
    "memory_settings_set": "no configure scope",  # P19.05
}
# A well-formed call per tool that is not read-only; the set is checked against tools/list, so a new write
# tool fails this scenario until it is covered here.
WRITE_CALLS: dict[str, dict[str, Any]] = {
    "actions_propose": {
        "project": PUZZLE,
        "actions": [
            {
                "source": "google_ads",
                "entity": "campaign/111",
                "action_type": "set_status",
                "params": {"status": "paused"},
            }
        ],
        "rationale": "pause the campaign",
    },
    "actions_cancel": {"project": PUZZLE, "proposal_id": "prop_does_not_exist"},
    "sync_request": {"project": PUZZLE, "repo": f"bubiapps/{project_slug(PROJECT_NAMES[0])}"},
    "connection_test": {"project": PUZZLE, "connection": "conn-does-not-exist"},  # P16.04
    "connection_credential_link": {"project": PUZZLE, "connection": "conn-does-not-exist"},  # P16.11
    "setup_step": {"step": "complete"},  # P16.13
    "setup_admin_link": {},  # P16.15
    "connection_create": {"project": PUZZLE, "source": "revenuecat", "display_name": "RC"},  # P17.04
    # P17.05
    "connection_update": {"project": PUZZLE, "connection": "conn-does-not-exist", "sync_every": "6h"},
    "stream_set": {"project": PUZZLE, "connection": "conn-does-not-exist", "stream": "s", "enabled": False},
    "stream_history_retry": {"project": PUZZLE, "connection": "conn-does-not-exist", "stream": "s"},  # P17.06
    "connection_discover": {"project": PUZZLE, "connection": "conn-does-not-exist"},  # P17.07
    "bindings_set": {  # P17.07
        "project": PUZZLE,
        "op": "remove",
        "connection": "conn-does-not-exist",
        "selector_type": "ad_account",
        "selector_value": "act_1",
    },
    "connection_disconnect": {"project": PUZZLE, "connection": "conn-does-not-exist"},  # P17.09
    "connection_writes_disable": {"project": PUZZLE, "connection": "conn-does-not-exist"},  # P17.09
    "project_create": {"name": "Not created"},  # P17.11
    "project_update": {"project": PUZZLE, "name": "Not renamed"},  # P17.11
    "project_delete": {"project": PUZZLE},  # P17.12
    "app_add": {
        "project": PUZZLE,
        "name": "Not added",
        "platform": "android",
        "package_name": "com.x.y",
    },  # P17.13
    "app_update": {"project": PUZZLE, "app": "a-does-not-exist", "name": "Not renamed"},  # P17.13
    "app_remove": {"project": PUZZLE, "app": "a-does-not-exist"},  # P17.13
    "project_repo_add": {
        "project": PUZZLE,
        "connection": "github-none",
        "repo": "acme/none",
        "role": "app",
    },  # P17.14
    "project_repo_update": {"project": PUZZLE, "repo": "acme/none", "role": "app"},  # P17.14
    "project_repo_remove": {"project": PUZZLE, "repo": "acme/none"},  # P17.14
    "repo_read_deny_set": {"add": ["*.not-added"]},  # P17.15
    "cv_schema_add": {
        "project": PUZZLE,
        "app": "a-does-not-exist",
        "valid_from": "2026-12-01",
        "entries": [{"postback_window": 1, "fine_value": 1, "meaning": "x"}],
    },  # P17.16
    "cv_schema_remove": {"project": PUZZLE, "schema": "does-not-exist"},  # P17.16
    "unassigned_assign": {
        "project": PUZZLE,
        "kind": "campaign",
        "connection": "conn-does-not-exist",
        "value": "1",
    },  # P17.17
    "settings_set": {"backups_keep": 90},  # P17.18
    "token_revoke": {"token_id": "tok_does_not_exist"},  # P17.20
    "mcp_token_create": {"name": "never made", "scopes": ["read"]},  # P17.21
    "oauth_client_create": {"name": "agent client", "redirect_uris": [AGENT_REDIRECT]},  # P17.22
    "oauth_client_revoke": {"client_id": "mia_client_does_not_exist"},  # P17.22
    "oauth_grant_revoke": {"grant_id": "grant_does_not_exist"},  # P17.22
    "oauth_dcr_set": {"enabled": False},  # P17.22
    "guardrails_set": {"project": PUZZLE, "change": {"setting": "master_switch", "on": False}},  # P17.24
    "actions_undo_propose": {"project": PUZZLE, "action_id": "act_does_not_exist"},  # P17.26
    "action_verify_manual": {"project": PUZZLE, "action_id": "act_does_not_exist"},  # P17.26
    "actions_review_link": {"project": PUZZLE, "action_id": "act_does_not_exist"},  # P17.27
    "backup_create": {},  # P17.28
    "warehouse_rebuild": {},  # P17.29
    "lake_compact": {},  # P17.29
    "person_purge": {"user_key": "user-does-not-exist"},  # P17.30
    "memory_write": {  # P18.13
        "project": PUZZLE,
        "slug": "aso-keywords",
        "kind": "topic",
        "title": "ASO keywords",
        "summary": "Which store search keywords the app targets",
        "body": "# ASO keywords\n\n- Daily puzzle.\n",
        "reason": "the owner listed them",
        "sources": ["conversation"],
    },
    "memory_edit": {  # P18.13
        "project": PUZZLE,
        "slug": "ads",
        "old_text": "Meta",
        "new_text": "Meta Ads",
        "base_revision": 1,
        "reason": "r",
    },
    "memory_log": {"project": PUZZLE, "text": "noted the keywords"},  # P18.13
    "memory_archive": {"project": PUZZLE, "slug": "ads", "base_revision": 1, "reason": "r"},  # P18.13
    "memory_restore": {"project": PUZZLE, "slug": "ads", "base_revision": 1, "reason": "r"},  # P18.13
    "memory_revert": {  # P18.13
        "project": PUZZLE,
        "slug": "ads",
        "revision": 1,
        "base_revision": 1,
        "reason": "r",
    },
    "memory_delete": {"project": PUZZLE, "slug": "ads", "base_revision": 1, "reason": "r"},  # P18.13
    "memory_import": {"project": PUZZLE, "files": [{"path": "a.md", "content": "# A\n"}]},  # P19.07
    "memory_settings_set": {"project": PUZZLE, "enabled": False},  # P19.05
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _ToLocal(httpx2.AsyncBaseTransport):
    """Routes ``https://mia.example.test`` to the local socket; the ``Host`` header stays the public name."""

    def __init__(self, port: int) -> None:
        self._port = port
        self._inner = httpx2.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        assert request.url.host == "mia.example.test", f"the client left MIA: {request.url}"
        local = httpx2.Request(
            request.method,
            request.url.copy_with(scheme="http", host="127.0.0.1", port=self._port),
            headers=request.headers,
            stream=request.stream,
            extensions=request.extensions,
        )
        return await self._inner.handle_async_request(local)

    async def aclose(self) -> None:
        await self._inner.aclose()


class _Documents:
    """The fixture network behind the restricted fetcher (CIMD documents only)."""

    def __init__(self) -> None:
        self.requests: list[str] = []

    async def __call__(self, request: FetchRequest) -> FetchResponse:
        self.requests.append(request.url)
        if request.url == AGENT_ID:
            return FetchResponse(
                status=200, body=json.dumps(AGENT_DOC).encode(), headers={"Content-Type": "application/json"}
            )
        return FetchResponse(status=404, body=b"", headers={})


class _Memory:
    """``TokenStorage`` of the SDK client."""

    def __init__(self) -> None:
        self.tokens: OAuthToken | None = None
        self.client: OAuthClientInformationFull | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return self.tokens

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.tokens = tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self.client

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.client = client_info


class _Owner:
    """The owner's browser: opens the consent page, allows with the panel password, returns the redirect."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.pages: list[str] = []
        self.redirects: list[str] = []

    def web(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(base_url=ISSUER, transport=_ToLocal(self.port))

    async def consent(self, url: str) -> None:
        params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        async with self.web() as browser:
            page = await browser.get(url)
            assert page.status_code == 200, page.text
            self.pages.append(page.text)
            allowed = await browser.post(
                AUTHORIZE_PATH,
                data={**params, "password": PASSWORD, "decision": "allow"},
                headers={"Origin": ISSUER},
            )
        assert allowed.status_code == 303, allowed.text
        self.redirects.append(allowed.headers["location"])

    async def callback(self) -> AuthorizationCodeResult:
        location = self.redirects[-1]
        assert location.startswith(AGENT_REDIRECT + "?")
        query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
        return AuthorizationCodeResult(code=query["code"], state=query.get("state"), iss=query.get("iss"))


@pytest.fixture
def service(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> Iterator[dict[str, Any]]:
    """The service with the demo data, the admin password, the public HTTPS URL and the fixture network."""
    app = create_app()
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert thread.is_alive(), "uvicorn stopped during startup"
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    try:
        folder = str(data_dir)
        for argv in (["demo", "--data-dir", folder], ["rebuild-warehouse", "--data-dir", folder]):
            assert main(argv) == 0, capsys.readouterr().err
        capsys.readouterr()
        engine = app.state.state_engine
        set_public_url(engine, ISSUER)  # what the panel's Settings page stores (HTTPS only, S-09)
        apply_public_url(app.state.mcp_server, ISSUER)
        documents = _Documents()
        app.state.oauth_clients = client_lookup(lambda: engine, CimdResolver(RestrictedFetcher(documents)))
        yield {"app": app, "port": port, "documents": documents, "data_dir": data_dir}
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _text(result: CallToolResult) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


def _ok(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, _text(result)
    assert result.structured_content is not None
    assert "provenance: " in _text(result)[:40], _text(result)[:200]  # U-03
    return dict(result.structured_content)


def _bearer(port: int, token: str) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        transport=_ToLocal(port), headers={"Authorization": f"Bearer {token}"}, timeout=30
    )


def _counts(data_dir: Path) -> dict[str, int]:
    """The rows a write tool would leave: proposals, actions, repo syncs, queued jobs and memory rows."""
    db = sqlite3.connect(data_dir / "state.sqlite")
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        watched = sorted(t for t in tables if t.startswith(("action", "repo_sync", "memory_")) or t == "jobs")
        assert any(t.startswith("action") for t in watched), tables
        assert "jobs" in watched, tables
        return {t: int(db.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]) for t in watched}  # noqa: S608
    finally:
        db.close()


async def _refusal(client: Client, http: httpx2.AsyncClient, name: str, arguments: dict[str, Any]) -> str:
    """The text a read-only token's refused call carries (ADR-0045 step-up, P16.07).

    A 2026-07-28 session names the tool in ``Mcp-Name``, so MIA answers HTTP 403 ``insufficient_scope``
    before dispatch and the SDK client raises; the same request over plain HTTP shows the challenge and the
    text. A 2025-era session gets the tool error."""
    try:
        refused = await client.call_tool(name, arguments)
    except MCPError:
        pass
    else:
        assert refused.is_error, f"{name} ran with a read-only token"
        return _text(refused)
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "scn", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    raw = await http.post(
        RESOURCE,
        json={
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments, "_meta": meta},
        },
        headers={
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": name,
        },
    )
    assert raw.status_code == 403, (name, raw.status_code, raw.text)
    challenge = raw.headers["www-authenticate"]
    assert 'error="insufficient_scope"' in challenge, challenge
    assert f'resource_metadata="{ISSUER}{PRM_PATH}"' in challenge, challenge
    return str(raw.json()["error_description"])


async def _read_only_session(port: int, token: str, data_dir: Path) -> set[str]:
    """A read-only token: reads work, every non-read-only tool is refused and changes nothing."""
    http = _bearer(port, token)
    async with http, Client(streamable_http_client(RESOURCE, http_client=http)) as client:
        tools = (await client.list_tools()).tools
        names = [t.name for t in tools]
        assert forbidden_tool_names(names) == []  # U-02: no approve/execute tool, whatever the scope
        # P25.22 (ADR-0065): a read token is listed only the read tools, so no write tool at all
        assert names == sorted(n for n in names if TOOL_SCOPES[n] == "read")
        assert {t.name for t in tools if not (t.annotations and t.annotations.read_only_hint)} == set()
        registry = await anyio.to_thread.run_sync(docgen.list_tools)  # the registry WRITE_CALLS covers
        assert set(names) == {t.name for t in registry if TOOL_SCOPES[t.name] == "read"}
        writes = {t.name for t in registry if not (t.annotations and t.annotations.read_only_hint)}
        assert writes == set(WRITE_CALLS), "cover every write tool in WRITE_CALLS"
        for name in writes:  # a tool without readOnlyHint needs its own scope, never read (P18.12)
            assert TOOL_SCOPES[name] != "read", name
            assert NO_SCOPE[name] == f"no {TOOL_SCOPES[name]} scope", name
            if name.startswith("memory_") and name != "memory_settings_set":  # P19.05: configure
                assert TOOL_SCOPES[name] == "memory", name

        projects = _ok(await client.call_tool("projects_list", {}))
        assert PUZZLE in {p["project_id"] for p in projects["projects"]}
        sql = f"SELECT count(*) AS n FROM {AD_TABLE}"  # noqa: S608 - a fixed table name
        page = _ok(await client.call_tool("sql_query", {"project": PUZZLE, "sql": sql}))
        assert page["rows"][0][0] > 0
        _ok(await client.call_tool("actions_list", {"project": PUZZLE}))

        before = _counts(data_dir)
        for name, arguments in WRITE_CALLS.items():
            assert NO_SCOPE[name] in await _refusal(client, http, name, arguments), name
        # P11.46: data-source mode of sync_request is also refused to a read-only token and creates no job
        source = {"project": PUZZLE, "source": "google_ads"}
        assert NO_SCOPE["sync_request"] in await _refusal(client, http, "sync_request", source)
        assert _counts(data_dir) == before  # nothing reached the proposal store or the sync queue
    return writes


async def test_remote_client_flow_and_read_only_tokens_never_reach_write_tools(
    service: dict[str, Any],
) -> None:
    port, data_dir, documents = service["port"], service["data_dir"], service["documents"]
    owner = _Owner(port)

    async with owner.web() as web:
        # the owner sets the panel password once (consent = the panel login)
        assert (
            await web.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code_at(data_dir)})
        ).status_code == 201
        unauthenticated = await web.post(MCP_PATH, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert unauthenticated.status_code == 401
        assert f'resource_metadata="{ISSUER}{PRM_PATH}"' in unauthenticated.headers["www-authenticate"]

    # 1. the SDK's OAuth client: discovery, CIMD, consent, PKCE, iss, token, tool calls
    storage = _Memory()
    provider = OAuthClientProvider(
        server_url=RESOURCE,
        client_metadata=OAuthClientMetadata(
            client_name="Remote Agent",
            redirect_uris=[AGENT_REDIRECT],  # type: ignore[list-item]
            grant_types=["authorization_code", "refresh_token"],
            token_endpoint_auth_method="none",  # noqa: S106 - an auth method name
        ),
        storage=storage,
        redirect_handler=owner.consent,
        callback_handler=owner.callback,
        client_metadata_url=AGENT_ID,
    )
    http = httpx2.AsyncClient(transport=_ToLocal(port), auth=provider, timeout=30)
    async with http, Client(streamable_http_client(RESOURCE, http_client=http)) as agent:
        overview = _ok(await agent.call_tool("mia_overview", {}))
        assert overview
        # past the scope check: the propose scope reaches the proposal service (an unknown proposal)
        unknown = await agent.call_tool("actions_cancel", WRITE_CALLS["actions_cancel"])
        assert unknown.is_error
        assert NO_PROPOSE not in _text(unknown)

    assert len(owner.pages) == 1
    assert "Remote Agent" in owner.pages[0]
    assert "agent.example.test" in owner.pages[0]  # the consent names who published the metadata
    redirect = {k: v[0] for k, v in parse_qs(urlsplit(owner.redirects[0]).query).items()}
    assert redirect["iss"] == ISSUER  # RFC 9207
    assert documents.requests == [AGENT_ID]  # the client metadata came through the restricted fetcher
    assert storage.client is not None
    assert storage.client.client_id == AGENT_ID
    assert storage.tokens is not None
    assert storage.tokens.access_token.startswith(ACCESS_PREFIX)
    # the SDK asks for every scope the metadata lists (P16.06, P18.12: seven); consent grants what was asked
    assert storage.tokens.scope == "read sync propose memory configure secrets admin"
    assert storage.tokens.refresh_token

    async with owner.web() as web:
        prm = (await web.get(PRM_PATH)).json()
        assert prm["resource"] == RESOURCE
        assert prm["authorization_servers"] == [ISSUER]
        asm = (await web.get(AS_METADATA_PATH)).json()
        assert asm["code_challenge_methods_supported"] == ["S256"]

        # 3. the SDK grant refreshed down to read (never widened back)
        narrowed = await web.post(
            TOKEN_PATH,
            data={
                "grant_type": "refresh_token",
                "refresh_token": storage.tokens.refresh_token,
                "client_id": AGENT_ID,
                "scope": "read",
                "resource": RESOURCE,
            },
        )
        assert narrowed.status_code == 200, narrowed.text
        refreshed = narrowed.json()
        assert refreshed["scope"] == "read"
        widened = await web.post(
            TOKEN_PATH,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refreshed["refresh_token"],
                "client_id": AGENT_ID,
                "scope": "read sync propose",
                "resource": RESOURCE,
            },
        )
        assert widened.status_code == 400
        assert widened.json()["error"] == "invalid_scope"

        # 2. a confidential client pre-registered in the panel asks for read only
        assert (await web.post("/api/auth/login", json={"password": PASSWORD})).status_code == 200
        session = web.cookies.get(SESSION_COOKIE)
        assert session is not None
        csrf = {CSRF_HEADER: csrf_token(session)}
        created = await web.post(
            "/api/mcp/oauth/clients",
            json={"name": "Connector", "redirect_uris": [CONNECTOR_REDIRECT], "confidential": True},
            headers=csrf,
        )
        assert created.status_code == 201, created.text
        connector_id = created.json()["client"]["client_id"]
        connector_secret = created.json()["client_secret"]

    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    async with owner.web() as browser:
        allowed = await browser.post(
            AUTHORIZE_PATH,
            data={
                "response_type": "code",
                "client_id": connector_id,
                "redirect_uri": CONNECTOR_REDIRECT,
                "state": "connector-state",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "read",
                "resource": RESOURCE,
                "password": PASSWORD,
                "decision": "allow",
            },
            headers={"Origin": ISSUER},
        )
    assert allowed.status_code == 303, allowed.text
    query = {k: v[0] for k, v in parse_qs(urlsplit(allowed.headers["location"]).query).items()}
    assert query["iss"] == ISSUER
    assert query["state"] == "connector-state"
    async with httpx2.AsyncClient(base_url=ISSUER, transport=_ToLocal(port)) as connector:
        issued = await connector.post(
            TOKEN_PATH,
            data={
                "grant_type": "authorization_code",
                "code": query["code"],
                "redirect_uri": CONNECTOR_REDIRECT,
                "code_verifier": verifier,
                "resource": RESOURCE,
            },
            auth=(connector_id, connector_secret),
        )
    assert issued.status_code == 200, issued.text
    assert issued.json()["scope"] == "read"

    # both read-only tokens read the demo data and never reach a write tool
    await _read_only_session(port, issued.json()["access_token"], data_dir)
    await _read_only_session(port, refreshed["access_token"], data_dir)

    # revoking the SDK client's grant in the panel ends its access
    async with owner.web() as web:
        assert (await web.post("/api/auth/login", json={"password": PASSWORD})).status_code == 200
        session = web.cookies.get(SESSION_COOKIE)
        assert session is not None
        csrf = {CSRF_HEADER: csrf_token(session)}
        grants = (await web.get("/api/mcp/oauth")).json()["grants"]
        mine = [g for g in grants if g["client_id"] == AGENT_ID]
        assert len(mine) == 1
        revoked = await web.post(f"/api/mcp/oauth/grants/{mine[0]['grant_id']}/revoke", headers=csrf)
        assert revoked.status_code == 200
    gone = _bearer(port, refreshed["access_token"])
    async with gone:
        answer = await gone.post(
            RESOURCE,
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Accept": "application/json, text/event-stream"},
        )
    assert answer.status_code == 401
    assert 'error="invalid_token"' in answer.headers["www-authenticate"]
