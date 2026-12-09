# SPDX-License-Identifier: AGPL-3.0-only

"""Account-wide Play bucket reports keep each line's app and day (P14.01)."""

import csv
import io
from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa

from mia.connectors.google_play.bucket import (
    BUCKET_SCHEMA,
    EARNINGS_FILES,
    SALES_FILES,
    STATS_INSTALLS,
    SUBSCRIPTION_STATS,
    BucketFamily,
    BucketObject,
    classify,
    object_rows,
)
from mia.lake import LakeWriter, PullMeta
from mia.warehouse.raw import attach_lake


def _csv(header: list[str], lines: list[list[str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(lines)
    return out.getvalue()


def _object(name: str, family: BucketFamily) -> BucketObject:
    obj = classify(name, "1700000000000001", None, family)
    assert obj is not None
    return obj


def test_account_wide_lines_carry_their_package() -> None:
    old_earnings = _object("earnings/earnings_202610_5173350473622005701-1.zip", EARNINGS_FILES)
    old_rows = object_rows(
        old_earnings,
        _csv(
            ["Description", "Transaction Date", "Product id", "Amount (Merchant Currency)"],
            [
                ["GPA.1", "Oct 3, 2026", "pkg.a", "1.00"],
                ["GPA.2", "Oct 4, 2026", "pkg.b", "2.00"],
                ["Fee", "Oct 5, 2026", "", "-0.10"],
            ],
        ),
    )
    assert [r["package_name"] for r in old_rows] == ["pkg.a", "pkg.b", None]

    new_earnings = _object("earnings/earnings_202611_5173350473622005701-1.zip", EARNINGS_FILES)
    new_rows = object_rows(
        new_earnings,
        _csv(
            ["Description", "Transaction Date", "Package ID", "Amount (Merchant Currency)"],
            [
                ["GPA.3", "Nov 3, 2026", "pkg.a", "1.00"],
                ["GPA.4", "Nov 4, 2026", "pkg.b", "2.00"],
                ["Fee", "Nov 5, 2026", "", "-0.10"],
            ],
        ),
    )
    assert [r["package_name"] for r in new_rows] == ["pkg.a", "pkg.b", None]

    sales = _object("sales/salesreport_202611.zip", SALES_FILES)
    sales_rows = object_rows(
        sales,
        _csv(
            ["Order Number", "Order Charged Date", "Package ID", "Charged Amount"],
            [["GPA.5", "2026-11-03", "pkg.b", "3.00"], ["GPA.6", "2026-11-04", "pkg.a", "4.00"]],
        ),
    )
    assert [r["package_name"] for r in sales_rows] == ["pkg.b", "pkg.a"]

    old_sales = _object("sales/salesreport_202610.zip", SALES_FILES)
    old_sales_rows = object_rows(
        old_sales,
        _csv(["Order Number", "Product ID", "Charged Amount"], [["GPA.7", "pkg.a", "1.00"]]),
    )
    assert [r["package_name"] for r in old_sales_rows] == ["pkg.a"]

    subs = _object(
        "financial-stats/subscriptions/subscriptions_pkg.a_prod_x_202611_country.csv", SUBSCRIPTION_STATS
    )
    [sub] = object_rows(
        subs,
        _csv(
            ["Date", "Package Name", "Product ID", "Country", "New Subscriptions"],
            [["2026-11-17", "pkg.a", "prod_x", "AR", "4"]],
        ),
    )
    assert sub["package_name"] == "pkg.a"
    assert sub["source_date"] == date(2026, 11, 17)
    assert sub["report_month"] == "2026-11"


def test_a_per_app_file_keeps_the_package_of_its_name() -> None:
    obj = _object("stats/installs/installs_pkg.a_202611_overview.csv", STATS_INSTALLS)
    [row] = object_rows(
        obj, _csv(["Date", "Package Name", "Daily Device Installs"], [["2026-11-02", "pkg.z", "3"]])
    )
    assert row["package_name"] == "pkg.a"


def test_a_subscriptions_file_with_the_package_name_header_spelling_keeps_its_app(tmp_path: Path) -> None:
    """P14 review r1: older subscriptions files write 'Package name' (the catalog documents both spellings);
    the line keeps its app, and the raw view names it as store_item_ref, so project scope shows it."""
    subs = _object(
        "financial-stats/subscriptions/subscriptions_pkg.a_prod_x_202610_country.csv", SUBSCRIPTION_STATS
    )
    [sub] = object_rows(
        subs,
        _csv(
            ["Date", "Package name", "Product ID", "New Subscriptions"],
            [["2026-10-17", "pkg.a", "p", "4"]],
        ),
    )
    assert sub["package_name"] == "pkg.a"

    # an older pull without the package_name column value: the raw view reads the 'Package name' key
    writer = LakeWriter(tmp_path / "lake")
    meta = PullMeta("google_play", "subscriptions_financial", "5173350473622005701", date(2026, 10, 1),
                    date(2026, 10, 31), source_revision=f"{subs.name}@{1:020d}")  # fmt: skip
    row = dict(sub) | {"package_name": None}
    writer.write_pull(meta, BUCKET_SCHEMA, [pa.RecordBatch.from_pylist([row], schema=BUCKET_SCHEMA)])
    conn = duckdb.connect()
    attach_lake(conn, tmp_path / "lake")
    assert conn.execute("SELECT store_item_ref FROM raw.google_play__subscriptions_financial").fetchall() == [
        ("pkg.a",)
    ]
