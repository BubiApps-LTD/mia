# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.02: MCP bearer tokens (S-03, ADR-0018, ADR-0027, docs/mcp/server.md).

- ``TokenStore`` creates tokens with scopes ``read``/``sync``/``propose`` and an optional project restriction,
  lists and revokes them; only the SHA-256 is stored, the token is returned once and never listed (U-08);
- the app's default verifier admits exactly the active tokens of ``state.sqlite``: a revoked token gets 401
  on the next request of the running server;
- an unauthenticated request gets 401 in every configuration: no tokens, tokens present, revoked token,
  malformed or non-bearer credentials, GET/DELETE, public URL set, foreign Host;
- the tools see the token ID (never the token), scopes and project restriction;
- client snippets for Claude Code, Cursor, Codex CLI and Gemini CLI carry the endpoint and the token;
- ``mia mcp-token`` prints the token once and never lists it.
"""

import json
import shlex
import socket
import sqlite3
import threading
import time
import tomllib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from mcp.server.auth.middleware.auth_context import get_access_token
from sqlalchemy import Engine

from mia import cli
from mia.app import create_app
from mia.mcp.reader import Caller, ReadError
from mia.mcp.server import MCP_PATH
from mia.mcp.tokens import (
    GRANT_SCOPES,
    LOCAL_ENDPOINT,
    MiaAccessToken,
    TokenError,
    TokenStore,
    client_snippets,
    endpoint_url,
    grant_local_agent,
    hash_token,
    issue_helper_token,
    local_agent_grant,
)
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from mia.state.settings import set_public_url

PUBLIC_HOST = "mia.example.test"
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "p3-02-test", "version": "0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(app: FastAPI) -> Iterator[str]:
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive(), "uvicorn stopped during startup"
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _post(base: str, body: dict[str, Any], **headers: str) -> httpx.Response:
    return httpx.post(f"{base}{MCP_PATH}", json=body, headers={**MCP_HEADERS, **headers}, timeout=10)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def engine(data_dir: Path) -> Iterator[Engine]:
    eng = open_state(state_path(data_dir))
    ProjectStore(eng).create_project("Alpha", project_id="alpha")
    ProjectStore(eng).create_project("Beta", project_id="beta")
    yield eng
    eng.dispose()


# --- the store -------------------------------------------------------------------------------------------


def test_only_the_hash_is_stored_and_the_token_is_never_listed(engine: Engine, data_dir: Path) -> None:
    store = TokenStore(engine)
    issued = store.create("laptop", scopes=["read", "propose"])
    assert issued.token.startswith("mia_")
    assert len(issued.token) == 47
    assert issued.token not in repr(issued)
    assert issued.info.scopes == ("read", "propose")
    assert issued.info.projects is None
    engine.dispose()
    raw = b"".join(p.read_bytes() for p in data_dir.glob("state.sqlite*"))
    assert issued.token.encode() not in raw
    rows = sqlite3.connect(data_dir / "state.sqlite").execute("SELECT token_hash FROM mcp_tokens").fetchall()
    assert rows == [(hash_token(issued.token),)]
    listed = store.list()
    assert [i.token_id for i in listed] == [issued.info.token_id]
    assert issued.token not in repr(listed)
    assert hash_token(issued.token) not in repr(listed)


def test_a_token_can_hold_the_sync_scope_alone(engine: Engine) -> None:
    """ADR-0039 (P11.58): ``sync`` is a scope of its own, stored in canonical order."""
    store = TokenStore(engine)
    assert store.create("agent", scopes=["sync"]).info.scopes == ("sync",)
    assert store.create("all", scopes=["propose", "sync", "read"]).info.scopes == ("read", "sync", "propose")


def test_memory_scope_requires_read(
    engine: Engine, data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """P18.12 (ADR-0051): ``memory`` writes notes only; it needs ``read``, implies nothing else and sits after
    ``propose`` in the canonical order (``read``, ``sync``, ``propose``, ``memory``, ``configure``, ...)."""
    store = TokenStore(engine)
    with pytest.raises(TokenError, match="memory scope needs the read scope"):
        store.create("notes only", scopes=["memory"])
    with pytest.raises(TokenError, match="memory scope needs the read scope"):
        store.create("notes and setup", scopes=["memory", "configure"])
    assert store.list() == []
    notes = store.create("notes", scopes=["memory", "read"])
    assert notes.info.scopes == ("read", "memory")
    wide = store.create("wide", scopes=["admin", "memory", "propose", "read"])
    assert wide.info.scopes == ("read", "propose", "memory", "admin")
    verified = store.verify(notes.token)
    assert verified is not None
    assert tuple(verified.scopes) == ("read", "memory")
    caller = Caller.of(verified)
    caller.require("read")
    caller.require("memory")
    for other in ("sync", "propose", "configure", "secrets", "admin"):
        with pytest.raises(ReadError, match=f"no {other} scope"):
            caller.require(other)
    proposer = Caller("tok-propose", ("read", "propose", "configure", "admin"), None)
    with pytest.raises(ReadError, match="no memory scope"):
        proposer.require("memory")  # nothing implies memory

    # the CLI offers it, and refuses it without read
    folder = ["--data-dir", str(data_dir)]
    rc = cli.main(["mcp-token", "create", "--name", "cli", "--scope", "read", "--scope", "memory", *folder])
    assert rc == 0
    assert "scopes: read, memory" in capsys.readouterr().out
    assert cli.main(["mcp-token", "create", "--name", "bad", "--scope", "memory", *folder]) == 1
    assert "memory scope needs the read scope" in capsys.readouterr().err


def test_tokens_are_unique_per_creation(engine: Engine) -> None:
    store = TokenStore(engine)
    a, b = store.create("a"), store.create("a")
    assert a.token != b.token
    assert a.info.token_id != b.info.token_id


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"scopes": []}, "at least one scope"),
        ({"scopes": ["read", "owner"]}, "unknown scope"),  # admin is a scope since P16.06
        ({"scopes": ["approve"]}, "unknown scope"),
        ({"projects": []}, "at least one project"),
        ({"projects": ["alpha", "nope"]}, "unknown project"),
    ],
)
def test_bad_requests_are_refused_and_nothing_is_stored(
    engine: Engine, kwargs: dict[str, Any], message: str
) -> None:
    store = TokenStore(engine)
    with pytest.raises(TokenError, match=message):
        store.create("x", **kwargs)
    assert store.list() == []


@pytest.mark.parametrize("name", ["", "   ", "a" * 81, "line\nbreak"])
def test_bad_names_are_refused(engine: Engine, name: str) -> None:
    with pytest.raises(TokenError, match="name"):
        TokenStore(engine).create(name)


def test_verify_returns_scopes_and_project_restriction(engine: Engine) -> None:
    store = TokenStore(engine)
    everything = store.create("all", scopes=["read"])
    restricted = store.create("consultant", scopes=["propose", "read"], projects=["beta", "alpha", "beta"])
    assert restricted.info.projects == ("alpha", "beta")
    got = store.verify(everything.token)
    assert isinstance(got, MiaAccessToken)
    assert (got.token, got.scopes, got.projects) == (everything.info.token_id, ["read"], None)
    got = store.verify(restricted.token)
    assert got is not None
    assert (got.scopes, got.projects) == (["read", "propose"], ["alpha", "beta"])
    tok = everything.token
    near = tok[:-1] + ("A" if tok[-1] != "A" else "B")
    for bad in ("", "mia_", tok + "x", near, hash_token(tok)):
        assert store.verify(bad) is None, bad


def test_revoke_is_final(engine: Engine) -> None:
    store = TokenStore(engine)
    issued = store.create("old")
    assert store.revoke(issued.info.token_id) is True
    assert store.revoke(issued.info.token_id) is False
    assert store.verify(issued.token) is None
    (info,) = store.list()
    assert not info.active
    assert info.revoked_at is not None
    with pytest.raises(TokenError, match="unknown token"):
        store.revoke("tok_missing")


# --- the running endpoint ----------------------------------------------------------------------------------


def _whoami() -> dict[str, Any]:
    """Test tool: what the server knows about the caller."""
    token = get_access_token()
    assert isinstance(token, MiaAccessToken)
    return {"token": token.token, "scopes": token.scopes, "projects": token.projects}


@pytest.fixture
def served(engine: Engine, data_dir: Path) -> Iterator[tuple[str, TokenStore]]:
    set_public_url(engine, f"https://{PUBLIC_HOST}")
    app = create_app(data_dir=data_dir)
    app.state.mcp_server.add_tool(_whoami, name="whoami")
    for url in _serve(app):
        yield url, TokenStore(engine)


def _call_whoami(base: str, token: str) -> dict[str, Any]:
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "whoami", "arguments": {}}}
    r = _post(base, call, **_bearer(token), **{"MCP-Protocol-Version": "2025-11-25"})
    assert r.status_code == 200, r.text
    return dict(r.json()["result"]["structuredContent"])


def test_issued_token_reaches_the_server_and_revocation_is_immediate(
    served: tuple[str, TokenStore],
) -> None:
    base, store = served
    issued = store.create("cli", scopes=["read"], projects=["alpha"])
    r = _post(base, INIT, **_bearer(issued.token))
    assert r.status_code == 200, r.text
    me = _call_whoami(base, issued.token)
    assert me == {"token": issued.info.token_id, "scopes": ["read"], "projects": ["alpha"]}
    assert issued.token not in json.dumps(me)
    r = _post(base, INIT, **_bearer(issued.token), Host=PUBLIC_HOST, Origin=f"https://{PUBLIC_HOST}")
    assert r.status_code == 200, r.text
    store.revoke(issued.info.token_id)
    assert _post(base, INIT, **_bearer(issued.token)).status_code == 401


def test_unauthenticated_is_401_in_every_configuration(served: tuple[str, TokenStore]) -> None:
    base, store = served

    def assert_401(headers: dict[str, str]) -> None:
        for method in ("POST", "GET", "DELETE"):
            r = httpx.request(
                method,
                f"{base}{MCP_PATH}",
                json=INIT if method == "POST" else None,
                headers={**MCP_HEADERS, **headers},
                timeout=10,
            )
            assert r.status_code == 401, (method, headers, r.status_code)
            assert r.headers["www-authenticate"].lower().startswith("bearer")

    bad_credentials: list[dict[str, str]] = [
        {},
        _bearer("wrong"),
        _bearer("mia_" + "A" * 43),
        {"Authorization": "Bearer"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
    ]
    for headers in bad_credentials:  # no token issued yet
        assert_401(headers)
    issued = store.create("live", scopes=["read", "propose"])
    revoked = store.create("gone")
    store.revoke(revoked.info.token_id)
    for headers in [
        *bad_credentials,
        _bearer(revoked.token),
        _bearer(hash_token(issued.token)),
        {"Authorization": f"Basic {issued.token}"},
        _bearer(issued.token.upper()),
    ]:
        assert_401(headers)
        assert_401({**headers, "Host": PUBLIC_HOST, "Origin": f"https://{PUBLIC_HOST}"})
        assert_401({**headers, "Host": "evil.example"})


# --- client snippets and CLI -------------------------------------------------------------------------------


def test_client_snippets_carry_endpoint_and_token() -> None:
    token = "mia_" + "Z" * 43
    assert endpoint_url(None) == LOCAL_ENDPOINT == "http://127.0.0.1:8790/mcp"
    url = endpoint_url(f"https://{PUBLIC_HOST}")
    assert url == f"https://{PUBLIC_HOST}/mcp"
    snippets = client_snippets(url, token)
    assert set(snippets) == {"claude_code", "cursor", "codex", "gemini_cli", "vscode"}
    assert snippets["claude_code"] == (
        f"claude mcp add --transport http mia {url} --header 'Authorization: Bearer {token}'"
    )
    cursor = json.loads(snippets["cursor"].split("\n", 1)[1])
    assert cursor == {"mcpServers": {"mia": {"url": url, "headers": {"Authorization": f"Bearer {token}"}}}}
    gemini = json.loads(snippets["gemini_cli"].split("\n", 1)[1])
    assert gemini["mcpServers"]["mia"] == {"httpUrl": url, "headers": {"Authorization": f"Bearer {token}"}}
    assert f'url = "{url}"' in snippets["codex"]
    assert 'bearer_token_env_var = "MIA_MCP_TOKEN"' in snippets["codex"]
    assert f"export MIA_MCP_TOKEN={token}" in snippets["codex"]


def test_client_snippets_carry_the_vs_code_line_the_setup_token_promised() -> None:
    """P25 review r1: the quick start sends a VS Code user from ``mia setup-token`` to the token page for the
    same ``code --add-mcp`` line with the agent's own token, so the token page's snippets carry it too."""
    token = "mia_" + "Z" * 43
    line = client_snippets(LOCAL_ENDPOINT, token)["vscode"]
    args = shlex.split(line)
    assert args[:2] == ["code", "--add-mcp"]
    assert len(args) == 3
    assert json.loads(args[2]) == {
        "name": "mia", "type": "http", "url": LOCAL_ENDPOINT, "headers": {"Authorization": f"Bearer {token}"},
    }  # fmt: skip
    assert cli.setup_client_snippets(LOCAL_ENDPOINT, token)["vscode"] == line


def test_client_snippets_parse_to_the_configurations_real_clients_accepted() -> None:
    """P3.16 (K4): the printed snippets parse to the shapes Claude Code and Codex CLI connected with."""
    token = "mia_" + "Z" * 43
    snippets = client_snippets(LOCAL_ENDPOINT, token)
    # Claude Code: the shell line is one `claude mcp add` call with the bearer header as a single argument.
    assert shlex.split(snippets["claude_code"]) == [
        "claude", "mcp", "add", "--transport", "http", "mia", LOCAL_ENDPOINT,
        "--header", f"Authorization: Bearer {token}",
    ]  # fmt: skip
    # Codex CLI: the config.toml part is valid TOML; the token stays out of the file (env var only).
    toml_part, profile = snippets["codex"].split("\n\n# shell profile\n")
    assert tomllib.loads(toml_part) == {
        "mcp_servers": {"mia": {"url": LOCAL_ENDPOINT, "bearer_token_env_var": "MIA_MCP_TOKEN"}}
    }
    assert token not in toml_part
    assert shlex.split(profile) == ["export", f"MIA_MCP_TOKEN={token}"]


def test_cli_prints_the_token_once_and_never_lists_it(
    engine: Engine, data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = cli.main(
        ["mcp-token", "create", "--name", "laptop", "--scope", "read", "--project", "alpha",
         "--data-dir", str(data_dir)]
    )  # fmt: skip
    out = capsys.readouterr().out
    assert rc == 0
    (token,) = [line for line in out.splitlines() if line.startswith("mia_")]
    assert TokenStore(engine).verify(token) is not None
    assert "claude mcp add --transport http mia http://127.0.0.1:8790/mcp" in out
    assert "projects: alpha" in out
    # P11.08 (R-02): without a public URL the loopback snippets say they work only on this machine.
    assert "only on this machine" in out
    assert "Settings" in out
    (info,) = TokenStore(engine).list()
    assert cli.main(["mcp-token", "list", "--data-dir", str(data_dir)]) == 0
    listing = capsys.readouterr().out
    assert info.token_id in listing
    assert token not in listing
    assert hash_token(token) not in listing
    assert cli.main(["mcp-token", "revoke", info.token_id, "--data-dir", str(data_dir)]) == 0
    assert TokenStore(engine).verify(token) is None
    assert cli.main(["mcp-token", "revoke", "tok_missing", "--data-dir", str(data_dir)]) == 1
    rc = cli.main(["mcp-token", "create", "--name", "x", "--project", "nope", "--data-dir", str(data_dir)])
    assert rc == 1


def test_cli_snippets_use_the_public_url_without_the_loopback_note(
    engine: Engine, data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    set_public_url(engine, "https://mia.example.test:8790")
    assert cli.main(["mcp-token", "create", "--name", "remote", "--data-dir", str(data_dir)]) == 0
    out = capsys.readouterr().out
    assert "claude mcp add --transport http mia https://mia.example.test:8790/mcp" in out
    assert "127.0.0.1" not in out
    assert "only on this machine" not in out


# --- P24.42: a token with an expiry from every create path -----------------------------------------------


def _iso_z(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_the_panel_creates_a_token_that_expires_after_the_chosen_days(data_dir: Path) -> None:
    """``POST /api/mcp/tokens`` takes ``expires_in_days`` (7, 30, 90 or 365): expires_at is the panel's
    clock plus that many days, and the verifier refuses the token from that moment on."""
    from fastapi.testclient import TestClient

    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
    from tests._admin_setup import setup_code

    moment = datetime.now(UTC).replace(microsecond=0)
    app = create_app()
    with TestClient(app) as client:
        password = "a panel password for the expiry test"  # noqa: S105 - a test password
        assert (
            client.post(
                "/api/auth/setup", json={"password": password, "code": setup_code(client)}
            ).status_code
            == 201
        )
        app.state.clock = lambda: moment
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        made = client.post(
            "/api/mcp/tokens",
            json={"name": "month", "scopes": ["read"], "expires_in_days": 30},
            headers=headers,
        )
        assert made.status_code == 201, made.text
        assert made.json()["info"]["expires_at"] == _iso_z(moment + timedelta(days=30))
        token = made.json()["token"]
        engine = app.state.state_engine
        just_before = moment + timedelta(days=30) - timedelta(seconds=1)
        assert TokenStore(engine, clock=lambda: just_before).verify(token) is not None
        assert TokenStore(engine, clock=lambda: moment + timedelta(days=30)).verify(token) is None

        for bad in (0, 400, -7, "30"):
            refused = client.post(
                "/api/mcp/tokens",
                json={"name": "bad", "scopes": ["read"], "expires_in_days": bad},
                headers=headers,
            )
            assert refused.status_code == 422, (bad, refused.text)
        for body in ({"name": "forever", "scopes": ["read"]}, {"name": "null", "expires_in_days": None}):
            kept = client.post("/api/mcp/tokens", json=body, headers=headers)
            assert kept.status_code == 201, kept.text
            assert kept.json()["info"]["expires_at"] is None
        assert sorted(t.name for t in TokenStore(engine).list()) == ["forever", "month", "null"]


def test_cli_creates_a_token_with_an_expiry(
    engine: Engine, data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = datetime.now(UTC).replace(microsecond=0)
    rc = cli.main(
        ["mcp-token", "create", "--name", "quarter", "--expires-in-days", "90", "--data-dir", str(data_dir)]
    )
    after = datetime.now(UTC)
    out = capsys.readouterr().out
    assert rc == 0
    (info,) = TokenStore(engine).list()
    assert info.expires_at is not None
    expires = datetime.strptime(info.expires_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert before + timedelta(days=90) <= expires <= after + timedelta(days=90)
    assert f"expires: {info.expires_at}" in out
    assert cli.main(["mcp-token", "create", "--name", "forever", "--data-dir", str(data_dir)]) == 0
    assert "expires: never" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exited:
        cli.main(
            ["mcp-token", "create", "--name", "x", "--expires-in-days", "45", "--data-dir", str(data_dir)]
        )
    assert exited.value.code == 2
    assert {t.name for t in TokenStore(engine).list()} == {"quarter", "forever"}


# --- P24.79: the local agent grant never holds propose or admin (U-02) -----------------------------------


@pytest.mark.parametrize("extra", ["propose", "admin"])
def test_the_local_agent_grant_refuses_propose_and_admin(engine: Engine, extra: str) -> None:
    """P24.79 sends an agent without propose to a token form the human confirms; the grant itself never
    widens, so no helper token can hold propose or admin (U-02, S-03)."""
    assert "propose" not in GRANT_SCOPES
    assert "admin" not in GRANT_SCOPES
    with pytest.raises(TokenError, match=f"{extra} is not offered"):
        grant_local_agent(engine, scopes=["read", extra], projects=None, session_id="sess")
    assert local_agent_grant(engine) is None  # nothing was stored


def test_a_helper_token_never_holds_propose_from_any_grant(engine: Engine) -> None:
    # setup still open, no grant: the setup principal (configure, secrets)
    issued = issue_helper_token(engine)
    assert not {"propose", "admin"} & set(issued.info.scopes)
    # every grant up to the widest one
    for scopes in (("read",), ("read", "sync", "memory"), GRANT_SCOPES):
        grant_local_agent(engine, scopes=scopes, projects=None, session_id="sess")
        helper = issue_helper_token(engine)
        assert set(helper.info.scopes) == set(scopes)
        assert not {"propose", "admin"} & set(helper.info.scopes)
        found = TokenStore(engine).verify(helper.token)
        assert found is not None
        assert not {"propose", "admin"} & set(found.scopes)


def test_helper_token_ids_start_hlp_and_other_tokens_tok(engine: Engine) -> None:
    """P24.80: a helper token's ID says it is the local agent's, so its calls stay attributable after the
    sweep removes the row; every other token keeps ``tok_``."""
    helper = issue_helper_token(engine)
    assert helper.info.token_id.startswith("hlp_")
    assert helper.info.kind == "helper"
    made = TokenStore(engine).create("laptop", scopes=["read"], kind="token")
    assert made.info.token_id.startswith("tok_")
