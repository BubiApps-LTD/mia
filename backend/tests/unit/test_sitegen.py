# SPDX-License-Identifier: AGPL-3.0-only

"""P12.05: the generated getmia.download pages (``mia.sitegen``, ``mia dev site-reference``).

The committed pages under ``site/src/content/docs`` equal what the catalog, the MCP tool schemas and the
connector declarations give; every table and column, every registered tool and every shipped source has its
place; no credential value or token can appear; drift and stale pages are reported and repaired.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from mia import sitegen
from mia.cli import main
from mia.connectors.registry import CONNECTORS
from mia.mcp.tokens import client_snippets
from mia.mcp.tools import forbidden_tool_names, tool_names
from mia.warehouse.catalog import catalog_dir, load_catalog


@pytest.fixture(scope="module")
def pages() -> dict[str, str]:
    return sitegen.generate()


def test_committed_pages_are_current(pages: dict[str, str]) -> None:
    assert sitegen.SITE_DOCS.is_dir(), "site/src/content/docs is missing"
    assert sitegen.diff(pages, sitegen.SITE_DOCS) == [], "run `uv run mia dev site-reference` in backend/"


def test_generation_is_deterministic(pages: dict[str, str]) -> None:
    assert sitegen.generate() == pages


def test_data_dictionary_has_every_table_and_column(pages: dict[str, str]) -> None:
    catalog = load_catalog(catalog_dir())
    assert catalog.datasets
    for name, ds in catalog.datasets.items():
        page = pages[f"reference/data-dictionary/{ds.layer}.md"]
        section = page.split(f"\n## {name}\n", 1)
        assert len(section) == 2, f"{name} has no section"
        body = section[1].split("\n## ", 1)[0]
        for column in ds.columns:
            assert f"| `{column.name}` |" in body, f"{name}.{column.name} missing"
        if any(c.vendor_computed for c in ds.columns):
            assert "vendor_computed" in body
    index = pages["reference/data-dictionary/index.md"]
    for layer in {ds.layer for ds in catalog.datasets.values()}:
        assert f"](/reference/data-dictionary/{layer}/)" in index


def test_mcp_reference_has_every_registered_tool_and_no_approval_tool(pages: dict[str, str]) -> None:
    page = pages["reference/mcp-tools.md"]
    documented = re.findall(r"^## ([a-z0-9_]+)$", page, flags=re.M)
    assert documented == sorted(tool_names())
    assert forbidden_tool_names(documented) == []
    for block in re.findall(r"```json\n(.*?)\n```", page, flags=re.S):
        schemas = json.loads(block)
        assert schemas["inputSchema"]["type"] == "object"
        assert schemas["outputSchema"]["required"][0] == "provenance"
    assert "## Prompts" in page
    assert "## Resources" in page
    assert "`mia://catalog`" in page


def test_every_shipped_source_has_a_guide_with_its_fields_and_hosts(pages: dict[str, str]) -> None:
    for factory in CONNECTORS:
        spec = factory().spec  # type: ignore[attr-defined]
        page = pages[f"sources/{spec.id.replace('_', '-')}.md"]
        assert f'title: "{spec.display_name}"' in page
        for field in spec.auth.credential_schema.get("properties", {}):
            assert f"(`{field}`)" in page, f"{spec.id}: field {field} missing"
        for step in spec.auth.steps:
            if step.url:
                assert f"([open]({step.url}))" in page
        for guide in spec.auth.guides:
            assert f"]({guide.url})" in page
        for domain in spec.egress_domains:
            assert f"- `{domain}`" in page
        for stream in spec.streams:
            assert f"| `{stream.name}` |" in page
        if spec.auth.notice:
            assert ":::caution" in page
    assert len([p for p in pages if p.startswith("sources/")]) == len(CONNECTORS) + 1


def test_a_source_that_cannot_be_connected_yet_says_so(pages: dict[str, str]) -> None:
    """P25.23: a connector marked ``schedulable = False`` (P14.08) says on its guide and in the index that it
    cannot be connected in this version; the index names only the ad platforms you can connect as writable."""
    from mia.connectors.base.card import syncs_on_schedule

    index = pages["sources/index.md"]
    blocked = []
    for factory in CONNECTORS:
        connector = factory()
        spec = connector.spec  # type: ignore[attr-defined]
        page = pages[f"sources/{spec.id.replace('_', '-')}.md"]
        row = next(line for line in index.splitlines() if f"(/sources/{spec.id.replace('_', '-')}/)" in line)
        if syncs_on_schedule(connector):
            assert ":::caution[Not syncing in this version]" not in page, spec.id
            assert sitegen.NOT_YET not in row, spec.id
        else:
            blocked.append(spec.display_name)
            assert ":::caution[Not syncing in this version]" in page, spec.id
            assert f"]({'/sources/' + spec.id.replace('_', '-') + '/'}) {sitegen.NOT_YET} |" in row, row
            assert "Connect it on the" not in page, spec.id
    assert sorted(blocked) == ["Adapty", "Firebase raw events (BigQuery)", "Meta Ads", "TikTok Ads"]
    assert "the four ad platforms" not in index
    assert "(Google Ads, Apple Ads)" in index


def test_client_page_uses_the_panel_snippets_with_a_placeholder_only(pages: dict[str, str]) -> None:
    page = pages["connect-agents.md"]
    for snippet in client_snippets("http://127.0.0.1:8790/mcp", sitegen.PLACEHOLDER_TOKEN).values():
        body = snippet.split("\n", 1)[1] if snippet.startswith("# ") else snippet
        assert body in page
    every = "".join(pages.values())
    assert not re.search(r"mia_[A-Za-z0-9_-]{43}", every), "a real-looking MCP token in the site"
    assert "Generated by `mia dev site-reference`" in page


def test_client_page_names_the_ad_suggestion_steps(pages: dict[str, str]) -> None:
    """P25.37: the site says what the README and the quick start say before a first ad proposal."""
    page = pages["connect-agents.md"]
    assert "## Let your agent suggest ad changes" in page
    section = page.split("## Let your agent suggest ad changes", 1)[1].split("\n## ", 1)[0]
    want = ("Agents & access", "Suggest ad changes", "agent-header", "Guardrails", "Allow ad account changes")
    for words in want:
        assert words in section, words


def test_markdown_is_escaped(pages: dict[str, str]) -> None:
    # catalog text such as "<the day's start in UTC>" must not become an HTML tag outside code spans
    for rel, text in pages.items():
        prose = re.sub(r"```.*?```", "", text, flags=re.S)
        prose = re.sub(r"`[^`\n]*`", "", prose)
        prose = re.sub(r"<!--.*?-->|<https://[^>\s]+>|</?(details|summary)>", "", prose)
        assert not re.search(r"<[a-zA-Z]", prose), f"{rel}: raw HTML-like text"


def test_write_reports_and_repairs_drift_and_stale_pages(tmp_path: Path, pages: dict[str, str]) -> None:
    assert set(sitegen.write(pages, tmp_path)) == {f"{rel}: missing" for rel in pages}
    assert sitegen.diff(pages, tmp_path) == []
    (tmp_path / "sources/old-source.md").write_text("old", encoding="utf-8")
    (tmp_path / "faq.md").write_text("hand-written", encoding="utf-8")  # not generated: left alone
    (tmp_path / "reference/mcp-tools.md").write_text("edited", encoding="utf-8")
    assert sitegen.diff(pages, tmp_path) == [
        "reference/mcp-tools.md: differs",
        "sources/old-source.md: stale (not generated)",
    ]
    sitegen.write(pages, tmp_path)
    assert sitegen.diff(pages, tmp_path) == []
    assert not (tmp_path / "sources/old-source.md").exists()
    assert (tmp_path / "faq.md").read_text(encoding="utf-8") == "hand-written"


def test_cli_check_fails_on_drift_and_write_fixes_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["dev", "site-reference", "--out", str(tmp_path), "--check"]) == 1
    assert "site-reference: connect-agents.md: missing" in capsys.readouterr().err
    assert main(["dev", "site-reference", "--out", str(tmp_path)]) == 0
    assert main(["dev", "site-reference", "--out", str(tmp_path), "--check"]) == 0


def test_check_fails_when_the_reference_omits_a_registered_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # P16.24: a tool whose service sitegen forgets to pass (as `setup=` once was) is missing from the
    # generated page; the check compares against the live tool registry, not only against its own output.
    real = sitegen._lists

    async def without_setup() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        tools, prompts, resources = await real()
        return [t for t in tools if not str(t["name"]).startswith("setup_")], prompts, resources

    monkeypatch.setattr(sitegen, "_lists", without_setup)
    assert main(["dev", "site-reference", "--out", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "site-reference: reference/mcp-tools.md: missing registered tool setup_status" in err
    assert "site-reference: reference/mcp-tools.md: missing registered tool setup_step" in err
    assert main(["dev", "site-reference", "--out", str(tmp_path), "--check"]) == 1
    assert "missing registered tool setup_step" in capsys.readouterr().err


def test_check_catches_a_served_tool_missing_from_the_generator_and_the_registry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # P16.25: a tool from a new service that neither `_lists` nor `TOOLS` knows is still served by the
    # production-built app; the check lists the app's own /mcp server, so it reports the tool.
    import mia.app
    from mia.mcp.server import build_server as real

    def with_new_service(*args: Any, **kwargs: Any) -> Any:
        server = real(*args, **kwargs)

        @server.tool(name="brand_new_tool", description="A tool of a service sitegen does not pass.")
        async def brand_new_tool() -> str:  # pragma: no cover - only listed, never called
            return ""

        return server

    monkeypatch.setattr(mia.app, "build_server", with_new_service)  # what create_app calls
    assert "brand_new_tool" not in tool_names()
    assert "brand_new_tool" in sitegen.served_tool_names()
    assert sitegen.tool_problems(sitegen.generate()) == [
        "reference/mcp-tools.md: missing registered tool brand_new_tool"
    ]
    assert main(["dev", "site-reference", "--out", str(tmp_path)]) == 1
    assert main(["dev", "site-reference", "--out", str(tmp_path), "--check"]) == 1
    assert "missing registered tool brand_new_tool" in capsys.readouterr().err


def test_served_tools_equal_the_registry() -> None:
    assert sorted(sitegen.served_tool_names()) == sorted(tool_names())


def test_reference_lists_the_setup_tools(pages: dict[str, str]) -> None:
    assert sitegen.tool_problems(pages) == []
    page = pages["reference/mcp-tools.md"]
    assert "\n## setup_status\n" in page
    assert "\n## setup_step\n" in page
