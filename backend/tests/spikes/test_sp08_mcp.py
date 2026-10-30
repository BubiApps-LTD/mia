# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P0.17 (SP-08, MCP SDK 2.x, ADR-0027).

The prototype in ``spikes/sp08.py`` mounts ``MCPServer.streamable_http_app()`` into FastAPI. Over a real
socket (uvicorn), this suite keeps the decision from regressing:

- FastAPI routes and ``/mcp`` live in one app; the session manager runs in the FastAPI lifespan;
- the SDK bearer hook (``TokenVerifier``) admits a known token and answers 401 + ``WWW-Authenticate``
  without, with a wrong, or with a non-bearer credential, before any MCP processing (S-03); no OAuth
  metadata route is published while MIA has no authorization server (ADR-0018);
- Host/Origin validation rejects a foreign Host (421) and Origin (403) and admits a configured public host;
- a 2025-11-25 handshake client and a 2026-07-28 stateless client both list and call the tool, which
  carries ``outputSchema``, ``readOnlyHint`` and ``structuredContent`` with provenance first (U-03).
"""

import json
import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from spikes.sp08 import MCP_PATH, SDK_PIN, create_app, token_hash

TOKEN = "mia_test_" + "a" * 40
PUBLIC_HOST = "mia.example.test"
INIT_2025 = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "sp08-test", "version": "0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    app = create_app({"tok_test": (token_hash(TOKEN), ["read"])}, public_url=url, public_hosts=[PUBLIC_HOST])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    yield url
    server.should_exit = True
    thread.join(timeout=10)


def _post(base_url: str, body: dict[str, Any], **headers: str) -> httpx.Response:
    return httpx.post(f"{base_url}{MCP_PATH}", json=body, headers={**MCP_HEADERS, **headers}, timeout=10)


def test_sdk_pin() -> None:
    from importlib.metadata import version

    assert version("mcp") == SDK_PIN


def test_fastapi_routes_and_mcp_share_one_app(base_url: str) -> None:
    assert httpx.get(f"{base_url}/healthz", timeout=10).json() == {"status": "ok"}
    # No /mcp/ redirect: the endpoint answers at /mcp itself.
    r = _post(base_url, INIT_2025, Authorization=f"Bearer {TOKEN}")
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    "auth",
    [None, "Bearer wrong-token", "Basic dXNlcjpwYXNz", f"bearer{TOKEN}", f"Bearer {TOKEN}x"],
)
def test_unauthenticated_requests_get_401(base_url: str, auth: str | None) -> None:
    headers = {"Authorization": auth} if auth else {}
    r = _post(base_url, INIT_2025, **headers)
    assert r.status_code == 401
    assert r.headers["www-authenticate"].lower().startswith("bearer")
    # The body never echoes the presented credential.
    assert TOKEN not in r.text


def test_get_and_delete_also_need_auth(base_url: str) -> None:
    assert httpx.get(f"{base_url}{MCP_PATH}", headers=MCP_HEADERS, timeout=10).status_code == 401
    assert httpx.delete(f"{base_url}{MCP_PATH}", timeout=10).status_code == 401


def test_no_oauth_metadata_published_before_p10(base_url: str) -> None:
    for path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
        "/.well-known/oauth-authorization-server",
    ):
        assert httpx.get(f"{base_url}{path}", timeout=10).status_code == 404, path
    r = _post(base_url, INIT_2025)
    assert "resource_metadata" not in r.headers["www-authenticate"]


def test_foreign_host_rejected(base_url: str) -> None:
    r = _post(base_url, INIT_2025, Authorization=f"Bearer {TOKEN}", Host="evil.example:80")
    assert r.status_code == 421


def test_foreign_origin_rejected(base_url: str) -> None:
    r = _post(base_url, INIT_2025, Authorization=f"Bearer {TOKEN}", Origin="https://evil.example")
    assert r.status_code == 403


def test_configured_public_host_admitted(base_url: str) -> None:
    r = _post(
        base_url,
        INIT_2025,
        Authorization=f"Bearer {TOKEN}",
        Host=PUBLIC_HOST,
        Origin=f"https://{PUBLIC_HOST}",
    )
    assert r.status_code == 200, r.text


def test_host_check_does_not_leak_before_auth(base_url: str) -> None:
    # Auth runs first: an unauthenticated caller learns nothing about the host allowlist.
    r = _post(base_url, INIT_2025, Host="evil.example:80")
    assert r.status_code == 401


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
async def test_both_protocol_generations_list_and_call(base_url: str, mode: str) -> None:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {TOKEN}"})
    async with http:
        transport = streamable_http_client(f"{base_url}{MCP_PATH}", http_client=http)
        async with Client(transport, mode=mode) as client:
            expected = "2025-11-25" if mode == "legacy" else "2026-07-28"
            assert client.session.protocol_version == expected
            tools = (await client.list_tools()).tools
            assert [t.name for t in tools] == ["spike_echo"]
            tool = tools[0]
            assert tool.input_schema["properties"]["text"]["type"] == "string"
            assert tool.output_schema is not None
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is True
            result = await client.call_tool("spike_echo", {"text": "hello"})
            assert not result.is_error
            structured = result.structured_content
            assert structured is not None
            assert next(iter(structured)) == "provenance"
            assert structured["text"] == "hello"
            assert structured["caller"] == "tok_test"
            # The text form carries the same object.
            text = result.content[0]
            assert json.loads(text.text) == structured  # type: ignore[union-attr]


def test_2025_06_18_handshake_without_version_header(base_url: str) -> None:
    # Codex CLI 0.165 and Gemini CLI 0.62 offer 2025-06-18; Gemini then omits MCP-Protocol-Version.
    auth = {"Authorization": f"Bearer {TOKEN}"}
    init = {**INIT_2025, "params": {**INIT_2025["params"], "protocolVersion": "2025-06-18"}}  # type: ignore[dict-item]
    r = _post(base_url, init, **auth)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["protocolVersion"] == "2025-06-18"
    r = _post(base_url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, **auth)
    assert r.status_code == 200, r.text
    assert [t["name"] for t in r.json()["result"]["tools"]] == ["spike_echo"]
    call = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "spike_echo", "arguments": {"text": "x"}},
    }
    r = _post(base_url, call, **auth)
    assert r.json()["result"]["structuredContent"]["text"] == "x"
