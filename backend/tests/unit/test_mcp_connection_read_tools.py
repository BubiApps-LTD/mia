# SPDX-License-Identifier: AGPL-3.0-only

"""P17.03: ``connections_list`` and ``connection_get`` serve the panel's Connections page over MCP.

Both run ``mia.manage.connection_view``, the code of ``GET /api/connections`` and
``GET /api/connections/{id}``, so the IDs, statuses and stream counts match the panel. A GitHub connection
appears with its expiry. No credential value appears anywhere in a result (U-08), a project-A token never
sees a project-B connection (U-09), and ``portfolio`` needs an all-projects token.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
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
from mia.mcp.budget import DEFAULT_BUDGET
from mia.mcp.reader import Caller
from mia.mcp.tools import FORBIDDEN_WORDS, TOOL_SCOPES, forbidden_tool_names
from mia.state import SqliteRecordStore
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.vault import Secret, Vault
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
FAKE_KEY = "sk_fake_connection_key_41d07a"  # a fake credential value that must never be served
FAKE_PAT = "github_pat_fake_9f2c41e0"  # a fake token that must never be served
PROJECT_A = "prj-a"
PROJECT_B = "prj-b"
RC_A = "rc-a"  # project-level, owned by A
RC_B = "rc-b"  # project-level, owned by B
ADS_SHARED = "ads-shared"  # account-level, bound to A and to B
ADS_FREE = "ads-free"  # account-level, bound to no project
GH = "github-a"  # account-level GitHub connection with a repo of A
GH_EXPIRES = datetime(2027, 3, 1, tzinfo=UTC)
ALL = Caller("tok-all", ("read",), None)
ONLY_A = Caller("tok-a", ("read",), (PROJECT_A,))
NO_SCOPE = Caller("tok-none", (), None)
TOOLS = ("connections_list", "connection_get")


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
    served = json.dumps(result.model_dump(mode="json"))  # the text form too
    assert FAKE_KEY not in served  # U-08
    assert FAKE_PAT not in served
    text = "".join(c.text for c in result.content).encode()
    structured = json.dumps(result.structured_content, separators=(",", ":")).encode()
    assert max(len(text), len(structured)) <= DEFAULT_BUDGET * 3  # ~8k tokens, one per three bytes
    return data


def _ids(data: dict[str, Any]) -> list[str]:
    return [c["connection_id"] for c in data["connections"]]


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
        for cid, owner in ((RC_A, PROJECT_A), (RC_B, PROJECT_B)):
            store.add_connection(
                cid,
                source="revenuecat",
                level="project",
                display_name=f"RevenueCat {cid}",
                owner_project_id=owner,
                credential=vault.sealed(credential_record_id(cid), Secret(json.dumps({"api_key": FAKE_KEY}))),
            )
        for cid in (ADS_SHARED, ADS_FREE):
            store.add_connection(cid, source="apple_ads", level="account", display_name=f"Apple Ads {cid}")
        store.bind(PROJECT_A, ADS_SHARED, "campaign", "c-alpha")
        store.bind(PROJECT_B, ADS_SHARED, "campaign", "c-bravo-secret")
        store.add_connection(
            GH,
            source="github",
            level="account",
            display_name="GitHub (alpha)",
            status="active",
            expires_at=GH_EXPIRES,
            credential=vault.sealed(credential_record_id(GH), Secret(json.dumps({"token": FAKE_PAT}))),
        )
        store.bind_repo(PROJECT_A, GH, "alpha/app", default_branch="main", role="app")
        yield client


async def test_connections_over_mcp_match_the_panel_without_secrets(site: TestClient) -> None:
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    listed = {t.name: t for t in await server.list_tools()}
    assert forbidden_tool_names(list(TOOLS)) == []
    for name in TOOLS:
        tool = listed[name]
        assert not {w.strip(".,:;()").lower() for w in (tool.description or "").split()} & FORBIDDEN_WORDS
        assert TOOL_SCOPES[name] == "read"
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert "project" in tool.input_schema["required"]  # U-09

    # portfolio with an all-projects token: the panel's list, same IDs, order, statuses and stream counts
    panel = site.get("/api/connections").json()
    assert FAKE_KEY not in json.dumps(panel)
    data = await _data(site, ALL, "connections_list", {"project": "portfolio"})
    assert _ids(data) == [c["connection_id"] for c in panel]
    assert set(_ids(data)) == {RC_A, RC_B, ADS_SHARED, ADS_FREE, GH}
    keys = ("source", "status", "level", "credential_set", "streams_on", "streams_total", "writes_enabled")
    for ours, theirs in zip(data["connections"], panel, strict=True):
        for key in keys:
            assert ours[key] == theirs[key], (ours["connection_id"], key)
        assert ours["sync"]["feeds_total"] == theirs["sync"]["feeds_total"]
        assert ours["warehouse"]["error"] is None  # the publish error text stays in the panel (U-09)
    by_id = {c["connection_id"]: c for c in data["connections"]}
    assert by_id[GH]["expires_at"] == "2027-03-01T00:00:00Z"  # the GitHub list's expiry
    assert by_id[GH]["credential_set"] is True
    assert by_id[RC_A]["credential_set"] is True
    assert "connections[].display_name" in data["untrusted"]["fields"]

    # source narrows the list: GitHub connections, as GET /api/github/connections
    github = site.get("/api/github/connections").json()
    gh = await _data(site, ALL, "connections_list", {"project": "portfolio", "source": "github"})
    assert _ids(gh) == [c["connection_id"] for c in github] == [GH]
    assert gh["connections"][0]["expires_at"] == github[0]["expires_at"]

    # one project: only its connections (owned, bound or with its repo), never another project's
    a = await _data(site, ALL, "connections_list", {"project": PROJECT_A})
    assert set(_ids(a)) == {RC_A, ADS_SHARED, GH}
    only_a = await _data(site, ONLY_A, "connections_list", {"project": PROJECT_A})
    assert set(_ids(only_a)) == {RC_A, ADS_SHARED, GH}
    shared = next(c for c in only_a["connections"] if c["connection_id"] == ADS_SHARED)
    assert [p["project_id"] for p in shared["projects"]] == [PROJECT_A]  # B's assignment stays hidden
    assert "Bravo" not in json.dumps(only_a)

    # connection_get: the panel's detail; credential field names, never values
    detail = site.get(f"/api/connections/{RC_A}").json()
    got = await _data(site, ONLY_A, "connection_get", {"project": PROJECT_A, "connection": RC_A})
    assert got["connection"]["connection_id"] == RC_A
    assert got["connection"]["status"] == detail["connection"]["status"]
    assert [s["name"] for s in got["streams"]] == [s["name"] for s in detail["streams"]]
    assert got["connection"]["streams_on"] == detail["connection"]["streams_on"]
    assert [f["name"] for f in got["credential_fields"]] == [f["name"] for f in detail["credential_fields"]]
    assert got["credential_fields"]  # the form's field names are served
    assert got["auth"]["auth_error_cause"] is None  # P16.05 recovery fields
    assert got["auth"]["next_test_at"] is None
    shared_get = await _data(site, ONLY_A, "connection_get", {"project": PROJECT_A, "connection": ADS_SHARED})
    assert [b["selector_value"] for b in shared_get["bindings"]] == ["c-alpha"]
    assert "c-bravo-secret" not in json.dumps(shared_get)
    portfolio = {"project": "portfolio", "connection": ADS_SHARED}
    portfolio_get = await _data(site, ALL, "connection_get", portfolio)
    assert {b["selector_value"] for b in portfolio_get["bindings"]} == {"c-alpha", "c-bravo-secret"}

    refused: list[tuple[Caller, str, dict[str, Any], str]] = [
        (ONLY_A, "connections_list", {"project": PROJECT_B}, "unknown project"),
        (ONLY_A, "connections_list", {"project": "portfolio"}, "all-projects token"),
        (ALL, "connections_list", {"project": "prj-missing"}, "unknown project"),
        (ONLY_A, "connection_get", {"project": PROJECT_A, "connection": RC_B}, "not found"),
        (ONLY_A, "connection_get", {"project": PROJECT_A, "connection": ADS_FREE}, "not found"),
        (ALL, "connection_get", {"project": PROJECT_A, "connection": RC_B}, "not found"),
        (ONLY_A, "connection_get", {"project": PROJECT_B, "connection": RC_B}, "unknown project"),
        (NO_SCOPE, "connections_list", {"project": "portfolio"}, "no read scope"),
    ]
    for caller, tool, args, reason in refused:
        with pytest.raises(ToolError, match=reason):
            await _call(site, caller, tool, args)
