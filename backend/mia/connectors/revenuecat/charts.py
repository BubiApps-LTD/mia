# SPDX-License-Identifier: AGPL-3.0-only

"""C-01 RevenueCat Charts (optional): RevenueCat's own chart values → ``core.vendor_charts``.

``GET /v2/projects/{project_id}/charts/{chart_name}`` returns a chart RevenueCat computed: its measures,
optional segments and one value per cohort day, measure and segment. MIA stores the values exactly as
reported and marks them ``vendor_computed`` (D-10, U-01): it never merges, corrects or recomputes them.

The Charts & Metrics endpoints allow 25 requests a minute, so the charts have their own slower client
(``CHARTS_RATE_LIMIT``). A chart the project does not offer (HTTP 404) is skipped and named in the result;
a 403 names the optional permission ``charts_metrics:charts:read``.

P14.13: a chart answers without segments unless the request names one (``segment=<id>``). For the charts in
``SEGMENTED_CHARTS`` the pull reads ``/charts/{name}/options`` and asks each of ``SEGMENT_DIMENSIONS`` the
chart offers, with no top-N limit; the rows keep the requested ``segment_dimension`` (NULL for the total).
"""

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final

import pyarrow as pa
import pyarrow.parquet as pq

from mia.connectors.base import BadResponse
from mia.connectors.base.spec import RateLimitSpec
from mia.lake.manifest import LakeIndex
from mia.lake.replacement import data_pull_id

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
SEGMENTED_CHARTS: Final = (
    "revenue",
    "actives",
    "mrr",
    "actives_new",
    "trials_new",
    "customers_new",
    "conversion_to_paying",
    "churn",
)
"""The charts also pulled once per segment dimension (P14.13); the others are pulled as totals only."""
SEGMENT_DIMENSIONS: Final = ("store", "platform", "country", "product")
"""The segment ids asked per chart in ``SEGMENTED_CHARTS`` when its ``/options`` offers them (P14.13):
store and platform separate iOS from Android, country and product the markets and plans. Other offered
ids (offering, entitlement, attribution, …) are not asked, to keep a window within the 25/min budget."""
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
    pa.field("measure_description", pa.string()),
    pa.field("segment_dimension", pa.string()),
    pa.field("segment_index", pa.int64()),
    pa.field("segment_name", pa.string()),
    pa.field("segment_is_other", pa.bool_()),
    pa.field("segment_is_total", pa.bool_()),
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


def _flag(obj: Mapping[str, Any], key: str, where: str) -> bool | None:
    value = obj.get(key)
    if value is not None and not isinstance(value, bool):
        raise BadResponse(f"{where}: {key} is not a boolean")
    return value


def parse_chart_options(chart_name: str, body: Mapping[str, Any]) -> list[str]:
    """The segment ids ``/charts/{name}/options`` offers, in answer order (P14.13)."""
    where = f"chart {chart_name} options"
    ids = []
    for item in _names(body, "segments", where):
        ident = _text(item, "id")
        if ident is None:
            raise BadResponse(f"{where}: a segment has no id")
        ids.append(ident)
    return ids


def parse_chart(
    chart_name: str,
    body: Mapping[str, Any],
    start: date,
    end: date,
    segment_dimension: str | None = None,
) -> list[Row]:
    """The values of one chart answer whose cohort day lies in ``start``..``end``, as raw rows;
    ``segment_dimension`` is the segment id the request named (NULL for the unsegmented answer)."""
    where = f"chart {chart_name}" + (f" by {segment_dimension}" if segment_dimension else "")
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
        part = segments[segment] if segment is not None else {}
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
                "measure_description": _text(about, "description"),
                "segment_dimension": segment_dimension,
                "segment_index": segment,
                "segment_name": _text(part, "display_name"),
                "segment_is_other": _flag(part, "is_other", where),
                "segment_is_total": _flag(part, "is_total", where),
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
            r.get("segment_dimension") or "",
            r["measure_index"],
            -1 if r["segment_index"] is None else r["segment_index"],
        ),
    )


Layout = dict[str, dict[int, str | None]]
"""Per chart: the measure name at each position of the answer (``measure_index`` → ``measure_name``)."""


def measure_layout(rows: Iterable[Mapping[str, Any]]) -> Layout:
    """The measure layout the rows of one charts pull show, per chart (P14.12).

    RevenueCat's measures carry no stable id, only a display name, and their order in the answer changed
    (2026-10-28: churn split into voluntary and involuntary churn; 'Ad Impressions' dropped from revenue).
    """
    layout: Layout = {}
    for row in rows:
        layout.setdefault(str(row["chart_name"]), {})[int(row["measure_index"])] = row.get("measure_name")
    return layout


def layout_changes(before: Layout, after: Layout) -> list[str]:
    """The charts whose measure positions name a different measure ``after`` than ``before`` (sorted).

    A chart missing from either pull (not offered, or no value in the window) and a measure added at a new
    position change nothing a stored day means; a position that now names another measure does.
    """
    changed = []
    for chart in sorted(before.keys() & after.keys()):
        old, new = before[chart], after[chart]
        if any(old[i] != new[i] for i in old.keys() & new.keys()):
            changed.append(chart)
    return changed


def stored_layout(lake: Path, source: str, stream: str, project_id: str) -> Layout:
    """Per chart, the measure layout of the newest complete ``charts`` pull of ``project_id`` that holds
    values of that chart (an ``unchanged`` pull counts with its own ``pulled_at`` for its ``same_as`` rows).

    A pull without values of a chart (a window before the project's history, a chart not offered) says
    nothing about that chart's layout, so each chart is compared with the newest pull that has it.
    """
    index = LakeIndex.read(lake)
    records = [
        r
        for r in index.pulls
        if r.complete and r.source == source and r.stream == stream and r.account_id == project_id
    ]
    newest: dict[str, tuple[datetime, str]] = {}
    for r in records:
        holder = data_pull_id(r)
        newest[holder] = max(newest.get(holder, (r.pulled_at, r.pull_id)), (r.pulled_at, r.pull_id))
    if not newest:
        return {}
    paths = {f.path for r in records for f in index.live_pull_files(r)}
    paths |= {
        c.file.path
        for c in index.live_compactions()
        if (c.source, c.stream, c.account_id) == (source, stream, project_id)
    }
    seen: dict[str, tuple[tuple[datetime, str], dict[int, str | None]]] = {}
    for path in sorted(paths):
        columns = ("pull_id", "chart_name", "measure_index", "measure_name")
        table = pq.read_table(lake / path, columns=list(columns))
        for pid, chart, measure, name in zip(*(table.column(c).to_pylist() for c in columns), strict=True):
            at = newest.get(str(pid))
            if at is None or chart is None or measure is None:
                continue
            held = seen.get(str(chart))
            if held is None or held[0] < at:
                seen[str(chart)] = held = (at, {})
            if held[0] == at:
                held[1][int(measure)] = name
    return {chart: layout for chart, (_at, layout) in seen.items()}
