# SPDX-License-Identifier: AGPL-3.0-only

"""P2.04: the Projects page API and the app registry in ``state.sqlite``.

Create and edit projects with aliases; apps by bundle ID/package name or through a connection (which binds
the connection's ``store_app`` part); source bindings; every route behind the session and CSRF; a store
key and a project-level connection stay in one project (U-09); the demo world registers its apps.
"""

import types
import typing
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.demo.generator import build_world, register_projects
from mia.panel_api.projects import SelectorType
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import open_state
from mia.state.projects import (
    SELECTOR_TYPES,
    ProjectConflictError,
    ProjectModelError,
    ProjectNotFoundError,
    ProjectStore,
)
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _post(client: TestClient, path: str, body: object) -> Any:
    return client.post(path, json=body, headers=_headers(client))


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        yield c


@pytest.fixture
def store(client: TestClient) -> ProjectStore:
    return ProjectStore(client.app.state.state_engine)  # type: ignore[attr-defined]


def test_routes_need_a_session_and_csrf(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.get("/api/projects").status_code == 401
        assert c.post("/api/projects", json={"name": "X"}).status_code == 401
        assert c.patch("/api/projects/p1", json={"name": "X"}).status_code == 401
        assert c.delete("/api/projects/p1/apps/a1").status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        assert c.get("/api/projects").json() == []
        assert c.post("/api/projects", json={"name": "X"}).status_code == 403
        assert c.patch("/api/projects/p1", json={"name": "X"}).status_code == 403


def test_create_list_and_edit_a_project(client: TestClient) -> None:
    created = _post(
        client,
        "/api/projects",
        {"name": " Snap Notes ", "aliases": ["snap", "notes", "snap"], "reporting_currency_hint": "EUR"},
    )
    assert created.status_code == 201
    project = created.json()["project"]
    pid = project["project_id"]
    assert (project["name"], project["aliases"], project["reporting_currency_hint"]) == (
        "Snap Notes",
        ["notes", "snap"],
        "EUR",
    )
    assert [p["project_id"] for p in client.get("/api/projects").json()] == [pid]
    assert client.get(f"/api/projects/{pid}").json()["project"] == project

    patch = client.patch(
        f"/api/projects/{pid}",
        json={"name": "Snap", "description": "Notes app", "aliases": []},
        headers=_headers(client),
    ).json()["project"]
    assert (patch["name"], patch["aliases"], patch["description"], patch["reporting_currency_hint"]) == (
        "Snap",
        [],
        "Notes app",
        "EUR",
    )
    cleared = client.patch(
        f"/api/projects/{pid}",
        json={"description": None, "reporting_currency_hint": None},
        headers=_headers(client),
    ).json()["project"]
    assert (cleared["name"], cleared["description"], cleared["reporting_currency_hint"]) == (
        "Snap",
        None,
        None,
    )

    assert (
        client.patch(f"/api/projects/{pid}", json={"name": "  "}, headers=_headers(client)).status_code == 422
    )
    assert (
        client.patch(f"/api/projects/{pid}", json={"name": None}, headers=_headers(client)).status_code == 422
    )
    assert client.patch("/api/projects/nope", json={"name": "X"}, headers=_headers(client)).status_code == 404
    assert client.get("/api/projects/nope").status_code == 404
    assert _post(client, "/api/projects", {"name": "X", "reporting_currency_hint": "eur"}).status_code == 422
    assert _post(client, "/api/projects", {"name": "X", "extra": 1}).status_code == 422


def test_apps_by_store_key_and_through_a_connection(client: TestClient, store: ProjectStore) -> None:
    pid = _post(client, "/api/projects", {"name": "Snap"}).json()["project"]["project_id"]
    store.add_connection("asc", source="app_store_connect", level="account", display_name="ASC")
    apps = f"/api/projects/{pid}/apps"

    # invalid keys and platform mix-ups are refused
    for body in (
        {"platform": "ios", "name": "A", "bundle_id": "not a bundle"},
        {"platform": "ios", "name": "A"},
        {"platform": "ios", "name": "A", "bundle_id": "com.a.b", "package_name": "com.a.b"},
        {"platform": "android", "name": "A", "package_name": "1com.bad"},
        {"platform": "android", "name": "A", "package_name": "com.a.b", "apple_adam_id": "123"},
        {"platform": "ios", "name": "A", "bundle_id": "com.a.b", "apple_adam_id": "12x"},
        # an iOS app picked through a connection needs the App Store ID the connection reports
        {"platform": "ios", "name": "A", "bundle_id": "com.a.b", "connection_id": "asc"},
        {"platform": "windows", "name": "A", "bundle_id": "com.a.b"},
    ):
        assert _post(client, apps, body).status_code == 422, body
    assert (
        _post(
            client,
            apps,
            {
                "platform": "ios",
                "name": "A",
                "bundle_id": "com.a.b",
                "apple_adam_id": "1",
                "connection_id": "x",
            },
        ).status_code
        == 404
    )
    assert (
        _post(
            client, "/api/projects/nope/apps", {"platform": "ios", "name": "A", "bundle_id": "com.a.b"}
        ).status_code
        == 404
    )

    detail = _post(
        client,
        apps,
        {
            "platform": "ios",
            "name": "Snap",
            "bundle_id": "com.a.snap",
            "apple_adam_id": "6450000001",
            "connection_id": "asc",
        },
    ).json()
    (app,) = detail["project"]["apps"]
    assert app["apple_adam_id"] == "6450000001"
    assert detail["bindings"] == [
        {
            "connection_id": "asc",
            "source": "app_store_connect",
            "selector_type": "store_app",
            "selector_value": "6450000001",
            "method": "manual",
            "name": None,
        }
    ]
    # the same store key again, by any key, is a conflict
    assert _post(client, apps, {"platform": "ios", "name": "B", "bundle_id": "com.a.snap"}).status_code == 409
    assert (
        _post(
            client,
            apps,
            {"platform": "ios", "name": "B", "bundle_id": "com.a.other", "apple_adam_id": "6450000001"},
        ).status_code
        == 409
    )

    # removing the app removes the store binding it created
    removed = client.delete(f"{apps}/{app['app_id']}", headers=_headers(client)).json()
    assert removed["project"]["apps"] == []
    assert removed["bindings"] == []
    assert client.delete(f"{apps}/{app['app_id']}", headers=_headers(client)).status_code == 404


def test_source_bindings(client: TestClient, store: ProjectStore) -> None:
    p1 = _post(client, "/api/projects", {"name": "One"}).json()["project"]["project_id"]
    p2 = _post(client, "/api/projects", {"name": "Two"}).json()["project"]["project_id"]
    store.add_connection("meta", source="meta_ads", level="account", display_name="Meta")
    store.add_connection("rc1", source="revenuecat", level="project", display_name="RC", owner_project_id=p1)
    assert {c["connection_id"] for c in client.get(f"/api/projects/{p1}").json()["connections"]} == {
        "meta",
        "rc1",
    }
    assert {c["connection_id"] for c in client.get(f"/api/projects/{p2}").json()["connections"]} == {"meta"}
    connection = client.get(f"/api/projects/{p1}").json()["connections"][0]
    assert set(connection) == {"connection_id", "source", "level", "display_name", "status"}

    bindings = f"/api/projects/{p1}/bindings"
    account = {"connection_id": "meta", "selector_type": "ad_account", "selector_value": "act_1"}
    assert _post(client, bindings, account).status_code == 201
    assert _post(client, bindings, account).status_code == 409
    # a shared ad account may serve several projects; a campaign belongs to one
    assert _post(client, f"/api/projects/{p2}/bindings", account).status_code == 201
    campaign = {"connection_id": "meta", "selector_type": "campaign", "selector_value": "c1"}
    assert _post(client, bindings, campaign).status_code == 201
    assert _post(client, f"/api/projects/{p2}/bindings", campaign).status_code == 409
    # another project's project-level connection is refused (U-09)
    rc = {"connection_id": "rc1", "selector_type": "rc_project", "selector_value": "x"}
    assert _post(client, f"/api/projects/{p2}/bindings", rc).status_code == 422
    assert _post(client, bindings, {**rc, "selector_type": "nonsense"}).status_code == 422
    assert _post(client, bindings, {**rc, "connection_id": "missing"}).status_code == 404

    query = {"connection_id": "meta", "selector_type": "ad_account", "selector_value": "act_1"}
    left = client.delete(bindings, params=query, headers=_headers(client)).json()["bindings"]
    assert [b["selector_type"] for b in left] == ["campaign"]
    assert client.delete(bindings, params=query, headers=_headers(client)).status_code == 404


def test_a_store_app_of_another_projects_app_cannot_be_bound(client: TestClient, store: ProjectStore) -> None:
    """P2.13 (U-09): a manual ``store_app`` binding never takes a store key another project registered."""
    pa = _post(client, "/api/projects", {"name": "A"}).json()["project"]["project_id"]
    pb = _post(client, "/api/projects", {"name": "B"}).json()["project"]["project_id"]
    store.add_connection("asc", source="app_store_connect", level="account", display_name="ASC")
    store.add_connection("gp", source="google_play", level="account", display_name="Play")
    ios = {
        "platform": "ios",
        "name": "Snap",
        "bundle_id": "com.a.snap",
        "apple_adam_id": "6450000001",
        "connection_id": "asc",
    }
    assert _post(client, f"/api/projects/{pa}/apps", ios).status_code == 201
    android = {"platform": "android", "name": "Snap", "package_name": "com.a.snap"}
    assert _post(client, f"/api/projects/{pa}/apps", android).status_code == 201
    before = client.get(f"/api/projects/{pa}").json()["bindings"]

    other = f"/api/projects/{pb}/bindings"
    for body in (
        {"connection_id": "asc", "selector_type": "store_app", "selector_value": "6450000001"},
        {"connection_id": "gp", "selector_type": "store_app", "selector_value": "com.a.snap"},
    ):
        refused = _post(client, other, body)
        assert refused.status_code == 409, body
        assert pa in refused.json()["detail"]
    # A keeps its scope; B got nothing
    assert client.get(f"/api/projects/{pa}").json()["bindings"] == before
    assert client.get(f"/api/projects/{pb}").json()["bindings"] == []
    assert all(b.project_id == pa for b in store.snapshot().bindings)

    # the owning project may still bind its own key on another connection, and a free key binds anywhere
    own = {"connection_id": "gp", "selector_type": "store_app", "selector_value": "com.a.snap"}
    assert _post(client, f"/api/projects/{pa}/bindings", own).status_code == 201
    free = {"connection_id": "asc", "selector_type": "store_app", "selector_value": "6450000002"}
    assert _post(client, other, free).status_code == 201


def test_the_api_selector_types_match_the_store() -> None:
    assert typing.get_args(SelectorType) == SELECTOR_TYPES


def test_store_errors_carry_their_kind(tmp_path: Path) -> None:
    s = ProjectStore(open_state(tmp_path / "state.sqlite"))
    pid = s.create_project("One", project_id="p1")
    with pytest.raises(ProjectConflictError):
        s.create_project("Again", project_id="p1")
    with pytest.raises(ProjectNotFoundError):
        s.update_project("p9", name="X")
    with pytest.raises(ProjectModelError):
        s.update_project(pid, clear=["name"])
    s.add_app(pid, platform="android", name="A", package_name="com.a.b")
    with pytest.raises(ProjectConflictError):
        s.add_app(pid, platform="android", name="A", package_name="com.a.b")
    with pytest.raises(ProjectNotFoundError):
        s.remove_app("p1", "a-missing")


def test_the_demo_world_registers_its_apps(tmp_path: Path) -> None:
    s = ProjectStore(open_state(tmp_path / "state.sqlite"))
    world = build_world()
    register_projects(s, world)
    register_projects(s, world)  # idempotent
    snapshot = s.snapshot()
    assert {a.app_id for a in snapshot.apps} == {a.app_id for a in world.identity.apps}
    store_apps = {
        (b.project_id, b.selector_value) for b in snapshot.bindings if b.selector_type == "store_app"
    }
    for app in snapshot.apps:
        assert app.connection_id is not None
        ref = app.apple_adam_id if app.platform == "ios" else app.package_name
        assert (app.project_id, ref) in store_apps


def _patch(client: TestClient, path: str, body: object) -> Any:
    return client.patch(path, json=body, headers=_headers(client))


def _app(response: Any, app_id: str) -> Any:
    """One app of a project response, by ``app_id``: the list sorts by ``app_id``, which is random."""
    return next(a for a in response.json()["project"]["apps"] if a["app_id"] == app_id)


def _only_app(response: Any, **match: object) -> Any:
    """The one app of a project response whose fields match (e.g. ``platform="android"``)."""
    (app,) = [a for a in response.json()["project"]["apps"] if all(a[k] == v for k, v in match.items())]
    return app


@pytest.fixture(params=["ascending", "descending"])
def app_id_order(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Generated ids sort in creation order or in reverse, so a test cannot depend on the random order."""
    count = iter(range(1, 1 << 20))
    top = (1 << 48) - 1

    def ordered() -> uuid.UUID:
        n = next(count)
        head = n if request.param == "ascending" else top - n
        return uuid.UUID(int=(head << 80) | n)

    monkeypatch.setattr("mia.state.projects.uuid", types.SimpleNamespace(uuid4=ordered))
    return str(request.param)


@pytest.mark.usefixtures("app_id_order")
def test_edit_an_app_keeps_the_platform_and_moves_the_store_binding(
    client: TestClient, store: ProjectStore
) -> None:
    """P13.09: the Apps dialog edits an app; the key stays unique (U-09) and a store binding follows it."""
    p1 = _post(client, "/api/projects", {"name": "One"}).json()["project"]["project_id"]
    p2 = _post(client, "/api/projects", {"name": "Two"}).json()["project"]["project_id"]
    store.add_connection("asc", source="app_store_connect", level="account", display_name="ASC")
    picked = _post(
        client,
        f"/api/projects/{p1}/apps",
        {
            "platform": "ios",
            "name": "Snap",
            "bundle_id": "com.a.snap",
            "apple_adam_id": "111",
            "connection_id": "asc",
        },
    ).json()["project"]["apps"][0]  # the project's only app so far
    android = _only_app(
        _post(
            client,
            f"/api/projects/{p1}/apps",
            {"platform": "android", "name": "Snap", "package_name": "com.a.snap"},
        ),
        platform="android",
    )
    _post(
        client, f"/api/projects/{p2}/apps", {"platform": "ios", "name": "Other", "bundle_id": "com.b.other"}
    )
    path = f"/api/projects/{p1}/apps/{picked['app_id']}"

    assert client.patch(path, json={"name": "X"}).status_code == 403  # CSRF
    edited = _patch(
        client, path, {"name": " Snap Notes ", "store_key": "com.a.notes", "apple_adam_id": "222"}
    )
    assert edited.status_code == 200
    app = _app(edited, picked["app_id"])
    assert (app["name"], app["platform"], app["bundle_id"], app["apple_adam_id"], app["connection_id"]) == (
        "Snap Notes",
        "ios",
        "com.a.notes",
        "222",
        "asc",
    )
    assert [b["selector_value"] for b in edited.json()["bindings"]] == ["222"]

    # refused: a key of another project's app (U-09), an empty or invalid value, a picked app without its
    # App Store ID, an App Store ID on Android, an unknown field, another project's app
    assert _patch(client, path, {"store_key": "com.b.other"}).status_code == 409
    for body in (
        {"name": None},
        {"store_key": "not a bundle"},
        {"apple_adam_id": "12x"},
        {"apple_adam_id": None},
        {"platform": "android"},
        {"connection_id": None},
    ):
        assert _patch(client, path, body).status_code == 422, body
    android_path = f"/api/projects/{p1}/apps/{android['app_id']}"
    assert _patch(client, android_path, {"apple_adam_id": "333"}).status_code == 422
    assert _patch(client, android_path, {"store_key": "1bad"}).status_code == 422
    moved = _patch(client, android_path, {"store_key": "com.a.snap2"})
    assert _app(moved, android["app_id"])["package_name"] == "com.a.snap2"
    assert _patch(client, f"/api/projects/{p2}/apps/{picked['app_id']}", {"name": "Y"}).status_code == 404

    # an app entered by hand may clear its App Store ID
    manual = _only_app(
        _post(
            client,
            f"/api/projects/{p2}/apps",
            {"platform": "ios", "name": "M", "bundle_id": "com.b.m", "apple_adam_id": "9"},
        ),
        bundle_id="com.b.m",
    )
    assert manual["apple_adam_id"] == "9"
    cleared = _patch(client, f"/api/projects/{p2}/apps/{manual['app_id']}", {"apple_adam_id": None})
    assert _app(cleared, manual["app_id"])["apple_adam_id"] is None


def test_the_app_icon_is_404_until_a_connector_supplies_one(client: TestClient) -> None:
    """P13.09, ADR-0035: no icon is stored yet, so the panel always falls back to the monogram."""
    pid = _post(client, "/api/projects", {"name": "One"}).json()["project"]["project_id"]
    app = _post(
        client, f"/api/projects/{pid}/apps", {"platform": "ios", "name": "Snap", "bundle_id": "com.a.snap"}
    ).json()["project"]["apps"][0]
    icon = client.get(f"/api/projects/{pid}/apps/{app['app_id']}/icon")
    assert icon.status_code == 404
    assert icon.json() == {"detail": "no icon is stored for this app"}
    assert client.get(f"/api/projects/{pid}/apps/nope/icon").status_code == 404
    assert client.get(f"/api/projects/other/apps/{app['app_id']}/icon").json()["detail"].startswith("app ")
    client.cookies.clear()
    assert client.get(f"/api/projects/{pid}/apps/{app['app_id']}/icon").status_code == 401
