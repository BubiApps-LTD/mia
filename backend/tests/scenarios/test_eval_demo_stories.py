# SPDX-License-Identifier: AGPL-3.0-only

"""eval_demo_stories (P22.07, G-12): the story eval proves every README claim of the demo from tool outputs.

On a clean data folder the demo window is fixed to end on 2026-09-30 (the reference window of
``docs/research/public-readiness-2026-12/demo-story.md``), then the owner's panel path runs over a real
socket: the admin setup, then "Try with demo data" (the load that holds the master key and seals the demo ad
connections' sandbox write records, P22.06). The scripted client of ``tests/eval/stories.py`` (it never
imports ``mia``) then runs the main story S0, the stories S1-S6 and the two-conversation memory beat through
MCP over that socket, with the panel API acting as the human in S2's approval loop. The judge compares every
reading with the known truths' ``stories`` section (version 4): MIA computes none of the figures (U-01).

The client's run must finish within 60 s (``STORY_BUDGET_S``); the demo load before it has its own budget
(``mia demo`` + ``mia rebuild-warehouse``, P22.04) and only a hang guard here. The harness proves itself red:
a deliberately wrong reading fails the claim it belongs to, and the three malformed inputs (a claim without
an assertion, an assertion on a value that is not a tool result, a version 3 truths file) fail with the
claim named.
"""

import asyncio
import contextlib
import copy
import io
import json
import socket
import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from mia.app import create_app
from mia.cli import main
from mia.demo.generator import TRUTHS_FILE
from mia.demo.identity import STORY_PROJECT_ID
from mia.manage.setup import fix_demo_window
from mia.mcp.server import MCP_PATH
from mia.mcp.tokens import TokenStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import open_state, state_path
from tests._admin_setup import setup_code_at
from tests.eval import stories
from tests.eval.stories import (
    CLAIMS,
    Claim,
    HarnessError,
    Seen,
    StoryRun,
    check_table,
    close,
    judge,
    run_stories,
)

END = date(2026, 9, 30)
PASSWORD = "a panel password for the story eval"  # noqa: S105 - a test password
STORY_BUDGET_S = 60.0
DEMO_LOAD_LIMIT_S = 300.0  # a hang guard (J-01's demo budget), not a speed test


@dataclass
class Eval:
    run: StoryRun
    truths: dict[str, Any]
    seconds: float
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


class PanelHuman:
    """The owner in MIA's panel, over the same socket: turns writes on and approves with the password."""

    def __init__(self, base: str) -> None:
        self.http = httpx.Client(base_url=base, headers={"Origin": base}, timeout=60)

    def _csrf(self) -> dict[str, str]:
        session = self.http.cookies.get(SESSION_COOKIE)
        assert session is not None, "not signed in"
        return {CSRF_HEADER: csrf_token(session)}

    def send(self, method: str, path: str, body: object | None = None) -> httpx.Response:
        return self.http.request(method, path, json=body, headers=self._csrf())

    def writes_on(self, source: str, action_type: str) -> None:
        assert self.send("PUT", "/api/actions/settings/master-switch", {"on": True}).status_code == 200
        enable = {"platform": source, "action_type": action_type, "enabled": True}
        assert self.send("PUT", "/api/actions/settings/enablement", enable).status_code == 200

    def approve(self, action_id: str) -> Mapping[str, Any]:
        wrong = self.send("POST", f"/api/actions/{action_id}/approve", {"password": "not the password"})
        assert wrong.status_code in (401, 403), wrong.text  # re-authentication is required
        done = self.send("POST", f"/api/actions/{action_id}/approve", {"password": PASSWORD})
        assert done.status_code == 200, done.text
        return dict(done.json())

    def approve_memory(self, project: str, proposal_id: str) -> Mapping[str, Any]:
        done = self.send("POST", f"/api/projects/{project}/memory/proposals/{proposal_id}/approve", {})
        assert done.status_code == 200, done.text
        return dict(done.json())


def _load_demo(base: str, folder: Path) -> PanelHuman:
    human = PanelHuman(base)
    setup = human.http.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code_at(folder)})
    assert setup.status_code == 201, setup.text
    assert human.send("POST", "/api/setup/mode", {"mode": "demo"}).status_code == 200
    deadline = time.monotonic() + DEMO_LOAD_LIMIT_S
    while (state := human.http.get("/api/setup").json())["demo"]["status"] == "running":
        assert time.monotonic() < deadline, "the demo load did not finish in time"
        time.sleep(0.2)
    assert (state["demo"]["status"], state["demo"]["error"]) == ("done", None)
    return human


@contextlib.asynccontextmanager
async def _client(base: str, token: str) -> Any:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http, Client(streamable_http_client(f"{base}{MCP_PATH}", http_client=http)) as client:
        yield client


async def _run(base: str, tokens: Mapping[str, str], human: PanelHuman, truths: dict[str, Any]) -> StoryRun:
    async with _client(base, tokens["agent"]) as agent, _client(base, tokens["notes"]) as notes:

        async def open_reader() -> tuple[Any, Any]:
            stack = contextlib.AsyncExitStack()
            reader = await stack.enter_async_context(_client(base, tokens["reader"]))
            return reader, stack.aclose

        return await run_stories(agent, notes, open_reader, human, truths)


@pytest.fixture(scope="module")
def story(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Eval]:
    with pytest.MonkeyPatch.context() as patch:
        # a module fixture starts before the autouse ``no_app_scheduler``: no scheduler, and no built-in ECB
        # connection pulling today's rates from the network into the seeded world (egress, determinism)
        patch.setattr("mia.app.RUN_SCHEDULER", False)
        patch.setattr("mia.app.ADD_BUILTINS", False)
        yield from _story(tmp_path_factory)


def _story(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Eval]:
    root = tmp_path_factory.mktemp("eval-demo-stories")
    folder, key = root / "data", root / "secrets" / "mia_master_key"
    key.parent.mkdir()
    _cli("init", "--data-dir", str(folder), "--key-file", str(key))
    engine = open_state(state_path(folder))
    try:  # the reference window: the panel's demo load uses the stored window (P20.06)
        fix_demo_window(engine, END, datetime.now(UTC), folder)
    finally:
        engine.dispose()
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
    base = f"http://127.0.0.1:{port}"
    try:
        human = _load_demo(base, folder)
        engine = open_state(state_path(folder))
        try:
            store = TokenStore(engine)
            tokens = {
                "agent": store.create("story-agent", scopes=("read", "propose")).token,
                "notes": store.create(
                    "story-notes", scopes=("read", "memory"), projects=[STORY_PROJECT_ID]
                ).token,
                "reader": store.create("story-reader", scopes=("read",), projects=[STORY_PROJECT_ID]).token,
            }
        finally:
            engine.dispose()
        truths = json.loads((folder / TRUTHS_FILE).read_text(encoding="utf-8"))
        started = time.monotonic()
        run = asyncio.run(_run(base, tokens, human, truths))
        yield Eval(run, truths, time.monotonic() - started, folder)
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_every_claim_of_s0_to_s6_and_the_memory_beat_holds_on_tool_outputs(story: Eval) -> None:
    assert story.truths["window"] == {"start": "2025-10-01", "end": END.isoformat()}
    failures = judge(story.run.observations, story.truths)
    assert failures == [], "\n".join(failures)
    assert set(story.run.observations) == {c.claim_id for c in CLAIMS}
    for claim in CLAIMS:  # every claim was read from tool results
        assert isinstance(story.run.observations[claim.claim_id], Seen)
        assert story.run.observations[claim.claim_id].tools, claim.claim_id


def test_the_story_eval_runs_within_60_seconds(story: Eval) -> None:
    assert story.seconds <= STORY_BUDGET_S, f"the story eval took {story.seconds:.1f} s"


def test_claim_wording_never_says_revenuecat_holds_installs() -> None:
    """J-06: trial starts come from RevenueCat, installs from the stores; the commit is PR #212."""
    for claim in CLAIMS:
        assert "RevenueCat install" not in claim.text
    s0b = next(c for c in CLAIMS if c.claim_id == "S0b")
    assert "trial starts (RevenueCat) per first-time install (stores)" in s0b.text
    assert "PR #212" in next(c for c in CLAIMS if c.claim_id == "S0e").text
    doc = " ".join((stories.__doc__ or "").split())  # the docstring wraps its lines
    assert "trial starts (RevenueCat) per first-time install (stores)" in doc
    assert "RevenueCat holds installs" not in doc.replace("no claim says RevenueCat holds installs", "")


# --- the harness proves itself red --------------------------------------------------------------------------


def _n(value: object) -> Decimal:
    return Decimal(str(value))


def _play_doubled(v: dict[str, Any]) -> dict[str, Any]:
    """S2: Google Play counts twice the first-time installs in the TikTok campaign's countries (and their
    revenue doubles too, so revenue per install, and the return, stay as they were)."""
    rows = [
        dict(r, installs=_n(r["installs"]) * 2, revenue_usd=_n(r["revenue_usd"]) * 2)
        if r["os"] == "android" and r["country"] in ("DE", "JP", "TR")
        else r
        for r in v["cohort"]
    ]
    return dict(v, cohort=rows)


def _us_android_as_ios(v: dict[Any, Any]) -> dict[Any, Any]:
    """S3: US Android earns per install what US iOS earns (still the most of the Android countries)."""
    ios = v[("ios", "US")]
    android = dict(v[("android", "US")])
    android["revenue_usd"] = ios["revenue_usd"] / ios["installs"] * android["installs"]
    return {**v, ("android", "US"): android}


def _flat_installs(v: dict[str, Any]) -> dict[str, Any]:
    """S6: the stepped campaign's installs stay flat while its spend doubles."""
    return dict(v, step=[dict(r, claims=v["step"][0].get("claims", 0)) for r in v["step"]])


def _low_refunds(v: dict[str, Any]) -> dict[str, Any]:
    """S6: no annual purchase of the last week is refunded quickly."""
    return dict(v, last_week=[dict(r, quick_refunds=0) for r in v.get("last_week", [{}])])


def _no_refunds_in_last_week(v: dict[str, Any]) -> dict[str, Any]:
    """S6 (P22 review r2): no annual refund happens on a day of the last week (the refunds of its purchases
    fall after it, and no earlier purchase is refunded in it)."""
    return dict(v, refunded_last_week=[dict(r, refunds=0) for r in v.get("refunded_last_week", [{}])])


@pytest.mark.parametrize(
    ("claim_id", "tamper"),
    [
        ("S0e", lambda v: [dict(c, subject="paywall: something else") for c in v]),
        ("S0c", lambda v: dict(v, commits=[{"named": 1}])),
        ("S4", lambda v: dict(v, current=list(reversed(v["current"])))),
        ("S2a", _play_doubled),
        ("S3", _us_android_as_ios),
        ("S6", _flat_installs),
        ("S6", _low_refunds),
        ("S6", _no_refunds_in_last_week),
        (
            "M1",
            lambda v: dict(v, brief=dict(v["brief"], brief=v["brief"]["brief"].replace("unconfirmed", ""))),
        ),
    ],
)
def test_a_wrong_reading_fails_its_claim(story: Eval, claim_id: str, tamper: Any) -> None:
    observations = copy.deepcopy(story.run.observations)
    observations[claim_id] = observations[claim_id].map(tamper)
    failures = judge(observations, story.truths)
    assert [f.split(" ", 1)[0] for f in failures] == [claim_id], failures


_MINIMAL = {
    "version": 4,
    "computed_by_mia": False,
    "stories": {"recipe": {}, "refunds": {}, "releases": [], "ads": {}},
}


def test_a_claim_without_an_assertion_fails_the_harness_with_its_id() -> None:
    check_table()  # the real table is complete
    with pytest.raises(HarnessError, match="S9"):
        check_table((*CLAIMS, Claim("S9", "S9", "an unproven claim")))
    with pytest.raises(HarnessError, match="S9"):
        judge({}, _MINIMAL, (Claim("S9", "S9", "an unproven claim"),))


def test_an_assertion_on_a_value_not_from_a_tool_result_fails_the_harness_with_its_id() -> None:
    def from_nowhere(seen: Seen[Any], truths: Mapping[str, Any]) -> None:
        close(Decimal("0.15"), Decimal("0.15"), Decimal("0.01"), "a figure typed by hand")

    claim = Claim("X1", "S2", "a claim checked against a typed number")
    with pytest.raises(HarnessError, match="X1"):
        judge({"X1": Seen(1, ("sql_query",))}, _MINIMAL, (claim,), {"X1": from_nowhere})
    with pytest.raises(HarnessError, match="X1"):  # the observation itself must be a tool result
        judge({"X1": 1}, _MINIMAL, (claim,), {"X1": lambda seen, truths: None})  # type: ignore[dict-item]


def test_a_truths_file_of_version_3_fails_the_harness_with_the_claims_named() -> None:
    old = dict(_MINIMAL, version=3)
    with pytest.raises(HarnessError) as refused:
        judge({}, old)
    for claim in CLAIMS:
        assert claim.claim_id in str(refused.value)
    assert "version 3" in str(refused.value)
