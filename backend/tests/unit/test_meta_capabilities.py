# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P5.06: ``meta.capabilities`` (docs/data/meta-layer.md, ADR-0008).

- every connector's ``CAPABILITIES`` entries are valid, and the wave-2 sources declare theirs: GA4 standard
  mode cannot join users, the BigQuery bridge (deep mode) can, AdMob has no campaign or cohort ad revenue,
  MAX user-level data has per-user ad revenue;
- the source x platform x question type matrix is filled from the project's connections (owned or bound;
  an unbound connection gives no row), narrowed to the project's app platforms, carries the connection
  status, and plan-dependent entries appear only for a connection whose plan was detected;
- a rebuild writes the table (empty without projects), the catalog documents every column, and the sandbox
  keeps one project's rows in project scope (U-09);
- the server instructions point agents to it.
"""

from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pytest

from mia.connectors.admob import AdMobConnector
from mia.connectors.applovin_max import AppLovinMaxConnector
from mia.connectors.bigquery_bridge import BigQueryBridgeConnector
from mia.connectors.ga4 import Ga4Connector
from mia.mcp.sandbox.compiler import Filter, Relations, Scope, compile_query
from mia.mcp.server import load_instructions
from mia.state import open_state
from mia.state.projects import ProjectSnapshot, ProjectStore
from mia.warehouse import ALL, catalog_dir, load_catalog, rebuild_warehouse, undocumented
from mia.warehouse.capabilities import (
    STATUSES,
    Capability,
    CapabilityError,
    capability_rows,
    declared_capabilities,
    parse_entry,
    publish_capabilities,
)
from mia.warehouse.graph import build_graph

COLUMNS = (
    "project_id, source, connection_id, connection_status, platform, question_type, status, effective_date,"
    " measurement, basis, plan"
)


def _store(tmp_path: Path) -> ProjectStore:
    s = ProjectStore(open_state(tmp_path / "state.sqlite"), clock=lambda: datetime(2026, 10, 31, tzinfo=UTC))
    s.create_project("Alpha", project_id="p1")
    s.create_project("Bravo", project_id="p2")
    s.create_project("Charlie", project_id="p3")
    s.add_app("p1", platform="ios", name="Alpha iOS", bundle_id="com.alpha")
    # p1: GA4 (standard mode) bound; p2: its own BigQuery bridge and a shared AdMob account; p3: nothing
    s.add_connection("ga4-acc", source="ga4", level="account", display_name="GA4")
    s.bind("p1", "ga4-acc", "ga4_property", "123")
    s.add_connection(
        "bq-p2", source="bigquery_bridge", level="project", display_name="BQ", owner_project_id="p2"
    )
    s.add_connection("admob-acc", source="admob", level="account", display_name="AdMob", status="auth_error")
    s.bind("p2", "admob-acc", "ad_unit", "ca-app-pub-1/2")
    s.add_connection("max-acc", source="applovin_max", level="account", display_name="MAX")  # unbound
    return s


def test_every_connector_declares_valid_entries_and_wave_2_has_its_own() -> None:
    declared = declared_capabilities()
    assert {"ga4", "bigquery_bridge", "admob", "applovin_max"} <= set(declared)
    for entries in declared.values():
        assert all(c.status in STATUSES and c.evidence.startswith("https://") for c in entries)

    def status(connector: object, question: str) -> str:
        [entry] = [e for e in getattr(connector, "CAPABILITIES") if e["question_type"] == question]  # noqa: B009
        return str(entry["status"])

    assert status(Ga4Connector, "user_level_join") == "unavailable"
    assert status(Ga4Connector, "aggregate_only") == "available"
    assert status(BigQueryBridgeConnector, "user_level_join") == "available"
    assert status(AdMobConnector, "campaign_cohort_ad_revenue") == "unavailable"
    assert status(AppLovinMaxConnector, "user_level_join") == "available"


def test_an_invalid_entry_is_refused() -> None:
    good = {"question_type": "user_level_join", "status": "available", "reason": "r", "evidence": "https://x"}
    assert parse_entry("s", good).platforms == ("ios", "android")
    for bad in (
        {**good, "status": "maybe"},
        {**good, "question_type": "User Join"},
        {**good, "evidence": "http://x"},
        {**good, "platform": "web"},
        {**good, "effective_date": "April 2021"},
        {**good, "score": "1"},
        {k: v for k, v in good.items() if k != "reason"},
    ):
        with pytest.raises(CapabilityError):
            parse_entry("s", bad)

    class Twice:
        id = "twice"
        CAPABILITIES = (good, good)

    with pytest.raises(CapabilityError, match="declared twice"):
        declared_capabilities([Twice()])


def test_matrix_comes_from_the_projects_connections_and_platforms(tmp_path: Path) -> None:
    conn = duckdb.connect(":memory:")
    assert publish_capabilities(conn, _store(tmp_path).snapshot()) == {"meta.capabilities": ALL}
    got = conn.execute(f"SELECT {COLUMNS} FROM meta.capabilities ORDER BY ALL").fetchall()  # noqa: S608
    assert got == [
        # p1 has only an iOS app: GA4 rows for ios only
        (
            "p1",
            "ga4",
            "ga4-acc",
            "active",
            "ios",
            "aggregate_only",
            "available",
            None,
            None,
            "connection",
            None,
        ),
        (
            "p1",
            "ga4",
            "ga4-acc",
            "active",
            "ios",
            "user_level_join",
            "unavailable",
            None,
            None,
            "connection",
            None,
        ),
        # p2 has no app: both platforms; the broken AdMob connection shows its status
        *[
            (
                *("p2", "admob", "admob-acc", "auth_error", p, "campaign_cohort_ad_revenue", "unavailable"),
                *(None, None, "connection", None),
            )
            for p in ("android", "ios")
        ],
        *[
            ("p2", "bigquery_bridge", "bq-p2", "active", p, q, s, None, None, "connection", None)
            for p in ("android", "ios")
            for q, s in (("campaign_cohort_ad_revenue", "observed"), ("user_level_join", "available"))
        ],
    ]
    # the unbound MAX connection and the project without connections give no row
    assert conn.execute(
        "SELECT count(*) FROM meta.capabilities WHERE source = 'applovin_max' OR project_id = 'p3'"
    ).fetchone() == (0,)
    assert conn.execute(
        "SELECT count(*) FROM meta.capabilities WHERE reason = '' OR evidence = ''"
    ).fetchone() == (0,)


def test_plan_entries_need_a_detected_plan(tmp_path: Path) -> None:
    snapshot = _store(tmp_path).snapshot()
    declared = {
        "ga4": (
            Capability("ga4", "aggregate_only", "available", "r", "https://e", ("ios",)),
            Capability(
                "ga4",
                "ios_user_level_attribution",
                "restricted",
                "amm",
                "https://e",
                ("ios",),
                effective_date=date(2021, 4, 26),
                measurement="mmp_program",
                plan="premium",
            ),
        )
    }
    plain = capability_rows(snapshot, declared)
    assert [(r[5], r[11]) for r in plain] == [("aggregate_only", "connection")]
    detected = capability_rows(snapshot, declared, plans={"ga4-acc": ["premium"]})
    assert [(r[5], r[6], r[7], r[8], r[11], r[12]) for r in detected] == [
        ("aggregate_only", "available", None, None, "connection", None),
        (
            "ios_user_level_attribution",
            "restricted",
            date(2021, 4, 26),
            "mmp_program",
            "plan_detection",
            "premium",
        ),
    ]
    assert capability_rows(snapshot, declared, plans={"other": ["premium"]}) == plain


def test_rebuild_writes_it_documented_and_scoped_by_project(tmp_path: Path) -> None:
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(tmp_path / "lake", target, build_graph([]), None, _store(tmp_path).snapshot())
    with duckdb.connect(str(target), read_only=True) as conn:
        assert conn.execute("SELECT count(DISTINCT project_id) FROM meta.capabilities").fetchone() == (2,)
        catalog = load_catalog(catalog_dir())
        assert [p for p in undocumented(conn, catalog) if "meta.capabilities" in p] == []
        columns = [r[0] for r in conn.execute("DESCRIBE meta.capabilities").fetchall()]
        relations = Relations.from_columns({"meta.capabilities": columns})
        assert relations.get("meta.capabilities").filter is Filter.PROJECT_COLUMN  # type: ignore[union-attr]
        compiled = compile_query("SELECT DISTINCT project_id FROM meta.capabilities", Scope("p1"), relations)
        assert conn.execute(compiled.sql).fetchall() == [("p1",)]

    empty = tmp_path / "empty.duckdb"
    rebuild_warehouse(tmp_path / "lake", empty, build_graph([]))
    with duckdb.connect(str(empty), read_only=True) as conn:
        assert conn.execute("SELECT count(*) FROM meta.capabilities").fetchone() == (0,)
    assert capability_rows(ProjectSnapshot(), declared_capabilities()) == []


def test_instructions_point_agents_to_the_matrix() -> None:
    text = load_instructions()
    section = text.split("## Attribution and capabilities", 1)[1].split("\n## ", 1)[0]
    assert "meta.capabilities" in section
    for word in ("question_type", "platform", "unavailable", "restricted", "evidence"):
        assert word in section
