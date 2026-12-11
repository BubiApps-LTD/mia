# SPDX-License-Identifier: AGPL-3.0-only

"""P16.13: an agent sees where setup stands (``setup_status``) and does the wizard steps without a secret
(``setup_step``: mode, first project, complete) through the same shared steps as the panel's wizard.

The refusals carry the panel's reasons; a project-restricted token or one without the configure scope is
refused and changes nothing; the master key never reaches a result (U-08/S-01).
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

from mia.app import create_app
from mia.manage.setup import DemoLoader
from mia.mcp.reader import Caller
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import DATA_DIR_ENV
from mia.state.setup import setup_progress

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
CONFIGURE = Caller("tok-configure", ("read", "configure"), None)
READ_ONLY = Caller("tok-read", ("read",), None)
RESTRICTED = Caller("tok-one-project", ("read", "configure"), ("prj-x",))


def _client(key_path: Path) -> TestClient:
    return TestClient(create_app(master_key_path=key_path))


async def _call(client: TestClient, caller: Caller, tool: str, args: dict[str, Any] | None = None) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await client.app.state.mcp_server.call_tool(tool, args or {})  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


async def _data(client: TestClient, caller: Caller, tool: str, args: dict[str, Any] | None = None) -> Any:
    result = await _call(client, caller, tool, args)
    assert not result.is_error, result.content
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    schema = next(t for t in await server.list_tools() if t.name == tool).model_dump(
        mode="json", by_alias=True
    )["outputSchema"]
    data = dict(result.structured_content)
    Draft202012Validator(schema).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]  # U-03 first, S-08 marked
    return data


def _panel(client: TestClient, path: str, body: object | None = None) -> Any:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    response = client.post(path, json=body, headers={CSRF_HEADER: csrf_token(token)})
    assert response.status_code in (200, 201), response.text
    return response.json()


def _comparable(state: dict[str, Any]) -> dict[str, Any]:
    """A wizard state without the values that differ between two installs (key ID, project ID, times)."""
    key = {k: v for k, v in state["master_key"].items() if k != "key_id"}
    return {
        **state,
        "master_key": key,
        "project_id": state["project_id"] is not None,
        "completed_at": state["completed_at"] is not None,
    }


@pytest.fixture
def fresh(tmp_path: Path) -> Iterator[TestClient]:
    with _client(tmp_path / "secrets" / "mia_master_key") as client:
        yield client


async def test_setup_steps_over_mcp_match_the_wizard(
    fresh: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = fresh.app.state.master_key.key  # type: ignore[attr-defined]
    assert fresh.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201

    # setup_status on a fresh install: the open steps name their tool or the human's page; no key bytes
    status = await _data(fresh, READ_ONLY, "setup_status")
    assert status["state"]["mode"] is None
    assert status["state"]["completed"] is False
    assert status["auth"] == {"password_set": True, "totp_enabled": False}
    steps = {s["step"]: s for s in status["steps"]}
    assert list(steps) == ["admin_password", "encryption_key", "mode", "first_project", "complete"]
    assert steps["admin_password"]["done"] is True
    assert steps["encryption_key"] == {
        "step": "encryption_key",
        "done": False,
        "needs_human": True,
        "tool": None,
        "panel_page": "/setup",
    }
    for name in ("mode", "first_project", "complete"):
        assert steps[name]["done"] is False
        assert steps[name]["tool"] == "setup_step"
        assert steps[name]["needs_human"] is False
    checklist = {c["id"]: c for c in status["checklist"]}
    assert list(checklist) == ["wizard", "key", "project", "app", "source", "agent"]
    assert not any(c["done"] for c in checklist.values())
    assert checklist["key"]["needs_human"] is True
    assert checklist["project"]["tool"] == "setup_step"
    shown = repr(status)
    for form in (key.material().hex(), key.material().hex().upper()):
        assert form not in shown
    assert key.material() not in shown.encode("latin-1", "replace")

    # refusals change nothing: complete before a mode (the panel's reason), a read-only token, a token
    # restricted to one project
    with pytest.raises(ToolError, match="choose demo data or a source first"):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "complete"})
    assert fresh.post("/api/setup/complete", headers=_csrf(fresh)).json()["detail"] == (
        "choose demo data or a source first"
    )
    with pytest.raises(ToolError, match="no configure scope"):
        await _call(fresh, READ_ONLY, "setup_step", {"step": "mode", "mode": "connect"})
    with pytest.raises(ToolError, match="token for all projects"):
        await _call(fresh, RESTRICTED, "setup_step", {"step": "mode", "mode": "connect"})
    with pytest.raises(ToolError, match="token for all projects"):
        await _call(fresh, RESTRICTED, "setup_status")
    engine = fresh.app.state.state_engine  # type: ignore[attr-defined]
    assert setup_progress(engine).mode is None

    # mode connect -> first project -> complete: after each step the result is the panel's own state
    after_mode = await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "connect"})
    assert after_mode["state"] == fresh.get("/api/setup").json()
    assert after_mode["state"]["mode"] == "connect"
    with pytest.raises(ToolError, match="create the first project first"):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "complete"})
    after_project = await _data(
        fresh, CONFIGURE, "setup_step", {"step": "first_project", "name": "Puzzle Pals", "aliases": ["pp"]}
    )
    assert after_project["state"] == fresh.get("/api/setup").json()
    assert after_project["state"]["project_id"] is not None
    with pytest.raises(ToolError, match="the first project already exists"):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "first_project", "name": "Again"})
    done = await _data(fresh, CONFIGURE, "setup_step", {"step": "complete"})
    assert done["state"] == fresh.get("/api/setup").json()
    assert done["state"]["completed"] is True
    assert {s["step"]: s["done"] for s in done["steps"]}["complete"] is True
    assert "wizard" not in {c["id"] for c in done["checklist"]}
    assert {c["id"]: c["done"] for c in done["checklist"]}["project"] is True
    with pytest.raises(ToolError, match="already complete"):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    mcp_states = [after_mode["state"], after_project["state"], done["state"]]

    # the same steps through the panel on a second fresh install give the same states
    second = tmp_path / "second"
    second.mkdir()
    monkeypatch.setenv(DATA_DIR_ENV, str(second))
    with _client(tmp_path / "secrets2" / "mia_master_key") as panel:
        assert panel.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
        panel_states = [
            _panel(panel, "/api/setup/mode", {"mode": "connect"}),
            _panel(panel, "/api/setup/project", {"name": "Puzzle Pals", "aliases": ["pp"]}),
            _panel(panel, "/api/setup/complete"),
        ]
    assert [_comparable(s) for s in mcp_states] == [_comparable(s) for s in panel_states]


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


async def test_first_project_in_demo_mode_is_refused_and_the_demo_load_shows_in_status(
    fresh: TestClient, data_dir: Path
) -> None:
    loads: list[Path] = []
    fresh.app.state.demo_loader = DemoLoader(data_dir, load=lambda folder, engine: loads.append(folder))  # type: ignore[attr-defined]
    started = await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    assert started["state"]["mode"] == "demo"
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    assert loads == [data_dir]  # the load ran in this (the writer) process, T-01
    with pytest.raises(ToolError, match="demo mode brings its own projects"):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "first_project", "name": "X"})
    status = await _data(fresh, READ_ONLY, "setup_status")
    assert status["state"]["demo"] == {"status": "done", "error": None}
    steps = {s["step"]: s for s in status["steps"]}
    assert "first_project" not in steps
    assert steps["demo_load"]["done"] is True
    done = await _data(fresh, CONFIGURE, "setup_step", {"step": "complete"})
    assert done["state"]["completed"] is True
