# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P2.07: the Unassigned page API on the real app with the demo data.

The campaigns, store apps and ad units of the published generation that belong to no project are listed
(never bound, or bound to several projects) with the connections they can be assigned through; one click
gives a part to a project, it shows as assigned until the next warehouse run moves it there, and after
that run the part has left the list and its rows carry the project (U-09). Every route needs a session.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.datadir import WAREHOUSE_FILE
from mia.demo.identity import ADS_PROJECT_ID, STORY_PROJECT_ID
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.panel_api.setup import load_demo
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.supervisor import QueryResult
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.generations import publish_warehouse
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
PUZZLE = ADS_PROJECT_ID
RECIPES = STORY_PROJECT_ID


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _assign(client: TestClient, kind: str, connection_id: str, value: str, project_id: str) -> Any:
    body = {"kind": kind, "connection_id": connection_id, "value": value, "project_id": project_id}
    return client.post("/api/unassigned/assign", json=body, headers=_csrf(client))


def _rebuild(client: TestClient, folder: Path) -> None:
    """The next warehouse run: the bindings of state.sqlite go into a new published generation."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    result = rebuild_warehouse(
        folder / "lake",
        folder / WAREHOUSE_FILE,
        load_models(models_dir()),
        load_catalog(catalog_dir()),
        ProjectStore(engine).snapshot(),
    )
    publish_warehouse(result.path, folder, GenerationStore(engine))


def _projects(client: TestClient, table: str, column: str, value: str) -> set[str | None]:
    """The distinct project_id of ``table``'s rows for one part, read through the query worker."""
    worker = client.app.state.query_worker()  # type: ignore[attr-defined]
    literal = "'" + value.replace("'", "''") + "'"
    rows = worker.query(f"SELECT DISTINCT project_id FROM {table} WHERE {column} = {literal}").rows  # noqa: S608
    return {r[0] for r in rows}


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


def test_routes_need_a_session_and_csrf(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.get("/api/unassigned").status_code == 401
        assert c.post("/api/unassigned/assign", json={}).status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        body = {"kind": "campaign", "connection_id": "c", "value": "1", "project_id": "p"}
        assert c.post("/api/unassigned/assign", json=body).status_code == 403


def test_before_the_first_warehouse_run_the_lists_are_empty(client: TestClient) -> None:
    ProjectStore(client.app.state.state_engine).create_project("Snap Notes", project_id="p-snap")  # type: ignore[attr-defined]
    body = client.get("/api/unassigned").json()
    assert body == {
        "generation": None,
        "published_at": None,
        "campaigns": [],
        "store_apps": [],
        "ad_units": [],
        "truncated": False,
        "projects": [{"project_id": "p-snap", "name": "Snap Notes"}],
    }


def test_unassigned_campaigns_are_listed_and_assigned_with_one_click(
    demo: TestClient, data_dir: Path
) -> None:
    body = demo.get("/api/unassigned").json()
    assert body["generation"] is not None
    assert {p["project_id"] for p in body["projects"]} >= {PUZZLE, RECIPES}
    # the demo's web traffic campaigns promote no app: they belong to no project (no_app, P7.01)
    campaigns = body["campaigns"]
    assert sorted(c["source"] for c in campaigns) == ["google_ads", "meta_ads"]
    assert all(c["name"] == "Website traffic" and c["reason"] == "no_app" for c in campaigns)
    assert all(c["promoted_app_ref"] is None for c in campaigns)
    assert all(c["assigned_project_id"] is None for c in campaigns)
    google = next(c for c in campaigns if c["source"] == "google_ads")
    assert google["account_id"]
    assert google["connections"] == [
        {"connection_id": "conn-google_ads", "display_name": "Demo Studio · Google Ads"}
    ]
    assert body["store_apps"] == []
    assert body["ad_units"] == []
    # its rows mix into no project
    assert _projects(demo, "core.ad_campaigns", "campaign_id", google["value"]) == {None}

    # one click: assigned now, moved with the next warehouse run
    response = _assign(demo, "campaign", "conn-google_ads", google["value"], PUZZLE)
    assert response.status_code == 200
    listed = next(c for c in response.json()["campaigns"] if c["value"] == google["value"])
    assert listed["assigned_project_id"] == PUZZLE
    _rebuild(demo, data_dir)
    body = demo.get("/api/unassigned").json()
    assert [c["source"] for c in body["campaigns"]] == ["meta_ads"]
    assert _projects(demo, "core.ad_campaigns", "campaign_id", google["value"]) == {PUZZLE}
    binding = [
        b
        for b in ProjectStore(demo.app.state.state_engine).snapshot().bindings  # type: ignore[attr-defined]
        if b.selector_value == google["value"]
    ]
    assert [(b.project_id, b.method) for b in binding] == [(PUZZLE, "manual")]


def test_a_campaign_bound_to_two_projects_is_a_conflict_until_assigned(
    demo: TestClient, data_dir: Path
) -> None:
    engine = demo.app.state.state_engine  # type: ignore[attr-defined]
    store = ProjectStore(engine)
    campaign = next(
        b for b in store.snapshot().bindings if b.selector_type == "campaign" and b.project_id == PUZZLE
    )
    # the same campaign, also bound to another project through a second connection of the source
    store.add_connection("conn-second", source=campaign.source, level="account", display_name="Second login")
    store.bind(RECIPES, "conn-second", "campaign", campaign.selector_value, method="manual")
    store.unbind(PUZZLE, campaign.connection_id, "campaign", campaign.selector_value)
    store.bind(PUZZLE, campaign.connection_id, "campaign", campaign.selector_value, method="manual")
    _rebuild(demo, data_dir)

    listed = next(
        c for c in demo.get("/api/unassigned").json()["campaigns"] if c["value"] == campaign.selector_value
    )
    assert listed["reason"] == "conflict"
    assert listed["assigned_project_id"] is None
    # narrowed to the connection the campaign's ad account is bound through
    assert [c["connection_id"] for c in listed["connections"]] == [campaign.connection_id]

    assert (
        _assign(demo, "campaign", campaign.connection_id, campaign.selector_value, RECIPES).status_code == 200
    )
    bound = [b for b in store.snapshot().bindings if b.selector_value == campaign.selector_value]
    assert [(b.project_id, b.connection_id) for b in bound] == [(RECIPES, campaign.connection_id)]
    _rebuild(demo, data_dir)
    values = [c["value"] for c in demo.get("/api/unassigned").json()["campaigns"]]
    assert campaign.selector_value not in values


def test_unassigned_store_apps_are_listed_and_assigned(demo: TestClient, data_dir: Path) -> None:
    engine = demo.app.state.state_engine  # type: ignore[attr-defined]
    store = ProjectStore(engine)
    snapshot = store.snapshot()
    app = next(a for a in snapshot.apps if a.project_id == PUZZLE and a.platform == "android")
    assert app.connection_id is not None
    assert app.package_name is not None
    # the store reports an app no project has: remove the app and its store binding
    store.remove_app(PUZZLE, app.app_id)
    _rebuild(demo, data_dir)

    apps = demo.get("/api/unassigned").json()["store_apps"]
    assert [(a["source"], a["value"], a["reason"]) for a in apps] == [
        ("google_play", app.package_name, "unmatched")  # no registered app has it (P7.02)
    ]
    assert [c["connection_id"] for c in apps[0]["connections"]] == [app.connection_id]

    assert _assign(demo, "store_app", app.connection_id, app.package_name, RECIPES).status_code == 200
    _rebuild(demo, data_dir)
    assert demo.get("/api/unassigned").json()["store_apps"] == []
    assert _projects(demo, "core.store_installs_daily", "store_app_ref", app.package_name) == {RECIPES}


def test_assignment_keeps_projects_apart(demo: TestClient) -> None:
    engine = demo.app.state.state_engine  # type: ignore[attr-defined]
    store = ProjectStore(engine)
    snapshot = store.snapshot()
    ios = next(a for a in snapshot.apps if a.project_id == PUZZLE and a.platform == "ios")
    assert ios.connection_id is not None
    assert ios.apple_adam_id is not None
    # a store app registered as another project's app stays there (U-09)
    response = _assign(demo, "store_app", ios.connection_id, ios.apple_adam_id, RECIPES)
    assert response.status_code == 409
    assert PUZZLE in response.json()["detail"]
    # another project's project-level connection cannot be used
    rc = next(c for c in snapshot.connections if c.level == "project" and c.owner_project_id == PUZZLE)
    assert _assign(demo, "ad_unit", rc.connection_id, "unit-1", RECIPES).status_code == 422
    assert _assign(demo, "campaign", "conn-google_ads", "1", "prj-nope").status_code == 404
    assert _assign(demo, "campaign", "conn-nope", "1", PUZZLE).status_code == 404
    bad = {"kind": "ad_account", "connection_id": "conn-google_ads", "value": "1", "project_id": PUZZLE}
    assert demo.post("/api/unassigned/assign", json=bad, headers=_csrf(demo)).status_code == 422


class _FakeWorker:
    """A generation whose ad revenue model reports ad units (the shape of a later phase's table)."""

    def __init__(self) -> None:
        self.sql: list[str] = []

    def query(self, sql: str, **_: Any) -> QueryResult:
        self.sql.append(sql)
        if "duckdb_columns" in sql:
            cols = ("source", "account_id", "ad_unit_id", "project_id", "revenue")
            rows = tuple(("core", "ad_revenue_daily", c) for c in cols)
        elif "ad_unit_id" in sql:
            rows = (("admob", "pub-1", "ca-app-pub-1/2"),)
        else:
            rows = ()
        return QueryResult(("a", "b", "c"), rows, False, Path("gen-1.duckdb"))


def test_ad_units_come_from_any_core_table_that_reports_them(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    store = ProjectStore(engine)
    store.create_project("Snap Notes", project_id="p-snap")
    store.add_connection("conn-admob", source="admob", level="account", display_name="AdMob")
    GenerationStore(engine).record_and_switch(1, 0)
    fake = _FakeWorker()
    client.app.state.query_worker = lambda: fake  # type: ignore[attr-defined]

    body = client.get("/api/unassigned").json()
    assert body["campaigns"] == []
    assert body["store_apps"] == []
    assert [(u["source"], u["value"], u["connections"][0]["connection_id"]) for u in body["ad_units"]] == [
        ("admob", "ca-app-pub-1/2", "conn-admob")
    ]
    assert any('FROM "core"."ad_revenue_daily" WHERE project_id IS NULL' in s for s in fake.sql)

    response = _assign(client, "ad_unit", "conn-admob", "ca-app-pub-1/2", "p-snap")
    assert response.json()["ad_units"][0]["assigned_project_id"] == "p-snap"
