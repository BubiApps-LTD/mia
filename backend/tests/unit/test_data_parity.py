# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P17.31: the panel's Data page and the MCP read tools give the same answers.

The five ``covered`` Data rows of docs/mcp/panel-parity.md are proved, not assumed. On the demo generation,
each ``/api/data/*`` route and its MCP tool return the same relation names, column names, row values and
freshness entries:

- ``GET /api/data/catalog`` and ``catalog_list`` (every page, followed by ``next_cursor``);
- ``GET /api/data/tables/{table}`` and ``catalog_describe`` (every table of the generation);
- ``GET /api/data/tables/{table}/preview`` and ``sql_query`` with the preview's statement;
- ``POST /api/data/sql`` and ``sql_query``;
- ``GET /api/data/freshness`` and ``sync_status`` (streams, coverage, jobs and gap records).

Only MCP presentation is normalized: the structured provenance (the panel shows its one-line form), the
``untrusted`` marks (S-08) and paging (``next_cursor``, ``query_id``). Both surfaces read through
``ReadService`` on the published generation (T-01), so a difference here is a bug in the service.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from sqlalchemy import insert

from mia.app import create_app
from mia.demo.identity import ADS_PROJECT_ID
from mia.mcp.reader import Caller
from mia.panel_api.data import CatalogTable, ColumnInfo, StreamFreshness, TableDetail
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.panel_api.setup import load_demo
from mia.state.schema import gaps
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
PUZZLE = ADS_PROJECT_ID
READ_ALL = Caller("tok-read", ("read",), None)
"""An agent token for every project, as the panel's admin reads (``mia.panel_api.data.PANEL_CALLER``)."""
SCOPES = ("portfolio", PUZZLE)
SQL = (
    "SELECT platform, campaign_id, name, project_id FROM core.ad_campaigns "
    "ORDER BY platform, campaign_id, project_id NULLS FIRST"
)
"""A console query with source text, a NULL project (portfolio only) and a stable order."""
NUMBERS_SQL = "SELECT * FROM core.ad_perf_campaign_country_daily ORDER BY ALL LIMIT 40"
"""Money (DECIMAL, V-04), dates and counts: the cells must serialize alike."""


@pytest.fixture
def demo(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        load_demo(data_dir, engine)
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with engine.begin() as conn:
            for source, day, state in (
                ("google_ads", "2026-09-20", "permanent"),
                ("google_ads", "2026-09-22", "open"),
                ("appsflyer", "2026-09-21", "open"),
            ):
                conn.execute(
                    insert(gaps).values(
                        source_id=source, stream="campaign_country_daily", source_date=day, status=state,
                        reason="the source's retention window closed", detected_at=now, updated_at=now,
                    )
                )  # fmt: skip
        # P17 review round 2: the state provenance says when it was read, to the second ("read <now>"); the
        # panel route and the MCP tool read one after the other, so a second boundary between them made the
        # comparison flaky under load. One frozen instant for every read keeps the comparison exact.
        read_at = datetime.now(UTC)
        client.app.state.read_service._clock = lambda: read_at  # type: ignore[attr-defined]
        yield client


async def _tool(client: TestClient, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    marker = auth_context_var.set(AuthenticatedUser(READ_ALL.access_token()))
    try:
        result = await client.app.state.mcp_server.call_tool(tool, args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)
    assert not result.is_error, result.content
    data = dict(result.structured_content)
    assert next(iter(data)) == "provenance"  # U-03 first
    return data


async def _catalog(client: TestClient) -> list[dict[str, Any]]:
    """Every page of ``catalog_list``: paging is MCP presentation."""
    tables: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page = await _tool(client, "catalog_list", {} if cursor is None else {"cursor": cursor})
        tables += page["tables"]
        cursor = page["next_cursor"]
        if cursor is None:
            assert page["total_tables"] == len(tables)
            return tables


async def _rows(client: TestClient, project: str, sql: str) -> tuple[list[str], list[list[Any]]]:
    """Every row of ``sql_query``, followed through ``sql_page``."""
    page = await _tool(client, "sql_query", {"project": project, "sql": sql})
    columns, rows = page["columns"], list(page["rows"])
    while page["query_id"] is not None:
        page = await _tool(client, "sql_page", {"project": project, "query_id": page["query_id"]})
        assert page["columns"] == columns
        rows += page["rows"]
    assert page["complete"] is True
    assert len(rows) == page["total_rows"]
    return columns, rows


def _sql(client: TestClient, project: str, sql: str, max_rows: int) -> dict[str, Any]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    response = client.post(
        "/api/data/sql",
        json={"project": project, "sql": sql, "max_rows": max_rows},
        headers={CSRF_HEADER: csrf_token(token)},
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _column(column: dict[str, Any]) -> dict[str, Any]:
    """The panel's column dictionary fields of one MCP column (types shown as text in the panel)."""
    kept = {k: column[k] for k in ColumnInfo.model_fields}
    for key in ("type", "example"):
        kept[key] = None if kept[key] is None else str(kept[key])
    kept["vendor_computed"] = None if kept["vendor_computed"] is None else bool(kept["vendor_computed"])
    return kept


async def test_panel_data_routes_and_mcp_tools_agree(demo: TestClient) -> None:
    # 1. catalog: the same relations with the same description, grain, sources and freshness
    panel = demo.get("/api/data/catalog").json()
    assert panel["generation"] is not None
    mcp_tables = await _catalog(demo)
    assert [t["table"] for t in panel["tables"]] == [t["table"] for t in mcp_tables]
    assert len(mcp_tables) > 20
    for shown, listed in zip(panel["tables"], mcp_tables, strict=True):
        assert shown == {k: listed[k] for k in CatalogTable.model_fields}, shown["table"]
    first = await _tool(demo, "catalog_list", {})
    assert panel["provenance"] == first["provenance"]
    assert str(panel["generation"]) in panel["provenance"]

    # 2. column dictionary: every table of the generation, the same columns, keys, recipes and pitfalls
    built = [t["table"] for t in panel["tables"] if t["in_generation"]]
    assert "core.ad_campaigns" in built
    for table in built:
        detail = demo.get(f"/api/data/tables/{table}").json()
        described = await _tool(demo, "catalog_describe", {"table": table})
        assert detail["provenance"] == described["provenance"], table
        for key in TableDetail.model_fields:
            if key not in {"provenance", "columns"}:
                assert detail[key] == described[key], (table, key)
        assert [c["name"] for c in detail["columns"]] == [c["name"] for c in described["columns"]], table
        assert detail["columns"] == [_column(c) for c in described["columns"]], table

    # 3. preview: the panel's statement run as an agent gives the same rows in the same scope (U-09)
    for project in SCOPES:
        preview = demo.get(
            "/api/data/tables/core.ad_campaigns/preview", params={"project": project, "limit": 1000}
        ).json()
        assert preview["truncated"] is False
        columns, rows = await _rows(demo, project, "SELECT * FROM core.ad_campaigns LIMIT 1000")
        assert preview["columns"] == columns
        assert sorted(map(repr, preview["rows"])) == sorted(map(repr, rows))
        assert preview["row_count"] == len(rows) > 0
        project_id = columns.index("project_id")
        if project == PUZZLE:
            assert {r[project_id] for r in rows} == {PUZZLE}

    # 4. SQL console: the same columns and cells, source text, NULLs, money and dates alike (V-04)
    for project in SCOPES:
        for sql in (SQL, NUMBERS_SQL):
            console = _sql(demo, project, sql, max_rows=1000)
            assert console["truncated"] is False
            columns, rows = await _rows(demo, project, sql)
            assert console["columns"] == columns, (project, sql)
            assert console["rows"] == rows, (project, sql)
            assert console["row_count"] == len(rows) > 0
            page = await _tool(demo, "sql_query", {"project": project, "sql": sql})
            assert console["provenance"] == page["provenance"]["summary"], (project, sql)
    assert [None] in [[r[3]] for r in _sql(demo, "portfolio", SQL, 1000)["rows"]]
    assert all(r[3] == PUZZLE for r in _sql(demo, PUZZLE, SQL, 1000)["rows"])

    # 5. freshness: the same streams, pulls, coverage, schedule, jobs, errors and gaps per scope
    for project in SCOPES:
        fresh = demo.get("/api/data/freshness", params={"project": project}).json()
        status = await _tool(demo, "sync_status", {"project": project})
        assert fresh["provenance"] == status["provenance"], project
        mcp_streams = {(s["connection_id"], s["source"], s["stream"]): s for s in status["streams"]}
        panel_streams = {(s["connection_id"], s["source"], s["stream"]): s for s in fresh["streams"]}
        assert list(panel_streams) == list(mcp_streams), project
        assert panel_streams
        for row, shown in panel_streams.items():
            stream = mcp_streams[row]
            for field in StreamFreshness.model_fields:
                if field not in {"open_gaps", "permanent_gaps"}:
                    assert shown[field] == stream[field], (project, row, field)
            assert shown["open_gaps"] == stream["gaps"].get("open", 0) == stream["open_gap_count"]
            assert shown["permanent_gaps"] == stream["gaps"].get("permanent", 0)
        # every open gap record of the panel list is a stream's open gap day over MCP, and back
        panel_open = sorted(
            (g["source"], g["stream"], g["source_date"], g["reason"], g["detected_at"])
            for g in fresh["gaps"]
            if g["status"] == "open"
        )
        mcp_open = sorted(
            {
                (s["source"], s["stream"], g["source_date"], g["reason"], g["detected_at"])
                for s in status["streams"]
                for g in s["open_gaps"]
            }
        )
        assert panel_open == mcp_open, project
        assert panel_open, project
        # a permanent gap record is a stream the agent sees too, counted there (U-09: same scope)
        sources = {(s["source"], s["stream"]) for s in status["streams"] if s["gaps"].get("permanent")}
        assert {(g["source"], g["stream"]) for g in fresh["gaps"] if g["status"] == "permanent"} == sources
        assert ("google_ads", "campaign_country_daily") in sources, project
    portfolio = demo.get("/api/data/freshness").json()
    assert {g["source"] for g in portfolio["gaps"]} == {"google_ads", "appsflyer"}


async def test_table_detail_caveats_match_the_provenance_count(demo: TestClient) -> None:
    """P24.91: catalog_describe and the Data explorer list every caveat the provenance line counts (U-03)."""
    table = "core.revenue_events"
    detail = demo.get(f"/api/data/tables/{table}").json()
    described = await _tool(demo, "catalog_describe", {"table": table})
    counted = re.search(r", (\d+) caveats?(?:;|$)", detail["provenance"])
    assert counted is not None, detail["provenance"]
    n = int(counted.group(1))
    assert len(detail["caveats"]) == len(described["caveats"]) == n
    assert detail["caveats"] == described["caveats"]
    origins = [c["origin"] for c in described["caveats"]]
    assert set(origins) <= {"catalog", "source", "generated"}
    # the generated scan-coverage line is counted by the provenance, so it is listed too
    assert "generated" in origins
    # the catalog notes are still there, in the provenance's order, and pitfalls keep their old shape
    assert [c["text"] for c in described["caveats"] if c["origin"] == "catalog"] == described["pitfalls"]
    assert len(described["pitfalls"]) < n
    # the structured provenance of a query on the same table lists the same texts in the same order
    sql = "SELECT * FROM core.revenue_events LIMIT 1"
    page = await _tool(demo, "sql_query", {"project": "portfolio", "sql": sql})
    assert [c["text"] for c in page["provenance"]["caveats"]] == [c["text"] for c in described["caveats"]]
