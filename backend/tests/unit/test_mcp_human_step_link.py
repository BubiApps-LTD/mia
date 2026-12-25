# SPDX-License-Identifier: AGPL-3.0-only

"""P17.01: ``human_step_link`` hands the human the exact panel page of a human-only step and does nothing.

Each step returns a URL on the configured origin (the public URL, else loopback) with the documented panel
path; no state, setting or audit row other than ``mcp_calls`` changes. An unknown step, a missing project or
connection, and a project-B page asked with a project-A token are tool errors. A client that declares URL
elicitation is asked with one URL request, and its retry gets the result.
"""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ClientCapabilities, ElicitationCapability, InputRequiredResult, UrlElicitationCapability
from sqlalchemy import Engine, func, select

from mia.app import create_app
from mia.mcp.human_tools import HumanStepService
from mia.mcp.reader import Caller
from mia.mcp.tools import FORBIDDEN_WORDS, TOOL_SCOPES, forbidden_tool_names
from mia.state.projects import ProjectStore
from mia.state.schema import human_links, mcp_calls, mcp_tokens, metadata
from mia.state.settings import set_public_url

ORIGIN = "https://mia.example.test"
PROJECT_A = "prj-a"
PROJECT_B = "prj-b"
CONN_A = "conn-a"
CONN_B = "conn-b"
ALL = Caller("tok-all", ("read",), None)
ONLY_A = Caller("tok-a", ("read",), (PROJECT_A,))
NO_SCOPE = Caller("tok-none", (), None)

# the documented panel path of every step (docs/mcp/tools.md, human_step_link as built)
EXPECTED: dict[str, tuple[dict[str, str], str]] = {
    "security": ({}, "/settings/security"),
    "key_backup": ({}, "/settings/security"),
    "guardrails": ({}, "/actions/guardrails"),
    "repos": ({}, "/settings/repos"),
    "oauth": ({}, "/agents"),
    "propose_access": ({}, "/agents?section=connect&permissions=propose"),
    "actions": ({}, "/actions"),
    "settings": ({}, "/settings/general"),
    "backups": ({}, "/settings/backups"),
    "project_settings": ({"project": PROJECT_A}, f"/projects/{PROJECT_A}/settings"),
    "connection": ({"project": PROJECT_A, "connection": CONN_A}, f"/connections/{CONN_A}"),
}


async def _call(client: TestClient, caller: Caller, args: dict[str, Any]) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await client.app.state.mcp_server.call_tool("human_step_link", args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


async def _data(client: TestClient, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    result = await _call(client, caller, args)
    assert not result.is_error, result.content
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    tool = next(t for t in await server.list_tools() if t.name == "human_step_link")
    data = dict(result.structured_content)
    Draft202012Validator(tool.model_dump(mode="json", by_alias=True)["outputSchema"]).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]  # U-03 first, S-08 marked
    return data


def _state(engine: Engine) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of every state table except the MCP audit log."""
    with engine.connect() as conn:
        return {
            name: sorted((tuple(r) for r in conn.execute(select(table))), key=repr)
            for name, table in metadata.tables.items()
            if name != mcp_calls.name
        }


@pytest.fixture
def site(tmp_path: Path, data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")) as client:
        store = ProjectStore(client.app.state.state_engine)  # type: ignore[attr-defined]
        store.create_project("Alpha", project_id=PROJECT_A)
        store.create_project("Bravo", project_id=PROJECT_B)
        for cid, owner in ((CONN_A, PROJECT_A), (CONN_B, PROJECT_B)):
            store.add_connection(
                cid, source="revenuecat", level="project", display_name=cid, owner_project_id=owner
            )
        yield client


async def test_human_step_link_only_points_at_the_panel(site: TestClient) -> None:
    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]
    assert forbidden_tool_names(["human_step_link"]) == []
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    tool = next(t for t in await server.list_tools() if t.name == "human_step_link")
    assert not {w.strip(".,:;()").lower() for w in (tool.description or "").split()} & FORBIDDEN_WORDS
    assert TOOL_SCOPES["human_step_link"] == "read"

    # without a public URL: the loopback address of the panel
    before = _state(engine)
    calls_before = _calls(engine)
    loopback = await _data(site, ALL, {"step": "security"})
    assert loopback["url"] == "http://127.0.0.1:8790/settings/security"
    assert loopback["performed"] is False
    # P24.38: the page is named by its Settings tab, "Password & sign-in"
    assert "Settings > Password & sign-in" in loopback["page"]
    assert "Security" not in loopback["page"]

    set_public_url(engine, ORIGIN)
    before = _state(engine)
    for step, (extra, path) in EXPECTED.items():
        data = await _data(site, ALL, {"step": step, **extra})
        assert data["url"] == f"{ORIGIN}{path}", step
        assert data["panel_page"] == path, step
        assert data["step"] == step
        assert data["performed"] is False
    # a project-A token gets its own project's pages and the installation pages
    own = await _data(site, ONLY_A, {"step": "project_settings", "project": PROJECT_A})
    assert own["url"] == f"{ORIGIN}/projects/{PROJECT_A}/settings"
    assert (await _data(site, ONLY_A, {"step": "guardrails"}))["url"] == f"{ORIGIN}/actions/guardrails"

    refused: list[tuple[Caller, dict[str, Any], str]] = [
        (ALL, {"step": "delete_everything"}, ""),
        (ALL, {"step": "project_settings"}, "needs project"),
        (ALL, {"step": "connection"}, "needs connection"),
        (ALL, {"step": "project_settings", "project": "prj-missing"}, "unknown project"),
        (ALL, {"step": "project_settings", "project": "portfolio"}, "not 'portfolio'"),
        (ALL, {"step": "connection", "project": PROJECT_A, "connection": CONN_B}, "not found"),
        (ONLY_A, {"step": "project_settings", "project": PROJECT_B}, "unknown project"),
        (ONLY_A, {"step": "connection", "project": PROJECT_B, "connection": CONN_B}, "unknown project"),
        (ONLY_A, {"step": "connection", "connection": CONN_A}, "not found"),
        (NO_SCOPE, {"step": "security"}, "no read scope"),
    ]
    for caller, args, reason in refused:
        with pytest.raises(ToolError, match=reason):
            await _call(site, caller, args)

    # nothing changed but the audit log, which has one row per call
    assert _state(engine) == before
    assert _calls(engine) == calls_before + 1 + len(EXPECTED) + 2 + len(refused)


def _calls(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(mcp_calls)).scalar_one())


def test_a_client_with_url_elicitation_is_asked_with_the_panel_page(site: TestClient) -> None:
    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]
    set_public_url(engine, ORIGIN)
    service = HumanStepService(lambda: engine)
    url_mode = ClientCapabilities(elicitation=ElicitationCapability(url=UrlElicitationCapability()))
    context = SimpleNamespace(protocol_version="2026-07-28", client_capabilities=url_mode, request_state=None)
    asked = service.link(ALL, "oauth", None, None, context)  # type: ignore[arg-type]
    assert isinstance(asked, InputRequiredResult)
    request = (asked.input_requests or {})["panel_page"]
    assert request.params.mode == "url"  # type: ignore[union-attr]
    assert request.params.url == f"{ORIGIN}/agents"  # type: ignore[union-attr]
    retry = SimpleNamespace(**{**vars(context), "request_state": asked.request_state})
    done = service.link(ALL, "oauth", None, None, retry)  # type: ignore[arg-type]
    assert not isinstance(done, InputRequiredResult)
    assert done.url == f"{ORIGIN}/agents"
    # a 2025-era call gets the URL as text at once
    old = SimpleNamespace(protocol_version="2025-11-25", client_capabilities=url_mode, request_state=None)
    plain = service.link(ALL, "oauth", None, None, old)  # type: ignore[arg-type]
    assert not isinstance(plain, InputRequiredResult)


def _rows(engine: Engine, table: Any) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(table)).scalar_one())


async def test_propose_access_opens_the_token_form_with_propose_preselected(site: TestClient) -> None:
    """P24.79: an agent refused for lacking propose hands the human the Agents & access token form with
    Suggest ad changes preselected; the tool mints, widens and links nothing (U-02)."""
    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]
    tokens, links = _rows(engine, mcp_tokens), _rows(engine, human_links)
    data = await _data(site, ALL, {"step": "propose_access"})
    assert data["url"] == "http://127.0.0.1:8790/agents?section=connect&permissions=propose"
    assert data["panel_page"] == "/agents?section=connect&permissions=propose"
    assert "Suggest ad changes" in data["page"]
    assert "agent-header never gets this permission" in data["page"]
    assert data["performed"] is False
    assert (_rows(engine, mcp_tokens), _rows(engine, human_links)) == (tokens, links)
    set_public_url(engine, ORIGIN)
    public = await _data(site, ALL, {"step": "propose_access"})
    assert public["url"] == f"{ORIGIN}/agents?section=connect&permissions=propose"
    assert (_rows(engine, mcp_tokens), _rows(engine, human_links)) == (tokens, links)
