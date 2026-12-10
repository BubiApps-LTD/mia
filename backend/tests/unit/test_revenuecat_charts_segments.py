# SPDX-License-Identifier: AGPL-3.0-only

"""Regression test for P14.13: RevenueCat Charts are pulled segmented by store, country and product.

The real Charts API answers a chart without segments unless the request names one (``segment=<id>``, ids
from ``GET /charts/{name}/options``; an id the chart cannot use is refused with 400 ``parameter_error``).
Before this fix the connector sent only ``resolution``, ``start_date`` and ``end_date`` and the raw schema
had no column for the requested segmentation, so ``core.vendor_charts`` held no store, country or product
split and could not hold two segmentations of one chart.

The fake answers segments only when asked. Revenue offers store, country, product and offering; product is
refused. Then (a) the pull asks each wanted, offered dimension (never offering, never a top-N limit) and
names the refused one; (b) the raw rows keep the unsegmented total (``segment_dimension`` NULL) next to the
store rows 'App Store'/'Google Play' and the country rows with RevenueCat's is_other/is_total flags;
(c) ``core.vendor_charts`` and its versions hold both segmentations without key collisions.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest

from mia.connectors.base import make_client
from mia.connectors.revenuecat import RevenueCatConnector, charts
from mia.connectors.revenuecat.charts import CHARTS_SCHEMA
from mia.connectors.revenuecat.fake import FakeProject, FakeRevenueCatApi
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from tests._versions_oracle import rebuild_checked

PROJECT = "pilot"
RC_PROJECT = "proj1ab2c3d4"
CREDENTIAL = {"secret_key": "sk_fixture_not_a_real_key"}
DAYS = (date(2026, 1, 7), date(2026, 1, 8))
NOW = datetime(2026, 1, 9, 18, tzinfo=UTC)


def _cohort(d: date) -> int:
    return int(datetime.combine(d, datetime.min.time(), tzinfo=UTC).timestamp())


def _revenue(segments: list[dict[str, Any]] | None, per_segment: list[float]) -> dict[str, Any]:
    """A revenue answer over DAYS: one value per day, or one per day and segment (synthetic values)."""
    values: list[dict[str, Any]] = []
    for d in DAYS:
        if segments is None:
            values.append({"cohort": _cohort(d), "measure": 0, "value": per_segment[0], "incomplete": False})
        else:
            values += [
                {"cohort": _cohort(d), "measure": 0, "segment": i, "value": v, "incomplete": False}
                for i, v in enumerate(per_segment)
            ]
    body: dict[str, Any] = {
        "object": "chart_data", "category": "revenue", "display_name": "Revenue", "resolution": "day",
        "yaxis_currency": "USD", "last_computed_at": int(NOW.timestamp()),
        "measures": [{"display_name": "Revenue", "description": "Gross revenue", "unit": "$", "decimals": 2}],
        "values": values,
    }  # fmt: skip
    if segments is not None:
        body["segments"] = segments
    return body


def _segment(name: str, *, other: bool = False, total: bool = False) -> dict[str, Any]:
    return {"display_name": name, "is_total": total, "is_other": other}


@pytest.fixture
def api() -> FakeRevenueCatApi:
    project = FakeProject(
        RC_PROJECT,
        "Pilot",
        charts={"revenue": _revenue(None, [30.0])},
        chart_segments={
            "revenue": {
                "store": _revenue([_segment("App Store"), _segment("Google Play")], [20.0, 10.0]),
                "country": _revenue([_segment("United States"), _segment("Other", other=True)], [25.0, 5.0]),
            }
        },
        chart_options={"revenue": ["store", "country", "product", "offering"]},
    )
    return FakeRevenueCatApi(projects=[project])


def _connector(api: FakeRevenueCatApi) -> RevenueCatConnector:
    return RevenueCatConnector(CREDENTIAL, transport=api, now=lambda: NOW)


@pytest.fixture
def pulled(api: FakeRevenueCatApi, data_dir: Path) -> tuple[Any, Path]:
    import asyncio

    connector = _connector(api)
    writer = LakeWriter(data_dir / "lake")
    client = make_client(connector.egress_domains, api)
    result = asyncio.run(
        connector.pull_charts_to_lake(client, writer, RC_PROJECT, DAYS[0], DAYS[-1], charts=("revenue",))
    )
    return result, data_dir


def _asked(api: FakeRevenueCatApi) -> list[tuple[str, dict[str, list[str]]]]:
    return [
        (urlsplit(u).path.removeprefix(f"/v2/projects/{RC_PROJECT}"), parse_qs(urlsplit(u).query))
        for u in api.seen
    ]


def test_the_pull_asks_each_offered_dimension_and_names_a_refused_one(
    api: FakeRevenueCatApi, pulled: tuple[Any, Path]
) -> None:
    result, _ = pulled
    asked = _asked(api)
    assert [p for p, _q in asked] == [
        "/charts/revenue",
        "/charts/revenue/options",
        "/charts/revenue",
        "/charts/revenue",
        "/charts/revenue",
    ]
    segments = [q.get("segment", [None])[0] for p, q in asked if p == "/charts/revenue"]
    assert segments == [None, "store", "country", "product"]  # offered ∩ wanted; never 'offering'
    assert all("limit_num_segments" not in q for _p, q in asked)  # all segments, no top-N fold by MIA
    assert result.segments_skipped == ("revenue:product",)
    assert result.skipped == ()


def test_raw_rows_keep_the_total_and_each_segmentation(pulled: tuple[Any, Path]) -> None:
    result, data_dir = pulled
    assert "segment_dimension" in CHARTS_SCHEMA.names
    assert {"segment_is_other", "segment_is_total", "measure_description"} <= set(CHARTS_SCHEMA.names)
    rows = duckdb.execute(
        "SELECT segment_dimension, segment_index, segment_name, segment_is_other, CAST(value AS VARCHAR) "
        "FROM read_parquet(?) WHERE source_date = DATE '2026-01-07' "
        "ORDER BY segment_dimension NULLS FIRST, segment_index",
        [str(data_dir / "lake" / "**" / "*.parquet")],
    ).fetchall()
    assert rows == [
        (None, None, None, None, "30.000000000"),
        ("country", 0, "United States", False, "25.000000000"),
        ("country", 1, "Other", True, "5.000000000"),
        ("store", 0, "App Store", False, "20.000000000"),
        ("store", 1, "Google Play", False, "10.000000000"),
    ]
    assert result.record.rows == 2 * 5


def test_core_and_hist_hold_both_segmentations_without_key_collisions(pulled: tuple[Any, Path]) -> None:
    _, data_dir = pulled
    created = datetime(2026, 1, 1, tzinfo=UTC)
    snapshot = ProjectSnapshot(
        projects=(Project(PROJECT, "Pilot", (), None, None, created),),
        connections=(Connection("conn-rc", "revenuecat", "project", PROJECT, "RevenueCat", "active", None),),
        bindings=(Binding(PROJECT, "conn-rc", "revenuecat", "rc_project", RC_PROJECT, "manual"),),
    )
    target = data_dir / "mia.duckdb"
    rebuild_checked(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), snapshot
    )
    conn = duckdb.connect(str(target), read_only=True)
    keys = load_catalog(catalog_dir())["core.vendor_charts"].keys
    assert "segment_dimension" in keys
    listed = ", ".join(keys)
    total, distinct = conn.execute(
        f"SELECT count(*), count(DISTINCT ({listed})) FROM core.vendor_charts"  # noqa: S608 - catalog keys
    ).fetchone() or (0, 0)
    assert total == distinct == 10
    by_dimension = conn.execute(
        "SELECT segment_dimension, list(DISTINCT segment_name ORDER BY segment_name), "
        "bool_and(vendor_computed) "
        "FROM core.vendor_charts WHERE source_date = DATE '2026-01-08' GROUP BY ALL "
        "ORDER BY segment_dimension NULLS FIRST"
    ).fetchall()
    assert by_dimension == [
        (None, [None], True),
        ("country", ["Other", "United States"], True),
        ("store", ["App Store", "Google Play"], True),
    ]
    store = conn.execute(
        "SELECT segment_name, value, project_id FROM core.vendor_charts WHERE segment_dimension = 'store' "
        "AND source_date = DATE '2026-01-08' ORDER BY segment_name"
    ).fetchall()
    assert store == [("App Store", Decimal("20"), PROJECT), ("Google Play", Decimal("10"), PROJECT)]
    other = conn.execute(
        "SELECT segment_is_other, segment_is_total FROM core.vendor_charts "
        "WHERE segment_name = 'Other' LIMIT 1"
    ).fetchone()
    assert other == (True, False)
    open_versions = conn.execute(
        "SELECT count(*) FROM hist.vendor_charts_versions WHERE valid_to = 'infinity'"
    ).fetchone()
    assert open_versions == (10,)


def test_the_defaults_segment_the_revenue_and_subscriber_charts() -> None:
    assert getattr(charts, "SEGMENT_DIMENSIONS", None) == ("store", "platform", "country", "product")
    wanted = {"revenue", "actives", "mrr", "actives_new", "trials_new"}
    assert wanted <= set(getattr(charts, "SEGMENTED_CHARTS", ()))
    models = load_models(models_dir()).models
    catalog = load_catalog(catalog_dir())
    for table in ("core.vendor_charts", "hist.vendor_charts_versions"):
        assert "segment_dimension" in catalog[table].keys, table
        assert "segment_dimension" in models[table].keys, table


def test_the_catalog_join_recipe_matches_total_and_segment_rows(pulled: tuple[Any, Path]) -> None:
    """P14.14: the hist ↔ core recipe compares the nullable segment keys with IS NOT DISTINCT FROM, so a
    chart total (segment_dimension and segment_index NULL) finds its core row as a segment row does."""
    _, data_dir = pulled
    created = datetime(2026, 1, 1, tzinfo=UTC)
    snapshot = ProjectSnapshot(
        projects=(Project(PROJECT, "Pilot", (), None, None, created),),
        connections=(Connection("conn-rc", "revenuecat", "project", PROJECT, "RevenueCat", "active", None),),
        bindings=(Binding(PROJECT, "conn-rc", "revenuecat", "rc_project", RC_PROJECT, "manual"),),
    )
    target = data_dir / "mia.duckdb"
    catalog = load_catalog(catalog_dir())
    rebuild_checked(data_dir / "lake", target, load_models(models_dir()), catalog, snapshot)
    [recipe] = [
        r for r in catalog["hist.vendor_charts_versions"].join_recipes if "core.vendor_charts.provider" in r
    ]
    conn = duckdb.connect(str(target), read_only=True)
    joined = f"hist.vendor_charts_versions JOIN core.vendor_charts ON {recipe}"
    sql = (
        "SELECT count(*), count(*) FILTER (WHERE hist.vendor_charts_versions.segment_index IS NULL) "
        "FROM " + joined + " WHERE hist.vendor_charts_versions.valid_to = 'infinity'"
    )
    matched = conn.execute(sql).fetchone()
    totals = conn.execute("SELECT count(*) FROM core.vendor_charts WHERE segment_index IS NULL").fetchone()
    assert totals is not None
    assert totals[0] > 0
    assert matched == (10, totals[0])


def test_a_refused_segmentation_is_logged_by_name_and_the_charts_job_succeeds(
    api: FakeRevenueCatApi, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """P14 review r1 (orchestrator decision, replaces the stop of ba44921): a segmentation RevenueCat refuses
    never stops the scheduled charts pull, so no request error and no hold. The chart totals and every
    segmentation read are written; the refused one is named in a structured warning (no secret, S-01)."""
    import asyncio
    import logging

    from mia.connectors.base.scope import PullScope

    connector = _connector(api)
    writer = LakeWriter(data_dir / "lake")
    client = make_client(connector.egress_domains, api)
    with caplog.at_level(logging.WARNING, logger="mia.connectors.revenuecat"):
        records = asyncio.run(
            connector.pull_stream_to_lake(
                client, writer, "charts", DAYS[0], DAYS[-1],
                scope=PullScope({"rc_project": (RC_PROJECT,)}),
            )
        )  # fmt: skip
    assert records
    warned = [r for r in caplog.records if getattr(r, "refused_segmentations", None)]
    assert warned, "the refused segmentation must be logged as a structured warning"
    assert f"{RC_PROJECT} revenue:product" in warned[0].__dict__["refused_segmentations"]
    assert "revenue:product" in warned[0].getMessage()
    assert "sk_" not in warned[0].getMessage()
    written = duckdb.execute(
        "SELECT count(*) FILTER (WHERE segment_dimension IS NULL),"
        " count(*) FILTER (WHERE segment_dimension = 'store'),"
        " count(*) FILTER (WHERE segment_dimension = 'product') FROM read_parquet(?, union_by_name=true)",
        [str(data_dir / "lake" / "**" / "*.parquet")],
    ).fetchone()
    assert written is not None
    assert written[0] > 0  # the chart totals
    assert written[1] > 0  # the segmentation RevenueCat answered
    assert written[2] == 0  # the refused one has no row


def _measured(category: str, measures: list[tuple[str, str]], values: list[float]) -> dict[str, Any]:
    """A chart answer over DAYS whose ``yaxis_currency`` is USD whatever its measures' units (synthetic)."""
    return {
        "object": "chart_data", "category": category, "display_name": category.title(), "resolution": "day",
        "yaxis_currency": "USD", "last_computed_at": int(NOW.timestamp()),
        "measures": [{"display_name": name, "unit": unit, "decimals": 2} for name, unit in measures],
        "values": [
            {"cohort": _cohort(d), "measure": i, "value": v, "incomplete": False}
            for d in DAYS for i, v in enumerate(values)
        ],
    }  # fmt: skip


def test_count_and_rate_measures_carry_no_currency(data_dir: Path) -> None:
    """P15.19: RevenueCat sends yaxis_currency once per chart answer, not per measure. Raw keeps that
    chart-level value on every measure (U-04); core and hist label only the '$' measures with it, so a
    count ('#') or a rate ('%') is never read as USD."""
    import asyncio

    project = FakeProject(
        RC_PROJECT,
        "Pilot",
        charts={
            "revenue": _measured("revenue", [("Revenue", "$"), ("Transactions", "#")], [30.0, 3.0]),
            "actives": _measured("subscription_state", [("Actives", "#")], [12.0]),
            "churn": _measured("churn", [("Churn Rate", "%")], [4.5]),
        },
    )
    api = FakeRevenueCatApi(projects=[project])
    connector = _connector(api)
    writer = LakeWriter(data_dir / "lake")
    client = make_client(connector.egress_domains, api)
    asyncio.run(
        connector.pull_charts_to_lake(
            client, writer, RC_PROJECT, DAYS[0], DAYS[-1], charts=("revenue", "actives", "churn")
        )
    )
    created = datetime(2026, 1, 1, tzinfo=UTC)
    snapshot = ProjectSnapshot(
        projects=(Project(PROJECT, "Pilot", (), None, None, created),),
        connections=(Connection("conn-rc", "revenuecat", "project", PROJECT, "RevenueCat", "active", None),),
        bindings=(Binding(PROJECT, "conn-rc", "revenuecat", "rc_project", RC_PROJECT, "manual"),),
    )
    target = data_dir / "mia.duckdb"
    rebuild_checked(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), snapshot
    )
    conn = duckdb.connect(str(target), read_only=True)
    for table in ("core.vendor_charts", "hist.vendor_charts_versions"):
        labels = conn.execute(
            f"SELECT chart_name, measure_name, measure_unit, list(DISTINCT currency), count(*) "  # noqa: S608
            f"FROM {table} GROUP BY ALL ORDER BY chart_name, measure_name"
        ).fetchall()
        assert labels == [
            ("actives", "Actives", "#", [None], 2),
            ("churn", "Churn Rate", "%", [None], 2),
            ("revenue", "Revenue", "$", ["USD"], 2),
            ("revenue", "Transactions", "#", [None], 2),
        ], table
    raw = conn.execute(
        "SELECT measure_unit, list(DISTINCT currency ORDER BY currency) FROM raw.revenuecat__charts "
        "GROUP BY ALL ORDER BY measure_unit"
    ).fetchall()
    assert raw == [("#", ["USD"]), ("$", ["USD"]), ("%", ["USD"])]
