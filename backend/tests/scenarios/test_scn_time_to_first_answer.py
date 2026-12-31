# SPDX-License-Identifier: AGPL-3.0-only

"""scn_time_to_first_answer (P21.06, J-28): three human actions to a first demo answer.

The target path of the throwaway demo container (``MIA_TRY=demo``, P21.07), with every human action counted by
a ``HumanLedger`` (one terminal line, one sentence to the agent, or one completed MIA page; installing Docker
is not counted):

1. start: ``mia init`` on a temporary folder stands for the ``--rm`` ``docker run`` line;
2. configure the client with the helper: the Claude Code line of the first-start banner; the harness runs
   ``agent-header`` as the client's helper (no token is copied);
3. the banner's sentence "Set up MIA with the demo data.".

The scripted agent then follows the ``setup`` prompt: ``setup_status`` -> ``setup_step(mode=demo)`` -> poll
``setup_status`` -> ``projects_list`` -> ``sql_query`` with rows. The continuation "Connect my RevenueCat."
adds exactly three actions (the sentence, the admin setup page with "Allow this agent", the key page) and
ends in ``sql_query`` rows from the fake RevenueCat API, read with the token the helper mints from the grant
once setup is complete. P24.79's continuation "Let my agent suggest ad changes." adds the sentence and three
more: the local agent never holds ``propose`` (U-02), so ``actions_propose`` is refused with the
``propose_access`` token page; the human confirms a token there (page 1), replaces the client's agent-header
line (line 1) and turns writes and the action type on on the Guardrails page the next refusal names (page 1);
the retry is ``pending_approval`` with ``demo_sandbox`` true, and the agent never calls ``/api/*``.

Time: K1 and K2 stub the demo load with one month of data; under the ``slow`` marker ``verify:smoke`` runs the
real twelve-month load and fails above ``FIRST_ANSWER_LIMIT_S`` from the start to the first answer, printing
the measured seconds (they go into RUNLOG). Both are targets to measure, not facts (G-TRUTH).
"""

import json
import logging
import math
import re
import socket
import time
from collections.abc import Iterator
from datetime import date, timedelta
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
from mia.demo import generator
from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES, build_identity
from mia.mcp.tokens import GRANT_SCOPES, first_start_banner
from mia.state.schema import mcp_calls
from mia.vault import MASTER_KEY_PATH_ENV
from tests.scenarios._mcp_agent import (
    AGENT,
    CLIENT_HEADER,
    HumanBrowser,
    HumanLedger,
    McpAgent,
    PageScript,
    Recorder,
)

LOOPBACK = "http://127.0.0.1:8790"
FIRST_ANSWER_LIMIT_S = 180.0  # J-28 target: the first demo answer within 3 minutes of the start
MAX_CALLS_BEFORE_ANSWER = 12
POLL_PAUSES_S = (5.0, 10.0, *([20.0] * 60))  # the scripted agent's pauses between setup_status reads
PASSWORD = "an admin password typed on the setup page"  # noqa: S105 - a test password
RC_KEY = "sk_" + "Tq7Wd2Lm9Xc4Vb8Nr3Kh6Js1"  # synthetic
RC_PROJECT = "proj1ab2c3d4"  # the fake RevenueCat API's project
DEMO_PROJECT = ADS_PROJECT_ID
AD_TABLE = "core.ad_perf_campaign_country_daily"
TOKEN_SHAPE = re.compile(r"mia_[A-Za-z0-9_-]{20,}")
CLIENT_LINE = re.compile(r"^Claude Code, run:\n  (claude mcp add-json .+)$", re.MULTILINE)
PUZZLE_SEA = next(
    c.campaign_id
    for c in build_identity().campaigns
    if c.source == "tiktok_ads" and c.name == f"{PROJECT_NAMES[0]} android sea"
)
SENTENCE = re.compile(r'^Then tell your agent: "(.+)"$', re.MULTILINE)


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    assert result.get("isError") is not True, result
    content: dict[str, Any] = result["structuredContent"]
    return content


def _text(result: dict[str, Any]) -> str:
    return " ".join(str(c.get("text", "")) for c in result.get("content", []))


def _wait(predicate: Any, seconds: float = 300) -> Any:
    """Polls until ``predicate`` returns a truthy value; the deadline only bounds a hang."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = predicate()
        if found:
            return found
        time.sleep(0.2)
    raise AssertionError("the scenario did not get there in time")


class Helper:
    """The client's ``headersHelper``: runs ``mia agent-header`` and keeps every token it printed."""

    def __init__(self, capsys: pytest.CaptureFixture[str]) -> None:
        self._capsys = capsys
        self.tokens: list[str] = []
        self.outputs: list[str] = []

    def __call__(self) -> str:
        assert cli.main(["agent-header"]) == 0
        out = self._capsys.readouterr()
        self.outputs.append(out.err)
        [line] = out.out.splitlines()
        token = str(json.loads(line)["Authorization"]).removeprefix("Bearer ")
        self.tokens.append(token)
        return token


# --- the ledger's counting rules ---------------------------------------------------------------------------


def test_a_page_opened_but_not_submitted_counts_nothing() -> None:
    ledger = HumanLedger()
    ledger.open_page(f"{LOOPBACK}/admin-setup/link-a")
    assert ledger.count == 0


def test_a_page_submitted_twice_counts_once() -> None:
    ledger = HumanLedger()
    url = f"{LOOPBACK}/connect/link-b"
    ledger.open_page(url)
    ledger.submit_page(url)
    ledger.submit_page(url)
    assert ledger.count == 1


def test_a_non_ascii_sentence_counts_as_one_action() -> None:
    ledger = HumanLedger()
    ledger.say("Configura MIA con los datos de demostración.")
    ledger.type_line("docker run --rm --name mia-demo -e MIA_TRY=demo ghcr.io/bubiapps-ltd/mia:0.1.0")
    assert ledger.count == 2
    with pytest.raises(AssertionError):
        ledger.say("two lines\nare not one sentence")


# --- the scenario ------------------------------------------------------------------------------------------


@pytest.fixture
def stub_demo(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> bool:
    """K1/K2: the demo load writes one month of the demo set; under ``slow`` the real 12-month load runs."""
    if request.node.get_closest_marker("slow") is not None:
        return False
    monkeypatch.setattr("mia.manage.setup.write_demo", partial(generator.write_demo, months=1))
    return True


@pytest.fixture
def site(
    data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stub_demo: bool,
) -> Iterator[dict[str, Any]]:
    """Step 1: the container starts (``mia init`` + the app with its scheduler); no network leaves."""
    started = time.monotonic()
    ledger = HumanLedger()
    ledger.type_line(
        "docker run --rm --name mia-demo -p 127.0.0.1:8790:8790 -v /data -v /keys -e MIA_TRY=demo "
        "ghcr.io/bubiapps-ltd/mia:<version>"
    )
    monkeypatch.setenv(MASTER_KEY_PATH_ENV, str(tmp_path / "secrets" / "mia_master_key"))
    monkeypatch.setattr("mia.app.SCHEDULER_POLL", timedelta(milliseconds=50))
    assert cli.main(["init"]) == 0
    init = capsys.readouterr()
    assert "mia_setup_" not in init.out + init.err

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
        yield {
            "app": app,
            "client": client,
            "recorder": recorder,
            "outbound": outbound,
            "ledger": ledger,
            "started": started,
            "outputs": [init.out, init.err],
            "stubbed": stub_demo,
        }


def _first_demo_answer(site: dict[str, Any], helper: Helper) -> tuple[McpAgent, dict[str, Any], float]:
    """Steps 2 and 3 and the agent's setup method up to the first ``sql_query`` with rows."""
    ledger: HumanLedger = site["ledger"]
    client: TestClient = site["client"]

    # 2. the client line of the banner (demo variant, MIA_TRY=demo); the client runs the helper itself
    banner = first_start_banner(LOOPBACK, demo=True)
    [client_line] = CLIENT_LINE.findall(banner)
    # P24.95: the throwaway demo's lines name its own container, mia-demo, beside a real install's mia
    assert '"headersHelper": "docker exec mia-demo agent-header"' in client_line
    ledger.type_line(client_line)
    agent = McpAgent(client, helper())

    # 3. the sentence the banner suggests
    [sentence] = SENTENCE.findall(banner)
    assert sentence == "Set up MIA with the demo data."
    ledger.say(sentence)

    # the agent follows the `setup` prompt
    method = agent.get_prompt("setup")
    for step in ("setup_status", 'mode="demo"', "projects_list", "sql_query"):
        assert step in method, step
    status = _ok(agent.call("setup_status", {}))
    assert status["state"]["completed"] is False, status
    _ok(agent.call("setup_step", {"step": "mode", "mode": "demo"}))

    # poll as an agent does, waiting longer between reads (5, 10, then every 20 seconds)
    done: dict[str, Any] | None = None
    for pause in POLL_PAUSES_S:
        time.sleep(pause)
        seen = _ok(agent.call("setup_status", {}))
        demo = seen["state"]["demo"]
        assert demo["status"] != "failed", demo
        if demo["status"] == "done":
            done = seen
            break
    assert done is not None, "the demo load did not finish"
    end = date.fromisoformat(done["state"]["demo"]["window_end"])
    projects = _ok(agent.call("projects_list", {}))
    assert DEMO_PROJECT in {p["project_id"] for p in projects["projects"]}
    week = (end - timedelta(days=6)).isoformat()
    sql = (
        f"SELECT source_date, sum(spend) AS spend, currency FROM {AD_TABLE} "  # noqa: S608 - fixed text
        f"WHERE source_date BETWEEN DATE '{week}' AND DATE '{end.isoformat()}' "
        "GROUP BY source_date, currency ORDER BY source_date"
    )
    answer = _ok(agent.call("sql_query", {"project": DEMO_PROJECT, "sql": sql}))
    seconds = time.monotonic() - site["started"]
    assert next(iter(answer)) == "provenance", list(answer)  # U-03
    assert answer["rows"], answer
    return agent, answer, seconds


def _no_secret_anywhere(
    site: dict[str, Any], rounds: list[dict[str, Any]], logs: list[str], secrets: list[str]
) -> None:
    engine = site["app"].state.state_engine
    with engine.connect() as conn:
        audit = [json.dumps([str(v) for v in row]) for row in conn.execute(select(mcp_calls)).fetchall()]
    mcp_out = [json.dumps(r) for r in rounds] + audit
    for text in mcp_out + logs:
        for secret in secrets:
            assert secret not in text
    assert [t for t in mcp_out if TOKEN_SHAPE.search(t)] == []


def test_scn_time_to_first_answer(
    site: dict[str, Any], capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client: TestClient = site["client"]
    ledger: HumanLedger = site["ledger"]
    helper = Helper(capsys)

    agent, _, seconds = _first_demo_answer(site, helper)
    assert ledger.count == 3, ledger
    calls_before_answer = sum(1 for r in agent.rounds if "structuredContent" in r) - 1  # tool calls only
    assert calls_before_answer <= MAX_CALLS_BEFORE_ANSWER, agent.rounds
    with capsys.disabled():
        print(f"\nscn_time_to_first_answer: stubbed demo load, first answer after {seconds:.1f} s")

    # the continuation: "Connect my RevenueCat." adds the sentence, the admin page and the key page
    ledger.say("Connect my RevenueCat.")
    browser = HumanBrowser(
        client,
        {
            "credential": PageScript({"secret_key": RC_KEY}),
            "agent_grant": PageScript({"scopes": list(GRANT_SCOPES)}),
        },
        password=PASSWORD,
        ledger=ledger,
    )
    agent.browser = browser
    admin = _ok(agent.call("setup_admin_link", {}))
    assert admin["outcome"] == "done", admin
    master_key: bytes = browser.key_backup[0] if browser.key_backup else b""
    created = _ok(
        agent.call(
            "connection_create", {"project": DEMO_PROJECT, "source": "revenuecat", "display_name": "RC"}
        )
    )
    assert created["outcome"] == "saved_and_tested", created
    connection = created["connection_id"]
    found = _ok(agent.call("connection_discover", {"project": DEMO_PROJECT, "connection": connection}))
    [part] = [p for p in found["parts"] if p["selector_value"] == RC_PROJECT]
    # P24.30: the key's passed test already bound the RevenueCat project it reaches to its owner project, so
    # the agent's add finds it there and changes nothing (P24 review r2)
    assert part["project_id"] == DEMO_PROJECT, part
    bound = _ok(
        agent.call(
            "bindings_set",
            {
                "project": DEMO_PROJECT,
                "connection": connection,
                "op": "add",
                "selector_type": part["selector_type"],
                "selector_value": RC_PROJECT,
            },
        )
    )
    assert bound["changed"] is False, bound
    assert {(b["selector_type"], b["selector_value"], b["method"]) for b in bound["bindings"]} == {
        (part["selector_type"], RC_PROJECT, "auto")
    }, bound
    assert _ok(agent.call("setup_step", {"step": "complete"}))["state"]["completed"] is True

    # the setup-principal token dies with setup; the client's helper runs again on the 401 (no human action)
    gone = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            CLIENT_HEADER: AGENT,
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {agent.token}",
        },
    )
    assert gone.status_code == 401, gone.text
    analyst = McpAgent(client, helper())
    synced = _ok(analyst.call("sync_request", {"project": DEMO_PROJECT, "connection": connection}))
    job_ids = [r["job_id"] for r in synced["requests"] if r.get("job_id") is not None]
    assert job_ids, synced

    def published() -> bool:
        seen = _ok(analyst.call("sync_status", {"project": DEMO_PROJECT, "job_ids": job_ids}))
        return all(j.get("visible") is True for j in seen["jobs"] or [])

    _wait(published)
    sql = f"SELECT count(*) AS n FROM core.subscriptions WHERE account_id = '{RC_PROJECT}'"  # noqa: S608
    rows = _ok(analyst.call("sql_query", {"project": DEMO_PROJECT, "sql": sql}))
    assert next(iter(rows)) == "provenance", list(rows)
    [[subscriptions]] = rows["rows"]
    assert subscriptions > 0, rows
    assert ledger.count == 6, ledger

    # P24.79, the continuation "Let my agent suggest ad changes.": the local agent never holds propose
    # (U-02), so the refusal names the token page; the human confirms a token there, replaces the client
    # line, turns writes on in Guardrails, and the retry waits for the human's approval
    ledger.say("Let my agent suggest ad changes.")
    pause = {
        "project": DEMO_PROJECT,
        "actions": [
            {
                "source": "tiktok_ads",
                "entity": f"campaign/{PUZZLE_SEA}",
                "action_type": "set_status",
                "params": {"status": "paused"},
            }
        ],
        "rationale": "Pause the sea Android campaign.",
    }
    refused = analyst.call("actions_propose", pause)
    assert refused.get("isError") is True, refused
    token_page = f"{LOOPBACK}/agents?section=connect&permissions=propose"
    assert f"open {token_page} (human_step_link step=propose_access)" in _text(refused), refused
    [made] = browser.panel_page(
        token_page,
        [("POST", "/api/mcp/tokens", {"name": "Agent suggestions", "scopes": [*GRANT_SCOPES, "propose"]})],
    )
    assert "propose" in made["info"]["scopes"]
    suggestion_token = made["token"]
    ledger.type_line(f"claude mcp remove mia && {made['snippets']['claude_code']}")
    proposer = McpAgent(client, suggestion_token)
    off = proposer.call("actions_propose", pause)
    assert off.get("isError") is True, off
    guardrails_page = f"{LOOPBACK}/actions/guardrails"
    assert f"Guardrails page {guardrails_page} (human_step_link step=guardrails)" in _text(off), off
    browser.panel_page(
        guardrails_page,
        [
            ("PUT", "/api/actions/settings/master-switch", {"on": True}),
            (
                "PUT",
                "/api/actions/settings/enablement",
                {"platform": "tiktok_ads", "action_type": "set_status", "enabled": True},
            ),
        ],
    )
    proposed = _ok(proposer.call("actions_propose", pause))
    [action] = proposed["actions"]
    assert action["status"] == "pending_approval", proposed
    assert action["demo_sandbox"] is True, proposed
    assert ledger.count == 10, ledger  # the sentence, the token page, the client line, the Guardrails page

    # MCP only, and no secret where the agent, the audit or a log can see it
    recorder: Recorder = site["recorder"]
    assert recorder.api_calls(AGENT) == []
    assert set(recorder.calls[AGENT]) == {"/mcp"}
    logs = [r.getMessage() for r in caplog.records] + site["outputs"] + helper.outputs
    secrets = [RC_KEY, PASSWORD, *helper.tokens, suggestion_token]
    secrets += [master_key.hex()] if master_key else []
    _no_secret_anywhere(site, agent.rounds + analyst.rounds + proposer.rounds, logs, secrets)
    assert site["outbound"] == []


@pytest.mark.slow
def test_scn_time_to_first_answer_real_demo_load(
    site: dict[str, Any], capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    """verify:smoke: the real demo load; fails above the 180 s target and prints the measured seconds."""
    caplog.set_level(logging.INFO)
    assert site["stubbed"] is False
    helper = Helper(capsys)
    agent, _, seconds = _first_demo_answer(site, helper)
    assert site["ledger"].count == 3
    with capsys.disabled():
        print(f"\nscn_time_to_first_answer: real demo load, first answer after {math.ceil(seconds)} s")
    assert seconds <= FIRST_ANSWER_LIMIT_S, f"first demo answer after {seconds:.0f} s"
    logs = [r.getMessage() for r in caplog.records] + site["outputs"] + helper.outputs
    _no_secret_anywhere(site, agent.rounds, logs, list(helper.tokens))
