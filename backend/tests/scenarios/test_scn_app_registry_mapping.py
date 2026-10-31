# SPDX-License-Identifier: AGPL-3.0-only

"""scn_app_registry_mapping (J-03), basic path (P2.04; the full path with campaigns is P7.10).

"New project" in the panel -> name and aliases -> apps (an iOS app by bundle ID, an Android app picked
through an account-level store connection) -> project sources (a part of an account connection, the
project's own project-level connection) -> the next warehouse run carries the project, its apps and its
bindings into ``core.projects``, ``core.apps`` and ``core.project_bindings``. The connect-mode wizard's
step 5 adds apps with the same endpoints. A second project reuses the account connection without
re-entering it and cannot take the first project's apps or project-level connection (U-09).
"""

from pathlib import Path
from typing import Any

import duckdb
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.datadir import WAREHOUSE_FILE
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.projects import ProjectStore
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _post(client: TestClient, path: str, body: object) -> Any:
    return client.post(path, json=body, headers=_headers(client))


def test_scn_app_registry_mapping_basic_path(data_dir: Path) -> None:
    with TestClient(create_app()) as client:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        store = ProjectStore(engine)
        # account-level connections already exist (their cards are P2.05/P2.06)
        store.add_connection("conn-play", source="google_play", level="account", display_name="Play")
        store.add_connection("conn-meta", source="meta_ads", level="account", display_name="Meta")

        # wizard, connect mode: step 5 creates the project, then adds its apps through the same endpoints
        assert _post(client, "/api/setup/mode", {"mode": "connect"}).status_code == 200
        state = _post(client, "/api/setup/project", {"name": "Snap Notes", "aliases": ["notes", "snap"]})
        assert state.status_code == 201
        pid = state.json()["project_id"]
        ios = _post(
            client,
            f"/api/projects/{pid}/apps",
            {"platform": "ios", "name": "Snap Notes", "bundle_id": "com.example.snapnotes"},
        )
        assert ios.status_code == 201
        android = _post(
            client,
            f"/api/projects/{pid}/apps",
            {
                "platform": "android",
                "name": "Snap Notes",
                "package_name": "com.example.snapnotes",
                "connection_id": "conn-play",
            },
        )
        assert android.status_code == 201
        detail = android.json()
        assert sorted((a["platform"], a["connection_id"]) for a in detail["project"]["apps"]) == [
            ("android", "conn-play"),
            ("ios", None),
        ]
        # picking the app through the store connection bound the store's part of it to the project
        assert {
            (b["connection_id"], b["selector_type"], b["selector_value"]) for b in detail["bindings"]
        } == {("conn-play", "store_app", "com.example.snapnotes")}

        # project sources: this project's ad account on the shared account connection
        bound = _post(
            client,
            f"/api/projects/{pid}/bindings",
            {"connection_id": "conn-meta", "selector_type": "ad_account", "selector_value": "act_1"},
        )
        assert bound.status_code == 201
        store.add_connection(
            "conn-rc-snap", source="revenuecat", level="project", display_name="RC", owner_project_id=pid
        )
        rc = _post(
            client,
            f"/api/projects/{pid}/bindings",
            {"connection_id": "conn-rc-snap", "selector_type": "rc_project", "selector_value": "proj1a2b"},
        )
        assert rc.status_code == 201

        # edit: aliases change later
        edited = client.patch(
            f"/api/projects/{pid}", json={"aliases": ["notes", "snap", "sn"]}, headers=_headers(client)
        )
        assert edited.json()["project"]["aliases"] == ["notes", "sn", "snap"]

        # a second project from the Projects page reuses the account connection, never the first one's parts
        second = _post(client, "/api/projects", {"name": "Habit Harbor", "aliases": ["habits"]})
        assert second.status_code == 201
        other = second.json()["project"]["project_id"]
        offered = {c["connection_id"] for c in second.json()["connections"]}
        assert offered == {"conn-play", "conn-meta"}  # not the first project's RevenueCat connection
        taken = _post(
            client,
            f"/api/projects/{other}/apps",
            {"platform": "ios", "name": "Copy", "bundle_id": "com.example.snapnotes"},
        )
        assert taken.status_code == 409
        foreign = _post(
            client,
            f"/api/projects/{other}/bindings",
            {"connection_id": "conn-rc-snap", "selector_type": "rc_project", "selector_value": "x"},
        )
        assert foreign.status_code == 422
        assert (
            _post(
                client,
                f"/api/projects/{other}/apps",
                {
                    "platform": "android",
                    "name": "Habit Harbor",
                    "package_name": "com.example.habits",
                    "connection_id": "conn-play",
                },
            ).status_code
            == 201
        )
        assert _post(client, "/api/setup/complete", None).json()["completed"] is True
        snapshot = store.snapshot()

    # the next warehouse run carries the registry into core (an empty lake: no pull yet)
    target = data_dir / WAREHOUSE_FILE
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), snapshot
    )
    with duckdb.connect(str(target), read_only=True) as conn:
        assert conn.execute("SELECT name, aliases FROM core.projects ORDER BY name").fetchall() == [
            ("Habit Harbor", ["habits"]),
            ("Snap Notes", ["notes", "sn", "snap"]),
        ]
        assert conn.execute(
            "SELECT p.name, a.platform, a.bundle_id, a.package_name FROM core.apps a"
            " JOIN core.projects p USING (project_id) ORDER BY 1, 2"
        ).fetchall() == [
            ("Habit Harbor", "android", None, "com.example.habits"),
            ("Snap Notes", "android", None, "com.example.snapnotes"),
            ("Snap Notes", "ios", "com.example.snapnotes", None),
        ]
        assert conn.execute(
            "SELECT project_id, connection_id, selector_type, selector_value, method"
            " FROM core.project_bindings ORDER BY 1, 2, 3, 4"
        ).fetchall() == sorted(
            [
                (pid, "conn-meta", "ad_account", "act_1", "manual"),
                (pid, "conn-play", "store_app", "com.example.snapnotes", "manual"),
                (pid, "conn-rc-snap", "rc_project", "proj1a2b", "manual"),
                (other, "conn-play", "store_app", "com.example.habits", "manual"),
            ]
        )
