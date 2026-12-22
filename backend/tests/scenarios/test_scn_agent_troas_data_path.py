# SPDX-License-Identifier: AGPL-3.0-only

"""scn_agent_troas_data_path (J-04, P7.08): an MCP client finds, queries and cites the data Q-01 needs.

"What is the tROAS in my <habit app> project?" On a clean data folder the owner's path runs (``mia init``
→ ``mia demo`` → ``mia rebuild-warehouse`` → ``mia mcp-token create --project``) and the service answers
MCP over a real socket with the project-restricted token. The client walks J-04 with MCP tools only:

- ``project_resolve`` turns the free text into the project ID (no guess);
- ``catalog_list`` finds every table the Q-01 row of ``docs/product/core-questions.md`` names (its globs
  expanded against the catalog), each in the published generation with its freshness;
- ``catalog_describe`` gives the keys-only join recipes that connect them (revenue ↔ claims ↔ campaigns,
  spend ↔ ``link.campaign_app`` ↔ apps, money ↔ ``core.fx_rates``) and sample rows of this project only;
- ``sql_query`` reads each table in the project's scope and runs the recipe joins; every answer starts with
  its provenance line and carries structured provenance naming exactly the tables it read, with the last
  pull of each pulled table (U-03);
- the rows are this project's only and another project's token cannot read them (U-09); MIA serves rows,
  the client would compute the ratio itself (U-01); every call is in the audit log.
"""

import asyncio
import contextlib
import fnmatch
import io
import re
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import CallToolResult

from mia.app import create_app
from mia.cli import main
from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES, REFUND_PROJECT_ID
from mia.mcp.server import MCP_PATH

PROJECT, OTHER = REFUND_PROJECT_ID, ADS_PROJECT_ID
QUESTION_TEXT = PROJECT_NAMES[1].lower()
TOKEN_HEADER = "token (shown once, only its hash is stored):"  # noqa: S105 - a CLI label
CORE_QUESTIONS = Path(__file__).resolve().parents[3] / "docs" / "product" / "core-questions.md"
PERF, REVENUE, CLAIMS, FX = (
    "core.ad_perf_campaign_country_daily",
    "core.revenue_events",
    "link.attribution_claims",
    "core.fx_rates",
)
PULLED = {PERF, REVENUE, CLAIMS, FX}  # tables the demo fills from pulls: freshness is known


def q01_patterns() -> list[str]:
    """The tables the Q-01 row of the core question matrix names (``*`` is a glob)."""
    row = next(line for line in CORE_QUESTIONS.read_text(encoding="utf-8").splitlines() if "| Q-01 |" in line)
    needed = row.split("|")[3]
    return re.findall(r"`([a-z]+\.[a-z0-9_*]+)`", needed)


@dataclass
class Run:
    results: dict[str, Any]
    other: list[CallToolResult]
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


def _token(folder: Path, name: str, project: str) -> str:
    lines = _cli(
        "mcp-token", "create", "--name", name, "--project", project, "--data-dir", str(folder)
    ).splitlines()
    return lines[lines.index(TOKEN_HEADER) + 1].strip()


def text(result: CallToolResult) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


def ok(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, text(result)
    assert result.structured_content is not None
    return dict(result.structured_content)


SPEND_BY_APP = (
    "SELECT p.platform, ca.app_id, p.currency, count(*) AS n, count(f.rate) AS with_rate "
    "FROM core.ad_perf_campaign_country_daily p "
    "JOIN link.campaign_app ca ON p.platform = ca.platform AND p.campaign_id = ca.campaign_id "
    "LEFT JOIN core.fx_rates f ON p.source_date = f.source_date AND p.currency = f.quote "
    "GROUP BY ALL ORDER BY ALL"
)
REVENUE_TO_CLAIMS = (
    "SELECT a.claim_source, count(*) AS n, count(a.campaign_id) AS with_campaign, "
    "count(c.campaign_id) AS joined FROM core.revenue_events r JOIN link.attribution_claims a "
    "ON r.provider = 'revenuecat' AND r.user_key = a.user_key AND r.account_id = a.account_id "
    "LEFT JOIN core.ad_campaigns c ON a.platform = c.platform AND a.campaign_id = c.campaign_id "
    "GROUP BY ALL ORDER BY ALL"
)


async def _walk(base: str, token: str) -> dict[str, Any]:
    """J-04 with MCP tools only: resolve → catalog → describe → query."""
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    out: dict[str, Any] = {}
    async with http, Client(streamable_http_client(f"{base}{MCP_PATH}", http_client=http)) as client:
        out["resolve"] = await client.call_tool("project_resolve", {"text": QUESTION_TEXT})
        project = ok(out["resolve"])["project_id"]
        pages = [await client.call_tool("catalog_list", {})]
        while ok(pages[-1])["next_cursor"] is not None:  # the listing pages within the budget (P14.21)
            pages.append(await client.call_tool("catalog_list", {"cursor": ok(pages[-1])["next_cursor"]}))
        out["catalog"] = pages[0]
        out["catalog_tables"] = [t for page in pages for t in ok(page)["tables"]]
        listed = [t["table"] for t in out["catalog_tables"]]
        out["needed"] = sorted(
            {t for pattern in q01_patterns() for t in listed if fnmatch.fnmatchcase(t, pattern)}
        )
        out["describe"] = {
            t: await client.call_tool("catalog_describe", {"table": t, "project": project})
            for t in out["needed"]
        }
        out["rows"] = {
            t: await client.call_tool(
                "sql_query",
                {"project": project, "sql": f"SELECT project_id, count(*) AS n FROM {t} GROUP BY ALL"},  # noqa: S608
            )
            for t in out["needed"]
            if t != FX
        }
        out["rows"][FX] = await client.call_tool(
            "sql_query",
            {"project": project, "sql": f"SELECT count(*) AS n FROM {FX}"},  # noqa: S608
        )
        out["spend"] = await client.call_tool("sql_query", {"project": project, "sql": SPEND_BY_APP})
        out["revenue"] = await client.call_tool("sql_query", {"project": project, "sql": REVENUE_TO_CLAIMS})
    out["project"] = project
    return out


async def _foreign(base: str, token: str) -> list[CallToolResult]:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http, Client(streamable_http_client(f"{base}{MCP_PATH}", http_client=http)) as client:
        return [
            await client.call_tool(
                "sql_query", {"project": PROJECT, "sql": "SELECT count(*) FROM core.revenue_events"}
            ),
            await client.call_tool("catalog_describe", {"table": REVENUE, "project": PROJECT}),
        ]


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Run]:
    root = tmp_path_factory.mktemp("agent-troas-data-path")
    folder, key = root / "data", root / "secrets" / "mia_master_key"
    key.parent.mkdir()
    _cli("init", "--data-dir", str(folder), "--key-file", str(key))
    _cli("demo", "--data-dir", str(folder), "--end", "2026-09-30")
    assert "generation published" in _cli("rebuild-warehouse", "--data-dir", str(folder))
    agent, foreign = _token(folder, "troas-agent", PROJECT), _token(folder, "other-agent", OTHER)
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
        base = f"http://127.0.0.1:{port}"
        results = asyncio.run(_walk(base, agent))
        other = asyncio.run(_foreign(base, foreign))
        yield Run(results, other, folder)
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _cites(result: CallToolResult, tables: set[str]) -> dict[str, Any]:
    """Provenance first (U-03): the line opens the text, the structured form names exactly ``tables``."""
    page = ok(result)
    assert text(result).startswith("provenance: "), text(result)[:200]
    assert list(page)[:2] == ["provenance", "untrusted"]
    cited = {t["table"]: t for t in page["provenance"]["tables"]}
    assert set(cited) == tables, cited
    for table in tables & PULLED:
        assert cited[table]["last_pull"], f"{table} has no freshness"
        assert table in text(result).splitlines()[0]
    return page


def test_project_resolved_from_free_text(run: Run) -> None:
    resolution = ok(run.results["resolve"])
    assert resolution["status"] == "resolved"
    assert resolution["project_id"] == run.results["project"] == PROJECT
    assert resolution["provenance"]


def test_catalog_finds_every_table_q01_names(run: Run) -> None:
    patterns = q01_patterns()
    assert patterns == [
        "core.ad_perf_*_daily",
        "core.revenue_events",
        "link.attribution_claims",
        "core.ad_revenue_*",
        "core.fx_rates",
    ]
    needed = run.results["needed"]
    for pattern in patterns:  # every named table or glob has at least one catalog table
        assert any(fnmatch.fnmatchcase(t, pattern) for t in needed), pattern
    assert {PERF, REVENUE, CLAIMS, FX, "core.ad_revenue_daily"} <= set(needed)
    listed = {t["table"]: t for t in run.results["catalog_tables"]}
    assert all(listed[t]["in_generation"] for t in needed)
    assert all(listed[t]["last_pull"] for t in PULLED)
    assert ok(run.results["catalog"])["provenance"]


def test_describe_gives_keys_only_recipes_and_project_samples(run: Run) -> None:
    described = {t: ok(r) for t, r in run.results["describe"].items()}
    recipes = {t: " ".join(d["join_recipes"]) for t, d in described.items()}
    # revenue ↔ claims ↔ campaigns, by user_key and campaign_id
    assert "link.attribution_claims.user_key" in recipes[REVENUE]
    assert "core.ad_campaigns.campaign_id" in recipes[REVENUE]
    assert "core.fx_rates.quote" in recipes[REVENUE]
    # spend ↔ campaign_app ↔ apps, money ↔ fx
    assert "link.campaign_app.campaign_id" in recipes[PERF]
    assert "core.fx_rates.quote" in recipes[PERF]
    for table, d in described.items():
        assert d["provenance"], table
        assert d["keys"], table
        sample = d["sample"]
        if sample and "project_id" in sample["columns"]:
            at = sample["columns"].index("project_id")
            assert {row[at] for row in sample["rows"]} <= {PROJECT}, table
    assert described[REVENUE]["sample"]["rows"]
    assert described[PERF]["sample"]["rows"]


def test_each_table_is_queried_in_scope_with_provenance(run: Run) -> None:
    counts: dict[str, int] = {}
    for table, result in run.results["rows"].items():
        page = _cites(result, {table})
        assert page["complete"]
        if table == FX:
            counts[table] = int(page["rows"][0][0])
            continue
        assert {r[0] for r in page["rows"]} <= {PROJECT}, table  # U-09: only this project's rows
        counts[table] = sum(int(r[1]) for r in page["rows"])
    for table in (PERF, REVENUE, CLAIMS, FX):
        assert counts[table] > 0, f"{table} is empty on demo data"
    # the demo has no ad-monetized app: the agent sees an empty table, not an error, and says so
    assert counts["core.ad_revenue_daily"] == 0


def test_recipe_joins_run_and_cite_every_table(run: Run) -> None:
    spend = _cites(run.results["spend"], {PERF, "link.campaign_app", FX})
    assert spend["rows"]
    platforms = {r[0] for r in spend["rows"]}
    assert len(platforms) > 1
    assert sum(int(r[4]) for r in spend["rows"]) > 0  # spend rows find an ECB rate of their day

    revenue = _cites(run.results["revenue"], {REVENUE, CLAIMS, "core.ad_campaigns"})
    assert revenue["rows"]
    assert sum(int(r[1]) for r in revenue["rows"]) > 0  # revenue events join their attribution claims
    # demo claims name the media source and campaign by text only: no campaign ID, so the recipe to
    # core.ad_campaigns finds nothing and the agent states the gap; nothing is matched by name (V-07)
    assert all(int(r[3]) <= int(r[2]) for r in revenue["rows"])


def test_another_projects_token_cannot_read_it(run: Run) -> None:
    query, describe = run.other
    assert query.is_error
    assert describe.is_error


def test_every_step_is_audited(run: Run) -> None:
    calls = _cli("mcp-calls", "--data-dir", str(run.folder), "--limit", "1000")
    tools = {line.split("\t")[2] for line in calls.splitlines() if line}
    assert {"project_resolve", "catalog_list", "catalog_describe", "sql_query"} <= tools
