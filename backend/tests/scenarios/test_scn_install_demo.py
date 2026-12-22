# SPDX-License-Identifier: AGPL-3.0-only

"""scn_install_demo (J-01, P3.14): installation and first data in demo mode.

On a clean machine (an empty data folder, no master key), in the order an owner follows it:

1. the service starts (``docker compose up``) and answers ``/healthz``;
2. ``mia init`` → ``mia demo`` (the full twelve-month demo set) → ``mia rebuild-warehouse``, which now also
   publishes the generation the MCP server reads (T-01);
3. ``mia mcp-token create`` prints the token once with the client snippets (the MCP connection details);
4. an MCP client with that bearer token lists the tools and calls **every** read tool over a real socket.

The first MCP answer must arrive within 5 minutes of the start (J-01, docs/operations/performance.md);
every answer carries provenance first (U-03) and the demo data is really there.
"""

import json
import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import CallToolResult

from mia import cli as cli_module
from mia.app import create_app
from mia.cli import main
from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES
from mia.mcp.read_tools import READ_TOOLS
from mia.mcp.reader import Caller
from mia.mcp.server import MCP_PATH

FIRST_ANSWER_LIMIT_S = 300.0  # J-01: demo mode -> first MCP answer in < 5 min
PUZZLE = ADS_PROJECT_ID
AD_TABLE = "core.ad_perf_campaign_country_daily"
TOKEN_HEADER = "token (shown once, only its hash is stored):"  # noqa: S105 - a CLI label


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def service(tmp_path: Path) -> Iterator[dict[str, Any]]:
    """Start the service on a clean machine: nothing in the data folder, no key file yet."""
    started = time.monotonic()
    folder = tmp_path / "data"
    key = tmp_path / "secrets" / "mia_master_key"
    key.parent.mkdir()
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
        yield {"base": f"http://127.0.0.1:{port}", "folder": folder, "key": key, "started": started}
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def cli(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    code = main(list(argv))
    out = capsys.readouterr()
    assert code == 0, f"mia {' '.join(argv)} exited {code}: {out.err}"
    return out.out


def text(result: CallToolResult) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


def ok(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, text(result)
    assert result.structured_content is not None
    # U-03: provenance comes first: the line of a result page, the first key of a JSON answer.
    assert "provenance: " in text(result)[:40], text(result)[:200]
    return dict(result.structured_content)


async def test_clean_install_demo_mode_answers_every_read_tool_within_five_minutes(
    service: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    base, folder = service["base"], str(service["folder"])
    async with httpx.AsyncClient() as web:
        health = await web.get(f"{base}/healthz", timeout=5)
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    assert "state.sqlite" in cli(capsys, "init", "--data-dir", folder, "--key-file", str(service["key"]))
    assert "projects created: 3" in cli(capsys, "demo", "--data-dir", folder)
    rebuilt = cli(capsys, "rebuild-warehouse", "--data-dir", folder)
    assert "models waiting" not in rebuilt, rebuilt
    assert "generation published: 1" in rebuilt

    issued = cli(capsys, "mcp-token", "create", "--name", "claude-code", "--data-dir", folder).splitlines()
    token = issued[issued.index(TOKEN_HEADER) + 1].strip()
    assert token
    snippets = "\n".join(issued)
    for client_name in ("[claude_code]", "[cursor]", "[codex]"):  # the MCP connection details to copy
        assert client_name in snippets
    assert "claude mcp add --transport http mia" in snippets

    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http, Client(streamable_http_client(f"{base}{MCP_PATH}", http_client=http)) as client:
        overview = ok(await client.call_tool("mia_overview", {}))
        first_answer_s = time.monotonic() - service["started"]
        assert first_answer_s < FIRST_ANSWER_LIMIT_S, f"first MCP answer after {first_answer_s:.0f}s"

        listed = {t.name for t in (await client.list_tools()).tools}
        assert set(READ_TOOLS) <= listed

        projects = ok(await client.call_tool("projects_list", {}))
        ids = {p["project_id"] for p in projects["projects"]}
        assert PUZZLE in ids
        assert len(ids) == 3
        resolved = ok(await client.call_tool("project_resolve", {"text": PROJECT_NAMES[0].lower()}))
        assert resolved["candidates"][0]["project_id"] == PUZZLE
        ok(await client.call_tool("project_overview", {"project": PUZZLE}))
        tables = ok(await client.call_tool("catalog_list", {"layer": "core", "search": "ad_perf"}))
        assert AD_TABLE in json.dumps(tables)
        described = ok(await client.call_tool("catalog_describe", {"table": AD_TABLE, "project": PUZZLE}))
        assert described["sample"]["rows"]
        sql = f"SELECT * FROM {AD_TABLE} ORDER BY source_date, campaign_id, country"  # noqa: S608 - fixed
        page = ok(await client.call_tool("sql_query", {"project": PUZZLE, "sql": sql, "budget": 1000}))
        assert page["rows"]
        assert page["query_id"]
        nxt = ok(await client.call_tool("sql_page", {"project": PUZZLE, "query_id": page["query_id"]}))
        assert nxt["rows"]
        status = ok(await client.call_tool("sync_status", {"project": PUZZLE}))
        assert status["streams"]
        ok(await client.call_tool("entity_history", {"project": PUZZLE, "entity_id": "123"}))
    assert overview

    calls = cli(capsys, "mcp-calls", "--data-dir", folder, "--limit", "50")
    called = {line.split("\t")[2] for line in calls.splitlines() if line}
    assert set(READ_TOOLS) <= called  # every read tool really ran (and was audited, P3.12)


async def test_last_30_days_has_rows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """P20.06 (X-18): a demo loaded today answers a "last 30 days" question; its window ends yesterday."""
    folder, key = tmp_path / "data", tmp_path / "secrets" / "mia_master_key"
    key.parent.mkdir()
    monkeypatch.setattr(cli_module, "_utcnow", lambda: datetime(2026, 12, 21, 9, 0, tzinfo=UTC))
    cli(capsys, "init", "--data-dir", str(folder), "--key-file", str(key))
    loaded = cli(capsys, "demo", "--data-dir", str(folder))
    assert "demo window: 2025-12-21 to 2026-12-20 (UTC)" in loaded
    cli(capsys, "rebuild-warehouse", "--data-dir", str(folder))

    with TestClient(create_app(master_key_path=key, data_dir=folder)) as site:
        server = site.app.state.mcp_server  # type: ignore[attr-defined]
        marker = auth_context_var.set(AuthenticatedUser(Caller("tok-agent", ("read",), None).access_token()))
        try:
            for sql in (
                f"SELECT source_date, spend, currency FROM {AD_TABLE} "  # noqa: S608 - fixed text
                "WHERE source_date BETWEEN DATE '2026-11-21' AND DATE '2026-12-20'",
                "SELECT source_date, price, currency FROM core.revenue_events WHERE provider = 'revenuecat' "
                "AND source_date BETWEEN DATE '2026-11-21' AND DATE '2026-12-20'",
            ):
                result = await server.call_tool("sql_query", {"project": PUZZLE, "sql": sql, "budget": 1000})
                assert not result.is_error, text(result)
                assert "provenance: " in text(result)[:40]  # U-03
                assert result.structured_content["rows"], sql
        finally:
            auth_context_var.reset(marker)
