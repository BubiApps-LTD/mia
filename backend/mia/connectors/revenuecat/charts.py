# SPDX-License-Identifier: AGPL-3.0-only

"""C-01 RevenueCat Charts (optional): RevenueCat's own chart values → ``core.vendor_charts``.

``GET /v2/projects/{project_id}/charts/{chart_name}`` returns a chart RevenueCat computed: its measures,
optional segments and one value per cohort day, measure and segment. MIA stores the values exactly as
reported and marks them ``vendor_computed`` (D-10, U-01): it never merges, corrects or recomputes them.

The Charts & Metrics endpoints allow 25 requests a minute, so the charts have their own slower client
(``CHARTS_RATE_LIMIT``). A chart the project does not offer (HTTP 404) is skipped and named in the result;
a 403 names the optional permission ``charts_metrics:charts:read``.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse
from mia.connectors.base.spec import RateLimitSpec

PERMISSION_CHARTS: Final = "charts_metrics:charts:read"
SOURCE_TZ: Final = "UTC"
CHARTS: Final = (
    "actives",
    "actives_movement",
    "actives_new",
    "arr",
    "churn",
    "conversion_to_paying",
    "customers_new",
    "mrr",
    "mrr_movement",
    "refund_rate",
    "revenue",
    "trial_conversion_rate",
    "trials",
    "trials_movement",
    "trials_new",
)
"""The charts pulled by default (daily resolution), checked against a real project in P4.14: every one
answers one value per cohort day. ``subscription_status`` is left out: it is a current-state chart whose
values carry no cohort (``start_date`` is null), so it has no daily series to pull (SNAPSHOT_CHARTS)."""
SNAPSHOT_CHARTS: Final = ("subscription_status",)
"""Charts the P4.14 live check found to answer without cohorts; ``parse_chart`` refuses them."""
CHARTS_RATE_LIMIT: Final = RateLimitSpec(
    requests_per_second=0.4,
    requests_per_hour=1500,
    quota_headers=("RevenueCat-Rate-Limit-Current-Usage", "RevenueCat-Rate-Limit-Current-Limit"),
    retry_after_headers=("Retry-After",),
    max_inline_wait=timedelta(seconds=60),
)
"""Charts & Metrics: 25 requests a minute."""

TS: Final = pa.timestamp("us", tz="UTC")
MONEY: Final = pa.decimal128(38, 9)
_SCALE: Final = Decimal("0.000000001")

_CHARTS_SCHEMA_FIELDS: list["pa.Field[Any]"] = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("chart_name", pa.string(), nullable=False),
    pa.field("chart_display_name", pa.string()),
    pa.field("resolution", pa.string()),
    pa.field("cohort_at", TS, nullable=False),
    pa.field("measure_index", pa.int64(), nullable=False),
    pa.field("measure_name", pa.string()),
    pa.field("measure_unit", pa.string()),
    pa.field("segment_index", pa.int64()),
    pa.field("segment_name", pa.string()),
    pa.field("value", MONEY),
    pa.field("incomplete", pa.bool_()),
    pa.field("currency", pa.string()),
    pa.field("last_computed_at", TS),
]
CHARTS_SCHEMA: Final = pa.schema(_CHARTS_SCHEMA_FIELDS)
"""The raw ``charts`` pull (the lake adds the provenance columns, V-02)."""

Row = dict[str, Any]


def _text(obj: Mapping[str, Any], key: str) -> str | None:
    value = obj.get(key)
    if value is None or value == "" or isinstance(value, bool):
        return None
    if not isinstance(value, str | int | float):
        raise BadResponse(f"chart: {key} is not text")
    return str(value)


def _index(obj: Mapping[str, Any], key: str, where: str) -> int | None:
    value = obj.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BadResponse(f"{where}: {key} is not an index")
    return value


def _seconds(value: object, where: str) -> datetime:
    """A chart cohort: Unix seconds (milliseconds are recognised by size)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise BadResponse(f"{where} is not a timestamp")
    seconds = value / 1000 if value > 100_000_000_000 else value
    return datetime.fromtimestamp(seconds, tz=UTC)


def _value(value: object, where: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise BadResponse(f"{where} is not a number")
    try:
        exact = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse(f"{where} is not a number") from None
    if not exact.is_finite():
        raise BadResponse(f"{where} is not a finite number")
    return exact.quantize(_SCALE)


def _names(body: Mapping[str, Any], key: str, where: str) -> list[Mapping[str, Any]]:
    items = body.get(key)
    if items is None:
        return []
    if not isinstance(items, list) or not all(isinstance(i, Mapping) for i in items):
        raise BadResponse(f"{where}: {key} is not a list of objects")
    return list(items)


def parse_chart(chart_name: str, body: Mapping[str, Any], start: date, end: date) -> list[Row]:
    """The values of one chart answer whose cohort day lies in ``start``..``end``, as raw rows."""
    where = f"chart {chart_name}"
    if body.get("object", "chart_data") != "chart_data":
        raise BadResponse(f"{where}: not a chart_data object")
    measures = _names(body, "measures", where)
    segments = _names(body, "segments", where)
    values = body.get("values")
    if not isinstance(values, list):
        raise BadResponse(f"{where}: values is not a list")
    computed = body.get("last_computed_at")
    last_computed = _seconds(computed, f"{where}: last_computed_at") if computed is not None else None
    rows: list[Row] = []
    for item in values:
        if not isinstance(item, Mapping):
            raise BadResponse(f"{where}: a value is not an object")
        cohort = _seconds(item.get("cohort"), f"{where}: cohort")
        if not start <= cohort.date() <= end:
            continue
        measure = _index(item, "measure", where) or 0
        segment = _index(item, "segment", where)
        if measure >= max(len(measures), 1) or (segment is not None and segment >= len(segments)):
            raise BadResponse(f"{where}: a value names an unknown measure or segment")
        incomplete = item.get("incomplete")
        if incomplete is not None and not isinstance(incomplete, bool):
            raise BadResponse(f"{where}: incomplete is not a boolean")
        about = measures[measure] if measures else {}
        rows.append(
            {
                "source_date": cohort.date(),
                "source_tz": SOURCE_TZ,
                "chart_name": chart_name,
                "chart_display_name": _text(body, "display_name"),
                "resolution": _text(body, "resolution"),
                "cohort_at": cohort,
                "measure_index": measure,
                "measure_name": _text(about, "display_name"),
                "measure_unit": _text(about, "unit"),
                "segment_index": segment,
                "segment_name": _text(segments[segment], "display_name") if segment is not None else None,
                "value": _value(item.get("value"), f"{where}: value"),
                "incomplete": incomplete,
                "currency": _text(body, "yaxis_currency"),
                "last_computed_at": last_computed,
            }
        )
    return rows


def sort_rows(rows: Sequence[Row]) -> list[Row]:
    """A stable order, so an equal answer gives an equal pull (T-02, V-08)."""
    return sorted(
        rows,
        key=lambda r: (
            r["chart_name"],
            r["source_date"],
            r["measure_index"],
            -1 if r["segment_index"] is None else r["segment_index"],
        ),
    )
