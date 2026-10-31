# SPDX-License-Identifier: AGPL-3.0-only

"""Analytics Reports (docs/connectors/app-store-connect.md): the reports MIA reads and their raw rows.

Apple serves Analytics Reports per app through a chain of resources: a report request (``ONGOING``, kept
fresh daily, or a ``ONE_TIME_SNAPSHOT`` of the history) → its reports (one per report name and category) →
report instances (one per granularity and ``processingDate``) → segments (pre-signed gzip TSV files).

An instance never changes once listed, so each instance is one pull of its report's stream: the rows are its
segments' data lines, ``source_date`` is the line's ``Date`` and the pull's ``source_revision`` is the
instance's ``processingDate``. A newer instance that carries the same ``Date`` **replaces** the older rows of
that app and day; instances are never summed (``replace_scope`` by account x app x day, revision order
``processingDate``). Like the Sales & Trends files, a line is stored as Apple wrote it (``fields_json``, keyed
by Apple's column headers); the lines are checked on the way in (``Date``, integer ``Counts``), so a model
never meets a cell it cannot cast.

Apple drops rows below its 5-user privacy threshold and adds noise to the counts (V-05): every raw row
carries that caveat in ``privacy_note``.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

import pyarrow as pa

from mia.connectors.app_store_connect.reports import parse_tsv, schema_of
from mia.connectors.base import BadResponse

ANALYTICS_TZ: Final = "UTC"
"""Analytics Reports days (``Date``) are taken as UTC days; the live check confirms it (SP-06)."""
GRANULARITY: Final = "DAILY"
ONGOING: Final = "ONGOING"
ONE_TIME_SNAPSHOT: Final = "ONE_TIME_SNAPSHOT"
PRIVACY_NOTE: Final = (
    "Apple omits rows below its 5-user privacy threshold and adds noise to the counts; "
    "totals over these rows are lower bounds, not Apple's totals."
)
_DAY: Final = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")
_COUNT: Final = re.compile(r"\A-?\d+\Z")


@dataclass(frozen=True, slots=True)
class AnalyticsReport:
    """One Analytics Report MIA pulls: its lake stream, Apple's category and report name."""

    stream: str
    category: str
    name: str


ENGAGEMENT: Final = AnalyticsReport(
    "analytics_engagement_daily", "APP_STORE_ENGAGEMENT", "App Store Discovery and Engagement Standard"
)
DOWNLOADS: Final = AnalyticsReport("analytics_downloads_daily", "COMMERCE", "App Downloads Standard")
ANALYTICS_REPORTS: Final = (ENGAGEMENT, DOWNLOADS)

ANALYTICS_SCHEMA: Final[pa.Schema] = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("app_id", pa.string(), False),
        ("report_id", pa.string(), False),
        ("report_name", pa.string(), False),
        ("instance_id", pa.string(), False),
        ("granularity", pa.string(), False),
        ("processing_date", pa.date32(), False),
        ("line_number", pa.int64(), False),
        ("privacy_note", pa.string(), False),
        ("fields_json", pa.string(), False),
    ]
)
"""The raw pull of an analytics stream: one row per data line of one instance (the lake adds provenance)."""


@dataclass(frozen=True, slots=True)
class Instance:
    """One report instance as listed: its id and the day Apple processed it."""

    instance_id: str
    processing_date: date


def iso_day(text: str, what: str, where: str) -> date:
    if not _DAY.match(text):
        raise BadResponse(f"{where}: {what} {text[:20]!r} is not a YYYY-MM-DD day")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise BadResponse(f"{where}: {what} {text[:20]!r} is not a YYYY-MM-DD day") from None


def instance_rows(
    report: AnalyticsReport,
    app_id: str,
    report_id: str,
    instance: Instance,
    segments: Sequence[str],
    where: str,
) -> list[dict[str, Any]]:
    """The raw rows of one instance: its segments' data lines in segment order, numbered from 1."""
    out: list[dict[str, Any]] = []
    for text in segments:
        header, lines = parse_tsv(text, where)
        missing = [c for c in ("Date", "Counts") if c not in header]
        if missing:
            raise BadResponse(f"{where}: the report lacks the columns {', '.join(missing)}")
        for cells in lines:
            fields = dict(zip(header, cells, strict=True))
            line = f"{where} line {len(out) + 1}"
            day = iso_day(fields["Date"], "Date", line)
            for column in ("Counts", "Unique Counts"):
                value = fields.get(column, "")
                if (column == "Counts" or value) and not _COUNT.match(value):
                    raise BadResponse(f"{line}: {column} {value[:20]!r} is not an integer")
            reported_app = fields.get("App Apple Identifier", "")
            if reported_app and reported_app != app_id:
                raise BadResponse(f"{line}: the line belongs to app {reported_app[:20]!r}, not {app_id}")
            out.append(
                {
                    "source_date": day,
                    "source_tz": ANALYTICS_TZ,
                    "app_id": app_id,
                    "report_id": report_id,
                    "report_name": report.name,
                    "instance_id": instance.instance_id,
                    "granularity": GRANULARITY,
                    "processing_date": instance.processing_date,
                    "line_number": len(out) + 1,
                    "privacy_note": PRIVACY_NOTE,
                    "fields_json": json.dumps(fields, ensure_ascii=False, separators=(",", ":")),
                }
            )
    return out


def to_analytics_batch(rows: Sequence[dict[str, Any]]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=ANALYTICS_SCHEMA)
