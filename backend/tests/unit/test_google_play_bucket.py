# SPDX-License-Identifier: AGPL-3.0-only

"""Account-wide Play bucket reports keep each line's app and day (P14.01), also in months pulled before
P14.01 (P15.21)."""

import csv
import io
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa

from mia.connectors.base import make_client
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
    revision_package,
    to_bucket_batch,
)
from mia.connectors.google_play.connector import GooglePlayConnector
from mia.connectors.google_play.fake import (
    DOCS_ACCOUNT,
    FakeDeveloper,
    FakeGooglePlayApi,
    docs_credential,
    docs_key,
    zipped,
)
from mia.lake import LakeWriter, PullMeta
from mia.warehouse.raw import attach_lake

NOW = datetime(2026, 2, 10, 18, 0, tzinfo=UTC)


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


async def test_finance_objects_parsed_before_line_packages_are_read_once_again(tmp_path: Path) -> None:
    """P15.21: a closed month's sales or earnings object downloaded before P14.01 was written with
    package_name NULL on every line, and its generation never changes again. The finance families carry a
    parse revision (``#p2`` in the pull's source_revision): the cursor ignores the older pulls, so the next
    run downloads each such object once, the new pull becomes current, and a later run downloads nothing."""
    key = docs_key()
    dev = FakeDeveloper()
    sales_name = "sales/salesreport_202601.zip"
    earnings_name = "earnings/earnings_202601_5173350473622005701-1.zip"
    sales_text = _csv(
        ["Order Number", "Order Charged Date", "Product ID", "Charged Amount"],
        [["GPA.1", "2026-01-03", "pkg.a", "1.00"], ["GPA.2", "2026-01-04", "pkg.b", "2.00"]],
    )
    earnings_text = _csv(
        ["Description", "Transaction Date", "Product id", "Amount (Merchant Currency)"],
        [["GPA.3", "Jan 3, 2026", "pkg.a", "1.00"], ["Fee", "Jan 5, 2026", "", "-0.10"]],
    )
    sales_obj = dev.put(sales_name, zipped("salesreport_202601.csv", sales_text))
    earnings_obj = dev.put(earnings_name, zipped("earnings_202601.csv", earnings_text))
    api = FakeGooglePlayApi(developer=dev, public_key=key.public_key())
    connector = GooglePlayConnector(docs_credential(key), transport=api, now=lambda: NOW)
    writer = LakeWriter(tmp_path / "lake", clock=_Clock())

    # the lake as a pull before P14.01 left it: same generation, package_name NULL on every line
    for name, generation, family, text in (
        (sales_name, sales_obj.generation, SALES_FILES, sales_text),
        (earnings_name, earnings_obj.generation, EARNINGS_FILES, earnings_text),
    ):
        obj = classify(name, str(generation), None, family)
        assert obj is not None
        rows = [r | {"package_name": None} for r in object_rows(obj, text)]
        meta = PullMeta("google_play", family.stream, DOCS_ACCOUNT, date(2026, 1, 1), date(2026, 1, 31),
                        source_revision=f"{name}@{generation:020d}")  # fmt: skip
        writer.write_pull(meta, BUCKET_SCHEMA, [to_bucket_batch(rows)])

    families = (SALES_FILES, EARNINGS_FILES)

    def cursor() -> dict[str, tuple[str, str | None]]:
        return {k: v for f in families for k, v in connector.bucket_cursor(writer, f).items()}

    client = make_client(connector.egress_domains, api)
    first = await connector.pull_bucket_to_lake(client, writer, families, seen=cursor())
    assert set(first.downloaded) == {sales_name, earnings_name}
    assert {r.source_revision for r in first.records} == {
        f"{sales_name}@{sales_obj.generation:020d}#p2",
        f"{earnings_name}@{earnings_obj.generation:020d}#p2",
    }
    # an account-wide file names no app in its revision, with or without the parse revision suffix
    assert revision_package("sales_reports", f"{sales_name}@{sales_obj.generation:020d}#p2") is None

    conn = duckdb.connect()
    attach_lake(conn, tmp_path / "lake")
    sales = conn.execute(
        "SELECT package_name, source_revision FROM raw.google_play__sales_reports__current"
        " ORDER BY line_number"
    ).fetchall()
    revision = f"{sales_name}@{sales_obj.generation:020d}#p2"
    assert sales == [("pkg.a", revision), ("pkg.b", revision)]
    earnings = conn.execute(
        "SELECT package_name FROM raw.google_play__earnings_reports__current ORDER BY line_number"
    ).fetchall()
    assert earnings == [("pkg.a",), (None,)]  # the fee line names no app
    # the old pulls stay as the audit trail (U-04)
    assert conn.execute("SELECT count(*) FROM raw.google_play__sales_reports").fetchone() == (4,)

    again = await connector.pull_bucket_to_lake(client, writer, families, seen=cursor())
    assert (again.records, again.downloaded) == ([], ())


class _Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now
