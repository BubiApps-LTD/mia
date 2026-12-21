# SPDX-License-Identifier: AGPL-3.0-only

"""P16.14: ``mia setup-token`` issues a short-lived setup token that reaches only the setup tools.

M33 option 2 (ADR-0045, ADR-0058): only ``mia setup-token`` prints the token, on its own stdout; ``mia init``,
the app start and every log line never hold it. Only its SHA-256 is stored; one ``mia setup-token`` token is
live at a time; it dies 60 minutes after it was printed (never extended by use), when a newer one is printed
or when setup completes. The verifier admits it as the bootstrap principal, which reaches only
``BOOTSTRAP_TOOLS`` (never ``sql_query``, a read of synced data, an action tool or another admin tool).
"""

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
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
        _panel(client, "/api/setup/project", {"name": "Puzzle Pals", "aliases": []})
        done = await _call(client, live, "setup_step", {"step": "complete"})
        assert not done.is_error, done.content
        assert done.structured_content["state"]["completed"] is True
        assert await _verified(client, third) is None
        assert _mcp_status(client, third) == 401
        assert cli.main(["setup-token"]) == 1
        refused = capsys.readouterr()
        assert "setup is complete" in refused.err
        assert not SHAPE.search(refused.out + refused.err)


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
