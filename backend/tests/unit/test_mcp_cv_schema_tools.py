# SPDX-License-Identifier: AGPL-3.0-only

"""P17.16: ``cv_schemas_list``, ``cv_schema_add`` and ``cv_schema_remove`` match the panel's SKAN tab.

The tools run ``mia.manage.projects`` (``cv_schemas``, ``add_cv_schema``, ``remove_cv_schema``), the code of
``GET``/``POST /api/projects/{id}/cv-schemas`` and ``DELETE /api/projects/{id}/cv-schemas/{schema_id}``. The
meanings are stored as the owner or agent gives them and served back marked untrusted (S-08); MIA computes
nothing from them (U-01). Another project's schema is refused (U-09).
"""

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
from mia.state.projects import ProjectStore
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
PROJECT_A = "prj-a"
PROJECT_B = "prj-b"
IOS_A = "a-ios-a"
IOS_B = "a-ios-b"
DROID_A = "a-droid-a"
CONFIGURE_ALL = Caller("tok-all", ("read", "configure"), None)
CONFIGURE_A = Caller("tok-a", ("read", "configure"), (PROJECT_A,))
READ_A = Caller("tok-read", ("read",), (PROJECT_A,))
TOOLS = ("cv_schemas_list", "cv_schema_add", "cv_schema_remove")
ENTRIES = [
    {"postback_window": 1, "fine_value": 3, "coarse_value": None, "meaning": "Trial started"},
    {"postback_window": 1, "fine_value": 0, "coarse_value": "low", "meaning": "Opened once"},
    {"postback_window": 2, "fine_value": None, "coarse_value": "high", "meaning": "Bought yearly"},
]


@pytest.fixture
def site(tmp_path: Path, data_dir: Path) -> Iterator[TestClient]:
    app = create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine: Engine = app.state.state_engine
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id=PROJECT_A)
        store.create_project("Bravo", project_id=PROJECT_B)
        store.add_app(PROJECT_A, platform="ios", name="Snap", bundle_id="com.acme.snap", app_id=IOS_A)
        store.add_app(
            PROJECT_A, platform="android", name="Snap", package_name="com.acme.snap", app_id=DROID_A
        )
        store.add_app(PROJECT_B, platform="ios", name="Bolt", bundle_id="com.acme.bolt", app_id=IOS_B)
        yield client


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
    return data


async def _refused(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> str:
    with pytest.raises(ToolError) as refused:
        await _call(client, caller, tool, args)
    return str(refused.value)


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _panel(client: TestClient, project: str) -> list[dict[str, Any]]:
    response = client.get(f"/api/projects/{project}/cv-schemas")
    assert response.status_code == 200, response.text
    rows: list[dict[str, Any]] = response.json()
    return rows


async def test_cv_schemas_over_mcp_match_the_panel(site: TestClient) -> None:
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    listed = {t.name: t for t in await server.list_tools()}
    assert forbidden_tool_names(list(TOOLS)) == []  # U-02
    for name in TOOLS:
        tool = listed[name]
        assert not {w.strip(".,:;()'").lower() for w in (tool.description or "").split()} & FORBIDDEN_WORDS
        assert "project" in tool.input_schema["required"]  # U-09
        assert tool.annotations is not None
        assert tool.annotations.open_world_hint is False  # MIA's own record: no source is called
    assert TOOL_SCOPES["cv_schemas_list"] == "read"
    assert TOOL_SCOPES["cv_schema_add"] == TOOL_SCOPES["cv_schema_remove"] == "configure"
    assert listed["cv_schemas_list"].annotations.read_only_hint is True
    assert listed["cv_schema_add"].annotations.idempotent_hint is False
    assert listed["cv_schema_remove"].annotations.destructive_hint is True
    assert listed["cv_schema_remove"].annotations.idempotent_hint is True

    # empty at first, on both surfaces
    empty = await _data(site, READ_A, "cv_schemas_list", {"project": PROJECT_A})
    assert empty["project_id"] == PROJECT_A
    assert empty["schemas"] == [] == _panel(site, PROJECT_A)

    # the panel enters one version; MCP lists the same row with the same ID
    response = site.post(
        f"/api/projects/{PROJECT_A}/cv-schemas",
        json={"app_id": IOS_A, "valid_from": "2026-11-01", "note": "launch", "entries": ENTRIES},
        headers=_headers(site),
    )
    assert response.status_code == 201, response.text
    first = await _data(site, READ_A, "cv_schemas_list", {"project": PROJECT_A})
    assert first["schemas"] == _panel(site, PROJECT_A)
    assert len(first["schemas"]) == 1
    panel_id = first["schemas"][0]["schema_id"]
    assert first["schemas"][0]["valid_to"] is None
    assert {"schemas[].note", "schemas[].entries[].meaning"} <= set(first["untrusted"]["fields"])  # S-08

    # MCP adds the next version; the meanings are stored as given (U-01), the panel shows the same rows
    added = await _data(
        site,
        CONFIGURE_A,
        "cv_schema_add",
        {
            "project": PROJECT_A,
            "app": IOS_A,
            "valid_from": "2026-12-01",
            "note": "v2",
            "entries": [{"postback_window": 1, "fine_value": 5, "meaning": "Paid in week one"}],
        },
    )
    assert added["changed"] is True
    new_id = added["schema_id"]
    assert new_id != panel_id
    assert added["schemas"] == _panel(site, PROJECT_A)
    by_id = {s["schema_id"]: s for s in added["schemas"]}
    assert by_id[panel_id]["valid_to"] == "2026-12-01T00:00:00Z"  # the next version ends the first
    assert by_id[new_id]["valid_from"] == "2026-12-01T00:00:00Z"
    assert by_id[new_id]["entries"] == [
        {"postback_window": 1, "fine_value": 5, "coarse_value": None, "meaning": "Paid in week one"}
    ]

    # the panel's refusals: a second version at the same start, an Android app, a fine value past window 1
    same_start = {"project": PROJECT_A, "app": IOS_A, "valid_from": "2026-12-01", "entries": ENTRIES}
    assert "already has a schema version" in await _refused(site, CONFIGURE_A, "cv_schema_add", same_start)
    droid = {**same_start, "app": DROID_A, "valid_from": "2026-10-01"}
    assert "only for iOS apps" in await _refused(site, CONFIGURE_A, "cv_schema_add", droid)
    late_fine = {
        **same_start,
        "valid_from": "2026-10-01",
        "entries": [{"postback_window": 2, "fine_value": 1, "meaning": "x"}],
    }
    assert "postback window 1" in await _refused(site, CONFIGURE_A, "cv_schema_add", late_fine)
    assert len(_panel(site, PROJECT_A)) == 2

    # remove is idempotent: the second call leaves the same state
    removed = await _data(site, CONFIGURE_A, "cv_schema_remove", {"project": PROJECT_A, "schema": new_id})
    assert removed["changed"] is True
    assert removed["schema_id"] == new_id
    assert removed["schemas"] == _panel(site, PROJECT_A)
    assert [s["schema_id"] for s in removed["schemas"]] == [panel_id]
    assert removed["schemas"][0]["valid_to"] is None  # the first version holds again
    again = await _data(site, CONFIGURE_A, "cv_schema_remove", {"project": PROJECT_A, "schema": new_id})
    assert again["changed"] is False
    assert again["schemas"] == removed["schemas"]

    # U-09: project B's schema is refused through project A and stays; B is unknown to an A token
    b = site.post(
        f"/api/projects/{PROJECT_B}/cv-schemas",
        json={"app_id": IOS_B, "valid_from": "2026-11-01", "entries": ENTRIES},
        headers=_headers(site),
    )
    assert b.status_code == 201, b.text
    b_id = _panel(site, PROJECT_B)[0]["schema_id"]
    text = await _refused(site, CONFIGURE_ALL, "cv_schema_remove", {"project": PROJECT_A, "schema": b_id})
    assert "unknown schema" in text
    assert PROJECT_B not in text
    assert [s["schema_id"] for s in _panel(site, PROJECT_B)] == [b_id]
    for tool, args in (
        ("cv_schemas_list", {"project": PROJECT_B}),
        ("cv_schema_remove", {"project": PROJECT_B, "schema": b_id}),
        (
            "cv_schema_add",
            {"project": PROJECT_B, "app": IOS_B, "valid_from": "2026-12-01", "entries": ENTRIES},
        ),
    ):
        assert "unknown project" in await _refused(site, CONFIGURE_A, tool, args)
    # project B's app cannot get a schema through project A
    cross = {"project": PROJECT_A, "app": IOS_B, "valid_from": "2026-12-01", "entries": ENTRIES}
    assert "unknown app" in await _refused(site, CONFIGURE_ALL, "cv_schema_add", cross)
    assert [s["schema_id"] for s in _panel(site, PROJECT_B)] == [b_id]

    # a read token lists but cannot add or remove
    assert "configure" in await _refused(
        site, READ_A, "cv_schema_add", {**same_start, "valid_from": "2027-01-01"}
    )
    assert "configure" in await _refused(
        site, READ_A, "cv_schema_remove", {"project": PROJECT_A, "schema": panel_id}
    )
    assert len(_panel(site, PROJECT_A)) == 1
