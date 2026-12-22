# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P2.08: the Data page API on the real app with the demo data.

The catalog of the published generation, one table's column dictionary, a table preview, the freshness of
each stream with the ``meta.gaps`` records, and a read-only SQL console. Everything is read through the
same service, compiler and sandbox as the MCP read tools: a project scope filters exactly as it does for an
agent (U-09), writes and file reads are refused (S-02), and every result carries its provenance (U-03).
Every route needs a session; the console needs the CSRF token like every POST.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from mia.app import create_app
from mia.demo.identity import ADS_PROJECT_ID
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.panel_api.setup import load_demo
from mia.state.schema import gaps
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
PUZZLE = ADS_PROJECT_ID


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _sql(client: TestClient, project: str, sql: str, **extra: Any) -> Any:
    return client.post("/api/data/sql", json={"project": project, "sql": sql, **extra}, headers=_csrf(client))


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        yield c


@pytest.fixture
def demo(client: TestClient, data_dir: Path) -> TestClient:
    load_demo(data_dir, client.app.state.state_engine)  # type: ignore[attr-defined]
    return client


def test_routes_need_a_session_and_csrf() -> None:
    with TestClient(create_app()) as c:
        for path in (
            "/api/data/catalog",
            "/api/data/tables/core.ad_campaigns",
            "/api/data/tables/core.ad_campaigns/preview",
            "/api/data/freshness",
        ):
            assert c.get(path).status_code == 401, path
        assert c.post("/api/data/sql", json={}).status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        body = {"project": "portfolio", "sql": "SELECT 1"}
        assert c.post("/api/data/sql", json=body).status_code == 403


def test_before_the_first_warehouse_run_the_catalog_is_empty(client: TestClient) -> None:
    assert client.get("/api/data/catalog").json() == {
        "generation": None,
        "published_at": None,
        "provenance": None,
        "tables": [],
        "projects": [],
    }


def test_catalog_lists_the_tables_with_their_freshness(demo: TestClient) -> None:
    body = demo.get("/api/data/catalog").json()
    assert body["generation"] is not None
    assert body["provenance"].startswith(f"provenance: catalog of warehouse generation {body['generation']}")
    tables = {t["table"]: t for t in body["tables"]}
    assert {"core.ad_campaigns", "meta.datasets", "meta.pulls"} <= set(tables)
    assert any(name.startswith("raw.") for name in tables)
    campaigns = tables["core.ad_campaigns"]
    assert campaigns["layer"] == "core"
    assert campaigns["in_generation"] is True
    assert "meta_ads/campaigns" in campaigns["sources"]
    assert campaigns["last_pull"] is not None
    assert PUZZLE in {p["project_id"] for p in body["projects"]}


def test_table_detail_is_the_column_dictionary(demo: TestClient) -> None:
    body = demo.get("/api/data/tables/core.ad_campaigns").json()
    assert body["provenance"].startswith("provenance: core.ad_campaigns")
    assert body["keys"] == ["platform", "campaign_id"]
    assert body["pitfalls"]
    columns = {c["name"]: c for c in body["columns"]}
    assert {"platform", "campaign_id", "name", "project_id"} <= set(columns)
    assert columns["platform"]["type"] == "VARCHAR"
    assert columns["platform"]["description"]
    assert columns["platform"]["mcp_exposure"] == "show"
    assert demo.get("/api/data/tables/core.nope").status_code == 404
    assert demo.get("/api/data/tables/main.x").status_code == 404
    assert demo.get("/api/data/tables/core.ad_campaigns;DROP").status_code == 404


def test_preview_is_project_scoped(demo: TestClient) -> None:
    body = demo.get(
        "/api/data/tables/core.ad_campaigns/preview", params={"project": PUZZLE, "limit": 2}
    ).json()
    assert body["provenance"].startswith("provenance: core.ad_campaigns")
    assert body["scope"] == PUZZLE
    assert body["row_count"] == 2
    project = body["columns"].index("project_id")
    assert {r[project] for r in body["rows"]} == {PUZZLE}

    portfolio = demo.get("/api/data/tables/core.ad_campaigns/preview").json()
    assert portfolio["scope"] == "portfolio"
    assert len({r[project] for r in portfolio["rows"]}) > 1
    unknown = demo.get("/api/data/tables/core.ad_campaigns/preview", params={"project": "prj-nope"})
    assert unknown.status_code == 400


def test_preview_runs_the_statement_the_panel_shows(demo: TestClient) -> None:
    """J-19 (a), P20.08: the preview is ``SELECT * FROM <table> LIMIT <limit>``, nothing else.

    "Open in SQL" opens that statement on the console; both give the same rows, so the preview never runs a
    hidden ``LIMIT limit + 1``. Its ``truncated`` flag is the table's own (P20.12, below).
    """
    for project, limit in ((PUZZLE, 2), ("portfolio", 3), (PUZZLE, 1000)):
        preview = demo.get(
            "/api/data/tables/core.ad_campaigns/preview", params={"project": project, "limit": limit}
        ).json()
        statement = f"SELECT * FROM core.ad_campaigns LIMIT {limit}"  # noqa: S608 - a fixed table, an int
        console = _sql(demo, project, statement, max_rows=1000).json()
        for key in ("columns", "rows", "row_count", "scope"):
            assert preview[key] == console[key], (project, limit, key)
        assert preview["row_count"] <= limit


def test_preview_says_when_its_row_limit_hides_rows(demo: TestClient) -> None:
    """P20.12: the statement's own ``LIMIT`` hides row ``limit + 1``, yet the preview still says "more rows".

    ``truncated`` is true exactly when the table holds more rows in the scope than the preview shows: at the
    limit, one below, one above, and well above it, per scope (U-09).
    """
    for project in (PUZZLE, "portfolio"):
        total = _sql(demo, project, "SELECT count(*) FROM core.ad_campaigns").json()["rows"][0][0]
        assert total >= 3, project
        for limit in (1, total - 1, total, total + 1, 1000):
            preview = demo.get(
                "/api/data/tables/core.ad_campaigns/preview", params={"project": project, "limit": limit}
            ).json()
            assert preview["row_count"] == min(limit, total), (project, limit)
            assert preview["truncated"] is (total > limit), (project, limit, total)


def test_sql_console_runs_through_the_mcp_sandbox(demo: TestClient) -> None:
    sql = "SELECT DISTINCT project_id FROM core.ad_campaigns ORDER BY 1"
    portfolio = _sql(demo, "portfolio", sql).json()
    assert portfolio["provenance"].startswith("provenance: core.ad_campaigns")
    assert portfolio["columns"] == ["project_id"]
    assert [PUZZLE] in portfolio["rows"]
    assert [None] in portfolio["rows"]  # unassigned rows exist only in the portfolio
    # a project scope sees only its own rows, exactly as an agent's token would (U-09)
    scoped = _sql(demo, PUZZLE, sql).json()
    assert scoped["rows"] == [[PUZZLE]]
    assert scoped["truncated"] is False

    capped = _sql(demo, "portfolio", "SELECT * FROM core.ad_campaigns", max_rows=3).json()
    assert capped["row_count"] == 3
    assert capped["truncated"] is True

    # read-only: writes, files, extensions, system views and several statements are refused (S-02)
    for hostile in (
        "DELETE FROM core.ad_campaigns",
        "CREATE TABLE core.x AS SELECT 1",
        "SELECT * FROM read_csv('/etc/passwd')",
        "INSTALL httpfs",
        "SELECT * FROM duckdb_settings()",
        "ATTACH 'state.sqlite' AS s",
        "SELECT 1; SELECT 2",
    ):
        response = _sql(demo, "portfolio", hostile)
        assert response.status_code == 400, hostile
        assert response.json()["detail"].startswith("query rejected"), hostile
    still = _sql(demo, "portfolio", "SELECT count(*) FROM core.ad_campaigns").json()
    assert still["rows"][0][0] > 0
    assert _sql(demo, "portfolio", "SELECT 1", max_rows=0).status_code == 422
    assert _sql(demo, "portfolio", "SELECT 1", timeout=500).status_code == 422


def test_freshness_shows_each_stream_and_meta_gaps(demo: TestClient) -> None:
    engine = demo.app.state.state_engine  # type: ignore[attr-defined]
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with engine.begin() as conn:
        for source, day, state in (
            ("google_ads", "2026-09-20", "permanent"),
            ("appsflyer", "2026-09-21", "open"),
        ):
            conn.execute(
                insert(gaps).values(
                    source_id=source, stream="campaign_country_daily", source_date=day, status=state,
                    reason="the source's retention window closed", detected_at=now, updated_at=now,
                )
            )  # fmt: skip
    body = demo.get("/api/data/freshness", params={"project": PUZZLE}).json()
    assert body["provenance"].startswith("provenance: MIA project model and sync state")
    assert body["scope"] == PUZZLE
    streams = {(s["source"], s["stream"]): s for s in body["streams"]}
    google = streams[("google_ads", "campaign_country_daily")]
    assert google["last_complete_pull"] is not None
    assert google["covered_through"] is not None
    assert google["permanent_gaps"] == 1
    # a source no project of the scope uses is not shown in the project (U-09) ...
    assert [(g["source"], g["source_date"], g["status"]) for g in body["gaps"]] == [
        ("google_ads", "2026-09-20", "permanent")
    ]
    assert body["gaps"][0]["reason"] == "the source's retention window closed"
    # ... but in the portfolio
    portfolio = demo.get("/api/data/freshness").json()
    assert {g["source"] for g in portfolio["gaps"]} == {"google_ads", "appsflyer"}
    assert demo.get("/api/data/freshness", params={"project": "prj-nope"}).status_code == 400


def test_generation_meta_lists_the_published_lake_accounts(demo: TestClient) -> None:
    """P11.50: "Data available" reads the (source, account) pairs of the published ``meta.pulls``."""
    meta = demo.app.state.read_service.generation_meta()  # type: ignore[attr-defined]
    assert meta is not None
    assert meta.accounts
    assert {source for source, _ in meta.accounts} == {p.source for p in meta.pulls}
    assert all(isinstance(account, str) and account for _, account in meta.accounts)
