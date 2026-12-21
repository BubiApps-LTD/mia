# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.03: the MCP server instructions (docs/mcp/instructions.md, ADR-0011).

- ``mia/mcp/instructions.md`` ships inside the package, is English text with the ten headings of
  docs/mcp/instructions.md in order, stays within 2,500 tokens and passes ``instructions:lint``;
- the same text reaches the agent: in the 2025-11-25 ``initialize`` result and in the 2026-07-28
  ``server/discover`` result, over a real socket with a bearer token.
"""

import importlib.util
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from mia.app import create_app
from mia.mcp.sandbox.compiler import Filter, rule_for
from mia.mcp.server import MCP_PATH, build_server, load_instructions
from mia.warehouse.catalog import catalog_dir, load_catalog
from tests.unit.test_mcp_mount import AUTH, INIT, MCP_HEADERS, OneToken, _serve

REPO = Path(__file__).resolve().parents[3]
TEXT = load_instructions()


def _lint() -> Any:
    spec = importlib.util.spec_from_file_location(
        "instructions_lint", REPO / "infra/scripts/instructions_lint.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("instructions_lint", module)
    spec.loader.exec_module(module)
    return module


def test_instructions_file_ships_in_the_package() -> None:
    packaged = Path(__file__).resolve().parents[2] / "mia/mcp/instructions.md"
    assert packaged.read_text(encoding="utf-8") == TEXT


def test_ten_headings_budget_and_lint() -> None:
    lint = _lint()
    assert tuple(lint.headings(TEXT)) == lint.HEADINGS
    assert len(lint.HEADINGS) == 10
    assert -(-len(TEXT.encode("utf-8")) // 3) <= 2500
    assert TEXT.isascii()  # English text, no stray characters for the agent
    assert lint.check(str(REPO), [lint.INSTRUCTIONS]) == []


def test_server_carries_the_instructions() -> None:
    assert build_server().instructions == TEXT


@pytest.fixture
def base_url(data_dir: Path) -> Iterator[str]:
    yield from _serve(create_app(data_dir=data_dir, token_verifier=OneToken()))


def test_initialize_returns_the_instructions(base_url: str) -> None:
    r = httpx.post(f"{base_url}{MCP_PATH}", json=INIT, headers={**MCP_HEADERS, **AUTH}, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["instructions"] == TEXT


def test_server_discover_returns_the_instructions(base_url: str) -> None:
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "p3-03-test", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    r = httpx.post(
        f"{base_url}{MCP_PATH}",
        json={"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta}},
        headers={
            **MCP_HEADERS,
            **AUTH,
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "server/discover",
        },
        timeout=10,
    )
    assert r.status_code == 200, r.text
    assert r.json()["result"]["instructions"] == TEXT


# --- P14.23: the instructions and prompts name only what exists -------------------------------------------

PROMPTS = sorted((Path(__file__).resolve().parents[2] / "mia/mcp/prompts").glob("*.md"))
TOOL_SHAPE = re.compile(r"^(?:projects?|catalog|sql|sync|repo|actions|entity|live|source_query)_[a-z0-9_]+$")
PARAMETER = re.compile(r"^([a-z_]+):\s*\"[^\"]*\"$")
RELATION = re.compile(r"(?<![\w.])(core|hist|link|meta|raw)\.([a-z_][a-z0-9_]*)(?:\.([a-z_][a-z0-9_]*))?")


def _texts() -> dict[str, str]:
    return {"instructions.md": TEXT} | {p.name: p.read_text(encoding="utf-8") for p in PROMPTS}


async def _tools(data_dir: Path) -> dict[str, set[str]]:
    server = create_app(data_dir=data_dir, token_verifier=OneToken()).state.mcp_server
    return {t.name: set((t.input_schema or {}).get("properties", {})) for t in await server.list_tools()}


async def test_instructions_name_only_real_tools_and_relations(data_dir: Path) -> None:
    """Every backticked tool name and parameter in the instructions and prompts is a registered tool or one of
    its inputs, and every named ``<layer>.<table>[.<column>]`` is a catalog dataset (and column) that a
    project scope can read: an agent told to call ``live_entity_get``, to read ``meta.caveats`` or to pass
    ``scope: "portfolio"`` fails on its first step."""
    tools = await _tools(data_dir)
    parameters = set().union(*tools.values())
    catalog = load_catalog(catalog_dir())
    problems: list[str] = []
    for name, text in _texts().items():
        for code in re.findall(r"`([^`]+)`", text):
            if TOOL_SHAPE.match(code) and code not in tools:
                problems.append(f"{name}: tool `{code}` is not registered")
            param = PARAMETER.match(code)
            if param and param.group(1) not in parameters:
                problems.append(f"{name}: parameter `{code}` is no tool input")
        for layer, table, column in RELATION.findall(text):
            relation = f"{layer}.{table}"
            dataset = catalog.datasets.get(relation)
            if dataset is None:
                problems.append(f"{name}: `{relation}` is no catalog dataset")
                continue
            columns = [c.name for c in dataset.columns]
            if column and column not in columns:
                problems.append(f"{name}: `{relation}.{column}` is no column")
            if rule_for(relation, columns).filter is Filter.PORTFOLIO_ONLY:
                problems.append(f"{name}: `{relation}` is portfolio-only")
    assert problems == [], "\n".join(problems)


def _section(heading: str) -> str:
    return TEXT.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]


def test_instructions_route_revenue_to_revenuecat() -> None:
    """The owner's revenue decision: an app's revenue comes from RevenueCat (plus AdMob or AppLovin MAX ad
    revenue), not from the store finance reports, and conversion goes through core.fx_rates in SQL."""
    money = _section("Time and money")
    for name in ("core.transactions", "core.revenue_events", "core.ad_revenue_daily", "core.fx_rates"):
        assert name in money, name
    assert "RevenueCat" in money
    assert "reconciliation" in money
    # A project with no ad network connected has an empty core.ad_revenue_daily: the agent says ad revenue is
    # not connected and does not estimate it.
    assert "not connected" in money
    assert "do not estimate" in money


def test_instructions_say_rest_revenue_is_partial_until_every_customer_was_read() -> None:
    """P14 review r1 (orchestrator concern): a large RevenueCat project's nightly REST scan is bounded and
    needs several nights before every customer was read once, so core.transactions and core.revenue_events
    can hold only part of the revenue. The agent reads the coverage MIA counts (sync_status scan_coverage,
    P15.11; no longer details_read) and says so; it never fills the gap."""
    money = _section("Time and money")
    assert "scan_coverage" in money
    assert "sync_status" in money
    assert "partial" in money
    assert "check `details_read`" not in money


def test_instructions_name_the_customer_key_next_to_details_read() -> None:
    """P15.16 regression: the per-customer coverage pointer named details_read but not the raw view's key,
    so an agent wrote user_key on raw.revenuecat__customers. details_read and customer_id are written
    together."""
    money = _section("Time and money")
    assert "`details_read` with `customer_id`, the `user_key` of the core tables" in money


def test_instructions_state_the_open_validity_convention() -> None:
    """P15.14 regression: the instructions never mentioned hist versions or valid_to, so an agent that skipped
    catalog_describe filtered `valid_to IS NULL` for current rows. The convention is stated once."""
    restatement = _section("Restatement and maturity")
    assert "valid_to = 'infinity'" in restatement
    assert "never NULL" in restatement


JOINED_TABLE = re.compile(r"\bjoin `((?:core|hist|link|meta|raw)\.[a-z_][a-z0-9_]*)`", re.IGNORECASE)
BARE_COLUMN = re.compile(r"(the fact's )?`([a-z_][a-z0-9_]*)`")


def test_instructions_name_real_columns() -> None:
    """P15.15 regression: the currency sentence told the agent to join core.fx_rates "on the rate day and
    currency", and two sessions wrote `rate_date` and `currency` on core.fx_rates, which has neither. Every
    backticked ``schema.table.column`` is checked by the test above; here every bare backticked column
    named in a sentence that joins a backticked table must be a column of that table (a column marked
    "the fact's" belongs to the other side of the join), and the fx sentence names the real join columns."""
    catalog = load_catalog(catalog_dir())
    problems: list[str] = []
    joins = 0
    for name, text in _texts().items():
        for sentence in re.split(r"(?<=[.;])\s+", text):
            for relation in JOINED_TABLE.findall(sentence):
                joins += 1
                dataset = catalog.datasets.get(relation)
                assert dataset is not None, relation
                columns = {c.name for c in dataset.columns}
                tail = sentence.split(f"`{relation}`", 1)[1]
                for fact_side, column in BARE_COLUMN.findall(tail):
                    if not fact_side and column not in columns and not TOOL_SHAPE.match(column):
                        problems.append(f"{name}: `{column}` is no column of `{relation}`")
    assert problems == [], "\n".join(problems)
    assert joins >= 1
    fx = next(s for s in re.split(r"(?<=[.;])\s+", _section("Time and money")) if "join `core.fx_rates`" in s)
    for column in ("`source_date`", "`quote`"):
        assert column in fx, column
    assert "rate day" not in _section("Time and money")


# --- P16.17: short, generated, pointing to the guide -------------------------------------------------------

CHAR_CAP = 4000
FIRST = 512
SNAPSHOT = Path(__file__).resolve().parents[2] / "mia/mcp/instructions.md"
TEMPLATE = Path(__file__).resolve().parents[2] / "mia/mcp/instructions.md.j2"
TOOL_LIKE = re.compile(
    r"^(?:mia|projects?|catalog|sql|sync|repo|actions?|entity|live|source_query|connections?|setup|human|sources|stream|bindings|app|github|cv|unassigned|settings|logs|mcp|tokens?|oauth|guardrails|system|backups?|warehouse|lake|person|memory)_[a-z0-9_]+$"
)


async def test_instructions_fit_the_cap_and_match_the_render(data_dir: Path) -> None:
    """P16.17 regression: the hand-written instructions were 5,918+ bytes, over Claude Code's 4,096-character
    cap, so a capped client lost the rules at the end, and nothing pointed to the guide resources. Now the
    text is rendered from ``instructions.md.j2`` with the live tool names per scope, stays under 4,000
    characters, its first 512 characters stand alone (what MIA is, U-01, U-02, the guide URIs), and the
    committed snapshot the lint reads equals the render."""
    from mia.mcp.server import render_instructions
    from mia.mcp.tokens import SCOPES
    from mia.mcp.tools import TOOL_SCOPES

    rendered = render_instructions()
    assert load_instructions() == rendered
    assert len(rendered) < CHAR_CAP, len(rendered)
    head = rendered[:FIRST]
    assert "mia://guide/setup" in head
    assert "mia://guide/tools" in head
    assert "does not compute" in head
    assert "human" in head
    assert "approv" in head
    assert SNAPSHOT.read_text(encoding="utf-8") == rendered, "run `uv run mia dev instructions --write`"
    assert TEMPLATE.is_file()
    # Every backticked tool exists on the live server. P21.05: the per-scope tool list left the text (it
    # was about 1,700 of 3,997 characters); `mia://guide/tools` lists every live tool with its scope.
    live = await _tools(data_dir)
    named = {c for c in re.findall(r"`([^`]+)`", rendered) if TOOL_LIKE.match(c)}
    assert named - set(live) == set()
    for scope in SCOPES:
        tools = [n for n, s in TOOL_SCOPES.items() if s == scope]
        if tools:
            assert f"- {scope}: " + ", ".join(f"`{n}`" for n in tools) not in rendered, scope
    # The lint enforces the character cap and the first-paragraph check.
    lint = _lint()
    assert lint.CHAR_CAP == CHAR_CAP
    assert lint.check(str(REPO), [lint.INSTRUCTIONS]) == []


def test_dev_instructions_writes_and_checks_the_snapshot(tmp_path: Path) -> None:
    """``mia dev instructions --write`` refreshes a snapshot; ``--check`` exits 1 on a stale one."""
    from mia.cli import main
    from mia.mcp.server import render_instructions

    out = tmp_path / "instructions.md"
    out.write_text("# stale\n", encoding="utf-8")
    assert main(["dev", "instructions", "--check", "--out", str(out)]) == 1
    assert main(["dev", "instructions", "--write", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == render_instructions()
    assert main(["dev", "instructions", "--check", "--out", str(out)]) == 0
    assert main(["dev", "instructions", "--check"]) == 0  # the committed snapshot is current


# --- P18.14: the brief reaches the agent at conversation start ---------------------------------------------

URI = re.compile(r"mia://[a-z0-9_/{}<>.-]+")


async def test_how_to_start_points_to_the_memory_brief_and_rules(data_dir: Path) -> None:
    """P18.14: one sentence (at most 300 characters) in "How to start" says that ``project_overview`` carries
    the project memory brief, that notes are untrusted context and not data, and points to
    ``mia://memory/rules``; it names only registered tools and resources, and the ten headings and the
    4,000-character cap hold (checked above)."""
    start = _section("How to start")
    sentences = [s for s in re.split(r"(?<=[.])\s+", start) if "mia://memory/rules" in s]
    assert len(sentences) == 1, sentences
    sentence = sentences[0]
    assert len(sentence) <= 300, len(sentence)
    for needle in ("`project_overview`", "brief", "untrusted", "not data", "`mia://memory/rules`"):
        assert needle in sentence, needle
    app = create_app(data_dir=data_dir, token_verifier=OneToken())
    server = app.state.mcp_server
    tools = {t.name for t in await server.list_tools()}
    uris = {str(r.uri) for r in await server.list_resources()} | {
        t.uri_template for t in await server.list_resource_templates()
    }
    named_tools = {c for c in re.findall(r"`([^`]+)`", sentence) if TOOL_LIKE.match(c)}
    assert named_tools, sentence
    assert named_tools <= tools, named_tools - tools
    named_uris = set(URI.findall(sentence))
    assert named_uris <= uris, named_uris - uris
    lint = _lint()
    assert tuple(lint.headings(TEXT)) == lint.HEADINGS
    assert len(TEXT) < CHAR_CAP


# --- P21.05: the first paragraph starts setup -------------------------------------------------------------


def test_first_paragraph_starts_setup() -> None:
    """P21.05 (AS-6, F11): an agent that reads only the first 512 characters starts setup the right way:
    the first paragraph ends within 512 characters and says MIA does not compute, a human approves, start
    with ``setup_status``, the setup method (``mia://guide/setup``), never ask for a secret in chat, and
    where the tool list is (``mia://guide/tools``). The whole text stays under 4,000 characters, counted as
    characters, with no placeholder left, and the committed snapshot equals the render."""
    from mia.mcp.server import render_instructions

    lint = _lint()
    rendered = render_instructions()
    end, para = lint.first_paragraph(rendered)
    assert end <= FIRST, end
    plain = para.replace("`", "")
    for needle in ("setup_status", "does not compute", "approv", "mia://guide/setup", "mia://guide/tools"):
        assert needle in plain, needle
    assert "secret" in plain
    assert "chat" in plain
    assert "setup_status" in lint.FIRST_NEEDS
    assert len(rendered) < CHAR_CAP, len(rendered)
    # characters, not bytes: a non-ASCII character in the template counts once
    assert len("é" * (CHAR_CAP - 1)) == CHAR_CAP - 1
    assert "{{" not in rendered
    assert "}}" not in rendered
    assert "{{" not in TEMPLATE.read_text(encoding="utf-8")
    assert SNAPSHOT.read_text(encoding="utf-8") == rendered
    assert lint.check(str(REPO), [lint.INSTRUCTIONS]) == []
