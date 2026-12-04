# SPDX-License-Identifier: AGPL-3.0-only

"""Sales & Trends and Finance report files: the report kinds MIA reads and the gzip TSV parser.

A report file is identified by (vendor number, report type, sub type, frequency, date, version) and Apple
never changes a published file, so a file is stored as Apple wrote it: one raw row per data line, the line
number in the file and the line's cells as a JSON object keyed by Apple's column headers (``fields_json``).
A column Apple adds later is kept without a code change; the models read the columns they know by name.
The SALES file is checked on the way in (numbers, dates, currencies), so a model never meets a cell it
cannot cast.
"""

import gzip
import io
import json
import re
import zipfile
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

REPORT_TZ: Final = "America/Los_Angeles"
"""Sales & Trends days are Pacific Time days (daily reports are published ~08:00 PT the next day)."""
_GZIP_MAGIC: Final = b"\x1f\x8b"
_ZIP_MAGIC: Final = (b"PK\x03\x04", b"PK\x05\x06")
"""A ZIP archive's first local file header, or the end record of an empty archive."""
_SCALE: Final = Decimal("0.000000001")
_US_DAY: Final = re.compile(r"\A\d{2}/\d{2}/\d{4}\Z")
_CURRENCY: Final = re.compile(r"\A[A-Z]{3}\Z")
_COUNTRY: Final = re.compile(r"\A[A-Z]{2}\Z")


@dataclass(frozen=True, slots=True)
class ReportKind:
    """One report MIA pulls: its lake stream and the filter values of the request."""

    stream: str
    endpoint: str
    report_type: str
    sub_type: str
    frequency: str
    version: str | None
    region_code: str | None = None


SALES_SUMMARY: Final = ReportKind("sales_summary_daily", "salesReports", "SALES", "SUMMARY", "DAILY", "1_1")
SUBSCRIPTION_SUMMARY: Final = ReportKind(
    "subscription_summary_daily", "salesReports", "SUBSCRIPTION", "SUMMARY", "DAILY", "1_3"
)
SUBSCRIPTION_EVENT: Final = ReportKind(
    "subscription_event_daily", "salesReports", "SUBSCRIPTION_EVENT", "SUMMARY", "DAILY", "1_3"
)
SUBSCRIBER_DETAILED: Final = ReportKind(
    "subscriber_detailed_daily", "salesReports", "SUBSCRIBER", "DETAILED", "DAILY", "1_3"
)
SALES_REPORTS: Final = (SALES_SUMMARY, SUBSCRIPTION_SUMMARY, SUBSCRIPTION_EVENT, SUBSCRIBER_DETAILED)
"""The daily Sales & Trends reports, in pull order."""
FINANCE: Final = ReportKind("finance_monthly", "financeReports", "FINANCIAL", "", "MONTHLY", None, "ZZ")
"""The monthly financial report of all regions in one file (region code ZZ), per Apple fiscal month."""
REPORT_KINDS: Final = (*SALES_REPORTS, FINANCE)

SALES_COLUMNS: Final = (
    "Provider",
    "Provider Country",
    "SKU",
    "Developer",
    "Title",
    "Version",
    "Product Type Identifier",
    "Units",
    "Developer Proceeds",
    "Begin Date",
    "End Date",
    "Customer Currency",
    "Country Code",
    "Currency of Proceeds",
    "Apple Identifier",
    "Customer Price",
    "Promo Code",
    "Parent Identifier",
    "Subscription",
    "Period",
    "Category",
    "CMB",
    "Device",
    "Supported Platforms",
    "Proceeds Reason",
    "Preserved Pricing",
    "Client",
    "Order Type",
)
"""The SALES/SUMMARY 1_1 columns (Apple's "Sales report" field list)."""
_SALES_REQUIRED: Final = (
    "SKU",
    "Product Type Identifier",
    "Units",
    "Developer Proceeds",
    "Begin Date",
    "End Date",
    "Customer Currency",
    "Country Code",
    "Currency of Proceeds",
    "Apple Identifier",
    "Customer Price",
)


def schema_of(columns: Sequence[tuple[str, pa.DataType, bool]]) -> pa.Schema:
    """An Arrow schema of ``(name, type, nullable)`` columns."""
    return pa.schema([pa.field(name, kind, nullable=nullable) for name, kind, nullable in columns])


REPORT_SCHEMA: Final[pa.Schema] = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("report_type", pa.string(), False),
        ("report_sub_type", pa.string(), False),
        ("frequency", pa.string(), False),
        ("report_version", pa.string(), True),
        ("region_code", pa.string(), True),
        ("fiscal_period", pa.string(), True),
        ("line_number", pa.int64(), False),
        ("fields_json", pa.string(), False),
    ]
)
"""The raw pull of every report stream: one row per data line of one file (the lake adds provenance)."""


def _zip_member(data: bytes, where: str) -> bytes:
    """The one file of a ZIP-wrapped report (P11.72: Apple sent SUBSCRIPTION_EVENT 2026-06-09 this way)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            files = [info for info in archive.infolist() if not info.is_dir()]
            if len(files) != 1:
                raise BadResponse(f"{where}: the report archive holds {len(files)} files, not one")
            return archive.read(files[0])
    except (zipfile.BadZipFile, zlib.error, OSError, EOFError, RuntimeError, NotImplementedError):
        raise BadResponse(f"{where}: the report is not a readable ZIP archive") from None


def decode_body(body: object, where: str) -> str:
    """The text of a report answer: gzip (as Apple sends it), a ZIP archive holding one gzip or text file
    (as Apple sent one day on the pilot, P11.72) or already plain TSV (a recorded fixture)."""
    if not isinstance(body, bytes | bytearray):
        raise BadResponse(f"{where}: the report is not a file")
    data = bytes(body)
    if data[:4] in _ZIP_MAGIC:
        data = _zip_member(data, where)
    if data[:2] == _GZIP_MAGIC:
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            raise BadResponse(f"{where}: the report is not a readable gzip file") from None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise BadResponse(f"{where}: the report is not UTF-8 text") from None


def parse_tsv(text: str, where: str) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """Header and data lines of a report; the first blank line or ``Total_*`` line ends the data.

    Finance files close with a summary block (``Total_Rows``, ``Total_Amount``…) after a blank line; it
    holds Apple's own totals of the lines above and is not stored as data lines.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines or not lines[0].strip():
        raise BadResponse(f"{where}: the report has no header line")
    header = tuple(cell.strip() for cell in lines[0].split("\t"))
    while header and header[-1] == "":
        header = header[:-1]
    if not header or any(not h for h in header) or len(set(header)) != len(header):
        raise BadResponse(f"{where}: the report header is malformed")
    rows: list[tuple[str, ...]] = []
    for number, line in enumerate(lines[1:], start=2):
        if not line.strip() or line.startswith("Total_"):
            break
        cells = line.split("\t")
        while len(cells) > len(header) and cells[-1] == "":
            cells.pop()
        if len(cells) > len(header):
            raise BadResponse(f"{where}: line {number} has more cells than the header")
        rows.append(tuple(c.strip() for c in cells) + ("",) * (len(header) - len(cells)))
    return header, rows


def _decimal(text: str, column: str, where: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise BadResponse(f"{where}: {column} {text[:20]!r} is not a number") from None
    if not value.is_finite() or value.quantize(_SCALE) != value:
        raise BadResponse(f"{where}: {column} {text[:20]!r} is not an exact amount")
    return value


def _us_day(text: str, column: str, where: str) -> date:
    try:
        if not _US_DAY.match(text):
            raise ValueError(text)
        return datetime.strptime(text, "%m/%d/%Y").date()  # noqa: DTZ007 - a calendar day, no time
    except ValueError:
        raise BadResponse(f"{where}: {column} {text[:20]!r} is not a MM/DD/YYYY day") from None


def check_sales_line(row: Mapping[str, str], where: str) -> None:
    """A SALES line the ``core.store_sales`` model can cast: integer units, exact amounts, codes, days."""
    try:
        int(row["Units"])
    except ValueError:
        raise BadResponse(f"{where}: Units {row['Units'][:20]!r} is not an integer") from None
    proceeds = _decimal(row["Developer Proceeds"], "Developer Proceeds", where)
    price = _decimal(row["Customer Price"], "Customer Price", where)
    for column, amount in (("Customer Currency", price), ("Currency of Proceeds", proceeds)):
        code = row[column]
        # Apple leaves Currency of Proceeds blank (" ") on 0.00 free-download lines (P4.25).
        if code == "" and amount == 0:
            continue
        if not _CURRENCY.match(code):
            raise BadResponse(f"{where}: {column} {code[:10]!r} is not an ISO 4217 code")
    if not _COUNTRY.match(row["Country Code"]):
        raise BadResponse(f"{where}: Country Code {row['Country Code'][:10]!r} is not an ISO 3166 code")
    if _us_day(row["Begin Date"], "Begin Date", where) > _us_day(row["End Date"], "End Date", where):
        raise BadResponse(f"{where}: Begin Date is after End Date")
    if not row["SKU"] or not row["Apple Identifier"]:
        raise BadResponse(f"{where}: SKU or Apple Identifier is empty")


def report_rows(
    kind: ReportKind, text: str, source_date: date, where: str, fiscal_period: str | None = None
) -> list[dict[str, Any]]:
    """The raw rows of one report file in ``REPORT_SCHEMA``."""
    header, lines = parse_tsv(text, where)
    if kind is SALES_SUMMARY:
        missing = [c for c in _SALES_REQUIRED if c not in header]
        if missing:
            raise BadResponse(f"{where}: the SALES report lacks the columns {', '.join(missing)}")
    out = []
    for offset, cells in enumerate(lines):
        fields = dict(zip(header, cells, strict=True))
        if kind is SALES_SUMMARY:
            check_sales_line(fields, f"{where} line {offset + 2}")
        out.append(
            {
                "source_date": source_date,
                "source_tz": REPORT_TZ,
                "report_type": kind.report_type,
                "report_sub_type": kind.sub_type,
                "frequency": kind.frequency,
                "report_version": kind.version,
                "region_code": kind.region_code,
                "fiscal_period": fiscal_period,
                "line_number": offset + 2,
                "fields_json": json.dumps(fields, ensure_ascii=False, separators=(",", ":")),
            }
        )
    return out


def to_batch(rows: Sequence[Mapping[str, Any]]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=REPORT_SCHEMA)
