# SPDX-License-Identifier: AGPL-3.0-only

"""scn_funnel_with_repo (J-06, docs/product/user-journeys.md): GA4 fixture + repo fixture.

One project binds a GA4 property (standard mode) and its app repository. A scripted agent works only
through the MCP server (bearer token of that project, read scope):

1. ``sql_query`` on ``meta.capabilities``: GA4 standard mode answers aggregate questions and cannot join
   users, so the agent stays at the aggregate level (no user-level join is attempted);
2. ``source_query_ga4`` runs a five-step funnel (``runFunnelReport``, v1alpha) broken down by platform
   against the fake GA4 Data API; the answer lands in ``core.ga4_report_rows`` and comes back with
   provenance. The agent picks the step with GA4's own highest ``funnelStepAbandonmentRate`` (a
   ``vendor_computed`` value: MIA computes nothing, U-01): Android, from "Paywall shown" to
   "Purchase started";
3. ``repo_list`` shows the synced repository; ``repo_search`` finds where the next step's event
   (``purchase_started``) is logged; ``repo_read`` reads the lines before it and finds the Android-only
   early return that skips the purchase; ``repo_log`` names the commit that added it;
4. the answer carries a file and line reference that is checked against the repo fixture.

Every result starts with provenance (U-03). The repository is a local bare remote cloned by the real
``RepoSync`` (shallow, blob-less) and read by the real ``RepoReader`` and ripgrep.
"""

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.types import CallToolResult, TextContent
from sqlalchemy import Engine

from mia.connectors.ga4 import Ga4Connector
from mia.connectors.ga4.fake import DOCS_PROPERTY, FakeGa4Api, docs_credential, docs_key, docs_sample
from mia.demo.identity import PROJECT_NAMES
from mia.mcp.ga4_tool import Ga4QueryService, refresh_warehouse
from mia.mcp.reader import Caller, ReadService, generation_path
from mia.mcp.repo_tools import RepoToolService
from mia.mcp.server import build_server
from mia.repos import GitRunner, RepoSync
from mia.repos.read import RepoReader
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from mia.supervisor import QueryWorkerSupervisor
from tests.unit.test_repo_sync import TOKEN, Remote, git, make_remote

NOW = datetime(2026, 1, 10, 18, 30, tzinfo=UTC)
PROJECT = "prj-puzzle"
GA4_CONN = "ga4-main"
GH_CONN = "gh-acme"
REPO = "acme/puzzle-app"
AGENT = Caller("tok-agent", ("read",), (PROJECT,))
KEY = docs_key()

STEPS = (
    ("First open", "first_open"),
    ("Onboarding complete", "onboarding_complete"),
    ("Paywall shown", "paywall_shown"),
    ("Purchase started", "purchase_started"),
    ("Purchase", "purchase"),
)
FUNNEL = {
    "kind": "funnel",
    "title": "Install to purchase",
    "steps": [{"name": name, "filter": {"funnelEventFilter": {"eventName": event}}} for name, event in STEPS],
    "dimensions": ["platform"],
    "start_date": "2026-01-01",
    "end_date": "2026-01-07",
}
# GA4's answer per platform and step: activeUsers, completion rate, abandonments, abandonment rate
# (GA4 computes the rates; MIA stores them raw as vendor_computed values).
GA4_FUNNEL = {
    "iOS": (
        ("100", "0.8", "20", "0.2"),
        ("80", "0.75", "20", "0.25"),
        ("60", "0.5", "30", "0.5"),
        ("30", "0.8", "6", "0.2"),
        ("24", "0", "0", "0"),
    ),
    "Android": (
        ("120", "0.8", "24", "0.2"),
        ("96", "0.75", "24", "0.25"),
        ("72", "0.027778", "70", "0.972222"),
        ("2", "0.5", "1", "0.5"),
        ("1", "0", "0", "0"),
    ),
}

SCREEN = "lib/paywall/paywall_screen.dart"
SCREEN_BEFORE = """\
import 'dart:io' show Platform;

import '../analytics.dart';
import 'billing.dart';

class PaywallScreen {
  PaywallScreen(this.billing);

  final Billing billing;

  void onShown() => Analytics.log('paywall_shown');

  Future<void> onBuyTapped(String productId) async {
    Analytics.log('purchase_started', {'product_id': productId});
    await billing.buy(productId);
  }
}
"""
GUARD = "    if (Platform.isAndroid && !billing.isReady) return;\n"
BUY = "  Future<void> onBuyTapped(String productId) async {\n"
SCREEN_AFTER = SCREEN_BEFORE.replace(BUY, BUY + GUARD)
BREAK_LINE = 14  # the expected answer: the Android-only early return before purchase_started
REPO_FILES = {
    "lib/analytics.dart": (
        "class Analytics {\n  static void log(String event, [Map<String, Object>? params]) {}\n}\n"
    ),
    "lib/paywall/billing.dart": (
        "class Billing {\n  bool isReady = false;\n  Future<void> buy(String id) async {}\n}\n"
    ),
    "lib/onboarding/onboarding_screen.dart": (
        "import '../analytics.dart';\n\nvoid finishOnboarding() => Analytics.log('onboarding_complete');\n"
    ),
    "docs/tracking-plan.md": "# Tracking plan\n\n- paywall_shown\n- purchase_started\n- purchase\n",
    SCREEN: SCREEN_BEFORE,
}  # fmt: skip


@dataclass
class Site:
    folder: Path
    engine: Engine
    api: FakeGa4Api
    worker: QueryWorkerSupervisor
    server: Any


def funnel_rows() -> list[dict[str, dict[str, str]]]:
    names = ("activeUsers", "funnelStepCompletionRate", "funnelStepAbandonments", "funnelStepAbandonmentRate")
    return [
        {
            "dims": {"funnelStepName": f"{i}. {name}", "platform": platform},
            "metrics": dict(zip(names, values, strict=True)),
        }
        for platform, steps in GA4_FUNNEL.items()
        for i, ((name, _), values) in enumerate(zip(STEPS, steps, strict=True), start=1)
    ]


def push_repo_fixture(tmp_path: Path) -> Remote:
    remote = make_remote(tmp_path, "puzzle-app")
    for name, text in REPO_FILES.items():
        target = remote.work / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git("add", "-A", cwd=remote.work)
    git("commit", "-q", "-m", "app: onboarding and paywall", cwd=remote.work)
    (remote.work / SCREEN).write_text(SCREEN_AFTER, encoding="utf-8")
    git("commit", "-q", "-am", "paywall: wait for billing on Android", cwd=remote.work)
    git("push", "-q", "origin", "main", cwd=remote.work)
    return remote


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    engine = open_state(state_path(tmp_path))
    store = ProjectStore(engine, clock=lambda: NOW)
    store.create_project(PROJECT_NAMES[0], project_id=PROJECT)
    store.add_connection(GA4_CONN, source="ga4", level="account", display_name="GA4")
    store.bind(PROJECT, GA4_CONN, "ga4_property", DOCS_PROPERTY)
    store.add_connection(GH_CONN, source="github", level="account", display_name="Acme")
    store.bind_repo(PROJECT, GH_CONN, REPO, default_branch="main", role="app")

    props = docs_sample()
    props[0].funnel_rows = funnel_rows()
    api = FakeGa4Api(properties=props, public_key=KEY.public_key())

    remote = push_repo_fixture(tmp_path)
    (tmp_path / "repos").mkdir()
    runner = GitRunner(tmp_path / "tmp" / "git-home", protocols=("file",))
    sync = RepoSync(
        lambda: engine,
        tmp_path / "repos",
        lambda connection_id: {"token": TOKEN},
        runner=runner,
        remote=lambda repo: remote.url,
        clock=lambda: NOW,
    )
    sync.sync(REPO)

    refresh_warehouse(tmp_path, engine)
    worker = QueryWorkerSupervisor(
        tmp_path / "lake", tmp_path / "tmp" / "query", generation_path(lambda: engine, tmp_path)
    )
    reader = ReadService(lambda: engine, lambda: worker)
    ga4 = Ga4QueryService(
        lambda: engine,
        reader,
        tmp_path / "lake",
        lambda connection_id: docs_credential(KEY),
        lambda e: refresh_warehouse(tmp_path, e),
        connector=lambda credential: Ga4Connector(credential, transport=api, now=lambda: NOW),
        clock=lambda: NOW,
        # the answer comes from the call's own pull (P15.18) and never waits for the publish; the long budget
        # only keeps a GA4 pull on a loaded host from expiring (the budget is test_ga4_live_funnel.py's)
        call_budget=timedelta(minutes=15),
    )
    repos = RepoToolService(RepoReader(sync, runner=runner))
    server = build_server(None, reader, None, ga4, None, repos)
    try:
        yield Site(tmp_path, engine, api, worker, server)
    finally:
        worker.stop()
        engine.dispose()


async def call(site: Site, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """One MCP tool call as the agent; every answer must start with provenance (U-03)."""
    marker = auth_context_var.set(AuthenticatedUser(AGENT.access_token()))
    try:
        result = await site.server.call_tool(name, dict(args))
    finally:
        auth_context_var.reset(marker)
    assert isinstance(result, CallToolResult)
    text = "".join(c.text for c in result.content if isinstance(c, TextContent))
    assert not result.is_error, text
    data = result.structured_content
    assert data is not None
    assert list(data)[:2] == ["provenance", "untrusted"], name
    assert "provenance: " in text[:40], name
    return dict(data)


def rows_of(page: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [dict(zip(page["columns"], r, strict=True)) for r in page["rows"]]


async def test_the_agent_finds_the_funnel_break_and_answers_with_file_and_line(site: Site) -> None:
    # 1. what can GA4 answer here? Standard mode: aggregates only, no user-level join
    caps = await call(
        site,
        "sql_query",
        {
            "project": PROJECT,
            "sql": (
                "SELECT DISTINCT question_type, status FROM meta.capabilities WHERE source = 'ga4' ORDER BY 1"
            ),
        },
    )
    assert rows_of(caps) == [
        {"question_type": "aggregate_only", "status": "available"},
        {"question_type": "user_level_join", "status": "unavailable"},
    ]

    # 2. the aggregate funnel from GA4, by platform
    funnel = await call(site, "source_query_ga4", {"project": PROJECT, "definition": FUNNEL})
    assert "core.ga4_report_rows" in json.dumps(funnel["provenance"])
    assert funnel["report"]["kind"] == "funnel"
    assert funnel["report"]["read_sql"].startswith("SELECT ")  # the same rows in sql_query once published
    [query] = site.api.queries
    assert [s["name"] for s in query["funnel"]["steps"]] == [name for name, _ in STEPS]
    assert query["funnelBreakdown"] == {"breakdownDimension": {"name": "platform"}}
    assert any(u.endswith(f"/v1alpha/properties/{DOCS_PROPERTY}:runFunnelReport") for u in site.api.seen)
    rows = rows_of(funnel)
    assert len(rows) == 2 * len(STEPS) * 4  # platforms x steps x GA4's four funnel metrics
    abandonment = [
        (Decimal(r["value"]), json.loads(r["dimensions"]))
        for r in rows
        if r["metric"] == "funnelStepAbandonmentRate"
    ]
    worst_rate, worst = max(abandonment, key=lambda pair: pair[0])
    assert worst_rate == Decimal("0.972222")
    assert worst == {"funnelStepName": "3. Paywall shown", "platform": "Android"}
    step = int(worst["funnelStepName"].split(".", 1)[0])
    _, broken_event = STEPS[step]  # the event of the step users never reach
    assert broken_event == "purchase_started"

    # 3. the code behind the step: list, search, read, history
    listed = await call(site, "repo_list", {"project": PROJECT})
    assert [(r["repo"], r["sync_status"]) for r in listed["repos"]] == [(REPO, "ok")]
    found = await call(
        site,
        "repo_search",
        {"project": PROJECT, "repo": REPO, "pattern": f"log\\('{broken_event}'", "glob": "*.dart"},
    )
    [hit] = [h for h in found["lines"] if h["match"]]
    assert (hit["path"], hit["line"]) == (SCREEN, BREAK_LINE + 1)
    method_start = hit["line"] - 2
    read = await call(
        site,
        "repo_read",
        {
            "project": PROJECT,
            "repo": REPO,
            "path": hit["path"],
            "start_line": method_start,
            "end_line": hit["line"],
        },
    )
    assert read["start_line"] == method_start
    early_returns = [
        method_start + i
        for i, line in enumerate(read["lines"])
        if "Platform.isAndroid" in line and line.rstrip().endswith("return;")
    ]
    assert early_returns == [BREAK_LINE]
    history = await call(site, "repo_log", {"project": PROJECT, "repo": REPO, "path": hit["path"]})
    culprit = history["commits"][0]
    assert culprit["subject"] == "paywall: wait for billing on Android"
    assert culprit["files"] == [SCREEN]

    # 4. the answer: a file and line reference that matches the repo fixture
    answer = f"{hit['path']}:{early_returns[0]}"
    assert answer == f"{SCREEN}:{BREAK_LINE}"
    assert SCREEN_AFTER.splitlines()[BREAK_LINE - 1] == GUARD.rstrip("\n")
    assert (
        SCREEN_AFTER.splitlines()[BREAK_LINE]
        == "    Analytics.log('purchase_started', {'product_id': productId});"
    )
