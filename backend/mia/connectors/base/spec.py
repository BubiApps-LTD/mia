# SPDX-License-Identifier: AGPL-3.0-only

"""The ``connector.yaml`` schema and its validation (blueprint §9.1, T-03, T-08, U-05).

Every stream **declares** its cursor type, maximum window, history depth, restatement window, replacement
rule, schedule (with its freshness floor ``min_every``, P11.56) and retention; every connector declares its
egress allowlist and rate-limit policy. The loader rejects a missing or unknown key, a wrong type and an
inconsistent value, and lists every problem with its path, so a bad declaration never reaches the scheduler.
"""

import re
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from mia.scheduler.buckets import BucketPolicy
from mia.scheduler.model import INTERNAL_SOURCE, StreamPlan, newest_published_day, published_at


class SpecError(ValueError):
    """A ``connector.yaml`` failed validation; ``problems`` lists every finding as ``path: message``."""

    def __init__(self, source: str, problems: Sequence[str]) -> None:
        super().__init__(f"{source}: invalid connector declaration\n" + "\n".join(f"  {p}" for p in problems))
        self.problems = tuple(problems)


class Category(StrEnum):
    ADS = "ads"
    AD_REVENUE = "ad_revenue"
    REVENUE = "revenue"
    STORE = "store"
    ANALYTICS = "analytics"
    MMP = "mmp"
    REFERENCE = "reference"


class AuthType(StrEnum):
    OAUTH2_USER = "oauth2_user"
    SERVICE_ACCOUNT = "service_account"
    API_KEY = "api_key"
    JWT_ES256 = "jwt_es256"
    NONE = "none"


class ConnectionLevel(StrEnum):
    ACCOUNT = "account"
    PROJECT = "project"


class Verification(StrEnum):
    """How far a connector has been checked (ADR-0033): on a real account, or only against the API docs."""

    ACCOUNT = "account"
    DOCS = "docs"


class Cursor(StrEnum):
    DATE_WINDOW = "date_window"
    UPDATED_SINCE = "updated_since"
    FILE_LISTING = "file_listing"
    REPORT_INSTANCE = "report_instance"
    FULL_SNAPSHOT = "full_snapshot"


class ReplacementMode(StrEnum):
    APPEND = "append"
    KEYED_UPSERT = "keyed_upsert"
    REPLACE_SCOPE = "replace_scope"


@dataclass(frozen=True, slots=True)
class GuideStep:
    """One step of the source card's credential guide; ``url`` opens the official console page for it."""

    text: str
    url: str | None


@dataclass(frozen=True, slots=True)
class GuideLink:
    """One official setup guide; the panel shows ``title`` as the link text, so it names the destination."""

    title: str
    url: str


@dataclass(frozen=True, slots=True)
class AuthSpec:
    type: AuthType
    credential_schema: Mapping[str, Any]  # JSON schema; the panel form is generated from it
    guides: tuple[GuideLink, ...]  # official setup guides, each named by where it leads
    steps: tuple[
        GuideStep, ...
    ] = ()  # the step-by-step guide to the official console (credential setup only)
    notice: str | None = None  # a constraint the source card states up front (e.g. R-03 for TikTok)
    setup_minutes: int | None = None  # about how long the credential setup takes; the catalog tile shows it
    sign_in_field: str | None = None  # oauth2_user: the credential field the browser sign-in fills (P13.25)


@dataclass(frozen=True, slots=True)
class RateLimitSpec:
    requests_per_second: float
    requests_per_hour: int | None
    quota_headers: tuple[str, ...]  # watched usage headers (e.g. X-FB-Ads-Insights-Throttle)
    retry_after_headers: tuple[str, ...]  # headers that carry the wait after a 429
    max_inline_wait: timedelta  # longer waits end the job with RetryLater instead of sleeping


CONNECTOR_DISPATCH = BucketPolicy(capacity=6.0, refill_per_second=6.0 / 60.0, max_concurrent=2)
"""The documented default job-dispatch policy of a connection (P11.36): a burst of 6 job starts, then 6 a
minute, and at most 2 running jobs per lane (incremental, background). It limits job **starts** only; the
request rate inside a job is ``rate_limit`` (``make_client``) and is never derived into this policy. A
``connector.yaml`` may override it with ``dispatch``."""


@dataclass(frozen=True, slots=True)
class ReplacementSpec:
    mode: ReplacementMode
    scope: tuple[str, ...]  # replace_scope: e.g. (account, source_date); keyed_upsert: the key
    source_revision: str | None  # the source field that orders revisions (V-02), if any


@dataclass(frozen=True, slots=True)
class DeepReconcileSpec:
    every_days: int
    depth_days: int


@dataclass(frozen=True, slots=True)
class ScheduleSpec:
    every: timedelta
    min_every: timedelta  # the freshness floor: the shortest interval the stream is ever pulled at (P11.56)
    publication_lag_days: int
    publication_time: time | None  # local publication time at the source (e.g. ASC ~08:00 PT)
    publication_tz: str | None
    publication_grace: timedelta = timedelta(
        0
    )  # how late after publication_time a file still counts as on time

    def published_at(self, day: date) -> datetime:
        """When ``day`` counts as published (``day + lag`` at publication time + grace, in its zone)."""
        return published_at(
            day,
            lag_days=self.publication_lag_days,
            publication_time=self.publication_time,
            publication_tz=self.publication_tz,
            grace=self.publication_grace,
        )

    def newest_published_day(self, now: datetime) -> date:
        """The newest day published at ``now`` (P11.34: counted in the publication time zone)."""
        return newest_published_day(
            now,
            lag_days=self.publication_lag_days,
            publication_time=self.publication_time,
            publication_tz=self.publication_tz,
            grace=self.publication_grace,
        )


@dataclass(frozen=True, slots=True)
class StreamSpec:
    name: str
    cursor: Cursor
    max_window_days: int
    backfill_depth_days: int
    restatement_days: int
    replacement: ReplacementSpec
    attribution_lookback_days: int | None
    deep_reconcile: DeepReconcileSpec
    schedule: ScheduleSpec
    retention_window_days: int | None  # None: the source keeps data indefinitely
    caveats: str

    def plan(self, source_id: str, expected_from: date | None = None) -> StreamPlan:
        """The scheduler's view of this stream (T-03: the scheduler follows the declaration)."""
        return StreamPlan(
            source_id=source_id,
            stream=self.name,
            every=self.schedule.every,
            min_every=self.schedule.min_every,
            max_window_days=self.max_window_days,
            expected_from=expected_from,
            retention_days=self.retention_window_days,
            publication_lag_days=self.schedule.publication_lag_days,
            publication_time=self.schedule.publication_time,
            publication_tz=self.schedule.publication_tz,
            publication_grace=self.schedule.publication_grace,
            restatement_days=self.restatement_days,
        )


@dataclass(frozen=True, slots=True)
class ConnectorSpec:
    id: str
    display_name: str
    category: Category
    connection_level: ConnectionLevel
    verification: Verification  # ``docs``: fixtures from the API documentation only, no real account yet
    api_version: str
    auth: AuthSpec
    egress_domains: frozenset[str]
    rate_limit: RateLimitSpec
    streams: tuple[StreamSpec, ...]
    dispatch: BucketPolicy = CONNECTOR_DISPATCH  # job starts and running jobs per connection (P11.36)
    egress_reasons: Mapping[str, str] = field(default_factory=dict, hash=False)
    """Why each ``*.`` egress host is allowed (P24.62, U-05), in plain English; served unchanged to the
    panel's Outbound calls card and ``settings_get``. Every wildcard host has one; an exact host needs
    none."""

    def stream(self, name: str) -> StreamSpec:
        for stream in self.streams:
            if stream.name == name:
                return stream
        raise KeyError(f"{self.id} has no stream {name!r}")


# --- validation -------------------------------------------------------------------------------------

_ID = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
_LABEL = re.compile(r"^[a-z][a-z0-9_]*$")
_DOMAIN = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_HEADER = re.compile(r"^[A-Za-z0-9-]+$")
_EVERY = re.compile(r"^([1-9][0-9]*)(m|h|d)$")
_HHMM = re.compile(r"^([01][0-9]|2[0-3]):([0-5][0-9])$")
_UNITS = {"m": "minutes", "h": "hours", "d": "days"}
_MAX_DAYS = 36500
MAX_FRESHNESS_FLOOR = timedelta(days=30)
"""The longest freshness floor a stream may declare (P11.56)."""


class _Checker:
    """Collects problems while reading a mapping with strict keys."""

    def __init__(self) -> None:
        self.problems: list[str] = []

    def fail(self, path: str, message: str) -> None:
        self.problems.append(f"{path}: {message}")

    def mapping(
        self, value: object, path: str, required: set[str], optional: frozenset[str] | set[str] = frozenset()
    ) -> Mapping[str, Any] | None:
        if not isinstance(value, Mapping):
            self.fail(path, "must be a mapping")
            return None
        for key in sorted(set(value) - required - optional, key=str):
            self.fail(f"{path}.{key}", "unknown key")
        for key in sorted(required - set(value)):
            self.fail(f"{path}.{key}", "is required")
        return value

    def text(self, value: object, path: str, pattern: re.Pattern[str] | None = None) -> str:
        if not isinstance(value, str) or not value.strip():
            self.fail(path, "must be a non-empty string")
            return ""
        if pattern is not None and not pattern.match(value):
            self.fail(path, f"{value!r} does not match {pattern.pattern}")
        return value

    def integer(self, value: object, path: str, low: int, high: int = _MAX_DAYS) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            self.fail(path, "must be an integer")
            return low
        if not low <= value <= high:
            self.fail(path, f"must be between {low} and {high}")
        return value

    def optional_integer(self, value: object, path: str, low: int, high: int = _MAX_DAYS) -> int | None:
        return None if value is None else self.integer(value, path, low, high)

    def number(self, value: object, path: str) -> float:
        if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
            self.fail(path, "must be a positive number")
            return 1.0
        return float(value)

    def choice[E: StrEnum](self, value: object, path: str, enum: type[E]) -> E:
        try:
            if not isinstance(value, str):
                raise ValueError(value)
            return enum(value)
        except ValueError:
            self.fail(path, f"{value!r} is not one of {', '.join(e.value for e in enum)}")
            return next(iter(enum))

    def strings(self, value: object, path: str, pattern: re.Pattern[str] | None = None) -> tuple[str, ...]:
        if value is None:
            return ()
        if not isinstance(value, list):
            self.fail(path, "must be a list")
            return ()
        items = tuple(self.text(item, f"{path}[{i}]", pattern) for i, item in enumerate(value))
        if len(set(items)) != len(items):
            self.fail(path, "has duplicates")
        return items


def _credential_form(c: _Checker, schema: Mapping[str, Any]) -> None:
    """The panel turns the schema into a form of text fields, so every property must be a string."""
    properties = schema.get("properties", {})
    if not isinstance(properties, Mapping):
        c.fail("auth.credential_schema.properties", "must be a mapping")
        return
    for name, prop in properties.items():
        path = f"auth.credential_schema.properties.{name}"
        if not isinstance(prop, Mapping) or prop.get("type") != "string":
            c.fail(path, "must be a mapping with type: string (the panel form has text fields only)")
            continue
        if "(optional)" in str(prop.get("title", "")).lower():
            # The panel appends " (optional)" to every field not listed in `required` (E-05, U-26).
            c.fail(f"{path}.title", "must not say (optional); the panel marks optional fields itself")
        enum = prop.get("enum")
        if enum is not None and (
            not isinstance(enum, list) or not enum or not all(isinstance(v, str) and v for v in enum)
        ):
            c.fail(f"{path}.enum", "must be a non-empty list of strings")
        pattern = prop.get("pattern")
        if pattern is not None:
            try:
                re.compile(str(pattern))
            except re.error:
                c.fail(f"{path}.pattern", "is not a valid regular expression")
        secret_pattern = prop.get("secret_pattern")
        if secret_pattern is not None:
            _secret_pattern(c, f"{path}.secret_pattern", secret_pattern)
    required = schema.get("required", [])
    if not isinstance(required, list) or any(r not in properties for r in required):
        c.fail("auth.credential_schema.required", "must list properties of the schema")


def _secret_pattern(c: _Checker, path: str, raw: object) -> None:
    """The shape MCP refuses in a tool argument (P16.12): searched inside free text, so it is unanchored
    and never matches an empty string."""
    if not isinstance(raw, str) or not raw:
        c.fail(path, "must be a non-empty regular expression")
        return
    try:
        compiled = re.compile(raw)
    except re.error:
        c.fail(path, "is not a valid regular expression")
        return
    if raw.startswith("^") or raw.endswith("$"):
        c.fail(path, "must not be anchored (it is searched inside free text)")
    if compiled.search("") is not None:
        c.fail(path, "must not match an empty string")


_GUIDE_TITLE_MAX = 60


def _guides(c: _Checker, raw: object) -> tuple[GuideLink, ...]:
    """``auth.guides``: ``{title, url}`` items; the title is the panel's link text (P13.14), not a number."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        c.fail("auth.guides", "must be a list")
        return ()
    guides: list[GuideLink] = []
    for i, item in enumerate(raw):
        path = f"auth.guides[{i}]"
        m = c.mapping(item, path, {"title", "url"}) or {}
        title = c.text(m.get("title"), f"{path}.title")
        url = c.text(m.get("url"), f"{path}.url")
        if url and not url.startswith("https://"):
            c.fail(f"{path}.url", "must be an https URL")
        if len(title) > _GUIDE_TITLE_MAX:
            c.fail(f"{path}.title", f"must be at most {_GUIDE_TITLE_MAX} characters")
        if re.search(r"\bguide\s*\d|\(optional\)", title, re.IGNORECASE):
            c.fail(f"{path}.title", "must name where the link leads, not number it")
        guides.append(GuideLink(title=title, url=url))
    if len({g.url for g in guides}) != len(guides):
        c.fail("auth.guides", "has duplicates")
    return tuple(guides)


def _auth(c: _Checker, raw: object) -> AuthSpec:
    m = (
        c.mapping(
            raw,
            "auth",
            {"type"},
            {"credential_schema", "guides", "steps", "notice", "setup_minutes", "sign_in_field"},
        )
        or {}
    )
    kind = c.choice(m.get("type"), "auth.type", AuthType)
    schema = m.get("credential_schema", {})
    if not isinstance(schema, Mapping):
        c.fail("auth.credential_schema", "must be a JSON schema mapping")
        schema = {}
    elif kind is not AuthType.NONE and schema.get("type") != "object":
        c.fail("auth.credential_schema", "must be a JSON schema with type: object")
    elif kind is AuthType.NONE and schema:
        c.fail("auth.credential_schema", "must be empty when auth.type is none")
    else:
        _credential_form(c, schema)
    guides = _guides(c, m.get("guides"))
    if kind is not AuthType.NONE and not guides:
        c.fail("auth.guides", "must link at least one official setup guide")
    steps_raw = m.get("steps", [])
    steps: list[GuideStep] = []
    if not isinstance(steps_raw, list):
        c.fail("auth.steps", "must be a list")
    else:
        for i, item in enumerate(steps_raw):
            step = c.mapping(item, f"auth.steps[{i}]", {"text"}, {"url"}) or {}
            text = c.text(step.get("text"), f"auth.steps[{i}].text")
            url = step.get("url")
            if url is not None:
                url = c.text(url, f"auth.steps[{i}].url")
                if not url.startswith("https://"):
                    c.fail(f"auth.steps[{i}].url", "must be an https URL")
            steps.append(GuideStep(text=text, url=url))
    notice = m.get("notice")
    if notice is not None:
        notice = c.text(notice, "auth.notice")
    setup_minutes = c.optional_integer(m.get("setup_minutes"), "auth.setup_minutes", 1, 120)
    sign_in_field = _sign_in_field(c, kind, schema, m.get("sign_in_field"))
    return AuthSpec(
        type=kind,
        credential_schema=dict(schema),
        guides=guides,
        steps=tuple(steps),
        notice=notice,
        setup_minutes=setup_minutes,
        sign_in_field=sign_in_field,
    )


def _sign_in_field(c: _Checker, kind: AuthType, schema: object, raw: object) -> str | None:
    """The credential field the browser sign-in fills: required for ``oauth2_user``, absent otherwise.

    It must be an optional property of the credential form, so a saved connection without it reads
    "Needs sign-in" in the panel (P13.25) instead of "Connected".
    """
    if kind is not AuthType.OAUTH2_USER:
        if raw is not None:
            c.fail("auth.sign_in_field", "is only for auth.type oauth2_user")
        return None
    if raw is None:
        c.fail("auth.sign_in_field", "must name the credential field the sign-in fills")
        return None
    field = c.text(raw, "auth.sign_in_field")
    properties = schema.get("properties", {}) if isinstance(schema, Mapping) else {}
    required = schema.get("required", []) if isinstance(schema, Mapping) else []
    if not isinstance(properties, Mapping) or field not in properties:
        c.fail("auth.sign_in_field", "must be a property of auth.credential_schema")
    elif isinstance(required, list) and field in required:
        c.fail("auth.sign_in_field", "must not be required: the sign-in fills it after saving")
    return field


def _rate_limit(c: _Checker, raw: object) -> RateLimitSpec:
    m = (
        c.mapping(
            raw,
            "rate_limit",
            {"requests_per_second"},
            {"requests_per_hour", "quota_headers", "retry_after_headers", "max_inline_wait_seconds"},
        )
        or {}
    )
    retry_headers = c.strings(m.get("retry_after_headers", ["Retry-After"]), "rate_limit.retry_after_headers")
    for i, header in enumerate(retry_headers):
        if not _HEADER.match(header):
            c.fail(f"rate_limit.retry_after_headers[{i}]", f"{header!r} is not a header name")
    return RateLimitSpec(
        requests_per_second=c.number(m.get("requests_per_second"), "rate_limit.requests_per_second"),
        requests_per_hour=c.optional_integer(
            m.get("requests_per_hour"), "rate_limit.requests_per_hour", 1, 10_000_000
        ),
        quota_headers=c.strings(m.get("quota_headers"), "rate_limit.quota_headers", _HEADER),
        retry_after_headers=retry_headers,
        max_inline_wait=timedelta(
            seconds=c.integer(
                m.get("max_inline_wait_seconds", 60), "rate_limit.max_inline_wait_seconds", 0, 900
            )
        ),
    )


def _dispatch(c: _Checker, raw: object) -> BucketPolicy:
    """``dispatch`` (optional): the connection's job-start policy, defaulting to ``CONNECTOR_DISPATCH``."""
    if raw is None:
        return CONNECTOR_DISPATCH
    m = c.mapping(raw, "dispatch", set(), {"burst", "starts_per_minute", "max_concurrent"}) or {}
    default = CONNECTOR_DISPATCH
    burst = c.integer(m.get("burst", int(default.capacity)), "dispatch.burst", 1, 100)
    per_minute = c.number(
        m.get("starts_per_minute", default.refill_per_second * 60), "dispatch.starts_per_minute"
    )
    if per_minute > 600:
        c.fail("dispatch.starts_per_minute", "must be at most 600")
    concurrent = c.integer(m.get("max_concurrent", default.max_concurrent), "dispatch.max_concurrent", 1, 16)
    if c.problems:
        return default
    return BucketPolicy(capacity=float(burst), refill_per_second=per_minute / 60.0, max_concurrent=concurrent)


def _schedule(c: _Checker, raw: object, path: str) -> ScheduleSpec:
    m = (
        c.mapping(
            raw,
            path,
            {"every", "min_every"},
            {"publication_lag_days", "publication_time", "publication_tz", "publication_grace"},
        )
        or {}
    )
    every_text = c.text(m.get("every"), f"{path}.every")
    match = _EVERY.match(every_text)
    every = timedelta(hours=6)
    if every_text and match is None:
        c.fail(f"{path}.every", f"{every_text!r} must look like 30m, 6h or 1d")
    elif match is not None:
        every = timedelta(**{_UNITS[match.group(2)]: int(match.group(1))})
    lag = c.integer(m.get("publication_lag_days", 1), f"{path}.publication_lag_days", 0, 60)
    floor = _freshness_floor(c, m.get("min_every"), f"{path}.min_every", lag) if "min_every" in m else every
    published: time | None = None
    tz: str | None = None
    if "publication_time" in m or "publication_tz" in m:
        clock = c.text(m.get("publication_time"), f"{path}.publication_time", _HHMM)
        tz = c.text(m.get("publication_tz"), f"{path}.publication_tz")
        if _HHMM.match(clock):
            published = time(int(clock[:2]), int(clock[3:]))
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            c.fail(f"{path}.publication_tz", f"{tz!r} is not an IANA time zone")
    grace = timedelta(0)
    if "publication_grace" in m:
        grace_text = c.text(m.get("publication_grace"), f"{path}.publication_grace")
        grace_match = _EVERY.match(grace_text)
        if "publication_time" not in m:
            c.fail(f"{path}.publication_grace", "a publication grace needs a publication_time")
        if grace_match is None or grace_match.group(2) == "d":
            c.fail(f"{path}.publication_grace", f"{grace_text!r} must look like 30m or 4h")
        else:
            grace = timedelta(**{_UNITS[grace_match.group(2)]: int(grace_match.group(1))})
            if grace >= timedelta(days=1):
                c.fail(f"{path}.publication_grace", "a publication grace must be shorter than a day")
    return ScheduleSpec(
        every=every,
        min_every=floor,
        publication_lag_days=lag,
        publication_time=published,
        publication_tz=tz,
        publication_grace=grace,
    )


def _freshness_floor(c: _Checker, raw: object, path: str, publication_lag_days: int) -> timedelta:
    """``min_every`` (P11.56): from the source's publication cadence and quota; positive, at most 30 days,
    and at least a day for a stream the source publishes once a day (``publication_lag_days`` >= 1)."""
    text = c.text(raw, path)
    match = _EVERY.match(text)
    if match is None:
        if text:
            c.fail(path, f"{text!r} must look like 30m, 6h or 1d")
        return timedelta(days=1)
    floor = timedelta(**{_UNITS[match.group(2)]: int(match.group(1))})
    if floor > MAX_FRESHNESS_FLOOR:
        c.fail(path, "must be at most 30 days")
    if publication_lag_days >= 1 and floor < timedelta(days=1):
        c.fail(path, "must be at least 1d for a stream the source publishes once a day")
    return floor


def _replacement(c: _Checker, raw: object, path: str) -> ReplacementSpec:
    m = c.mapping(raw, path, {"mode"}, {"scope", "source_revision"}) or {}
    mode = c.choice(m.get("mode"), f"{path}.mode", ReplacementMode)
    scope = c.strings(m.get("scope"), f"{path}.scope", _LABEL)
    if mode is not ReplacementMode.APPEND and not scope:
        c.fail(f"{path}.scope", f"{mode.value} needs a scope or key (V-02)")
    if mode is ReplacementMode.APPEND and scope:
        c.fail(f"{path}.scope", "append takes no scope")
    revision = m.get("source_revision")
    if revision is not None:
        revision = c.text(revision, f"{path}.source_revision", _LABEL)
    return ReplacementSpec(mode=mode, scope=scope, source_revision=revision)


_STREAM_REQUIRED = {
    "name",
    "cursor",
    "max_window_days",
    "backfill_depth_days",
    "restatement_days",
    "replacement",
    "schedule",
    "retention_window_days",
}
_STREAM_OPTIONAL = {"attribution_lookback_days", "deep_reconcile", "caveats"}


def _stream(c: _Checker, raw: object, path: str) -> StreamSpec:
    m = c.mapping(raw, path, _STREAM_REQUIRED, _STREAM_OPTIONAL) or {}
    cursor = c.choice(m.get("cursor"), f"{path}.cursor", Cursor)
    window = c.integer(m.get("max_window_days"), f"{path}.max_window_days", 1)
    depth = c.integer(m.get("backfill_depth_days"), f"{path}.backfill_depth_days", 0)
    restatement = c.integer(m.get("restatement_days"), f"{path}.restatement_days", 0)
    retention = c.optional_integer(m.get("retention_window_days"), f"{path}.retention_window_days", 1)
    if retention is not None and depth > retention:
        c.fail(f"{path}.backfill_depth_days", "is deeper than retention_window_days")
    if depth and restatement > depth:
        c.fail(f"{path}.restatement_days", "is longer than backfill_depth_days")
    deep_raw = m.get("deep_reconcile", {"every_days": 30, "depth_days": 90})
    deep_map = c.mapping(deep_raw, f"{path}.deep_reconcile", {"every_days", "depth_days"}) or {}
    deep = DeepReconcileSpec(
        every_days=c.integer(deep_map.get("every_days", 30), f"{path}.deep_reconcile.every_days", 1),
        depth_days=c.integer(deep_map.get("depth_days", 90), f"{path}.deep_reconcile.depth_days", 1),
    )
    caveats = m.get("caveats", "")
    if not isinstance(caveats, str):
        c.fail(f"{path}.caveats", "must be a string")
        caveats = ""
    return StreamSpec(
        name=c.text(m.get("name"), f"{path}.name", _LABEL),
        cursor=cursor,
        max_window_days=window,
        backfill_depth_days=depth,
        restatement_days=restatement,
        replacement=_replacement(c, m.get("replacement"), f"{path}.replacement"),
        attribution_lookback_days=c.optional_integer(
            m.get("attribution_lookback_days"), f"{path}.attribution_lookback_days", 0
        ),
        deep_reconcile=deep,
        schedule=_schedule(c, m.get("schedule"), f"{path}.schedule"),
        retention_window_days=retention,
        caveats=caveats,
    )


_TOP_REQUIRED = {
    "id",
    "display_name",
    "category",
    "connection_level",
    "verification",
    "api_version",
    "auth",
    "egress_domains",
    "rate_limit",
    "streams",
}


def _egress_reasons(c: _Checker, raw: object, domains: set[str]) -> dict[str, str]:
    """P24.62 (U-05): every ``*.`` host states why it is allowed; a reason names only a listed host."""
    reasons: dict[str, str] = {}
    if raw is not None:
        if not isinstance(raw, Mapping):
            c.fail("egress_reasons", "must be a mapping of host to reason")
        else:
            for host, reason in raw.items():
                path = f"egress_reasons.{host}"
                if host not in domains:
                    c.fail(path, "names a host that is not in egress_domains")
                    continue
                reasons[str(host)] = c.text(reason, path).strip()
    for host in sorted(d for d in domains if d.startswith("*.") and d not in reasons):
        c.fail("egress_reasons", f"{host!r} is a wildcard host without a reason (U-05)")
    return dict(sorted(reasons.items()))


def parse_spec(raw: object, source: str = "connector.yaml", api_version: str | None = None) -> ConnectorSpec:
    """Validate a parsed declaration; ``api_version`` is the connector's T-08 constant to cross-check."""
    c = _Checker()
    m = c.mapping(raw, "connector", _TOP_REQUIRED, {"dispatch", "egress_reasons"}) or {}
    connector_id = c.text(m.get("id"), "id", _ID)
    if connector_id in {INTERNAL_SOURCE, "base", "registry"}:
        c.fail("id", f"{connector_id!r} is reserved")
    version = c.text(m.get("api_version"), "api_version")
    if api_version is not None and version != api_version:
        c.fail("api_version", f"{version!r} differs from the connector's API_VERSION {api_version!r} (T-08)")
    domains = c.strings(m.get("egress_domains"), "egress_domains", _DOMAIN)
    auth = _auth(c, m.get("auth"))
    if not domains and "egress_domains" in m:
        c.fail("egress_domains", "must list at least one domain (U-05)")
    reasons = _egress_reasons(c, m.get("egress_reasons"), set(domains))
    streams_raw = m.get("streams")
    streams: list[StreamSpec] = []
    if not isinstance(streams_raw, list) or not streams_raw:
        c.fail("streams", "must be a non-empty list")
    else:
        streams = [_stream(c, s, f"streams[{i}]") for i, s in enumerate(streams_raw)]
        names = [s.name for s in streams]
        for name in sorted({n for n in names if names.count(n) > 1}):
            c.fail("streams", f"duplicate stream name {name!r}")
    spec = ConnectorSpec(
        id=connector_id,
        display_name=c.text(m.get("display_name"), "display_name"),
        category=c.choice(m.get("category"), "category", Category),
        connection_level=c.choice(m.get("connection_level"), "connection_level", ConnectionLevel),
        verification=c.choice(m.get("verification"), "verification", Verification),
        api_version=version,
        auth=auth,
        egress_domains=frozenset(domains),
        rate_limit=_rate_limit(c, m.get("rate_limit")),
        streams=tuple(streams),
        dispatch=_dispatch(c, m.get("dispatch")),
        egress_reasons=reasons,
    )
    if c.problems:
        raise SpecError(source, list(dict.fromkeys(c.problems)))
    return spec


# P24.82: a connector instance loads its spec in ``__init__`` and the panel makes instances per request, so
# the parse of an unchanged file is reused (keyed by path, API version, mtime and size; the spec is frozen)
_SPEC_CACHE: dict[tuple[str, str | None, int, int], ConnectorSpec] = {}
_SPEC_CACHE_LOCK = threading.Lock()


def load_spec(path: Path, api_version: str | None = None) -> ConnectorSpec:
    """Read and validate ``connector.yaml`` (safe YAML only); an unchanged file is parsed once."""
    stat = path.stat()
    key = (str(path.resolve()), api_version, stat.st_mtime_ns, stat.st_size)
    with _SPEC_CACHE_LOCK:
        cached = _SPEC_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SpecError(str(path), [f"not valid YAML: {exc}"]) from exc
    spec = parse_spec(raw, str(path), api_version)
    with _SPEC_CACHE_LOCK:
        _SPEC_CACHE[key] = spec
    return spec
