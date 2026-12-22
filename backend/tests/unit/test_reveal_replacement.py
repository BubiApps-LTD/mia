# SPDX-License-Identifier: AGPL-3.0-only

"""A replacement printed reveal link never hides a finished token reveal (P16.29).

Revision 0040 marks an unused ``pending`` link revision 0039 left as elicited (P16.28), so a client without
URL mode that polls after the upgrade gets a fresh printed link while the first one may still be on the
human's screen. Whichever of the two the human completes, the poll reports ``done``, and the other link is
used up with it, so one request never makes two active tokens.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from mia.app import create_app
from mia.mcp.server import apply_public_url
from mia.mcp.tokens import TokenStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.human_links import link_hash
from mia.state.schema import human_links
from mia.state.settings import set_public_url
from tests._admin_setup import setup_code

ORIGIN = "https://mia.example.test"
PASSWORD = "a panel password for the reveal test"  # noqa: S105 - a test password
TOOL = "mcp_token_create"
REQUEST = {"name": "printed agent", "scopes": ["read"]}


def _call(client: TestClient, token: str) -> dict[str, Any]:
    """One ``mcp_token_create`` call from a 2026 client that declares form mode only (no URL mode)."""
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "printed", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}},
    }
    reply = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": TOOL, "arguments": REQUEST, "_meta": meta},
        },
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": TOOL,
        },
    )
    assert reply.status_code == 200, reply.text
    result: dict[str, Any] = reply.json()["result"]
    assert result.get("isError") is not True, result
    content: dict[str, Any] = result["structuredContent"]
    return content


def _printed(client: TestClient, token: str) -> str:
    shown = _call(client, token)
    assert shown["outcome"] == "pending", shown
    link: str = shown["link"]
    assert link.startswith(f"{ORIGIN}/reveal/"), shown
    return link.rsplit("/", 1)[1]


@pytest.mark.parametrize("completed", ["original", "replacement"])
def test_a_replacement_printed_link_never_hides_a_finished_reveal(completed: str) -> None:
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        tokens = TokenStore(engine)
        admin = tokens.create("admin agent", scopes=["read", "admin"]).token
        before = {t.token_id for t in tokens.list()}

        original = _printed(client, admin)
        # revision 0040 on a link revision 0039 printed: unused and pending, so it counts as elicited
        with engine.begin() as conn:
            conn.execute(
                update(human_links).where(human_links.c.link_hash == link_hash(original)).values(elicited=1)
            )
        replacement = _printed(client, admin)
        assert replacement != original

        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        first, other = (original, replacement) if completed == "original" else (replacement, original)
        revealed = client.post(f"/api/reveal/{first}", json={"scopes": ["read"]}, headers=headers)
        assert revealed.status_code == 200, revealed.text

        polled = _call(client, admin)
        assert polled["outcome"] == "done", polled
        assert polled["link"] is None

        # the other link went with the finished step: its page is gone and it makes no second token
        assert client.get(f"/api/reveal/{other}").status_code == 404
        again = client.post(f"/api/reveal/{other}", json={"scopes": ["read"]}, headers=headers)
        assert again.status_code == 404, again.text
        made = [t for t in tokens.list() if t.token_id not in before and t.revoked_at is None]
        assert [t.name for t in made] == ["printed agent"]
        assert _call(client, admin)["outcome"] == "done"
