# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.12: the MCP audit (docs/mcp/server.md#audit-and-observability).

- Over a real socket with panel-issued tokens, every ``tools/call`` lands in ``state.sqlite`` →
  ``mcp_calls``: time, token ID, tool, argument summary with the full SQL text, duration, row count, error.
  Refused calls (no scope, foreign project, unknown tool, bad arguments) are recorded with their error.
- No field contains a secret: neither the bearer token nor its hash appears anywhere in the table, and a
  credential value the vault knows is redacted from the arguments and the error.
- ``AuditLog.recent`` (the panel MCP tab's recent-calls view, and ``mia mcp-calls``) lists newest first,
  with the token's name, filtered by token and bounded.
- A failing audit write never changes the agent's result.
"""

import json
import os
import secrets
import shutil
import socket
import sqlite3
import threading
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import CallToolResult
from sqlalchemy import event

from mia.app import create_app
from mia.cli import main
from mia.demo.generator import write_demo
from mia.demo.identity import ADS_PROJECT_ID, REFUND_PROJECT_ID
from mia.mcp.audit import LIST_MAX, RECENT_MAX, SQL_MAX, TEXT_MAX, AuditLog, summarize_arguments
from mia.mcp.server import MCP_PATH, build_server
from mia.mcp.tokens import TokenStore, hash_token
from mia.state import open_state, state_path
from mia.state.generations import PUBLISHED_DIR, GenerationStore, generation_file
from mia.state.projects import ProjectStore
from mia.vault.redact import REDACTED, Redactor
from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
from mia.warehouse.graph import models_dir

PUZZLE = ADS_PROJECT_ID
HABIT = REFUND_PROJECT_ID
AD_TABLE = "core.ad_perf_campaign_country_daily"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    folder = tmp_path_factory.mktemp("audit")
    key = folder / "master_key"
    key.write_bytes(secrets.token_bytes(32))
    os.chmod(key, 0o400)
    engine = open_state(state_path(folder))
    try:
        store = ProjectStore(engine)
        write_demo(folder, store, end=date(2025, 10, 31), months=1)
        target = folder / "mia.duckdb"
        rebuild_warehouse(
            folder / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), store.snapshot()
        )
        published = folder / PUBLISHED_DIR / generation_file(1)
        published.parent.mkdir(exist_ok=True)
        shutil.copyfile(target, published)
        GenerationStore(engine).record_and_switch(1, published.stat().st_size)
        tokens = TokenStore(engine)
        made = {
            "all": tokens.create("laptop"),
            "puzzle": tokens.create("puzzle only", projects=[PUZZLE]),
            "propose": tokens.create("propose only", scopes=["propose"]),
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
        yield {
            "url": f"http://127.0.0.1:{port}{MCP_PATH}",
            "folder": folder,
            "tokens": {who: issued.token for who, issued in made.items()},
            "ids": {who: issued.info.token_id for who, issued in made.items()},
        }
    finally:
        server.should_exit = True
        thread.join(timeout=10)


async def _calls(
    site: dict[str, Any], who: str, calls: list[tuple[str, dict[str, Any]]], mode: str = "auto"
) -> list[CallToolResult]:
    """Tool calls in one session. A 2026-07-28 call without its scope is refused with HTTP 403 before
    dispatch (P16.07, audited too), so the tests that read a scope refusal's tool error use ``legacy``."""
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {site['tokens'][who]}"})
    client = Client(streamable_http_client(site["url"], http_client=http), mode=mode)
    async with http, client:
        return [await client.call_tool(name, args) for name, args in calls]


def _recent(site: dict[str, Any], **kwargs: Any) -> list[Any]:
    engine = open_state(state_path(site["folder"]))
    try:
        return AuditLog(engine).recent(**kwargs)
    finally:
        engine.dispose()


async def test_every_tool_call_is_recorded_with_token_tool_sql_duration_rows_and_error(
    site: dict[str, Any],
) -> None:
    sql = f"SELECT project_id, source_date FROM {AD_TABLE} ORDER BY source_date LIMIT 3"  # noqa: S608
    before = datetime.now(UTC).replace(microsecond=0)
    done = await _calls(
        site,
        "puzzle",
        [
            ("sql_query", {"project": PUZZLE, "sql": sql}),
            ("sql_query", {"project": HABIT, "sql": sql}),  # foreign project: refused
            ("no_such_tool", {}),
            ("sql_query", {"project": PUZZLE}),  # missing sql: refused by the schema
            ("projects_list", {}),
        ],
    )
    assert [r.is_error for r in done] == [False, True, True, True, False]
    calls = _recent(site, token_id=site["ids"]["puzzle"], limit=5)
    assert [c.tool for c in calls] == ["projects_list", "sql_query", "no_such_tool", "sql_query", "sql_query"]
    newest_first = list(reversed(calls))
    ok, foreign, unknown, invalid, listing = newest_first
    for call in calls:
        assert call.token_id == site["ids"]["puzzle"]
        assert call.token_name == "puzzle only"  # noqa: S105 - a token label
        assert datetime.fromisoformat(call.called_at) >= before
        assert call.called_at.endswith("Z")
        assert call.duration_ms >= 0
        json.loads(call.arguments)
    assert json.loads(ok.arguments) == {"project": PUZZLE, "sql": sql}
    assert ok.row_count == 3
    assert ok.error is None
    assert json.loads(foreign.arguments)["project"] == HABIT
    assert foreign.error
    assert "may not read that project" in foreign.error
    assert foreign.row_count is None
    assert unknown.error
    assert "no_such_tool" in unknown.error
    assert invalid.error
    assert "sql" in invalid.error
    assert listing.error is None
    assert listing.row_count is None


async def test_scope_refusals_are_recorded_and_the_token_id_separates_callers(site: dict[str, Any]) -> None:
    (refused,) = await _calls(site, "propose", [("projects_list", {})], mode="legacy")
    assert refused.is_error
    (last,) = _recent(site, token_id=site["ids"]["propose"], limit=1)
    assert last.tool == "projects_list"
    assert last.error
    assert "read" in last.error
    await _calls(site, "all", [("mia_overview", {})])
    newest = _recent(site, limit=1)[0]
    assert (newest.tool, newest.token_id, newest.token_name) == ("mia_overview", site["ids"]["all"], "laptop")
    assert all(c.token_id == site["ids"]["propose"] for c in _recent(site, token_id=site["ids"]["propose"]))


async def test_no_field_of_mcp_calls_holds_a_token_or_its_hash(site: dict[str, Any]) -> None:
    for who in site["tokens"]:
        await _calls(site, who, [("catalog_list", {"search": "campaign"})], mode="legacy")
    db = sqlite3.connect(state_path(site["folder"]))
    try:
        rows = db.execute("SELECT * FROM mcp_calls").fetchall()
    finally:
        db.close()
    assert rows
    dump = "\n".join(repr(r) for r in rows)
    for token in site["tokens"].values():
        assert token not in dump
        assert hash_token(token) not in dump
        assert token.removeprefix("mia_") not in dump


def test_argument_summary_keeps_sql_whole_shortens_the_rest_and_redacts_secrets() -> None:
    long_sql = "SELECT " + ", ".join(f"c{i}" for i in range(3000)) + " FROM core.ad_campaigns"  # noqa: S608 - fixed text
    assert len(long_sql) > TEXT_MAX
    secret = "sk_live_" + "Q" * 24
    redactor = Redactor()
    redactor.register(secret)
    summary = json.loads(
        summarize_arguments(
            {
                "sql": long_sql + f" WHERE note = '{secret}'",
                "project": PUZZLE,
                "params": [*list(range(LIST_MAX + 5)), secret],
                "search": "x" * (TEXT_MAX + 50),
                "quoted": f'"{secret}"\n',
            },
            redactor,
        )
    )
    assert summary["sql"] == long_sql + f" WHERE note = '{REDACTED}'"
    assert summary["project"] == PUZZLE
    assert summary["params"][:LIST_MAX] == list(range(LIST_MAX))
    assert len(summary["params"]) == LIST_MAX + 1
    assert summary["search"].startswith("x" * TEXT_MAX)
    assert len(summary["search"]) < TEXT_MAX + 30
    assert summary["quoted"] == f'"{REDACTED}"\n'
    assert secret not in json.dumps(summary)
    huge = "SELECT 1 -- " + "y" * SQL_MAX
    assert len(json.loads(summarize_arguments({"sql": huge}, redactor))["sql"]) < SQL_MAX + 40


def test_recent_is_newest_first_bounded_and_redacts_errors(tmp_path: Path) -> None:
    engine = open_state(state_path(tmp_path))
    try:
        secret = "ghp_" + "Z" * 30
        redactor = Redactor()
        redactor.register(secret)
        log = AuditLog(engine, redactor=redactor)
        token = TokenStore(engine).create("ci").info.token_id
        for i in range(3):
            log.record(tool=f"t{i}", arguments={}, token_id=token, duration_ms=i)
        log.record(tool="sql_query", arguments={}, token_id=None, duration_ms=-5, error=f"bad {secret}")
        calls = log.recent()
        assert [c.tool for c in calls] == ["sql_query", "t2", "t1", "t0"]
        assert calls[0].error == f"bad {REDACTED}"
        assert calls[0].duration_ms == 0
        assert calls[0].token_id is None
        assert calls[0].token_name is None
        assert calls[1].token_name == "ci"  # noqa: S105 - a token label
        assert [c.tool for c in log.recent(2)] == ["sql_query", "t2"]
        assert len(log.recent(0)) == 1
        assert len(log.recent(RECENT_MAX * 10)) == 4
        assert [c.tool for c in log.recent(token_id=token)] == ["t2", "t1", "t0"]
    finally:
        engine.dispose()


async def test_a_failing_audit_write_never_changes_the_result() -> None:
    class Broken:
        def record(self, **_: Any) -> int:
            raise RuntimeError("disk full")

    seen: list[dict[str, Any]] = []

    class Memory:
        def record(self, **row: Any) -> int:
            seen.append(row)
            return len(seen)

    for log in (Broken(), Memory()):
        server = build_server(audit=lambda log=log: log)  # type: ignore[misc]

        @server.tool(name="echo")
        def echo(text: str) -> str:
            return text

        result = await server.call_tool("echo", {"text": "hi"})
        assert not getattr(result, "is_error", False)
    assert seen
    assert seen[0]["tool"] == "echo"
    assert seen[0]["token_id"] is None
    assert seen[0]["arguments"] == {"text": "hi"}
    assert seen[0]["error"] is None


def test_cli_prints_the_recent_calls(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    engine = open_state(state_path(tmp_path))
    try:
        token = TokenStore(engine).create("desk").info.token_id
        AuditLog(engine).record(
            tool="sql_query", arguments={"sql": "SELECT 1"}, token_id=token, duration_ms=12, row_count=1
        )
    finally:
        engine.dispose()
    assert main(["mcp-calls", "--data-dir", str(tmp_path), "--limit", "5"]) == 0
    out = capsys.readouterr().out
    assert f"{token} (desk)\tsql_query\t12 ms\t1 rows\tok" in out
    assert '"sql": "SELECT 1"' in out


def test_a_call_is_recorded_while_another_connection_commits(data_dir: Path) -> None:
    """P12.10 (first hosted CI run): ``record`` reads the project and then inserts. When another connection
    committed in between, the insert failed with "database is locked" and the audit row was lost."""
    engine = open_state(state_path(data_dir))
    ProjectStore(engine).create_project("Alpha", project_id="p1")
    other = sqlite3.connect(state_path(data_dir), timeout=0, isolation_level=None)
    attempts: list[bool] = []

    def commit_elsewhere(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if not statement.startswith("SELECT projects.project_id"):
            return
        try:
            other.execute("INSERT INTO settings (key, value, updated_at) VALUES ('t.other', '1', '2026')")
        except sqlite3.OperationalError:
            attempts.append(False)  # the audit transaction holds the write lock: nothing slips in between
        else:
            attempts.append(True)

    event.listen(engine, "after_cursor_execute", commit_elsewhere)
    try:
        AuditLog(engine).record(tool="t", arguments={}, token_id=None, duration_ms=1, project="p1")
    finally:
        event.remove(engine, "after_cursor_execute", commit_elsewhere)
        other.close()
    assert len(attempts) == 1
    [call] = AuditLog(engine).recent()
    assert (call.tool, call.project_id) == ("t", "p1")
