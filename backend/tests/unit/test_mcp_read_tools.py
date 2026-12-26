# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.07: the ten MCP read tools (docs/mcp/tools.md).

Over a real socket with panel-issued tokens, on the demo data set built into a published generation and
read by the query worker:

- ``tools/list`` has the ten read tools, each with an input and an output schema and ``readOnlyHint``;
  every data tool takes a mandatory ``project``; no approve/execute tool (U-02);
- every result carries provenance first (U-03) and its text form; the JSON tools' text is the same JSON;
- ``project_resolve`` resolves a clear name and returns candidates without guessing when ambiguous;
- ``sql_query`` runs in the sandbox scoped to the project (U-09), binds ``$`` parameters as literals and
  pages large results with a ``query_id`` that only the same token and project can open;
- a token restricted to one project sees only that project and cannot ask for the portfolio; a token
  without the read scope reads nothing;
- ``catalog_*``, ``project_overview``, ``mia_overview``, ``sync_status`` and ``entity_history`` answer
  from the generation and ``state.sqlite``.
"""

import json
import os
import secrets
import shutil
import socket
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import duckdb
import httpx
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import CallToolResult, TextContent

from mia.app import create_app
from mia.build import build_id
from mia.demo.generator import write_demo
from mia.demo.identity import (
    ADS_PROJECT_ID,
    PROJECT_NAMES,
    REFUND_PROJECT_ID,
    STORY_PROJECT_ID,
    project_slug,
    reverse_domain,
)
from mia.mcp.action_tools import ACTIONS_TOOLS
from mia.mcp.budget import DEFAULT_BUDGET, tokens
from mia.mcp.memory_write_tools import MEMORY_WRITE_TOOLS
from mia.mcp.read_tools import READ_TOOLS
from mia.mcp.reader import Caller, ReadError, ReadService, bind_params, contained_score, match_score
from mia.mcp.repo_tools import REPO_TOOLS
from mia.mcp.sandbox.runner import Worker
from mia.mcp.server import MCP_PATH
from mia.mcp.tokens import SCOPES, TokenStore
from mia.mcp.tools import forbidden_tool_names, tool_names
from mia.state import open_state, state_path
from mia.state.generations import PUBLISHED_DIR, GenerationStore, generation_file
from mia.state.projects import ProjectStore
from mia.supervisor import QueryError, QueryResult, QueryTimeout
from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
from mia.warehouse.graph import models_dir

PUZZLE = ADS_PROJECT_ID
HABIT = REFUND_PROJECT_ID
PUZZLE_NAME = PROJECT_NAMES[0]
PUZZLE_SLUG = project_slug(PUZZLE_NAME)
_first, _second = PROJECT_NAMES[0].split()
PUZZLE_PART = f"{_first} {_second[:3]}"
"""The puzzle game's name with its second word cut to three letters, as an agent might type it."""


def _typo(name: str) -> str:
    """The name with the third letter of each word doubled, a misspelling the fuzzy match still finds."""
    return " ".join(w[:3] + w[2] + w[3:] for w in name.split())


DATA_TOOLS = ("project_overview", "sql_query", "sql_page", "sync_status", "entity_history")
AD_TABLE = "core.ad_perf_campaign_country_daily"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, str]]:
    folder = tmp_path_factory.mktemp("read-tools")
    key = folder / "master_key"
    key.write_bytes(secrets.token_bytes(32))
    os.chmod(key, 0o400)
    engine = open_state(state_path(folder))
    try:
        store = ProjectStore(engine)
        write_demo(folder, store, end=date(2025, 11, 30), months=2)
        target = folder / "mia.duckdb"
        rebuild_warehouse(
            folder / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), store.snapshot()
        )
        published = folder / PUBLISHED_DIR / generation_file(1)
        published.parent.mkdir(exist_ok=True)
        shutil.copyfile(target, published)
        GenerationStore(engine).record_and_switch(1, published.stat().st_size)
        tokens = TokenStore(engine)
        issued = {
            "all": tokens.create("all").token,
            "every": tokens.create("every", scopes=list(SCOPES)).token,  # P25.22: lists the whole registry
            "puzzle": tokens.create("puzzle", projects=[PUZZLE]).token,
            "habit": tokens.create("habit", projects=[HABIT]).token,
            "propose": tokens.create("propose", scopes=["propose"]).token,
        }
    finally:
        engine.dispose()
    app = create_app(master_key_path=key, data_dir=folder)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive(), "uvicorn stopped during startup"
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    try:
        yield {"url": f"http://127.0.0.1:{port}{MCP_PATH}", "folder": str(folder), **issued}
    finally:
        server.should_exit = True
        thread.join(timeout=10)


async def _with(
    site: dict[str, str], who: str, calls: list[tuple[str, dict[str, Any]]]
) -> list[CallToolResult]:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {site[who]}"})
    async with http, Client(streamable_http_client(site["url"], http_client=http)) as client:
        return [await client.call_tool(name, args) for name, args in calls]


async def call(site: dict[str, str], who: str, name: str, **args: Any) -> CallToolResult:
    return (await _with(site, who, [(name, args)]))[0]


def ok(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, result.content
    assert result.structured_content is not None
    return dict(result.structured_content)


def text(result: CallToolResult) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


def error(result: CallToolResult) -> str:
    assert result.is_error, result.structured_content
    return text(result)


# --- the list ----------------------------------------------------------------------------------------------


async def test_the_ten_read_tools_are_listed_with_schemas_and_read_only_hints(site: dict[str, str]) -> None:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {site['every']}"})
    async with http, Client(streamable_http_client(site["url"], http_client=http)) as client:
        tools = (await client.list_tools()).tools
    names = [t.name for t in tools]
    assert names == sorted(tool_names())  # the read tools, source_query_ga4 (P5.02) and sync_request (P8.02)
    assert set(READ_TOOLS) <= set(names)
    assert sorted(tool_names()) == sorted(
        [
            *READ_TOOLS,
            "source_query_ga4",
            "sync_request",
            *REPO_TOOLS,
            *ACTIONS_TOOLS,
            "connection_test",
            "connection_credential_link",
            "setup_status",
            "setup_step",
            "setup_admin_link",
            "human_step_link",
            "human_requests_list",  # P24.10
            "sources_catalog",
            "connections_list",
            "connection_get",
            "connection_create",
            "connection_update",
            "stream_set",
            "stream_history_retry",
            "connection_discover",
            "bindings_set",
            "connection_disconnect",
            "connection_writes_disable",
            "project_create",
            "project_update",
            "project_delete",
            "app_add",
            "app_update",
            "app_remove",
            "github_repos_list",
            "project_repo_add",
            "project_repo_update",
            "project_repo_remove",
            "repo_read_deny_get",
            "repo_read_deny_set",
            "cv_schemas_list",
            "cv_schema_add",
            "cv_schema_remove",
            "unassigned_list",
            "unassigned_assign",
            "settings_get",
            "settings_set",
            "logs_get",
            "mcp_calls_list",
            "activity_list",  # P24.03
            "tokens_list",
            "token_revoke",
            "mcp_token_create",  # P17.21
            "mcp_bundle_get",
            "oauth_clients_list",
            "oauth_client_create",
            "oauth_client_revoke",
            "oauth_grant_revoke",
            "oauth_dcr_set",
            "system_doctor",
            "backup_create",
            "backups_list",
            "warehouse_rebuild",
            "lake_compact",
            "person_purge",
            "memory_index",  # P18.11
            "memory_read",
            "memory_search",
            "memory_history",
            "memory_export",  # P19.06
            *MEMORY_WRITE_TOOLS,  # P18.13
            "memory_settings_get",  # P19.05
            "memory_settings_set",
        ]
    )
    assert forbidden_tool_names(names) == []
    for t in tools:
        assert t.input_schema["type"] == "object", t.name
        assert t.output_schema is not None, t.name
        assert t.output_schema["type"] == "object", t.name
        assert t.annotations is not None, t.name
        writes_state = t.name in (
            "sync_request",
            "actions_propose",
            "actions_cancel",
            "connection_test",
            "connection_credential_link",
            "setup_step",
            "setup_admin_link",
            "connection_create",
            "connection_update",
            "stream_set",
            "stream_history_retry",
            "connection_discover",
            "bindings_set",
            "connection_disconnect",
            "connection_writes_disable",
            "project_create",
            "project_update",
            "project_delete",
            "app_add",
            "app_update",
            "app_remove",
            "project_repo_add",
            "project_repo_update",
            "project_repo_remove",
            "repo_read_deny_set",  # P17.15
            "cv_schema_add",  # P17.16
            "cv_schema_remove",  # P17.16
            "unassigned_assign",  # P17.17
            "settings_set",  # P17.18
            "token_revoke",  # P17.20
            "mcp_token_create",  # P17.21: stores a single-use reveal link
            "oauth_client_create",  # P17.22
            "oauth_client_revoke",  # P17.22
            "oauth_grant_revoke",  # P17.22
            "oauth_dcr_set",  # P17.22
            "guardrails_set",  # P17.24
            "actions_undo_propose",  # P17.26
            "action_verify_manual",  # P17.26
            "actions_review_link",  # P17.27: stores a single-use review link
            "backup_create",  # P17.28
            "warehouse_rebuild",  # P17.29
            "lake_compact",  # P17.29
            "person_purge",  # P17.30
            *MEMORY_WRITE_TOOLS,  # P18.13
            "memory_settings_set",  # P19.05
        )
        assert t.annotations.read_only_hint is (not writes_state), t.name
        # P17.09: disconnect and "Disable writes" delete saved keys; P17.12: project_delete
        destructive = t.name in (
            "connection_disconnect",
            "connection_writes_disable",
            "project_delete",
            "app_remove",  # P17.13
            "project_repo_remove",  # P17.14
            "cv_schema_remove",  # P17.16
            "token_revoke",  # P17.20
            "oauth_client_revoke",  # P17.22
            "oauth_grant_revoke",  # P17.22
            "person_purge",  # P17.30: an erasure, only after the confirm page
            "memory_delete",  # P18.13: held for the owner, then deletes the note
        )
        assert t.annotations.destructive_hint is destructive, t.name
        assert t.description, t.name
        if t.name in (
            *DATA_TOOLS,
            "source_query_ga4",
            "sync_request",
            *REPO_TOOLS,
            *ACTIONS_TOOLS,
            "connection_test",
            "connection_credential_link",
            "connection_create",
            "connection_update",
            "stream_set",
            "stream_history_retry",
            "connection_discover",
            "bindings_set",
            "connection_disconnect",
            "connection_writes_disable",
            "project_delete",
            "app_add",
            "app_update",
            "app_remove",
            "github_repos_list",
            "project_repo_add",
            "project_repo_update",
            "project_repo_remove",
            "cv_schemas_list",
            "cv_schema_add",
            "cv_schema_remove",
            "unassigned_assign",
        ):
            assert "project" in t.input_schema.get("required", []), t.name
    schema = next(t for t in tools if t.name == "sql_query").output_schema
    assert schema is not None
    assert "provenance" in schema["properties"]
    assert schema["required"][0] == "provenance"


# --- projects ----------------------------------------------------------------------------------------------


def test_match_score_prefers_word_prefixes() -> None:
    assert match_score("twitter video download", "Twitter Video Downloader") >= 0.9
    assert match_score(PUZZLE_SLUG.replace("-", ""), reverse_domain(PUZZLE_SLUG)) >= 0.75
    assert match_score("bravo", PROJECT_NAMES[0]) < 0.3


def test_contained_score_finds_a_field_inside_longer_text() -> None:
    text = "VPN Atlantíca: com.xxx.vpnatlantica ve id 1234567890, lütfen"
    assert contained_score(text, "com.xxx.vpnatlantica") == 1.0
    assert contained_score(text, "1234567890") == 1.0
    assert contained_score(text, "VPN Atlantica") == 0.95
    assert contained_score(f"{PUZZLE_PART.lower()} app", PROJECT_NAMES[0]) == 0.9
    assert contained_score("vpn", "vpn") == 0.0  # under four characters
    assert contained_score("12345678901", "1234567890") == 0.0  # a number is matched whole, never a prefix
    assert contained_score("id 1234", "1234567890") == 0.0
    assert contained_score("", PROJECT_NAMES[0]) == contained_score("puzzle", "") == 0.0


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("show me the revenue", "Therapy"),
        ("why does my app crash", "Appointment"),
        ("revenue of pro users", "Productivity"),
        ("all apps revenue last week", "Allspark"),
        ("which game earns most", "Gamebox"),
        ("vpn china revenue", "VPN Atlantica"),
        ("the puzzle app", PROJECT_NAMES[0]),
        ("pro plan churn", "Pro"),
        ("app installs", "app"),
        ("vpn revenue", "vpn"),
    ],
)
def test_contained_score_does_not_take_a_common_word_for_a_project(text: str, value: str) -> None:
    """P14.26 check: a short common word in the text never stands for a field by itself."""
    assert contained_score(text, value) < 0.75


async def test_project_resolve_resolves_or_returns_candidates(site: dict[str, str]) -> None:
    clear, typo, vague, nothing, partial = await _with(
        site,
        "all",
        [
            ("project_resolve", {"text": PUZZLE_PART.lower()}),
            ("project_resolve", {"text": _typo(PROJECT_NAMES[1])}),
            ("project_resolve", {"text": "com.demostudio"}),
            ("project_resolve", {"text": "zzzz qqqq"}),
            ("project_resolve", {"text": PROJECT_NAMES[2].split()[0].lower()}),
        ],
    )
    got = ok(clear)
    assert next(iter(got)) == "provenance"
    assert (got["status"], got["project_id"]) == ("resolved", PUZZLE)
    assert json.loads(text(clear)) == got
    assert ok(typo)["project_id"] == HABIT
    amb = ok(vague)
    assert amb["status"] == "ambiguous"
    assert amb["project_id"] is None
    assert len(amb["candidates"]) == 3
    assert all(0 < c["confidence"] <= 1 for c in amb["candidates"])
    assert ok(nothing)["status"] == "no_match"
    assert ok(partial)["project_id"] == STORY_PROJECT_ID
    restricted = ok(await call(site, "puzzle", "project_resolve", text=PROJECT_NAMES[1].lower()))
    assert restricted["project_id"] is None
    assert all(c["project_id"] == PUZZLE for c in restricted["candidates"])


async def test_project_resolve_text_naming_several_identifiers(site: dict[str, str]) -> None:
    """P14.26: natural text that names the app, its store IDs and extra words resolves to its project."""
    listing = ok(await call(site, "all", "projects_list"))
    apps = next(p["apps"] for p in listing["projects"] if p["project_id"] == PUZZLE)
    adam = next(a["app"] for a in apps if a["app"].isdigit())
    package = next(a["app"] for a in apps if "." in a["app"])
    full, worded, vague, nothing = await _with(
        site,
        "all",
        [
            ("project_resolve", {"text": f"{PUZZLE_PART} (iOS {adam}, Android {package})"}),
            ("project_resolve", {"text": f"{PUZZLE_PART.lower()} app"}),
            ("project_resolve", {"text": "com.demostudio"}),
            ("project_resolve", {"text": "zzzz qqqq"}),
        ],
    )
    got = ok(full)
    assert (got["status"], got["project_id"]) == ("resolved", PUZZLE)
    best = got["candidates"][0]
    assert best["project_id"] == PUZZLE
    assert {adam, package} <= set(best["matched_values"])  # every contained field, with its value
    assert ok(worded)["project_id"] == PUZZLE
    amb = ok(vague)
    assert (amb["status"], amb["project_id"], len(amb["candidates"])) == ("ambiguous", None, 3)
    assert ok(nothing)["status"] == "no_match"
    # a text naming two projects stays ambiguous
    two = ok(await call(site, "all", "project_resolve", text=f"{PROJECT_NAMES[0]} or {PROJECT_NAMES[1]}"))
    assert (two["status"], two["project_id"]) == ("ambiguous", None)
    assert {c["project_id"] for c in two["candidates"]} >= {PUZZLE, HABIT}


async def test_project_resolve_never_shows_a_project_outside_the_token(site: dict[str, str]) -> None:
    """P14.26 check (U-09): another project's name and IDs in the text never reach a one-project token."""
    listing = ok(await call(site, "all", "projects_list"))
    apps = next(p["apps"] for p in listing["projects"] if p["project_id"] == PUZZLE)
    adam = next(a["app"] for a in apps if a["app"].isdigit())
    package = next(a["app"] for a in apps if "." in a["app"])
    got = ok(
        await call(site, "habit", "project_resolve", text=f"{PUZZLE_NAME} (iOS {adam}, Android {package})")
    )
    assert (got["status"], got["project_id"]) != ("resolved", PUZZLE)
    assert got["project_id"] is None
    # only the token's own project may be a weak candidate (shared studio package prefix, spelling)
    assert all(c["project_id"] == HABIT and c["confidence"] < 0.75 for c in got["candidates"])
    assert all(c["matched_values"] == [] for c in got["candidates"])
    shown = json.dumps({k: v for k, v in got.items() if k != "query"}).lower()
    for foreign in (PUZZLE.lower(), "puzzle", adam, package.lower()):
        assert foreign not in shown


async def test_project_resolve_does_not_resolve_a_generic_question(site: dict[str, str]) -> None:
    """P14.26 check: a question with common words names no demo project."""
    replies = await _with(
        site,
        "all",
        [
            ("project_resolve", {"text": "show me the revenue of all apps"}),
            ("project_resolve", {"text": "which app has the most pro users"}),
            ("project_resolve", {"text": "snapshot of revenue"}),
        ],
    )
    for reply in replies:
        assert ok(reply)["status"] != "resolved", ok(reply)


async def test_projects_list_and_overviews_follow_the_token(site: dict[str, str]) -> None:
    listing = ok(await call(site, "all", "projects_list"))
    assert {p["project_id"] for p in listing["projects"]} == {PUZZLE, HABIT, STORY_PROJECT_ID}
    assert listing["portfolio_access"] is True
    assert all(p["apps"] and p["sources"] for p in listing["projects"])
    mine = ok(await call(site, "puzzle", "projects_list"))
    assert [p["project_id"] for p in mine["projects"]] == [PUZZLE]

    overview = ok(await call(site, "all", "mia_overview"))
    assert overview["provenance"].startswith("provenance:")
    assert overview["generation"]["n"] == 1
    assert overview["streams"]
    assert overview["connections"]
    assert overview["pending_proposals"] == 0
    assert overview["mia_build"] == build_id()  # P14.05
    narrow = ok(await call(site, "puzzle", "mia_overview"))
    assert [p["project_id"] for p in narrow["projects"]] == [PUZZLE]
    assert narrow["portfolio_access"] is False
    assert not any("revenuecat-habit" in c["connection_id"] for c in narrow["connections"])

    project = ok(await call(site, "puzzle", "project_overview", project=PUZZLE))
    assert project["project_id"] == PUZZLE
    assert project["apps"]
    assert sum(project["campaigns"].values()) > 0
    assert any(c["last_pull"] for c in project["connections"])
    assert "habit" not in json.dumps(project).lower()


EMPTY_MEMORY = (
    "No project memory yet; when the user states lasting facts about this app, read mia://memory/rules and "
    "write them with memory_write."
)


async def test_project_overview_carries_memory_brief(site: dict[str, str]) -> None:
    """P18.14: an agent that follows the instructions has the project's brief after ``project_overview``
    without asking. The demo seeds the puzzle game with the overview and ads hubs, one topic and a runlog of
    three entries (all system writes, so the three non-runlog notes are unconfirmed); the habit tracker has no
    memory and gets the empty-memory sentence instead of a brief. The brief is the generated one (ADR-0054,
    at most 8,500 B), escaped onto one line and listed in ``untrusted`` (S-08)."""
    from mia.mcp.untrusted import escape
    from mia.memory.budget import MAX_ACTIVE_BODY_BYTES, MAX_BRIEF_BYTES, size
    from mia.memory.index import brief_for
    from mia.memory.store import MemoryStore, NoteContent, WriteMeta

    project = ok(await call(site, "puzzle", "project_overview", project=PUZZLE))
    memory = project["memory"]
    engine = open_state(state_path(Path(site["folder"])))
    try:
        store = MemoryStore(engine)
        notes = store.list(PUZZLE)
        expected = brief_for(store, PUZZLE, PROJECT_NAMES[0], today=datetime.now(UTC).date())
    finally:
        engine.dispose()
    assert size(expected) <= MAX_BRIEF_BYTES
    assert expected.startswith(f"project memory of {PROJECT_NAMES[0]}: 4 notes, ")
    assert memory["brief"] == escape(expected)
    assert "\n" not in memory["brief"]
    assert "[[campaign-naming]]" in memory["brief"]
    assert memory["notes"] == 4
    assert memory["bytes_used"] == sum(size(n.body) for n in notes) > 0
    assert memory["limit"] == MAX_ACTIVE_BODY_BYTES
    assert memory["unconfirmed"] == 3  # overview, ads, campaign-naming; the runlog carries no such flag
    assert memory["stale"] == 0
    assert memory["pending_review"] == 0
    assert "memory.brief" in project["untrusted"]["fields"]
    assert next(iter(project)) == "provenance"

    # A held agent write shows as pending review in the counters and the brief.
    engine = open_state(state_path(Path(site["folder"])))
    try:
        store = MemoryStore(engine)
        ads = store.get(PUZZLE, "ads")
        store.propose(
            PUZZLE,
            "ads",
            NoteContent(kind="ads", title=ads.title, summary=ads.summary, body=ads.body + "\n- Held.\n"),
            action="update",
            meta=WriteMeta(author_kind="agent", actor="t", reason="learned", sources=("conversation",)),
            base_revision=ads.current_revision,
            now=datetime.now(UTC),
        )
    finally:
        engine.dispose()
    held = ok(await call(site, "puzzle", "project_overview", project=PUZZLE))["memory"]
    assert held["pending_review"] == 1
    assert "pending review" in held["brief"]

    empty = ok(await call(site, "habit", "project_overview", project=HABIT))["memory"]
    assert empty == {
        "enabled": True,  # P19.05: memory on by default
        "brief": EMPTY_MEMORY,
        "notes": 0,
        "bytes_used": 0,
        "limit": MAX_ACTIVE_BODY_BYTES,
        "unconfirmed": 0,
        "stale": 0,
        "pending_review": 0,
    }


# --- catalog -----------------------------------------------------------------------------------------------


async def test_catalog_list_and_describe(site: dict[str, str]) -> None:
    listing = ok(await call(site, "all", "catalog_list", layer="core"))
    names = [t["table"] for t in listing["tables"]]
    assert AD_TABLE in names
    assert all(n.startswith("core.") for n in names)
    ad = next(t for t in listing["tables"] if t["table"] == AD_TABLE)
    assert ad["last_pull"] is not None
    assert ad["restatement_window"] == "28 days"
    assert ok(await call(site, "all", "catalog_list", search="campaign"))["tables"]

    bare = ok(await call(site, "all", "catalog_describe", table=AD_TABLE))
    assert bare["provenance"].startswith(f"provenance: {AD_TABLE} (pulled ")
    assert bare["sample"] is None
    assert bare["pitfalls"]
    assert bare["join_recipes"]
    spend = next(c for c in bare["columns"] if c["name"] == "spend")
    assert (spend["unit"], spend["type"]) == ("currency", "DECIMAL(38,9)")
    sampled = ok(await call(site, "puzzle", "catalog_describe", table=AD_TABLE, project=PUZZLE))
    assert sampled["sample"]["rows"]
    if "project_id" in sampled["sample"]["columns"]:
        i = sampled["sample"]["columns"].index("project_id")
        assert {r[i] for r in sampled["sample"]["rows"]} == {PUZZLE}
    assert "unknown table" in error(await call(site, "all", "catalog_describe", table="core.nope"))
    assert "may not read" in error(
        await call(site, "puzzle", "catalog_describe", table=AD_TABLE, project=HABIT)
    )


async def test_column_aliases_are_described_searched_and_named_in_the_refusal(site: dict[str, str]) -> None:
    """P15.17: catalog_describe lists a column's aliases, catalog_list search finds a table by an alias
    (also one the generation did not build) and sql_query's refusal of an alias names the documented column
    first."""
    described = ok(await call(site, "all", "catalog_describe", table="core.revenue_events"))
    occurred = next(c for c in described["columns"] if c["name"] == "occurred_at")
    assert occurred["aliases"] == ["event_at", "event_time"]
    assert next(c for c in described["columns"] if c["name"] == "event_type")["aliases"] == []
    found = [t["table"] for t in ok(await call(site, "all", "catalog_list", search="rate_date"))["tables"]]
    assert found == ["core.fx_rates"], found
    refused = error(
        await call(
            site, "puzzle", "sql_query", project=PUZZLE, sql="SELECT max(event_at) FROM core.revenue_events"
        )
    )
    assert "core.revenue_events has no column event_at" in refused, refused
    assert "closest: occurred_at" in refused, refused
    assert "did you mean occurred_at" in refused, refused


# --- SQL ---------------------------------------------------------------------------------------------------


async def test_sql_query_is_project_scoped_with_provenance_first(site: dict[str, str]) -> None:
    sql = f"SELECT DISTINCT project_id FROM {AD_TABLE}"  # noqa: S608 - fixed name
    mine, everything = await _with(
        site,
        "all",
        [("sql_query", {"project": PUZZLE, "sql": sql}), ("sql_query", {"project": "portfolio", "sql": sql})],
    )
    page = ok(mine)
    assert text(mine).startswith(f"provenance: {AD_TABLE} (pulled ")
    assert page["rows"] == [[PUZZLE]]
    assert page["complete"] is True
    assert page["query_id"] is None
    assert page["provenance"]["tables"][0]["restatement_days"] == 28
    assert page["provenance"]["caveats"]
    assert {r[0] for r in ok(everything)["rows"]} >= {PUZZLE, HABIT}


async def test_public_reference_data_shows_its_freshness_in_every_project_scope(site: dict[str, str]) -> None:
    """The ECB rates belong to no project (a global relation): a project-restricted token still gets their
    last pull in the provenance, without seeing any other project's source (U-03, U-09; P11.02)."""
    sql = "SELECT count(*) AS n FROM core.fx_rates"
    for who, project in (("puzzle", PUZZLE), ("all", HABIT)):
        page = ok(await call(site, who, "sql_query", project=project, sql=sql))
        assert page["rows"][0][0] > 0
        (fx,) = page["provenance"]["tables"]
        assert fx["table"] == "core.fx_rates"
        assert fx["last_pull"] is not None
    tables, _, _ = await _listing(site, "puzzle")  # paged since P14.21
    assert next(t for t in tables if t["table"] == "core.fx_rates")["last_pull"] is not None


async def test_params_are_bound_as_literals(site: dict[str, str]) -> None:
    sql = "SELECT $1 AS a, $2 AS b, $1 AS c"
    got = ok(await call(site, "all", "sql_query", project=PUZZLE, sql=sql, params=["x'; DROP", 3]))
    assert got["rows"] == [["x'; DROP", 3, "x'; DROP"]]
    named = ok(
        await call(site, "all", "sql_query", project=PUZZLE, sql="SELECT $who AS w", params={"who": "me"})
    )
    assert named["rows"] == [["me"]]
    assert "no value" in error(
        await call(site, "all", "sql_query", project=PUZZLE, sql="SELECT $2", params=["a"])
    )
    assert "placeholders" in error(await call(site, "all", "sql_query", project=PUZZLE, sql="SELECT $1"))


@pytest.mark.parametrize("head", ["EXPLAIN", "EXPLAIN ANALYZE", "DESCRIBE", "SUMMARIZE"])
def test_bind_params_keeps_the_statement_keyword(head: str) -> None:
    sql = f"{head} SELECT campaign_id FROM {AD_TABLE} WHERE project_id = $1"  # noqa: S608 - fixed name
    bound = bind_params(sql, [PUZZLE])
    assert bound.startswith(f"{head} SELECT ")
    assert f"'{PUZZLE}'" in bound
    assert bind_params(f"{head.lower()} SELECT $p AS a", {"p": 1}).startswith(f"{head} SELECT ")
    assert bind_params(f"{head} SELECT 1 AS a", None) == f"{head} SELECT 1 AS a"


async def test_explain_describe_summarize_give_the_same_kind_of_result_with_params(
    site: dict[str, str],
) -> None:
    where = f"FROM {AD_TABLE} WHERE project_id"
    for head in ("EXPLAIN", "EXPLAIN ANALYZE", "DESCRIBE", "SUMMARIZE"):
        plain, bound = await _with(
            site,
            "all",
            [
                ("sql_query", {"project": PUZZLE, "sql": f"{head} SELECT campaign_id {where} = '{PUZZLE}'"}),
                ("sql_query", {"project": PUZZLE, "sql": f"{head} SELECT campaign_id {where} = $1",
                               "params": [PUZZLE]}),
            ],
        )  # fmt: skip
        assert ok(bound)["columns"] == ok(plain)["columns"], head
        assert ok(bound)["columns"] != ["campaign_id"], head  # a plan or a column summary, not the rows


async def test_large_results_page_by_query_id_bound_to_token_and_project(site: dict[str, str]) -> None:
    sql = f"SELECT * FROM {AD_TABLE} ORDER BY source_date, campaign_id, country"  # noqa: S608 - fixed name
    first = ok(await call(site, "all", "sql_query", project=PUZZLE, sql=sql, budget=1000))
    qid = first["query_id"]
    assert qid
    assert not first["complete"]
    assert first["rows_shown"] < first["total_rows"]
    nxt, wrong_project = await _with(
        site, "all", [("sql_page", {"project": PUZZLE, "query_id": qid, "budget": 1000}),
                      ("sql_page", {"project": HABIT, "query_id": qid})],
    )  # fmt: skip
    second = ok(nxt)
    assert second["offset"] == first["rows_shown"]
    assert text(nxt).startswith("provenance: ")
    assert "query_id" in error(wrong_project)
    assert "query_id" in error(await call(site, "puzzle", "sql_page", project=PUZZLE, query_id=qid))


async def test_scope_refusals(site: dict[str, str]) -> None:
    sql = "SELECT 1 AS one"
    portfolio, other, unknown, missing = await _with(
        site,
        "puzzle",
        [
            ("sql_query", {"project": "portfolio", "sql": sql}),
            ("sql_query", {"project": HABIT, "sql": sql}),
            ("sync_status", {"project": "prj-nope"}),
            ("project_overview", {"project": ""}),
        ],
    )
    assert "portfolio" in error(portfolio)
    assert "may not read" in error(other)
    assert "may not read" in error(unknown)
    assert "project" in error(missing)
    assert "unknown project" in error(await call(site, "all", "project_overview", project="prj-nope"))
    # P16.07: a 2026-07-28 call without the tool's scope is answered 403 insufficient_scope before dispatch
    async with httpx.AsyncClient() as raw:
        refused = await raw.post(
            site["url"],
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "projects_list", "arguments": {}},
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {site['propose']}",
                "MCP-Protocol-Version": "2026-07-28",
                "Mcp-Method": "tools/call",
                "Mcp-Name": "projects_list",
            },
            timeout=10,
        )
    assert refused.status_code == 403
    assert 'scope="read"' in refused.headers["www-authenticate"]
    assert "read scope" in refused.json()["error_description"]
    assert "rejected" in error(
        await call(site, "all", "sql_query", project=PUZZLE, sql="DROP TABLE core.projects")
    )
    assert "rejected" in error(
        await call(site, "all", "sql_query", project=PUZZLE, sql="SELECT * FROM read_csv('/etc/passwd')")
    )
    assert "as_of" in error(await call(site, "all", "sql_query", project=PUZZLE, sql=sql, as_of="yesterday"))
    for extreme in ("9999-12-31T23:59:59-05:00", "0001-01-01T00:00:00+05:00"):  # P7.16: no OverflowError
        assert "as_of must be an ISO 8601" in error(
            await call(site, "all", "sql_query", project=PUZZLE, sql=sql, as_of=extreme)
        )


# --- sync and history --------------------------------------------------------------------------------------


async def test_sync_status_and_entity_history(site: dict[str, str]) -> None:
    status = ok(await call(site, "puzzle", "sync_status", project=PUZZLE))
    assert status["scope"] == PUZZLE
    assert status["streams"]
    # P11.47: a stream MIA never pulls is listed with its reason and no pulls; every other one was pulled
    assert all(s["last_pull"] for s in status["streams"] if s["will_not_sync"] is None)
    never = {s["stream"]: s["will_not_sync"] for s in status["streams"] if s["will_not_sync"]}
    assert never["webhook_events"].startswith("not scheduled: ")
    sources = {s["source"] for s in status["streams"]}
    assert "revenuecat" in sources
    only = ok(await call(site, "all", "sync_status", project="portfolio", source="meta_ads"))
    assert {s["source"] for s in only["streams"]} == {"meta_ads"}

    history = await call(site, "puzzle", "entity_history", project=PUZZLE, entity_id="123")
    got = ok(history)
    assert text(history).startswith("provenance: hist.ad_entity_changes")
    assert got["rows"] == []
    # hist.ad_entity_changes exists since P7.05: an entity without changes is an empty page, no warning
    assert not got.get("warning")


# --- P14.06: the built-in ECB source is visible in every scope -------------------------------------------

SOLO = "prj-solo"


def _publish(engine: Any, folder: Any, n: int) -> None:
    target = folder / "mia.duckdb"
    graph, catalog = load_models(models_dir()), load_catalog(catalog_dir())
    rebuild_warehouse(folder / "lake", target, graph, catalog, ProjectStore(engine).snapshot())
    published = folder / PUBLISHED_DIR / generation_file(n)
    published.parent.mkdir(exist_ok=True)
    shutil.copyfile(target, published)
    GenerationStore(engine).record_and_switch(n, published.stat().st_size)


@pytest.fixture(scope="module")
def ecb_site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    """A connect-mode install with one project, the built-in ECB connection planned but never pulled."""
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.state.builtin import ensure_builtin_connections
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY

    folder = tmp_path_factory.mktemp("ecb-status")
    key = folder / "master_key"
    key.write_bytes(secrets.token_bytes(32))
    os.chmod(key, 0o400)
    engine = open_state(state_path(folder))
    try:
        set_setting(engine, MODE_KEY, "connect")
        ProjectStore(engine).create_project("Solo", project_id=SOLO)
        ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()})
        (folder / "lake").mkdir()
        _publish(engine, folder, 1)
        tokens = TokenStore(engine)
        issued = {"all": tokens.create("all").token, "solo": tokens.create("solo", projects=[SOLO]).token}
    finally:
        engine.dispose()
    # no scheduler: the module-scoped app starts before the per-test RUN_SCHEDULER switch, and a real one
    # would pull the built-in ECB source from the network
    app = create_app(master_key_path=key, data_dir=folder, scheduler=False)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive(), "uvicorn stopped during startup"
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    try:
        yield {"url": f"http://127.0.0.1:{port}{MCP_PATH}", "folder": folder, **issued}
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _ecb_warnings(result: dict[str, Any]) -> list[str]:
    return [w for w in result["warnings"] if "ECB exchange rates" in w]


async def test_builtin_ecb_status_is_visible_in_every_scope(ecb_site: dict[str, Any]) -> None:
    """P14.06: a never-pulled built-in ECB source is a warning in the overviews and a sync_status row with
    health in project and portfolio scope; after a pull the warning is gone."""
    from datetime import UTC, datetime, timedelta

    from mia.connectors.base.http import make_client
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.connectors.ecb_fx.fake import FakeEcbApi
    from mia.lake.writer import LakeWriter
    from mia.scheduler import JobKind, JobQueue, Priority
    from mia.state.builtin import BUILTIN_ECB_FX
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY

    for who in ("solo", "all"):
        # P24.85: no real source yet, so the built-in pull waits and the warning says so
        (warning,) = _ecb_warnings(ok(await call(ecb_site, who, "mia_overview")))
        assert "off until the first real source is connected" in warning
        assert "demo" not in warning  # a connect-mode install
    assert _ecb_warnings(ok(await call(ecb_site, "solo", "project_overview", project=SOLO)))
    for who, project in (("solo", SOLO), ("all", "portfolio")):
        status = ok(await call(ecb_site, who, "sync_status", project=project))
        (row,) = [s for s in status["streams"] if (s["source"], s["stream"]) == ("ecb_fx", "daily_rates")]
        assert row["health"] == "never_synced"
        assert _ecb_warnings(status)

    today = datetime.now(UTC).date()
    connector = EcbFxConnector()

    def finished_job(engine: Any, day: date) -> None:
        queue, at = JobQueue(engine), datetime(day.year, day.month, day.day, tzinfo=UTC)
        job = queue.enqueue(JobKind.PULL, BUILTIN_ECB_FX, "daily_rates", priority=Priority.PULL, now=at)
        assert job is not None
        assert queue.claim(job, at)
        queue.complete(job, at)

    async def pull_and_publish(n: int, start: int, end: int, *, real_source: bool = False) -> None:
        await connector.pull_to_lake(
            make_client(connector.egress_domains, FakeEcbApi()),
            LakeWriter(ecb_site["folder"] / "lake"),
            today - timedelta(days=start),
            today - timedelta(days=end),
        )
        engine = open_state(state_path(ecb_site["folder"]))
        try:
            finished_job(engine, today - timedelta(days=end))
            if real_source:
                ProjectStore(engine).add_connection(
                    "conn-real",
                    source="revenuecat",
                    level="project",
                    display_name="Real",
                    owner_project_id=SOLO,
                )
            _publish(engine, ecb_site["folder"], n)
        finally:
            engine.dispose()

    # P24.85 pre-merge review: pulls of an earlier version, old by now, and still no real source: the pull is
    # off on purpose, so the warning says that and not that the rates are stale
    await pull_and_publish(2, 46, 40)
    for who in ("solo", "all"):
        (warning,) = _ecb_warnings(ok(await call(ecb_site, who, "mia_overview")))
        assert "off until the first real source is connected" in warning
        assert f"; 1 earlier pull stays in the lake (last {today - timedelta(days=40)}" in warning
        assert "older than the last fixing day" not in warning
        assert "demo" not in warning
    (warning,) = _ecb_warnings(ok(await call(ecb_site, "solo", "sync_status", project=SOLO)))
    assert "1 earlier pull stays in the lake" in warning
    engine = open_state(state_path(ecb_site["folder"]))
    try:  # the same install in demo mode: the sample rates are named
        set_setting(engine, MODE_KEY, "demo")
        (warning,) = _ecb_warnings(ok(await call(ecb_site, "all", "mia_overview")))
        assert "core.fx_rates holds the demo's sample rates" in warning
        assert "1 earlier pull stays in the lake" in warning
        assert "and replaces the sample rates on overlapping days" in warning
        finished_job(engine, today - timedelta(days=39))
        (warning,) = _ecb_warnings(ok(await call(ecb_site, "all", "mia_overview")))
        assert f"; 2 earlier pulls stay in the lake (last {today - timedelta(days=39)}" in warning
        assert "and replace the sample rates on overlapping days" in warning
        set_setting(engine, MODE_KEY, "connect")
    finally:
        engine.dispose()

    await pull_and_publish(3, 6, 0, real_source=True)
    for who in ("solo", "all"):
        assert _ecb_warnings(ok(await call(ecb_site, who, "mia_overview"))) == []
    status = ok(await call(ecb_site, "solo", "sync_status", project=SOLO))
    (row,) = [s for s in status["streams"] if (s["source"], s["stream"]) == ("ecb_fx", "daily_rates")]
    assert row["pulls"] > 0
    assert row["covered_through"] is not None
    # P14 review r1: SQL on the pull metadata agrees with sync_status in project scope (built-in ECB pulls)
    sql = "select count(*) from meta.pulls where source = 'ecb_fx'"
    for who, project in (("solo", SOLO), ("all", "portfolio")):
        counted = ok(await call(ecb_site, who, "sql_query", project=project, sql=sql))
        assert counted["rows"][0][0] > 0, who
    published = "select count(*) from raw.published_pulls where source = 'ecb_fx'"
    counted = ok(await call(ecb_site, "solo", "sql_query", project=SOLO, sql=published))
    assert counted["rows"][0][0] > 0


# --- P14.07: a documented table the generation lacks is named with its reason ------------------------------


class _FileWorker:
    """The query worker over one generation file (the real worker is covered above)."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._conn = duckdb.connect(str(path), read_only=True)

    def query(self, sql: str, *, max_rows: int = 10_000, **_: Any) -> QueryResult:
        try:
            cur = self._conn.execute(sql)
        except duckdb.Error as exc:
            raise QueryError(type(exc).__name__, str(exc)) from exc
        rows = cur.fetchmany(max_rows + 1)
        return QueryResult(
            tuple(d[0] for d in cur.description), tuple(rows[:max_rows]), len(rows) > max_rows, self._path
        )


def test_unbuilt_cataloged_table_is_named_with_its_reason(tmp_path: Path) -> None:
    """A build with ``declared={}`` and no ECB pull leaves core.fx_rates waiting: catalog_list,
    catalog_describe and sql_query all say it is not built and why, never a bare "does not exist"."""
    engine = open_state(state_path(tmp_path))
    try:
        store = ProjectStore(engine)
        store.create_project("Solo", project_id="prj-solo")
        (tmp_path / "lake").mkdir()
        target = tmp_path / "mia.duckdb"
        result = rebuild_warehouse(
            tmp_path / "lake",
            target,
            load_models(models_dir()),
            load_catalog(catalog_dir()),
            store.snapshot(),
            declared={},
        )
        assert "core.fx_rates" in result.report.waiting
        published = tmp_path / PUBLISHED_DIR / generation_file(1)
        published.parent.mkdir(exist_ok=True)
        shutil.copyfile(target, published)
        GenerationStore(engine).record_and_switch(1, published.stat().st_size)
        worker = _FileWorker(published)
        reader = ReadService(lambda: engine, lambda: cast("Worker", worker))
        caller = Caller("tok_solo", ("read",), ("prj-solo",))

        described = reader.catalog_describe(caller, "core.fx_rates")
        assert described["in_generation"] is False
        assert "ecb_fx/daily_rates" in str(described["not_built_reason"])
        listed = {t["table"]: t for t in reader.catalog_list(caller)["tables"]}
        assert listed["core.fx_rates"]["in_generation"] is False
        assert listed["core.fx_rates"]["not_built_reason"] == described["not_built_reason"]
        assert listed["core.projects"]["in_generation"] is True
        assert listed["core.projects"]["not_built_reason"] is None
        assert reader.catalog_describe(caller, "core.projects")["not_built_reason"] is None
        # P14 review r1: the recommended project listing keeps an unbuilt table with its reason, never folded
        # into the "no rows in this project" count
        scoped = reader.catalog_list(caller, project="prj-solo")
        in_project = {t["table"]: t for t in scoped["tables"]}
        assert in_project["core.fx_rates"]["not_built_reason"] == described["not_built_reason"]
        assert in_project["core.fx_rates"]["has_rows"] is None
        assert scoped["not_built"] >= 1
        page, _ = reader.catalog_page(caller, project="prj-solo", search="fx_rates")
        assert "core.fx_rates |" in page
        assert "1 table(s) not built in this generation" in page

        with pytest.raises(ReadError) as refused:
            reader.sql_query(caller, "prj-solo", "SELECT * FROM core.fx_rates")
        message = str(refused.value)
        assert "not built" in message
        assert "generation 1" in message
        assert str(described["not_built_reason"]) in message
        assert "does not exist" not in message

        with pytest.raises(ReadError, match="does not exist"):
            reader.sql_query(caller, "prj-solo", "SELECT * FROM core.no_such_table")
    finally:
        engine.dispose()


class _FailingProbes(_FileWorker):
    """A worker whose first ``fail`` has_rows probes time out (the query worker under load)."""

    def __init__(self, path: Path, fail: int) -> None:
        super().__init__(path)
        self.fail = fail

    def query(self, sql: str, *, max_rows: int = 10_000, **kw: Any) -> QueryResult:
        if self.fail > 0 and "LIMIT 1" in sql:
            self.fail -= 1
            raise QueryTimeout("QueryTimeout", "query worker timed out")
        return super().query(sql, max_rows=max_rows, **kw)


def test_a_failed_has_rows_probe_is_not_cached_for_the_generation(tmp_path: Path) -> None:
    """P14 review r1: a has_rows probe that fails (a query worker timeout on a loaded host) answers null
    once; the next catalog_list in the same generation and scope probes again and gets the real answer."""
    engine = open_state(state_path(tmp_path))
    try:
        store = ProjectStore(engine)
        store.create_project("Solo", project_id="prj-solo")
        (tmp_path / "lake").mkdir()
        target = tmp_path / "mia.duckdb"
        rebuild_warehouse(
            tmp_path / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()),
            store.snapshot(), declared={},
        )  # fmt: skip
        published = tmp_path / PUBLISHED_DIR / generation_file(1)
        published.parent.mkdir(exist_ok=True)
        shutil.copyfile(target, published)
        GenerationStore(engine).record_and_switch(1, published.stat().st_size)
        worker = _FailingProbes(published, fail=10_000)
        reader = ReadService(lambda: engine, lambda: cast("Worker", worker))
        caller = Caller("tok_solo", ("read",), ("prj-solo",))

        def flag() -> bool | None:
            listed = reader.catalog_list(caller, project="prj-solo", include_empty=True)["tables"]
            flags: dict[str, bool | None] = {t["table"]: t["has_rows"] for t in listed}
            return flags["core.projects"]

        assert flag() is None  # every probe timed out: not known
        worker.fail = 0
        assert flag() is True  # probed again, never the cached failure
    finally:
        engine.dispose()


# --- P14.16: the overviews agree with sync_status per connection --------------------------------------------

PULLED_A = "2026-12-07T09:00:00Z"
PULLED_B = "2026-12-07T13:54:12Z"


class _PullsWorker:
    """A generation holding only ``meta.pulls`` of two google_play lake accounts and a raw view of them."""

    def query(self, sql: str, **_: Any) -> QueryResult:
        from datetime import datetime as _dt

        def result(columns: tuple[str, ...], rows: tuple[tuple[Any, ...], ...]) -> QueryResult:
            return QueryResult(columns, rows, False, Path("generation.duckdb"))

        if "duckdb_columns()" in sql:
            return result(
                ("s", "t", "c", "d"),
                (("meta", "pulls", "source", "VARCHAR"), ("raw", "google_play__releases", "x", "VARCHAR")),
            )
        if "FROM meta.pulls" in sql:
            rows = []
            for account, n, at in (("dev-a", 2, PULLED_A), ("dev-b", 9, PULLED_B)):
                ms = int(_dt.fromisoformat(at.replace("Z", "+00:00")).timestamp() * 1000)
                rows.append(("google_play", "releases", account, n, ms, ms, "ok", at[:10], 0, at[:10]))
            return result(("source",), tuple(rows))
        return result((), ())


def _two_play_projects(tmp_path: Path) -> Any:
    from mia.state.connections import record_lake_account

    engine = open_state(tmp_path / "state.sqlite")
    projects = ProjectStore(engine)
    for p in ("a", "b"):
        projects.create_project(f"Project {p.upper()}", project_id=f"prj-{p}")
        projects.add_connection(
            f"conn-play-{p}",
            source="google_play",
            level="project",
            display_name=p,
            owner_project_id=f"prj-{p}",
        )
        record_lake_account(engine, f"conn-play-{p}", "google_play", f"dev-{p}")
    GenerationStore(engine).record_and_switch(1, 1)
    return engine


def test_overview_freshness_per_connection(tmp_path: Path) -> None:
    engine = _two_play_projects(tmp_path)
    try:
        worker = cast("Worker", _PullsWorker())
        service = ReadService(lambda: engine, lambda: worker)
        portfolio = Caller("tok_all", ("read",), None)
        only_a = Caller("tok_a", ("read",), ("prj-a",))

        # (a) portfolio: every connection carries its own last pull, the same as project_overview's
        overview = service.mia_overview(portfolio)
        last = {c["connection_id"]: c["last_pull"] for c in overview["connections"]}
        assert last == {"conn-play-a": PULLED_A, "conn-play-b": PULLED_B}
        for p in ("a", "b"):
            [c] = service.project_overview(portfolio, f"prj-{p}")["connections"]
            assert c["last_pull"] == last[f"conn-play-{p}"]

        # (b) a token for A sees A's own pull time and counts only, never B's
        overview = service.mia_overview(only_a)
        assert [(c["connection_id"], c["last_pull"]) for c in overview["connections"]] == [
            ("conn-play-a", PULLED_A)
        ]
        assert [(s["connection_id"], s["pulls"]) for s in overview["streams"]] == [("conn-play-a", 2)]
        [c] = service.project_overview(only_a, "prj-a")["connections"]
        assert c["last_pull"] == PULLED_A
        # the provenance freshness of a google_play table follows A's accounts only (FreshnessLookup)
        described = service.catalog_describe(only_a, "raw.google_play__releases")
        assert described["last_pull"] == PULLED_A
        assert PULLED_B not in described["provenance"]
        [listed] = [
            t for t in service.catalog_list(only_a)["tables"] if t["table"] == "raw.google_play__releases"
        ]
        assert listed["last_pull"] == PULLED_A
        assert service.catalog_describe(portfolio, "raw.google_play__releases")["last_pull"] == PULLED_B
    finally:
        engine.dispose()


def test_overview_reports_held_streams(tmp_path: Path) -> None:
    from mia import __version__
    from mia.doctor import check_sources
    from mia.state.holds import StreamHoldStore, current_basis

    engine = _two_play_projects(tmp_path)
    try:
        StreamHoldStore(engine).hold(
            "conn-play-a",
            "vitals_daily",
            kind="permission",
            reason="HTTP 403: the caller lacks access",
            basis=current_basis(engine, "conn-play-a", __version__),
            now=datetime(2026, 12, 7, 2, 0, tzinfo=UTC),
        )
        worker = cast("Worker", _PullsWorker())
        service = ReadService(lambda: engine, lambda: worker)
        overview = service.mia_overview(Caller("tok_all", ("read",), None))
        expected = (
            "stream conn-play-a/vitals_daily: needs attention (held: permission) since 2026-12-07T02:00:00Z"
        )
        assert [w for w in overview["warnings"] if w.startswith(expected)], overview["warnings"]
        assert overview["held_streams"] == 1
        project = service.project_overview(Caller("tok_a", ("read",), ("prj-a",)), "prj-a")
        assert [w for w in project["warnings"] if w.startswith(expected)]
        assert project["held_streams"] == 1
        assert service.project_overview(Caller("tok_b", ("read",), ("prj-b",)), "prj-b")["held_streams"] == 0
        assert "conn-play-a/vitals_daily: held (permission)" in check_sources(engine).detail
    finally:
        engine.dispose()


async def _generation_time(site: dict[str, str]) -> datetime:
    overview = ok(await call(site, "all", "mia_overview"))
    return datetime.fromisoformat(overview["generation"]["published_at"])


@pytest.mark.parametrize("table", ["meta.capabilities", "meta.ga4_report_defs", "raw.published_pulls"])
async def test_meta_tables_built_by_mia_show_the_generation_time(site: dict[str, str], table: str) -> None:
    """Tables MIA builds itself on every generation (from connector declarations or its pull records) are
    as fresh as the generation, never 'no pull yet' (P14.17)."""
    published = await _generation_time(site)
    for who in ("all", "puzzle"):
        sql = f"SELECT count(*) AS n FROM {table}"  # noqa: S608 - a fixed table name
        page = ok(await call(site, who, "sql_query", project=PUZZLE, sql=sql))
        assert "no pull yet" not in page["provenance"]["summary"]
        (entry,) = page["provenance"]["tables"]
        assert entry["state"] == "pulled"
        assert datetime.fromisoformat(entry["last_pull"]).replace(microsecond=0) == published
        assert published.strftime("%Y-%m-%dT%H:%MZ") in page["provenance"]["summary"]


async def test_raw_published_pulls_is_documented(site: dict[str, str]) -> None:
    described = ok(await call(site, "puzzle", "catalog_describe", table="raw.published_pulls"))
    assert described["description"]
    assert described["grain"]
    assert "data_pull_id" in {c["name"] for c in described["columns"]}


# --- P14.19: every raw view is documented -----------------------------------------------------------------


async def test_every_raw_view_is_documented(site: dict[str, str]) -> None:
    """Every raw pull view and its __current view has a catalog entry: description, grain, replacement rule
    (restatement_window), a description for every column and the documented fields_json keys with their
    type and format; no 'undocumented' fallback reaches an agent."""
    listed, _, _ = await _listing(site, "all", layer="raw")  # paged since P14.21
    views = {t["table"]: t for t in listed if t["table"] != "raw.published_pulls"}
    assert "raw.google_play__stats_installs" in views
    assert "raw.google_play__stats_installs__current" in views
    for name, entry in views.items():
        assert "undocumented" not in entry["description"].lower(), name
        assert entry["grain"], name
        assert entry["restatement_window"], name

    for table in ("raw.google_play__stats_installs", "raw.google_play__stats_installs__current"):
        described = ok(await call(site, "all", "catalog_describe", table=table))
        assert described["description"]
        undescribed = [c["name"] for c in described["columns"] if not c["description"]]
        assert undescribed == [], table
        fields = {f["key"]: f for f in described["json_fields"]}
        uninstalls = fields["Daily User Uninstalls"]
        assert uninstalls["type"] == "BIGINT"
        assert uninstalls["json_path"] == '$."Daily User Uninstalls"'
        assert uninstalls["documented"] is True
        assert uninstalls["description"]
        assert fields["Date"]["format"]


# --- P14.21: catalog_list names columns within the budget ---------------------------------------------------


async def _listing(
    site: dict[str, str], who: str, **args: Any
) -> tuple[list[dict[str, Any]], list[str], int]:
    """Every page of a catalog_list call (following ``next_cursor``): the tables, the page texts and the
    ``hidden`` count of the first page."""
    tables: list[dict[str, Any]] = []
    texts: list[str] = []
    hidden = 0
    cursor: str | None = None
    for _ in range(50):
        result = await call(site, who, "catalog_list", **args, **({"cursor": cursor} if cursor else {}))
        if cursor and result.is_error and "stale cursor" in text(result):
            # the site's scheduler published a new generation between two pages: start over, as an agent does
            tables, texts, cursor = [], [], None
            continue
        page = ok(result)
        if not texts:
            hidden = page["hidden"]
        texts.append(text(result))
        tables += page["tables"]
        cursor = page["next_cursor"]
        if cursor is None:
            return tables, texts, hidden
    raise AssertionError("catalog_list did not end its pages")


async def test_listing_starts_over_when_a_new_generation_makes_the_cursor_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A generation published between two catalog_list pages answers "stale cursor" (reader.py); the
    helper then lists again from the first page instead of failing the paging test (seen under K2 load)."""

    def page(tables: list[str], cursor: str | None) -> CallToolResult:
        body = {"tables": [{"table": t} for t in tables], "next_cursor": cursor, "hidden": 0}
        return CallToolResult(
            content=[TextContent(type="text", text=",".join(tables))], structured_content=body
        )

    stale = CallToolResult(
        content=[TextContent(type="text", text="unknown or stale cursor; call catalog_list again")],
        is_error=True,
    )
    answers = [page(["a"], "c1"), stale, page(["a", "b"], "c2"), page(["c"], None)]
    asked: list[dict[str, Any]] = []

    async def fake_call(site: dict[str, str], who: str, name: str, **args: Any) -> CallToolResult:
        asked.append(args)
        return answers.pop(0)

    monkeypatch.setattr(sys.modules[__name__], "call", fake_call)
    tables, texts, _ = await _listing({}, "all", layer="core")
    assert [t["table"] for t in tables] == ["a", "b", "c"]
    assert texts == ["a,b", "c"]
    assert asked == [
        {"layer": "core"},
        {"layer": "core", "cursor": "c1"},
        {"layer": "core"},
        {"layer": "core", "cursor": "c2"},
    ]


async def test_catalog_list_names_columns_within_budget(site: dict[str, str]) -> None:
    """An agent sees the column names before writing SQL (P14.21): every catalog_list entry carries the
    table's columns in catalog_describe's order (hidden columns left out, S-10), the unfiltered listing's
    text fits the default token budget and pages with a cursor, and with a project the tables that have no
    rows in that project are left out and counted in ``hidden``."""
    from mia.mcp.budget import DEFAULT_BUDGET, tokens

    core, _, _ = await _listing(site, "all", layer="core")
    assert core
    built = [t for t in core if t["in_generation"]]
    described = await _with(site, "all", [("catalog_describe", {"table": t["table"]}) for t in built])
    for entry, result in zip(built, described, strict=True):
        expected = [c["name"] for c in ok(result)["columns"] if c["mcp_exposure"] != "hide"]
        assert entry["columns"] == expected, entry["table"]
    campaigns = next(t for t in core if t["table"] == "core.ad_campaigns")
    assert "name" in campaigns["columns"]
    assert "campaign_name" not in campaigns["columns"]

    first = await call(site, "all", "catalog_list")
    first_text = text(first)
    assert tokens(first_text) <= DEFAULT_BUDGET, tokens(first_text)
    assert first_text.startswith("provenance: ")
    assert "core.ad_campaigns" in first_text or ok(first)["next_cursor"] is not None
    everything, texts, _ = await _listing(site, "all")
    assert all(tokens(t) <= DEFAULT_BUDGET for t in texts)
    names = [t["table"] for t in everything]
    assert len(names) == len(set(names))
    assert {t["table"] for t in core} <= set(names)
    assert "core.ad_campaigns |" in "".join(texts)

    scoped, _, hidden = await _listing(site, "all", project=PUZZLE)
    full, _, none_hidden = await _listing(site, "all", project=PUZZLE, include_empty=True)
    assert none_hidden == 0
    empty = [t["table"] for t in full if t["has_rows"] is False]
    assert empty, "the demo has tables with no PUZZLE rows"
    assert hidden == len(empty)
    assert not {t["table"] for t in scoped} & set(empty)
    assert all(t["has_rows"] is not False for t in scoped)
    built_empty = next(t for t in full if t["has_rows"] is False and t["in_generation"])
    count = ok(
        await call(
            site,
            "all",
            "sql_query",
            project=PUZZLE,
            sql=f"SELECT count(*) AS n FROM {built_empty['table']}",  # noqa: S608
        )
    )
    assert count["rows"] == [[0]]


EMPTY = "prj-empty"


async def test_catalog_list_has_rows_follows_the_selected_project_only(site: dict[str, str]) -> None:
    """U-09 (P14.21 check): ``has_rows`` of catalog_list(project=X) is answered in X's scope alone. Another
    project's rows never make a table ``has_rows: true`` for X, the per-scope cache does not leak one
    project's answer into the other's, and a token restricted to one project cannot ask about another."""
    engine = open_state(state_path(Path(site["folder"])))
    try:  # a project with no data yet: every project-scoped table has rows in PUZZLE but none here
        ProjectStore(engine).create_project("Empty", project_id=EMPTY)
    finally:
        engine.dispose()

    async def flags(who: str, project: str) -> tuple[str, dict[str, bool | None]]:
        listed, texts, _ = await _listing(site, who, project=project, include_empty=True)
        return texts[0].splitlines()[0], {t["table"]: t["has_rows"] for t in listed}

    async def counted(project: str, names: list[str]) -> dict[str, bool | None]:
        sql = "SELECT count(*) AS n FROM {}"
        results = await _with(
            site, "all", [("sql_query", {"project": project, "sql": sql.format(n)}) for n in names]
        )
        return {
            n: None if r.is_error else ok(r)["rows"] != [[0]] for n, r in zip(names, results, strict=True)
        }

    # the site's scheduler may publish a new generation (now with EMPTY) at any time: compare within one
    answers: dict[str, dict[str, bool | None]] = {}
    for project in (PUZZLE, HABIT, EMPTY):
        for _ in range(3):
            generation, answer = await flags("all", project)
            names = sorted(n for n, flag in answer.items() if flag is not None)
            truth = await counted(project, names)
            again, cached = await flags("all", project)  # answered from the per-scope cache
            if again != generation:
                continue
            assert cached == answer, project
            for name in names:
                assert answer[name] is (truth[name] is True), (project, name)
            if project == PUZZLE:
                restricted = await flags("puzzle", PUZZLE)
                assert restricted[0] != generation or restricted[1] == answer
            answers[project] = answer
            break
        else:
            raise AssertionError(f"no stable generation for {project}")
    assert answers[PUZZLE][AD_TABLE] is True
    assert answers[HABIT][AD_TABLE] is True
    assert answers[EMPTY][AD_TABLE] is False  # PUZZLE's and HABIT's rows never count for EMPTY
    assert [n for n, flag in answers[EMPTY].items() if flag is False and answers[PUZZLE].get(n)]

    refused = await call(site, "puzzle", "catalog_list", project=HABIT)
    assert refused.is_error


# --- P14.22: caveats per referenced column, not-additive sums, the statement's own LIMIT --------------------

INSTALLS = "core.store_installs_daily"
ZZ_PITFALL = "Country ZZ is Google Play's unknown-country code"  # P14.23: ZZ was wrongly attributed to Apple
REINSTALLS_PITFALL = "first_time_installs excludes reinstalls"
APP_REF_PITFALL = "store_app_ref is the Adam ID"


async def test_footer_quotes_only_caveats_for_referenced_columns(site: dict[str, str]) -> None:
    counted, picked = await _with(
        site,
        "all",
        [
            ("sql_query", {"project": PUZZLE, "sql": f"select count(*) from {INSTALLS}"}),  # noqa: S608
            (
                "sql_query",
                {
                    "project": PUZZLE,
                    "sql": f"select country, sum(first_time_installs) as n from {INSTALLS} group by 1",  # noqa: S608
                },
            ),
        ],
    )
    caveats = ok(counted)["provenance"]["caveats"]
    # P14.23 added three store_installs_daily pitfalls; structuredContent keeps every caveat (U-03)
    assert len(caveats) == 10
    assert all(c["id"] and c["untrusted"] is False for c in caveats)
    body = text(counted)
    for needle in (ZZ_PITFALL, REINSTALLS_PITFALL, APP_REF_PITFALL):
        assert needle not in body
    assert f"{INSTALLS}: 10 more caveats (structuredContent, catalog_describe)" in body
    assert "source text, untrusted" not in body
    body = text(picked)
    assert ZZ_PITFALL in body
    assert REINSTALLS_PITFALL in body
    assert APP_REF_PITFALL not in body
    assert "catalog notes (MIA):" in body
    assert len(ok(picked)["provenance"]["caveats"]) == 10


async def test_sum_over_not_additive_column_warns(site: dict[str, str]) -> None:
    summed, plain = await _with(
        site,
        "all",
        [
            (
                "sql_query",
                {
                    "project": PUZZLE,
                    "sql": "select sum(value) from core.ga4_report_rows where metric='newUsers'",
                },
            ),
            ("sql_query", {"project": PUZZLE, "sql": "select value from core.ga4_report_rows limit 5"}),
        ],
    )
    page = ok(summed)
    (warning,) = page["warnings"]
    assert warning.startswith("sum(core.ga4_report_rows.value): the catalog marks this column not_additive")
    assert "not additive" in warning  # the tagged pitfall (or the column description) is quoted
    lines = text(summed).splitlines()
    assert lines[1] == warning  # before the CSV header
    assert ok(plain)["warnings"] == []
    assert "not_additive" not in text(plain).split("\n", 1)[1].split("catalog notes")[0]


async def test_own_limit_reached_is_noted(site: dict[str, str]) -> None:
    sql = f"select country from {INSTALLS} group by 1 order by 1 limit "  # noqa: S608
    cut, whole = await _with(
        site,
        "all",
        [
            ("sql_query", {"project": PUZZLE, "sql": sql + "3"}),
            ("sql_query", {"project": PUZZLE, "sql": sql + "100000"}),
        ],
    )
    page = ok(cut)
    assert page["rows_shown"] == 3
    assert page["limit_reached"] == 3
    assert page["complete"] is True
    assert "the statement's own LIMIT 3 was reached; more rows may match" in text(cut)
    assert ok(whole)["total_rows"] > 3  # more than 3 countries exist
    assert ok(whole)["limit_reached"] is None
    assert "own LIMIT" not in text(whole)


PILOT_QUERIES = (
    "select country, currency, sum(price) as revenue from core.transactions"
    " where environment = 'production' group by 1, 2",
    "select breakdown_value, sum(install_events) as installs from core.play_stats_daily"
    " where family = 'installs' and breakdown = 'country' group by 1",
    "select source_date, total_average_rating from core.store_ratings_daily"
    " where dimension = 'overview' order by 1",
    "select country, sum(first_time_installs) as n from core.store_installs_daily group by 1",
    "select source_date, quote, rate from core.fx_rates order by 1",
)


@pytest.mark.parametrize("sql", PILOT_QUERIES)
async def test_pilot_queries_quote_every_always_caveat_within_the_budget(
    site: dict[str, str], sql: str
) -> None:
    """P14.22 check: with every catalog pitfall tagged, a pilot-like query's text quotes each table-wide
    caveat in full (none clipped or folded into '+N more') and stays inside the default token budget."""
    page = await call(site, "all", "sql_query", project=PUZZLE, sql=sql)
    body = text(page)
    assert tokens(body) <= DEFAULT_BUDGET
    assert "more in structuredContent" not in body
    for caveat in ok(page)["provenance"]["caveats"]:
        if caveat["always"]:
            quoted = " ".join(caveat["text"].split())
            assert quoted[:200] in body, caveat["id"]


REVENUE_FX_SQL = (
    "select t.store, t.country, t.currency, f.rate, sum(t.price) as revenue, sum(t.price_usd) as revenue_usd"
    " from core.transactions t left join core.fx_rates f"
    " on f.quote = t.currency and f.source_date = t.source_date"
    " where t.environment = 'production' and t.refunded_at is null group by 1, 2, 3, 4"
)


async def test_revenue_fx_join_quotes_every_relevant_caveat_within_the_budget(site: dict[str, str]) -> None:
    """P14.23: the revenue path the instructions teach (core.transactions joined to core.fx_rates) quotes
    every relevant catalog note (table-wide ones and those tagged with a referenced column) in the text form;
    none is folded into '+N more', and the text stays inside the default token budget."""
    page = await call(site, "all", "sql_query", project=PUZZLE, sql=REVENUE_FX_SQL)
    body = text(page)
    assert tokens(body) <= DEFAULT_BUDGET
    assert "more in structuredContent" not in body
    referenced = {
        "price",
        "price_usd",
        "store",
        "country",
        "currency",
        "rate",
        "quote",
        "source_date",
        "environment",
        "refunded_at",
    }
    relevant = [c for c in ok(page)["provenance"]["caveats"] if c["always"] or set(c["columns"]) & referenced]
    assert len(relevant) > 10
    for caveat in relevant:
        quoted = " ".join(caveat["text"].split())
        assert quoted[:200] in body, caveat["id"]
