# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.08: MCP resources and prompts (docs/mcp/instructions.md, ADR-0011, D-11).

Over a real socket with panel-issued tokens, on the demo generation of the P3.07 test:

- ``resources/list`` has ``mia://catalog`` and ``mia://caveats``, ``resources/templates/list`` has
  ``mia://projects/{project_id}``, both ordered;
- each resource is Markdown that starts with its provenance line (U-03): the catalog lists the tables of the
  generation, the caveats list the catalog pitfalls, the project card names apps, IDs, bound sources, repos;
- a project-restricted token reads only its own project card, never another one or the portfolio (U-09); a
  token without the read scope reads no resource;
- ``prompts/list`` has the six method prompts of D-11, each with an optional ``project`` argument; the
  packaged prompt files pass ``instructions:lint`` and a prompt with a rule, threshold or formula fails it;
- a rendered prompt names the project (or asks to resolve it) and carries the method text.
"""

import re
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.exceptions import MCPError

from mia.demo.identity import PROJECT_NAMES, project_slug, reverse_domain
from mia.mcp.guide import SETUP_GUIDE_URI, SETUP_PROMPTS, SOURCE_GUIDE_URI, TOOLS_GUIDE_URI
from mia.mcp.resources import CATALOG_URI, CAVEATS_URI, MEMORY_RULES_URI, PROJECT_URI, PROMPTS, load_prompt
from tests.unit import test_mcp_read_tools
from tests.unit.test_mcp_instructions import REPO, _lint
from tests.unit.test_mcp_read_tools import HABIT, PUZZLE

RULES_PAGE = Path(__file__).resolve().parents[2] / "mia/memory/rules.md"
site = test_mcp_read_tools.site
"""The demo generation behind a real server, shared with the P3.07 acceptance test (module fixture)."""


def _client(site: dict[str, str], who: str) -> Any:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {site[who]}"})
    return http, Client(streamable_http_client(site["url"], http_client=http))


async def read(site: dict[str, str], who: str, uri: str) -> str:
    http, client = _client(site, who)
    async with http, client:
        result = await client.read_resource(uri)
    assert len(result.contents) == 1
    content = result.contents[0]
    assert content.mime_type == "text/markdown"
    return str(content.text)


async def refused(site: dict[str, str], who: str, uri: str) -> str:
    http, client = _client(site, who)
    async with http, client:
        with pytest.raises(MCPError) as caught:
            await client.read_resource(uri)
    return str(caught.value)


# --- resources --------------------------------------------------------------------------------------------


async def test_resources_are_listed_in_order(site: dict[str, str]) -> None:
    http, client = _client(site, "all")
    async with http, client:
        resources = (await client.list_resources()).resources
        templates = (await client.list_resource_templates()).resource_templates
    # P16.16 adds the guide resources (tests/unit/test_mcp_guide.py), P18.14 the memory rules page
    assert [str(r.uri) for r in resources] == [
        CATALOG_URI,
        CAVEATS_URI,
        SETUP_GUIDE_URI,
        TOOLS_GUIDE_URI,
        MEMORY_RULES_URI,
    ]
    assert [t.uri_template for t in templates] == [SOURCE_GUIDE_URI, PROJECT_URI]
    for item in (*resources, *templates):
        assert item.mime_type == "text/markdown"
        assert item.description


async def test_catalog_resource_is_markdown_with_provenance_first(site: dict[str, str]) -> None:
    text = await read(site, "all", CATALOG_URI)
    assert text.startswith("provenance: catalog of warehouse generation 1 published ")
    assert "# MIA catalog" in text
    assert "## core" in text
    assert "## meta" in text
    assert "- `core.ad_perf_campaign_country_daily`: " in text
    assert "Last pull: 20" in text
    assert "Restatement window: " in text
    campaigns = next(line for line in text.splitlines() if line.startswith("- `core.ad_campaigns`: "))
    assert " Columns: platform, account_id, campaign_id, name, " in campaigns  # P14.21


async def test_caveats_resource_lists_catalog_pitfalls(site: dict[str, str]) -> None:
    text = await read(site, "all", CAVEATS_URI)
    assert text.startswith("provenance: catalog of warehouse generation 1 published ")
    assert "## core.ad_campaigns" in text
    assert "- A campaign that promotes no app (web traffic) has no promoted_app_ref" in text


async def test_project_card_names_apps_ids_sources_and_repos(site: dict[str, str]) -> None:
    text = await read(site, "all", f"mia://projects/{PUZZLE}")
    assert text.startswith("provenance: MIA project model and sync state (state.sqlite), read ")
    assert f"# Project {PROJECT_NAMES[0]}" in text
    assert f"- Project ID: `{PUZZLE}`" in text
    for heading in (
        "## Apps",
        "## Bound sources",
        "## Campaigns bound, per source",
        "## Repos",
        "## Warnings",
    ):
        assert heading in text
    assert reverse_domain(project_slug(PROJECT_NAMES[0])) in text
    assert "(connection `" in text


async def test_resources_follow_the_token(site: dict[str, str]) -> None:
    assert f"# Project {PROJECT_NAMES[0]}" in await read(site, "puzzle", f"mia://projects/{PUZZLE}")
    foreign = await refused(site, "puzzle", f"mia://projects/{HABIT}")
    assert "Habit" not in foreign
    assert await refused(site, "puzzle", "mia://projects/portfolio")
    assert await refused(site, "all", "mia://projects/portfolio")
    assert "unknown project" in await refused(site, "all", "mia://projects/prj-nope")
    for uri in (CATALOG_URI, CAVEATS_URI, MEMORY_RULES_URI, f"mia://projects/{PUZZLE}"):
        assert "read scope" in await refused(site, "propose", uri)


async def test_memory_rules_resource(site: dict[str, str], tmp_path: Path) -> None:
    """P18.14: the packaged rules page is served as ``mia://memory/rules`` (Markdown, provenance line first),
    states no numbers (limits are stated by the tools) and passes ``instructions:lint``, which scans it."""
    text = await read(site, "puzzle", MEMORY_RULES_URI)
    first, rest = text.split("\n", 1)
    assert first.startswith("provenance: MIA ")
    assert "mia/memory/rules.md" in first
    packaged = RULES_PAGE.read_text(encoding="utf-8")
    assert rest.lstrip("\n") == packaged
    assert packaged.startswith("# Project memory rules\n")
    for needle in ("memory_write", "memory_log", "runlog", "secret", "untrusted", "ADR-0053"):
        assert needle in packaged, needle
    assert not re.search(r"\d", packaged.replace("ADR-0053", "")), "the rules page states no numbers"
    lint = _lint()
    assert "backend/mia/memory/rules.md" in lint.targets(str(REPO))
    assert lint.check(str(REPO), ["backend/mia/memory/rules.md"]) == []
    planted = tmp_path / "backend/mia/memory/rules.md"
    planted.parent.mkdir(parents=True)
    planted.write_text("# Rules\n\nKeep at most 30 notes (ADR-0054).\n", encoding="utf-8")
    assert any("number" in p for p in lint.check(str(tmp_path), ["backend/mia/memory/rules.md"]))
    planted.unlink()
    assert any("missing" in p for p in lint.check(str(tmp_path), ["backend/mia/memory/rules.md"]))


async def test_project_card_renders_the_memory_brief(site: dict[str, str]) -> None:
    """P18.14: the project card carries the brief of ``project_overview`` (escaped, one line), or the
    empty-memory sentence for a project without notes."""
    card = await read(site, "all", f"mia://projects/{PUZZLE}")
    assert "## Project memory" in card
    section = card.split("## Project memory\n", 1)[1]
    assert f"project memory of {PROJECT_NAMES[0]}: " in section
    assert "[[campaign-naming]]" in section
    empty = await read(site, "all", f"mia://projects/{HABIT}")
    assert "No project memory yet; when the user states lasting facts about this app, read" in empty
    assert "mia://memory/rules and write them with memory_write." in empty


# --- prompts ----------------------------------------------------------------------------------------------

SIX = (
    "growth_review",
    "adset_triage",
    "funnel_investigation",
    "country_expansion",
    "keyword_opportunities",
    "attribution_health",
)


def test_six_prompt_files_ship_and_pass_instructions_lint() -> None:
    assert tuple(PROMPTS) == SIX
    lint = _lint()
    targets = lint.targets(str(REPO))
    for name in SIX:
        rel = f"backend/mia/mcp/prompts/{name}.md"
        assert rel in targets
        packaged = Path(__file__).resolve().parents[2] / "mia/mcp/prompts" / f"{name}.md"
        assert packaged.read_text(encoding="utf-8") == load_prompt(name)
        assert load_prompt(name).isascii()
        assert lint.check(str(REPO), [rel]) == []
    assert lint.check(str(REPO)) == []


@pytest.mark.parametrize(
    "line",
    [
        "| ROAS | action |",
        "If ROAS drops below 1.2, look elsewhere.",
        "Pause the ad set when installs fall.",
        "Compute ROAS as revenue / spend.",
        "Treat a 30% drop as a signal.",
    ],
)
def test_instructions_lint_catches_a_rule_in_a_prompt(tmp_path: Path, line: str) -> None:
    lint = _lint()
    prompts = tmp_path / "backend/mia/mcp/prompts"
    prompts.mkdir(parents=True)
    (prompts / "bad.md").write_text(f"# Bad\n\n{line}\n", encoding="utf-8")
    assert lint.check(str(tmp_path), ["backend/mia/mcp/prompts/bad.md"]) != []


async def test_six_prompts_are_listed_and_render_a_method(site: dict[str, str]) -> None:
    http, client = _client(site, "all")
    async with http, client:
        prompts = (await client.list_prompts()).prompts
        given = await client.get_prompt("adset_triage", {"project": PUZZLE})
        none = await client.get_prompt("growth_review")
    assert [p.name for p in prompts] == sorted([*SIX, *SETUP_PROMPTS])  # P16.16 setup prompts
    for p in (p for p in prompts if p.name in SIX):
        assert p.title
        assert p.description
        assert [(a.name, a.required) for a in p.arguments or []] == [("project", False)]
    text = given.messages[0].content.text
    assert given.messages[0].role == "user"
    assert text.startswith(f"Project: `{PUZZLE}`.")
    # P9.18: the current state comes from live_entity_get; actions_propose reads it again
    assert "live_entity_get" in text
    assert "actions_capabilities" in text
    assert "actions_propose" in text
    assert load_prompt("adset_triage") in text
    other = none.messages[0].content.text
    assert other.startswith("Project: not given. Find it with `project_resolve`")
