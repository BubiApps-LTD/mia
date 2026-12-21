# SPDX-License-Identifier: AGPL-3.0-only

"""Scenario for P20.04: a token made with the form's defaults can set MIA up (X-25).

The panel's token form starts on the preset ``GET /api/mcp`` names as its default ("Set up MIA with my
agent": read, sync, memory, configure, secrets). A token created through ``POST /api/mcp/tokens`` with those
scopes drives ``McpAgent`` on the default loopback install: ``project_create`` with a non-ASCII name,
``app_add``, ``connection_create`` for RevenueCat in URL mode (``HumanBrowser`` types the fake key on MIA's
own page), then ``connection_test`` against the fake. The ``analyst`` preset (read, sync, memory) gets the
step-up answer for ``project_create`` (P16.07) and creates nothing. No request leaves the machine.
"""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.revenuecat.connector import RevenueCatConnector
from mia.connectors.revenuecat.fake import FakeRevenueCatApi
from mia.panel_api.security import CSRF_HEADER
from mia.state.projects import ProjectStore
from tests._admin_setup import setup_code
from tests.scenarios._mcp_agent import AGENT, CLIENT_HEADER, HumanBrowser, McpAgent, PageScript, Recorder

LOOPBACK = "http://127.0.0.1:8790"
PASSWORD = "a panel password for the preset scenario"  # noqa: S105 - a test password
RC_KEY = "sk_" + "Dp4Rq8Wm1Lz6Tt3Vx9Nc2Bd"  # synthetic
PROJECT_NAME = "Café Ödeme"
SETUP_SCOPES = ["read", "sync", "memory", "configure", "secrets"]
ANALYST_SCOPES = ["read", "sync", "memory"]


@pytest.fixture
def mia() -> Iterator[dict[str, Any]]:
    """The default install: loopback, no public URL, an admin password and no project yet."""
    app = create_app()
    app.state.source_connectors = {"revenuecat": RevenueCatConnector(transport=FakeRevenueCatApi())}
    recorder = Recorder(app)
    with TestClient(recorder, base_url=LOOPBACK) as client:
        setup = client.post(
            "/api/auth/setup",
            json={"password": PASSWORD, "code": setup_code(client)},
            headers={CLIENT_HEADER: "setup"},
        )
        assert setup.status_code == 201
        client.cookies.clear()  # the agent's client never holds a panel session
        yield {"app": app, "client": client, "recorder": recorder}


def _panel(client: TestClient) -> tuple[TestClient, dict[str, str]]:
    """The owner's signed-in browser and its CSRF header."""
    browser = TestClient(client.app, base_url=LOOPBACK, headers={"Origin": LOOPBACK})
    browser.portal = client.portal
    assert browser.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
    return browser, {CSRF_HEADER: browser.get("/api/auth/status").json()["csrf_token"]}


def _create_token(panel: TestClient, csrf: dict[str, str], name: str, scopes: list[str]) -> str:
    issued = panel.post(
        "/api/mcp/tokens",
        json={"name": name, "scopes": scopes, "projects": None, "user_level_tables": True},
        headers=csrf,
    )
    assert issued.status_code == 201, issued.text
    assert issued.json()["info"]["scopes"] == scopes
    return str(issued.json()["token"])


def _step_up(client: TestClient, token: str, name: str, arguments: dict[str, Any]) -> str:
    """A 2026-07-28 call without the tool's scope: HTTP 403 ``insufficient_scope`` before dispatch."""
    reply = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        headers={
            CLIENT_HEADER: AGENT,
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": name,
        },
    )
    assert reply.status_code == 403, (reply.status_code, reply.text)
    assert 'error="insufficient_scope"' in reply.headers["www-authenticate"]
    return reply.text


def test_default_preset_token_sets_up_a_project_and_a_source(mia: dict[str, Any]) -> None:
    client: TestClient = mia["client"]
    store = ProjectStore(mia["app"].state.state_engine)
    panel, csrf = _panel(client)

    # the presets come from GET /api/mcp; the form's default is the setup preset
    tab = panel.get("/api/mcp").json()
    presets = {p["id"]: p for p in tab["presets"]}
    assert tab["default_preset"] == "setup"
    assert presets["setup"]["label"] == "Set up MIA with my agent"
    assert presets["setup"]["scopes"] == SETUP_SCOPES
    assert presets["analyst"]["scopes"] == ANALYST_SCOPES
    for preset in presets.values():  # ad proposals and token management stay a deliberate tick
        assert "propose" not in preset["scopes"]
        assert "admin" not in preset["scopes"]
    default = presets[tab["default_preset"]]["scopes"]
    token = _create_token(panel, csrf, "Claude Desktop on this computer", default)

    # project_create with a non-ASCII name: stored and served as typed
    outputs: list[str] = []
    agent = McpAgent(client, token)
    made = agent.call("project_create", {"name": PROJECT_NAME})
    assert made.get("isError") is not True, made
    project = made["structuredContent"]["project_id"]
    assert made["structuredContent"]["name"] == PROJECT_NAME
    assert [p.name for p in store.snapshot().projects] == [PROJECT_NAME]

    # app_add
    added = agent.call(
        "app_add",
        {"project": project, "name": "Café App", "platform": "android", "package_name": "com.example.cafe"},
    )
    assert added.get("isError") is not True, added

    # connection_create in URL mode on loopback: the human types the fake key on MIA's page
    browser = HumanBrowser(client, {"credential": PageScript({"secret_key": RC_KEY})}, password=PASSWORD)
    agent = McpAgent(client, token, browser=browser)
    created = agent.call(
        "connection_create", {"project": project, "source": "revenuecat", "display_name": "RC Café"}
    )
    outputs += [json.dumps(r) for r in agent.rounds]
    [request] = agent.rounds[0]["inputRequests"].values()
    assert request["params"]["mode"] == "url"
    assert request["params"]["url"].startswith(f"{LOOPBACK}/connect/")
    assert created.get("isError") is not True, created
    done = created["structuredContent"]
    assert done["outcome"] == "saved_and_tested", done
    assert browser.submitted
    assert all(code == 200 for _, code in browser.submitted)

    # connection_test passes against the fake (the sync scope)
    tested = McpAgent(client, token).call(
        "connection_test", {"project": project, "connection": done["connection_id"]}
    )
    outputs.append(json.dumps(tested))
    assert tested.get("isError") is not True, tested

    # the analyst preset reads and syncs but cannot set MIA up: step-up, nothing created
    analyst = _create_token(panel, csrf, "Analyst", presets["analyst"]["scopes"])
    refusal = _step_up(client, analyst, "project_create", {"name": "Not created"})
    assert "configure" in refusal
    assert [p.name for p in store.snapshot().projects] == [PROJECT_NAME]

    assert mia["recorder"].api_calls(AGENT) == []
    for text in outputs:
        assert RC_KEY not in text
