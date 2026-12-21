# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P17.04: the agent creates a connection; the human enters its key on MIA's page.

Through ``McpAgent`` and ``HumanBrowser`` (P16.20), ``connection_create`` adds the connection without a key
and, in the same call, asks the human to open MIA's single-use credential page (URL elicitation). The browser
signs in and types the fake key; the agent's retry learns the outcome only:

- a RevenueCat (project-level) connection ends ``active``, owned by the project, with its key in the vault;
- a GitHub connection (account-level, all-projects token) ends ``active`` with ``credential_set: true``;
- the input schema has no secret field, and no key is in any MCP output or ``mcp_calls`` row;
- the agent never called ``/api/*``; a project token cannot add an account-level connection (U-09), and a
  token without ``secrets`` gets the connection and the name of ``connection_credential_link``.
"""

import json
import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from mia.app import create_app
from mia.connectors.github import GitHubApi
from mia.connectors.github.fake import FakeGitHubApi, FakeToken, repo
from mia.connectors.revenuecat.connector import RevenueCatConnector
from mia.connectors.revenuecat.fake import FakeRevenueCatApi
from mia.manage.connections import load_credential
from mia.mcp.server import apply_public_url
from mia.mcp.tokens import TokenStore
from mia.state import SqliteRecordStore
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.schema import mcp_calls
from mia.state.settings import set_public_url
from mia.vault import Vault
from tests._admin_setup import setup_code
from tests.scenarios._mcp_agent import (
    AGENT,
    CLIENT_HEADER,
    HumanBrowser,
    McpAgent,
    PageScript,
    Recorder,
)

ORIGIN = "https://mia.example.test"
PASSWORD = "a panel password for the scenario"  # noqa: S105 - a test password
RC_KEY = "sk_" + "Fk3yQ9wLm2Pz7Rt4Vx8Nc1Bd"  # synthetic
PAT = "github_pat_" + "11AAAAAAA0synthetic0token0for0the0scenario0only"  # synthetic
TOOL = "connection_create"
SECRET_FIELD = re.compile(r"secret|password|token|key|credential", re.I)


@pytest.fixture
def mia() -> Iterator[dict[str, Any]]:
    app = create_app()
    app.state.source_connectors = {"revenuecat": RevenueCatConnector(transport=FakeRevenueCatApi())}
    github = FakeGitHubApi(
        tokens={PAT: FakeToken("octo", [repo("acme/app")], expires="2027-03-31 00:00:00 UTC")}
    )
    app.state.github_api = GitHubApi(transport=github)
    recorder = Recorder(app)
    with TestClient(recorder, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        setup = client.post(
            "/api/auth/setup",
            json={"password": PASSWORD, "code": setup_code(client)},
            headers={CLIENT_HEADER: "setup"},
        )
        assert setup.status_code == 201
        client.cookies.clear()  # the agent's client never holds a panel session
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id="prj-a")
        store.create_project("Bravo", project_id="prj-b")
        tokens = TokenStore(engine)
        yield {
            "app": app,
            "client": client,
            "engine": engine,
            "store": store,
            "recorder": recorder,
            "project_agent": tokens.create("a", scopes=["configure", "secrets"], projects=["prj-a"]).token,
            "all_agent": tokens.create("all", scopes=["configure", "secrets"]).token,
            "configure_only": tokens.create("c", scopes=["configure"], projects=["prj-a"]).token,
            "reader": tokens.create("r", scopes=["read"], projects=["prj-a"]).token,
        }


def _browser(mia: dict[str, Any], values: dict[str, str]) -> HumanBrowser:
    return HumanBrowser(mia["client"], {"credential": PageScript(values)}, password=PASSWORD)


def _error(result: dict[str, Any]) -> str:
    assert result.get("isError") is True, result
    return " ".join(c["text"] for c in result["content"])


def test_connection_create_hands_the_key_to_the_page(mia: dict[str, Any]) -> None:
    client: TestClient = mia["client"]
    store: ProjectStore = mia["store"]
    vault = Vault(mia["app"].state.master_key.key, SqliteRecordStore(mia["engine"]))
    outputs: list[str] = []

    # the input schema carries no secret field (U-08): only project, source and display_name
    assert client.portal is not None
    tools = client.portal.call(mia["app"].state.mcp_server.list_tools)
    [listed] = [t for t in tools if t.name == TOOL]
    tool = listed.model_dump(by_alias=True)
    assert sorted(tool["inputSchema"]["properties"]) == ["display_name", "project", "source"]
    assert [p for p in tool["inputSchema"]["properties"] if SECRET_FIELD.search(p)] == []
    assert tool["annotations"]["readOnlyHint"] is False

    # RevenueCat (project-level): one call creates the connection and sends the human to the page
    rc_browser = _browser(mia, {"secret_key": RC_KEY})
    agent = McpAgent(client, mia["project_agent"], browser=rc_browser)
    result = agent.call(TOOL, {"project": "prj-a", "source": "revenuecat", "display_name": "RC Alpha"})
    outputs += [json.dumps(r) for r in agent.rounds]
    assert agent.rounds[0]["resultType"] == "input_required", agent.rounds[0]
    [request] = agent.rounds[0]["inputRequests"].values()
    assert request["params"]["mode"] == "url"
    assert request["params"]["url"].startswith(f"{ORIGIN}/connect/")
    assert result.get("isError") is not True, result
    done = result["structuredContent"]
    assert done["outcome"] == "saved_and_tested", done
    assert done["status"] == "active"
    assert done["level"] == "project"
    assert done["owner_project_id"] == "prj-a"
    assert done["credential_set"] is True
    assert "display_name" in json.dumps(done["untrusted"])
    rc_id = done["connection_id"]
    [saved] = [c for c in store.snapshot().connections if c.connection_id == rc_id]
    assert (saved.source, saved.status, saved.owner_project_id) == ("revenuecat", "active", "prj-a")
    assert load_credential(vault, rc_id) == {"secret_key": RC_KEY}
    assert [code for _, code in rc_browser.submitted] == [200]

    # GitHub (account-level): an all-projects token; the page tests the PAT on (fake) GitHub
    gh_browser = _browser(mia, {"token": PAT})
    agent = McpAgent(client, mia["all_agent"], browser=gh_browser)
    result = agent.call(TOOL, {"project": "prj-a", "source": "github", "display_name": "GitHub (acme)"})
    outputs += [json.dumps(r) for r in agent.rounds]
    done = result["structuredContent"]
    assert done["outcome"] == "saved_and_tested", done
    assert done["credential_set"] is True
    assert done["status"] == "active"
    assert (done["source"], done["level"], done["owner_project_id"]) == ("github", "account", None)
    gh_id = done["connection_id"]
    [gh] = [c for c in store.snapshot().connections if c.connection_id == gh_id]
    assert gh.status == "active"
    assert gh.expires_at is not None
    assert vault.exists(credential_record_id(gh_id))

    # U-09: a project token cannot add an account-level connection; nothing is created
    before = len(store.snapshot().connections)
    agent = McpAgent(client, mia["project_agent"], browser=_browser(mia, {"token": PAT}))
    refused = agent.call(TOOL, {"project": "prj-a", "source": "github", "display_name": "GitHub"})
    assert "all-projects token" in _error(refused)
    assert "may not use that project" in _error(
        agent.call(TOOL, {"project": "prj-b", "source": "revenuecat", "display_name": "RC Bravo"})
    )
    denied = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": TOOL,
                "arguments": {"project": "prj-a", "source": "revenuecat", "display_name": "RC"},
            },
        },
        headers={
            CLIENT_HEADER: AGENT,
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {mia['reader']}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": TOOL,
        },
    )
    assert "configure" in denied.text  # a read token lacks the scope
    assert len(store.snapshot().connections) == before

    # without the secrets scope: the connection is created and the result names the link tool
    plain = McpAgent(client, mia["configure_only"]).call(
        TOOL, {"project": "prj-a", "source": "revenuecat", "display_name": "RC later"}
    )
    outputs.append(json.dumps(plain))
    later = plain["structuredContent"]
    assert later["outcome"] == "not_entered"
    assert later["status"] == "untested"
    assert later["credential_set"] is False
    assert "connection_credential_link" in later["next_step"]

    # the agent spoke only MCP; no key is in any MCP output or audit row
    assert mia["recorder"].api_calls(AGENT) == []
    with mia["engine"].connect() as conn:
        rows = conn.execute(select(mcp_calls)).fetchall()
    assert TOOL in {r.tool for r in rows}
    outputs += [json.dumps([str(v) for v in r]) for r in rows]
    for text in outputs:
        assert RC_KEY not in text
        assert PAT not in text


# --- P20.02: credential and confirm links on a loopback install ------------------------------------------

LOOPBACK = "http://127.0.0.1:8790"
CONNECT_LINK = re.compile(r"http://127\.0\.0\.1:8790/connect/[A-Za-z0-9_-]+")
NON_ASCII_NAME = "Café Ödeme RC"


@pytest.fixture
def loopback() -> Iterator[dict[str, Any]]:
    """The default install: the panel on ``127.0.0.1:8790`` and no public URL in Settings."""
    app = create_app()
    app.state.source_connectors = {"revenuecat": RevenueCatConnector(transport=FakeRevenueCatApi())}
    recorder = Recorder(app)
    with TestClient(recorder, base_url=LOOPBACK) as client:
        engine = app.state.state_engine
        setup = client.post(
            "/api/auth/setup",
            json={"password": PASSWORD, "code": setup_code(client)},
            headers={CLIENT_HEADER: "setup"},
        )
        assert setup.status_code == 201
        client.cookies.clear()
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id="prj-a")
        tokens = TokenStore(engine)
        yield {
            "app": app,
            "client": client,
            "engine": engine,
            "store": store,
            "recorder": recorder,
            "project_agent": tokens.create("a", scopes=["configure", "secrets"], projects=["prj-a"]).token,
            "configure_only": tokens.create("c", scopes=["configure"], projects=["prj-a"]).token,
        }


def _url_request(result: dict[str, Any]) -> dict[str, Any]:
    assert result["resultType"] == "input_required", result
    [request] = result["inputRequests"].values()
    params: dict[str, Any] = request["params"]
    assert params["mode"] == "url"
    return params


def test_credential_link_works_on_a_loopback_install(loopback: dict[str, Any]) -> None:
    client: TestClient = loopback["client"]
    store: ProjectStore = loopback["store"]
    vault = Vault(loopback["app"].state.master_key.key, SqliteRecordStore(loopback["engine"]))
    outputs: list[str] = []

    # a connection without a key (a token without secrets), then the key link from a secrets token
    plain = McpAgent(client, loopback["configure_only"]).call(
        TOOL, {"project": "prj-a", "source": "revenuecat", "display_name": "RC later"}
    )
    connection = plain["structuredContent"]["connection_id"]
    browser = HumanBrowser(client, {"credential": PageScript({"secret_key": RC_KEY})}, password=PASSWORD)
    agent = McpAgent(client, loopback["project_agent"], browser=browser)
    result = agent.call(
        "connection_credential_link", {"project": "prj-a", "connection": connection, "purpose": "read"}
    )
    outputs += [json.dumps(r) for r in agent.rounds]
    asked = _url_request(agent.rounds[0])
    assert CONNECT_LINK.fullmatch(asked["url"]), asked["url"]
    assert "on the MIA host" in asked["message"]
    assert "ssh -L 8790:127.0.0.1:8790" in asked["message"]
    assert result.get("isError") is not True, result
    assert result["structuredContent"]["outcome"] == "saved_and_tested", result
    assert load_credential(vault, connection) == {"secret_key": RC_KEY}
    assert browser.submitted == [(f"/api/connect/{asked['url'].rsplit('/', 1)[1]}", 200)]

    # a browser without a panel session sees the sign-in, and the loopback sign-in cookie is not Secure
    stranger = TestClient(client.app, base_url=LOOPBACK, headers={"Origin": LOOPBACK})
    stranger.portal = client.portal
    assert stranger.get(f"/api/connect/{asked['url'].rsplit('/', 1)[1]}").status_code == 401
    login = stranger.post("/api/auth/login", json={"password": PASSWORD})
    assert login.status_code == 200, login.text
    cookie = login.headers["set-cookie"]
    assert "httponly" in cookie.lower()
    assert "secure" not in cookie.lower()

    # connection_create in URL mode asks for the key in the same call; the name never enters the URL
    browser = HumanBrowser(client, {"credential": PageScript({"secret_key": RC_KEY})}, password=PASSWORD)
    agent = McpAgent(client, loopback["project_agent"], browser=browser)
    made = agent.call(TOOL, {"project": "prj-a", "source": "revenuecat", "display_name": NON_ASCII_NAME})
    outputs += [json.dumps(r) for r in agent.rounds]
    asked = _url_request(agent.rounds[0])
    assert CONNECT_LINK.fullmatch(asked["url"]), asked["url"]
    assert asked["url"].isascii()
    assert "Caf" not in asked["url"]
    assert len(asked["url"].encode()) < 8 * 1024
    assert "on the MIA host" in asked["message"]
    done = made["structuredContent"]
    assert done["outcome"] == "saved_and_tested", done
    [saved] = [c for c in store.snapshot().connections if c.connection_id == done["connection_id"]]
    assert (saved.display_name, saved.status) == (NON_ASCII_NAME, "active")

    # without URL mode the result names the panel page and no longer blames a missing public URL
    no_url = McpAgent(client, loopback["project_agent"], url_mode=False).call(
        TOOL, {"project": "prj-a", "source": "revenuecat", "display_name": "RC no url"}
    )
    step = no_url["structuredContent"]["next_step"]
    assert "/connections/" in step
    assert "public URL" not in step

    assert loopback["recorder"].api_calls(AGENT) == []
    for text in outputs:
        assert RC_KEY not in text


def test_a_public_url_still_wins_and_drops_the_loopback_hint(mia: dict[str, Any]) -> None:
    agent = McpAgent(mia["client"], mia["project_agent"], browser=_browser(mia, {"secret_key": RC_KEY}))
    agent.call(TOOL, {"project": "prj-a", "source": "revenuecat", "display_name": "RC public"})
    asked = _url_request(agent.rounds[0])
    assert asked["url"].startswith(f"{ORIGIN}/connect/")
    assert "//connect" not in asked["url"]
    assert "on the MIA host" not in asked["message"]
    assert "ssh -L" not in asked["message"]
