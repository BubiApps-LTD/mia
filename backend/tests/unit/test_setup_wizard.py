# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P2.03: the setup wizard's API, end to end in demo mode on the real app.

Welcome and admin password (``/api/auth/setup``) -> the generated master key, downloadable until the owner
confirms the backup (contract B, ADR-0034, P13.05: a download after the first serve needs re-authentication)
->
"Try with demo data" right after the key (P13.22: no project of the owner's) loads the demo set in the
background and publishes a generation -> an agent token with client snippets -> done. Connect mode goes on
to the first project and its sources instead. Every wizard route needs a session.
"""

import time
from collections.abc import Iterator, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.datadir import init_data_dir
from mia.demo.identity import ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID
from mia.demo.window import window_start
from mia.mcp.tokens import TokenStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token, totp_code
from mia.panel_api.setup import DemoLoader
from mia.state import open_state, state_path
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.setup import confirm_master_key_backup, mark_master_key_generated, master_key_backup
from mia.vault import read_key_file
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
DEMO_PROJECTS = {ADS_PROJECT_ID, STORY_PROJECT_ID, REFUND_PROJECT_ID}


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _post(client: TestClient, path: str, body: object | None = None) -> Any:
    return client.post(path, json=body, headers=_csrf(client))


# A hang guard, not a speed test: the real demo load takes about a minute alone and over two under the
# full parallel batch on a loaded host, so the guard is J-01's five-minute demo budget
# (docs/product/user-journeys.md); the speed of the whole install is test_scn_install_demo's job.
DEMO_LOAD_LIMIT_S = 300.0


def _wait_for_demo(client: TestClient, limit_s: float = DEMO_LOAD_LIMIT_S) -> dict[str, Any]:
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
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )
    # a session without the CSRF token cannot change anything
    assert fresh.post("/api/setup/master-key").status_code == 403


def test_wizard_end_to_end_in_demo_mode(fresh: TestClient, new_key_path: Path, data_dir: Path) -> None:
    # 1-2. welcome, admin password (the session starts here)
    assert fresh.get("/api/auth/status").json()["setup_required"] is True
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )

    # 3. master key: generated on first start, offered until the owner confirms the backup
    state = fresh.get("/api/setup").json()
    key = read_key_file(new_key_path)
    assert state["master_key"] == {
        "key_id": key.key_id,
        "generated": True,
        "downloadable": True,
        "served_at": None,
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
    served = fresh.get("/api/setup").json()["master_key"]
    assert served["downloadable"] is True
    assert served["served_at"] is not None
    assert served["downloaded_at"] is None
    confirmed = _post(fresh, "/api/setup/master-key/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["master_key"]["downloadable"] is False
    again = _post(fresh, "/api/setup/master-key", {"password": PASSWORD})
    assert again.status_code == 410
    assert key.material() not in again.content
    after = fresh.get("/api/setup").json()["master_key"]
    assert after["downloadable"] is False
    assert after["downloaded_at"] is not None
    assert key.material().hex() not in (data_dir / "state.sqlite").read_bytes().hex()

    # 4. the demo-or-your-apps choice comes right after the key (P13.22, V-13): demo data loads in the
    # background with no project of the owner's; completing early is refused
    state = _post(fresh, "/api/setup/mode", {"mode": "demo"}).json()
    assert state["mode"] == "demo"
    assert state["project_id"] is None
    assert state["demo"]["status"] in {"running", "done"}
    state = _wait_for_demo(fresh)
    assert (state["demo"]["status"], state["demo"]["error"]) == ("done", None)
    # P20.06: the panel reads the dates the demo covers; the window ends yesterday (UTC) and spans 12 months
    start = date.fromisoformat(state["demo"]["window_start"])
    end = date.fromisoformat(state["demo"]["window_end"])
    assert end < datetime.now(UTC).date()
    assert start == window_start(end, 12)
    # the other mode cannot be chosen once the demo data is in
    assert _post(fresh, "/api/setup/mode", {"mode": "connect"}).status_code == 409
    # 5-7 are the connect flow: in demo mode the demo world brings its projects and sources, and no empty
    # project of the owner's is created
    assert _post(fresh, "/api/setup/project", {"name": "X"}).status_code == 409
    engine = fresh.app.state.state_engine  # type: ignore[attr-defined]
    assert {p.project_id for p in ProjectStore(engine).snapshot().projects} == DEMO_PROJECTS
    assert fresh.get("/api/setup").json()["project_id"] is None
    current = GenerationStore(engine).current()
    assert current is not None
    # P11 review r1: "done" comes only once the panel's reads of the new generation are warm (the query
    # worker started and the generation's metadata cached), so Projects after the wizard answers at once
    warmed = fresh.app.state.read_service._meta.meta  # type: ignore[attr-defined]
    assert warmed is not None
    assert warmed.n == current.n

    # 8. connect your agent: the MCP tab's token flow (P2.12), shown once with the client snippets
    issued = _post(fresh, "/api/mcp/tokens", {"name": "my laptop", "scopes": ["read"], "projects": None})
    assert issued.status_code == 201
    assert issued.headers["cache-control"] == "no-store"
    token = issued.json()
    assert token["endpoint"].endswith("/mcp")
    assert token["info"]["projects"] is None
    assert set(token["snippets"]) == {"claude_code", "cursor", "codex", "gemini_cli", "vscode"}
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
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        key = client.get("/api/setup").json()["master_key"]
        assert key["generated"] is False
        assert key["downloadable"] is False
        assert client.post("/api/setup/master-key", headers=_csrf(client)).status_code == 410
        assert _post(client, "/api/setup/master-key", {"password": PASSWORD}).status_code == 410
        assert _post(client, "/api/setup/master-key/confirm").status_code == 410


def test_the_download_survives_a_restart_until_it_is_confirmed(new_key_path: Path) -> None:
    with TestClient(create_app(master_key_path=new_key_path)) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
    with TestClient(create_app(master_key_path=new_key_path)) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        assert client.get("/api/setup").json()["master_key"]["downloadable"] is True
        assert client.post("/api/setup/master-key", headers=_csrf(client)).status_code == 200
    # served but not confirmed: still downloadable after another restart, with re-authentication
    with TestClient(create_app(master_key_path=new_key_path)) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        state = client.get("/api/setup").json()["master_key"]
        assert state["downloadable"] is True
        assert state["served_at"] is not None
        assert client.post("/api/setup/master-key", headers=_csrf(client)).status_code == 403
        assert _post(client, "/api/setup/master-key", {"password": PASSWORD}).status_code == 200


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
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )
    assert _post(fresh, "/api/setup/complete").status_code == 409
    # P13.22: the choice comes first; "connect" without a project cannot finish yet
    state = _post(fresh, "/api/setup/mode", {"mode": "connect"}).json()
    assert (state["mode"], state["project_id"]) == ("connect", None)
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
    assert fresh.get("/api/setup").json()["demo"]["status"] == "idle"
    assert _post(fresh, "/api/setup/complete").json()["completed"] is True


def test_a_project_from_before_the_choice_still_finishes(fresh: TestClient) -> None:
    # an install that created its first project before P13.22 (project first, then the choice) carries on
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )
    project_id = _post(fresh, "/api/setup/project", {"name": "Snap Notes"}).json()["project_id"]
    assert _post(fresh, "/api/setup/complete").status_code == 409
    state = _post(fresh, "/api/setup/mode", {"mode": "connect"}).json()
    assert (state["mode"], state["project_id"]) == ("connect", project_id)
    assert _post(fresh, "/api/setup/complete").json()["completed"] is True


def test_a_failed_demo_load_is_reported_and_can_be_started_again(fresh: TestClient) -> None:
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )
    calls: list[Path] = []

    def broken(folder: Path, engine: object) -> None:
        calls.append(folder)
        if len(calls) == 1:
            raise RuntimeError("disk full")

    fresh.app.state.demo_loader = DemoLoader(Path("/nowhere"), load=broken)  # type: ignore[attr-defined]
    _post(fresh, "/api/setup/mode", {"mode": "demo"})
    state = _wait_for_demo(fresh)
    assert (state["demo"]["status"], state["demo"]["error"]) == ("failed", "RuntimeError: disk full")
    assert _post(fresh, "/api/setup/complete").status_code == 409
    # choosing demo again retries; switching to connect is still possible after a failure
    _post(fresh, "/api/setup/mode", {"mode": "demo"})
    assert _wait_for_demo(fresh)["demo"]["status"] == "done"
    assert len(calls) == 2


def test_the_demo_load_warms_the_panel_reads_before_it_says_done(fresh: TestClient) -> None:
    # P11 review r1: the first panel read of a new generation starts the query worker and loads the
    # generation's metadata, seconds on a loaded host; the loader does it before "done", never after
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )
    seen: list[str | None] = []

    def warm() -> None:
        seen.append(fresh.get("/api/setup").json()["demo"]["status"])

    fresh.app.state.demo_loader = DemoLoader(  # type: ignore[attr-defined]
        Path("/nowhere"), load=lambda folder, e: None, warm=warm
    )
    _post(fresh, "/api/setup/mode", {"mode": "demo"})
    assert _wait_for_demo(fresh)["demo"]["status"] == "done"
    assert seen == ["running"]


def test_a_failed_warm_up_still_finishes_the_demo_load(fresh: TestClient) -> None:
    # the warm-up is a speed-up: the data is published, so a read that fails now is retried by the panel
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )

    def warm() -> None:
        raise RuntimeError("worker did not start")

    fresh.app.state.demo_loader = DemoLoader(  # type: ignore[attr-defined]
        Path("/nowhere"), load=lambda folder, e: None, warm=warm
    )
    _post(fresh, "/api/setup/mode", {"mode": "demo"})
    assert _wait_for_demo(fresh)["demo"]["status"] == "done"


def test_the_choice_can_change_until_the_demo_data_starts_loading(fresh: TestClient) -> None:
    # P13.06/P13.22: Back in the wizard may revisit the choice; it never deletes the project
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )
    loads: list[Path] = []

    def held(folder: Path, engine: object) -> None:
        loads.append(folder)

    fresh.app.state.demo_loader = DemoLoader(Path("/nowhere"), load=held)  # type: ignore[attr-defined]
    assert _post(fresh, "/api/setup/mode", {"mode": "connect"}).json()["mode"] == "connect"
    project_id = _post(fresh, "/api/setup/project", {"name": "Snap Notes"}).json()["project_id"]
    switched = _post(fresh, "/api/setup/mode", {"mode": "demo"}).json()
    assert switched["mode"] == "demo"
    assert switched["project_id"] == project_id
    assert _wait_for_demo(fresh)["demo"]["status"] == "done"
    assert loads == [Path("/nowhere")]
    # once the demo data is in, the other mode is refused and the project is still there
    assert _post(fresh, "/api/setup/mode", {"mode": "connect"}).status_code == 409
    assert fresh.get("/api/setup").json()["project_id"] == project_id


# --- contract B (ADR-0034, P13.05) -----------------------------------------------------------------------


@pytest.fixture
def owner(fresh: TestClient) -> TestClient:
    """A fresh instance with the admin password set: the generated key is downloadable."""
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )
    return fresh


def _key_material(client: TestClient) -> bytes:
    return client.app.state.master_key.key.material()  # type: ignore[attr-defined,no-any-return]


def test_a_re_download_before_confirm_needs_re_authentication(owner: TestClient) -> None:
    first = owner.post("/api/setup/master-key", headers=_csrf(owner))
    assert first.status_code == 200
    # a stolen cookie (session + CSRF) alone cannot fetch a second copy
    bare = owner.post("/api/setup/master-key", headers=_csrf(owner))
    assert bare.status_code == 403
    assert _key_material(owner) not in bare.content
    wrong = _post(owner, "/api/setup/master-key", {"password": "not the password"})
    assert wrong.status_code == 403
    assert _key_material(owner) not in wrong.content
    second = _post(owner, "/api/setup/master-key", {"password": PASSWORD})
    assert second.status_code == 200
    assert second.content == first.content == _key_material(owner)
    assert second.headers["cache-control"] == "no-store"
    assert owner.get("/api/setup").json()["master_key"]["downloadable"] is True


def test_a_totp_code_re_authenticates_the_download(owner: TestClient) -> None:
    secret = _post(owner, "/api/auth/totp/setup", {"password": PASSWORD}).json()["secret"]
    step = int(datetime.now(UTC).timestamp()) // 30
    assert _post(owner, "/api/auth/totp/enable", {"code": totp_code(secret, step)}).status_code == 204
    assert owner.post("/api/setup/master-key", headers=_csrf(owner)).status_code == 200
    again = _post(owner, "/api/setup/master-key", {"totp_code": totp_code(secret, step + 1)})
    assert again.status_code == 200
    assert again.content == _key_material(owner)


def test_confirm_then_download_is_gone(owner: TestClient) -> None:
    assert owner.post("/api/setup/master-key", headers=_csrf(owner)).status_code == 200
    assert _post(owner, "/api/setup/master-key/confirm").status_code == 200
    for body in (None, {"password": PASSWORD}):
        gone = _post(owner, "/api/setup/master-key", body)
        assert gone.status_code == 410
        assert _key_material(owner) not in gone.content
    # a repeated confirm answers 410, never 500
    assert _post(owner, "/api/setup/master-key/confirm").status_code == 410


def test_concurrent_confirms_write_downloaded_at_once(owner: TestClient) -> None:
    assert owner.post("/api/setup/master-key", headers=_csrf(owner)).status_code == 200
    engine = owner.app.state.state_engine  # type: ignore[attr-defined]
    key_id = owner.app.state.master_key.key.key_id  # type: ignore[attr-defined]
    with ThreadPoolExecutor(max_workers=8) as pool:
        wins = list(pool.map(lambda _: confirm_master_key_backup(engine, key_id), range(16)))
    assert wins.count(True) == 1
    downloaded_at = master_key_backup(engine, key_id).downloaded_at
    assert downloaded_at is not None
    # through the API as well: the winner already closed it
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda _: _post(owner, "/api/setup/master-key/confirm").status_code, range(4)))
    assert set(codes) == {410}
    assert master_key_backup(engine, key_id).downloaded_at == downloaded_at


def test_concurrent_first_downloads_serve_without_re_authentication_once(owner: TestClient) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(
            pool.map(
                lambda _: owner.post("/api/setup/master-key", headers=_csrf(owner)).status_code, range(4)
            )
        )
    assert sorted(codes) == [200, 403, 403, 403]


def test_setup_completion_closes_an_unconfirmed_download(owner: TestClient) -> None:
    assert owner.post("/api/setup/master-key", headers=_csrf(owner)).status_code == 200
    assert _post(owner, "/api/setup/project", {"name": "Snap Notes"}).status_code == 201
    _post(owner, "/api/setup/mode", {"mode": "connect"})
    done = _post(owner, "/api/setup/complete").json()
    assert done["completed"] is True
    assert done["master_key"]["downloadable"] is False
    assert done["master_key"]["downloaded_at"] is None  # closed, not confirmed
    gone = _post(owner, "/api/setup/master-key", {"password": PASSWORD})
    assert gone.status_code == 410
    assert _key_material(owner) not in gone.content
    assert _post(owner, "/api/setup/master-key/confirm").status_code == 410


def test_a_skipped_download_closes_on_completion_too(owner: TestClient) -> None:
    # never served: completion still closes it, so a skipped key is not downloadable forever
    _post(owner, "/api/setup/project", {"name": "Snap Notes"})
    _post(owner, "/api/setup/mode", {"mode": "connect"})
    _post(owner, "/api/setup/complete")
    assert owner.post("/api/setup/master-key", headers=_csrf(owner)).status_code == 410


def test_a_rotated_key_is_never_offered(owner: TestClient) -> None:
    engine = owner.app.state.state_engine  # type: ignore[attr-defined]
    mark_master_key_generated(engine, "mk_0000000000000000")  # another key was generated meanwhile
    state = owner.get("/api/setup").json()["master_key"]
    assert (state["generated"], state["downloadable"]) == (False, False)
    assert owner.post("/api/setup/master-key", headers=_csrf(owner)).status_code == 410
    assert _post(owner, "/api/setup/master-key", {"password": PASSWORD}).status_code == 410
    assert _post(owner, "/api/setup/master-key/confirm").status_code == 410


def test_an_interrupted_first_response_leaves_the_key_downloadable(owner: TestClient) -> None:
    """The connection drops while the body is sent: nothing is spent, the owner can fetch it again."""
    token = owner.cookies.get(SESSION_COOKIE)
    assert token is not None
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/setup/master-key",
        "raw_path": b"/api/setup/master-key",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"cookie", f"{SESSION_COOKIE}={token}".encode()),
            (CSRF_HEADER.lower().encode(), csrf_token(token).encode()),
        ],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    sent: list[int] = []

    async def receive() -> MutableMapping[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            sent.append(message["status"])
        elif message["type"] == "http.response.body":
            raise ConnectionResetError("the browser went away")

    async def call() -> None:
        await owner.app(scope, receive, send)

    with pytest.raises(ConnectionResetError):
        owner.portal.call(call)  # type: ignore[union-attr]
    assert sent == [200]
    state = owner.get("/api/setup").json()["master_key"]
    assert state["downloadable"] is True
    assert state["downloaded_at"] is None
    retry = _post(owner, "/api/setup/master-key", {"password": PASSWORD})
    assert retry.status_code == 200
    assert retry.content == _key_material(owner)


def test_no_key_bytes_in_state_or_get_responses(owner: TestClient, data_dir: Path) -> None:
    material = _key_material(owner)
    assert owner.post("/api/setup/master-key", headers=_csrf(owner)).status_code == 200
    assert _post(owner, "/api/setup/master-key", {"password": PASSWORD}).status_code == 200
    assert _post(owner, "/api/setup/master-key/confirm").status_code == 200
    stored = (data_dir / "state.sqlite").read_bytes()
    assert material not in stored
    assert material.hex() not in stored.hex()
    body = owner.get("/api/setup").content
    assert material not in body
    assert material.hex().encode() not in body
