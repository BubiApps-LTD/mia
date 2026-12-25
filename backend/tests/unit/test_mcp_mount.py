# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.01: the MCP endpoint mounted into the MIA app (ADR-0027, docs/mcp/server.md).

Over a real socket (uvicorn, so the FastAPI lifespan runs the MCP session manager):

- ``/healthz`` and ``/mcp`` live in one app; ``/mcp`` answers itself (no ``/mcp/`` redirect);
- without a panel-issued token (P3.02) every MCP request gets 401 (S-03); OAuth metadata only with the
  public URL (P10.01);
- a 2025-11-25 handshake client and a 2026-07-28 ``server/discover`` client both reach the endpoint;
- ``tools/list`` is ordered by name whatever the registration order and carries ``ttlMs``;
- Host/Origin validation admits loopback and the public URL from ``state.sqlite``, and nothing else.
"""

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken
from mcp.shared._httpx_utils import create_mcp_http_client

from mia.app import create_app
from mia.mcp.server import LIST_TTL_MS, MCP_PATH, transport_security
from mia.mcp.tools import TOOL_SCOPES
from mia.state import open_state, state_path
from mia.state.settings import SettingError, normalize_public_url, public_url, set_public_url

TOKEN = "mia_test_" + "b" * 40
PUBLIC_HOST = "mia.example.test"
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "p3-01-test", "version": "0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class OneToken:
    async def verify_token(self, token: str) -> AccessToken | None:
        if token != TOKEN:
            return None
        return AccessToken(token="tok_test", client_id="tok_test", scopes=["read"])  # noqa: S106


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(app: FastAPI) -> Iterator[str]:
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive(), "uvicorn stopped during startup"
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _app_with_tools(data_dir: Path) -> FastAPI:
    app = create_app(data_dir=data_dir, token_verifier=OneToken())

    # Registered out of name order on purpose: tools/list must not depend on registration order.
    def zeta_tool(x: int) -> int:
        return x

    def alpha_tool(x: int) -> int:
        return x

    def mid_tool(x: int) -> int:
        return x

    for fn in (zeta_tool, alpha_tool, mid_tool):
        app.state.mcp_server.add_tool(fn)
    return app


@pytest.fixture
def base_url(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    for name in ("zeta_tool", "alpha_tool", "mid_tool"):  # P25.22: a tool without a scope is never listed
        monkeypatch.setitem(TOOL_SCOPES, name, "read")
    engine = open_state(state_path(data_dir))
    set_public_url(engine, f"https://{PUBLIC_HOST}/")
    engine.dispose()
    yield from _serve(_app_with_tools(data_dir))


@pytest.fixture
def no_token_url(data_dir: Path) -> Iterator[str]:
    yield from _serve(create_app(data_dir=data_dir))


def _post(base: str, body: dict[str, Any], **headers: str) -> httpx.Response:
    return httpx.post(f"{base}{MCP_PATH}", json=body, headers={**MCP_HEADERS, **headers}, timeout=10)


def test_healthz_and_mcp_share_one_app(base_url: str) -> None:
    assert httpx.get(f"{base_url}/healthz", timeout=10).json() == {"status": "ok"}
    r = _post(base_url, INIT, **AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["serverInfo"]["name"] == "mia"


@pytest.mark.parametrize("auth", [None, f"Bearer {TOKEN}", "Bearer anything", "Basic dXNlcjpwYXNz"])
def test_without_issued_tokens_every_request_is_401(no_token_url: str, auth: str | None) -> None:
    headers = {"Authorization": auth} if auth else {}
    r = _post(no_token_url, INIT, **headers)
    assert r.status_code == 401
    assert r.headers["www-authenticate"].lower().startswith("bearer")
    assert (
        httpx.get(f"{no_token_url}{MCP_PATH}", headers={**MCP_HEADERS, **headers}, timeout=10).status_code
        == 401
    )


def test_other_paths_stay_with_fastapi(base_url: str) -> None:
    assert httpx.get(f"{base_url}/does-not-exist", timeout=10).status_code == 404
    r = httpx.post(f"{base_url}{MCP_PATH}/", json=INIT, headers={**MCP_HEADERS, **AUTH}, timeout=10)
    assert r.status_code != 200


def test_wrong_token_is_401_naming_the_oauth_metadata_of_the_public_url(base_url: str) -> None:
    # Since P10.01 the public HTTPS URL turns the OAuth 2.1 server on (oauth:test covers it in full; without a
    # public URL nothing is published).
    r = _post(base_url, INIT, Authorization="Bearer wrong")
    assert r.status_code == 401
    metadata = f"https://{PUBLIC_HOST}/.well-known/oauth-protected-resource/mcp"
    assert f'resource_metadata="{metadata}"' in r.headers["www-authenticate"]
    assert httpx.get(f"{base_url}/.well-known/oauth-protected-resource", timeout=10).status_code == 404
    for path in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-authorization-server"):
        assert httpx.get(f"{base_url}{path}", timeout=10).status_code == 200, path


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
async def test_both_protocol_generations_list_tools_in_name_order(base_url: str, mode: str) -> None:
    http = create_mcp_http_client(headers=AUTH)
    async with (
        http,
        Client(streamable_http_client(f"{base_url}{MCP_PATH}", http_client=http), mode=mode) as client,
    ):
        assert client.session.protocol_version == ("2025-11-25" if mode == "legacy" else "2026-07-28")
        first = await client.list_tools()
        second = await client.list_tools()
        names = [t.name for t in first.tools]
        assert names == sorted(names)  # the read tools (P3.07) sit among the test's own tools
        assert [n for n in names if n.endswith("_tool")] == ["alpha_tool", "mid_tool", "zeta_tool"]
        assert [t.model_dump() for t in second.tools] == [t.model_dump() for t in first.tools]


def test_server_discover_and_tools_list_ttl(base_url: str) -> None:
    modern = {**MCP_HEADERS, **AUTH, "MCP-Protocol-Version": "2026-07-28"}
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "p3-01-test", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    discover = {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta}}
    r = httpx.post(
        f"{base_url}{MCP_PATH}",
        json=discover,
        headers={**modern, "Mcp-Method": "server/discover"},
        timeout=10,
    )
    assert r.status_code == 200, r.text
    assert "2026-07-28" in r.json()["result"]["supportedVersions"]
    listing = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": meta}}
    r = httpx.post(
        f"{base_url}{MCP_PATH}", json=listing, headers={**modern, "Mcp-Method": "tools/list"}, timeout=10
    )
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result["ttlMs"] == LIST_TTL_MS
    assert result["cacheScope"] == "private"
    names = [t["name"] for t in result["tools"]]
    assert names == sorted(names)
    assert [n for n in names if n.endswith("_tool")] == ["alpha_tool", "mid_tool", "zeta_tool"]


def test_public_url_host_and_origin_admitted(base_url: str) -> None:
    for host in (PUBLIC_HOST, f"{PUBLIC_HOST}:443"):
        r = _post(base_url, INIT, **AUTH, Host=host, Origin=f"https://{PUBLIC_HOST}")
        assert r.status_code == 200, (host, r.text)


@pytest.mark.parametrize(
    ("host", "origin", "status"),
    [
        ("evil.example", None, 421),
        ("evil.example:80", None, 421),
        (f"{PUBLIC_HOST}.evil.example", None, 421),
        (PUBLIC_HOST, "https://evil.example", 403),
        (PUBLIC_HOST, f"http://{PUBLIC_HOST}", 403),
        (None, "https://evil.example", 403),
    ],
)
def test_foreign_host_or_origin_rejected(
    base_url: str, host: str | None, origin: str | None, status: int
) -> None:
    headers = dict(AUTH)
    if host:
        headers["Host"] = host
    if origin:
        headers["Origin"] = origin
    assert _post(base_url, INIT, **headers).status_code == status


def test_auth_runs_before_host_check(base_url: str) -> None:
    assert _post(base_url, INIT, Host="evil.example").status_code == 401


def test_public_host_rejected_when_no_public_url_is_set(data_dir: Path) -> None:
    for url in _serve(_app_with_tools(data_dir)):
        assert _post(url, INIT, **AUTH, Host=PUBLIC_HOST).status_code == 421
        assert _post(url, INIT, **AUTH, Host="localhost:1234").status_code == 200


def test_host_refusal_names_the_public_url_fix_without_one(data_dir: Path) -> None:
    """P11.08 (R-02, pilot friction): a token holder calling the tailnet name gets the fix, not a bare 421."""
    for url in _serve(_app_with_tools(data_dir)):
        r = _post(url, INIT, **AUTH, Host=f"{PUBLIC_HOST}:8790")
        assert r.status_code == 421
        assert r.headers["content-type"].startswith("text/plain")
        assert "no public URL is set" in r.text
        assert "Settings" in r.text
        assert f"https://{PUBLIC_HOST}:8790" in r.text
        assert "http://127.0.0.1:8790/mcp" in r.text


def test_host_refusal_names_the_configured_public_url(base_url: str) -> None:
    r = _post(base_url, INIT, **AUTH, Host="other.example.test")
    assert r.status_code == 421
    assert f"https://{PUBLIC_HOST}/mcp" in r.text
    assert "no public URL is set" not in r.text


@pytest.mark.parametrize("host", ["evil.example X-Injected: 1", "a" * 300, "<script>"])
def test_host_refusal_never_echoes_an_unsafe_host(data_dir: Path, host: str) -> None:
    for url in _serve(_app_with_tools(data_dir)):
        r = _post(url, INIT, **AUTH, Host=host)
        assert r.status_code in {400, 421}
        assert "<script>" not in r.text
        assert "a" * 300 not in r.text
        assert "X-Injected" not in r.text


@pytest.mark.parametrize(
    ("value", "normalized"),
    [
        ("https://MIA.Example.test", "https://mia.example.test"),
        ("https://mia.example.test:443/", "https://mia.example.test"),
        ("https://mia.example.test:8443", "https://mia.example.test:8443"),
        ("https://[2001:db8::1]:8443", "https://[2001:db8::1]:8443"),
    ],
)
def test_public_url_normalized(value: str, normalized: str) -> None:
    assert normalize_public_url(value) == normalized


@pytest.mark.parametrize(
    "value",
    [
        "http://mia.example.test",  # S-09
        "mia.example.test",
        "https://",
        "https://user:pw@mia.example.test",
        "https://mia.example.test/mia",
        "https://mia.example.test/?x=1",
        "https://mia.example.test:99999",
    ],
)
def test_public_url_rejected(value: str, data_dir: Path) -> None:
    with pytest.raises(SettingError):
        normalize_public_url(value)
    engine = open_state(state_path(data_dir))
    try:
        with pytest.raises(SettingError):
            set_public_url(engine, value)
        assert public_url(engine) is None
    finally:
        engine.dispose()


def test_public_url_can_be_cleared(data_dir: Path) -> None:
    engine = open_state(state_path(data_dir))
    try:
        set_public_url(engine, "https://mia.example.test")
        assert public_url(engine) == "https://mia.example.test"
        set_public_url(engine, None)
        assert public_url(engine) is None
    finally:
        engine.dispose()


def test_transport_security_hosts() -> None:
    local = transport_security(None)
    assert local.enable_dns_rebinding_protection
    assert local.allowed_hosts == ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    custom = transport_security("https://mia.example.test:8443")
    assert custom.allowed_hosts[-1] == "mia.example.test:8443"
    assert custom.allowed_origins[-1] == "https://mia.example.test:8443"
    with pytest.raises(ValueError, match="S-09"):
        transport_security("http://mia.example.test")
