# SPDX-License-Identifier: AGPL-3.0-only

"""Agent-defined GA4 reports of ``source_query_ga4`` (P5.02, docs/connectors/ga4.md, docs/mcp/tools.md).

- **Definitions:** a ``runReport`` definition (dimensions, metrics, an optional GA4 ``FilterExpression``) or
  a ``runFunnelReport`` definition (2 to 10 steps, each a GA4 ``FunnelFilterExpression``, an optional
  breakdown dimension), each over a date range: fixed ``start_date``/``end_date`` or the ``last_days``
  ending yesterday (UTC). The ``report_def_id`` is ``agent_`` + the digest of the canonical definition
  (title excluded), so the same definition is always the same id and a saved definition is found again.
  MIA computes nothing from the answer (U-01): every value is GA4's own, ``vendor_computed``.
- **Raw rows:** ``AGENT_SCHEMA`` = the default reports' ``REPORT_SCHEMA`` plus ``report_kind`` and the
  answered range (``range_start``/``range_end``). A row with a ``date`` dimension has that day as
  ``source_date``; a row aggregated over the range (no ``date`` dimension, every funnel row) has the range's
  last day. The answer's flags travel on every row (V-05) as in the default reports.
- **Lake:** stream ``agent_reports``; a pull's account is ``<property>:<report_def_id>`` and its window is
  the answered range, so the newest pull of one definition and range replaces that answer in full (V-02),
  also when it has no row.
- **Quota:** ``ToolBudget`` is the tool's own share of a property's GA4 quota tokens per Pacific day and
  per hour; ``TOOL_RESERVE`` is what the tool always leaves of the property's remaining budgets (half of
  the scheduled pulls' reserve, so the owner's own GA4 use keeps 5 %).
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse
from mia.connectors.ga4.reports import (
    OTHER_VALUE,
    REPORT_SCHEMA,
    QuotaReserve,
    ReportFlags,
    Row,
    _decimal,
    _names,
    _values,
    report_flags,
)
from mia.lake.accounts import part_account

AGENT_STREAM: Final = "agent_reports"
KINDS: Final = ("report", "funnel")
MAX_DIMENSIONS: Final = 9
MAX_METRICS: Final = 10
MIN_STEPS: Final = 2
MAX_STEPS: Final = 10
MAX_RANGE_DAYS: Final = 366
MAX_ROWS: Final = 100_000
"""Rows one answer may have; a larger report is refused (narrow it), never cut (V-02)."""
DEFAULT_ROWS: Final = 10_000
MAX_DEFINITION_BYTES: Final = 16_384
MAX_TITLE: Final = 200
_NAME: Final = re.compile(r"\A[A-Za-z][A-Za-z0-9_:]{0,99}\Z")
_DAY_DIMENSION: Final = "date"
FUNNEL_METRICS: Final = (
    "activeUsers", "funnelStepCompletionRate", "funnelStepAbandonments", "funnelStepAbandonmentRate",
)  # fmt: skip
"""The metrics GA4's ``runFunnelReport`` returns for every funnel; a funnel definition names none (P14.24)."""
FUNNEL_CONTRACT: Final = (
    "a funnel takes no metrics and no dimension_filter: GA4 returns its fixed funnel metrics "
    f"({', '.join(FUNNEL_METRICS)}), and a funnel filters in each step's filter"
)

TOOL_RESERVE: Final = QuotaReserve(
    tokens_per_day=10_000, tokens_per_hour=2_000, tokens_per_project_per_hour=700, thresholded_per_hour=6
)
"""What ``source_query_ga4`` leaves of each property budget: 5 % of the standard property's quotas."""


@dataclass(frozen=True, slots=True)
class ToolBudget:
    """The tool's own GA4 quota tokens per property (kept by SP-04, P5.07; docs/connectors/ga4.md)."""

    tokens_per_day: int = 10_000
    """5 % of a standard property's 200,000 daily tokens, per Pacific day."""
    tokens_per_hour: int = 2_000
    """5 % of a standard property's 40,000 hourly tokens."""


class DefinitionError(ValueError):
    """An agent definition MIA does not send; the message is safe to show to the agent."""


class ReportTooLarge(DefinitionError):  # noqa: N818 - names the refusal
    """The answer has more rows than the definition's ``limit``; nothing was written."""


_FIELDS: "Final[list[pa.Field[Any]]]" = [
    *REPORT_SCHEMA,
    pa.field("report_kind", pa.string(), nullable=False),
    pa.field("range_start", pa.date32(), nullable=False),
    pa.field("range_end", pa.date32(), nullable=False),
]
AGENT_SCHEMA: Final[pa.Schema] = pa.schema(_FIELDS)
"""The raw rows of ``agent_reports``: one row per answer row and metric, with the answered range."""


@dataclass(frozen=True, slots=True)
class FunnelStep:
    name: str
    filter: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class AgentReport:
    """One agent-defined report or funnel (validated); ``definition()`` is its canonical JSON form."""

    kind: str
    title: str
    dimensions: tuple[str, ...]
    metrics: tuple[str, ...]
    start_date: date | None
    end_date: date | None
    last_days: int | None
    dimension_filter: Mapping[str, Any] | None = None
    steps: tuple[FunnelStep, ...] = ()
    open_funnel: bool = False
    limit: int = DEFAULT_ROWS

    def definition(self) -> dict[str, Any]:
        """The definition without its title, the input of ``report_def_id``."""
        out: dict[str, Any] = {"kind": self.kind, "dimensions": list(self.dimensions), "limit": self.limit}
        if self.kind == "report":
            out["metrics"] = list(self.metrics)
            if self.dimension_filter is not None:
                out["dimension_filter"] = self.dimension_filter
        else:
            out["steps"] = [{"name": s.name, "filter": s.filter} for s in self.steps]
            out["open_funnel"] = self.open_funnel
        if self.last_days is not None:
            out["last_days"] = self.last_days
        else:
            start, end = self._fixed()
            out["start_date"] = start.isoformat()
            out["end_date"] = end.isoformat()
        return out

    def _fixed(self) -> tuple[date, date]:
        if self.start_date is None or self.end_date is None:
            raise DefinitionError("the definition has neither last_days nor start_date and end_date")
        return self.start_date, self.end_date

    def to_json(self) -> str:
        return canonical({**self.definition(), "title": self.title})

    @property
    def report_def_id(self) -> str:
        digest = hashlib.sha256(canonical(self.definition()).encode()).hexdigest()
        return f"agent_{digest[:16]}"

    @property
    def daily(self) -> bool:
        return self.kind == "report" and _DAY_DIMENSION in self.dimensions

    def date_range(self, today: date) -> tuple[date, date]:
        """The answered days: the fixed range, or the ``last_days`` ending yesterday."""
        if self.last_days is not None:
            return today - timedelta(days=self.last_days), today - timedelta(days=1)
        return self._fixed()


def canonical(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


# --- validation --------------------------------------------------------------------------------------------


def _names_list(value: object, what: str, low: int, high: int) -> tuple[str, ...]:
    if value is None:
        value = []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise DefinitionError(f"{what} must be a list of GA4 API names")
    if not low <= len(value) <= high:
        raise DefinitionError(f"{what} takes {low} to {high} names, got {len(value)}")
    for name in value:
        if not _NAME.match(name):
            raise DefinitionError(f"{what}: {name!r} is not a GA4 API name")
    if len(set(value)) != len(value):
        raise DefinitionError(f"{what} names a field twice")
    return tuple(value)


def _object(value: object, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not value:
        raise DefinitionError(f"{what} must be a non-empty GA4 JSON object")
    return dict(value)


def _day(value: object, what: str) -> date:
    if not isinstance(value, str):
        raise DefinitionError(f"{what} must be an ISO day (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise DefinitionError(f"{what} must be an ISO day (YYYY-MM-DD)") from None


def parse_definition(raw: Mapping[str, Any], *, today: date) -> AgentReport:
    """Validate an agent definition; ``DefinitionError`` names what is wrong."""
    if not isinstance(raw, Mapping):
        raise DefinitionError("the definition must be an object")
    known = {
        "kind", "title", "dimensions", "metrics", "start_date", "end_date", "last_days",
        "dimension_filter", "steps", "open_funnel", "limit",
    }  # fmt: skip
    unknown = sorted(set(raw) - known)
    if unknown:
        raise DefinitionError(f"unknown definition fields: {', '.join(unknown)}")
    kind = raw.get("kind", "report")
    if kind not in KINDS:
        raise DefinitionError("kind is 'report' (runReport) or 'funnel' (runFunnelReport)")
    limit = raw.get("limit", DEFAULT_ROWS)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_ROWS:
        raise DefinitionError(f"limit is a row count from 1 to {MAX_ROWS}")
    last_days = raw.get("last_days")
    start: date | None = None
    end: date | None = None
    if last_days is not None:
        if raw.get("start_date") is not None or raw.get("end_date") is not None:
            raise DefinitionError("give either last_days or start_date and end_date")
        if (
            isinstance(last_days, bool)
            or not isinstance(last_days, int)
            or not 1 <= last_days <= MAX_RANGE_DAYS
        ):
            raise DefinitionError(f"last_days is a day count from 1 to {MAX_RANGE_DAYS}")
    else:
        start = _day(raw.get("start_date"), "start_date")
        end = _day(raw.get("end_date"), "end_date")
        if end < start:
            raise DefinitionError("end_date is before start_date")
        if (end - start).days + 1 > MAX_RANGE_DAYS:
            raise DefinitionError(f"the range is longer than {MAX_RANGE_DAYS} days")
        if end >= today:
            raise DefinitionError("end_date must be before today (UTC); GA4 days are still being processed")
    steps: tuple[FunnelStep, ...] = ()
    dimension_filter = None
    open_funnel = False
    if kind == "report":
        dimensions = _names_list(raw.get("dimensions"), "dimensions", 0, MAX_DIMENSIONS)
        metrics = _names_list(raw.get("metrics"), "metrics", 1, MAX_METRICS)
        if raw.get("steps") is not None or raw.get("open_funnel") is not None:
            raise DefinitionError("steps and open_funnel belong to a funnel definition")
        if raw.get("dimension_filter") is not None:
            dimension_filter = _object(raw["dimension_filter"], "dimension_filter")
    else:
        dimensions = _names_list(raw.get("dimensions"), "dimensions (the funnel breakdown)", 0, 1)
        if raw.get("metrics") or raw.get("dimension_filter") is not None:
            raise DefinitionError(FUNNEL_CONTRACT)
        metrics = ()
        raw_steps = raw.get("steps")
        if not isinstance(raw_steps, list) or not MIN_STEPS <= len(raw_steps) <= MAX_STEPS:
            raise DefinitionError(f"a funnel takes {MIN_STEPS} to {MAX_STEPS} steps")
        out = []
        for i, step in enumerate(raw_steps):
            if not isinstance(step, Mapping) or set(step) - {"name", "filter"}:
                raise DefinitionError(f"steps[{i}] is an object with name and filter")
            name = step.get("name")
            if not isinstance(name, str) or not name.strip() or len(name) > MAX_TITLE:
                raise DefinitionError(f"steps[{i}].name is a short text")
            out.append(FunnelStep(name.strip(), _object(step.get("filter"), f"steps[{i}].filter")))
        steps = tuple(out)
        flag = raw.get("open_funnel", False)
        if not isinstance(flag, bool):
            raise DefinitionError("open_funnel is true or false")
        open_funnel = flag
    title = raw.get("title")
    if title is None:
        title = (
            f"Agent report: {' x '.join(dimensions) or 'total'} -> {', '.join(metrics)}"
            if kind == "report"
            else f"Agent funnel: {' -> '.join(s.name for s in steps)}"
        )[:MAX_TITLE]
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
        raise DefinitionError(f"title is a text of at most {MAX_TITLE} characters")
    report = AgentReport(
        kind=kind,
        title=title.strip(),
        dimensions=dimensions,
        metrics=metrics,
        start_date=start,
        end_date=end,
        last_days=last_days,
        dimension_filter=dimension_filter,
        steps=steps,
        open_funnel=open_funnel,
        limit=limit,
    )
    if len(report.to_json().encode()) > MAX_DEFINITION_BYTES:
        raise DefinitionError(f"the definition is larger than {MAX_DEFINITION_BYTES} bytes")
    return report


def load_definition(text: str) -> AgentReport:
    """A saved definition (``AgentReport.to_json``) back; a fixed range is not checked against today."""
    return parse_definition(json.loads(text), today=date.max)


# --- requests ----------------------------------------------------------------------------------------------


def report_body(report: AgentReport, start: date, end: date) -> dict[str, Any]:
    """The Data API ``v1beta`` ``runReport`` body: one page of at most ``limit`` rows, ordered."""
    body: dict[str, Any] = {
        "dateRanges": [{"startDate": start.isoformat(), "endDate": end.isoformat()}],
        "dimensions": [{"name": d} for d in report.dimensions],
        "metrics": [{"name": m} for m in report.metrics],
        "orderBys": [{"dimension": {"dimensionName": d}} for d in report.dimensions],
        "offset": "0",
        "limit": str(report.limit),
        "keepEmptyRows": False,
        "returnPropertyQuota": True,
    }
    if report.dimension_filter is not None:
        body["dimensionFilter"] = report.dimension_filter
    return body


def funnel_body(report: AgentReport, start: date, end: date) -> dict[str, Any]:
    """The Data API ``v1alpha`` ``runFunnelReport`` body.

    GA4 cuts a funnel table at ``limit`` rows and its answer has no ``rowCount``, so the body asks one row
    more than the definition's limit: that row coming back is how ``funnel_answer_rows`` sees a cut answer.
    """
    body: dict[str, Any] = {
        "dateRanges": [{"startDate": start.isoformat(), "endDate": end.isoformat()}],
        "funnel": {
            "isOpenFunnel": report.open_funnel,
            "steps": [{"name": s.name, "filterExpression": s.filter} for s in report.steps],
        },
        "limit": str(report.limit + 1),
        "returnPropertyQuota": True,
    }
    if report.dimensions:
        body["funnelBreakdown"] = {"breakdownDimension": {"name": report.dimensions[0]}}
    return body


# --- answers -----------------------------------------------------------------------------------------------


def _ga4_day(text: str, where: str) -> date:
    if len(text) != 8 or not text.isdigit():
        raise BadResponse(f"{where}: the day {text!r} is not a GA4 day")
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    except ValueError:
        raise BadResponse(f"{where}: the day {text!r} is not a GA4 day") from None


def _rows(
    report: AgentReport,
    property_id: str,
    table: Mapping[str, Any],
    flags: ReportFlags,
    start: date,
    end: date,
    where: str,
) -> list[Row]:
    rows = table.get("rows") or []
    if not isinstance(rows, list):
        raise BadResponse(f"{where}: rows is not a list")
    dims = [str(h["name"]) for h in _names(table.get("dimensionHeaders") or [], where)]
    metric_headers = _names(table.get("metricHeaders") or [], where)
    if report.kind == "report" and (
        set(dims) != set(report.dimensions)
        or [str(h["name"]) for h in metric_headers] != list(report.metrics)
    ):
        raise BadResponse(f"{where}: the answer's headers are not the definition's dimensions and metrics")
    out: list[Row] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise BadResponse(f"{where}: a row is not an object")
        values = dict(zip(dims, _values(row, "dimensionValues", len(dims), where), strict=True))
        metrics = _values(row, "metricValues", len(metric_headers), where)
        day = _ga4_day(values[_DAY_DIMENSION], where) if report.daily else end
        kept = {k: v for k, v in values.items() if not (report.daily and k == _DAY_DIMENSION)}
        other = any(v == OTHER_VALUE for v in kept.values())
        for header, value in zip(metric_headers, metrics, strict=True):
            kind = header.get("type")
            out.append(
                {
                    "source_date": day,
                    "source_tz": flags.time_zone,
                    "property_id": property_id,
                    "report_def_id": report.report_def_id,
                    "cohort_nth_day": None,
                    "dimensions_json": canonical(kept),
                    "metric": str(header["name"]),
                    "metric_type": kind if isinstance(kind, str) else None,
                    "value": _decimal(value, where),
                    "currency": flags.currency if kind == "TYPE_CURRENCY" else None,
                    "thresholded": flags.thresholded,
                    "sampled": flags.sampled,
                    "samples_read_count": flags.samples_read_count,
                    "sampling_space_size": flags.sampling_space_size,
                    "other_row_loss": flags.other_row_loss,
                    "other_row": other,
                    "report_kind": report.kind,
                    "range_start": start,
                    "range_end": end,
                }
            )
    return out


def report_answer_rows(
    report: AgentReport, property_id: str, answer: Mapping[str, Any], start: date, end: date
) -> list[Row]:
    """The raw rows of a ``runReport`` answer; ``ReportTooLarge`` when it has more rows than ``limit``."""
    where = f"GA4 agent report {report.report_def_id} of property {property_id}"
    total = answer.get("rowCount", 0)
    if isinstance(total, bool) or not isinstance(total, int | str) or not str(total).isdigit():
        raise BadResponse(f"{where}: rowCount is not a number")
    if int(total) > report.limit:
        raise ReportTooLarge(
            f"the report has {int(total)} rows, more than its limit of {report.limit}; filter it, ask fewer "
            f"dimensions or a shorter range (at most {MAX_ROWS} rows)"
        )
    if not answer.get("rows"):
        return []
    return _rows(report, property_id, answer, report_flags(answer, where), start, end, where)


def _funnel_metric_headers(table: Mapping[str, Any], where: str) -> list[Mapping[str, Any]]:
    """The funnel table's metric headers, one per value of a row.

    GA4 answers ``runFunnelReport`` with its metric headers repeated (seen on the pilot 2026-12-04: the four
    funnel metrics listed twice, every row with four values). A header list that is the same block repeated
    and whose rows all carry one block of values is read as that one block; any other mismatch stays a
    ``BadResponse`` (``_values``)."""
    headers = _names(table.get("metricHeaders") or [], where)
    rows = table.get("rows")
    counts = {
        len(r["metricValues"])
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, Mapping) and isinstance(r.get("metricValues"), list)
    }
    if len(counts) != 1:
        return headers
    (width,) = counts
    repeats, rest = divmod(len(headers), width) if width else (0, 1)
    if repeats > 1 and not rest and headers == headers[:width] * repeats:
        return headers[:width]
    return headers


def funnel_answer_rows(
    report: AgentReport,
    property_id: str,
    answer: Mapping[str, Any],
    start: date,
    end: date,
    *,
    time_zone: str,
    currency: str | None,
) -> list[Row]:
    """The raw rows of a ``runFunnelReport`` answer's ``funnelTable`` (the property's time zone given);
    ``ReportTooLarge`` when it has more rows than ``limit`` (the body asked ``limit + 1``, so a full answer
    means GA4 had more rows and cut them; nothing is written, V-02)."""
    where = f"GA4 agent funnel {report.report_def_id} of property {property_id}"
    table = answer.get("funnelTable") or {}
    if not isinstance(table, Mapping):
        raise BadResponse(f"{where}: funnelTable is not an object")
    if not table.get("rows"):
        return []
    meta = table.get("metadata") or {}
    if not isinstance(meta, Mapping):
        raise BadResponse(f"{where}: metadata is not an object")
    flags = report_flags({"metadata": {**meta, "timeZone": time_zone, "currencyCode": currency or ""}}, where)
    rows = table.get("rows")
    if isinstance(rows, list) and len(rows) > report.limit:
        raise ReportTooLarge(
            f"the funnel has more rows than its limit of {report.limit}; ask fewer steps, no breakdown or a "
            f"breakdown with fewer values (at most {MAX_ROWS} rows)"
        )
    table = {**table, "metricHeaders": _funnel_metric_headers(table, where)}
    return _rows(report, property_id, table, flags, start, end, where)


def to_agent_batch(rows: Sequence[Row]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=AGENT_SCHEMA)


def agent_account(property_id: str, report_def_id: str) -> str:
    """The lake account of an agent report pull: the definition's part of its property (``mia.lake.accounts``)

    Deleting the property's project leaves its agent reports out too, saved or not."""
    return part_account(property_id, report_def_id)
