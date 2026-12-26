# SPDX-License-Identifier: AGPL-3.0-only

"""eval_agent_pack (P11.02; J-04, J-06, J-07): a fixed agent answers Q-01…Q-08 over MCP on demo data.

On a clean data folder the owner's path runs (``mia init`` → ``mia demo`` → ``mia rebuild-warehouse`` →
``mia mcp-token create``) and the service answers MCP over a real socket. The fixed agent
(``tests/eval/agent.py``) answers the eight core questions for every demo project using only MCP tools,
with provenance per answer. The external evaluator (``tests/eval/evaluator.py``) computes the expected
numbers from the seeded known truths, the demo identity and the seeded ECB rates — never from the
warehouse — and compares: exact native sums and counts, tROAS and USD totals within tolerance, expected
refusals (no numbers, missing tables named) on the questions the demo data cannot support, and every
unsupported part of a partial answer stated.

The evaluator is proven red once on deliberate violations (wrong spend, a tROAS off by a cent, a refusal
that guesses, a missing statement, a lost provenance line).
"""

import asyncio
import contextlib
import copy
import io
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from mia.app import create_app
from mia.cli import main
from mia.demo.generator import TRUTHS_FILE, build_world
from mia.demo.identity import DemoIdentity, build_identity
from mia.demo.truths import KnownTruths, loads_known_truths
from mia.mcp.server import MCP_PATH
from tests.eval.agent import QUESTIONS, Answer, FixedAgent, dump
from tests.eval.evaluator import FxTable, evaluate, expected_status

TOKEN_HEADER = "token (shown once, only its hash is stored):"  # noqa: S105 - a CLI label


@dataclass
class Run:
    answers: dict[str, dict[str, Answer]]
    truths: KnownTruths
    identity: DemoIdentity
    fx: FxTable
    folder: Path


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _cli(*argv: str) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(list(argv))
    assert code == 0, f"mia {' '.join(argv)} exited {code}"
    return out.getvalue()


def _seeded_fx() -> FxTable:
    """The ECB rates the generator seeded (the evaluator's own copy, not the warehouse's)."""
    rates: dict[tuple[date, str], Decimal] = {}
    for pull in build_world(end=date(2026, 9, 30)).pulls:
        if pull.meta.source == "ecb_fx":
            for row in pull.rows:
                rates[(row["source_date"], row["quote"])] = row["rate"]
    return FxTable(rates)


async def _ask(base: str, token: str, projects: list[str]) -> dict[str, dict[str, Answer]]:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http, Client(streamable_http_client(f"{base}{MCP_PATH}", http_client=http)) as client:
        agent = FixedAgent(client)
        return {p: await agent.answer_all(p) for p in projects}


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Run]:
    root = tmp_path_factory.mktemp("eval-agent-pack")
    folder, key = root / "data", root / "secrets" / "mia_master_key"
    key.parent.mkdir()
    # the owner's path first, then the service over the ready data folder
    _cli("init", "--data-dir", str(folder), "--key-file", str(key))
    _cli("demo", "--data-dir", str(folder), "--end", "2026-09-30")
    assert "generation published" in _cli("rebuild-warehouse", "--data-dir", str(folder))
    issued = _cli("mcp-token", "create", "--name", "eval-agent", "--data-dir", str(folder)).splitlines()
    token = issued[issued.index(TOKEN_HEADER) + 1].strip()
    app = create_app(master_key_path=key, data_dir=folder)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert thread.is_alive(), "uvicorn stopped during startup"
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    try:
        identity = build_identity()
        projects = sorted(p.project_id for p in identity.projects)
        answers = asyncio.run(_ask(f"http://127.0.0.1:{port}", token, projects))
        truths = loads_known_truths((folder / TRUTHS_FILE).read_text(encoding="utf-8"), identity)
        yield Run(answers, truths, identity, _seeded_fx(), folder)
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_fixed_agent_answers_q01_to_q08_and_the_evaluator_passes(run: Run) -> None:
    failures = evaluate(run.answers, run.truths, run.identity, run.fx)
    assert failures == [], "\n".join(failures) + "\n" + dump(next(iter(run.answers.values())))
    for project, per_question in run.answers.items():
        assert tuple(per_question) == QUESTIONS
        for q, answer in per_question.items():
            assert answer.status == expected_status(q, project, run.truths)
            if answer.status != "unsupported":
                assert answer.numbers
                assert answer.provenance  # U-03: every supported answer cites what it read


def test_supported_answers_carry_real_numbers(run: Run) -> None:
    for answers in run.answers.values():
        q01 = answers["Q-01"].numbers
        assert q01["spend_usd"] > 0
        assert q01["revenue_usd"] > 0
        assert q01["troas"] > 0
        assert answers["Q-04"].numbers["installs"]
        assert answers["Q-02"].numbers["monthly_spend"]
    # TikTok campaigns bind to a project but not to an app: stated, never guessed (V-07)
    stated = [
        line for a in run.answers.values() for line in a["Q-01"].unsupported if "link.campaign_app" in line
    ]
    assert stated


def test_every_mcp_call_was_audited(run: Run) -> None:
    calls = _cli("mcp-calls", "--data-dir", str(run.folder), "--limit", "1000")
    tools = {line.split("\t")[2] for line in calls.splitlines() if line}
    assert {"catalog_list", "sql_query"} <= tools


def _broken(run: Run, project: str, question: str) -> tuple[dict[str, dict[str, Answer]], Answer]:
    answers = copy.deepcopy(run.answers)
    return answers, answers[project][question]


@pytest.mark.parametrize(
    ("question", "fragment"),
    [
        ("Q-01", "spend"),
        ("Q-01", "tROAS"),
        ("Q-02", "monthly spend"),
        ("Q-04", "installs"),
        ("Q-05", "carries numbers"),
        ("Q-06", "status"),
        ("Q-08", "link.user_identity"),
        ("Q-01", "provenance"),
    ],
)
def test_evaluator_turns_red_on_deliberate_violations(run: Run, question: str, fragment: str) -> None:
    project = sorted(run.answers)[0]
    answers, answer = _broken(run, project, question)
    n = answer.numbers
    match (question, fragment):
        case ("Q-01", "spend"):
            first = sorted(n["spend_by_campaign"])[0]
            n["spend_by_campaign"][first]["amount"] += Decimal("0.01")
        case ("Q-01", "tROAS"):
            n["troas"] *= Decimal("1.0001")
        case ("Q-02", _):
            first = sorted(n["monthly_spend"])[0]
            n["monthly_spend"][first] += Decimal("1")
        case ("Q-04", _):
            first = sorted(n["installs"])[0]
            n["installs"][first] += 1
        case ("Q-05", _):  # a refusal that guesses a number instead
            answer.numbers = {"keywords": {"puzzle game": 12}}
        case ("Q-06", _):  # claims an answer where the data does not exist
            answer.status = "answered"
        case ("Q-08", _):  # the unsupported part is silently dropped
            answer.unsupported = [u for u in answer.unsupported if "link.user_identity" not in u]
        case ("Q-01", "provenance"):
            answer.provenance.pop("core.fx_rates")
    failures = evaluate(answers, run.truths, run.identity, run.fx)
    assert any(question in f and fragment in f for f in failures), failures


def _shift(breakdown: dict[str, Decimal], to: str | None = None) -> None:
    """Tamper a breakdown so that its sum stays the truth: move one row's value to another row."""
    keys = sorted(breakdown)
    source = keys[0]
    target = to if to is not None else keys[1]
    breakdown[target] = breakdown.get(target, Decimal(0)) + breakdown.pop(source)


@pytest.mark.parametrize(
    ("question", "name", "to"),
    [
        ("Q-01", "spend_usd_by_app", None),
        ("Q-01", "revenue_usd_by_app", None),
        ("Q-01", "troas_by_app", None),
        ("Q-01", "spend_usd_by_country", None),
        ("Q-01", "spend_usd_by_country", "XX"),  # every amount of a country on an invalid country
        ("Q-01", "revenue_usd_by_country", "XX"),
        ("Q-04", "spend_usd_by_country", "XX"),
        ("Q-04", "revenue_usd_by_country", None),
    ],
)
def test_evaluator_checks_app_and_country_rows_not_only_their_sum(
    run: Run, question: str, name: str, to: str | None
) -> None:
    """P11.10: a breakdown with fabricated rows fails even when its sum (and the totals) stay the truth."""
    project = sorted(run.answers)[0]
    answers, answer = _broken(run, project, question)
    breakdown = answer.numbers[name]
    assert len(breakdown) >= 2
    total = sum(breakdown.values(), Decimal(0))
    _shift(breakdown, to)
    assert sum(breakdown.values(), Decimal(0)) == total
    failures = evaluate(answers, run.truths, run.identity, run.fx)
    assert any(question in f and name in f for f in failures), failures


@pytest.mark.parametrize(
    ("name", "tamper"),
    [
        ("claimed_installs", "negative"),
        ("claimed_installs", "shifted"),
        ("suppressed_claim_rows", "dropped"),
        ("paying_users", "negative"),
        ("paying_users_with_claim", "impossible"),
        ("paying_users_with_claim", "lost"),
    ],
)
def test_evaluator_checks_the_q08_attribution_figures(run: Run, name: str, tamper: str) -> None:
    """P11.11: negative or impossible attribution figures, or every user-to-claim match lost, turn it red."""
    project = sorted(run.answers)[0]
    answers, answer = _broken(run, project, "Q-08")
    n = answer.numbers
    assert n["paying_users"] > n["paying_users_with_claim"] > 0
    match tamper:
        case "negative" if name == "claimed_installs":
            first = sorted(n[name])[0]
            n[name][first] = -n[name][first] - 1
        case "shifted":  # the total stays, the networks are wrong
            _shift(n[name])
        case "dropped":
            n[name] = {}
        case "negative":
            n[name] = -1
        case "impossible":  # more matched users than paying users
            n[name] = n["paying_users"] + 1
        case "lost":  # a regression that loses every user-to-claim match
            n[name] = 0
    failures = evaluate(answers, run.truths, run.identity, run.fx)
    assert any("Q-08" in f and name in f.replace(" ", "_") for f in failures), failures


@pytest.mark.parametrize("name", ["ga4_users", "ga4_events", "trial_events"])
def test_evaluator_checks_the_q06_funnel_counts(run: Run, name: str) -> None:
    """P22.03: the recipe app's Q-06 is answered from GA4 and RevenueCat; a count off by one turns it red."""
    from mia.demo.identity import STORY_PROJECT_ID

    answers, answer = _broken(run, STORY_PROJECT_ID, "Q-06")
    assert answer.status == "answered"
    first = sorted(answer.numbers[name])[0]
    answer.numbers[name][first] += 1
    failures = evaluate(answers, run.truths, run.identity, run.fx)
    assert any("Q-06" in f and name in f for f in failures), failures
