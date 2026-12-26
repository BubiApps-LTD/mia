# SPDX-License-Identifier: AGPL-3.0-only

"""scn_app_registry_mapping (J-03): the basic path (P2.04) and the full path with campaigns (P7.10).

"New project" in the panel -> name and aliases -> apps (an iOS app by bundle ID, an Android app picked
through an account-level store connection) -> project sources (a part of an account connection, the
project's own project-level connection) -> the next warehouse run carries the project, its apps and its
bindings into ``core.projects``, ``core.apps`` and ``core.project_bindings``. The connect-mode wizard's
step 5 adds apps with the same endpoints. A second project reuses the account connection without
re-entering it and cannot take the first project's apps or project-level connection (U-09).

The full path (P7.10) goes on from there: the ad networks' campaign pulls land in the lake, the warehouse
run assigns every campaign whose reported app key a registered app has exactly to that app's project
(``link.campaign_app``, P7.01), the user checks each project's campaigns in the project-scoped data preview,
the campaigns without a project are listed on Unassigned with their reason, and a manual assignment there
persists through later warehouse runs and a restart.
"""

from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.google_ads.gaql import CAMPAIGNS_SCHEMA as GOOGLE_CAMPAIGNS
from mia.connectors.meta_ads.entities import CAMPAIGNS_SCHEMA as META_CAMPAIGNS
from mia.datadir import WAREHOUSE_FILE
from mia.demo.identity import PROJECT_NAMES
from mia.lake import LakeWriter, PullMeta
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.generations import publish_warehouse
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _post(client: TestClient, path: str, body: object) -> Any:
    return client.post(path, json=body, headers=_headers(client))


def test_scn_app_registry_mapping_basic_path(data_dir: Path) -> None:
    with TestClient(create_app()) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        store = ProjectStore(engine)
        # account-level connections already exist (their cards are P2.05/P2.06)
        store.add_connection("conn-play", source="google_play", level="account", display_name="Play")
        store.add_connection("conn-meta", source="meta_ads", level="account", display_name="Meta")

        # wizard: step 4 creates the project (before the mode, P13.06), then adds its apps through the same
        # endpoints; connect mode follows
        state = _post(client, "/api/setup/project", {"name": "Snap Notes", "aliases": ["notes", "snap"]})
        assert state.status_code == 201
        assert _post(client, "/api/setup/mode", {"mode": "connect"}).status_code == 200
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
        second = _post(client, "/api/projects", {"name": PROJECT_NAMES[1], "aliases": ["habits"]})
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
                    "name": PROJECT_NAMES[1],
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
            (PROJECT_NAMES[1], ["habits"]),
            ("Snap Notes", ["notes", "sn", "snap"]),
        ]
        assert conn.execute(
            "SELECT p.name, a.platform, a.bundle_id, a.package_name FROM core.apps a"
            " JOIN core.projects p USING (project_id) ORDER BY 1, 2"
        ).fetchall() == [
            (PROJECT_NAMES[1], "android", None, "com.example.habits"),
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


# --- full path (P7.10) ---------------------------------------------------------------------------------

ADAM_NOTES = "1600000001"
PKG_NOTES, PKG_HABITS = "com.example.snapnotes", "com.example.habits"
PLAY_NOTES = f"https://play.google.com/store/apps/details?id={PKG_NOTES}"
GOOGLE_ACCOUNT, META_NOTES, META_HABITS = "123-456-7890", "act_1", "act_2"


def _rows(schema: pa.Schema, rows: list[dict[str, Any]]) -> pa.RecordBatch:
    filled = [
        {
            f.name: r.get(f.name, None if f.nullable else ("[]" if f.name.endswith("s_json") else "{}"))
            for f in schema
        }
        for r in rows
    ]
    return pa.RecordBatch.from_pylist(filled, schema=schema)


def _pull(lake: Path, source: str, account: str, schema: pa.Schema, rows: list[dict[str, Any]]) -> None:
    meta = PullMeta(source=source, stream="campaigns", account_id=account, api_version="v1")
    LakeWriter(lake).write_pull(meta, schema, [_rows(schema, rows)])


def _write_campaign_pulls(lake: Path) -> None:
    """The campaign snapshots the Google Ads and Meta Ads connectors write for both projects' accounts."""
    _pull(lake, "google_ads", GOOGLE_ACCOUNT, GOOGLE_CAMPAIGNS, [
        {"campaign_id": "g-notes-ios", "campaign_name": "Notes iOS", "promoted_app_ref": ADAM_NOTES,
         "app_store": "APPLE_APP_STORE"},
        {"campaign_id": "g-habits", "campaign_name": "Habits Android", "promoted_app_ref": PKG_HABITS,
         "app_store": "GOOGLE_APP_STORE"},
        {"campaign_id": "g-other", "campaign_name": "Someone else's app",
         "promoted_app_ref": "com.example.unregistered", "app_store": "GOOGLE_APP_STORE"},
        {"campaign_id": "g-near", "campaign_name": "Snap Notes",
         "promoted_app_ref": "Com.Example.SnapNotes", "app_store": "GOOGLE_APP_STORE"},
    ])  # fmt: skip
    _pull(lake, "meta_ads", META_NOTES, META_CAMPAIGNS, [
        {"campaign_id": "m-notes", "campaign_name": "Notes Android", "promoted_app_ref": PLAY_NOTES},
    ])  # fmt: skip
    _pull(lake, "meta_ads", META_HABITS, META_CAMPAIGNS, [
        {"campaign_id": "m-habits-web", "campaign_name": "Habits website"},
    ])  # fmt: skip


def _run_warehouse(client: TestClient, data_dir: Path) -> Path:
    """One warehouse run: rebuild from the lake and the registry, then publish it for the panel."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    target = data_dir / WAREHOUSE_FILE
    rebuild_warehouse(
        data_dir / "lake",
        target,
        load_models(models_dir()),
        load_catalog(catalog_dir()),
        ProjectStore(engine).snapshot(),
    )
    publish_warehouse(target, data_dir, GenerationStore(engine))
    return target


def _campaign_projects(target: Path) -> dict[str, tuple[str | None, str | None, str]]:
    with duckdb.connect(str(target), read_only=True) as conn:
        rows = conn.execute(
            "SELECT l.campaign_id, c.project_id, l.method, l.status FROM link.campaign_app l "
            "JOIN core.ad_campaigns c ON c.platform = l.platform AND c.campaign_id = l.campaign_id"
        ).fetchall()
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


def _preview_campaigns(client: TestClient, project_id: str) -> set[str]:
    body = client.get(
        "/api/data/tables/core.ad_campaigns/preview", params={"project": project_id, "limit": 100}
    ).json()
    assert body["scope"] == project_id
    column, project = body["columns"].index("campaign_id"), body["columns"].index("project_id")
    assert {r[project] for r in body["rows"]} <= {project_id}
    return {r[column] for r in body["rows"]}


def test_scn_app_registry_mapping_full_path(data_dir: Path) -> None:
    with TestClient(create_app()) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        store = ProjectStore(client.app.state.state_engine)  # type: ignore[attr-defined]
        # the account connections are entered once (their cards are P2.05/P2.06)
        store.add_connection("conn-google", source="google_ads", level="account", display_name="Google")
        store.add_connection("conn-meta", source="meta_ads", level="account", display_name="Meta")
        store.add_connection("conn-play", source="google_play", level="account", display_name="Play")

        # the first project: name, aliases, apps, its parts of the account connections
        first = _post(client, "/api/projects", {"name": "Snap Notes", "aliases": ["notes"]})
        assert first.status_code == 201
        notes = first.json()["project"]["project_id"]
        app = {"platform": "ios", "name": "Snap Notes", "bundle_id": PKG_NOTES, "apple_adam_id": ADAM_NOTES}
        assert _post(client, f"/api/projects/{notes}/apps", app).status_code == 201
        app = {
            "platform": "android",
            "name": "Snap Notes",
            "package_name": PKG_NOTES,
            "connection_id": "conn-play",
        }
        assert _post(client, f"/api/projects/{notes}/apps", app).status_code == 201
        part = {"connection_id": "conn-meta", "selector_type": "ad_account", "selector_value": META_NOTES}
        assert _post(client, f"/api/projects/{notes}/bindings", part).status_code == 201

        # the second project reuses the same account connections: nothing is re-entered
        second = _post(client, "/api/projects", {"name": PROJECT_NAMES[1], "aliases": ["habits"]})
        assert second.status_code == 201
        habits = second.json()["project"]["project_id"]
        assert {c["connection_id"] for c in second.json()["connections"]} == {
            "conn-google",
            "conn-meta",
            "conn-play",
        }
        app = {
            "platform": "android",
            "name": PROJECT_NAMES[1],
            "package_name": PKG_HABITS,
            "connection_id": "conn-play",
        }
        assert _post(client, f"/api/projects/{habits}/apps", app).status_code == 201
        part = {"connection_id": "conn-meta", "selector_type": "ad_account", "selector_value": META_HABITS}
        assert _post(client, f"/api/projects/{habits}/bindings", part).status_code == 201
        assert [c.connection_id for c in store.snapshot().connections].count("conn-meta") == 1

        # the networks report their campaigns; the warehouse run assigns them automatically
        _write_campaign_pulls(data_dir / "lake")
        target = _run_warehouse(client, data_dir)
        assert _campaign_projects(target) == {
            "g-notes-ios": (notes, "auto", "assigned"),  # App Store ID of the iOS app
            "m-notes": (notes, "auto", "assigned"),  # Play URL of the Android app
            "g-habits": (habits, "auto", "assigned"),  # package name of the second project's app
            "g-other": (None, None, "unmatched"),  # an app no project registered
            "g-near": (None, None, "unmatched"),  # differs by case only: no fuzzy match (V-07)
            "m-habits-web": (None, None, "no_app"),  # web traffic promotes no app
        }

        # the user checks each project's campaigns; nothing of the other project shows (U-09)
        assert _preview_campaigns(client, notes) == {"g-notes-ios", "m-notes"}
        assert _preview_campaigns(client, habits) == {"g-habits"}

        # the campaigns without a project land in Unassigned with their reason
        listed = client.get("/api/unassigned").json()["campaigns"]
        by_id = {c["value"]: c for c in listed}
        assert {k: (v["reason"], v["promoted_app_ref"]) for k, v in by_id.items()} == {
            "g-other": ("unmatched", "com.example.unregistered"),
            "g-near": ("unmatched", "Com.Example.SnapNotes"),
            "m-habits-web": ("no_app", None),
        }
        assert [c["connection_id"] for c in by_id["m-habits-web"]["connections"]] == ["conn-meta"]
        assert all(c["assigned_project_id"] is None for c in listed)

        # manual assignment on Unassigned: stored at once, applied by the next run
        for value, connection, project in (
            ("m-habits-web", "conn-meta", habits),
            ("g-near", "conn-google", notes),
        ):
            body = {"kind": "campaign", "connection_id": connection, "value": value, "project_id": project}
            assert _post(client, "/api/unassigned/assign", body).status_code == 200
        pending = {
            c["value"]: c["assigned_project_id"] for c in client.get("/api/unassigned").json()["campaigns"]
        }
        assert pending == {"g-other": None, "g-near": notes, "m-habits-web": habits}

        target = _run_warehouse(client, data_dir)
        assigned = _campaign_projects(target)
        assert assigned["m-habits-web"] == (habits, "manual", "assigned")
        assert assigned["g-near"] == (notes, "manual", "assigned")
        assert assigned["g-notes-ios"] == (notes, "auto", "assigned")
        assert {c["value"] for c in client.get("/api/unassigned").json()["campaigns"]} == {"g-other"}
        assert _preview_campaigns(client, habits) == {"g-habits", "m-habits-web"}

    # the manual assignment persists across a restart and every later warehouse run
    with TestClient(create_app()) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        _write_campaign_pulls(data_dir / "lake")  # the next pull reports the same campaigns again
        assigned = _campaign_projects(_run_warehouse(client, data_dir))
        assert assigned["m-habits-web"] == (habits, "manual", "assigned")
        assert assigned["g-near"] == (notes, "manual", "assigned")
        assert assigned["g-other"] == (None, None, "unmatched")
        assert {c["value"] for c in client.get("/api/unassigned").json()["campaigns"]} == {"g-other"}
