# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P16.20: the scenario harness drives MIA only through MCP and a test browser.

A test tool asks ``need_url`` (P16.09) for a single-use probe page that records a posted value. The
``McpAgent`` declares URL elicitation, hands the request to a ``HumanBrowser`` (its own cookie jar, the panel
sign-in, the form from its script) and retries with the returned ``requestState``:

- the tool's final result reports the outcome the page recorded;
- the browser posted exactly once, and only the browser called ``/api/*``: the agent called ``/mcp`` only;
- with URL mode off (P16.10, M32 option 1), the tool prints a single-use link; the human opens it in the
  browser (sign-in first), the agent's next call learns the outcome only and never sees the link again.
"""

from collections.abc import Iterator
from typing import Annotated, Any

import pytest
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from mcp.server.mcpserver import Context
from mcp.types import InputRequiredResult
from pydantic import BaseModel
from sqlalchemy import Engine

from mia.app import create_app
from mia.mcp.elicit import PrintedLink, asked_link, earlier_link, need_url
from mia.mcp.server import MiaMCPServer, apply_public_url
from mia.mcp.tokens import TokenStore
from mia.panel_api.auth import require_session
from mia.state.human_links import HumanLinkStore
from mia.state.settings import set_public_url
from tests._admin_setup import setup_code
from tests.scenarios._mcp_agent import (
    AGENT,
    BROWSER,
    CLIENT_HEADER,
    HumanBrowser,
    McpAgent,
    PageScript,
    Recorder,
)

ORIGIN = "https://mia.example.test"
PASSWORD = "a panel password for the harness"  # noqa: S105 - a test password
TOOL = "harness_probe"
PANEL_PAGE = "/probe"


class ProbeResult(BaseModel):
    provenance: str
    outcome: str
    link: str | None = None


class ProbeForm(BaseModel):
    fields: list[str]


def _probe_page(app: Any, posted: list[str]) -> None:
    """The page a test tool sends the human to: public shell, form and submit behind the panel session."""
    shell = APIRouter()
    api = APIRouter(prefix="/api/probe", dependencies=[Depends(require_session)])
    link_id_param = Annotated[str, Path(min_length=16, max_length=128)]

    @shell.get("/probe/{link_id}", response_class=HTMLResponse)
    async def probe_shell(link_id: link_id_param) -> str:
        return "<!doctype html><title>MIA</title><p>Sign in to MIA to continue.</p>"

    @api.get("/{link_id}")
    async def probe_form(link_id: link_id_param, request: Request) -> ProbeForm:
        if HumanLinkStore(request.app.state.state_engine).live(link_id, purpose="confirm") is None:
            raise HTTPException(404, "this link is unknown, used or expired")
        return ProbeForm(fields=["colour"])

    @api.post("/{link_id}")
    async def probe_submit(link_id: link_id_param, body: dict[str, Any], request: Request) -> dict[str, str]:
        links = HumanLinkStore(request.app.state.state_engine)
        if links.consume(link_id, purpose="confirm") is None:
            raise HTTPException(404, "this link is unknown, used or expired")
        posted.append(str(body["values"]["colour"]))
        links.record_outcome(link_id, "done")
        return {"outcome": "done"}

    # before the SPA's catch-all, if one is mounted
    app.router.routes[0:0] = [*shell.routes, *api.routes]


def _probe_tool(app: Any) -> None:
    engine: Engine = app.state.state_engine
    server: MiaMCPServer = app.state.mcp_server

    @server.tool(name=TOOL)
    def harness_probe(ctx: Context[Any, Any]) -> ProbeResult | InputRequiredResult:
        links = HumanLinkStore(engine)
        asked = asked_link(ctx)
        if asked is not None:
            outcome = str(links.outcome(asked))
            return ProbeResult(provenance="provenance: the probe page's link", outcome=outcome)
        earlier = earlier_link(ctx, engine, purposes=("confirm",), principal="harness", subject=None)
        if earlier is not None:
            return ProbeResult(provenance="provenance: the probe page's link", outcome=earlier.outcome)
        link = links.create("confirm", principal="harness")
        asked_human = need_url(
            ctx,
            f"{ORIGIN}/probe/{link.link_id}",
            "Open MIA's page to pick a colour.",
            link_id=link.link_id,
            purpose="confirm",
            panel_page=PANEL_PAGE,
            expires_at=link.expires_at,
        )
        if isinstance(asked_human, PrintedLink):
            return ProbeResult(
                provenance="provenance: the probe page's link", outcome="pending", link=asked_human.link
            )
        return asked_human


@pytest.fixture
def harness() -> Iterator[dict[str, Any]]:
    app = create_app()
    posted: list[str] = []
    _probe_page(app, posted)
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
        _probe_tool(app)
        token = TokenStore(engine).create("scenario agent", scopes=["read"]).token
        browser = HumanBrowser(client, {"confirm": PageScript({"colour": "blue"})}, password=PASSWORD)
        yield {"client": client, "token": token, "browser": browser, "recorder": recorder, "posted": posted}


def test_harness_completes_a_url_page_and_retries(harness: dict[str, Any]) -> None:
    recorder: Recorder = harness["recorder"]
    browser: HumanBrowser = harness["browser"]
    agent = McpAgent(harness["client"], harness["token"], browser=browser)

    result = agent.call(TOOL, {})

    # the final result reports the outcome the page recorded, after one ask and one retry
    assert result.get("isError") is not True, result
    assert result["structuredContent"]["outcome"] == "done", result
    assert agent.rounds[0].get("resultType") == "input_required"
    assert len(agent.rounds) == 2
    # the browser opened the page once, signed in and posted once
    assert len(browser.opened) == 1
    assert browser.opened[0].startswith(f"{ORIGIN}/probe/")
    assert harness["posted"] == ["blue"]
    assert [code for _, code in browser.submitted] == [200]
    assert "/api/auth/login" in recorder.calls[BROWSER]
    # the agent spoke only MCP and holds no panel session
    assert set(recorder.calls[AGENT]) == {"/mcp"}
    assert recorder.api_calls(AGENT) == []
    assert not harness["client"].cookies


def test_without_url_mode_the_human_follows_a_printed_link(harness: dict[str, Any]) -> None:
    recorder: Recorder = harness["recorder"]
    browser: HumanBrowser = harness["browser"]
    agent = McpAgent(harness["client"], harness["token"], browser=browser, url_mode=False)

    # P16.10 (M32 option 1): an ordinary result carrying the single-use link, no input request
    printed = agent.call(TOOL, {})
    assert printed.get("isError") is not True, printed
    assert printed.get("resultType") != "input_required"
    link = printed["structuredContent"]["link"]
    assert link.startswith(f"{ORIGIN}/probe/"), printed
    assert browser.opened == []

    # the agent shows it; the human opens it, signs in to MIA and submits once
    browser.open_url("confirm", link)
    assert harness["posted"] == ["blue"]
    assert "/api/auth/login" in recorder.calls[BROWSER]

    # the next call learns the outcome only, and the link is never repeated
    heard = agent.call(TOOL, {})
    assert heard["structuredContent"] == {
        "provenance": "provenance: the probe page's link",
        "outcome": "done",
        "link": None,
    }, heard
    assert recorder.api_calls(AGENT) == []
    assert set(recorder.calls[AGENT]) == {"/mcp"}
