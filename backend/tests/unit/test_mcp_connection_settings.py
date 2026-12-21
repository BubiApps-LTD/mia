# SPDX-License-Identifier: AGPL-3.0-only

"""P17.05: ``connection_update`` and ``stream_set`` change a connection's settings like its panel page.

Both run ``mia.manage.connections`` (the code of ``PATCH /api/connections/{id}`` and ``PATCH
/api/connections/{id}/streams/{stream}``), so the same calls leave the same state as the panel's PATCHes, an
``every`` below the stream's freshness floor (ADR-0038) is refused with the panel's text, and a connection of
project B is "not found" for project A (U-09). The tools need the ``configure`` scope and are idempotent.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine

from mia.app import create_app
from mia.mcp.reader import Caller
from mia.mcp.tools import FORBIDDEN_WORDS, TOOL_SCOPES, forbidden_tool_names
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import SqliteRecordStore
from mia.state.connections import ConnectionStreamStore, credential_record_id
from mia.state.projects import ProjectStore
from mia.vault import Secret, Vault
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
FAKE_KEY = "sk_fake_settings_key_7c21e9"  # a fake credential value that must never be served
PROJECT_A = "prj-a"
PROJECT_B = "prj-b"
RC_MCP = "rc-mcp"  # project A, changed over MCP
RC_PANEL = "rc-panel"  # project A, changed with the panel's PATCHes
RC_B = "rc-b"  # project B
STREAM = "customers"  # RevenueCat, freshness floor 1 day
CONFIGURE_A = Caller("tok-a", ("configure",), (PROJECT_A,))
CONFIGURE_ALL = Caller("tok-all", ("configure",), None)
READ_ONLY = Caller("tok-read", ("read",), None)
TOOLS = ("connection_update", "stream_set")


async def _call(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await client.app.state.mcp_server.call_tool(tool, args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


async def _data(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await _call(client, caller, tool, args)
    assert not result.is_error, result.content
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    listed = next(t for t in await server.list_tools() if t.name == tool)
    data = dict(result.structured_content)
    Draft202012Validator(listed.model_dump(mode="json", by_alias=True)["outputSchema"]).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]  # U-03 first, S-08 marked
    assert FAKE_KEY not in json.dumps(result.model_dump(mode="json"))  # U-08
    return data


def _patch(client: TestClient, path: str, body: dict[str, Any]) -> Any:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return client.patch(f"/api/connections/{path}", json=body, headers={CSRF_HEADER: csrf_token(token)})


def _state(engine: Engine, connection: str) -> tuple[Any, ...]:
    store = ConnectionStreamStore(engine)
    return (store.sync_every(connection), store.history(connection), store.settings(connection))


def _streams(detail: dict[str, Any]) -> list[tuple[Any, ...]]:
    keys = ("name", "enabled", "every", "effective_every", "interval_reason")
    return [tuple(s.get(k) for k in keys) for s in detail["streams"]]


@pytest.fixture
def site(tmp_path: Path, data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id=PROJECT_A)
        store.create_project("Bravo", project_id=PROJECT_B)
        vault = Vault(client.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]
        for cid, owner in ((RC_MCP, PROJECT_A), (RC_PANEL, PROJECT_A), (RC_B, PROJECT_B)):
            store.add_connection(
                cid,
                source="revenuecat",
                level="project",
                display_name=f"RevenueCat {cid}",
                owner_project_id=owner,
                credential=vault.sealed(credential_record_id(cid), Secret(json.dumps({"api_key": FAKE_KEY}))),
            )
        yield client


async def test_connection_and_stream_settings_match_the_panel(site: TestClient) -> None:
    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    listed = {t.name: t for t in await server.list_tools()}
    assert forbidden_tool_names(list(TOOLS)) == []
    for name in TOOLS:
        tool = listed[name]
        assert not {w.strip(".,:;()").lower() for w in (tool.description or "").split()} & FORBIDDEN_WORDS
        assert TOOL_SCOPES[name] == "configure"
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is False
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert "project" in tool.input_schema["required"]  # U-09
        assert not {"api_key", "credential", "token", "values"} & set(tool.input_schema["properties"])

    # the same changes through the panel's PATCHes and through the tools leave the same state
    steps: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = [
        ("", {"sync_every": "6h"}, "connection_update", {"sync_every": "6h"}),
        ("", {"history_paused": True}, "connection_update", {"history_paused": True}),
        ("", {"history_depth_days": 30}, "connection_update", {"history_depth_days": 30}),
        (f"/streams/{STREAM}", {"enabled": False}, "stream_set", {"stream": STREAM, "enabled": False}),
        (f"/streams/{STREAM}", {"every": "2d"}, "stream_set", {"stream": STREAM, "every": "2d"}),
        ("/streams/charts", {"every": "12h"}, "stream_set", {"stream": "charts", "every": "12h"}),
    ]
    for suffix, body, tool, args in steps:
        response = _patch(site, f"{RC_PANEL}{suffix}", body)
        assert response.status_code == 200, response.text
        data = await _data(site, CONFIGURE_A, tool, {"project": PROJECT_A, "connection": RC_MCP, **args})
        assert _state(engine, RC_MCP) == _state(engine, RC_PANEL), (tool, args)
        assert data["connection"]["connection_id"] == RC_MCP
        assert _streams(data) == _streams(response.json()), (tool, args)
        assert data["connection"]["streams_on"] == response.json()["connection"]["streams_on"]
    store = ConnectionStreamStore(engine)
    assert store.history(RC_MCP).paused is True
    assert store.history(RC_MCP).depth_days == 30
    assert store.settings(RC_MCP)[STREAM].enabled is False

    # idempotent: the same call again changes nothing
    before = _state(engine, RC_MCP)
    await _data(
        site,
        CONFIGURE_A,
        "stream_set",
        {"project": PROJECT_A, "connection": RC_MCP, "stream": STREAM, "every": "2d"},
    )
    assert _state(engine, RC_MCP) == before

    # 'default' is the panel's null: back to the 3-hour default and to "Sync every"
    assert _patch(site, RC_PANEL, {"sync_every": None, "history_depth_days": None}).status_code == 200
    assert _patch(site, f"{RC_PANEL}/streams/charts", {"every": None}).status_code == 200
    await _data(
        site,
        CONFIGURE_A,
        "connection_update",
        {"project": PROJECT_A, "connection": RC_MCP, "sync_every": "default", "history_depth_days": 0},
    )
    await _data(
        site,
        CONFIGURE_A,
        "stream_set",
        {"project": PROJECT_A, "connection": RC_MCP, "stream": "charts", "every": "default"},
    )
    assert _state(engine, RC_MCP) == _state(engine, RC_PANEL)

    # an every below the floor, or a bad sync_every, is refused with the panel's own text and changes nothing
    refusals: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = [
        (f"/streams/{STREAM}", {"every": "2h"}, "stream_set", {"stream": STREAM, "every": "2h"}),
        ("", {"sync_every": "48h"}, "connection_update", {"sync_every": "48h"}),
        ("", {"sync_every": "soon"}, "connection_update", {"sync_every": "soon"}),
        ("/streams/nope", {"enabled": True}, "stream_set", {"stream": "nope", "enabled": True}),
    ]
    for suffix, body, tool, args in refusals:
        before = _state(engine, RC_MCP)
        response = _patch(site, f"{RC_PANEL}{suffix}", body)
        assert response.status_code in (404, 422), response.text
        panel_text = response.json()["detail"].replace(RC_PANEL, RC_MCP)
        with pytest.raises(ToolError) as refused_call:
            await _call(site, CONFIGURE_A, tool, {"project": PROJECT_A, "connection": RC_MCP, **args})
        assert str(refused_call.value).endswith(f": {panel_text}"), (tool, args, str(refused_call.value))
        assert _state(engine, RC_MCP) == before
    assert (
        "freshness floor (1d)"
        in _patch(site, f"{RC_PANEL}/streams/{STREAM}", {"every": "2h"}).json()["detail"]
    )

    # U-09: project B's connection is "not found" for project A, with any token; scope is checked
    before_b = _state(engine, RC_B)
    refused: list[tuple[Caller, str, dict[str, Any], str]] = [
        (
            CONFIGURE_A,
            "connection_update",
            {"project": PROJECT_A, "connection": RC_B, "sync_every": "6h"},
            "not found",
        ),
        (
            CONFIGURE_ALL,
            "stream_set",
            {"project": PROJECT_A, "connection": RC_B, "stream": STREAM, "enabled": False},
            "not found",
        ),
        (
            CONFIGURE_A,
            "stream_set",
            {"project": PROJECT_B, "connection": RC_B, "stream": STREAM, "enabled": False},
            "may not use that project",
        ),
        (
            CONFIGURE_A,
            "connection_update",
            {"project": "portfolio", "connection": RC_MCP, "sync_every": "6h"},
            "portfolio",
        ),
        (
            READ_ONLY,
            "connection_update",
            {"project": PROJECT_A, "connection": RC_MCP, "sync_every": "6h"},
            "no configure scope",
        ),
        (CONFIGURE_A, "connection_update", {"project": PROJECT_A, "connection": RC_MCP}, "nothing to change"),
    ]
    for caller, tool, args, reason in refused:
        with pytest.raises(ToolError, match=reason):
            await _call(site, caller, tool, args)
    assert _state(engine, RC_B) == before_b


async def test_a_project_token_cannot_change_a_connection_another_project_shares(site: TestClient) -> None:
    """P17 review r1: the settings and the write key of an account connection serve every project bound to
    it, so a token restricted to project A may not change them while project B uses it too (U-09)."""
    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]
    store = ProjectStore(engine)
    store.add_connection("af-shared", source="appsflyer", level="account", display_name="AppsFlyer")
    store.bind(PROJECT_A, "af-shared", "mmp_app", "id1500000001")
    store.bind(PROJECT_B, "af-shared", "mmp_app", "id1500000002")
    before = _state(engine, "af-shared")
    calls: list[tuple[str, dict[str, Any]]] = [
        ("connection_update", {"history_paused": True}),
        ("connection_update", {"sync_every": "6h"}),
        ("stream_set", {"stream": "installs", "enabled": False}),
        ("connection_writes_disable", {}),
    ]
    for tool, args in calls:
        with pytest.raises(ToolError) as refused:
            await _call(site, CONFIGURE_A, tool, {"project": PROJECT_A, "connection": "af-shared", **args})
        assert "1 other project" in str(refused.value), tool
        assert "Bravo" not in str(refused.value)  # U-09: the other project is counted, never named
    assert _state(engine, "af-shared") == before
    # an all-projects token changes it, as the panel does
    await _data(site, CONFIGURE_ALL, "connection_update", {"project": PROJECT_A, "connection": "af-shared",
                                                           "sync_every": "6h"})  # fmt: skip
    assert _state(engine, "af-shared") != before
