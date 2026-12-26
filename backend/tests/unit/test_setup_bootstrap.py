# SPDX-License-Identifier: AGPL-3.0-only

"""P16.14: ``mia setup-token`` issues a short-lived setup token that reaches only the setup tools.

M33 option 2 (ADR-0045, ADR-0058): only ``mia setup-token`` prints the token, on its own stdout; ``mia init``,
the app start and every log line never hold it. Only its SHA-256 is stored; one ``mia setup-token`` token is
live at a time; it dies 60 minutes after it was printed (never extended by use), when a newer one is printed
or when setup completes. The verifier admits it as the bootstrap principal, which reaches only
``BOOTSTRAP_TOOLS`` (never ``sql_query``, a read of synced data, an action tool or another admin tool).
"""

import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError

from mia import cli
from mia.app import create_app
from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES, REFUND_PROJECT_ID, STORY_PROJECT_ID
from mia.mcp import tokens
from mia.mcp.tokens import (
    BOOTSTRAP_TOOLS,
    SETUP_TOKEN_ID,
    MiaAccessToken,
    StateTokenVerifier,
    hash_token,
)
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import state_path
from mia.state.settings import get_setting
from mia.state.setup import SETUP_TOKEN_KEY

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
SHAPE = re.compile(r"mia_setup_")
PRINTED = re.compile(r"^MIA setup token: (mia_setup_[A-Za-z0-9_-]{43})$", re.MULTILINE)
START = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


class ManualClock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> ManualClock:
    manual = ManualClock()
    monkeypatch.setattr(tokens, "_utcnow", manual)
    return manual


def _issue(capsys: pytest.CaptureFixture[str]) -> str:
    assert cli.main(["setup-token"]) == 0
    out = capsys.readouterr()
    found = PRINTED.findall(out.out)
    assert len(found) == 1, out.out
    assert not SHAPE.search(out.err)
    return str(found[0])


def _mcp_status(client: TestClient, token: str) -> int:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
    }
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
    return client.post("/mcp", json=body, headers=headers).status_code


async def _verified(client: TestClient, token: str) -> MiaAccessToken | None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    found = await StateTokenVerifier(lambda: engine).verify_token(token)
    assert found is None or isinstance(found, MiaAccessToken)
    return found


async def _call(client: TestClient, access: MiaAccessToken, tool: str, args: dict[str, Any]) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(access))
    try:
        return await client.app.state.mcp_server.call_tool(tool, args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


def _panel(client: TestClient, path: str, body: object | None = None) -> Any:
    session = client.cookies.get(SESSION_COOKIE)
    assert session is not None
    response = client.post(path, json=body, headers={CSRF_HEADER: csrf_token(session)})
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture
def captured(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    caplog.set_level(logging.DEBUG)
    yield caplog
    assert not SHAPE.search(caplog.text), "a log line holds a setup token"


async def test_bootstrap_token_reaches_only_setup_and_dies_after_setup(
    data_dir: Path,
    capsys: pytest.CaptureFixture[str],
    captured: pytest.LogCaptureFixture,
    clock: ManualClock,
) -> None:
    # mia init prints no token (M33 option 2)
    assert cli.main(["init"]) == 0
    init = capsys.readouterr()
    assert not SHAPE.search(init.out + init.err)

    first = _issue(capsys)
    engine_path = state_path(data_dir)
    assert engine_path.exists()
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        stored = get_setting(engine, SETUP_TOKEN_KEY)
        assert isinstance(stored, dict)
        assert first not in repr(stored)  # only the hash is stored
        assert stored["hash"] == hash_token(first)

        # the printed token is the bootstrap principal: setup tools only
        access = await _verified(client, first)
        assert access is not None
        assert access.token_id == SETUP_TOKEN_ID
        assert access.bootstrap is True
        assert access.projects is None
        assert sorted(access.scopes) == ["configure", "secrets"]
        assert _mcp_status(client, first) == 200
        status = await _call(client, access, "setup_status", {})
        assert not status.is_error, status.content
        step = await _call(client, access, "setup_step", {"step": "mode", "mode": "connect"})
        assert not step.is_error, step.content
        assert step.structured_content["state"]["mode"] == "connect"
        for tool, args in (
            ("sql_query", {"project": "any", "sql": "select 1"}),
            ("projects_list", {}),
            ("sync_status", {}),
            ("tokens_list", {}),
            ("actions_list", {"project": "any"}),
        ):
            assert tool not in BOOTSTRAP_TOOLS
            with pytest.raises(ToolError, match="setup token reaches only the setup tools"):
                await _call(client, access, tool, args)

        # a newer token revokes the older one; use never extends the lifetime
        clock.now = START + timedelta(minutes=10)
        second = _issue(capsys)
        assert second != first
        assert await _verified(client, first) is None
        assert _mcp_status(client, first) == 401
        assert await _verified(client, second) is not None
        assert _mcp_status(client, second) == 200

        # 60 minutes after it was printed the token is dead
        clock.now = START + timedelta(minutes=10 + 59)
        assert _mcp_status(client, second) == 200
        clock.now = START + timedelta(minutes=10 + 61)
        assert await _verified(client, second) is None
        assert _mcp_status(client, second) == 401

        # completing setup kills a live token; then mia setup-token refuses
        third = _issue(capsys)
        live = await _verified(client, third)
        assert live is not None
        # the panel's step 2 takes the printed token as its one-time code (P16.15)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": third}).status_code == 201
        _panel(client, "/api/setup/project", {"name": PROJECT_NAMES[0], "aliases": []})
        done = await _call(client, live, "setup_step", {"step": "complete"})
        assert not done.is_error, done.content
        assert done.structured_content["state"]["completed"] is True
        assert await _verified(client, third) is None
        assert _mcp_status(client, third) == 401
        assert cli.main(["setup-token"]) == 1
        refused = capsys.readouterr()
        assert "setup is complete" in refused.err
        assert not SHAPE.search(refused.out + refused.err)


def test_setup_token_prints_the_line_for_cursor_gemini_cli_and_vs_code(
    data_dir: Path, capsys: pytest.CaptureFixture[str], captured: pytest.LogCaptureFixture, clock: ManualClock
) -> None:
    """P25.11: the quick start and the banner promise "a setup token and the line for your client"."""
    assert cli.main(["init"]) == 0
    capsys.readouterr()
    assert cli.main(["setup-token"]) == 0
    out = capsys.readouterr().out
    token = PRINTED.findall(out)[0]
    url = "http://127.0.0.1:8790/mcp"
    sections = {name: body for name, body in re.findall(r"^\[(\w+)\]\n(.*?)(?=^\[|\Z)", out, re.M | re.S)}
    assert set(sections) == {"cursor", "gemini_cli", "vscode"}, out

    def config(body: str) -> Any:
        return json.loads(body[body.index("{") : body.rindex("}") + 1])

    bearer = {"Authorization": f"Bearer {token}"}
    assert sections["cursor"].startswith("# .cursor/mcp.json")
    assert config(sections["cursor"]) == {"mcpServers": {"mia": {"url": url, "headers": bearer}}}
    assert sections["gemini_cli"].startswith("# .gemini/settings.json")
    assert config(sections["gemini_cli"]) == {"mcpServers": {"mia": {"httpUrl": url, "headers": bearer}}}
    assert sections["vscode"].startswith("code --add-mcp '")
    assert config(sections["vscode"]) == {"name": "mia", "type": "http", "url": url, "headers": bearer}
    # the token appears once in the token line and once per client line, nowhere else
    assert out.count(token) == 4


def test_setup_token_needs_an_initialised_data_folder(
    data_dir: Path, capsys: pytest.CaptureFixture[str], captured: pytest.LogCaptureFixture
) -> None:
    assert cli.main(["setup-token"]) == 1
    out = capsys.readouterr()
    assert "mia init" in out.err
    assert not SHAPE.search(out.out + out.err)
    assert not state_path(data_dir).exists()


def test_the_bootstrap_principal_is_refused_by_resources_and_unknown_scope_checks() -> None:
    from mia.mcp.reader import Caller, ReadError

    caller = Caller.of(
        MiaAccessToken(
            token=SETUP_TOKEN_ID,
            client_id=SETUP_TOKEN_ID,
            token_id=SETUP_TOKEN_ID,
            scopes=["configure", "secrets"],
            projects=None,
            bootstrap=True,
        )
    )
    assert caller.bootstrap is True
    caller.require("read", tool="setup_status")  # an allow-listed tool, whatever its usual scope
    with pytest.raises(ReadError, match="setup token reaches only the setup tools"):
        caller.require("read")  # a resource read names no tool
    with pytest.raises(ReadError, match="setup token reaches only the setup tools"):
        caller.require("configure", tool="settings_set")
    assert caller.access_token().bootstrap is True


# --- P16.15: the single-use admin setup page (setup_admin_link) ---------------------------------------------

ORIGIN = "https://mia.example.test"
URL_MODE: dict[str, Any] = {"elicitation": {"url": {}}}


def _tools_call(
    client: TestClient,
    token: str,
    tool: str,
    arguments: dict[str, Any],
    *,
    capabilities: dict[str, Any] | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": URL_MODE if capabilities is None else capabilities,
    }
    params: dict[str, Any] = {"name": tool, "arguments": arguments, "_meta": meta}
    if state is not None:
        params["requestState"] = state
    reply = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": tool,
        },
    )
    assert reply.status_code == 200, reply.text
    result: dict[str, Any] = reply.json()["result"]
    return result


def _totp_now(secret: str) -> str:
    from mia.panel_api.security import totp_code

    return totp_code(secret, int(datetime.now(UTC).timestamp()) // 30)


def test_admin_setup_page_sets_the_password_and_closes_first_come(
    data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    captured: pytest.LogCaptureFixture,
) -> None:
    import json

    from sqlalchemy import select

    from mia.mcp.server import apply_public_url
    from mia.state.schema import mcp_calls
    from mia.state.settings import set_public_url
    from mia.vault import MASTER_KEY_PATH_ENV

    # no key file yet: mia init generates it, so the setup page offers its backup (ADR-0034)
    monkeypatch.setenv(MASTER_KEY_PATH_ENV, str(tmp_path / "secrets" / "mia_master_key"))
    assert cli.main(["init"]) == 0
    capsys.readouterr()
    setup_token = _issue(capsys)
    with TestClient(create_app(), base_url=ORIGIN) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        set_public_url(engine, ORIGIN)
        apply_public_url(client.app.state.mcp_server, ORIGIN)  # type: ignore[attr-defined]
        key = client.app.state.master_key.key.material()  # type: ignore[attr-defined]

        # first-come is closed: no code or a wrong code is a 403 and sets nothing
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 403
        wrong = {"password": PASSWORD, "code": "mia_setup_" + "x" * 43}
        assert client.post("/api/auth/setup", json=wrong).status_code == 403
        assert client.get("/api/auth/status").json()["setup_required"] is True

        # an ordinary agent token never gets the link: it is for the setup token only
        from mia.mcp.tokens import TokenStore

        agent = TokenStore(engine).create("admin agent", scopes=["admin", "configure", "secrets"]).token
        refused = _tools_call(client, agent, "setup_admin_link", {})
        assert refused["isError"] is True
        assert "mia setup-token" in json.dumps(refused)

        # through the setup token the tool asks the human with one URL on MIA's origin
        asked = _tools_call(client, setup_token, "setup_admin_link", {})
        assert asked["resultType"] == "input_required", asked
        [request] = asked["inputRequests"].values()
        assert request["params"]["mode"] == "url"
        url = request["params"]["url"]
        assert url.startswith(f"{ORIGIN}/admin-setup/")
        link = url.rsplit("/", 1)[1]
        state = asked["requestState"]
        assert link not in state
        pending = _tools_call(client, setup_token, "setup_admin_link", {}, state=state)
        assert pending["structuredContent"]["outcome"] == "pending", pending

        # the browser: the shell is public and carries nothing; the form shows only the link's state
        shell = client.get(f"/admin-setup/{link}")
        assert shell.status_code == 200
        assert shell.headers["cache-control"] == "no-store"
        form = client.get(f"/api/admin-setup/{link}")
        assert form.status_code == 200, form.text
        assert form.headers["cache-control"] == "no-store"
        assert form.json()["password_set"] is False
        weak = client.post(f"/api/admin-setup/{link}", json={"password": "short"})
        assert weak.status_code == 422  # a refused password keeps the link
        saved = client.post(f"/api/admin-setup/{link}", json={"password": PASSWORD})
        assert saved.status_code == 201, saved.text
        assert saved.json()["authenticated"] is True  # the page signs the browser in

        # P24.95 (walk N2): a reload or a second tab of the signed-in browser keeps the page, past the
        # password step, until the wizard ends (red before: 404 "expired or already used"); the link alone
        # opens nothing, and the password is never set twice
        kept = client.get(f"/api/admin-setup/{link}")
        assert kept.status_code == 200, kept.text
        assert kept.headers["cache-control"] == "no-store"
        assert kept.json() == {"password_set": True, "expires_at": form.json()["expires_at"]}
        again = client.post(f"/api/admin-setup/{link}", json={"password": "another long password"})
        assert again.status_code == 404
        assert TestClient(client.app).get(f"/api/admin-setup/{link}").status_code == 404
        # the session keeps only this page: an unknown link is still the one 404
        assert client.get(f"/api/admin-setup/{'u' * 43}").status_code == 404

        # TOTP enrolment and the key backup in the signed-in page (ADR-0034 contract B unchanged)
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        enrollment = client.post("/api/auth/totp/setup", json={"password": PASSWORD}, headers=headers)
        assert enrollment.status_code == 200, enrollment.text
        code = _totp_now(enrollment.json()["secret"])
        enabled = client.post("/api/auth/totp/enable", json={"code": code}, headers=headers)
        assert enabled.status_code == 204, enabled.text
        assert (
            _tools_call(client, setup_token, "setup_admin_link", {}, state=state)["structuredContent"][
                "outcome"
            ]
            == "pending"
        )
        download = client.post("/api/setup/master-key", headers=headers)
        assert download.status_code == 200
        assert download.content == key
        assert client.post("/api/setup/master-key", headers=headers).status_code == 403  # once only
        assert client.post("/api/setup/master-key/confirm", headers=headers).status_code == 200

        # the retry reports done, and nothing the page handled reached MCP
        done = _tools_call(client, setup_token, "setup_admin_link", {}, state=state)
        assert done["structuredContent"]["outcome"] == "done", done
        assert done["structuredContent"]["totp_enabled"] is True
        with engine.connect() as conn:
            audit = json.dumps([list(map(str, row)) for row in conn.execute(select(mcp_calls)).fetchall()])
        for seen in (json.dumps(asked), json.dumps(pending), json.dumps(done), audit):
            assert PASSWORD not in seen
            assert key.hex() not in seen
        for seen in (json.dumps(pending), json.dumps(done), audit):
            assert link not in seen  # the link is shown once, never in the audit

        # once the password exists the first-come route stays closed, the link spent
        other = TestClient(client.app)
        assert other.post("/api/auth/setup", json={"password": PASSWORD, "code": link}).status_code == 409

        # the wizard ends: the session no longer keeps the page
        from mia.state.setup import mark_completed

        assert client.get(f"/api/admin-setup/{link}").status_code == 200
        mark_completed(engine)
        assert client.get(f"/api/admin-setup/{link}").status_code == 404


def test_auth_setup_accepts_the_setup_token_code(
    data_dir: Path, capsys: pytest.CaptureFixture[str], captured: pytest.LogCaptureFixture
) -> None:
    """The panel wizard's step 2: the human types the code ``mia setup-token`` printed (M33 option 2)."""
    assert cli.main(["init"]) == 0
    capsys.readouterr()
    code = _issue(capsys)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 403
        bad = {"password": PASSWORD, "code": code[:-1] + ("A" if code[-1] != "A" else "B")}
        assert client.post("/api/auth/setup", json=bad).status_code == 403
        made = client.post("/api/auth/setup", json={"password": PASSWORD, "code": code})
        assert made.status_code == 201, made.text
        assert made.json()["authenticated"] is True


ACCESS_FORMAT = '%s - "%s %s HTTP/%s" %d'  # uvicorn's access log line


def _access_line(caplog: pytest.LogCaptureFixture, path: str) -> str:
    """The line uvicorn's access logger writes for ``GET path``, after MIA's log redaction (S-01)."""
    caplog.clear()
    logging.getLogger("uvicorn.access").info(ACCESS_FORMAT, "127.0.0.1:50000", "GET", path, "1.1", 200)
    return caplog.text


def test_the_admin_setup_link_never_reaches_the_access_log(
    data_dir: Path, capsys: pytest.CaptureFixture[str], captured: pytest.LogCaptureFixture
) -> None:
    """P16 review r1: the link alone claims the first admin account, so no access log line may hold it."""
    from mia.mcp.server import apply_public_url
    from mia.state.settings import set_public_url
    from mia.vault import REDACTOR

    assert cli.main(["init"]) == 0
    capsys.readouterr()
    setup_token = _issue(capsys)
    with TestClient(create_app(), base_url=ORIGIN) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        set_public_url(engine, ORIGIN)
        apply_public_url(client.app.state.mcp_server, ORIGIN)  # type: ignore[attr-defined]
        asked = _tools_call(client, setup_token, "setup_admin_link", {})
        [request] = asked["inputRequests"].values()
        link = request["params"]["url"].rsplit("/", 1)[1]

        # the process that made the link never logs it
        assert client.get(f"/admin-setup/{link}").status_code == 200
        assert link not in _access_line(captured, f"/admin-setup/{link}")
        assert link not in _access_line(captured, f"/api/admin-setup/{link}")

        # after a restart the process no longer knows the link: opening the page teaches it before the
        # access log line is written
        for path in (f"/admin-setup/{link}", f"/api/admin-setup/{link}"):
            REDACTOR.clear()
            assert client.get(path).status_code == 200
            line = _access_line(captured, path)
            assert "GET" in line
            assert link not in line, path

        # an unknown link teaches the redactor nothing (a public caller cannot grow it)
        REDACTOR.clear()
        unknown = "u" * 43
        assert client.get(f"/api/admin-setup/{unknown}").status_code == 404
        assert client.get(f"/admin-setup/{unknown}").status_code == 200
        assert not REDACTOR


def test_a_replaced_setup_token_gets_no_admin_setup_link(
    data_dir: Path,
    capsys: pytest.CaptureFixture[str],
    captured: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P16 review r1: a request authenticated with token A that runs after token B replaced A binds nothing
    to B; the holder of A never gets a link that outlives A."""
    import json

    from sqlalchemy import func, select

    from mia.mcp.server import apply_public_url
    from mia.state.schema import human_links
    from mia.state.settings import set_public_url

    assert cli.main(["init"]) == 0
    capsys.readouterr()
    first = _issue(capsys)
    replaced: list[str] = []
    admit = tokens.SetupTokenStore.verify

    def admit_then_replace(store: tokens.SetupTokenStore, token: str) -> MiaAccessToken | None:
        found = admit(store, token)  # the request authenticated with A ...
        if found is not None and not replaced:
            replaced.append(store.issue().token)  # ... then the owner printed B, which revokes A
        return found

    monkeypatch.setattr(tokens.SetupTokenStore, "verify", admit_then_replace)
    with TestClient(create_app(), base_url=ORIGIN) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        set_public_url(engine, ORIGIN)
        apply_public_url(client.app.state.mcp_server, ORIGIN)  # type: ignore[attr-defined]
        refused = _tools_call(client, first, "setup_admin_link", {})
        assert replaced, "the race did not run"
        with engine.connect() as conn:
            assert conn.execute(select(func.count()).select_from(human_links)).scalar_one() == 0
        assert refused.get("isError") is True, refused
        assert "mia setup-token" in json.dumps(refused)


def test_a_printed_link_client_reports_admin_setup_done_through_an_earlier_link(
    data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    captured: pytest.LogCaptureFixture,
) -> None:
    """P16 review r1 (P16-R0-1): a URL-mode client gets link A, a printed-link client then gets link B; the
    owner finishes setup through A. The printed-link client learns that setup is done, while B is still open
    and after B ran out, instead of B's pending state or an already-configured error."""
    from sqlalchemy import update

    from mia.mcp.server import apply_public_url
    from mia.state.human_links import link_hash
    from mia.state.schema import human_links
    from mia.state.settings import set_public_url
    from mia.vault import MASTER_KEY_PATH_ENV

    monkeypatch.setenv(MASTER_KEY_PATH_ENV, str(tmp_path / "secrets" / "mia_master_key"))
    assert cli.main(["init"]) == 0
    capsys.readouterr()
    setup_token = _issue(capsys)
    printed_mode: dict[str, Any] = {}
    with TestClient(create_app(), base_url=ORIGIN) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        set_public_url(engine, ORIGIN)
        apply_public_url(client.app.state.mcp_server, ORIGIN)  # type: ignore[attr-defined]

        asked = _tools_call(client, setup_token, "setup_admin_link", {})
        [request] = asked["inputRequests"].values()
        first = request["params"]["url"].rsplit("/", 1)[1]
        printed = _tools_call(client, setup_token, "setup_admin_link", {}, capabilities=printed_mode)
        assert printed["structuredContent"]["outcome"] == "pending", printed
        second = printed["structuredContent"]["link"].rsplit("/", 1)[1]
        assert second != first

        # the owner finishes setup through the first (elicited) link
        saved = client.post(f"/api/admin-setup/{first}", json={"password": PASSWORD})
        assert saved.status_code == 201, saved.text
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        assert client.post("/api/setup/master-key", headers=headers).status_code == 200
        assert client.post("/api/setup/master-key/confirm", headers=headers).status_code == 200

        done = _tools_call(client, setup_token, "setup_admin_link", {}, capabilities=printed_mode)
        assert done.get("isError") is not True, done
        assert done["structuredContent"]["outcome"] == "done", done
        assert "link" not in done["structuredContent"] or done["structuredContent"]["link"] is None

        # the unused second link runs out: the completed setup is still what the call reports
        with engine.begin() as conn:
            conn.execute(
                update(human_links)
                .where(human_links.c.link_hash == link_hash(second))
                .values(expires_at="2000-01-01T00:00:00Z")
            )
        later = _tools_call(client, setup_token, "setup_admin_link", {}, capabilities=printed_mode)
        assert later.get("isError") is not True, later
        assert later["structuredContent"]["outcome"] == "done", later


# --- P21.04: the setup principal reads the demo while the install holds only demo data ---------------------


def _demo_install(folder: Path, *, status: str, publish: bool) -> str:
    """A demo-mode install over ``folder`` with the demo loaded (stubbed: written directly, months=1) and,
    with ``publish``, a published warehouse generation; returns a fresh ``mia setup-token`` token."""
    import shutil
    from datetime import date

    from mia.demo.generator import write_demo
    from mia.mcp.tokens import SetupTokenStore
    from mia.state import open_state
    from mia.state.generations import PUBLISHED_DIR, GenerationStore, generation_file
    from mia.state.projects import ProjectStore
    from mia.state.setup import set_demo_status, set_mode
    from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
    from mia.warehouse.graph import models_dir

    engine = open_state(state_path(folder))
    try:
        store = ProjectStore(engine)
        set_mode(engine, "demo")
        write_demo(folder, store, end=date(2025, 11, 30), months=1)
        set_demo_status(engine, status)
        if publish:
            target = folder / "mia.duckdb"
            rebuild_warehouse(
                folder / "lake",
                target,
                load_models(models_dir()),
                load_catalog(catalog_dir()),
                store.snapshot(),
            )
            published = folder / PUBLISHED_DIR / generation_file(1)
            published.parent.mkdir(exist_ok=True)
            shutil.copyfile(target, published)
            GenerationStore(engine).record_and_switch(1, published.stat().st_size)
        return SetupTokenStore(engine).issue().token
    finally:
        engine.dispose()


DEMO_PROJECTS = {ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID}
DEMO_REFUSED = "the setup token reads only the demo data, and this MIA now holds your own data"
CORE_TABLE = "core.ad_perf_campaign_country_daily"


async def _refused(client: TestClient, access: MiaAccessToken, tool: str, args: dict[str, Any]) -> str:
    with pytest.raises(ToolError) as refused:
        await _call(client, access, tool, args)
    return str(refused.value)


async def test_setup_token_reads_the_demo_only_while_the_install_holds_only_demo_data(
    data_dir: Path, captured: pytest.LogCaptureFixture
) -> None:
    from sqlalchemy import delete, select

    from mia.state.connections import write_credential_record_id
    from mia.state.demo import demo_connections
    from mia.state.projects import ProjectStore
    from mia.state.records import SqliteRecordStore, credential_record_id
    from mia.state.schema import connections, settings
    from mia.state.setup import set_mode
    from mia.vault import MasterKey, Vault

    token = _demo_install(data_dir, status="done", publish=True)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        access = await _verified(client, token)
        assert access is not None
        assert access.bootstrap is True

        # the connections register_projects created are the demo set
        with engine.connect() as conn:
            present = set(conn.execute(select(connections.c.connection_id)).scalars())
        assert present
        assert demo_connections(engine) == present

        # the demo reads answer the setup principal (red before P21.04: refused)
        listed = await _call(client, access, "projects_list", {})
        assert not listed.is_error, listed.content
        assert {p["project_id"] for p in listed.structured_content["projects"]} == DEMO_PROJECTS
        sql = f"SELECT DISTINCT project_id FROM {CORE_TABLE}"  # noqa: S608 - a fixed name
        rows = await _call(client, access, "sql_query", {"project": ADS_PROJECT_ID, "sql": sql})
        assert not rows.is_error, rows.content
        assert next(iter(rows.structured_content)) == "provenance"  # U-03: provenance first
        assert rows.structured_content["rows"] == [[ADS_PROJECT_ID]]
        note = await _call(client, access, "memory_read", {"project": ADS_PROJECT_ID, "slugs": ["overview"]})
        assert not note.is_error, note.content
        assert note.structured_content["notes"][0]["body"].startswith("# Overview")

        # never a sync, a proposal or a memory write, whatever the state
        async def never() -> None:
            for tool, args in (
                ("sync_request", {"project": ADS_PROJECT_ID}),
                ("actions_propose", {"project": ADS_PROJECT_ID}),
                ("memory_write", {"project": ADS_PROJECT_ID}),
                ("tokens_list", {}),
            ):
                await _refused(client, access, tool, args)

        await never()

        # the setup mode decides: connect refuses the reads
        set_mode(engine, "connect")
        assert "setup token reaches only the setup tools" in await _refused(
            client, access, "projects_list", {}
        )
        set_mode(engine, "demo")

        # a write-credential record mia demo stores for a demo connection (P22.06) keeps the reads open
        vault = Vault(MasterKey.generate(), SqliteRecordStore(engine))
        demo_conn = sorted(present)[0]
        vault.put(write_credential_record_id(demo_conn), "{}")
        assert not (await _call(client, access, "sync_status", {"project": ADS_PROJECT_ID})).is_error

        # a non-demo connection with a sealed key closes them, also after the key and connection are gone
        store = ProjectStore(engine)
        store.add_connection(
            "conn-own-rc",
            source="revenuecat",
            level="project",
            display_name="Own",
            owner_project_id=ADS_PROJECT_ID,
        )
        vault.put(credential_record_id("conn-own-rc"), '{"api_key": "fake"}')
        for tool, args in (("projects_list", {}), ("sql_query", {"project": ADS_PROJECT_ID, "sql": sql})):
            assert DEMO_REFUSED in await _refused(client, access, tool, args)
        SqliteRecordStore(engine).delete(credential_record_id("conn-own-rc"))
        with engine.begin() as conn:
            conn.execute(delete(connections).where(connections.c.connection_id == "conn-own-rc"))
        assert DEMO_REFUSED in await _refused(client, access, "memory_read", {"project": ADS_PROJECT_ID})
        await never()

        # a bound non-demo GitHub repository closes them too (the marker reset stands for a fresh install)
        with engine.begin() as conn:
            conn.execute(delete(settings).where(settings.c.key == "setup.real_data_seen"))
        assert not (await _call(client, access, "projects_list", {})).is_error
        store.add_connection("conn-own-gh", source="github", level="account", display_name="GitHub")
        store.bind_repo(ADS_PROJECT_ID, "conn-own-gh", "acme/app", default_branch="main", role="app")
        store.unbind_repo(ADS_PROJECT_ID, "acme/app")
        with engine.begin() as conn:
            conn.execute(delete(connections).where(connections.c.connection_id == "conn-own-gh"))
        assert DEMO_REFUSED in await _refused(client, access, "projects_list", {})


async def test_setup_token_reads_the_demo_ga4_rows_until_real_data_appears(
    data_dir: Path, captured: pytest.LogCaptureFixture
) -> None:
    """P22.03: ``mia demo`` adds a GA4 connection bound to the recipe app. It is one of the demo connections,
    so ``demo_only`` stays true and the setup principal reads ``core.ga4_report_rows``; a key sealed for a
    connection outside the demo set closes the reads as before."""
    from mia.state.demo import demo_connections, demo_only
    from mia.state.projects import ProjectStore
    from mia.state.records import SqliteRecordStore, credential_record_id
    from mia.vault import MasterKey, Vault

    token = _demo_install(data_dir, status="done", publish=True)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        access = await _verified(client, token)
        assert access is not None
        ga4 = [c for c in ProjectStore(engine).snapshot().connections if c.source == "ga4"]
        assert len(ga4) == 1
        assert ga4[0].connection_id in demo_connections(engine)
        assert demo_only(engine)
        sql = "SELECT count(*) FROM core.ga4_report_rows WHERE report_def_id = 'events_daily'"
        rows = await _call(client, access, "sql_query", {"project": STORY_PROJECT_ID, "sql": sql})
        assert not rows.is_error, rows.content
        assert rows.structured_content["rows"][0][0] > 0
        store = ProjectStore(engine)
        store.add_connection("ga4-own", source="ga4", level="account", display_name="Own GA4")
        Vault(MasterKey.generate(), SqliteRecordStore(engine)).put(
            credential_record_id("ga4-own"), '{"service_account_json": "fake"}'
        )
        assert not demo_only(engine)
        assert DEMO_REFUSED in await _refused(
            client, access, "sql_query", {"project": STORY_PROJECT_ID, "sql": sql}
        )


async def test_setup_token_reads_the_demo_beside_the_built_in_ecb_connection(
    data_dir: Path, captured: pytest.LogCaptureFixture
) -> None:
    """P21 review r1: a persistent start adds ``builtin-ecb-fx`` (P14.06) before the agent picks the demo.
    That public reference connection, owned by no project, kept ``demo_only`` false and refused every demo
    read; its pulls marked real data. A connection the owner adds still closes the reads."""
    from mia.state import open_state
    from mia.state.builtin import BUILTIN_ECB_FX
    from mia.state.connections import record_lake_account
    from mia.state.demo import holds_non_demo_data, real_data_seen
    from mia.state.projects import ProjectStore

    engine = open_state(state_path(data_dir))
    try:
        ProjectStore(engine).add_connection(
            BUILTIN_ECB_FX, source="ecb_fx", level="account", display_name="ECB", status="active"
        )
        assert record_lake_account(engine, BUILTIN_ECB_FX, "ecb_fx", "ecb")  # its first pull
        assert not real_data_seen(engine)
    finally:
        engine.dispose()
    token = _demo_install(data_dir, status="done", publish=True)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        access = await _verified(client, token)
        assert access is not None
        assert not holds_non_demo_data(engine)
        listed = await _call(client, access, "projects_list", {})
        assert not listed.is_error, listed.content
        assert {p["project_id"] for p in listed.structured_content["projects"]} == DEMO_PROJECTS
        sql = f"SELECT DISTINCT project_id FROM {CORE_TABLE}"  # noqa: S608 - a fixed name
        rows = await _call(client, access, "sql_query", {"project": ADS_PROJECT_ID, "sql": sql})
        assert not rows.is_error, rows.content
        # an own connection, owned by a project, is not a built-in one whatever its id
        ProjectStore(engine).add_connection(
            "builtin-own",
            source="revenuecat",
            level="project",
            display_name="Own",
            owner_project_id=ADS_PROJECT_ID,
        )
        assert DEMO_REFUSED in await _refused(client, access, "projects_list", {})


async def test_setup_token_demo_reads_reach_only_the_demo_projects(
    data_dir: Path, captured: pytest.LogCaptureFixture
) -> None:
    """P21 review r1: a project the owner creates with a private note and no connector or repository leaves
    ``demo_only`` true. The demo read's token copy kept unrestricted project access, so the setup token listed
    that project and read its note. The copy now reaches only the projects ``mia demo`` created."""
    from datetime import UTC, datetime

    from mia.memory.service import MemoryService
    from mia.memory.store import NoteContent, WriteMeta
    from mia.state.demo import demo_only, demo_projects
    from mia.state.projects import ProjectStore

    token = _demo_install(data_dir, status="done", publish=True)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        access = await _verified(client, token)
        assert access is not None
        assert demo_projects(engine) == DEMO_PROJECTS
        private = ProjectStore(engine).create_project("Private Diary")
        meta = WriteMeta(author_kind="owner", client_name="panel", reason="note", sources=("owner",))
        content = NoteContent(
            kind="overview",
            title="Overview",
            summary="The private launch plans of the owner",
            body="# Overview\n\n- secret plan\n",
        )
        MemoryService(engine).create(private, "overview", content, meta, now=datetime.now(UTC))
        assert demo_only(engine)  # nothing here is a connection, a credential or a repository

        listed = await _call(client, access, "projects_list", {})
        assert not listed.is_error, listed.content
        assert {p["project_id"] for p in listed.structured_content["projects"]} == DEMO_PROJECTS
        answer = await _refused(client, access, "memory_read", {"project": private, "slugs": ["overview"]})
        assert "secret plan" not in answer
        note = await _call(client, access, "memory_read", {"project": ADS_PROJECT_ID, "slugs": ["overview"]})
        assert not note.is_error, note.content


async def test_setup_token_reads_the_portfolio_while_every_project_is_a_demo_project(
    data_dir: Path, captured: pytest.LogCaptureFixture
) -> None:
    """P21.11 (P21-R1-1): the setup agent's ``portfolio`` read works on a fresh demo install, as P21.04
    promises, and is refused for the setup principal as soon as one project outside the demo set exists
    (even one with only a private note); the per-project demo reads go on (U-09)."""
    from datetime import UTC, datetime

    from mia.memory.service import MemoryService
    from mia.memory.store import NoteContent, WriteMeta
    from mia.state.demo import demo_only
    from mia.state.projects import ProjectStore

    token = _demo_install(data_dir, status="done", publish=True)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        access = await _verified(client, token)
        assert access is not None
        # the demo also holds unassigned (project_id NULL) rows of its own connections; they are synthetic too
        sql = f"SELECT DISTINCT project_id FROM {CORE_TABLE} WHERE project_id IS NOT NULL ORDER BY 1"  # noqa: S608

        # three demo projects, nothing else: the portfolio answers (red before P21.11: refused)
        rows = await _call(client, access, "sql_query", {"project": "portfolio", "sql": sql})
        assert not rows.is_error, rows.content
        assert next(iter(rows.structured_content)) == "provenance"  # U-03: provenance first
        assert rows.structured_content["rows"] == [[p] for p in sorted(DEMO_PROJECTS)]
        # P24.95 (walk N10): projects_list reports what the call path allows, so an agent that trusts the
        # flag does not refuse a portfolio question the portfolio read answers (red before: false)
        listed = await _call(client, access, "projects_list", {})
        assert not listed.is_error, listed.content
        assert listed.structured_content["portfolio_access"] is True

        # the owner adds a fourth project with a note: portfolio refused, the demo projects still answer
        private = ProjectStore(engine).create_project("Private Diary")
        meta = WriteMeta(author_kind="owner", client_name="panel", reason="note", sources=("owner",))
        content = NoteContent(
            kind="overview",
            title="Overview",
            summary="The private launch plans of the owner",
            body="# Overview\n\n- secret plan\n",
        )
        MemoryService(engine).create(private, "overview", content, meta, now=datetime.now(UTC))
        assert demo_only(engine)
        answer = await _refused(client, access, "sql_query", {"project": "portfolio", "sql": sql})
        assert "portfolio scope needs a token for all projects" in answer
        assert private not in answer
        one = await _call(client, access, "sql_query", {"project": ADS_PROJECT_ID, "sql": sql})
        assert not one.is_error, one.content
        assert one.structured_content["rows"] == [[ADS_PROJECT_ID]]
        answer = await _refused(client, access, "memory_read", {"project": private, "slugs": ["overview"]})
        assert "secret plan" not in answer
        listed = await _call(client, access, "projects_list", {})
        assert {p["project_id"] for p in listed.structured_content["projects"]} == DEMO_PROJECTS
        assert listed.structured_content["portfolio_access"] is False  # the portfolio read is refused now


async def test_setup_token_demo_reads_never_list_a_project_created_during_the_call(
    data_dir: Path, captured: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P21 review r1 (P21-R2-1): a project the owner creates after the demo state was checked and
    before the tool reads its own snapshot is never in a setup-principal result. A read that does not ask for
    the portfolio keeps the explicit demo allowlist; a ``portfolio`` read is re-checked after the call and
    refused when a non-demo project appeared meanwhile (U-09)."""
    from mia.mcp import server as mcp_server
    from mia.state.projects import ProjectStore

    token = _demo_install(data_dir, status="done", publish=True)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        access = await _verified(client, token)
        assert access is not None
        created: list[str] = []

        def racing(real: Any) -> Any:
            def check(eng: Any) -> Any:
                # the check answers for the state before the owner's create, which lands right after it
                answer = real(eng)
                if not created:
                    created.append(ProjectStore(eng).create_project("Secret Launch", aliases=["stealth-app"]))
                return answer

            return check

        # the last project check before the tool runs: whichever of the two the server makes
        for check in ("only_demo_projects", "demo_projects"):
            monkeypatch.setattr(mcp_server, check, racing(getattr(mcp_server, check)))
        listed = await _call(client, access, "projects_list", {})
        assert not listed.is_error, listed.content
        assert created
        assert {p["project_id"] for p in listed.structured_content["projects"]} == DEMO_PROJECTS
        text = json.dumps(listed.structured_content)
        assert "Secret Launch" not in text
        assert "stealth-app" not in text
        assert engine is not None


async def test_setup_token_portfolio_read_is_refused_when_a_project_appears_during_the_call(
    data_dir: Path, captured: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P21 review r1 (P21-R2-1): a ``portfolio`` read admitted while every project was a demo project is
    re-checked after the call; a project created meanwhile drops the result and refuses the call (U-09)."""
    from mia.memory.service import MemoryService
    from mia.memory.store import NoteContent, WriteMeta
    from mia.state.demo import only_demo_projects as real

    token = _demo_install(data_dir, status="done", publish=True)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        access = await _verified(client, token)
        assert access is not None
        created: list[str] = []

        def racing(eng: Any) -> bool:
            answer = real(eng)
            if not created:
                from mia.state.projects import ProjectStore

                private = ProjectStore(eng).create_project("Secret Launch")
                meta = WriteMeta(author_kind="owner", client_name="panel", reason="note", sources=("owner",))
                content = NoteContent(
                    kind="overview",
                    title="Overview",
                    summary="The private launch plans of the owner",
                    body="# Overview\n\n- secret plan\n",
                )
                MemoryService(eng).create(private, "overview", content, meta, now=datetime.now(UTC))
                created.append(private)
            return answer

        monkeypatch.setattr("mia.mcp.server.only_demo_projects", racing)
        sql = f"SELECT DISTINCT project_id FROM {CORE_TABLE} WHERE project_id IS NOT NULL"  # noqa: S608
        answer = await _refused(client, access, "sql_query", {"project": "portfolio", "sql": sql})
        assert created
        assert "portfolio" in answer
        assert created[0] not in answer
        assert "secret plan" not in answer
        # the per-project demo reads go on
        one = await _call(client, access, "sql_query", {"project": ADS_PROJECT_ID, "sql": sql})
        assert not one.is_error, one.content


async def test_setup_token_reads_answer_as_without_a_generation_while_the_demo_runs(
    data_dir: Path, captured: pytest.LogCaptureFixture
) -> None:
    token = _demo_install(data_dir, status="running", publish=False)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        access = await _verified(client, token)
        assert access is not None
        sql = f"SELECT 1 FROM {CORE_TABLE}"  # noqa: S608 - a fixed name
        answer = await _refused(client, access, "sql_query", {"project": ADS_PROJECT_ID, "sql": sql})
        assert "no warehouse generation has been published yet" in answer


def test_setup_token_demo_reads_pass_the_http_step_up_check(data_dir: Path) -> None:
    """P21.06: over ``/mcp`` with the 2026-07-28 ``Mcp-Name`` header the pre-dispatch step-up (P16.07) let
    no demo read of the setup principal through (403 insufficient_scope); the call's own check decides."""
    from mia.state.projects import ProjectStore
    from mia.state.records import SqliteRecordStore, credential_record_id
    from mia.vault import MasterKey, Vault

    token = _demo_install(data_dir, status="done", publish=True)
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        listed = _tools_call(client, token, "projects_list", {})
        assert listed.get("isError") is not True, listed
        assert {p["project_id"] for p in listed["structuredContent"]["projects"]} == DEMO_PROJECTS
        sql = f"SELECT DISTINCT project_id FROM {CORE_TABLE}"  # noqa: S608 - a fixed name
        rows = _tools_call(client, token, "sql_query", {"project": ADS_PROJECT_ID, "sql": sql})
        assert rows["structuredContent"]["rows"] == [[ADS_PROJECT_ID]], rows

        # a tool outside the demo reads keeps its step-up refusal
        refused = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "tokens_list"}},
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {token}",
                "MCP-Protocol-Version": "2026-07-28",
                "Mcp-Method": "tools/call",
                "Mcp-Name": "tokens_list",
            },
        )
        assert refused.status_code == 403, refused.text

        # once real data could exist the demo read is refused by the call, naming the way on
        ProjectStore(engine).add_connection(
            "conn-own-rc",
            source="revenuecat",
            level="project",
            display_name="Own",
            owner_project_id=ADS_PROJECT_ID,
        )
        Vault(MasterKey.generate(), SqliteRecordStore(engine)).put(
            credential_record_id("conn-own-rc"), '{"api_key": "fake"}'
        )
        closed = _tools_call(client, token, "projects_list", {})
        assert closed.get("isError") is True, closed
        assert DEMO_REFUSED in json.dumps(closed)
