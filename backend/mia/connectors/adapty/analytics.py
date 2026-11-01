# SPDX-License-Identifier: AGPL-3.0-only

"""C-02 Adapty Analytics Export API (optional): Adapty's own chart values → ``core.vendor_charts``.

``POST https://api-admin.adapty.io/api/v1/client-api/metrics/analytics/`` with ``Authorization: Api-Key
<secret key>`` (one key per app, 2 requests a second per app; a 429 carries no ``Retry-After``). The body
names one ``chart_id`` and ``filters.date`` (first and last day); MIA asks for ``period_unit: day`` by
``purchase_date`` in UTC (``Adapty-Tz: UTC``) and JSON. The answer's ``data`` holds one object per metric
(``revenue``, ``proceeds``…) with ``metric_name``, ``unit`` and the metric's points in ``data``.

**Undocumented point shape.** The reference shows the points only as an empty array, so the parser takes
what it can read and keeps everything as reported: each point becomes one raw row with its JSON in
``item_json``; a point that is an object gives its day from ``date``/``period``/``period_start``, its value
from ``value``/``y`` and its segment from ``segment``/``segment_value``/``title``/``name``; a point that is a
``[day, value]`` pair gives both by position. A point without a readable day has a NULL ``source_date``
and stays in raw only. The real shape is confirmed on an account by P6.10 (M17). Values are Adapty's own
computation (``vendor_computed``, U-01); MIA adds nothing up.
"""

import json
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

API_VERSION: Final = "v1"
"""Adapty Analytics Export API version, the ``/api/v1/`` path segment (T-08, docs/deprecations.yaml)."""
HOST: Final = "api-admin.adapty.io"
ANALYTICS_URL: Final = f"https://{HOST}/api/{API_VERSION}/client-api/metrics/analytics/"
SOURCE_TZ: Final = "UTC"
CHARTS: Final = (
    "revenue",
    "mrr",
    "arr",
    "arppu",
    "arpu",
    "subscriptions_active",
    "subscriptions_new",
    "subscriptions_renewal_cancelled",
    "subscriptions_expired",
    "trials_active",
    "trials_new",
    "trials_renewal_cancelled",
    "trials_expired",
    "grace_period",
    "billing_issue",
    "refund_events",
    "refund_money",
    "non_subscriptions",
    "installs",
)
"""Every ``chart_id`` the Analytics Export API documents (read 2026-10-31)."""
_DAY_KEYS: Final = ("date", "period", "period_start")
_VALUE_KEYS: Final = ("value", "y")
_SEGMENT_KEYS: Final = ("segment", "segment_value", "title", "name")
_SCALE: Final = Decimal("0.000000001")
MONEY: Final = pa.decimal128(38, 9)

_ANALYTICS_SCHEMA_FIELDS: list["pa.Field[Any]"] = [
    pa.field("source_date", pa.date32()),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("chart_id", pa.string(), nullable=False),
    pa.field("metric_key", pa.string(), nullable=False),
    pa.field("metric_index", pa.int64(), nullable=False),
    pa.field("metric_name", pa.string()),
    pa.field("unit", pa.string()),
    pa.field("default_aggregation", pa.string()),
    pa.field("item_index", pa.int64(), nullable=False),
    pa.field("period", pa.string()),
    pa.field("segment", pa.string()),
    pa.field("value", MONEY),
    pa.field("item_json", pa.string(), nullable=False),
]
ANALYTICS_SCHEMA: Final = pa.schema(_ANALYTICS_SCHEMA_FIELDS)
"""The raw ``analytics`` pull (the lake adds the provenance columns, V-02)."""

Row = dict[str, Any]


def request_body(chart_id: str, start: date, end: date) -> bytes:
    """The JSON body asking one chart's daily values of ``start``..``end``."""
    body = {
        "chart_id": chart_id,
        "filters": {"date": [start.isoformat(), end.isoformat()]},
        "period_unit": "day",
        "date_type": "purchase_date",
        "format": "json",
    }
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def _scalar_text(value: object) -> str | None:
    if value is None or isinstance(value, Mapping | list):
        return None
    text = str(value).strip()
    return text or None


def _day(text: str | None) -> date | None:
    if text is None or len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _value(value: object) -> Decimal | None:
    """A point's value when it is a finite number (or numeric text); anything else stays in item_json."""
    if value is None or isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        exact = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return exact.quantize(_SCALE) if exact.is_finite() else None


def _first(item: Mapping[str, Any], keys: Sequence[str]) -> object:
    for key in keys:
        if key in item:
            return item[key]
    return None


def parse_point(item: object) -> tuple[str | None, str | None, Decimal | None]:
    """``(period, segment, value)`` of one point, as far as its shape tells."""
    if isinstance(item, Mapping):
        return (
            _scalar_text(_first(item, _DAY_KEYS)),
            _scalar_text(_first(item, _SEGMENT_KEYS)),
            _value(_first(item, _VALUE_KEYS)),
        )
    if isinstance(item, list) and len(item) == 2:
        return _scalar_text(item[0]), None, _value(item[1])
    return None, None, None


def parse_analytics(chart_id: str, body: object) -> list[Row]:
    """The raw rows of one chart answer: one per point of every metric, in answer order."""
    where = f"analytics {chart_id}"
    if not isinstance(body, Mapping):
        raise BadResponse(f"{where}: the answer is not a JSON object")
    metrics = body.get("data")
    if not isinstance(metrics, Mapping):
        raise BadResponse(f"{where}: the answer has no data object")
    rows: list[Row] = []
    for metric_index, (metric_key, metric) in enumerate(metrics.items()):
        if not isinstance(metric, Mapping):
            raise BadResponse(f"{where}: metric {str(metric_key)[:40]!r} is not an object")
        points = metric.get("data") or []
        if not isinstance(points, list):
            raise BadResponse(f"{where}: metric {str(metric_key)[:40]!r} has no data list")
        for item_index, item in enumerate(points):
            period, segment, value = parse_point(item)
            rows.append(
                {
                    "source_date": _day(period),
                    "source_tz": SOURCE_TZ,
                    "chart_id": chart_id,
                    "metric_key": str(metric_key),
                    "metric_index": metric_index,
                    "metric_name": _scalar_text(metric.get("metric_name")),
                    "unit": _scalar_text(metric.get("unit")),
                    "default_aggregation": _scalar_text(metric.get("default_aggregation")),
                    "item_index": item_index,
                    "period": period,
                    "segment": segment,
                    "value": value,
                    "item_json": json.dumps(item, sort_keys=True, ensure_ascii=False, default=str),
                }
            )
    return rows


def sort_rows(rows: Sequence[Row]) -> list[Row]:
    """A stable order, so equal content gives an equal pull (T-02, V-08)."""
    order = {name: i for i, name in enumerate(CHARTS)}
    return sorted(
        rows,
        key=lambda r: (
            order.get(r["chart_id"], len(order)),
            r["chart_id"],
            r["metric_index"],
            r["source_date"] or date.min,
            r["item_index"],
        ),
    )
