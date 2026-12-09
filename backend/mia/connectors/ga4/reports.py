# SPDX-License-Identifier: AGPL-3.0-only

"""GA4 Data API report definitions, request bodies, raw rows and the property quota (docs/connectors/ga4.md).

- **Report definitions** (``meta.ga4_report_defs``): the five default reports, each its own lake stream,
  kept low-dimensional so that thresholding and ``(other)`` rows stay rare. A day report asks one date range
  (the window) with ``date`` as its first dimension; the cohort report asks one daily ``firstSessionDate``
  cohort per window day over 30 days (``cohortsRange``) and has no date range.
- **Raw rows:** one row per report row and metric, with the dimension values as a canonical JSON object
  (the day dimension becomes ``source_date``; a cohort's day offset ``cohort_nth_day``) and GA4's value
  exactly as answered (a decimal string). The report-level flags GA4 attaches to the answer travel on every
  row (V-05): ``thresholded`` (``subjectToThresholding``), ``sampled`` with the sample sizes
  (``samplingMetadatas``), ``other_row_loss`` (``dataLossFromOtherRow``) and ``other_row`` (a dimension value
  of ``(other)``). Days are the property's time zone (``metadata.timeZone``); a currency metric carries the
  property's currency (``metadata.currencyCode``). MIA computes nothing (U-01).
- **Property quota:** every request asks ``returnPropertyQuota``; ``QuotaGuard`` keeps the last answer and
  refuses the next request (``RateLimited`` with the wait to the next hour or Pacific day) once a token,
  concurrency or thresholded-request budget falls to its reserve, so the user's own GA4 use and the
  agent's ``source_query_ga4`` budget keep their share. Each observation holds only until its budget resets
  (the next hour, midnight Pacific, a minute for concurrency): a refusal sends no request, so a kept
  observation would otherwise never be replaced.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from zoneinfo import ZoneInfo

import pyarrow as pa

from mia.connectors.base import BadResponse, RateLimited

COHORT_DAYS: Final = 30
"""The cohort report follows each daily cohort over its first 30 days (offsets 0..30)."""
OTHER_VALUE: Final = "(other)"
QUOTA_TZ: Final = "America/Los_Angeles"
"""Google resets daily API quotas at midnight Pacific time."""

Row = dict[str, Any]


@dataclass(frozen=True, slots=True)
class ReportDef:
    """One scheduled GA4 report: its ``report_def_id`` (= lake stream) and the Data API request it makes."""

    report_def_id: str
    title: str
    dimensions: tuple[str, ...]
    metrics: tuple[str, ...]
    cohort: bool = False

    @property
    def stream(self) -> str:
        return self.report_def_id

    def definition(self) -> dict[str, Any]:
        """The definition as ``meta.ga4_report_defs`` shows it (the request without window and paging)."""
        out: dict[str, Any] = {
            "dimensions": list(self.dimensions),
            "metrics": list(self.metrics),
        }
        if self.cohort:
            out["cohortSpec"] = {
                "cohort_dimension": "firstSessionDate",
                "granularity": "DAILY",
                "endOffset": COHORT_DAYS,
            }
        return out


EVENTS_DAILY: Final = ReportDef(
    "events_daily",
    "Day x event name x platform x app version",
    ("date", "eventName", "platform", "appVersion"),
    ("eventCount", "activeUsers", "totalUsers"),
)
"""``totalUsers`` (P14.25) counts every user who logged the event; ``activeUsers`` only active users, so an
event logged without engagement (a purchase sent server-side) has activeUsers 0. Days pulled before P14.25
have no totalUsers row; MIA estimates none."""
GEO_DAILY: Final = ReportDef(
    "geo_daily",
    "Day x country x platform",
    ("date", "countryId", "platform"),
    ("activeUsers", "newUsers", "totalRevenue", "totalAdRevenue"),
)
ACQUISITION_DAILY: Final = ReportDef(
    "acquisition_daily",
    "Day x first user source / medium / campaign x platform",
    ("date", "firstUserSource", "firstUserMedium", "firstUserCampaignName", "platform"),
    ("newUsers", "activeUsers"),
)
GOOGLE_ADS_DAILY: Final = ReportDef(
    "google_ads_daily",
    "Day x first user Google Ads campaign x country",
    ("date", "firstUserGoogleAdsCampaignName", "countryId"),
    ("newUsers",),
)
COHORT_DAILY: Final = ReportDef(
    "cohort_daily",
    "Daily firstSessionDate cohort x day offset (30 days) x first user campaign",
    ("cohort", "cohortNthDay", "firstUserCampaignName"),
    ("cohortActiveUsers",),
    cohort=True,
)
DEFAULT_REPORTS: Final[tuple[ReportDef, ...]] = (
    EVENTS_DAILY,
    GEO_DAILY,
    ACQUISITION_DAILY,
    GOOGLE_ADS_DAILY,
    COHORT_DAILY,
)

_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("property_id", pa.string(), nullable=False),
    pa.field("report_def_id", pa.string(), nullable=False),
    pa.field("cohort_nth_day", pa.int64(), nullable=True),
    pa.field("dimensions_json", pa.string(), nullable=False),
    pa.field("metric", pa.string(), nullable=False),
    pa.field("metric_type", pa.string(), nullable=True),
    pa.field("value", pa.string(), nullable=False),
    pa.field("currency", pa.string(), nullable=True),
    pa.field("thresholded", pa.bool_(), nullable=False),
    pa.field("sampled", pa.bool_(), nullable=False),
    pa.field("samples_read_count", pa.int64(), nullable=True),
    pa.field("sampling_space_size", pa.int64(), nullable=True),
    pa.field("other_row_loss", pa.bool_(), nullable=False),
    pa.field("other_row", pa.bool_(), nullable=False),
]
REPORT_SCHEMA: Final[pa.Schema] = pa.schema(_FIELDS)
"""The raw rows of every report stream: one row per report row and metric."""


# --- requests ----------------------------------------------------------------------------------------------


def request_body(report: ReportDef, start: date, end: date, offset: int, limit: int) -> dict[str, Any]:
    """The ``runReport`` body of ``report`` for the days ``[start, end]``, one page.

    Rows are ordered by every dimension, so the pages of one window are stable. The cohort report asks one
    daily cohort per day (named by its ISO day) and no date range, as the Data API requires.
    """
    body: dict[str, Any] = {
        "dimensions": [{"name": d} for d in report.dimensions],
        "metrics": [{"name": m} for m in report.metrics],
        "orderBys": [{"dimension": {"dimensionName": d}} for d in report.dimensions],
        "offset": str(offset),
        "limit": str(limit),
        "keepEmptyRows": False,
        "returnPropertyQuota": True,
    }
    if report.cohort:
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        body["cohortSpec"] = {
            "cohorts": [
                {
                    "name": d.isoformat(),
                    "dimension": "firstSessionDate",
                    "dateRange": {"startDate": d.isoformat(), "endDate": d.isoformat()},
                }
                for d in days
            ],
            "cohortsRange": {"granularity": "DAILY", "startOffset": 0, "endOffset": COHORT_DAYS},
        }
    else:
        body["dateRanges"] = [{"startDate": start.isoformat(), "endDate": end.isoformat()}]
    return body


# --- answers -----------------------------------------------------------------------------------------------


def _names(headers: object, where: str) -> list[Mapping[str, Any]]:
    if not isinstance(headers, list) or not all(
        isinstance(h, Mapping) and isinstance(h.get("name"), str) for h in headers
    ):
        raise BadResponse(f"{where}: the headers are not a list of named objects")
    return headers


def _values(row: Mapping[str, Any], key: str, count: int, where: str) -> list[str]:
    values = row.get(key)
    if not isinstance(values, list) or len(values) != count:
        raise BadResponse(f"{where}: a row's {key} does not match its headers")
    out = []
    for value in values:
        if not isinstance(value, Mapping):
            raise BadResponse(f"{where}: a row value is not an object")
        out.append(str(value.get("value", "")))
    return out


def _decimal(text: str, where: str) -> str:
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise BadResponse(f"{where}: the metric value {text!r} is not a decimal") from None
    if not number.is_finite():
        raise BadResponse(f"{where}: the metric value {text!r} is not a decimal")
    return text


def _day(report: ReportDef, values: Mapping[str, str], where: str) -> date:
    text = values.get("cohort" if report.cohort else "date", "")
    try:
        if report.cohort:
            return date.fromisoformat(text)
        if len(text) != 8 or not text.isdigit():
            raise ValueError(text)
        return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    except ValueError:
        raise BadResponse(f"{where}: the day {text!r} is not a GA4 day") from None


def _count(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value))
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class ReportFlags:
    """The answer's privacy and quality flags (V-05), copied to every row of the answer."""

    time_zone: str
    currency: str | None
    thresholded: bool
    sampled: bool
    samples_read_count: int | None
    sampling_space_size: int | None
    other_row_loss: bool


def report_flags(answer: Mapping[str, Any], where: str) -> ReportFlags:
    meta = answer.get("metadata") or {}
    if not isinstance(meta, Mapping):
        raise BadResponse(f"{where}: metadata is not an object")
    tz = meta.get("timeZone")
    if not isinstance(tz, str) or not tz:
        raise BadResponse(f"{where}: the answer names no property time zone")
    try:
        ZoneInfo(tz)
    except (KeyError, ValueError):
        raise BadResponse(f"{where}: {tz!r} is not an IANA time zone") from None
    sampling = meta.get("samplingMetadatas") or []
    if not isinstance(sampling, list):
        raise BadResponse(f"{where}: samplingMetadatas is not a list")
    read = [_count(s.get("samplesReadCount")) for s in sampling if isinstance(s, Mapping)]
    space = [_count(s.get("samplingSpaceSize")) for s in sampling if isinstance(s, Mapping)]
    currency = meta.get("currencyCode")
    return ReportFlags(
        time_zone=tz,
        currency=currency if isinstance(currency, str) and currency else None,
        thresholded=meta.get("subjectToThresholding") is True,
        sampled=bool(sampling),
        samples_read_count=min((r for r in read if r is not None), default=None),
        sampling_space_size=max((s for s in space if s is not None), default=None),
        other_row_loss=meta.get("dataLossFromOtherRow") is True,
    )


def report_rows(report: ReportDef, property_id: str, answer: Mapping[str, Any]) -> list[Row]:
    """The raw rows of one ``runReport`` page: one per report row and metric."""
    where = f"GA4 report {report.report_def_id} of property {property_id}"
    rows = answer.get("rows") or []
    if not isinstance(rows, list):
        raise BadResponse(f"{where}: rows is not a list")
    if not rows:
        return []
    flags = report_flags(answer, where)
    dims = [str(h["name"]) for h in _names(answer.get("dimensionHeaders"), where)]
    metric_headers = _names(answer.get("metricHeaders"), where)
    if set(dims) != set(report.dimensions) or [str(h["name"]) for h in metric_headers] != list(
        report.metrics
    ):
        raise BadResponse(f"{where}: the answer's headers are not the report's dimensions and metrics")
    out: list[Row] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise BadResponse(f"{where}: a row is not an object")
        values = dict(zip(dims, _values(row, "dimensionValues", len(dims), where), strict=True))
        metrics = _values(row, "metricValues", len(metric_headers), where)
        day = _day(report, values, where)
        nth: int | None = None
        if report.cohort:
            nth = _count(values.get("cohortNthDay"))
            if nth is None:
                raise BadResponse(f"{where}: cohortNthDay is not a number")
        kept = {k: v for k, v in values.items() if k not in ("date", "cohort", "cohortNthDay")}
        dimensions_json = json.dumps(kept, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
        other = any(v == OTHER_VALUE for v in kept.values())
        for header, value in zip(metric_headers, metrics, strict=True):
            kind = header.get("type")
            out.append(
                {
                    "source_date": day,
                    "source_tz": flags.time_zone,
                    "property_id": property_id,
                    "report_def_id": report.report_def_id,
                    "cohort_nth_day": nth,
                    "dimensions_json": dimensions_json,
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
                }
            )
    return out


def to_report_batch(rows: Sequence[Row]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=REPORT_SCHEMA)


# --- property quota ----------------------------------------------------------------------------------------

QUOTA_KEYS: Final = (
    "tokensPerDay",
    "tokensPerHour",
    "tokensPerProjectPerHour",
    "concurrentRequests",
    "potentiallyThresholdedRequestsPerHour",
)


@dataclass(frozen=True, slots=True)
class QuotaReserve:
    """What ``QuotaGuard`` leaves untouched of each budget (the user's own GA4 use, the agent's tool)."""

    tokens_per_day: int = 20_000
    """10 % of a standard property's 200,000 daily tokens."""
    tokens_per_hour: int = 4_000
    """10 % of a standard property's 40,000 hourly tokens."""
    tokens_per_project_per_hour: int = 1_400
    """10 % of the 14,000 hourly tokens per project and property."""
    thresholded_per_hour: int = 12
    """10 % of the 120 potentially thresholded requests per hour."""


CONCURRENCY_HOLD: Final = timedelta(seconds=60)
"""How long an observed ``concurrentRequests`` count holds (concurrency frees as requests finish)."""


def quota_reset(key: str, observed: datetime) -> datetime:
    """When the budget ``key`` observed at ``observed`` resets: midnight Pacific for the daily tokens, the
    next hour for the hourly budgets, ``CONCURRENCY_HOLD`` later for concurrency."""
    if key == "tokensPerDay":
        return observed + until_next_day(observed)
    if key == "concurrentRequests":
        return observed + CONCURRENCY_HOLD
    return observed + until_next_hour(observed)


@dataclass
class QuotaGuard:
    """The property's remaining quota as GA4 last reported it (``returnPropertyQuota``), per property.

    Each budget's observation expires at that budget's reset (``quota_reset``): a refused request brings no
    new answer, so without the expiry one observation at the reserve would refuse every later request.
    """

    reserve: QuotaReserve = field(default_factory=QuotaReserve)
    remaining: dict[str, dict[str, int]] = field(default_factory=dict)
    """Property id → quota name → remaining, from the last answer (unexpired budgets only after ``check``)."""
    expires: dict[str, dict[str, datetime]] = field(default_factory=dict)
    """Property id → quota name → when that observation stops holding (its budget's reset)."""

    def observe(self, property_id: str, answer: Mapping[str, Any], now: datetime) -> None:
        """Keep the remaining budgets of ``answer`` (received at ``now``) until their resets."""
        quota = answer.get("propertyQuota")
        if not isinstance(quota, Mapping):
            return
        seen: dict[str, int] = {}
        for key in QUOTA_KEYS:
            status = quota.get(key)
            if isinstance(status, Mapping):
                left = _count(status.get("remaining"))
                if left is not None:
                    seen[key] = left
        if seen:
            self.remaining[property_id] = seen
            self.expires[property_id] = {key: quota_reset(key, now) for key in seen}

    def current(self, property_id: str, now: datetime) -> dict[str, int]:
        """The budgets observed for ``property_id`` whose reset has not passed at ``now`` (expired ones are
        dropped)."""
        left = self.remaining.get(property_id, {})
        until = self.expires.get(property_id, {})
        fresh = {k: v for k, v in left.items() if k in until and now < until[k]}
        if fresh:
            self.remaining[property_id] = fresh
            self.expires[property_id] = {k: until[k] for k in fresh}
        else:
            self.remaining.pop(property_id, None)
            self.expires.pop(property_id, None)
        return fresh

    def check(self, property_id: str, now: datetime) -> None:
        """``RateLimited`` (with the wait to its reset) when an unexpired budget is at its reserve."""
        left = self.current(property_id, now)
        if not left:
            return
        if left.get("tokensPerDay", self.reserve.tokens_per_day + 1) <= self.reserve.tokens_per_day:
            raise RateLimited(
                f"GA4 property {property_id}: {left['tokensPerDay']} daily quota tokens left, the reserve "
                f"is {self.reserve.tokens_per_day}; MIA waits for the daily reset",
                retry_after=until_next_day(now),
            )
        hourly = (
            ("tokensPerHour", self.reserve.tokens_per_hour),
            ("tokensPerProjectPerHour", self.reserve.tokens_per_project_per_hour),
            ("potentiallyThresholdedRequestsPerHour", self.reserve.thresholded_per_hour),
        )
        for key, reserve in hourly:
            if key in left and left[key] <= reserve:
                raise RateLimited(
                    f"GA4 property {property_id}: {left[key]} of {key} left, the reserve is {reserve}; "
                    "MIA waits for the next hour",
                    retry_after=until_next_hour(now),
                )
        if left.get("concurrentRequests", 1) <= 0:
            raise RateLimited(
                f"GA4 property {property_id}: no concurrent request left", retry_after=timedelta(seconds=60)
            )


def until_next_hour(now: datetime) -> timedelta:
    following = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return following - now


def until_next_day(now: datetime) -> timedelta:
    local = now.astimezone(ZoneInfo(QUOTA_TZ))
    midnight = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), tzinfo=local.tzinfo)
    return midnight.astimezone(UTC) - now.astimezone(UTC)
