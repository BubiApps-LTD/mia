# SPDX-License-Identifier: AGPL-3.0-only

"""P16.13: an agent sees where setup stands (``setup_status``) and does the wizard steps without a secret
(``setup_step``: mode, first project, complete) through the same shared steps as the panel's wizard; after a
done demo load the state carries the starter questions `mia demo` prints (P22.08).

The refusals carry the panel's reasons; a project-restricted token or one without the configure scope is
refused and changes nothing; the master key never reaches a result (U-08/S-01).
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError

from mia.app import create_app
from mia.connectors.ecb_fx import EcbFxConnector
from mia.demo.generator import DemoResult, write_demo
from mia.demo.identity import PROJECT_NAMES
from mia.demo.questions import starter_questions
from mia.demo.window import window_start
from mia.manage.setup import DemoLoader, admin_auth
from mia.mcp.reader import Caller
from mia.mcp.tokens import TokenStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import DATA_DIR_ENV
from mia.state.builtin import ensure_builtin_connections
from mia.state.projects import ProjectStore
from mia.state.setup import demo_window, set_demo_status, setup_progress
from tests._admin_setup import setup_code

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
    assert (
        fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)}).status_code
        == 201
    )

    # setup_status on a fresh install: the open steps name their tool or the human's page; no key bytes
    status = await _data(fresh, READ_ONLY, "setup_status")
    assert status["state"]["mode"] is None
    assert status["state"]["completed"] is False
    assert status["auth"] == {"password_set": True, "totp_enabled": False}
    steps = {s["step"]: s for s in status["steps"]}
    assert list(steps) == [
        "admin_password",
        "encryption_key",
        "mode",
        "first_project",
        "agent_access",
        "complete",
    ]
    assert steps["agent_access"] == {
        "step": "agent_access",
        "done": False,
        "needs_human": True,
        "tool": None,
        "panel_page": "/setup",
    }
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
        fresh, CONFIGURE, "setup_step", {"step": "first_project", "name": PROJECT_NAMES[0], "aliases": ["pp"]}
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
        assert (
            panel.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(panel)}).status_code
            == 201
        )
        panel_states = [
            _panel(panel, "/api/setup/mode", {"mode": "connect"}),
            _panel(panel, "/api/setup/project", {"name": PROJECT_NAMES[0], "aliases": ["pp"]}),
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
    fresh.app.state.panel_auth.set_initial_password(PASSWORD)  # type: ignore[attr-defined]  # P20.07
    loads: list[Path] = []
    fresh.app.state.demo_loader = DemoLoader(data_dir, load=lambda folder, engine: loads.append(folder))  # type: ignore[attr-defined]
    started = await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    assert started["state"]["mode"] == "demo"
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    assert loads == [data_dir]  # the load ran in this (the writer) process, T-01
    with pytest.raises(ToolError, match="demo mode brings its own projects"):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "first_project", "name": "X"})
    status = await _data(fresh, READ_ONLY, "setup_status")
    demo = status["state"]["demo"]
    assert (demo["status"], demo["error"]) == ("done", None)
    assert demo["window_end"] is not None  # the window was fixed at the load (P20.06)
    steps = {s["step"]: s for s in status["steps"]}
    assert "first_project" not in steps
    assert steps["demo_load"]["done"] is True
    done = await _data(fresh, CONFIGURE, "setup_step", {"step": "complete"})
    assert done["state"]["completed"] is True


# --- P20.07: complete needs the admin password ----------------------------------------------------------

COMPLETE_REFUSED = "set the admin password first: the human opens MIA's setup page (setup_status names it)"


async def test_complete_is_refused_until_the_admin_password_exists(fresh: TestClient, data_dir: Path) -> None:
    """An agent cannot end setup before a human can sign in; it keeps its access while it waits (AS-3b)."""
    engine = fresh.app.state.state_engine  # type: ignore[attr-defined]
    issued = TokenStore(engine).create("setup agent", scopes=["read", "configure"])
    verified = TokenStore(engine).verify(issued.token)
    assert verified is not None
    agent = Caller.of(verified)
    assert admin_auth(engine).password_set is False

    await _data(fresh, agent, "setup_step", {"step": "mode", "mode": "connect"})
    await _data(fresh, agent, "setup_step", {"step": "first_project", "name": "Café Ödeme"})
    with pytest.raises(ToolError) as refused:
        await _call(fresh, agent, "setup_step", {"step": "complete"})
    assert COMPLETE_REFUSED in str(refused.value)
    assert setup_progress(engine).completed_at is None

    # the refusal locks nothing: the same token still reads where setup stands, password step first
    status = await _data(fresh, agent, "setup_status")
    assert status["state"]["completed"] is False
    assert status["auth"]["password_set"] is False
    first = status["steps"][0]
    assert (first["step"], first["done"], first["needs_human"], first["panel_page"]) == (
        "admin_password",
        False,
        True,
        "/setup",
    )
    assert status["panel_url"] == "http://127.0.0.1:8790"

    fresh.app.state.panel_auth.set_initial_password(PASSWORD)  # type: ignore[attr-defined]
    done = await _data(fresh, agent, "setup_step", {"step": "complete"})
    assert done["state"]["completed"] is True
    again = await _data(fresh, agent, "setup_step", {"step": "complete"})
    assert again["state"] == done["state"]


async def test_with_a_password_a_running_demo_still_blocks_complete(
    fresh: TestClient, data_dir: Path
) -> None:
    """The password check comes before the mode checks; once it passes, the demo refusal comes back."""
    engine = fresh.app.state.state_engine  # type: ignore[attr-defined]
    _stub_loader(fresh, data_dir, _Clock(DAY))
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    set_demo_status(engine, "running")
    fresh.app.state.demo_loader.running = lambda: True  # type: ignore[attr-defined]
    with pytest.raises(ToolError, match="set the admin password first"):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "complete"})
    fresh.app.state.panel_auth.set_initial_password(PASSWORD)  # type: ignore[attr-defined]
    with pytest.raises(ToolError, match="the demo data is not loaded yet"):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "complete"})
    assert setup_progress(engine).completed_at is None


# --- P20.06: the demo window --------------------------------------------------------------------------------

DAY = datetime(2026, 12, 21, 0, 0, 30, tzinfo=UTC)


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _stub_loader(client: TestClient, data_dir: Path, clock: _Clock) -> list[Path]:
    loads: list[Path] = []
    client.app.state.clock = clock  # type: ignore[attr-defined]
    client.app.state.demo_loader = DemoLoader(  # type: ignore[attr-defined]
        data_dir, load=lambda folder, engine: loads.append(folder), clock=clock
    )
    return loads


async def test_setup_status_reports_the_demo_window(fresh: TestClient, data_dir: Path) -> None:
    loads = _stub_loader(fresh, data_dir, _Clock(DAY))
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    assert loads == [data_dir]
    demo = (await _data(fresh, READ_ONLY, "setup_status"))["state"]["demo"]
    assert demo == {"status": "done", "error": None, "window_start": "2025-12-21", "window_end": "2026-12-20"}


async def test_setup_step_end_pins_the_window(fresh: TestClient, data_dir: Path) -> None:
    _stub_loader(fresh, data_dir, _Clock(DAY))
    pin = {"step": "mode", "mode": "demo", "end": "2026-09-30"}
    started = await _data(fresh, CONFIGURE, "setup_step", pin)
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    assert (started["state"]["demo"]["window_start"], started["state"]["demo"]["window_end"]) == (
        "2025-10-01",
        "2026-09-30",
    )
    # the same end is accepted again; another one is refused: the window is fixed at the first load
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo", "end": "2026-09-30"})
    with pytest.raises(ToolError, match="the demo window is fixed at the first load"):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo", "end": "2026-10-31"})


@pytest.mark.parametrize(
    ("end", "message"),
    [
        ("2026-12-21", "--end must be before today \\(UTC\\)"),
        ("2026-13-01", "--end must be a date written YYYY-MM-DD"),
        ("\uff12\uff10\uff12\uff16-12-20", "--end must be a date written YYYY-MM-DD"),
        ("1999-12-31", "--end must be on or after 2000-01-01"),
    ],
)
async def test_setup_step_refuses_a_bad_end_and_starts_no_load(
    fresh: TestClient, data_dir: Path, end: str, message: str
) -> None:
    loads = _stub_loader(fresh, data_dir, _Clock(DAY))
    with pytest.raises(ToolError, match=message):
        await _call(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo", "end": end})
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    assert loads == []
    progress = setup_progress(fresh.app.state.state_engine)  # type: ignore[attr-defined]
    assert (progress.mode, progress.demo_status, progress.demo_window) == (None, None, None)


async def test_a_later_load_keeps_the_window_and_writes_no_pull(fresh: TestClient, data_dir: Path) -> None:
    clock = _Clock(DAY)
    results: list[DemoResult] = []

    def load(folder: Path, engine: Any) -> None:
        window = demo_window(engine)
        assert window is not None
        results.append(write_demo(folder, ProjectStore(engine), end=window[1], months=1, clock=clock))

    fresh.app.state.clock = clock  # type: ignore[attr-defined]
    fresh.app.state.demo_loader = DemoLoader(data_dir, load=load, clock=clock)  # type: ignore[attr-defined]
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    fresh.app.state.demo_loader.join(60)  # type: ignore[attr-defined]
    engine = fresh.app.state.state_engine  # type: ignore[attr-defined]
    # the load failed half way (say the service stopped); the retry runs nine days later
    set_demo_status(engine, "failed", "interrupted")
    clock.now = DAY + timedelta(days=9)
    retried = await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    fresh.app.state.demo_loader.join(60)  # type: ignore[attr-defined]
    assert retried["state"]["demo"]["window_end"] == "2026-12-20"
    assert [r.window_end for r in results] == [date(2026, 12, 20)] * 2
    assert results[0].written
    assert results[1].written == ()
    assert results[1].skipped == len(results[0].written)


# --- P22.08: the starter questions --------------------------------------------------------------------------


def _questions(end: date) -> list[dict[str, str]]:
    return [q.model_dump() for q in starter_questions(window_start(end, 12), end)]


async def test_starter_questions_appear_only_after_a_done_demo_load(
    fresh: TestClient, data_dir: Path
) -> None:
    signed_in = fresh.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(fresh)})
    assert signed_in.status_code == 201
    status = await _data(fresh, READ_ONLY, "setup_status")
    assert status["state"]["starter_questions"] == []  # before any choice

    def broken(folder: Path, engine: Any) -> None:
        raise RuntimeError("disk full")

    fresh.app.state.clock = _Clock(DAY)  # type: ignore[attr-defined]
    fresh.app.state.demo_loader = DemoLoader(data_dir, load=broken, clock=_Clock(DAY))  # type: ignore[attr-defined]
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo", "end": "2026-09-30"})
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    failed = await _data(fresh, READ_ONLY, "setup_status")
    assert failed["state"]["demo"]["status"] == "failed"
    assert failed["state"]["starter_questions"] == []

    _stub_loader(fresh, data_dir, _Clock(DAY))
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    done = await _data(fresh, READ_ONLY, "setup_status")
    assert done["state"]["demo"]["status"] == "done"
    expected = _questions(date(2026, 9, 30))
    assert done["state"]["starter_questions"] == expected  # the very list `mia demo` prints
    assert {q["needs"] for q in expected} == {"all_projects", "project"}
    assert fresh.get("/api/setup").json()["starter_questions"] == expected  # the panel's list


async def test_the_connect_path_never_returns_starter_questions(fresh: TestClient) -> None:
    fresh.app.state.panel_auth.set_initial_password(PASSWORD)  # type: ignore[attr-defined]
    after_mode = await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "connect"})
    assert after_mode["state"]["starter_questions"] == []
    await _data(fresh, CONFIGURE, "setup_step", {"step": "first_project", "name": "Kitchen Atlas"})
    done = await _data(fresh, CONFIGURE, "setup_step", {"step": "complete"})
    assert done["state"]["starter_questions"] == []


# --- P25.39: setup_status names where the demo's known truths are ---------------------------------------


async def test_setup_status_names_the_known_truths_file_after_a_done_demo_load(
    fresh: TestClient, data_dir: Path
) -> None:
    before = await _data(fresh, READ_ONLY, "setup_status")
    assert before["demo_known_truths"] is None  # no demo chosen

    def load(folder: Path, engine: Any) -> None:
        (folder / "exports").mkdir(parents=True, exist_ok=True)
        (folder / "exports" / "demo-known-truths.json").write_text("{}", encoding="utf-8")

    fresh.app.state.clock = _Clock(DAY)  # type: ignore[attr-defined]
    fresh.app.state.demo_loader = DemoLoader(data_dir, load=load, clock=_Clock(DAY))  # type: ignore[attr-defined]
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    done = await _data(fresh, READ_ONLY, "setup_status")
    assert done["state"]["demo"]["status"] == "done"
    assert done["demo_known_truths"] == str(data_dir / "exports" / "demo-known-truths.json")


async def test_setup_status_names_no_known_truths_file_on_the_connect_path(fresh: TestClient) -> None:
    after_mode = await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "connect"})
    assert after_mode["demo_known_truths"] is None


# --- P24.84: a supplied key file has nothing to download; project, app and source are agent steps --------

SUPPLIED_LABEL = "Keep a copy of your key file (you supplied it)"


def _admin_link_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *, generated: bool
) -> str:
    from mia import cli
    from mia.mcp.server import apply_public_url
    from mia.state.settings import set_public_url
    from mia.vault import MASTER_KEY_PATH_ENV
    from tests.unit.test_setup_bootstrap import ORIGIN, _issue, _tools_call

    if generated:  # no key file yet: mia init generates it (ADR-0034)
        monkeypatch.setenv(MASTER_KEY_PATH_ENV, str(tmp_path / "secrets" / "mia_master_key"))
    assert cli.main(["init"]) == 0
    capsys.readouterr()
    setup_token = _issue(capsys)
    with TestClient(create_app(), base_url=ORIGIN) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        set_public_url(engine, ORIGIN)
        apply_public_url(client.app.state.mcp_server, ORIGIN)  # type: ignore[attr-defined]
        printed = _tools_call(client, setup_token, "setup_admin_link", {}, capabilities={})
    content = printed["structuredContent"]
    assert content["link"] is not None, printed
    return str(content["message"])


def test_admin_link_for_a_supplied_key_says_keep_a_copy(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    message = _admin_link_message(tmp_path, monkeypatch, capsys, generated=False)
    assert "nothing to download; keep a copy" in message
    assert "download and confirm" not in message
    assert "works once, for 60 minutes" in message


def test_admin_link_for_a_generated_key_keeps_the_backup_message(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    message = _admin_link_message(tmp_path, monkeypatch, capsys, generated=True)
    assert "download and confirm the encryption key backup" in message
    assert "keep a copy" not in message


async def test_checklist_key_label_follows_who_made_the_key(fresh: TestClient, data_dir: Path) -> None:
    generated = await _data(fresh, READ_ONLY, "setup_status")
    key = {c["id"]: c for c in generated["checklist"]}["key"]
    assert (key["label"], key["done"]) == ("Back up encryption key", False)
    with TestClient(create_app()) as supplied:  # conftest's key file: the owner supplied it
        status = await _data(supplied, READ_ONLY, "setup_status")
    key = {c["id"]: c for c in status["checklist"]}["key"]
    assert (key["label"], key["done"]) == (SUPPLIED_LABEL, True)


async def test_the_open_connect_wizard_keeps_setup_step_for_the_first_project(fresh: TestClient) -> None:
    fresh.app.state.panel_auth.set_initial_password(PASSWORD)  # type: ignore[attr-defined]
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "connect"})
    checklist = {c["id"]: c for c in (await _data(fresh, READ_ONLY, "setup_status"))["checklist"]}
    assert checklist["project"]["tool"] == "setup_step"
    assert checklist["app"]["tool"] == "app_add"
    assert checklist["source"]["tool"] == "connection_create"


async def test_project_app_and_source_are_agent_steps_after_the_wizard(
    fresh: TestClient, data_dir: Path
) -> None:
    fresh.app.state.panel_auth.set_initial_password(PASSWORD)  # type: ignore[attr-defined]
    _stub_loader(fresh, data_dir, _Clock(DAY))
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    fresh.app.state.demo_loader.join(10)  # type: ignore[attr-defined]
    await _data(fresh, CONFIGURE, "setup_step", {"step": "complete"})
    status = await _data(fresh, READ_ONLY, "setup_status")
    checklist = {c["id"]: c for c in status["checklist"]}
    for item, tool in (("project", "project_create"), ("app", "app_add"), ("source", "connection_create")):
        assert checklist[item]["tool"] == tool, checklist[item]
        assert checklist[item]["needs_human"] is False
        assert checklist[item]["panel_page"] is not None  # the page stays the human alternative


async def test_a_loaded_demo_without_ecb_jobs_is_never_told_about_earlier_pulls(
    fresh: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P24.85 pre-merge review: the demo writes its own sample rates as ``ecb_fx/daily_rates`` pulls. They
    are no pulls from the ECB, so the overview and sync_status name none, as ``mia doctor`` does."""
    engine = fresh.app.state.state_engine  # type: ignore[attr-defined]
    ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()})  # as at a normal install's start
    monkeypatch.setattr("mia.manage.setup.write_demo", partial(write_demo, months=1))
    await _data(fresh, CONFIGURE, "setup_step", {"step": "mode", "mode": "demo"})
    fresh.app.state.demo_loader.join(300)  # type: ignore[attr-defined]
    assert (await _data(fresh, READ_ONLY, "setup_status"))["state"]["demo"]["status"] == "done"

    status = await _data(fresh, READ_ONLY, "sync_status", {"project": "portfolio"})
    (row,) = [s for s in status["streams"] if (s["source"], s["stream"]) == ("ecb_fx", "daily_rates")]
    assert row["covered_through"] is not None  # the sample rates are loaded
    for result in (await _data(fresh, READ_ONLY, "mia_overview"), status):
        assert [w for w in result["warnings"] if "ECB exchange rates" in w] == [
            "ECB exchange rates (built-in source ecb_fx/daily_rates): off until the first real source is "
            "connected; core.fx_rates holds the demo's sample rates"
        ]
