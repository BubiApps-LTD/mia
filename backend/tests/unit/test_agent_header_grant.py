# SPDX-License-Identifier: AGPL-3.0-only

"""P21.08 (AS-5, ADR-0058): "Allow this agent", the local agent grant on the admin setup page, and its revoke.

The human allows the local helper agent once, on the admin setup page (``PUT /api/mcp/agent-grant`` under
the session that page signs in), with scopes no wider than the ``setup`` preset; ``propose`` and ``admin`` are
never offered. From then on ``mia agent-header`` mints tokens of exactly that grant, and never widens it.
The grant is listed by ``tokens_list`` and the Agents page; ``token_revoke`` of its ID stops the helper
(exit 1 once setup is complete) and every token minted from it.
Changing the grant narrows tokens already minted at once.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from mia import cli
from mia.app import create_app
from mia.mcp.tokens import (
    GRANT_SCOPES,
    SETUP_TOKEN_ID,
    MiaAccessToken,
    StateTokenVerifier,
    TokenStore,
    local_agent_grant,
)
from mia.panel_api.security import CSRF_HEADER
from mia.state.schema import mcp_tokens
from mia.vault import MASTER_KEY_PATH_ENV
from tests.scenarios._mcp_agent import HumanBrowser, McpAgent, PageScript

LOOPBACK = "http://127.0.0.1:8790"
PASSWORD = "an admin password typed on the setup page"  # noqa: S105 - a test password
PROJECT_NAME = "Café Ödeme"
REFUSED_AFTER_SETUP = "approve this agent on MIA's page first (setup is complete and no agent is approved)"
ANY_TOKEN = re.compile(r"mia_[A-Za-z0-9_-]{20,}")


def _helper(capsys: pytest.CaptureFixture[str]) -> str:
    assert cli.main(["agent-header"]) == 0
    out = capsys.readouterr()
    assert out.err == ""
    [line] = out.out.splitlines()
    value: str = json.loads(line)["Authorization"]
    return value.removeprefix("Bearer ")


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    assert result.get("isError") is not True, result
    content: dict[str, Any] = result["structuredContent"]
    return content


async def _verified(client: TestClient, token: str) -> MiaAccessToken | None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    found = await StateTokenVerifier(lambda: engine).verify_token(token)
    assert found is None or isinstance(found, MiaAccessToken)
    return found


def _grant_rows(client: TestClient) -> list[Any]:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    with engine.connect() as conn:
        return list(conn.execute(select(mcp_tokens).where(mcp_tokens.c.kind == "grant")).all())


@pytest.fixture
def fresh(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(MASTER_KEY_PATH_ENV, str(tmp_path / "secrets" / "mia_master_key"))
    assert cli.main(["init"]) == 0
    capsys.readouterr()


async def test_the_human_allows_the_local_agent_and_can_narrow_and_revoke_it(
    fresh: None, capsys: pytest.CaptureFixture[str]
) -> None:
    with TestClient(create_app(), base_url=LOOPBACK) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        setup = _helper(capsys)  # setup open, no grant: a setup-principal token
        agent = McpAgent(client, setup)
        _ok(agent.call("setup_step", {"step": "mode", "mode": "connect"}))
        project = _ok(agent.call("setup_step", {"step": "first_project", "name": PROJECT_NAME}))["state"][
            "project_id"
        ]
        assert project

        def access_step() -> tuple[bool, bool]:
            status = _ok(agent.call("setup_status", {}))
            [step] = [s for s in status["steps"] if s["step"] == "agent_access"]
            [item] = [c for c in status["checklist"] if c["id"] == "agent"]
            assert step["needs_human"] is True
            return step["done"], item["done"]

        assert access_step() == (False, False)  # P12.09: the helper's own setup token is not an allowed agent

        # (1) the human allows the agent on the admin setup page, narrowed: no secrets, one project
        granted = ["read", "memory", "configure"]
        browser = HumanBrowser(
            client,
            {"agent_grant": PageScript({"scopes": granted, "projects": [project]})},
            password=PASSWORD,
        )
        agent.browser = browser
        assert _ok(agent.call("setup_admin_link", {}))["outcome"] == "done"
        assert ("/api/mcp/agent-grant", 200) in browser.submitted
        grant = local_agent_grant(engine)
        assert grant is not None
        assert grant.scopes == ("read", "memory", "configure")
        assert grant.projects == (project,)
        assert access_step() == (True, True)
        [row] = _grant_rows(client)
        assert not re.fullmatch(r"[0-9a-f]{64}", row.token_hash)  # never a bearer's SHA-256

        minted = _helper(capsys)
        access = await _verified(client, minted)
        assert access is not None
        assert access.bootstrap is False
        assert access.scopes == granted
        assert access.projects == [project]
        # the helper never widens the grant: no scope it was not given, no other project
        assert "secrets" not in access.scopes
        assert "sync" not in access.scopes
        # the earlier setup-principal token still works while setup is open
        earlier = await _verified(client, setup)
        assert earlier is not None
        assert earlier.token_id == SETUP_TOKEN_ID

        # (3) the project's non-ASCII name is stored as typed and served escaped (JSON), never altered
        tab = browser._http.get("/api/mcp")
        assert tab.status_code == 200, tab.text
        assert "Caf\\u00e9 \\u00d6deme" in tab.text or PROJECT_NAME in tab.text
        body = tab.json()
        assert {"project_id": project, "name": PROJECT_NAME} in body["projects"]
        [listed] = [t for t in body["tokens"] if t["kind"] == "grant"]
        assert listed["token_id"] == grant.grant_id
        assert listed["scopes"] == granted
        assert listed["projects"] == [project]
        assert listed["active"] is True
        assert not ANY_TOKEN.search(json.dumps(listed))

        # setup completes: the setup-principal token dies, the grant token keeps working
        done = _ok(agent.call("setup_step", {"step": "complete"}))
        assert done["state"]["completed"] is True
        assert await _verified(client, setup) is None
        assert await _verified(client, minted) is not None

        # (5) narrowing the grant applies to the next call of a token already minted from it
        csrf = {CSRF_HEADER: browser._csrf()}
        narrowed = browser._http.put(
            "/api/mcp/agent-grant", json={"scopes": ["read"], "projects": [project]}, headers=csrf
        )
        assert narrowed.status_code == 200, narrowed.text
        again = await _verified(client, minted)
        assert again is not None
        assert again.scopes == ["read"]
        # granting wider again never widens a token beyond what it was minted with
        wider = browser._http.put("/api/mcp/agent-grant", json={"scopes": list(GRANT_SCOPES)}, headers=csrf)
        assert wider.status_code == 200, wider.text
        capped = await _verified(client, minted)
        assert capped is not None
        assert capped.scopes == granted
        assert capped.projects == [project]
        assert len(_grant_rows(client)) == 1  # one grant, changed in place

        # tokens_list lists the grant; (4) token_revoke accepts its ID and the next helper run exits 1
        admin = TokenStore(engine).create("owner", scopes=["admin"])
        owner = McpAgent(client, admin.token)
        listed_tools = _ok(owner.call("tokens_list", {}))
        [tool_grant] = [t for t in listed_tools["tokens"] if t["kind"] == "grant"]
        assert tool_grant["token_id"] == grant.grant_id
        revoked = _ok(owner.call("token_revoke", {"token_id": grant.grant_id}))
        assert revoked["changed"] is True
        assert revoked["token"]["kind"] == "grant"
        assert revoked["token"]["active"] is False
        assert local_agent_grant(engine) is None
        assert await _verified(client, minted) is None
        assert cli.main(["agent-header"]) == 1
        refused = capsys.readouterr()
        assert refused.out == ""
        assert refused.err.strip() == REFUSED_AFTER_SETUP

        # a new grant later revives none of the tokens minted from the revoked one
        renewed = browser._http.put("/api/mcp/agent-grant", json={"scopes": ["read"]}, headers=csrf)
        assert renewed.status_code == 200, renewed.text
        assert await _verified(client, minted) is None
        assert len(_grant_rows(client)) == 2


@pytest.mark.parametrize(
    "scopes",
    [["read", "propose"], ["admin"], ["read", "sync", "memory", "configure", "secrets", "admin"]],
)
def test_a_grant_with_propose_or_admin_is_refused_and_stores_nothing(
    fresh: None, capsys: pytest.CaptureFixture[str], scopes: list[str]
) -> None:
    with TestClient(create_app(), base_url=LOOPBACK) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        agent = McpAgent(client, _helper(capsys))
        browser = HumanBrowser(client, {}, password=PASSWORD)
        agent.browser = browser
        assert _ok(agent.call("setup_admin_link", {}))["outcome"] == "done"
        csrf = {CSRF_HEADER: browser._csrf()}

        # (2) propose or admin: 422, nothing stored
        refused = browser._http.put("/api/mcp/agent-grant", json={"scopes": scopes}, headers=csrf)
        assert refused.status_code == 422, refused.text
        assert "not offered" in refused.text
        assert local_agent_grant(engine) is None
        assert _grant_rows(client) == []
        # a scope that does not exist and no scope at all are refused too
        for bad in (["approve"], []):
            reply = browser._http.put("/api/mcp/agent-grant", json={"scopes": bad}, headers=csrf)
            assert reply.status_code == 422, reply.text
        assert _grant_rows(client) == []

        # only the panel session reaches the route: no session is 401, no CSRF is 403
        anonymous = TestClient(client.app, base_url=LOOPBACK)
        anonymous.portal = client.portal
        assert anonymous.put("/api/mcp/agent-grant", json={"scopes": ["read"]}).status_code == 401
        assert browser._http.put("/api/mcp/agent-grant", json={"scopes": ["read"]}).status_code == 403
        assert _grant_rows(client) == []


async def test_a_helper_token_minted_while_its_grant_is_revoked_never_comes_back(data_dir: Path) -> None:
    """P21 review r1: the helper read grant A, the owner revoked A (and every token minted from it), then the
    helper inserted its token. Nothing named A on that token, so a later grant B made it valid again. The
    grant is now read in the transaction that inserts the token: a revoked grant mints nothing."""
    from mia.mcp import tokens
    from mia.mcp.tokens import HelperRefusedError, grant_local_agent, issue_helper_token
    from mia.state import open_state, state_path
    from mia.state.settings import set_setting
    from mia.state.setup import COMPLETED_KEY

    engine = open_state(state_path(data_dir))
    try:
        set_setting(engine, COMPLETED_KEY, "2026-12-22T00:00:00Z")
        first = grant_local_agent(engine, scopes=["read"], projects=None, session_id="s1")
        store = TokenStore(engine)
        real = tokens.local_agent_grant

        def read_then_revoke(e: Any) -> Any:
            found = real(e)
            store.revoke(first.grant_id)  # the owner's revoke lands between the read and the insert
            return found

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(tokens, "local_agent_grant", read_then_revoke)
            try:
                issued = issue_helper_token(engine)
            except HelperRefusedError:
                issued = None
        grant_local_agent(engine, scopes=["read"], projects=None, session_id="s2")
        if issued is not None:
            found = await StateTokenVerifier(lambda: engine).verify_token(issued.token)
            assert found is None, "a token minted under the revoked grant is valid under the new one"
    finally:
        engine.dispose()


async def test_setup_phase_helper_calls_are_the_same_local_agent_as_after_the_grant(
    fresh: None, capsys: pytest.CaptureFixture[str]
) -> None:
    """P24.96: a setup-principal helper token is admitted as the bootstrap principal, but its calls are the
    local agent's: the audit keeps the helper's own ID, so Home and Activity count one agent, "Local agent
    (agent-header)", before and after the grant, never a second agent named "Agent"."""
    from mia.manage.activity import ActivityFilters, activity_page

    with TestClient(create_app(), base_url=LOOPBACK) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        setup = _helper(capsys)  # setup open, no grant: a setup-principal token
        agent = McpAgent(client, setup)
        _ok(agent.call("setup_step", {"step": "mode", "mode": "connect"}))
        project = _ok(agent.call("setup_step", {"step": "first_project", "name": PROJECT_NAME}))["state"][
            "project_id"
        ]
        browser = HumanBrowser(
            client,
            {"agent_grant": PageScript({"scopes": ["read", "configure"], "projects": None})},
            password=PASSWORD,
        )
        agent.browser = browser
        assert _ok(agent.call("setup_admin_link", {}))["outcome"] == "done"
        _ok(McpAgent(client, _helper(capsys)).call("projects_list", {}))

        agents = activity_page(engine, filters=ActivityFilters(kind="agent")).events
        assert agents, "no agent session recorded"
        assert {(e.actor, e.token_id) for e in agents} == {("Local agent (agent-header)", "local_agent")}
        assert project
