# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P2.12: the panel MCP tab API on the real app.

Tokens are created (name, scopes, all or selected projects) with the token and the client snippets shown
once (``no-store``), listed without the token or its hash (U-08), and revoked so that the next ``/mcp``
request with them gets 401 (S-03); the recent-calls view reads ``mcp_calls`` newest first with the token's
name and an optional token filter. Every route needs a session and every change a CSRF token.
"""

import io
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.mcp.audit import AuditLog
from mia.mcp.mcpb import build_mcpb
from mia.mcp.tokens import TokenStore, hash_token
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.projects import ProjectStore
from mia.state.settings import set_public_url
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _post(client: TestClient, path: str, body: object | None = None) -> Any:
    return client.post(path, json=body, headers=_csrf(client))


def _engine(client: TestClient) -> Any:
    return client.app.state.state_engine  # type: ignore[attr-defined]


def _mcp_status(client: TestClient, token: str) -> int:
    """The status of an MCP ``initialize`` with this bearer token (401 = refused)."""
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


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        store = ProjectStore(_engine(c))
        store.create_project("Run Club", project_id="p-run")
        store.create_project("Snap Notes", project_id="p-snap")
        yield c


def test_routes_need_a_session_and_csrf(data_dir: object) -> None:
    with TestClient(create_app()) as c:
        assert c.get("/api/mcp").status_code == 401
        assert c.get("/api/mcp/calls").status_code == 401
        assert c.post("/api/mcp/tokens", json={"name": "x"}).status_code == 401
        assert c.post("/api/mcp/tokens/tok_x/revoke").status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        assert c.post("/api/mcp/tokens", json={"name": "x"}).status_code == 403
        assert c.post("/api/mcp/tokens/tok_x/revoke").status_code == 403
        assert TokenStore(_engine(c)).list() == []


def test_the_tab_lists_the_endpoint_and_the_projects(client: TestClient) -> None:
    tab = client.get("/api/mcp").json()
    assert tab == {
        "endpoint": "http://127.0.0.1:8790/mcp",
        "public_url": None,
        "tokens": [],
        "projects": [
            {"project_id": "p-run", "name": "Run Club"},
            {"project_id": "p-snap", "name": "Snap Notes"},
        ],
        # P20.04: the token presets the create form offers, the same list as tokens_list and the CLI
        "presets": [
            {"id": "analyst", "label": "Analyst", "scopes": ["read", "sync", "memory"]},
            {
                "id": "setup",
                "label": "Set up MIA with my agent",
                "scopes": ["read", "sync", "memory", "configure", "secrets"],
            },
        ],
        "default_preset": "setup",
    }
    set_public_url(_engine(client), "https://mia.example")
    tab = client.get("/api/mcp").json()
    assert tab["endpoint"] == "https://mia.example/mcp"
    assert tab["public_url"] == "https://mia.example"


def test_a_token_is_created_shown_once_listed_without_secret_and_revoked(client: TestClient) -> None:
    created = _post(
        client, "/api/mcp/tokens", {"name": "laptop", "scopes": ["propose", "read"], "projects": ["p-snap"]}
    )
    assert created.status_code == 201
    assert created.headers["cache-control"] == "no-store"
    issued = created.json()
    token = issued["token"]
    assert token.startswith("mia_")
    info = issued["info"]
    assert info["name"] == "laptop"
    assert info["scopes"] == ["read", "propose"]
    assert info["projects"] == ["p-snap"]
    assert info["tables"] is None
    assert info["user_level_tables"] is True
    assert info["active"] is True
    assert set(issued["snippets"]) == {"claude_code", "cursor", "codex", "gemini_cli", "vscode"}
    assert token in issued["snippets"]["claude_code"]
    assert issued["endpoint"] == "http://127.0.0.1:8790/mcp"

    verified = TokenStore(_engine(client)).verify(token)
    assert verified is not None
    assert verified.scopes == ["read", "propose"]
    assert verified.projects == ["p-snap"]
    assert _mcp_status(client, token) != 401

    # the list never shows the token or its hash again (U-08)
    listing = client.get("/api/mcp")
    assert token not in listing.text
    assert hash_token(token) not in listing.text
    [listed] = listing.json()["tokens"]
    assert listed == info

    revoked = _post(client, f"/api/mcp/tokens/{info['token_id']}/revoke")
    assert revoked.status_code == 200
    [after] = revoked.json()["tokens"]
    assert after["active"] is False
    assert after["revoked_at"] is not None
    assert TokenStore(_engine(client)).verify(token) is None
    assert _mcp_status(client, token) == 401
    # revoking again is harmless; an unknown token is a 404
    assert _post(client, f"/api/mcp/tokens/{info['token_id']}/revoke").status_code == 200
    assert _post(client, "/api/mcp/tokens/tok_unknown/revoke").status_code == 404


def test_all_projects_is_the_default_and_bad_requests_are_refused(client: TestClient) -> None:
    issued = _post(client, "/api/mcp/tokens", {"name": "everything"}).json()
    assert issued["info"]["scopes"] == ["read"]
    assert issued["info"]["projects"] is None
    verified = TokenStore(_engine(client)).verify(issued["token"])
    assert verified is not None
    assert verified.projects is None

    limited = _post(
        client,
        "/api/mcp/tokens",
        {"name": "tables", "tables": ["core.ad_campaigns"], "user_level_tables": False},
    ).json()["info"]
    assert limited["tables"] == ["core.ad_campaigns"]
    assert limited["user_level_tables"] is False

    bad = [
        {"name": ""},
        {"name": "x", "scopes": []},
        {"name": "x", "scopes": ["approve"]},  # admin is a scope since P16.06 (ADR-0045); approve never is
        {"name": "x", "projects": []},
        {"name": "x", "projects": ["p-missing"]},
        {"name": "x", "tables": ["not a table"]},
        {"name": "x", "token": "mia_chosen"},
    ]
    for body in bad:
        response = _post(client, "/api/mcp/tokens", body)
        assert response.status_code == 422, body
    assert len(TokenStore(_engine(client)).list()) == 2


def test_recent_calls_newest_first_with_token_name_and_filter(client: TestClient) -> None:
    engine = _engine(client)
    store = TokenStore(engine)
    laptop = store.create("laptop").info.token_id
    ci = store.create("ci").info.token_id
    audit = AuditLog(engine)
    start = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)
    audit.record(tool="projects_list", arguments={}, token_id=laptop, duration_ms=12, called_at=start)
    audit.record(
        tool="sql_query",
        arguments={"project": "p-run", "sql": "SELECT 1"},
        token_id=ci,
        duration_ms=40,
        row_count=1,
        called_at=start + timedelta(minutes=1),
    )
    audit.record(
        tool="sql_query",
        arguments={"project": "p-snap", "sql": "SELECT x"},
        token_id=laptop,
        duration_ms=5,
        error="project p-snap is outside this token",
        called_at=start + timedelta(minutes=2),
    )

    calls = client.get("/api/mcp/calls").json()
    assert calls["limit"] == 50
    assert [(c["tool"], c["token_name"]) for c in calls["calls"]] == [
        ("sql_query", "laptop"),
        ("sql_query", "ci"),
        ("projects_list", "laptop"),
    ]
    newest = calls["calls"][0]
    assert newest["called_at"] == "2026-10-31T09:02:00Z"
    assert newest["error"] == "project p-snap is outside this token"
    assert '"sql": "SELECT x"' in newest["arguments"]
    assert calls["calls"][1]["row_count"] == 1

    # P24.97: the local agent's calls (setup token, a live helper, a swept helper) never fill the page
    helper = store.create("agent-header", kind="helper").info.token_id
    for n, token_id in enumerate((None, "setup", helper, "hlp_0123456789abcdef")):
        audit.record(
            tool="setup_status",
            arguments={},
            token_id=token_id,
            duration_ms=1,
            called_at=start + timedelta(minutes=3 + n),
        )
    others = client.get("/api/mcp/calls", params={"limit": 2, "without_local_agent": True}).json()["calls"]
    assert [c["token_id"] for c in others] == [None, laptop]
    everyone = client.get("/api/mcp/calls").json()["calls"]
    assert everyone[0]["token_id"].startswith("hlp_")  # unfiltered by default

    only_ci = client.get("/api/mcp/calls", params={"token_id": ci}).json()["calls"]
    assert [c["token_id"] for c in only_ci] == [ci]
    assert len(client.get("/api/mcp/calls", params={"limit": 1}).json()["calls"]) == 1
    assert client.get("/api/mcp/calls", params={"limit": 0}).status_code == 422
    assert client.get("/api/mcp/calls", params={"limit": 501}).status_code == 422


def test_the_claude_desktop_bundle_downloads_like_mia_mcp_bundle(client: TestClient, tmp_path: Path) -> None:
    """P13.21: the panel serves the same ``mia.mcpb`` as ``mia mcp-bundle``, behind the session, no token."""
    issued = TokenStore(_engine(client)).create("laptop", scopes=["read"])
    response = client.get("/api/mcp/bundle")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == 'attachment; filename="mia.mcpb"'
    assert response.content == build_mcpb(tmp_path / "cli.mcpb").read_bytes()
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        names = bundle.namelist()
        text = b"".join(bundle.read(name) for name in names)
    assert "manifest.json" in names
    assert issued.token.encode() not in text
    with TestClient(create_app()) as anonymous:
        assert anonymous.get("/api/mcp/bundle").status_code == 401
