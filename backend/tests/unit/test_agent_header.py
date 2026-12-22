# SPDX-License-Identifier: AGPL-3.0-only

"""P21.03 (J-33, ADR-0058): ``mia agent-header`` gives the client's helper a short-lived token.

Claude Code (``headersHelper``) and Codex (``http_headers_helper``) run ``docker exec mia agent-header`` and
read one JSON object ``{"Authorization": "Bearer <token>"}`` from its stdout; no token is copied, logged or
pasted. Every run mints a new ``kind=helper`` token that lives ``HELPER_TOKEN_TTL`` (12 hours); while setup
is open it is a setup-principal token, which also dies when setup completes. Helper tokens stand outside the
one-live rule of ``mia setup-token`` (P16.14). An expired token answers 401 with ``WWW-Authenticate``, so the
client runs its helper again.
"""

import json
import logging
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select

from mia import cli
from mia.app import create_app
from mia.demo.identity import PROJECT_NAMES
from mia.mcp import tokens
from mia.mcp.tokens import (
    HELPER_TOKEN_TTL,
    SETUP_TOKEN_ID,
    MiaAccessToken,
    StateTokenVerifier,
    TokenStore,
    hash_token,
    sweep_expired_tokens,
)
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import open_state, state_path
from mia.state.db import create_state_engine
from mia.state.migrations import _config
from mia.state.schema import mcp_calls, mcp_tokens

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
ANY_TOKEN = re.compile(r"mia_[A-Za-z0-9_-]{20,}")
PRINTED_SETUP = re.compile(r"^MIA setup token: (mia_setup_[A-Za-z0-9_-]{43})$", re.MULTILINE)
START = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
REFUSED_AFTER_SETUP = "approve this agent on MIA's page first (setup is complete and no agent is approved)"
NOT_READY = "MIA is starting or its data folder is missing"
OLD_ID = "tok_old"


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


@pytest.fixture
def captured(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


def _helper(capsys: pytest.CaptureFixture[str]) -> str:
    """Run the helper as a client would; the bearer token from its single stdout line."""
    assert cli.main(["agent-header"]) == 0
    out = capsys.readouterr()
    assert out.err == ""
    lines = out.out.splitlines()
    assert len(lines) == 1, out.out
    header = json.loads(lines[0])
    assert isinstance(header, dict)
    assert list(header) == ["Authorization"]
    value = header["Authorization"]
    assert isinstance(value, str)
    assert value.startswith("Bearer ")
    return value.removeprefix("Bearer ")


def _setup_token(capsys: pytest.CaptureFixture[str]) -> str:
    assert cli.main(["setup-token"]) == 0
    found = PRINTED_SETUP.findall(capsys.readouterr().out)
    assert len(found) == 1
    return str(found[0])


def _initialize(client: TestClient, token: str) -> Any:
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
    return client.post("/mcp", json=body, headers=headers)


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


async def test_the_helper_mints_setup_tokens_that_expire_and_die_with_setup(
    data_dir: Path,
    capsys: pytest.CaptureFixture[str],
    captured: pytest.LogCaptureFixture,
    clock: ManualClock,
) -> None:
    assert cli.main(["init"]) == 0
    capsys.readouterr()
    printed: list[str] = []
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]

        # (1) setup open: one JSON object; its bearer reaches setup_status and nothing outside setup
        first = _helper(capsys)
        printed.append(first)
        access = await _verified(client, first)
        assert access is not None
        assert access.bootstrap is True
        assert access.token_id == SETUP_TOKEN_ID
        assert _initialize(client, first).status_code == 200
        status = await _call(client, access, "setup_status", {})
        assert not status.is_error, status.content
        for tool, args in (
            ("actions_propose", {"project": "any"}),
            ("sync_request", {"project": "any"}),
        ):
            with pytest.raises(ToolError, match="setup token reaches only the setup tools"):
                await _call(client, access, tool, args)
        stored = TokenStore(engine).list()
        assert [(t.name, t.kind) for t in stored] == [("agent-header", "helper")]
        assert stored[0].expires_at == "2026-12-21T21:00:00Z"
        with engine.connect() as conn:
            assert first not in json.dumps([list(r) for r in conn.execute(select(mcp_tokens)).all()])

        # (2) two helper runs give two valid tokens; mia setup-token and the helper never revoke each other
        second = _helper(capsys)
        printed.append(second)
        assert second != first
        assert await _verified(client, first) is not None
        assert await _verified(client, second) is not None
        setup = _setup_token(capsys)
        printed.append(setup)
        assert await _verified(client, first) is not None
        third = _helper(capsys)
        printed.append(third)
        assert await _verified(client, setup) is not None
        assert _initialize(client, setup).status_code == 200
        assert _initialize(client, third).status_code == 200

        # (3) 12 h - 1 s accepts, 12 h + 1 s answers 401 with WWW-Authenticate; the next helper run recovers
        assert timedelta(hours=12) == HELPER_TOKEN_TTL
        clock.now = START + HELPER_TOKEN_TTL - timedelta(seconds=1)
        assert _initialize(client, first).status_code == 200
        clock.now = START + HELPER_TOKEN_TTL + timedelta(seconds=1)
        expired = _initialize(client, first)
        assert expired.status_code == 401
        assert expired.headers["www-authenticate"].startswith("Bearer")
        assert await _verified(client, first) is None
        fresh = _helper(capsys)
        printed.append(fresh)
        assert _initialize(client, fresh).status_code == 200

        # the panel's setup page takes a helper setup token as its code (P16.15 amendment)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": fresh}).status_code == 201
        live = await _verified(client, fresh)
        assert live is not None
        mode = await _call(client, live, "setup_step", {"step": "mode", "mode": "connect"})
        assert not mode.is_error, mode.content
        _panel(client, "/api/setup/project", {"name": PROJECT_NAMES[0], "aliases": []})
        done = await _call(client, live, "setup_step", {"step": "complete"})
        assert not done.is_error, done.content

        # (7) after setup completes a setup-principal helper token answers 401
        assert await _verified(client, fresh) is None
        assert _initialize(client, fresh).status_code == 401

        # (4) setup complete and no grant: exit 1, empty stdout, the reason on stderr
        assert cli.main(["agent-header"]) == 1
        refused = capsys.readouterr()
        assert refused.out == ""
        assert refused.err.strip() == REFUSED_AFTER_SETUP

        # (6) the audit and the logs hold no token
        with engine.connect() as conn:
            audit = json.dumps([list(r) for r in conn.execute(select(mcp_calls)).all()])
        assert audit != "[]"
        assert not ANY_TOKEN.search(audit)
    assert not ANY_TOKEN.search(captured.text), "a log line holds a token"
    for token in printed:
        assert token not in captured.text


def test_the_helper_without_a_data_folder_exits_2(
    data_dir: Path, capsys: pytest.CaptureFixture[str], captured: pytest.LogCaptureFixture
) -> None:
    # (5) no state.sqlite yet: MIA is starting or the data folder is missing
    assert cli.main(["agent-header"]) == 2
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.strip() == NOT_READY
    assert not state_path(data_dir).exists()
    assert cli.main(["agent-header", "--data-dir", str(data_dir / "missing")]) == 2
    assert capsys.readouterr().err.strip() == NOT_READY


def test_expired_helper_tokens_are_swept_seven_days_after_expiry(tmp_path: Path) -> None:
    engine = open_state(state_path(tmp_path))
    try:
        store = TokenStore(engine, clock=lambda: START)
        helper = store.create("agent-header", scopes=["read"], ttl=HELPER_TOKEN_TTL, kind="helper")
        kept = store.create("owner token", scopes=["read"])
        expiry = START + HELPER_TOKEN_TTL
        assert helper.info.expires_at == "2026-12-21T21:00:00Z"
        assert kept.info.expires_at is None
        assert kept.info.kind == "token"
        later = TokenStore(engine, clock=lambda: expiry)
        assert later.verify(helper.token) is None  # expired at exactly its expiry
        assert later.verify(kept.token) is not None
        listed = {t.token_id: t for t in later.list()}
        assert listed[helper.info.token_id].active is False
        assert listed[kept.info.token_id].active is True
        assert sweep_expired_tokens(engine, now=expiry + timedelta(days=7) - timedelta(seconds=1)) == 0
        assert sweep_expired_tokens(engine, now=expiry + timedelta(days=7)) == 1
        assert [t.token_id for t in later.list()] == [kept.info.token_id]
        assert sweep_expired_tokens(engine, now=expiry + timedelta(days=30)) == 0
    finally:
        engine.dispose()


def test_a_ttl_must_be_positive(tmp_path: Path) -> None:
    engine = open_state(state_path(tmp_path))
    try:
        with pytest.raises(tokens.TokenError):
            TokenStore(engine).create("x", scopes=["read"], ttl=timedelta(0))
        with pytest.raises(tokens.TokenError):
            TokenStore(engine).create("x", scopes=["read"], kind="other")
    finally:
        engine.dispose()


def test_tokens_of_the_previous_revision_keep_working_after_the_upgrade(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    old = create_state_engine(path)
    with old.connect() as conn:
        command.upgrade(_config(conn), "0040")
    old.dispose()
    token = "mia_" + "A" * 43
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO mcp_tokens (token_id, name, token_hash, scopes, all_projects, created_at) "
            "VALUES ('tok_old', 'old agent', ?, '[\"read\"]', 1, '2026-12-01T00:00:00Z')",
            (hash_token(token),),
        )
    engine = open_state(path)
    try:
        with engine.connect() as conn:
            row = conn.execute(
                select(mcp_tokens.c.expires_at, mcp_tokens.c.kind).where(mcp_tokens.c.token_id == OLD_ID)
            ).one()
        assert (row.expires_at, row.kind) == (None, "token")
        found = TokenStore(engine, clock=lambda: START + timedelta(days=3650)).verify(token)
        assert found is not None
        assert found.token_id == OLD_ID
        assert found.bootstrap is False
    finally:
        engine.dispose()
