# SPDX-License-Identifier: AGPL-3.0-only

"""The Play Console report bucket (``gs://pubsite_prod_rev_<id>``): report families, file decoding, raw rows.

Google writes monthly CSV files into the developer's bucket and rewrites the current and the previous
month's files every day; every rewrite gets a new GCS ``generation``. MIA lists the bucket and downloads an
object again only when its generation changed and its MD5 differs from the one already read (V-08). Each
download is one pull of the family's stream: ``source_revision`` = ``<object name>@<generation, 20 digits>``,
so the revisions of one object order as text and even a file without data lines names the object it
replaces (``replace_scope`` by account x object). A family whose parsing changed what a pull holds carries
a parse revision: its pulls' revisions end in ``#p<n>`` and the cursor reads an object held only at an older
parse revision once more (P15.21).

The statistics and reviews files are UTF-16 text; the sales and earnings files are ZIP archives with one
UTF-8 CSV inside. The column count is not trusted: a line is stored as Google wrote it, its cells keyed by
the header names (``fields_json``), so a column Google adds or moves needs no code change. The columns the
models read are checked on the way in (days, integer counts, star ratings, epoch milliseconds).
"""

import codecs
import csv
import io
import json
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

BUCKET_TZ: Final = "UTC"
"""Days of the bucket files are taken as UTC days; the live check confirms it (P4.14)."""
GENERATION_DIGITS: Final = 20
_REVISION: Final = re.compile(r"\A(?P<name>.+)@(?P<generation>\d+)(?:#p(?P<parse>\d+))?\Z")
_MONTH: Final = re.compile(r"(?<!\d)(\d{4})(\d{2})(?!\d)")
_DAY: Final = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")
_INTEGER: Final = re.compile(r"\A-?\d+\Z")
_ZIP_MAGIC: Final = b"PK\x03\x04"


def schema_of(columns: Sequence[tuple[str, pa.DataType, bool]]) -> pa.Schema:
    """An Arrow schema of ``(name, type, nullable)`` columns."""
    return pa.schema([pa.field(name, kind, nullable=nullable) for name, kind, nullable in columns])


@dataclass(frozen=True, slots=True)
class BucketFamily:
    """One report family of the bucket: its lake stream, object prefix and file name pattern.

    ``pattern`` names the groups ``package`` (when the file is per app), ``month`` (``YYYYMM``) and
    ``dimension`` (the breakdown of a statistics file) where the name carries them.
    """

    stream: str
    prefix: str
    pattern: re.Pattern[str]
    daily: bool
    """The lines carry a day column (statistics files); else source_date is the month's first day."""
    integers: tuple[str, ...] = ()
    """Columns whose non-empty cells must be integers (the models cast them)."""
    date_column: str = "Date"
    """The ``YYYY-MM-DD`` day column of a daily family."""
    cumulative: bool = False
    """One file per app with every line so far and no month in its name (cancellation surveys): the report
    month is each line's own month, the pull's window the file's first to last day (P4.14 live check)."""
    package_fields: tuple[str, ...] = ()
    """Line columns naming the app of an account-wide file whose name carries no package, first non-empty
    wins (P14.01). Google renamed the header in 2025-11 ('Product ID'/'Product id' -> 'Package ID'); a line
    with none of them (a fee line) keeps no package and reaches portfolio scope only."""
    parse_revision: int = 1
    """The parse revision of the family's raw rows (P15.21). A pull written at a lower revision (a
    ``source_revision`` without ``#p`` is revision 1) does not hold the object for the cursor, so each such
    object is downloaded once more and its new pull supersedes the old one; the old pull stays (U-04)."""


def _stats(kind: str) -> re.Pattern[str]:
    return re.compile(rf"\A{kind}_(?P<package>.+)_(?P<month>\d{{6}})_(?P<dimension>[a-z_]+)\.csv\Z")


STATS_INSTALLS: Final = BucketFamily(
    "stats_installs",
    "stats/installs/",
    _stats("installs"),
    daily=True,
    integers=(
        "Daily Device Installs", "Daily Device Uninstalls", "Daily Device Upgrades", "Total User Installs",
        "Daily User Installs", "Daily User Uninstalls", "Active Device Installs", "Install events",
        "Update events", "Uninstall events",
    ),
)  # fmt: skip
STATS_RATINGS: Final = BucketFamily("stats_ratings", "stats/ratings/", _stats("ratings"), daily=True)
STATS_CRASHES: Final = BucketFamily(
    "stats_crashes", "stats/crashes/", _stats("crashes"), daily=True, integers=("Daily Crashes", "Daily ANRs")
)
STATS_STORE_PERFORMANCE: Final = BucketFamily(
    "stats_store_performance", "stats/store_performance/", _stats("store_performance"), daily=True
)
REVIEW_FILES: Final = BucketFamily(
    "bucket_reviews",
    "reviews/",
    re.compile(r"\Areviews_(?P<package>.+)_(?P<month>\d{6})\.csv\Z"),
    daily=False,
    integers=(
        "Star Rating", "Review Submit Millis Since Epoch", "Review Last Update Millis Since Epoch",
        "Developer Reply Millis Since Epoch", "App Version Code",
    ),
)  # fmt: skip
SALES_FILES: Final = BucketFamily(
    "sales_reports",
    "sales/",
    re.compile(r"\Asalesreport_(?P<month>\d{6})\.(?:zip|csv)\Z"),
    daily=False,
    package_fields=("Package ID", "Product ID"),
    parse_revision=2,  # P14.01 reads each line's package (P15.21)
)
EARNINGS_FILES: Final = BucketFamily(
    "earnings_reports",
    "earnings/",
    re.compile(r"\Aearnings_(?P<month>\d{6})_.*\.(?:zip|csv)\Z"),
    daily=False,
    package_fields=("Package ID", "Product id"),
    parse_revision=2,  # P14.01 reads each line's package (P15.21)
)
SUBSCRIPTION_STATS: Final = BucketFamily(
    "subscriptions_financial",
    "financial-stats/subscriptions/",
    re.compile(r"\Asubscriptions_.*\.csv\Z"),
    daily=True,
    package_fields=("Package Name",),
    parse_revision=2,  # P14.01 reads each line's package (P15.21)
)
"""``subscriptions_<package>_<product>_<YYYYMM>_country.csv``: product ids may hold '_', so the name is not
split; each line names its day ('Date') and app ('Package Name', 'Package name' in older files), the report
month is the file's (P14.01)."""
SUBSCRIPTION_CANCELLATIONS: Final = BucketFamily(
    "subscription_cancellations",
    "subscriptions/cancellations/",
    re.compile(r"\Afreeform_(?P<package>.+)\.csv\Z"),
    daily=True,
    date_column="Cancellation Date",
    cumulative=True,
)
"""``freeform_<package>.csv``: the cancellation survey answers of one app, every line so far (the live check
found no month in the name; P4.14)."""
BUCKET_FAMILIES: Final = (
    STATS_INSTALLS,
    STATS_RATINGS,
    STATS_CRASHES,
    STATS_STORE_PERFORMANCE,
    REVIEW_FILES,
    SALES_FILES,
    EARNINGS_FILES,
    SUBSCRIPTION_STATS,
    SUBSCRIPTION_CANCELLATIONS,
)
"""Every family MIA reads from the bucket, in pull order."""

BUCKET_SCHEMA: Final[pa.Schema] = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("object_name", pa.string(), False),
        ("report_month", pa.string(), False),
        ("package_name", pa.string(), True),
        ("dimension", pa.string(), True),
        ("line_number", pa.int64(), False),
        ("fields_json", pa.string(), False),
    ]
)
"""The raw pull of every bucket family: one row per data line of one object generation."""


@dataclass(frozen=True, slots=True)
class BucketObject:
    """One listed object of the bucket."""

    name: str
    generation: str
    md5: str | None
    family: BucketFamily
    package: str | None
    month: date | None
    """The file's month; ``None`` for a cumulative file (its lines name their own days)."""
    dimension: str | None

    @property
    def revision(self) -> str:
        """``<object name>@<generation>``, ``#p<n>`` added for a family's parse revision above 1: one object's
        revisions order as text (V-02), and a re-read of the same generation sorts after the older pull."""
        text = f"{self.name}@{self.generation.zfill(GENERATION_DIGITS)}"
        parse = self.family.parse_revision
        return text if parse <= 1 else f"{text}#p{parse}"


def split_revision(revision: str | None) -> tuple[str, str, int] | None:
    """``(object name, generation, parse revision)`` of a bucket pull's ``source_revision``; ``None`` when
    it is not one. A revision without ``#p`` is parse revision 1 (P15.21)."""
    match = _REVISION.match(revision or "")
    if match is None:
        return None
    return match["name"], match["generation"], int(match["parse"] or 1)


def classify(name: str, generation: str, md5: str | None, family: BucketFamily) -> BucketObject | None:
    """The object as a report file of ``family``, or ``None`` for a name MIA does not read."""
    if not name.startswith(family.prefix) or name.endswith("/"):
        return None
    base = name[len(family.prefix) :]
    if "/" in base:
        return None
    match = family.pattern.match(base)
    if match is None:
        return None
    groups = match.groupdict()
    month_text = groups.get("month")
    if not generation.isdigit():
        raise BadResponse(f"object {name}: generation is not a number")
    if family.cumulative:
        return BucketObject(
            name, generation, md5, family, groups.get("package"), None, groups.get("dimension")
        )
    if month_text is None:
        found = _MONTH.findall(base)
        if not found:
            return None
        year, mon = found[-1]
    else:
        year, mon = month_text[:4], month_text[4:]
    try:
        month = date(int(year), int(mon), 1)
    except ValueError:
        return None
    return BucketObject(name, generation, md5, family, groups.get("package"), month, groups.get("dimension"))


def revision_package(stream: str, revision: str | None) -> str | None:
    """The app of a bucket pull from its revision ``<object name>@<generation>[#p<n>]`` (P14.03): the package
    of a per-app family's file name; ``None`` for an account-wide file, another stream or no revision."""
    parts = split_revision(revision)
    if parts is None:
        return None
    name, generation, _ = parts
    for family in BUCKET_FAMILIES:
        if family.stream == stream:
            obj = classify(name, generation, None, family)
            return None if obj is None else obj.package
    return None


def decode_report(body: object, where: str) -> str:
    """The text of a report file: a ZIP with one CSV inside, UTF-16 (with or without a BOM) or UTF-8."""
    if not isinstance(body, bytes | bytearray):
        raise BadResponse(f"{where}: the report is not a file")
    data = bytes(body)
    if data[:4] == _ZIP_MAGIC:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = [m for m in archive.namelist() if m.lower().endswith(".csv")]
                if len(members) != 1:
                    raise BadResponse(f"{where}: the archive does not hold exactly one CSV file")
                data = archive.read(members[0])
        except zipfile.BadZipFile:
            raise BadResponse(f"{where}: the report is not a readable ZIP archive") from None
    try:
        if data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
            return data.decode("utf-16")
        if len(data) >= 2 and b"\x00" in data[:64]:
            return data.decode("utf-16-le" if data[1:2] == b"\x00" else "utf-16-be")
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise BadResponse(f"{where}: the report is neither UTF-16 nor UTF-8 text") from None


def parse_csv(text: str, where: str) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """Header and data lines; a line with more cells than the header is refused, a shorter one padded."""
    rows = list(csv.reader(io.StringIO(text.replace("\r\n", "\n"))))
    if not rows or not any(cell.strip() for cell in rows[0]):
        raise BadResponse(f"{where}: the report has no header line")
    header = tuple(cell.strip() for cell in rows[0])
    while header and header[-1] == "":
        header = header[:-1]
    if not header or any(not h for h in header) or len(set(header)) != len(header):
        raise BadResponse(f"{where}: the report header is malformed")
    lines: list[tuple[str, ...]] = []
    for number, cells in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in cells):
            continue
        cells = list(cells)
        while len(cells) > len(header) and cells[-1] == "":
            cells.pop()
        if len(cells) > len(header):
            raise BadResponse(f"{where}: line {number} has more cells than the header")
        lines.append(tuple(c.strip() for c in cells) + ("",) * (len(header) - len(cells)))
    return header, lines


def _check_line(family: BucketFamily, fields: Mapping[str, str], where: str) -> date | None:
    for column in family.integers:
        value = fields.get(column, "")
        if value and not _INTEGER.match(value):
            raise BadResponse(f"{where}: {column} {value[:20]!r} is not an integer")
    if family is REVIEW_FILES:
        rating = fields.get("Star Rating", "")
        if rating and not 1 <= int(rating) <= 5:
            raise BadResponse(f"{where}: Star Rating {rating!r} is not 1 to 5")
    if not family.daily:
        return None
    column = family.date_column
    text = fields.get(column, "")
    if not _DAY.match(text):
        raise BadResponse(f"{where}: {column} {text[:20]!r} is not a YYYY-MM-DD day")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise BadResponse(f"{where}: {column} {text!r} is not a calendar day") from None


def _line_package(family: BucketFamily, fields: Mapping[str, str]) -> str | None:
    """The app an account-wide line names in its own cells, or ``None`` (P14.01). Header names match
    without regard to case: older subscriptions files write 'Package name' (review r1)."""
    folded = {k.strip().casefold(): v for k, v in fields.items() if isinstance(k, str)}
    return next((v for c in family.package_fields if (v := (folded.get(c.casefold()) or "").strip())), None)


def object_rows(obj: BucketObject, text: str) -> list[dict[str, Any]]:
    """The raw rows of one object generation in ``BUCKET_SCHEMA``."""
    where = f"{obj.name}#{obj.generation}"
    header, lines = parse_csv(text, where)
    if obj.family.daily and obj.family.date_column not in header:
        raise BadResponse(f"{where}: the report has no {obj.family.date_column} column")
    out = []
    for offset, cells in enumerate(lines):
        fields = dict(zip(header, cells, strict=True))
        day = _check_line(obj.family, fields, f"{where} line {offset + 2}")
        source_date = day or obj.month
        if source_date is None:  # a cumulative family is daily: every line names its day
            raise BadResponse(f"{where} line {offset + 2}: no day")
        out.append(
            {
                "source_date": source_date,
                "source_tz": BUCKET_TZ,
                "object_name": obj.name,
                "report_month": (obj.month or source_date).strftime("%Y-%m"),
                "package_name": obj.package or _line_package(obj.family, fields),
                "dimension": obj.dimension,
                "line_number": offset + 2,
                "fields_json": json.dumps(fields, ensure_ascii=False, separators=(",", ":")),
            }
        )
    return out


def to_bucket_batch(rows: Sequence[Mapping[str, Any]]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=BUCKET_SCHEMA)
