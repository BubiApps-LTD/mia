# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.08: the project model (U-09, ADR-0021).

Projects, account- and project-level connections and bindings live in ``state.sqlite``; the writer copies
them into ``core.projects``, ``core.connections`` (no credential) and ``core.project_bindings``, and
``link.campaign_app`` (``warehouse/sql``) turns the campaign bindings into the campaign → project link.
``project_id`` is derived in models and never written to raw. Re-binding a campaign moves its whole
history to the new project, through an incremental run and through a rebuild from raw alike; unassigned
and conflicting campaigns belong to no project.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest

from mia import cli
from mia.lake import LakeWriter, PullMeta
from mia.lake.writer import LakeWriteError
from mia.state import open_state
from mia.state.projects import ProjectModelError, ProjectSnapshot, ProjectStore
from mia.warehouse import (
    ALL,
    WarehouseBuilder,
    attach_lake,
    build_graph,
    catalog_dir,
    load_catalog,
    load_models,
    parse_model,
    publish_projects,
    rebuild_warehouse,
)
from mia.warehouse.graph import models_dir
from mia.warehouse.raw import declared_raw_schemas
from tests.unit.test_warehouse_builder import D1, D2, FIELDS, Clock, pull

# A fact model of the shape every ad model will have: raw rows, project_id from link.campaign_app.
FACT = """-- grain: one row per campaign day, newest source revision
-- keys: source_date, campaign_id
-- partition: source_date
WITH days AS (
    SELECT source_date, key AS campaign_id, value
    FROM raw.ads__days
    QUALIFY row_number() OVER (
        PARTITION BY source_date, key ORDER BY source_revision DESC, pulled_at DESC
    ) = 1
)
SELECT d.source_date, d.campaign_id, d.value, l.project_id
FROM days AS d
LEFT JOIN link.campaign_app AS l ON l.platform = 'ads' AND l.campaign_id = d.campaign_id
"""


LINK_STREAMS = (
    "apple_ads__campaigns",
    "google_ads__campaigns",
    "meta_ads__campaigns",
    "meta_ads__adsets",
    "tiktok_ads__campaigns",
    "tiktok_ads__apps",
)


def link_inputs() -> dict[str, pa.Schema]:
    """The declared raw streams link.campaign_app reads (P7.01), as empty stand-ins."""
    declared = declared_raw_schemas()
    return {name: declared[name] for name in LINK_STREAMS}


class Ticks:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def store(tmp_path: Path) -> ProjectStore:
    return ProjectStore(open_state(tmp_path / "state.sqlite"), clock=Ticks())


def two_projects(s: ProjectStore) -> ProjectStore:
    """Two projects share one account-level ad connection; each campaign is bound to one project."""
    s.create_project("Twitter Video Downloader", project_id="p1", aliases=["tw", "twitter indirici"])
    s.create_project("Bravo", project_id="p2", reporting_currency_hint="EUR")
    s.add_connection("ads-bm", source="ads", level="account", display_name="BubiApps BM")
    s.add_connection("rc-p1", source="revenuecat", level="project", display_name="RC", owner_project_id="p1")
    for project in ("p1", "p2"):
        s.bind(project, "ads-bm", "ad_account", "acc1")  # one shared ad account
    s.bind("p1", "rc-p1", "rc_project", "proj_123")
    s.assign_campaign("ads-bm", "c1", "p1", method="auto")
    s.assign_campaign("ads-bm", "c2", "p2", method="auto")
    return s


def fact_graph() -> WarehouseBuilder:
    repo = load_models(models_dir())
    return WarehouseBuilder(build_graph([*repo.models.values(), parse_model("core.campaign_days", FACT)]))


def lake_with_history(tmp_path: Path) -> Path:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    pull(writer, [(D1, "c1", "10"), (D1, "c2", "5"), (D1, "c3", "7")], "r1")
    pull(writer, [(D2, "c1", "20"), (D2, "c2", "6"), (D2, "c3", "8")], "r2")
    return lake


def table_rows(conn: duckdb.DuckDBPyConnection, table: str) -> list[str]:
    """Every row as text, so TIMESTAMPTZ columns compare without a Python time zone library."""
    return [r[0] for r in conn.execute(f"SELECT CAST(t AS VARCHAR) FROM {table} AS t ORDER BY 1").fetchall()]  # noqa: S608


def by_project(conn: duckdb.DuckDBPyConnection) -> list[tuple[object, ...]]:
    return conn.execute(
        "SELECT campaign_id, source_date, project_id FROM core.campaign_days ORDER BY ALL"
    ).fetchall()


# --- state ------------------------------------------------------------------------------------------------


def test_state_holds_projects_connections_and_bindings(tmp_path: Path) -> None:
    snap = two_projects(store(tmp_path)).snapshot()
    assert [(p.project_id, p.aliases, p.reporting_currency_hint) for p in snap.projects] == [
        ("p1", ("tw", "twitter indirici"), None),
        ("p2", (), "EUR"),
    ]
    assert [(c.connection_id, c.level, c.owner_project_id) for c in snap.connections] == [
        ("ads-bm", "account", None),
        ("rc-p1", "project", "p1"),
    ]
    assert [(b.project_id, b.source, b.selector_type, b.selector_value, b.method) for b in snap.bindings] == [
        ("p1", "ads", "ad_account", "acc1", "manual"),
        ("p1", "ads", "campaign", "c1", "auto"),
        ("p1", "revenuecat", "rc_project", "proj_123", "manual"),
        ("p2", "ads", "ad_account", "acc1", "manual"),
        ("p2", "ads", "campaign", "c2", "auto"),
    ]
    assert snap == two_projects(store(tmp_path / "again")).snapshot()  # deterministic


@pytest.mark.parametrize(
    ("action", "needle"),
    [
        (lambda s: s.bind("p2", "rc-p1", "rc_project", "proj_123"), "belongs to another project"),
        (lambda s: s.bind("p2", "ads-bm", "campaign", "c1"), "already bound"),
        (lambda s: s.bind("p9", "ads-bm", "ad_account", "acc1"), "project p9 does not exist"),
        (lambda s: s.bind("p1", "nope", "ad_account", "acc1"), "connection nope does not exist"),
        (lambda s: s.bind("p1", "ads-bm", "country", "TR"), "selector_type must be"),
        (lambda s: s.bind("p1", "ads-bm", "ad_account", "acc2", method="guess"), "method must be"),
        (lambda s: s.assign_campaign("rc-p1", "c9", "p2"), "belongs to another project"),
        (lambda s: s.create_project("Dup", project_id="p1"), "already exists"),
        (lambda s: s.create_project("Bad", project_id="P 1"), "project_id must match"),
        (lambda s: s.create_project(" "), "must not be empty"),
        (lambda s: s.create_project("X", reporting_currency_hint="euro"), "ISO 4217"),
        (lambda s: s.add_connection("x", source="ads", level="project", display_name="X"), "owner project"),
        (
            lambda s: s.add_connection(
                "x", source="ads", level="account", display_name="X", owner_project_id="p1"
            ),
            "no owner project",
        ),
        (lambda s: s.add_connection("x", source="ads", level="team", display_name="X"), "level must be"),
    ],
)
def test_state_refuses_bindings_that_break_isolation(tmp_path: Path, action: object, needle: str) -> None:
    s = two_projects(store(tmp_path))
    before = s.snapshot()
    with pytest.raises(ProjectModelError, match=needle):
        action(s)  # type: ignore[operator]
    assert s.snapshot() == before


def test_assign_campaign_replaces_the_previous_project(tmp_path: Path) -> None:
    s = two_projects(store(tmp_path))
    s.assign_campaign("ads-bm", "c1", "p2")
    campaigns = [
        (b.project_id, b.selector_value, b.method)
        for b in s.snapshot().bindings
        if b.selector_type == "campaign"
    ]
    assert campaigns == [("p2", "c1", "manual"), ("p2", "c2", "auto")]
    assert s.unassign_campaign("ads-bm", "c1") is True
    assert s.unassign_campaign("ads-bm", "c1") is False


# --- warehouse --------------------------------------------------------------------------------------------


def test_publish_writes_the_core_tables_without_credentials(tmp_path: Path) -> None:
    s = two_projects(store(tmp_path))
    s.add_connection(
        "asc",
        source="app_store",
        level="account",
        display_name="ASC",
        expires_at=datetime(2027, 1, 1, 3, 0, tzinfo=UTC),
    )
    conn = duckdb.connect(":memory:")
    assert publish_projects(conn, s.snapshot()) == {
        "core.projects": ALL,
        "core.connections": ALL,
        "core.project_bindings": ALL,
        "core.apps": ALL,
        "core.project_repos": ALL,
        "core.user_cv_schemas": ALL,
    }
    assert conn.execute("SELECT project_id, name, aliases FROM core.projects ORDER BY 1").fetchall() == [
        ("p1", "Twitter Video Downloader", ["tw", "twitter indirici"]),
        ("p2", "Bravo", []),
    ]
    columns = {r[0] for r in conn.execute("DESCRIBE core.connections").fetchall()}
    assert columns == {
        "connection_id",
        "source",
        "level",
        "owner_project_id",
        "display_name",
        "status",
        "expires_at",
    }
    assert conn.execute(
        "SELECT epoch(expires_at) FROM core.connections WHERE connection_id = 'asc'"
    ).fetchone() == (datetime(2027, 1, 1, 3, 0, tzinfo=UTC).timestamp(),)
    # publishing the same snapshot again changes nothing, so an incremental run has nothing to redo
    assert publish_projects(conn, s.snapshot()) == {}
    s.bind("p2", "asc", "store_app", "com.bravo")
    assert publish_projects(conn, s.snapshot()) == {"core.project_bindings": ALL}


def test_project_id_is_never_written_to_raw(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    schema = pa.schema([*FIELDS[:2], pa.field("project_id", pa.string())])
    meta = PullMeta("ads", "days", "acc1", D1, D2, source_revision="r1")
    batch = pa.RecordBatch.from_pylist([{"source_date": D1, "key": "c1", "project_id": "p1"}], schema=schema)
    with pytest.raises(LakeWriteError, match="project_id"):
        writer.write_pull(meta, schema, [batch])
    lake = lake_with_history(tmp_path / "ok")
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(lake, target, fact_graph().graph, None, two_projects(store(tmp_path)).snapshot())
    with duckdb.connect(str(target), read_only=True) as conn:
        raw_columns = {r[0] for r in conn.execute("DESCRIBE raw.ads__days").fetchall()}
    assert "project_id" not in raw_columns


def test_campaign_app_prefers_manual_bindings_and_isolates_conflicts(tmp_path: Path) -> None:
    s = two_projects(store(tmp_path))
    s.add_connection("ads-2", source="ads", level="account", display_name="Second BM")
    s.assign_campaign("ads-2", "c1", "p2", method="auto")  # auto vs auto in another project: conflict
    s.assign_campaign("ads-2", "c2", "p1", method="manual")  # manual beats auto
    conn = duckdb.connect(":memory:")
    attach_lake(conn, tmp_path / "lake", link_inputs())
    publish_projects(conn, s.snapshot())
    WarehouseBuilder(load_models(models_dir())).build(conn)
    assert conn.execute(
        "SELECT platform, campaign_id, app_id, project_id, method, status FROM link.campaign_app ORDER BY ALL"
    ).fetchall() == [
        ("ads", "c1", None, None, "auto", "conflict"),
        ("ads", "c2", None, "p1", "manual", "assigned"),
    ]


def test_rebinding_moves_history_to_the_new_project(tmp_path: Path) -> None:
    s = two_projects(store(tmp_path))
    lake = lake_with_history(tmp_path)
    target = tmp_path / "mia.duckdb"
    builder = fact_graph()
    # stand-ins only for the campaign streams link.campaign_app reads: only the models over this lake's
    # streams are built
    rebuild_warehouse(lake, target, builder.graph, None, s.snapshot(), declared=link_inputs())
    with duckdb.connect(str(target)) as conn:
        assert by_project(conn) == [
            ("c1", D1, "p1"),
            ("c1", D2, "p1"),
            ("c2", D1, "p2"),
            ("c2", D2, "p2"),
            ("c3", D1, None),  # unassigned: belongs to no project
            ("c3", D2, None),
        ]

        # the user moves c1 to p2 and assigns c3 to p1: the next incremental run moves their history
        s.assign_campaign("ads-bm", "c1", "p2")
        s.assign_campaign("ads-bm", "c3", "p1")
        changes = publish_projects(conn, s.snapshot())
        assert changes == {"core.project_bindings": ALL}
        report = builder.run(conn, changes)
        # core.ad_campaigns builds over the campaign stand-ins and follows link.campaign_app too
        assert set(report.rebuilt) == {"link.campaign_app", "core.campaign_days", "core.ad_campaigns"}
        moved = by_project(conn)
        assert moved == [
            ("c1", D1, "p2"),
            ("c1", D2, "p2"),
            ("c2", D1, "p2"),
            ("c2", D2, "p2"),
            ("c3", D1, "p1"),
            ("c3", D2, "p1"),
        ]
        incremental = {
            t: table_rows(conn, t)
            for t in ("core.projects", "core.connections", "core.project_bindings", "link.campaign_app")
        }

    # a rebuild from raw with the same bindings gives the same tables (U-04, T-04)
    fresh = tmp_path / "fresh.duckdb"
    rebuild_warehouse(lake, fresh, builder.graph, None, s.snapshot())
    with duckdb.connect(str(fresh), read_only=True) as conn:
        assert by_project(conn) == moved
        for table, expected in incremental.items():
            assert table_rows(conn, table) == expected


def test_without_bindings_nothing_belongs_to_a_project(tmp_path: Path) -> None:
    lake = lake_with_history(tmp_path)
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(lake, target, fact_graph().graph, None, ProjectSnapshot())
    with duckdb.connect(str(target), read_only=True) as conn:
        assert conn.execute("SELECT count(*) FROM link.campaign_app").fetchone() == (0,)
        assert conn.execute(
            "SELECT count(*) FROM core.campaign_days WHERE project_id IS NOT NULL"
        ).fetchone() == (0,)


def test_cli_rebuild_warehouse_publishes_the_project_model(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    two_projects(ProjectStore(open_state(data_dir / "state.sqlite"), clock=Ticks()))
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    pull(writer, [(D1, "c1", "10")], "r1")
    assert cli.main(["rebuild-warehouse", "--data-dir", str(data_dir)]) == 0
    capsys.readouterr()
    with duckdb.connect(str(data_dir / "mia.duckdb"), read_only=True) as conn:
        assert conn.execute("SELECT project_id FROM core.projects ORDER BY 1").fetchall() == [
            ("p1",),
            ("p2",),
        ]
        assert conn.execute(
            "SELECT campaign_id, project_id FROM link.campaign_app ORDER BY 1"
        ).fetchall() == [
            ("c1", "p1"),
            ("c2", "p2"),
        ]
        datasets = {r[0] for r in conn.execute("SELECT dataset FROM meta.datasets").fetchall()}
    assert {"core.projects", "core.connections", "core.project_bindings", "link.campaign_app"} <= datasets
    files = set(load_catalog(catalog_dir()).datasets)
    # every raw view of the generation is documented too (P14.19), beyond the shipped catalog files
    assert {d for d in datasets if not d.startswith("raw.")} == {f for f in files if not f.startswith("raw.")}
    assert files <= datasets


def test_aliases_are_stored_as_a_json_list(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.create_project("X", project_id="px", aliases=["b", "a", "a"])
    engine = open_state(tmp_path / "state.sqlite")
    with engine.connect() as conn:
        raw = conn.exec_driver_sql("SELECT aliases FROM projects").scalar_one()
    assert json.loads(raw) == ["a", "b"]
