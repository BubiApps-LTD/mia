# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P16.09: tools ask the human through URL and form elicitation (docs/mcp/server.md).

Against ``build_server`` over a real socket with a panel-issued token and a test tool that asks by
``need_url`` (a single-use link of P16.08) or ``need_confirm``:

- A 2026-07-28 call declaring ``elicitation.url`` gets an ``InputRequiredResult`` with exactly one URL request
  whose URL starts with the public origin; the retry with the returned ``requestState`` reaches the tool with
  the link ID; a tampered ``requestState`` is refused; a call without the capability gets a tool error that
  names the panel page and no link; the ``mcp_calls`` row records ``input_required`` and never the link.
- The sealing key derives from the master key: a server built again with the same key (a restart) accepts
  the state, one with another key refuses it.
- A form confirm never carries a secret field and needs form mode.
"""

import os
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import uvicorn
from mcp.server.mcpserver import Context
from mcp.server.request_state import InvalidRequestState
from mcp.types import InputRequiredResult
from pydantic import BaseModel
from sqlalchemy import Engine, select

from mia.mcp.audit import AuditLog
from mia.mcp.elicit import (
    CONFIRM,
    MasterKeyStateCodec,
    asked_link,
    confirmation,
    need_confirm,
    need_url,
)
from mia.mcp.server import MCP_PATH, MiaMCPServer, build_server, mount_app
from mia.mcp.tokens import StateTokenVerifier, TokenStore
from mia.state import open_state, state_path
from mia.state.human_links import HumanLinkStore
from mia.state.schema import mcp_calls

ORIGIN = "https://mia.example.test"
PANEL_PAGE = "/sources"
ASK = "elicit_probe"
CONFIRM_TOOL = "confirm_probe"


class Probe(BaseModel):
    provenance: str
    link_id: str | None
    confirmed: bool | None = None


def _register_probes(server: MiaMCPServer, engine: Engine, seen: list[str | None]) -> None:
    @server.tool(name=ASK)
    def elicit_probe(connection: str, ctx: Context[Any, Any]) -> Probe | InputRequiredResult:
        asked = asked_link(ctx)
        seen.append(asked)
        if asked is not None:
            return Probe(provenance="test", link_id=asked)
        link = HumanLinkStore(engine).create("credential", principal="test", subject=connection)
        return need_url(
            ctx,
            f"{ORIGIN}/connect/{link.link_id}",
            "Enter the key on MIA's page.",
            link_id=link.link_id,
            purpose="credential",
            panel_page=PANEL_PAGE,
        )

    @server.tool(name=CONFIRM_TOOL)
    def confirm_probe(ctx: Context[Any, Any]) -> Probe | InputRequiredResult:
        answer = confirmation(ctx)
        if answer is not None:
            return Probe(provenance="test", link_id=None, confirmed=answer.action == "accept")
        schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
        return need_confirm(ctx, schema, "Type the project name to delete it.", panel_page="/projects")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(server: MiaMCPServer) -> tuple[uvicorn.Server, threading.Thread, str]:
    port = _free_port()
    web = uvicorn.Server(uvicorn.Config(mount_app(server), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=web.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not web.started:
        assert thread.is_alive(), "uvicorn stopped during startup"
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    return web, thread, f"http://127.0.0.1:{port}{MCP_PATH}"


@pytest.fixture
def site(tmp_path: Any) -> Iterator[dict[str, Any]]:
    engine = open_state(state_path(tmp_path))
    token = TokenStore(engine).create("agent").token
    master = secrets.token_bytes(32)
    seen: list[str | None] = []
    running: list[tuple[uvicorn.Server, threading.Thread]] = []

    def start(key: bytes) -> str:
        server = build_server(
            StateTokenVerifier(lambda: engine), audit=lambda: AuditLog(engine), state_key=lambda: key
        )
        _register_probes(server, engine, seen)
        web, thread, url = _serve(server)
        running.append((web, thread))
        return url

    try:
        yield {"start": start, "master": master, "token": token, "engine": engine, "seen": seen}
    finally:
        for web, thread in running:
            web.should_exit = True
            thread.join(timeout=10)
        engine.dispose()


def _call(
    url: str,
    token: str,
    name: str,
    arguments: dict[str, Any],
    *,
    capabilities: dict[str, Any],
    state: str | None = None,
    responses: dict[str, Any] | None = None,
) -> dict[str, Any]:
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "elicit-test", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": capabilities,
    }
    params: dict[str, Any] = {"name": name, "arguments": arguments, "_meta": meta}
    if state is not None:
        params["requestState"] = state
    if responses is not None:
        params["inputResponses"] = responses
    reply = httpx.post(
        url,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": name,
        },
        timeout=10,
    )
    body: dict[str, Any] = reply.json()
    # a JSON-RPC error (a refused requestState) answers 400, a result 200
    assert reply.status_code == (400 if "error" in body else 200), reply.text
    return body


URL_MODE: dict[str, Any] = {"elicitation": {"url": {}}}
ACCEPTED: dict[str, Any] = {"credential": {"action": "accept"}}


def _tamper(state: str) -> str:
    flip = "A" if state[-5] != "A" else "B"
    return state[:-5] + flip + state[-4:]


def test_a_tool_asks_by_url_only_when_the_client_declares_it(site: dict[str, Any]) -> None:
    url = site["start"](site["master"])
    token = site["token"]

    asked = _call(url, token, ASK, {"connection": "c1"}, capabilities=URL_MODE)["result"]
    assert asked["resultType"] == "input_required", asked
    requests = asked["inputRequests"]
    assert list(requests) == ["credential"]  # exactly one request
    request = requests["credential"]
    assert request["method"] == "elicitation/create"
    assert request["params"]["mode"] == "url"
    link_url = request["params"]["url"]
    assert link_url.startswith(f"{ORIGIN}/connect/")
    link_id = link_url.rsplit("/", 1)[1]
    state = asked["requestState"]
    assert link_id not in state  # sealed, not readable by the client

    # the retry with the returned requestState reaches the tool with the link ID
    done = _call(
        url, token, ASK, {"connection": "c1"}, capabilities=URL_MODE, state=state, responses=ACCEPTED
    )
    assert done["result"]["structuredContent"]["link_id"] == link_id, done
    assert site["seen"][-1] == link_id

    # a tampered requestState is refused before the tool runs
    calls_before = len(site["seen"])
    refused = _call(url, token, ASK, {"connection": "c1"}, capabilities=URL_MODE, state=_tamper(state))
    assert refused["error"]["message"] == "Invalid or expired requestState", refused
    assert len(site["seen"]) == calls_before
    # state bound to its arguments: replayed for another connection, it is refused too
    other = _call(url, token, ASK, {"connection": "c2"}, capabilities=URL_MODE, state=state)
    assert other["error"]["message"] == "Invalid or expired requestState", other

    # without the capability: a tool error that names the panel page, and no link
    plain = _call(url, token, ASK, {"connection": "c1"}, capabilities={})["result"]
    assert plain.get("resultType") != "input_required"
    assert plain["isError"] is True
    text = " ".join(c["text"] for c in plain["content"])
    assert PANEL_PAGE in text
    assert "cannot open MIA's secure page" in text
    assert "/connect/" not in text
    assert "inputRequests" not in plain
    form_only = _call(url, token, ASK, {"connection": "c1"}, capabilities={"elicitation": {"form": {}}})
    assert form_only["result"]["isError"] is True

    # the audit rows never hold the link
    with site["engine"].connect() as conn:
        rows = conn.execute(select(mcp_calls.c.tool, mcp_calls.c.arguments, mcp_calls.c.error)).fetchall()
    assert rows
    assert all(row.tool == ASK for row in rows)
    assert any(row.error == "input_required: credential" for row in rows)
    for row in rows:
        assert link_id not in f"{row.arguments} {row.error}"
        assert "/connect/" not in f"{row.arguments} {row.error}"


def test_request_state_survives_a_restart_and_needs_the_same_master_key(site: dict[str, Any]) -> None:
    first = site["start"](site["master"])
    asked = _call(first, site["token"], ASK, {"connection": "c1"}, capabilities=URL_MODE)["result"]
    state = asked["requestState"]
    link_id = asked["inputRequests"]["credential"]["params"]["url"].rsplit("/", 1)[1]

    restarted = site["start"](site["master"])
    again = _call(restarted, site["token"], ASK, {"connection": "c1"}, capabilities=URL_MODE, state=state)
    assert again["result"]["structuredContent"]["link_id"] == link_id, again

    other_key = site["start"](secrets.token_bytes(32))
    refused = _call(other_key, site["token"], ASK, {"connection": "c1"}, capabilities=URL_MODE, state=state)
    assert refused["error"]["message"] == "Invalid or expired requestState", refused


def test_a_form_confirm_needs_form_mode_and_returns_the_answer(site: dict[str, Any]) -> None:
    url = site["start"](site["master"])
    token = site["token"]
    asked = _call(url, token, CONFIRM_TOOL, {}, capabilities={"elicitation": {}})["result"]  # bare = form
    assert list(asked["inputRequests"]) == [CONFIRM]
    assert asked["inputRequests"][CONFIRM]["params"]["mode"] == "form"
    answer = {CONFIRM: {"action": "accept", "content": {"name": "Puzzle Pals"}}}
    done = _call(url, token, CONFIRM_TOOL, {}, capabilities={"elicitation": {}}, state=asked["requestState"],
                 responses=answer)  # fmt: skip
    assert done["result"]["structuredContent"]["confirmed"] is True, done
    url_only = _call(url, token, CONFIRM_TOOL, {}, capabilities=URL_MODE)["result"]
    assert url_only["isError"] is True
    assert "/projects" in url_only["content"][0]["text"]


@pytest.mark.parametrize(
    "prop",
    [
        {"api_key": {"type": "string"}},
        {"name": {"type": "string", "format": "password"}},
        {"name": {"type": "string", "writeOnly": True}},
        {"name": {"type": "object"}},
    ],
)
def test_a_confirm_form_never_carries_a_secret_field(prop: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="confirm form"):
        need_confirm(None, {"type": "object", "properties": prop}, "?", panel_page="/x")  # type: ignore[arg-type]


def test_the_state_codec_follows_the_master_key() -> None:
    key = secrets.token_bytes(32)
    sealed = MasterKeyStateCodec(lambda: key).seal(b"link:abc")
    assert MasterKeyStateCodec(lambda: key).unseal(sealed) == b"link:abc"
    with pytest.raises(InvalidRequestState):
        MasterKeyStateCodec(lambda: os.urandom(32)).unseal(sealed)
    with pytest.raises(InvalidRequestState):
        MasterKeyStateCodec(lambda: None).unseal(sealed)
