# SPDX-License-Identifier: AGPL-3.0-only

"""P25.22 (ADR-0065): a token's ``tools/list`` holds exactly the tools its scopes can call.

``Caller.may_call`` decides the list and ``Caller.admits`` (behind ``Caller.require`` and the step-up check)
decides the call, so the two cannot drift. The setup principal lists ``BOOTSTRAP_TOOLS`` plus the demo reads
while the install holds only demo data. A call to a tool the token is not listed still answers the scope
refusal that names the missing scope, never "unknown tool". ``docs/mcp/tool-schemas.md`` measures the list
per preset from the same check (``mia dev mcp-docs --write``), and ``mcp:parity`` keeps it equal.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import Tool

from mia import cli
from mia.app import create_app
from mia.mcp import docgen
from mia.mcp.reader import Caller, ReadError
from mia.mcp.tokens import (
    BOOTSTRAP_DEMO_READS,
    BOOTSTRAP_TOOLS,
    SCOPES,
    MiaAccessToken,
    SetupTokenStore,
    StateTokenVerifier,
    TokenStore,
    preset_scopes,
)
from mia.mcp.tools import TOOL_SCOPES
from mia.state import open_state, state_path
from mia.state.settings import set_public_url

ANALYST = preset_scopes("analyst")
SETUP = preset_scopes("setup")


@pytest.fixture(scope="module")
def registry() -> list[Tool]:
    return docgen.list_tools()


def _names(tools: list[Tool]) -> set[str]:
    return {t.name for t in tools}


def _listed(registry: list[Tool], caller: Caller, *, demo_open: bool = False) -> set[str]:
    return {t.name for t in registry if caller.may_call(t.name, demo_open=demo_open)}


def _admitted(caller: Caller, tool: str) -> bool:
    try:
        caller.require(TOOL_SCOPES[tool], tool=tool)
    except ReadError:
        return False
    return True


# --- over the registry -------------------------------------------------------------------------------------


def test_a_read_token_lists_only_what_it_can_call(registry: list[Tool]) -> None:
    caller = Caller("t", ("read",), None)
    listed = _listed(registry, caller)
    assert listed, "a read token lists the read tools"
    assert len(listed) < len(registry)  # red before P25.22: every token listed all 98
    assert {TOOL_SCOPES[n] for n in listed} == {"read"}
    for tool in registry:
        assert (tool.name in listed) == _admitted(caller, tool.name), tool.name
    assert {"sql_query", "catalog_list", "memory_read", "projects_list"} <= listed
    assert not {"sync_request", "memory_write", "actions_propose", "tokens_list"} & listed


def test_the_analyst_preset_lists_memory_and_sync_but_nothing_wider(registry: list[Tool]) -> None:
    caller = Caller("t", ANALYST, None)
    listed = _listed(registry, caller)
    assert {
        "memory_write",
        "memory_edit",
        "sync_request",
        "connection_test",
        "stream_history_retry",
    } <= listed
    assert {TOOL_SCOPES[n] for n in listed} == {"read", "sync", "memory"}
    for tool in registry:
        assert (tool.name in listed) == _admitted(caller, tool.name), tool.name
    assert not [n for n in listed if TOOL_SCOPES[n] in ("configure", "propose", "secrets", "admin")]


def test_every_scope_lists_the_whole_registry(registry: list[Tool]) -> None:
    assert _listed(registry, Caller("t", SCOPES, None)) == _names(registry)
    # propose implies sync (SCOPE_IMPLIED_BY): a propose token lists the sync tools it may call
    proposer = _listed(registry, Caller("t", ("read", "propose"), None))
    assert {"sync_request", "actions_propose"} <= proposer


def test_an_unknown_scope_string_lists_as_if_absent(registry: list[Tool]) -> None:
    plain = _listed(registry, Caller("t", ("read",), None))
    assert _listed(registry, Caller("t", ("read", "approve", "everything"), None)) == plain
    assert _listed(registry, Caller("t", ("bogus",), None)) == set()


def test_a_project_restriction_does_not_change_the_list(registry: list[Tool]) -> None:
    # U-09 is checked when a tool is called, never by hiding tools
    assert _listed(registry, Caller("t", ("read",), ("p1",))) == _listed(
        registry, Caller("t", ("read",), None)
    )


def test_a_tool_without_a_scope_is_never_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(TOOL_SCOPES, "sql_query")
    assert not Caller("t", SCOPES, None).may_call("sql_query")


def test_the_setup_principal_lists_the_bootstrap_set_and_the_demo_reads_only_while_demo(
    registry: list[Tool],
) -> None:
    setup = Caller("setup", (), None, bootstrap=True)
    assert _listed(registry, setup) == BOOTSTRAP_TOOLS & _names(registry)
    assert _listed(registry, setup, demo_open=True) == (BOOTSTRAP_TOOLS | BOOTSTRAP_DEMO_READS) & _names(
        registry
    )
    for tool in _listed(registry, setup):
        assert _admitted(setup, tool), tool


# --- the generator: the per-preset table -------------------------------------------------------------------


def test_the_preset_table_follows_the_registry(registry: list[Tool]) -> None:
    committed = docgen.TOOL_SCHEMAS_DOC.read_text(encoding="utf-8")
    rows = docgen.preset_rows(committed)
    assert set(rows) == {p for p, _ in docgen.PRESETS}
    for preset, scopes in docgen.PRESETS:
        listed = docgen.preset_tools(registry, scopes)
        assert rows[preset]["tools"] == len(listed), preset
        assert rows[preset]["full"] == docgen.tools_list_bytes(listed), preset
        assert rows[preset]["model"] == docgen.model_bytes(listed), preset
        assert rows[preset]["model_tokens"] == -(-rows[preset]["model"] // 3), preset
    assert rows["every scope"]["tools"] == len(registry)
    # a stub read tool changes every row, so the committed page is stale until written again
    stub = Tool(name="zz_stub_tool", description="test only", input_schema={"type": "object"})
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(TOOL_SCOPES, stub.name, "read")
        grown = docgen.render([*registry, stub], docgen.measured_on(committed))
        assert docgen.preset_rows(grown)["read"]["tools"] == rows["read"]["tools"] + 1
        assert grown != committed


# --- over HTTP: the live list per token --------------------------------------------------------------------

_META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def _post(
    client: TestClient, token: str, method: str, params: dict[str, Any], *, name: str | None = None
) -> Any:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": method,
    }
    if name is not None:
        headers["Mcp-Name"] = name
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": _META}}
    return client.post("/mcp", json=body, headers=headers)


def _live_list(client: TestClient, token: str) -> set[str]:
    reply = _post(client, token, "tools/list", {})
    assert reply.status_code == 200, reply.text
    return {t["name"] for t in reply.json()["result"]["tools"]}


@pytest.fixture
def client(data_dir: Path) -> Iterator[TestClient]:
    assert cli.main(["init"]) == 0
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as test_client:
        yield test_client


def _token(client: TestClient, scopes: tuple[str, ...]) -> str:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    return TokenStore(engine).create(f"t-{'-'.join(scopes)}", scopes=scopes).token


def test_the_served_list_follows_each_token(client: TestClient, registry: list[Tool]) -> None:
    for scopes in (("read",), ANALYST, SETUP, SCOPES):
        expected = {t.name for t in docgen.preset_tools(registry, scopes)}
        assert _live_list(client, _token(client, scopes)) == expected, scopes
    assert _live_list(client, _token(client, SCOPES)) == _names(registry)


def test_an_unlisted_tool_answers_the_scope_refusal_never_unknown_tool(client: TestClient) -> None:
    token = _token(client, ("read",))
    assert "sync_request" not in _live_list(client, token)
    # 2026-07-28 with Mcp-Name: the step-up 403 names the scope
    stepped = _post(
        client, token, "tools/call", {"name": "sync_request", "arguments": {}}, name="sync_request"
    )
    assert stepped.status_code == 403, stepped.text
    assert 'scope="sync"' in stepped.headers["www-authenticate"]
    assert "unknown tool" not in stepped.text.lower()
    # without Mcp-Name (2025 era) the tool's own check answers with the same text as a tool error
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    access = anyio.run(StateTokenVerifier(lambda: engine).verify_token, token)
    assert isinstance(access, MiaAccessToken)
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    for tool, scope in (("sync_request", "sync"), ("memory_write", "memory"), ("tokens_list", "admin")):
        text = anyio.run(_call_text, server, access, tool)
        assert f"this token has no {scope} scope" in text, (tool, text)
        assert "unknown tool" not in text.lower(), (tool, text)


def test_the_propose_refusal_starts_at_the_page_origin_like_every_human_page(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P20.02: the step-up 403 and the tool error of a token without propose link the human pages on
    ``page_origin``, the public URL in Settings, else the loopback address, not on the request allowlist."""
    monkeypatch.delenv("MIA_LOCAL_URL", raising=False)
    token = _token(client, ("read",))
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    access = anyio.run(StateTokenVerifier(lambda: engine).verify_token, token)
    assert isinstance(access, MiaAccessToken)
    for public in (None, "https://mia.example.test"):
        set_public_url(engine, public)
        origin = public or "http://127.0.0.1:8790"
        call = {"name": "actions_propose", "arguments": {}}
        stepped = _post(client, token, "tools/call", call, name="actions_propose")
        assert stepped.status_code == 403, stepped.text
        for text in (
            stepped.json()["error"]["message"],
            anyio.run(_call_text, server, access, "actions_propose"),
        ):
            assert f"{origin}/agents?section=connect&permissions=propose" in text, text
            assert f"{origin}/actions/guardrails" in text, text


async def _call_text(server: Any, access: MiaAccessToken, tool: str) -> str:
    marker = auth_context_var.set(AuthenticatedUser(access))
    try:
        result = await server.call_tool(tool, {"project": "p1"})
    except ToolError as exc:
        return str(exc)
    finally:
        auth_context_var.reset(marker)
    return " ".join(getattr(c, "text", "") for c in result.content)


def _setup_token(client: TestClient) -> str:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    return SetupTokenStore(engine).issue().token


def test_the_setup_principal_on_a_fresh_install_lists_the_bootstrap_set(client: TestClient) -> None:
    assert _live_list(client, _setup_token(client)) == set(BOOTSTRAP_TOOLS)


def test_the_setup_principal_lists_the_demo_reads_until_real_data_exists(data_dir: Path) -> None:
    from mia.state.projects import ProjectStore
    from mia.state.records import SqliteRecordStore, credential_record_id
    from mia.vault import MasterKey, Vault
    from tests.unit.test_setup_bootstrap import _demo_install

    token = _demo_install(data_dir, status="done", publish=False)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        assert _live_list(client, token) == BOOTSTRAP_TOOLS | BOOTSTRAP_DEMO_READS
        ProjectStore(engine).add_connection(
            "conn-own-rc", source="revenuecat", level="account", display_name="Own"
        )
        Vault(MasterKey.generate(), SqliteRecordStore(engine)).put(
            credential_record_id("conn-own-rc"), '{"api_key": "fake"}'
        )
        assert _live_list(client, token) == set(BOOTSTRAP_TOOLS)


def test_no_token_in_context_lists_nothing(data_dir: Path) -> None:
    assert cli.main(["init"]) == 0
    engine = open_state(state_path(data_dir))
    try:
        issued = TokenStore(engine).create("v", scopes=("read",)).token
        access = anyio.run(StateTokenVerifier(lambda: engine).verify_token, issued)
    finally:
        engine.dispose()
    assert isinstance(access, MiaAccessToken)
    server = create_app(data_dir=data_dir).state.mcp_server
    assert anyio.run(server.tools_for, None) == []
    assert {t.name for t in anyio.run(server.tools_for, access)} == {
        n for n, s in TOOL_SCOPES.items() if s == "read"
    }
