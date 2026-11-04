# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P4.23 (SP-16): App Store Connect custom product page and product page experiment
snapshots.

- The connector declares ``custom_product_pages`` and ``product_page_experiments`` (full snapshots kept in
  full: ``append``), named in the catalog as raw streams of ``hist.custom_product_pages`` and
  ``hist.product_page_experiments``.
- ``custom_product_pages``: every page of every app with Apple's name, URL and visible flag;
  ``product_page_experiments``: one row per treatment with the experiment's name, state, traffic proportion
  and start and end time (an experiment without treatments keeps one row); one pull per account; an
  unchanged snapshot writes nothing (V-08); a key without the App Manager role is ``PermissionMissing``
  naming it and writes nothing.
- Results stay unavailable: ``meta.capabilities`` keeps ``product_page_experiment_results`` and
  ``custom_product_page_breakdown`` ``unavailable`` and no stream or table carries a result column (U-01).
- ``hist``: empty before the first pull, the snapshot's rows after it (golden file, project from the
  ``store_app`` binding), and a state change closes the old version.
"""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest

from mia.connectors.app_store_connect import RAW_SCHEMAS, AppStoreConnectConnector
from mia.connectors.app_store_connect.fake import (
    FakeAppStoreConnectApi,
    FakeTeam,
    docs_credential,
    docs_key,
    docs_sample,
)
from mia.connectors.app_store_connect.product_pages import (
    CUSTOM_PRODUCT_PAGES_SCHEMA,
    PRODUCT_PAGE_EXPERIMENTS_SCHEMA,
    experiment_rows,
    page_rows,
)
from mia.connectors.base import BadResponse, PermissionMissing, make_client
from mia.connectors.base.spec import Cursor, ReplacementMode
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas, rebuild_warehouse

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
MAGIC_WEATHER, POCKET_SKY = "1584931234", "1601234567"
VENDOR = "85012345"
GOLDEN = Path(__file__).parents[1] / "fixtures" / "golden" / "app_store_connect" / "hist_product_pages.json"
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),
        Project("prj-other", "PocketSky", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),
    ),
    connections=(
        Connection("conn-asc", "app_store_connect", "account", None, "App Store Connect", "active", None),
    ),
    bindings=(
        Binding("prj-weather", "conn-asc", "app_store_connect", "store_app", MAGIC_WEATHER, "manual"),
        Binding("prj-other", "conn-asc", "app_store_connect", "store_app", POCKET_SKY, "manual"),
    ),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def setup(
    team: FakeTeam | None = None, **fake: object
) -> tuple[AppStoreConnectConnector, FakeAppStoreConnectApi, Any]:
    key = docs_key()
    api = FakeAppStoreConnectApi(team=team or docs_sample(), public_key=key.public_key(), **fake)  # type: ignore[arg-type]
    connector = AppStoreConnectConnector(docs_credential(key), transport=api, now=lambda: NOW)
    return connector, api, make_client(connector.egress_domains, api)


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


def test_streams_are_declared_full_snapshots_needing_the_app_manager_role() -> None:
    spec = AppStoreConnectConnector().spec
    for name, schema in (
        ("custom_product_pages", CUSTOM_PRODUCT_PAGES_SCHEMA),
        ("product_page_experiments", PRODUCT_PAGE_EXPERIMENTS_SCHEMA),
    ):
        stream = spec.stream(name)
        assert stream.cursor is Cursor.FULL_SNAPSHOT
        assert stream.replacement.mode is ReplacementMode.APPEND
        assert "App Manager role" in stream.caveats
        assert RAW_SCHEMAS[name] == schema
        assert declared_raw_schemas()[f"app_store_connect__{name}"] == schema
    assert CUSTOM_PRODUCT_PAGES_SCHEMA.names == ["app_id", "page_id", "name", "url", "visible"]
    assert PRODUCT_PAGE_EXPERIMENTS_SCHEMA.names == [
        "app_id", "experiment_id", "experiment_name", "platform", "state", "traffic_proportion", "started_at",
        "ended_at", "treatment_id", "treatment_name", "promoted_at",
    ]  # fmt: skip
    assert "product pages" in str(spec.auth.notice)
    catalog = load_catalog(catalog_dir())
    assert catalog["hist.custom_product_pages"].sources == ("app_store_connect/custom_product_pages",)
    assert catalog["hist.product_page_experiments"].sources == ("app_store_connect/product_page_experiments",)


def test_results_stay_unavailable_and_no_result_column_exists() -> None:
    capabilities = {c["question_type"]: c for c in AppStoreConnectConnector.CAPABILITIES}
    for question in ("product_page_experiment_results", "custom_product_page_breakdown"):
        assert capabilities[question]["status"] == "unavailable"
        assert capabilities[question]["platform"] == "ios"
    columns = set(CUSTOM_PRODUCT_PAGES_SCHEMA.names) | set(PRODUCT_PAGE_EXPERIMENTS_SCHEMA.names)
    for word in ("impression", "conversion", "install", "download", "rate", "lift", "winner", "result"):
        assert not [c for c in columns if word in c], word


# --- pulls -------------------------------------------------------------------------------------------------


async def test_custom_product_pages_read_every_page_of_every_app(tmp_path: Path) -> None:
    connector, api, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await connector.pull_custom_product_pages_to_lake(client, writer)
    assert (record.status, record.rows, record.account_id) == ("written", 2, VENDOR)
    rows = await connector.custom_product_pages(client, connector._tokens_for(None), MAGIC_WEATHER)
    assert [(r["page_id"], r["name"], r["visible"]) for r in rows] == [
        ("cpp-rain", "Rain alerts", True),
        ("cpp-ski", "Ski forecast", False),
    ]
    assert rows[0]["url"] == "https://apps.apple.com/app/id1584931234?ppid=cpp-rain"
    paths = {urlsplit(u).path for u in api.seen}
    assert {
        f"/v1/apps/{MAGIC_WEATHER}/appCustomProductPages",
        f"/v1/apps/{POCKET_SKY}/appCustomProductPages",
    } <= paths
    again = await connector.pull_custom_product_pages_to_lake(client, writer)
    assert again.status == "unchanged"  # V-08


async def test_experiments_have_one_row_per_treatment_with_apples_dates(tmp_path: Path) -> None:
    connector, api, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await connector.pull_product_page_experiments_to_lake(client, writer)
    assert (record.status, record.rows) == ("written", 3)
    rows = await connector.product_page_experiments(client, connector._tokens_for(None), MAGIC_WEATHER)
    assert [
        (r["experiment_id"], r["experiment_name"], r["state"], r["traffic_proportion"], r["treatment_id"],
         r["treatment_name"])
        for r in rows
    ] == [
        ("exp-icon", "Icon test", "COMPLETED", 50, "trt-dark", "Dark icon"),
        ("exp-icon", "Icon test", "COMPLETED", 50, "trt-sun", "Sun icon"),
        ("exp-shots", "Screenshots v2", "PREPARE_FOR_SUBMISSION", 25, None, None),  # no treatment yet
    ]  # fmt: skip
    assert rows[0]["started_at"] == datetime(2025, 12, 1, 16, tzinfo=UTC)  # V-03: UTC
    assert rows[0]["ended_at"] == datetime(2025, 12, 29, 16, tzinfo=UTC)
    assert rows[0]["promoted_at"] == datetime(2025, 12, 30, 9, 15, tzinfo=UTC)
    assert rows[1]["promoted_at"] is None
    assert rows[2]["started_at"] is None
    listing = [query(u) for u in api.seen if urlsplit(u).path.endswith("/appStoreVersionExperimentsV2")]
    assert listing
    assert all(q["include"] == "appStoreVersionExperimentTreatments" for q in listing)
    again = await connector.pull_product_page_experiments_to_lake(client, writer)
    assert again.status == "unchanged"


@pytest.mark.parametrize(
    ("endpoint", "pull"),
    [
        ("appCustomProductPages", "pull_custom_product_pages_to_lake"),
        ("appStoreVersionExperimentsV2", "pull_product_page_experiments_to_lake"),
    ],
)
async def test_without_the_app_manager_role_nothing_is_written(
    tmp_path: Path, endpoint: str, pull: str
) -> None:
    connector, _, client = setup(forbidden=frozenset({endpoint}))
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    with pytest.raises(PermissionMissing) as caught:
        await getattr(connector, pull)(client, writer)
    assert caught.value.permission == "App Manager role"
    assert not list((tmp_path / "lake").rglob("*.parquet"))


def test_malformed_answers_are_bad_responses() -> None:
    experiment = {
        "type": "appStoreVersionExperiments",
        "id": "exp-1",
        "attributes": {"name": "x", "trafficProportion": 50},
        "relationships": {
            "appStoreVersionExperimentTreatments": {
                "data": [{"type": "appStoreVersionExperimentTreatments", "id": "trt-1"}]
            }
        },
    }
    with pytest.raises(BadResponse, match="lacks its included treatment"):
        experiment_rows({"data": [experiment]}, MAGIC_WEATHER)
    over = {**experiment, "attributes": {"trafficProportion": 150}, "relationships": {}}
    with pytest.raises(BadResponse, match="not a percentage"):
        experiment_rows({"data": [over]}, MAGIC_WEATHER)
    naive = {**experiment, "attributes": {"startDate": "2025-12-01T08:00:00"}, "relationships": {}}
    with pytest.raises(BadResponse, match="no time zone"):
        experiment_rows({"data": [naive]}, MAGIC_WEATHER)
    page = {"type": "appCustomProductPages", "id": "cpp-1", "attributes": {"visible": "yes"}}
    with pytest.raises(BadResponse, match="visible is not a boolean"):
        page_rows({"data": [page]}, MAGIC_WEATHER)
    with pytest.raises(BadResponse, match="expected appCustomProductPages"):
        page_rows({"data": [experiment]}, MAGIC_WEATHER)


# --- hist: empty to filled, golden rows, versions ----------------------------------------------------------


def _shown(conn: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
    cursor = conn.execute(sql)
    names = [d[0] for d in cursor.description]
    return [
        {
            k: v.astimezone(UTC).isoformat() if isinstance(v, datetime) else v
            for k, v in zip(names, row, strict=True)
        }
        for row in cursor.fetchall()
    ]


async def test_hist_tables_go_from_empty_to_the_golden_rows_and_version_a_change(tmp_path: Path) -> None:
    with build(tmp_path) as conn:
        assert conn.execute("SELECT count(*) FROM hist.custom_product_pages").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM hist.product_page_experiments").fetchone() == (0,)

    team = docs_sample()
    connector, _, client = setup(team)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    pages = await connector.pull_custom_product_pages_to_lake(client, writer)
    experiments = await connector.pull_product_page_experiments_to_lake(client, writer)
    with build(tmp_path) as conn:
        shown = {
            "custom_product_pages": _shown(
                conn,
                "SELECT store_app_ref, page_id, name, url, visible, project_id "
                "FROM hist.custom_product_pages ORDER BY page_id",
            ),
            "product_page_experiments": _shown(
                conn,
                "SELECT store_app_ref, experiment_id, experiment_name, platform, state, traffic_proportion, "
                "started_at, ended_at, treatment_id, treatment_name, promoted_at, project_id "
                "FROM hist.product_page_experiments ORDER BY experiment_id, treatment_id NULLS LAST",
            ),
        }
        assert conn.execute("SELECT DISTINCT pull_id FROM hist.custom_product_pages").fetchall() == [
            (pages.pull_id,)
        ]
        assert conn.execute("SELECT DISTINCT pull_id FROM hist.product_page_experiments").fetchall() == [
            (experiments.pull_id,)
        ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert json.loads(json.dumps(shown)) == json.loads(GOLDEN.read_text(encoding="utf-8"))

    # the preparing test gets a treatment and goes into review; the hidden page is deleted
    shots = team.page_experiments[MAGIC_WEATHER][1]
    shots["state"] = "IN_REVIEW"
    shots["treatments"] = [{"id": "trt-new", "name": "New screenshots", "promotedDate": None}]
    team.custom_product_pages[MAGIC_WEATHER].pop()
    second = await connector.pull_product_page_experiments_to_lake(client, writer)
    second_pages = await connector.pull_custom_product_pages_to_lake(client, writer)
    assert (second.status, second_pages.status) == ("written", "written")
    with build(tmp_path) as conn:
        versions = conn.execute(
            "SELECT state, treatment_id, valid_from, valid_to FROM hist.product_page_experiments "
            "WHERE experiment_id = 'exp-shots' ORDER BY valid_from"
        ).fetchall()
        assert [(v[0], v[1]) for v in versions] == [
            ("PREPARE_FOR_SUBMISSION", None),
            ("IN_REVIEW", "trt-new"),
        ]
        assert versions[0][3] == second.pulled_at == versions[1][2]
        assert conn.execute(
            "SELECT state FROM hist.product_page_experiments "
            "WHERE experiment_id = 'exp-shots' AND valid_to = 'infinity'::TIMESTAMPTZ"
        ).fetchall() == [("IN_REVIEW",)]
        # the completed test did not change: one open version per treatment
        assert conn.execute(
            "SELECT count(*) FROM hist.product_page_experiments "
            "WHERE experiment_id = 'exp-icon' AND valid_to = 'infinity'::TIMESTAMPTZ"
        ).fetchone() == (2,)
        assert conn.execute(
            "SELECT valid_to FROM hist.custom_product_pages WHERE page_id = 'cpp-ski'"
        ).fetchone() == (second_pages.pulled_at,)


@pytest.mark.parametrize(
    "pull",
    [
        "pull_custom_product_pages_to_lake",
        "pull_product_page_experiments_to_lake",
        "pull_price_schedules_to_lake",
        "pull_builds_to_lake",
    ],
)
async def test_a_snapshot_pull_always_covers_the_whole_team(tmp_path: Path, pull: str) -> None:
    # P4 review r1: hist treats every published pull as a complete snapshot of the vendor account, so a pull
    # scoped to some apps would close the versions of every other app. The snapshot pulls take no app scope.
    connector, _, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    with pytest.raises(TypeError):
        await getattr(connector, pull)(client, writer, app_ids=[MAGIC_WEATHER])
    assert not list((tmp_path / "lake").rglob("*.parquet"))
