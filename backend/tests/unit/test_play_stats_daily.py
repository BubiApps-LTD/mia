# SPDX-License-Identifier: AGPL-3.0-only

"""Google Play console statistics and ratings in core (P14.20, U-01, V-02, V-03).

``core.play_stats_daily`` holds every Play report-bucket statistics line (installs, ratings, crashes, store
performance) with Google's values cast and renamed, nothing computed; ``core.store_ratings_daily`` holds
Google's own daily and total average ratings. Both read the newest generation of each report file (the
``__current`` views of P14.18), carry ``project_id`` from the ``store_app`` binding and flag Google's own
computations (averages, running totals, the conversion rate) ``vendor_computed`` in the catalog.
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from mia.connectors.google_play.bucket import BUCKET_SCHEMA
from mia.connectors.google_play.fake import BREAKDOWN_KEYS, breakdown_line
from mia.lake import LakeWriter, PullMeta
from mia.mcp.sandbox.compiler import Relations, Scope, compile_query
from mia.mcp.sandbox.exposure import Exposure, Policy
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

DEV = "5173350473622005701"
PKG, OTHER = "com.example.magicweather", "com.example.pocketsky"
D1, D2 = date(2026, 11, 1), date(2026, 11, 2)
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(Connection("conn-play", "google_play", "account", None, "Google Play", "active", None),),
    bindings=(
        Binding("prj-weather", "conn-play", "google_play", "store_app", PKG, "manual"),
        Binding("prj-other", "conn-play", "google_play", "store_app", OTHER, "manual"),
    ),
)
VENDOR_COLUMNS = {
    "core.play_stats_daily": (
        "daily_average_rating", "total_average_rating", "active_device_installs", "total_user_installs",
        "store_listing_conversion_rate",
    ),
    "core.store_ratings_daily": ("daily_average_rating", "total_average_rating"),
}  # fmt: skip


SEGMENTS = (
    ("ratings", "device", "synthphone1"), ("ratings", "carrier", "Synthetic Mobile"),
    ("ratings", "language", "de_DE"), ("ratings", "os_version", "Android 14"),
    ("ratings", "app_version", "320"), ("ratings", "country", "DE"),
    ("crashes", "device", "synthphone2"), ("crashes", "device_name", "synthphone3"),
    ("crashes", "os_version", "Android 13"), ("crashes", "app_version", "321"),
)  # fmt: skip


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def _file(
    writer: LakeWriter,
    family: str,
    package: str,
    dimension: str,
    generation: int,
    lines: list[dict[str, str]],
) -> None:
    obj = f"stats/{family}/{family}_{package}_202611_{dimension}.csv"
    meta = PullMeta(
        "google_play",
        f"stats_{family}",
        DEV,
        D1,
        date(2026, 11, 30),
        source_revision=f"{obj}@{generation:020d}",
        store_app_ref=package,
    )
    rows: list[dict[str, Any]] = [
        {
            "source_date": date.fromisoformat(line["Date"]),
            "source_tz": "UTC",
            "object_name": obj,
            "report_month": "2026-11",
            "package_name": package,
            "dimension": dimension,
            "line_number": i + 2,
            "fields_json": json.dumps({"Package Name": package} | line),
        }
        for i, line in enumerate(lines)
    ]
    writer.write_pull(meta, BUCKET_SCHEMA, [pa.RecordBatch.from_pylist(rows, schema=BUCKET_SCHEMA)])


def _installs(day: date, uninstalls: str, active: str, **extra: str) -> dict[str, str]:
    return {
        "Date": day.isoformat(), "Daily Device Installs": "20", "Daily Device Uninstalls": "6",
        "Daily Device Upgrades": "30", "Total User Installs": "900", "Daily User Installs": "17",
        "Daily User Uninstalls": uninstalls, "Active Device Installs": active, "Install events": "19",
        "Update events": "31", "Uninstall events": "7",
    } | extra  # fmt: skip


def _ratings(day: date, daily: str, total: str) -> dict[str, str]:
    return {"Date": day.isoformat(), "Daily Average Rating": daily, "Total Average Rating": total}


def _lake(tmp_path: Path) -> Path:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    # two generations of the open month's files: the newer one replaces each file's lines in full
    _file(writer, "installs", PKG, "overview", 1, [_installs(D1, "3", "100")])
    _file(writer, "installs", PKG, "country", 1, [_installs(D1, "2", "70", Country="US"),
                                                  _installs(D1, "1", "30", Country="TR")])  # fmt: skip
    _file(writer, "ratings", PKG, "overview", 1, [_ratings(D1, "4.10", "3.49")])
    _file(writer, "installs", PKG, "overview", 2, [_installs(D1, "4", "101"), _installs(D2, "5", "99")])
    _file(writer, "installs", PKG, "country", 2, [_installs(D1, "3", "71", Country="US"),
                                                  _installs(D1, "1", "30", Country="ZZ")])  # fmt: skip
    _file(writer, "ratings", PKG, "overview", 2, [_ratings(D1, "NA", "3.50"), _ratings(D2, "4.25", "3.51")])
    _file(writer, "ratings", PKG, "country", 1, [_ratings(D1, "5.00", "4.20") | {"Country": "US"}])
    _file(
        writer,
        "crashes",
        PKG,
        "overview",
        1,
        [{"Date": D1.isoformat(), "Daily Crashes": "4", "Daily ANRs": "1"}],
    )
    _file(writer, "store_performance", PKG, "traffic_source", 1, [{
        "Date": D1.isoformat(), "Traffic source": "Google Play search", "Search term": "weather radar",
        "UTM source": "", "UTM campaign": "", "Store listing visitors": "1,234",
        "Store listing acquisitions": "12", "Store listing conversion rate": "0.0097",
    }])  # fmt: skip
    _file(writer, "store_performance", PKG, "country", 1, [{
        "Date": D1.isoformat(), "Country / region": "US", "Store listing visitors": "140",
        "Store listing acquisitions": "12",
    }])  # fmt: skip
    _file(writer, "ratings", OTHER, "overview", 1, [_ratings(D1, "2.00", "2.50")])
    # every segment breakdown file, with the value header Google writes (synthetic values)
    for family, dimension, value in SEGMENTS:
        cells = (
            _ratings(D1, "4.00", "3.90")
            if family == "ratings"
            else {"Date": D1.isoformat(), "Daily Crashes": "2"}
        )
        _file(writer, family, OTHER, dimension, 1, [cells | breakdown_line(dimension, value)])
    return lake


def _build(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(
        _lake(tmp_path), target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


def test_one_row_per_package_day_family_breakdown_and_value_from_the_newest_generation(
    tmp_path: Path,
) -> None:
    with _build(tmp_path) as conn:
        keys = "store_app_ref, source_date, family, breakdown, breakdown_value"
        dup = conn.execute(
            f"SELECT {keys}, count(*) FROM core.play_stats_daily GROUP BY ALL HAVING count(*) > 1"  # noqa: S608
        ).fetchall()
        assert dup == []
        assert conn.execute(
            "SELECT family, breakdown, coalesce(breakdown_value, '-'), CAST(source_date AS VARCHAR),"
            " daily_user_uninstalls, active_device_installs, daily_user_installs, install_events,"
            " daily_device_installs, daily_device_uninstalls, daily_device_upgrades, total_user_installs,"
            " source_tz, project_id"
            " FROM core.play_stats_daily WHERE family = 'installs' AND store_app_ref = ? ORDER BY ALL",
            [PKG],
        ).fetchall() == [
            ("installs", "country", "US", "2026-11-01", 3, 71, 17, 19, 20, 6, 30, 900, "UTC", "prj-weather"),
            ("installs", "country", "ZZ", "2026-11-01", 1, 30, 17, 19, 20, 6, 30, 900, "UTC", "prj-weather"),
            ("installs", "overview", "-", "2026-11-01", 4, 101, 17, 19, 20, 6, 30, 900, "UTC", "prj-weather"),
            ("installs", "overview", "-", "2026-11-02", 5, 99, 17, 19, 20, 6, 30, 900, "UTC", "prj-weather"),
        ]  # fmt: skip
        # Google's averages as exact decimals; 'NA' (no rating that day) is NULL, never a computed value
        assert conn.execute(
            "SELECT CAST(source_date AS VARCHAR), breakdown, breakdown_value, daily_average_rating,"
            " total_average_rating FROM core.play_stats_daily"
            " WHERE family = 'ratings' AND store_app_ref = ? ORDER BY ALL",
            [PKG],
        ).fetchall() == [
            ("2026-11-01", "country", "US", Decimal("5.000000000"), Decimal("4.200000000")),
            ("2026-11-01", "overview", None, None, Decimal("3.500000000")),
            ("2026-11-02", "overview", None, Decimal("4.250000000"), Decimal("3.510000000")),
        ]
        assert conn.execute(
            "SELECT daily_crashes, daily_anrs FROM core.play_stats_daily"
            " WHERE family = 'crashes' AND store_app_ref = ?",
            [PKG],
        ).fetchall() == [(4, 1)]
        assert conn.execute(
            "SELECT breakdown, breakdown_value, store_listing_visitors, store_listing_acquisitions,"
            " store_listing_conversion_rate, search_term, utm_source FROM core.play_stats_daily"
            " WHERE family = 'store_performance' ORDER BY ALL"
        ).fetchall() == [
            ("country", "US", 140, 12, None, None, None),
            ("traffic_source", "Google Play search", 1234, 12, "0.0097", "weather radar", None),
        ]
        # every row names its winning pull
        assert conn.execute(
            "SELECT count(*) FROM core.play_stats_daily s"
            " WHERE NOT EXISTS (SELECT 1 FROM raw.published_pulls p WHERE p.pull_id = s.pull_id)"
        ).fetchall() == [(0,)]


def test_store_ratings_daily_holds_googles_averages_of_the_newest_generation(tmp_path: Path) -> None:
    with _build(tmp_path) as conn:
        assert conn.execute(
            "SELECT store_app_ref, CAST(source_date AS VARCHAR), dimension, dimension_value,"
            " CAST(daily_average_rating AS VARCHAR), CAST(total_average_rating AS VARCHAR),"
            " source_tz, project_id"
            " FROM core.store_ratings_daily ORDER BY ALL"
        ).fetchall() == sorted(
            [
                (PKG, "2026-11-01", "country", "US", "5.000000000", "4.200000000", "UTC", "prj-weather"),
                (PKG, "2026-11-01", "overview", None, None, "3.500000000", "UTC", "prj-weather"),
                (PKG, "2026-11-02", "overview", None, "4.250000000", "3.510000000", "UTC", "prj-weather"),
                (OTHER, "2026-11-01", "overview", None, "2.000000000", "2.500000000", "UTC", "prj-other"),
            ]
            + [
                (OTHER, "2026-11-01", d, v, "4.000000000", "3.900000000", "UTC", "prj-other")
                for f, d, v in SEGMENTS
                if f == "ratings"
            ]
        )


def test_googles_own_computations_are_flagged_vendor_computed(tmp_path: Path) -> None:
    with _build(tmp_path) as conn:
        for table, columns in VENDOR_COLUMNS.items():
            flagged = conn.execute(
                "SELECT column_name, vendor_computed, additivity FROM meta.columns WHERE dataset = ?"
                " AND column_name IN (SELECT unnest(?)) ORDER BY 1",
                [table, list(columns)],
            ).fetchall()
            assert flagged == sorted((c, True, "not_additive") for c in columns), table


def test_project_scope_returns_only_the_bound_packages_rows(tmp_path: Path) -> None:
    with _build(tmp_path) as conn:
        catalog = conn.execute(
            "SELECT dataset, column_name, pii_class, mcp_exposure FROM meta.columns"
        ).fetchall()
        exposure = Exposure.from_catalog(catalog)
        columns = conn.execute(
            "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
            "FROM information_schema.columns WHERE table_schema IN ('core', 'link', 'raw', 'meta') "
            "GROUP BY ALL"
        ).fetchall()
        relations = Relations.from_columns(dict(columns), exposure)
        policy = Policy(hash_key="k" * 32)
        for table in ("core.play_stats_daily", "core.store_ratings_daily"):
            sql = f"SELECT DISTINCT store_app_ref FROM {table}"  # noqa: S608
            for project, package in (("prj-weather", PKG), ("prj-other", OTHER)):
                compiled = compile_query(sql, Scope(project), relations, policy)
                assert conn.execute(compiled.sql).fetchall() == [(package,)], (table, project)


def test_every_segment_breakdown_names_its_value(tmp_path: Path) -> None:
    """Segment questions (country, device, carrier, language, OS, app version) need the breakdown value."""
    assert set(BREAKDOWN_KEYS) >= {d for _, d, _ in SEGMENTS}
    with _build(tmp_path) as conn:
        assert conn.execute(
            "SELECT family, breakdown, breakdown_value FROM core.play_stats_daily"
            " WHERE store_app_ref = ? AND family IN ('ratings', 'crashes') AND breakdown <> 'overview'"
            " ORDER BY ALL",
            [OTHER],
        ).fetchall() == sorted(SEGMENTS)
        assert conn.execute(
            "SELECT 'ratings', dimension, dimension_value FROM core.store_ratings_daily"
            " WHERE store_app_ref = ? AND dimension <> 'overview' ORDER BY ALL",
            [OTHER],
        ).fetchall() == sorted(s for s in SEGMENTS if s[0] == "ratings")
        assert conn.execute(
            "SELECT count(*) FROM core.play_stats_daily"
            " WHERE breakdown <> 'overview' AND breakdown_value IS NULL"
        ).fetchall() == [(0,)]


VISITORS_PITFALL = "store_listing_visitors are unique users of one day"


def test_store_listing_visitors_are_not_summable_and_a_sum_warns(tmp_path: Path) -> None:
    """P14 review r1: daily unique visitors summed over days count a user once per day (not sum_safe)."""
    from mia.mcp.reader import Dataset, GenerationMeta, additivity_warnings

    catalog = load_catalog(catalog_dir())
    for table, column in (
        ("core.play_stats_daily", "store_listing_visitors"),
        ("hist.play_stats_daily_versions", "store_listing_visitors"),
    ):
        d = catalog.datasets[table]
        (doc,) = [c for c in d.columns if c.name == column]
        assert doc.additivity == "not_additive", table
        assert any(VISITORS_PITFALL in p and column in d.tags_of(p) for p in d.pitfalls), table
    raw = catalog.datasets["raw.google_play__stats_store_performance"]
    (key,) = [k for k in raw.json_fields if k.key == "Store listing visitors"]
    assert key.additivity == "not_additive"
    assert any("visitors are unique users of one day" in p for p in raw.pitfalls)

    with _build(tmp_path) as conn:
        catalog_rows = conn.execute(
            "SELECT dataset, column_name, pii_class, mcp_exposure FROM meta.columns"
        ).fetchall()
        columns = conn.execute(
            "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
            "FROM information_schema.columns WHERE table_schema IN ('core', 'link', 'raw', 'meta') "
            "GROUP BY ALL"
        ).fetchall()
        relations = Relations.from_columns(dict(columns), Exposure.from_catalog(catalog_rows))
        names = [r[0] for r in conn.execute("DESCRIBE SELECT * FROM meta.columns").fetchall()]
        docs = tuple(
            dict(zip(names, r, strict=True))
            for r in conn.execute(
                "SELECT * FROM meta.columns WHERE dataset = 'core.play_stats_daily'"
            ).fetchall()
        )
        pitfalls, tags = conn.execute(
            "SELECT pitfalls, pitfall_tags FROM meta.datasets WHERE dataset = 'core.play_stats_daily'"
        ).fetchone() or ((), ())
    meta = GenerationMeta(
        1, CREATED, {}, relations,
        {"core.play_stats_daily": Dataset(
            "core.play_stats_daily", "core", "", None, (), (), (), tuple(pitfalls), None, None, tuple(tags)
        )},
        {"core.play_stats_daily": docs}, (),
    )  # fmt: skip
    compiled = compile_query(
        "SELECT sum(store_listing_visitors) FROM core.play_stats_daily WHERE family = 'store_performance'",
        Scope("prj-weather"),
        relations,
        Policy(hash_key="k" * 32),
    )
    (warning,) = additivity_warnings(compiled, meta)
    assert warning.startswith(
        "sum(core.play_stats_daily.store_listing_visitors): the catalog marks this column not_additive"
    )
    assert VISITORS_PITFALL in warning


ZERO_PITFALL = (
    "Google writes 0 (newer files) or NA (older files) for a day without ratings; both are NULL here."
)
INSTALLS_PITFALL = (
    "Google no longer fills Total User Installs in its installs files (0 in every line): NULL here"
)


def test_googles_no_value_zeros_are_null(tmp_path: Path) -> None:
    """P15.20: a 0 star average or a 0 Total User Installs is Google's 'no value', read as NULL (ADR-0055)."""
    d3 = date(2026, 11, 3)
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    _file(writer, "ratings", PKG, "overview", 1,
          [_ratings(D1, "0", "3.50"), _ratings(D2, "0.00", "0"), _ratings(d3, "4.25", "3.51")])  # fmt: skip
    _file(writer, "installs", PKG, "overview", 1,
          [_installs(D1, "3", "100"), _installs(d3, "0", "99", **{"Total User Installs": "0"})])  # fmt: skip
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(lake, target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT)
    expected_ratings = [
        ("2026-11-01", None, Decimal("3.500000000")),
        ("2026-11-02", None, None),
        ("2026-11-03", Decimal("4.250000000"), Decimal("3.510000000")),
    ]
    expected_installs = [("2026-11-01", 900, 3), ("2026-11-03", None, 0)]
    with duckdb.connect(str(target), read_only=True) as conn:
        for table, family, current in (
            ("core.store_ratings_daily", "", ""),
            ("hist.store_ratings_daily_versions", "", " AND valid_to = 'infinity'"),
            ("core.play_stats_daily", " AND family = 'ratings' AND breakdown = 'overview'", ""),
            (
                "hist.play_stats_daily_versions",
                " AND family = 'ratings' AND breakdown = 'overview'",
                " AND valid_to = 'infinity'",
            ),
        ):
            assert (
                conn.execute(
                    "SELECT CAST(source_date AS VARCHAR), daily_average_rating, total_average_rating"  # noqa: S608
                    f" FROM {table} WHERE store_app_ref = ?{family}{current} ORDER BY 1",
                    [PKG],
                ).fetchall()
                == expected_ratings
            ), table
        for table, current in (
            ("core.play_stats_daily", ""),
            ("hist.play_stats_daily_versions", " AND valid_to = 'infinity'"),
        ):
            # a written 0 stays 0 in every other count (daily_user_uninstalls of the D3 line)
            assert (
                conn.execute(
                    "SELECT CAST(source_date AS VARCHAR), total_user_installs, daily_user_uninstalls"  # noqa: S608
                    f" FROM {table} WHERE store_app_ref = ? AND family = 'installs'{current} ORDER BY 1",
                    [PKG],
                ).fetchall()
                == expected_installs
            ), table
        # the raw cells keep Google's 0 as written (U-04)
        assert conn.execute(
            "SELECT json_extract_string(fields_json, '$.\"Daily Average Rating\"')"
            " FROM raw.google_play__stats_ratings__current ORDER BY source_date"
        ).fetchall() == [("0",), ("0.00",), ("4.25",)]
        assert conn.execute(
            "SELECT json_extract_string(fields_json, '$.\"Total User Installs\"')"
            " FROM raw.google_play__stats_installs__current ORDER BY source_date"
        ).fetchall() == [("900",), ("0",)]
    catalog = load_catalog(catalog_dir())
    for table, columns, pitfall in (
        ("core.store_ratings_daily", {"daily_average_rating", "total_average_rating"}, ZERO_PITFALL),
        ("hist.store_ratings_daily_versions", {"daily_average_rating", "total_average_rating"}, ZERO_PITFALL),
        ("core.play_stats_daily", {"daily_average_rating", "total_average_rating"}, ZERO_PITFALL),
        ("hist.play_stats_daily_versions", {"daily_average_rating", "total_average_rating"}, ZERO_PITFALL),
        ("core.play_stats_daily", {"total_user_installs"}, INSTALLS_PITFALL),
        ("hist.play_stats_daily_versions", {"total_user_installs"}, INSTALLS_PITFALL),
    ):
        d = catalog.datasets[table]
        assert any(pitfall in p and columns <= set(d.tags_of(p)) for p in d.pitfalls), (table, pitfall)
