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

P16.10 (M32 option 1): a call without URL mode gets the printed single-use link as an ordinary result
(``structuredContent.link``); the link opens its page once; the next call reports the link's outcome and never
repeats it; a fresh link comes when the call asks for one or the last one ran out unused. A tool that
passes no ``expires_at`` keeps the tool error that names the panel page.

P20.02: on the default loopback install (no public URL) the confirm link is ``http://127.0.0.1:8790/confirm/<id>``;
every human-page link is built by ``page_origin`` (static scan).
"""

import ast
import os
import re
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp.server.mcpserver import Context
from mcp.server.request_state import InvalidRequestState
from mcp.types import InputRequiredResult
from pydantic import BaseModel
from sqlalchemy import Engine, select

from mia.app import create_app
from mia.demo.identity import PROJECT_NAMES
from mia.mcp.audit import AuditLog
from mia.mcp.elicit import (
    CONFIRM,
    MAX_LINK_BYTES,
    MasterKeyStateCodec,
    PrintedLink,
    asked_link,
    confirmation,
    declares_url,
    earlier_link,
    need_confirm,
    need_url,
)
from mia.mcp.human_tools import page_origin
from mia.mcp.server import MCP_PATH, MiaMCPServer, build_server, mount_app
from mia.mcp.tokens import StateTokenVerifier, TokenStore, local_origin
from mia.state import open_state, state_path
from mia.state.human_links import HumanLinkStore
from mia.state.schema import mcp_calls
from mia.state.settings import PUBLIC_URL_KEY, set_public_url, set_setting
from tests._admin_setup import setup_code

ORIGIN = "https://mia.example.test"
PANEL_PAGE = "/sources"
ASK = "elicit_probe"
ASK_NO_PRINT = "elicit_probe_no_print"
CONFIRM_TOOL = "confirm_probe"
SENTENCE = "Enter the key on MIA's page; you sign in to MIA there and the link works once, for 15 minutes."


class Probe(BaseModel):
    provenance: str
    link_id: str | None
    confirmed: bool | None = None
    link: str | None = None
    expires_at: str | None = None
    message: str | None = None
    outcome: str | None = None


def _register_probes(server: MiaMCPServer, engine: Engine, seen: list[str | None]) -> None:
    @server.tool(name=ASK)
    def elicit_probe(
        connection: str, ctx: Context[Any, Any], new_link: bool = False
    ) -> Probe | InputRequiredResult:
        asked = asked_link(ctx)
        seen.append(asked)
        if asked is not None:
            return Probe(provenance="test", link_id=asked)
        earlier = earlier_link(
            ctx, engine, purposes=("credential",), principal="test", subject=connection, new_link=new_link
        )
        if earlier is not None:  # a printed link was made before: its outcome, never the link again
            return Probe(provenance="test", link_id=None, outcome=earlier.outcome)
        link = HumanLinkStore(engine).create(
            "credential", principal="test", subject=connection, elicited=declares_url(ctx)
        )
        asked_human = need_url(
            ctx,
            f"{ORIGIN}/connect/{link.link_id}",
            SENTENCE,
            link_id=link.link_id,
            purpose="credential",
            panel_page=PANEL_PAGE,
            expires_at=link.expires_at,
        )
        if isinstance(asked_human, PrintedLink):
            return Probe(
                provenance="test",
                link_id=None,
                link=asked_human.link,
                expires_at=asked_human.expires_at,
                message=asked_human.message,
                outcome="pending",
            )
        return asked_human

    @server.tool(name=ASK_NO_PRINT)
    def elicit_probe_no_print(connection: str, ctx: Context[Any, Any]) -> Probe | InputRequiredResult:
        link = HumanLinkStore(engine).create("credential", principal="test", subject=connection)
        asked_human = need_url(
            ctx,
            f"{ORIGIN}/connect/{link.link_id}",
            SENTENCE,
            link_id=link.link_id,
            purpose="credential",
            panel_page=PANEL_PAGE,
        )
        assert isinstance(asked_human, InputRequiredResult)
        return asked_human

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

    # without the capability, a tool that offers no printed link (no expires_at): a tool error that names
    # the panel page, and no link (the printed link of P16.10 is the next test)
    plain = _call(url, token, ASK_NO_PRINT, {"connection": "c1"}, capabilities={})["result"]
    assert plain.get("resultType") != "input_required"
    assert plain["isError"] is True
    text = " ".join(c["text"] for c in plain["content"])
    assert PANEL_PAGE in text
    assert "cannot open MIA's secure page" in text
    assert "/connect/" not in text
    assert "inputRequests" not in plain
    form_only = _call(
        url, token, ASK_NO_PRINT, {"connection": "c1"}, capabilities={"elicitation": {"form": {}}}
    )
    assert form_only["result"]["isError"] is True

    # the audit rows never hold the link
    with site["engine"].connect() as conn:
        rows = conn.execute(select(mcp_calls.c.tool, mcp_calls.c.arguments, mcp_calls.c.error)).fetchall()
    assert rows
    assert {row.tool for row in rows} == {ASK, ASK_NO_PRINT}
    assert any(row.error == "input_required: credential" for row in rows)
    for row in rows:
        assert link_id not in f"{row.arguments} {row.error}"
        assert "/connect/" not in f"{row.arguments} {row.error}"


def test_a_client_without_url_mode_gets_a_printed_single_use_link(site: dict[str, Any]) -> None:
    url = site["start"](site["master"])
    token = site["token"]
    engine = site["engine"]
    links = HumanLinkStore(engine)
    texts: list[str] = []

    def call(arguments: dict[str, Any], capabilities: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = _call(url, token, ASK, arguments, capabilities=capabilities)["result"]
        assert result.get("isError") is not True, result
        assert result.get("resultType") != "input_required", result
        assert "inputRequests" not in result
        texts.append(str(result))
        return dict(result["structuredContent"])

    # a 2026-07-28 call without the capability (and one declaring form mode only): an ordinary result
    # carrying the single-use link, its expiry and the sentence for the human
    before = datetime.now(UTC)
    printed = call({"connection": "c1"}, {})
    link_url = printed["link"]
    assert link_url.startswith(f"{ORIGIN}/connect/"), printed
    assert len(link_url.encode()) < MAX_LINK_BYTES
    link_id = link_url.rsplit("/", 1)[1]
    assert printed["message"] == SENTENCE
    assert printed["outcome"] == "pending"
    expires = datetime.strptime(printed["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert before + timedelta(minutes=14) <= expires <= before + timedelta(minutes=16)
    form_only = call({"connection": "c2"}, {"elicitation": {"form": {}}})
    assert form_only["link"].startswith(f"{ORIGIN}/connect/")

    # the human has not used it yet: the next call says pending and never repeats the link
    again = call({"connection": "c1"}, {})
    assert (again["outcome"], again["link"]) == ("pending", None), again

    # opening it twice consumes it once (the page asks for the panel session; the link alone signs no one in)
    assert links.consume(link_id, purpose="credential") is not None
    assert links.consume(link_id, purpose="credential") is None
    assert links.record_outcome(link_id, "saved_and_tested")

    # after use the next call returns the outcome, and no new link until the call asks for one
    for _ in range(2):
        after = call({"connection": "c1"}, {})
        assert (after["outcome"], after["link"]) == ("saved_and_tested", None), after
    fresh = call({"connection": "c1", "new_link": True}, {})
    assert fresh["outcome"] == "pending"
    assert fresh["link"].startswith(f"{ORIGIN}/connect/")
    assert fresh["link"] != link_url

    # a link that ran out unused cannot be opened any more: the next call makes a new one
    links.create("credential", principal="test", subject="c4", now=datetime.now(UTC) - timedelta(minutes=16))
    stale = links.latest(purposes=("credential",), principal="test", subject="c4")
    assert stale is not None
    assert stale.outcome == "expired"
    renewed = call({"connection": "c4"}, {})
    assert (renewed["outcome"], renewed["link"][: len(ORIGIN)]) == ("pending", ORIGIN), renewed
    # another connection's link is never this one's
    assert call({"connection": "c3"}, {})["link"] not in (link_url, fresh["link"])

    # a URL-mode client still asks by elicitation (and never gets an earlier link's outcome instead)
    asked = _call(url, token, ASK, {"connection": "c1"}, capabilities=URL_MODE)["result"]
    assert asked["resultType"] == "input_required", asked

    # the audit rows hold no link; only the printed result itself carries it
    with engine.connect() as conn:
        rows = conn.execute(select(mcp_calls.c.arguments, mcp_calls.c.error)).fetchall()
    for row in rows:
        assert "/connect/" not in f"{row.arguments} {row.error}"
        assert link_id not in f"{row.arguments} {row.error}"
    assert sum(link_id in text for text in texts) == 1


def test_a_link_sent_by_url_elicitation_is_never_reported_to_a_printed_link_client(
    site: dict[str, Any],
) -> None:
    """P16.26: a URL-mode link a closed client never showed is not a printed client's link; it prints one."""
    url = site["start"](site["master"])
    token = site["token"]
    links = HumanLinkStore(site["engine"])

    def printed_call(connection: str) -> dict[str, Any]:
        result: dict[str, Any] = _call(url, token, ASK, {"connection": connection}, capabilities={})["result"]
        assert result.get("isError") is not True, result
        return dict(result["structuredContent"])

    # a URL-mode client asked, and the human never saw (or opened) that link
    asked = _call(url, token, ASK, {"connection": "c1"}, capabilities=URL_MODE)["result"]
    assert asked["resultType"] == "input_required", asked
    elicited_id = asked["inputRequests"]["credential"]["params"]["url"].rsplit("/", 1)[1]

    # a later client without URL mode gets a link of its own to show, never a bare "pending"
    first = printed_call("c1")
    assert first["outcome"] == "pending"
    assert first["link"] is not None, first
    assert first["link"].startswith(f"{ORIGIN}/connect/"), first
    assert elicited_id not in first["link"]

    # its own printed link is then what it reports: pending without repeating it
    again = printed_call("c1")
    assert (again["outcome"], again["link"]) == ("pending", None), again

    # an elicited link the human did use is reported (its outcome is real), and no new link is made
    asked = _call(url, token, ASK, {"connection": "c2"}, capabilities=URL_MODE)["result"]
    used_id = asked["inputRequests"]["credential"]["params"]["url"].rsplit("/", 1)[1]
    assert links.consume(used_id, purpose="credential") is not None
    assert links.record_outcome(used_id, "saved_and_tested")
    after = printed_call("c2")
    assert (after["outcome"], after["link"]) == ("saved_and_tested", None), after


def test_tools_that_print_links_record_how_the_link_was_sent() -> None:
    """P16.26: every tool that may print its link marks at creation whether URL elicitation sent it."""
    offenders: list[str] = []
    for path in sorted(MCP_SOURCES.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)]
            prints = any(
                isinstance(c.func, ast.Name)
                and c.func.id == "need_url"
                and any(k.arg == "expires_at" for k in c.keywords)
                for c in calls
            )
            marks = any(
                isinstance(c.func, ast.Attribute)
                and c.func.attr == "create"
                and any(k.arg == "elicited" for k in c.keywords)
                for c in calls
            )
            if prints and not marks:
                offenders.append(f"{path.name}:{fn.name}")
    assert offenders == [], "create the link with elicited=declares_url(context): " + ", ".join(offenders)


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
    answer = {CONFIRM: {"action": "accept", "content": {"name": PROJECT_NAMES[0]}}}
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


# --- P20.02: human-page links on a loopback install ---------------------------------------------------------

LOOPBACK = "http://127.0.0.1:8790"
MCP_SOURCES = Path(__file__).resolve().parents[2] / "mia" / "mcp"


def _compact_call(client: TestClient, token: str) -> dict[str, Any]:
    params = {
        "name": "lake_compact",
        "arguments": {"drop_invisible_versions": True},
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
            "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"url": {}}},
        },
    }
    reply = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": "lake_compact",
        },
    )
    assert reply.status_code == 200, reply.text
    result: dict[str, Any] = reply.json()["result"]
    return result


def test_confirm_link_on_a_loopback_install() -> None:
    app = create_app()
    with TestClient(app, base_url=LOOPBACK) as client:
        engine = app.state.state_engine
        assert (
            client.post(
                "/api/auth/setup", json={"password": "a loopback test password", "code": setup_code(client)}
            ).status_code
            == 201
        )
        client.cookies.clear()
        token = TokenStore(engine).create("ops agent", scopes=["admin"]).token
        assert page_origin(engine) == local_origin() == LOOPBACK

        asked = _compact_call(client, token)
        assert asked.get("resultType") == "input_required", asked
        [request] = asked["inputRequests"].values()
        url = request["params"]["url"]
        assert re.fullmatch(r"http://127\.0\.0\.1:8790/confirm/[A-Za-z0-9_-]+", url), url
        assert len(url.encode()) < MAX_LINK_BYTES
        assert "on the MIA host" in request["params"]["message"]
        assert "ssh -L 8790:127.0.0.1:8790" in request["params"]["message"]

        # a public URL set later wins; one stored with a trailing slash gives no double slash
        set_setting(engine, PUBLIC_URL_KEY, ORIGIN + "/")
        assert page_origin(engine) == ORIGIN
        set_public_url(engine, ORIGIN)  # the link follows the setting, whatever host the agent called
        asked = _compact_call(client, token)
        [request] = asked["inputRequests"].values()
        assert request["params"]["url"].startswith(f"{ORIGIN}/confirm/")
        assert "//confirm" not in request["params"]["url"]
        assert "on the MIA host" not in request["params"]["message"]


def test_page_links_use_page_origin() -> None:
    """No human-page link is built from ``public_url(`` outside ``page_origin`` (P20.02)."""
    offenders: list[str] = []
    for path in sorted(MCP_SOURCES.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        allowed: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "page_origin":
                allowed |= {id(n) for n in ast.walk(node)}
        for node in ast.walk(tree):
            if id(node) in allowed:
                continue
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "public_url"
            ):
                offenders.append(f"{path.name}:{node.lineno}")
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "local_origin"
                and path.name != "tokens.py"
            ):
                offenders.append(f"{path.name}:{node.lineno} (local_origin outside page_origin)")
    assert offenders == [], "build human-page links with page_origin(engine): " + ", ".join(offenders)
