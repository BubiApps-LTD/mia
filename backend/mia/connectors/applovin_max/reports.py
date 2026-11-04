# SPDX-License-Identifier: AGPL-3.0-only

"""C-13 AppLovin MAX reports (docs/connectors/applovin-max.md): Revenue Reporting and User-Level Ad Revenue.

- **Revenue Reporting** (``GET https://r.applovin.com/maxReport``, ``format=json``): one row per requested
  column combination, answered as ``{"code": 200, "results": [...], "count": n}``, paged with ``limit`` and
  ``offset``. Days are UTC; revenue is in USD. ``revenue_daily`` asks the day, app, platform, country, ad
  format, network and MAX ad unit with impressions, ``estimated_revenue`` and ``ecpm`` (AppLovin's own value,
  kept as reported, ``vendor_computed``; MIA computes nothing, U-01).
- **User-Level Ad Revenue** (``GET https://r.applovin.com/max/userAdRevenueReport``): per app and UTC day, a
  JSON answer whose ``ad_revenue_report_url`` is a presigned CSV link on AppLovin's report bucket
  (``REPORT_BUCKET`` on Google Cloud Storage for a real account, P5.10; the docs name the S3 host). With
  ``aggregated=true`` (the default) the CSV has one row per user and ad unit: Ad Unit ID, Waterfall,
  Placement, IDFA, IDFV, User ID, Revenue (USD), Impressions; columns are matched by name and ``Waterfall`` is
  not kept. A day is ready at 08:00 UTC the next day; both APIs serve only the last 45 days (V-06).
"""

import csv
import io
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import urlsplit

import pyarrow as pa

from mia.connectors.base import BadResponse

Row = dict[str, Any]

SOURCE_TZ: Final = "UTC"
CURRENCY: Final = "USD"
_NANO: Final = Decimal("0.000000001")
_DECIMAL: Final = pa.decimal128(38, 9)

REVENUE_COLUMNS: Final = (
    "day",
    "application",
    "package_name",
    "platform",
    "country",
    "ad_format",
    "network",
    "max_ad_unit_id",
    "max_ad_unit",
    "impressions",
    "estimated_revenue",
    "ecpm",
)
"""The ``columns`` of the ``revenue_daily`` request; ``hour`` is not asked (only 30 days are served)."""
REVENUE_SORT: Final = ("day", "package_name", "platform", "max_ad_unit_id", "network", "country", "ad_format")
"""A total order of the dimension columns, so ``limit``/``offset`` pages never repeat or skip a row."""
REPORT_BUCKET: Final = "applovin-externalreports"
"""AppLovin's bucket of the User-Level CSV files; a link anywhere else is refused before it is followed."""
REPORT_HOSTS: Final = {
    f"{REPORT_BUCKET}.s3.amazonaws.com": "/",
    "storage.googleapis.com": f"/{REPORT_BUCKET}/",
}
"""Host → path prefix of a User-Level CSV link: the S3 virtual-host form the docs name and the Google Cloud
Storage path form a real account answers (P5.10)."""
APP_COLUMNS: Final = ("day", "package_name", "platform")
"""The apps with revenue on a day: whose User-Level reports the ``user_revenue_daily`` pull reads."""

_REVENUE_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("application", pa.string(), nullable=True),
    pa.field("package_name", pa.string(), nullable=True),
    pa.field("platform", pa.string(), nullable=True),
    pa.field("country", pa.string(), nullable=True),
    pa.field("ad_format", pa.string(), nullable=True),
    pa.field("network", pa.string(), nullable=True),
    pa.field("ad_unit_id", pa.string(), nullable=True),
    pa.field("ad_unit_name", pa.string(), nullable=True),
    pa.field("impressions", pa.int64(), nullable=True),
    pa.field("estimated_revenue", _DECIMAL, nullable=True),
    pa.field("ecpm", _DECIMAL, nullable=True),
    pa.field("currency", pa.string(), nullable=False),
]
REVENUE_SCHEMA: Final[pa.Schema] = pa.schema(_REVENUE_FIELDS)
"""The raw row of ``revenue_daily`` (one row per Revenue Reporting row)."""

_USER_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("package_name", pa.string(), nullable=False),
    pa.field("platform", pa.string(), nullable=False),
    pa.field("ad_unit_id", pa.string(), nullable=True),
    pa.field("placement", pa.string(), nullable=True),
    pa.field("idfa", pa.string(), nullable=True),
    pa.field("idfv", pa.string(), nullable=True),
    pa.field("user_id", pa.string(), nullable=True),
    pa.field("impressions", pa.int64(), nullable=True),
    pa.field("revenue", _DECIMAL, nullable=True),
    pa.field("currency", pa.string(), nullable=False),
]
USER_SCHEMA: Final[pa.Schema] = pa.schema(_USER_FIELDS)
"""The raw row of ``user_revenue_daily`` (one row per user and ad unit of an app's aggregated CSV)."""


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _amount(value: object, where: str, name: str) -> Decimal | None:
    text = _text(value)
    if text is None:
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise BadResponse(f"{where}: {name} is not a number") from None
    if not amount.is_finite():
        raise BadResponse(f"{where}: {name} is not a number")
    return amount.quantize(_NANO)


def _count(value: object, where: str, name: str) -> int | None:
    text = _text(value)
    if text is None:
        return None
    if isinstance(value, bool):
        raise BadResponse(f"{where}: {name} is not an integer")
    try:
        return int(text)
    except ValueError:
        raise BadResponse(f"{where}: {name} is not an integer") from None


def _day(value: object, where: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise BadResponse(f"{where}: day {value!r} is not a YYYY-MM-DD day") from None


@dataclass(frozen=True, slots=True)
class RevenuePage:
    rows: list[Mapping[str, Any]]


def revenue_page(body: object) -> RevenuePage:
    """The ``results`` of one Revenue Reporting answer; a numeric ``code`` other than 200 is ``BadResponse``.

    A recorded fixture redacts the ``code`` key (the recorder treats it as an OAuth code)."""
    where = "MAX maxReport"
    decoded: object = body
    if isinstance(body, bytes | bytearray | str):
        try:
            decoded = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            raise BadResponse(f"{where}: the answer is not JSON") from None
    if not isinstance(decoded, Mapping):
        raise BadResponse(f"{where}: the answer is not a JSON object")
    code = decoded.get("code")
    numeric = (isinstance(code, int) and not isinstance(code, bool)) or str(code).isdigit()
    if numeric and str(code) != "200":
        raise BadResponse(f"{where}: answered code {code!r}")
    results = decoded.get("results")
    if not isinstance(results, list) or not all(isinstance(r, Mapping) for r in results):
        raise BadResponse(f"{where}: results is not a list of objects")
    return RevenuePage(list(results))


def revenue_row(raw: Mapping[str, Any]) -> Row:
    """One ``revenue_daily`` raw row from a Revenue Reporting result (values as AppLovin reports them)."""
    where = "MAX maxReport"
    return {
        "source_date": _day(raw.get("day"), where),
        "source_tz": SOURCE_TZ,
        "application": _text(raw.get("application")),
        "package_name": _text(raw.get("package_name")),
        "platform": _text(raw.get("platform")),
        "country": _text(raw.get("country")),
        "ad_format": _text(raw.get("ad_format")),
        "network": _text(raw.get("network")),
        "ad_unit_id": _text(raw.get("max_ad_unit_id")),
        "ad_unit_name": _text(raw.get("max_ad_unit")),
        "impressions": _count(raw.get("impressions"), where, "impressions"),
        "estimated_revenue": _amount(raw.get("estimated_revenue"), where, "estimated_revenue"),
        "ecpm": _amount(raw.get("ecpm"), where, "ecpm"),
        "currency": CURRENCY,
    }


def report_url(body: object) -> str:
    """The CSV link of one User-Level Ad Revenue answer (``ad_revenue_report_url``, older answers ``url``)."""
    where = "MAX userAdRevenueReport"
    decoded: object = body
    if isinstance(body, bytes | bytearray | str):
        try:
            decoded = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            raise BadResponse(f"{where}: the answer is not JSON") from None
    if not isinstance(decoded, Mapping):
        raise BadResponse(f"{where}: the answer is not a JSON object")
    if str(decoded.get("status", "200")) != "200":
        raise BadResponse(f"{where}: answered status {decoded.get('status')!r}")
    url = decoded.get("ad_revenue_report_url") or decoded.get("url")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise BadResponse(f"{where}: the answer has no report link")
    parts = urlsplit(url)
    prefix = REPORT_HOSTS.get((parts.hostname or "").lower())
    if parts.scheme != "https" or prefix is None or not parts.path.startswith(prefix) or parts.port:
        raise BadResponse(f"{where}: the report link is not on AppLovin's report bucket ({REPORT_BUCKET})")
    return url


def _norm(name: str) -> str:
    return "_".join("".join(ch if ch.isalnum() else " " for ch in name.lower()).split())


_USER_COLUMNS: Final = {
    "ad_unit_id": "ad_unit_id",
    "placement": "placement",
    "idfa": "idfa",
    "idfv": "idfv",
    "user_id": "user_id",
    "impressions": "impressions",
    "revenue": "revenue",
}


def user_rows(body: object, day: date, package_name: str, platform: str) -> list[Row]:
    """The raw rows of one aggregated User-Level CSV (columns matched by name, any order)."""
    where = "MAX user-level CSV"
    if isinstance(body, bytes | bytearray):
        try:
            text = bytes(body).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise BadResponse(f"{where}: the file is not UTF-8 text") from None
    elif isinstance(body, str):
        text = body
    else:
        raise BadResponse(f"{where}: the file is not text")
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if header is None:
        return []
    names = [_USER_COLUMNS.get(_norm(h)) for h in header]
    missing = {"ad_unit_id", "revenue"} - set(names)
    if missing:
        raise BadResponse(f"{where}: no {', '.join(sorted(missing))} column")
    rows: list[Row] = []
    for line in reader:
        if not any(cell.strip() for cell in line):
            continue
        if len(line) != len(header):
            raise BadResponse(f"{where}: a line has {len(line)} fields, the header {len(header)}")
        cells = {name: cell for name, cell in zip(names, line, strict=True) if name is not None}
        rows.append(
            {
                "source_date": day,
                "source_tz": SOURCE_TZ,
                "package_name": package_name,
                "platform": platform,
                "ad_unit_id": _text(cells.get("ad_unit_id")),
                "placement": _text(cells.get("placement")),
                "idfa": _text(cells.get("idfa")),
                "idfv": _text(cells.get("idfv")),
                "user_id": _text(cells.get("user_id")),
                "impressions": _count(cells.get("impressions"), where, "Impressions"),
                "revenue": _amount(cells.get("revenue"), where, "Revenue"),
                "currency": CURRENCY,
            }
        )
    return rows


def revenue_key(row: Row) -> tuple[Any, ...]:
    return tuple(
        "" if row[k] is None else row[k]
        for k in ("source_date", "package_name", "platform", "ad_unit_id", "network", "country", "ad_format")
    )


def user_key(row: Row) -> tuple[Any, ...]:
    return tuple(
        "" if row[k] is None else row[k]
        for k in (
            "source_date",
            "package_name",
            "platform",
            "ad_unit_id",
            "user_id",
            "idfa",
            "idfv",
            "placement",
        )
    )


def to_batch(rows: Sequence[Row], schema: pa.Schema) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=schema)
