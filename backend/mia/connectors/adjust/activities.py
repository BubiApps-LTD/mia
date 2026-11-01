# SPDX-License-Identifier: AGPL-3.0-only

"""C-15 Adjust raw data: the cloud storage upload CSV files in the user's own S3 or GCS bucket.

Adjust has no raw data pull API. If the user points Adjust's cloud storage upload at their own bucket,
Adjust writes gzip CSV files every hour, named ``appToken_timestamp_hash_partToken.csv.gz`` (app token,
start of the hour, hash of the CSV definition, random part token; docs/connectors/adjust.md). The bucket is
listed and read through C-01's read-only bucket reader (S3 SigV4 or GCS HMAC, GET only, T-07/U-05).

**Columns are the user's CSV definition.** Each column is a placeholder the user chose, so the header is
read by name: ``{activity_kind}`` and ``activity_kind`` both name ``activity_kind``. The placeholders MIA
names are pinned (``ACTIVITY_SCHEMA``), any other column is kept in ``extra_columns`` (a JSON object, sorted
keys), and ``ip_address`` is never stored (data minimisation, ADR-0023). ``activity_kind`` and
``created_at`` are required: without them a line means nothing, so such a file stops the pull (schema
drift) and names the placeholders to add. Times are Unix seconds (Adjust's placeholder format) or an
``…UTC`` / ISO text; ``source_date`` is the UTC day of ``created_at``.

**One file is one pull** (``append``). A file whose app token is not one of the connection's apps is
skipped, never read (U-09). Each row keeps its file and line number; a re-written file (new etag) is read
again and the models keep only its newest copy.
"""

import csv
import gzip
import io
import json
import re
from collections.abc import Collection
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.adjust.reports import APP_TOKEN, SOURCE_TZ
from mia.connectors.base import BadResponse

Row = dict[str, Any]

SUFFIXES: Final = (".csv.gz", ".csv")
DROPPED_COLUMNS: Final = frozenset({"ip_address"})
"""Placeholders MIA never stores."""
REQUIRED: Final = ("activity_kind", "created_at")
_NANO: Final = Decimal("0.000000001")
_DECIMAL: Final = pa.decimal128(38, 9)
_TS: Final = pa.timestamp("us", tz="UTC")

_TIMES: Final = ("created_at", "installed_at", "click_time", "impression_time")
_MONEY: Final = ("revenue_float", "reporting_revenue")
_TEXT: Final = (
    "activity_kind",
    "event_name",
    "event_token",
    "currency",
    "reporting_currency",
    "ad_revenue_network",
    "ad_revenue_unit",
    "ad_revenue_placement",
    "tracker",
    "tracker_name",
    "network_name",
    "campaign_name",
    "adgroup_name",
    "creative_name",
    "partner_name",
    "match_type",
    "is_organic",
    "is_reattributed",
    "country",
    "os_name",
    "app_version",
    "sdk_version",
    "store",
    "environment",
    "adid",
    "idfa",
    "idfv",
    "gps_adid",
    "android_id",
    "fire_adid",
    "fb_account_id",
    "fb_campaign_name",
    "fb_campaign_id",
    "fb_adgroup_name",
    "fb_adgroup_id",
    "fb_ad_objective_name",
)
_PINNED: Final = frozenset({*_TIMES, *_MONEY, *_TEXT, *DROPPED_COLUMNS})

_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("app_token", pa.string(), nullable=False),
    pa.field("source_file", pa.string(), nullable=False),
    pa.field("line_number", pa.int64(), nullable=False),
    *(pa.field(n, _TS) for n in _TIMES),
    *(pa.field(n, _DECIMAL) for n in _MONEY),
    *(pa.field(n, pa.string()) for n in _TEXT),
    pa.field("extra_columns", pa.string()),
]
ACTIVITY_SCHEMA: Final[pa.Schema] = pa.schema(_FIELDS)
"""The raw row of ``raw_activities``: one line of an uploaded CSV file."""

_EMPTY: Final = frozenset({"", "n/a", "null", "none"})


def placeholder(name: str) -> str:
    """A header cell as a placeholder name: ``{activity_kind}`` → ``activity_kind``."""
    return re.sub(r"[^a-z0-9_]+", "_", name.strip().strip("{}").lower()).strip("_")


def app_token_of(key: str) -> str | None:
    """The app token a file name starts with (``appToken_timestamp_hash_partToken.csv.gz``), else None."""
    name = key.rsplit("/", 1)[-1]
    if not name.lower().endswith(SUFFIXES):
        return None
    token = name.split("_", 1)[0]
    return token if "_" in name and APP_TOKEN.fullmatch(token) else None


def is_upload_of(key: str, apps: Collection[str]) -> bool:
    """True when ``key`` is an uploaded CSV file of one of ``apps``."""
    token = app_token_of(key)
    return token is not None and token in apps


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return None if text.lower() in _EMPTY else text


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


def _time(value: object, where: str, name: str) -> datetime | None:
    text = _text(value)
    if text is None:
        return None
    if re.fullmatch(r"\d{9,11}(\.\d+)?", text):
        return datetime.fromtimestamp(float(text), tz=UTC)
    if text.endswith("UTC"):
        body = text.removesuffix("UTC").strip()
        for layout in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(body, layout).replace(tzinfo=UTC)
            except ValueError:
                continue
    else:
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            moment = None
        if moment is not None:
            return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    raise BadResponse(f"{where}: {name} {text!r} is not a Unix time or a UTC time")


def _decode(key: str, data: bytes) -> str:
    raw = data
    if key.lower().endswith(".gz") or data[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(data)
        except (OSError, EOFError) as exc:
            raise BadResponse(f"Adjust upload {key}: not a gzip file") from exc
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise BadResponse(f"Adjust upload {key}: not UTF-8 text") from None


def read_upload(key: str, data: bytes) -> list[Row]:
    """The raw rows of one uploaded CSV file (written in full or not at all, V-02)."""
    app_token = app_token_of(key)
    if app_token is None:
        raise BadResponse(f"Adjust upload {key}: not an appToken_timestamp_hash_partToken.csv(.gz) file")
    where = f"Adjust upload {key}"
    reader = csv.reader(io.StringIO(_decode(key, data)))
    header = next(reader, None)
    if header is None:
        return []
    names = [placeholder(h) for h in header]
    missing = [r for r in REQUIRED if r not in names]
    if missing:
        raise BadResponse(
            f"{where}: no {', '.join(missing)} column (schema drift; the CSV definition needs "
            + ", ".join(f"{{{m}}}" for m in REQUIRED)
            + ")"
        )
    rows: list[Row] = []
    for number, line in enumerate(reader, start=1):
        if not any(cell.strip() for cell in line):
            continue
        if len(line) != len(header):
            raise BadResponse(f"{where}: line {number} has {len(line)} fields, the header {len(header)}")
        cells = dict(zip(names, line, strict=True))
        times = {n: _time(cells.get(n), where, n) for n in _TIMES}
        created = times["created_at"]
        if created is None:
            raise BadResponse(f"{where}: line {number} has no created_at")
        extra = {h: c for h, n, c in zip(header, names, line, strict=True) if n not in _PINNED and c.strip()}
        rows.append(
            {
                "source_date": created.date(),
                "source_tz": SOURCE_TZ,
                "app_token": app_token,
                "source_file": key,
                "line_number": number,
                **times,
                **{n: _amount(cells.get(n), where, n) for n in _MONEY},
                **{n: _text(cells.get(n)) for n in _TEXT},
                "extra_columns": json.dumps(extra, sort_keys=True) if extra else None,
            }
        )
    return rows
