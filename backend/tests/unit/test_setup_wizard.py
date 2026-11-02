# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P2.03: the setup wizard's API, end to end in demo mode on the real app.

Welcome and admin password (``/api/auth/setup``) -> the generated master key, downloadable exactly once ->
"Try with demo data" loads the demo set in the background and publishes a generation -> an agent token with
client snippets -> done. Connect mode creates the first project instead. Every wizard route needs a session.
"""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.datadir import init_data_dir
from mia.mcp.tokens import TokenStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.panel_api.setup import DemoLoader
from mia.state import open_state, state_path
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.setup import master_key_backup
from mia.vault import read_key_file

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
DEMO_PROJECTS = {"prj-puzzle-pals", "prj-snap-recipes", "prj-habit-harbor"}


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _post(client: TestClient, path: str, body: object | None = None) -> Any:
    return client.post(path, json=body, headers=_csrf(client))


def _wait_for_demo(client: TestClient, limit_s: float = 120.0) -> dict[str, Any]:
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        state = client.get("/api/setup").json()
        if state["demo"]["status"] != "running":
            return state  # type: ignore[no-any-return]
        time.sleep(0.2)
    raise AssertionError("the demo load did not finish in time")


@pytest.fixture
def new_key_path(tmp_path: Path) -> Path:
    """No key file yet: the app generates it on first start (the Docker secret was not provided)."""
    return tmp_path / "secrets" / "mia_master_key"


@pytest.fixture
def fresh(new_key_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(master_key_path=new_key_path)) as client:
        yield client


def test_wizard_routes_need_a_session(fresh: TestClient) -> None:
    assert fresh.get("/api/setup").status_code == 401
    assert fresh.post("/api/setup/master-key").status_code == 401
    assert fresh.post("/api/setup/mode", json={"mode": "demo"}).status_code == 401
    assert fresh.post("/api/setup/complete").status_code == 401
    assert fresh.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
    # a session without the CSRF token cannot change anything
    assert fresh.post("/api/setup/master-key").status_code == 403


def test_wizard_end_to_end_in_demo_mode(fresh: TestClient, new_key_path: Path, data_dir: Path) -> None:
    # 1-2. welcome, admin password (the session starts here)
    assert fresh.get("/api/auth/status").json()["setup_required"] is True
    assert fresh.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201

    # 3. master key: generated on first start, offered once, never again
    state = fresh.get("/api/setup").json()
    key = read_key_file(new_key_path)
    assert state["master_key"] == {
        "key_id": key.key_id,
        "generated": True,
        "downloadable": True,
        "downloaded_at": None,
    }
    assert state["mode"] is None
    assert state["completed"] is False
    download = fresh.post("/api/setup/master-key", headers=_csrf(fresh))
    assert download.status_code == 200
    assert download.content == key.material()
    assert download.headers["content-type"] == "application/octet-stream"
    assert download.headers["cache-control"] == "no-store"
    assert 'filename="mia_master_key"' in download.headers["content-disposition"]
    again = fresh.post("/api/setup/master-key", headers=_csrf(fresh))
    assert again.status_code == 410
    assert key.material() not in again.content
    after = fresh.get("/api/setup").json()["master_key"]
    assert after["downloadable"] is False
    assert after["downloaded_at"] is not None
    assert key.material().hex() not in (data_dir / "state.sqlite").read_bytes().hex()

    # 4. mode: demo data, loaded in the background; completing early is refused
    state = _post(fresh, "/api/setup/mode", {"mode": "demo"}).json()
    assert state["mode"] == "demo"
    assert state["demo"]["status"] in {"running", "done"}
    state = _wait_for_demo(fresh)
    assert state["demo"] == {"status": "done", "error": None}
    # the other mode cannot be chosen once the demo data is in
    assert _post(fresh, "/api/setup/mode", {"mode": "connect"}).status_code == 409
    # 5-7 are the connect flow: in demo mode the demo world brings its projects and sources
    assert _post(fresh, "/api/setup/project", {"name": "X"}).status_code == 409
    engine = fresh.app.state.state_engine  # type: ignore[attr-defined]
    assert {p.project_id for p in ProjectStore(engine).snapshot().projects} == DEMO_PROJECTS
    assert GenerationStore(engine).current() is not None

    # 8. connect your agent: the MCP tab's token flow (P2.12), shown once with the client snippets
    issued = _post(fresh, "/api/mcp/tokens", {"name": "my laptop", "scopes": ["read"], "projects": None})
    assert issued.status_code == 201
    assert issued.headers["cache-control"] == "no-store"
    token = issued.json()
    assert token["endpoint"].endswith("/mcp")
    assert token["info"]["projects"] is None
    assert set(token["snippets"]) == {"claude_code", "cursor", "codex", "gemini_cli"}
    assert all(token["token"] in snippet for name, snippet in token["snippets"].items() if name != "codex")
    verified = TokenStore(engine).verify(token["token"])
    assert verified is not None
    assert verified.scopes == ["read"]
    assert [t.token_id for t in TokenStore(engine).list()] == [token["info"]["token_id"]]

    # 9. done
    done = _post(fresh, "/api/setup/complete").json()
    assert done["completed"] is True
    assert done["completed_at"] is not None
    assert _post(fresh, "/api/setup/mode", {"mode": "demo"}).status_code == 409
    assert fresh.post("/api/setup/agent-token", json={}, headers=_csrf(fresh)).status_code == 404


def test_a_supplied_master_key_is_never_offered(data_dir: Path) -> None:
    # conftest provides the key file: the owner supplied it, so there is nothing to download
    with TestClient(create_app()) as client:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
        key = client.get("/api/setup").json()["master_key"]
        assert key["generated"] is False
        assert key["downloadable"] is False
        assert client.post("/api/setup/master-key", headers=_csrf(client)).status_code == 410


def test_the_download_survives_a_restart_until_it_is_used(new_key_path: Path) -> None:
    with TestClient(create_app(master_key_path=new_key_path)) as client:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
    with TestClient(create_app(master_key_path=new_key_path)) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        assert client.get("/api/setup").json()["master_key"]["downloadable"] is True
        assert client.post("/api/setup/master-key", headers=_csrf(client)).status_code == 200


def test_mia_init_marks_a_generated_key_for_the_wizard(tmp_path: Path) -> None:
    folder, key_path = tmp_path / "data", tmp_path / "secrets" / "mia_master_key"
    result = init_data_dir(folder, key_path)
    engine = open_state(state_path(folder))
    try:
        assert master_key_backup(engine, result.master_key.key.key_id).downloadable is True
    finally:
        engine.dispose()
    # a second init loads the existing key and leaves the offer alone
    init_data_dir(folder, key_path)
    engine = open_state(state_path(folder))
    try:
        assert master_key_backup(engine, result.master_key.key.key_id).downloadable is True
    finally:
        engine.dispose()


def test_connect_mode_creates_the_first_project(fresh: TestClient) -> None:
    assert fresh.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
    assert _post(fresh, "/api/setup/complete").status_code == 409
    state = _post(fresh, "/api/setup/mode", {"mode": "connect"}).json()
    assert state["mode"] == "connect"
    assert state["demo"]["status"] == "idle"
    assert _post(fresh, "/api/setup/complete").status_code == 409
    assert _post(fresh, "/api/setup/project", {"name": "  "}).status_code == 422
    created = _post(fresh, "/api/setup/project", {"name": "Snap Notes", "aliases": ["notes", "snap"]})
    assert created.status_code == 201
    project_id = created.json()["project_id"]
    engine = fresh.app.state.state_engine  # type: ignore[attr-defined]
    (project,) = ProjectStore(engine).snapshot().projects
    assert project.project_id == project_id
    assert (project.name, project.aliases) == ("Snap Notes", ("notes", "snap"))
    assert _post(fresh, "/api/setup/project", {"name": "Again"}).status_code == 409
    # a project exists: switching to demo is refused
    assert _post(fresh, "/api/setup/mode", {"mode": "demo"}).status_code == 409
    assert _post(fresh, "/api/setup/complete").json()["completed"] is True


def test_a_failed_demo_load_is_reported_and_can_be_started_again(fresh: TestClient) -> None:
    assert fresh.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
    calls: list[Path] = []

    def broken(folder: Path, engine: object) -> None:
        calls.append(folder)
        if len(calls) == 1:
            raise RuntimeError("disk full")

    fresh.app.state.demo_loader = DemoLoader(Path("/nowhere"), load=broken)  # type: ignore[attr-defined]
    _post(fresh, "/api/setup/mode", {"mode": "demo"})
    state = _wait_for_demo(fresh)
    assert state["demo"] == {"status": "failed", "error": "RuntimeError: disk full"}
    assert _post(fresh, "/api/setup/complete").status_code == 409
    # choosing demo again retries; switching to connect is still possible after a failure
    _post(fresh, "/api/setup/mode", {"mode": "demo"})
    assert _wait_for_demo(fresh)["demo"]["status"] == "done"
    assert len(calls) == 2
