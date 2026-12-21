# SPDX-License-Identifier: AGPL-3.0-only

"""Scenario for P20.03: an install published on host port 8791 says 8791 everywhere (AS-3, AS-4, C-06).

``docker run -p 127.0.0.1:8791:8790 -e MIA_LOCAL_URL=http://127.0.0.1:8791`` (or compose with
``MIA_PORT=8791``): the container still listens on 8790, but the human's browser and the agent's client reach
MIA on 8791. Every link (``human_step_link``, the loopback credential link), every client line (``GET
/api/mcp``, ``POST /api/mcp/tokens``), ``setup_status``, ``settings_get``, the Settings page and the 421 hint
name 8791 and never the default port. ``local_url`` is read-only: neither the panel nor MCP can change it.
"""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.revenuecat.connector import RevenueCatConnector
from mia.connectors.revenuecat.fake import FakeRevenueCatApi
from mia.mcp.tokens import LOCAL_URL_ENV, TokenStore
from mia.panel_api.security import CSRF_HEADER
from mia.state.projects import ProjectStore
from tests._admin_setup import setup_code
from tests.scenarios._mcp_agent import AGENT, CLIENT_HEADER, HumanBrowser, McpAgent, PageScript, Recorder

LOCAL = "http://127.0.0.1:8791"
DEFAULT_PORT_TEXT = ":8790"
PASSWORD = "a panel password for the port scenario"  # noqa: S105 - a test password
RC_KEY = "sk_" + "Pq7Wm2Lz9Rt4Vx8Nc1Bd3Fk6"  # synthetic


@pytest.fixture
def moved(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    monkeypatch.setenv(LOCAL_URL_ENV, LOCAL + "/")
    app = create_app()
    app.state.source_connectors = {"revenuecat": RevenueCatConnector(transport=FakeRevenueCatApi())}
    recorder = Recorder(app)
    with TestClient(recorder, base_url=LOCAL) as client:
        engine = app.state.state_engine
        setup = client.post(
            "/api/auth/setup",
            json={"password": PASSWORD, "code": setup_code(client)},
            headers={CLIENT_HEADER: "setup"},
        )
        assert setup.status_code == 201
        client.cookies.clear()
        ProjectStore(engine).create_project("Alpha", project_id="prj-a")
        tokens = TokenStore(engine)
        yield {
            "app": app,
            "client": client,
            "recorder": recorder,
            "admin": tokens.create("ops", scopes=["read", "configure", "secrets", "admin"]).token,
        }


def _panel(client: TestClient) -> TestClient:
    """A signed-in browser on the moved origin."""
    browser = TestClient(client.app, base_url=LOCAL, headers={"Origin": LOCAL}, follow_redirects=False)
    browser.portal = client.portal
    assert browser.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
    return browser


def _says_8791(text: str) -> None:
    assert "127.0.0.1:8791" in text, text
    assert DEFAULT_PORT_TEXT not in text, text


def test_every_link_client_line_and_hint_names_the_published_port(moved: dict[str, Any]) -> None:
    client: TestClient = moved["client"]
    token: str = moved["admin"]

    # human_step_link (no URL mode: the URL comes back as text)
    step = McpAgent(client, token, url_mode=False).call("human_step_link", {"step": "security"})
    assert step["structuredContent"]["url"] == f"{LOCAL}/settings/security"
    _says_8791(json.dumps(step))

    # the loopback credential link opens on 8791, and the tunnel hint forwards 8791
    browser = HumanBrowser(client, {"credential": PageScript({"secret_key": RC_KEY})}, password=PASSWORD)
    agent = McpAgent(client, token, browser=browser)
    made = agent.call(
        "connection_create", {"project": "prj-a", "source": "revenuecat", "display_name": "RC moved"}
    )
    [request] = agent.rounds[0]["inputRequests"].values()
    assert request["params"]["url"].startswith(f"{LOCAL}/connect/")
    assert "ssh -L 8791:127.0.0.1:8791" in request["params"]["message"]
    _says_8791(json.dumps(request))
    assert made["structuredContent"]["outcome"] == "saved_and_tested", made
    assert browser.opened == [request["params"]["url"]]

    # setup_status names where the human opens a panel page
    status = McpAgent(client, token).call("setup_status", {})
    assert status["structuredContent"]["panel_url"] == LOCAL
    assert status["structuredContent"]["untrusted"]["fields"] == ["panel_url"]
    _says_8791(json.dumps(status["structuredContent"]["panel_url"]))

    # settings_get carries the read-only local_url and an MCP endpoint on 8791
    settings = McpAgent(client, token).call("settings_get", {})["structuredContent"]
    assert settings["public_url"]["local_url"] == LOCAL
    assert settings["public_url"]["mcp_endpoint"] == f"{LOCAL}/mcp"

    # the panel: the Agents tab, a new token's client lines and the Settings page
    panel = _panel(client)
    csrf = {CSRF_HEADER: panel.get("/api/auth/status").json()["csrf_token"]}
    tab = panel.get("/api/mcp").json()
    assert tab["endpoint"] == f"{LOCAL}/mcp"
    issued = panel.post("/api/mcp/tokens", json={"name": "laptop", "scopes": ["read"]}, headers=csrf)
    assert issued.status_code == 201, issued.text
    assert issued.json()["endpoint"] == f"{LOCAL}/mcp"
    for snippet in issued.json()["snippets"].values():
        _says_8791(snippet)
    page = panel.get("/api/settings").json()["public_url"]
    assert page == {"public_url": None, "mcp_endpoint": f"{LOCAL}/mcp", "local_url": LOCAL}
    # read-only: the panel refuses to set it, and settings_set has no such field
    refused = panel.put(
        "/api/settings/public-url",
        json={"public_url": None, "local_url": "http://127.0.0.1:9999"},
        headers=csrf,
    )
    assert refused.status_code == 422
    assert panel.get("/api/settings").json()["public_url"]["local_url"] == LOCAL

    # the 421 for a host name MIA does not serve names the loopback endpoint on 8791
    reply = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            CLIENT_HEADER: AGENT,
            "Host": "mia.tailnet.test",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
        },
    )
    assert reply.status_code == 421, reply.text
    assert f"{LOCAL}/mcp" in reply.text
    assert DEFAULT_PORT_TEXT not in reply.text

    assert moved["recorder"].api_calls(AGENT) == []
