# SPDX-License-Identifier: AGPL-3.0-only

"""Play Developer Reporting API vitals (docs/connectors/google-play.md): metric sets and raw rows.

MIA reads the daily vitals Google computes (crash rate, ANR rate, slow start rate and their distinct users)
per app with ``<metricSet>:query``. Daily points are America/Los_Angeles days. The values are Google's own
computations: they are stored as Google wrote them (a decimal string per metric) and the model marks them
``vendor_computed``; MIA computes no rate of its own (U-01). There is no install or acquisition data in this
API; the report bucket is the only source of those.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse
from mia.connectors.google_play.bucket import schema_of

VITALS_TZ: Final = "America/Los_Angeles"
"""Daily vitals are Pacific Time days."""
AGGREGATION: Final = "DAILY"
_DECIMAL: Final = re.compile(r"\A-?\d+(\.\d+)?([eE][-+]?\d+)?\Z")


@dataclass(frozen=True, slots=True)
class MetricSet:
    """One metric set MIA queries: its resource name, metrics and required dimensions."""

    name: str
    metrics: tuple[str, ...]
    dimensions: tuple[str, ...] = ()


CRASH_RATE: Final = MetricSet("crashRateMetricSet", ("crashRate", "userPerceivedCrashRate", "distinctUsers"))
ANR_RATE: Final = MetricSet("anrRateMetricSet", ("anrRate", "userPerceivedAnrRate", "distinctUsers"))
SLOW_START: Final = MetricSet("slowStartRateMetricSet", ("slowStartRate", "distinctUsers"), ("startType",))
METRIC_SETS: Final = (CRASH_RATE, ANR_RATE, SLOW_START)

VITALS_SCHEMA: Final[pa.Schema] = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("package_name", pa.string(), False),
        ("metric_set", pa.string(), False),
        ("aggregation_period", pa.string(), False),
        ("dimensions_json", pa.string(), False),
        ("metric", pa.string(), False),
        ("value", pa.string(), True),
    ]
)
"""The raw ``vitals_daily`` pull: one row per day, dimension combination and metric as Google reports it."""


def date_message(day: date) -> dict[str, Any]:
    """A ``google.type.DateTime`` of a Pacific Time day, as the API's timeline spec wants it."""
    return {"year": day.year, "month": day.month, "day": day.day, "timeZone": {"id": VITALS_TZ}}


def query_body(
    metric_set: MetricSet, start: date, end_exclusive: date, page_token: str | None
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "timelineSpec": {
            "aggregationPeriod": AGGREGATION,
            "startTime": date_message(start),
            "endTime": date_message(end_exclusive),
        },
        "dimensions": list(metric_set.dimensions),
        "metrics": list(metric_set.metrics),
        "pageSize": 10000,
    }
    if page_token:
        body["pageToken"] = page_token
    return body


def daily_freshness(metric_set: MetricSet, package: str, body: Mapping[str, Any]) -> date | None:
    """The exclusive end of the DAILY points Google has computed for one app's metric set (P11.59).

    ``GET apps/{package}/{metricSet}`` answers ``freshnessInfo.freshnesses[]``; the DAILY entry's
    ``latestEndTime`` is a Pacific day, and a query whose end is after it is refused with HTTP 400
    ("'timeline_spec.end_date' field should be at most the current freshness ..."). ``None`` when the
    metric set names no DAILY freshness.
    """
    where = f"{metric_set.name} of {package}"
    info = body.get("freshnessInfo") or {}
    if not isinstance(info, Mapping):
        raise BadResponse(f"{where}: freshnessInfo is not an object")
    entries = info.get("freshnesses") or []
    if not isinstance(entries, list):
        raise BadResponse(f"{where}: freshnesses is not a list")
    for entry in entries:
        if isinstance(entry, Mapping) and entry.get("aggregationPeriod") == AGGREGATION:
            end = entry.get("latestEndTime")
            if not isinstance(end, Mapping):
                raise BadResponse(f"{where}: the DAILY freshness has no latestEndTime")
            try:
                return date(int(end["year"]), int(end["month"]), int(end["day"]))
            except (KeyError, TypeError, ValueError):
                raise BadResponse(f"{where}: the DAILY freshness is not a calendar day") from None
    return None


def _day(value: object, where: str) -> date:
    if not isinstance(value, Mapping):
        raise BadResponse(f"{where}: startTime is missing")
    try:
        return date(int(value["year"]), int(value["month"]), int(value["day"]))
    except (KeyError, TypeError, ValueError):
        raise BadResponse(f"{where}: startTime is not a calendar day") from None


def _metric_value(metric: Mapping[str, Any], where: str) -> str | None:
    decimal = metric.get("decimalValue")
    if isinstance(decimal, Mapping):
        text = decimal.get("value")
    elif "int64Value" in metric:
        text = metric.get("int64Value")
    else:
        return None
    if text is None:
        return None
    text = str(text)
    if not _DECIMAL.match(text):
        raise BadResponse(f"{where}: metric value {text[:20]!r} is not a decimal number")
    return text


def vitals_rows(metric_set: MetricSet, package: str, body: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The raw rows of one answer page (DAILY points only)."""
    where = f"{metric_set.name} of {package}"
    rows = body.get("rows") or []
    if not isinstance(rows, list):
        raise BadResponse(f"{where}: rows is not a list")
    out = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise BadResponse(f"{where}: a row is not an object")
        if row.get("aggregationPeriod", AGGREGATION) != AGGREGATION:
            continue
        day = _day(row.get("startTime"), where)
        dims: dict[str, str] = {}
        for dim in row.get("dimensions") or []:
            if not isinstance(dim, Mapping) or not isinstance(dim.get("dimension"), str):
                raise BadResponse(f"{where}: a dimension is malformed")
            value = dim.get("stringValue", dim.get("int64Value"))
            dims[dim["dimension"]] = "" if value is None else str(value)
        for metric in row.get("metrics") or []:
            if not isinstance(metric, Mapping) or not isinstance(metric.get("metric"), str):
                raise BadResponse(f"{where}: a metric is malformed")
            out.append(
                {
                    "source_date": day,
                    "source_tz": VITALS_TZ,
                    "package_name": package,
                    "metric_set": metric_set.name,
                    "aggregation_period": AGGREGATION,
                    "dimensions_json": json.dumps(dims, sort_keys=True, separators=(",", ":")),
                    "metric": metric["metric"],
                    "value": _metric_value(metric, where),
                }
            )
    return out


def to_vitals_batch(rows: Sequence[Mapping[str, Any]]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=VITALS_SCHEMA)
