# SPDX-License-Identifier: AGPL-3.0-only

"""scn_mcp_only_setup (P17.32, J-01 agent-first path): zero install to the first answer over MCP only.

With fake providers only, an agent takes a fresh install to an answered question; nobody calls the panel API
for it. The human only completes MIA's single-use pages in ``HumanBrowser``:

1. ``mia init`` on a temp folder (no token printed), then ``mia setup-token``; the bootstrap token is read
   from that command's stdout (M33 option 2, ADR-0058).
2. The agent reads ``mia://guide/setup``, then ``setup_status``.
3. ``setup_admin_link``: the browser sets the admin password, downloads and confirms the key backup.
4. ``setup_step(mode=connect)``, ``setup_step(first_project)``, ``app_add`` with an App Store link.
5. ``sources_catalog``, ``connection_create(source=revenuecat)``: the browser types the fake key on the
   credential page; the outcome is ``saved_and_tested``.
6. ``connection_test``, ``connection_discover``: the project-only key's passed test already bound the part it
   reaches to the project (P24.30), so ``bindings_set(add)`` changes nothing and answers the binding.
7. ``mcp_token_create``: the browser confirms the scopes on the reveal page and reads the token; the test
   configures a second ``McpAgent`` with it (as a person sets it in the client configuration, never in chat).
   ``setup_step(complete)``; the bootstrap token now gets 401.
8. With the new token: ``sync_request``, polling ``sync_status`` until the job's data is published.
9. ``sql_query`` on a core relation returns rows, provenance first.

The recorder asserts the agent clients never called ``/api/*``; no secret (fake key, admin password, master
key, tokens) appears in any MCP output, ``mcp_calls`` row or log line.
"""

import json
import logging
import re
import socket
import time
from collections.abc import Iterator
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from mia import cli
from mia.app import create_app
from mia.connectors.pulls import ConnectionPulls
from mia.connectors.revenuecat.connector import RevenueCatConnector
from mia.connectors.revenuecat.fake import FakeRevenueCatApi
from mia.state.schema import mcp_calls
from mia.vault import MASTER_KEY_PATH_ENV
from tests.scenarios._mcp_agent import AGENT, CLIENT_HEADER, HumanBrowser, McpAgent, PageScript, Recorder

LOOPBACK = "http://127.0.0.1:8790"
PASSWORD = "an admin password typed on the setup page"  # noqa: S105 - a test password
RC_KEY = "sk_" + "Mq3Zt8Wn5Lc1Vr7Xb4Kd9Hs2"  # synthetic
RC_PROJECT = "proj1ab2c3d4"  # the fake RevenueCat API's project
PRINTED = re.compile(r"^MIA setup token: (mia_setup_[A-Za-z0-9_-]{43})$", re.MULTILINE)
TOKEN_SHAPE = re.compile(r"mia_[A-Za-z0-9_-]{20,}")
APP_STORE_LINK = "https://apps.apple.com/fr/app/caf%C3%A9-journal/id1500000001"


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    assert result.get("isError") is not True, result
    content: dict[str, Any] = result["structuredContent"]
    return content


def _wait(predicate: Any, seconds: float = 300) -> Any:
    """Polls until ``predicate`` returns a truthy value; the deadline only bounds a hang."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = predicate()
        if found:
            return found
        time.sleep(0.1)
    raise AssertionError("the scheduler did not get there in time")


@pytest.fixture
def fresh(
    data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> dict[str, Any]:
    """Step 1: ``mia init`` (prints no token), then ``mia setup-token``, whose stdout gives the token."""
    monkeypatch.setenv(MASTER_KEY_PATH_ENV, str(tmp_path / "secrets" / "mia_master_key"))
    monkeypatch.setattr("mia.app.SCHEDULER_POLL", timedelta(milliseconds=50))
    assert cli.main(["init"]) == 0
    init = capsys.readouterr()
    assert "mia_setup_" not in init.out + init.err
    assert cli.main(["setup-token"]) == 0
    printed = capsys.readouterr()
    [token] = PRINTED.findall(printed.out)
    assert "mia_setup_" not in printed.err
    return {"setup_token": token, "outputs": [init.out, init.err, printed.err]}


@pytest.fixture
def site(fresh: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """The app with its scheduler on; the card, the test and the writer's pulls all reach the fake API."""
    fake = FakeRevenueCatApi()
    outbound: list[object] = []
    connect = socket.socket.connect

    def no_egress(sock: socket.socket, address: Any) -> None:  # fake providers only: no request leaves
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            outbound.append(address)
            raise OSError("the scenario reaches no network")
        connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", no_egress)
    monkeypatch.setattr("mia.app.ConnectionPulls", partial(ConnectionPulls, transport=fake))
    app = create_app(scheduler=True)
    app.state.source_connectors = {"revenuecat": RevenueCatConnector(transport=fake)}
    recorder = Recorder(app)
    with TestClient(recorder, base_url=LOOPBACK) as client:
        yield {"app": app, "client": client, "recorder": recorder, "outbound": outbound, **fresh}


def test_scn_mcp_only_setup(site: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    client: TestClient = site["client"]
    engine = site["app"].state.state_engine
    setup_token: str = site["setup_token"]
    browser = HumanBrowser(client, {"credential": PageScript({"secret_key": RC_KEY})}, password=PASSWORD)
    agent = McpAgent(client, setup_token, browser=browser)

    # 2. the setup guide, then setup_status: nothing is set up yet
    guide = agent.read_resource("mia://guide/setup")
    assert "setup_admin_link" in guide, guide
    status = _ok(agent.call("setup_status", {}))
    assert status["auth"]["password_set"] is False, status

    # 3. the human sets the admin password and confirms the key backup on MIA's single-use page
    admin = _ok(agent.call("setup_admin_link", {}))
    assert admin["outcome"] == "done", admin
    [admin_url] = [u for u in browser.opened if "/admin-setup/" in u]
    assert admin_url.startswith(f"{LOOPBACK}/admin-setup/")
    assert len(browser.key_backup) == 1
    master_key: bytes = browser.key_backup[0]
    assert master_key == site["app"].state.master_key.key.material()

    # 4. the connect path, the first project and its app from an App Store link
    _ok(agent.call("setup_step", {"step": "mode", "mode": "connect"}))
    first = _ok(agent.call("setup_step", {"step": "first_project", "name": "Café Ödeme"}))
    project = first["state"]["project_id"]
    assert project
    added = _ok(
        agent.call(
            "app_add",
            {
                "project": project,
                "name": "Café Ödeme",
                "platform": "ios",
                "store_link": APP_STORE_LINK,
                "bundle_id": "com.example.cafe",
            },
        )
    )
    assert [a["name"] for a in added["apps"]] == ["Café Ödeme"]

    # 5. the source card, then the connection: the human types the fake key on MIA's credential page
    catalog = _ok(agent.call("sources_catalog", {"project": project}))
    assert "revenuecat" in json.dumps(catalog)
    created = _ok(
        agent.call("connection_create", {"project": project, "source": "revenuecat", "display_name": "RC"})
    )
    assert created["outcome"] == "saved_and_tested", created
    connection = created["connection_id"]
    assert any("/connect/" in u for u in browser.opened)

    # 6. test and discover: the passed test bound the RevenueCat project the key reaches to its owner, the
    # MIA project (P24.30); an agent that still marks it, as before P24.30, gets the binding and no error
    tested = _ok(agent.call("connection_test", {"project": project, "connection": connection}))
    assert tested["ok"] is True, tested
    found = _ok(agent.call("connection_discover", {"project": project, "connection": connection}))
    [part] = [p for p in found["parts"] if p["selector_value"] == RC_PROJECT]
    assert part["project_id"] == project, part
    bound = _ok(
        agent.call(
            "bindings_set",
            {
                "project": project,
                "connection": connection,
                "op": "add",
                "selector_type": part["selector_type"],
                "selector_value": RC_PROJECT,
            },
        )
    )
    assert bound["changed"] is False, bound
    assert bound["bindings"] == [
        {"selector_type": part["selector_type"], "selector_value": RC_PROJECT, "method": "auto"}
    ], bound

    # 7. a new agent token, shown once on the reveal page; the human puts it in the client configuration
    made = _ok(
        agent.call(
            "mcp_token_create", {"name": "Claude Code", "scopes": ["read", "sync"], "projects": [project]}
        )
    )
    assert made["outcome"] == "done", made
    [agent_token] = browser.revealed
    assert agent_token.startswith("mia_")
    done = _ok(agent.call("setup_step", {"step": "complete"}))
    assert done["state"]["completed"] is True
    gone = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            CLIENT_HEADER: AGENT,
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {setup_token}",
        },
    )
    assert gone.status_code == 401, gone.text
    analyst = McpAgent(client, agent_token)

    # 8. sync the connection now and poll sync_status until its data is published
    synced = _ok(analyst.call("sync_request", {"project": project, "connection": connection}))
    job_ids = [r["job_id"] for r in synced["requests"] if r.get("job_id") is not None]

    def published() -> bool:
        seen = _ok(
            analyst.call(
                "sync_status", {"project": project, "job_ids": job_ids} if job_ids else {"project": project}
            )
        )
        if job_ids:
            return all(j.get("visible") is True for j in seen["jobs"] or [])
        return seen["publish"]["generation"] is not None

    _wait(published)

    # 9. the first answer: rows of a core relation, provenance first
    answer = _ok(
        analyst.call("sql_query", {"project": project, "sql": "select count(*) as n from core.subscriptions"})
    )
    assert next(iter(answer)) == "provenance", list(answer)
    # P17 review r1: a count row of zero would pass a non-empty check; the fake provider's subscriptions
    # must reach the project's core relation
    [[subscriptions]] = answer["rows"]
    assert subscriptions > 0, answer

    # the invariants: MCP only, and no secret anywhere the agent or a log can see
    recorder: Recorder = site["recorder"]
    assert recorder.api_calls(AGENT) == []
    assert set(recorder.calls[AGENT]) == {"/mcp"}
    with engine.connect() as conn:
        audit = [json.dumps([str(v) for v in row]) for row in conn.execute(select(mcp_calls)).fetchall()]
    mcp_out = [json.dumps(r) for r in agent.rounds + analyst.rounds] + audit
    logs = [r.getMessage() for r in caplog.records] + site["outputs"]
    secrets = [RC_KEY, PASSWORD, master_key.hex(), setup_token, agent_token]
    for text in mcp_out + logs:
        for secret in secrets:
            assert secret not in text
    assert [t for t in mcp_out if TOKEN_SHAPE.search(t)] == []
    assert site["outbound"] == []
