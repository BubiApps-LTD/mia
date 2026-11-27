# SPDX-License-Identifier: AGPL-3.0-only

"""C-08 Google Ads history (docs/connectors/google-ads.md): ``change_event`` and the attribution lookback.

- **Change history:** Google keeps ``change_event`` for 30 days, a few minutes behind, without Google Ads
  Editor changes. A query must filter ``change_event.change_date_time`` and carry a ``LIMIT`` (at most
  10,000), so a day window is read in time order and continued from the last change time it returned while
  a page comes back full (a change seen twice is kept once, by its resource name). ``change_date_time`` is
  in the account's time zone: ``source_date`` is that day and ``effective_at`` the UTC moment (V-03).
  One raw row per change and changed field (``changed_fields`` paths, snake_case), with the field's old and
  new value as Google reports them in ``old_resource``/``new_resource`` (a string as is, anything else as
  compact JSON; NULL when the resource does not carry it). A change without changed fields is one row with
  a NULL field. Changes of a campaign that is not an App campaign are dropped; account-level changes (no
  campaign, e.g. an asset) are kept.
- **The 30-day limit (P11.42):** a window is clamped when it is read, in the account's time zone: it starts
  at the first account day that lies wholly after local now - 30 days + 10 minutes (a partly served day is
  left out, so its newer pull never replaces it with fewer changes) and ends at local now (today up to now
  stays in the scheduled pull, and a day after local today is never asked for). The pull records the
  clamped window; a window wholly outside is not read at all.
- **Attribution lookback:** the longest ``click_through_lookback_window_days`` of the account's conversion
  actions that are not removed, at most Google's 90 days; the declared value when no action reports one.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pyarrow as pa

from mia.connectors.base import BadResponse
from mia.connectors.google_ads.gaql import as_json, last_id, pick, required, schema_of, text

CHANGE_EVENTS_STREAM: Final = "change_events"
CHANGE_EVENT_LIMIT: Final = 10_000
"""Google's largest ``LIMIT`` of a ``change_event`` query."""
CHANGE_EVENT_RETENTION: Final = timedelta(days=30)
"""How far back Google serves ``change_event``: a lower bound older than this is refused with HTTP 400."""
CHANGE_EVENT_MARGIN: Final = timedelta(minutes=10)
"""Kept clear of the 30-day edge, so a query sent a few minutes after it is built is still inside it."""
MAX_LOOKBACK_DAYS: Final = 90
"""Google's longest click-through conversion window."""

CHANGE_EVENT_FIELDS: Final = (
    "change_event.resource_name",
    "change_event.change_date_time",
    "change_event.change_resource_type",
    "change_event.change_resource_name",
    "change_event.client_type",
    "change_event.user_email",
    "change_event.resource_change_operation",
    "change_event.changed_fields",
    "change_event.old_resource",
    "change_event.new_resource",
    "change_event.campaign",
    "change_event.ad_group",
)

TS: Final = pa.timestamp("us", tz="UTC")
CHANGE_EVENTS_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("change_event_id", pa.string(), False),
        ("change_date_time", pa.string(), False),
        ("effective_at", TS, False),
        ("resource_type", pa.string(), True),
        ("resource_name", pa.string(), True),
        ("operation", pa.string(), True),
        ("client_type", pa.string(), True),
        ("user_email", pa.string(), True),
        ("campaign_id", pa.string(), True),
        ("ad_group_id", pa.string(), True),
        ("field", pa.string(), True),
        ("old_value", pa.string(), True),
        ("new_value", pa.string(), True),
    ]
)
"""The raw ``change_events`` pull: one row per change event and changed field."""

_MOMENT: Final = re.compile(r"\A(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})(\.\d{1,6})?\Z")
_UPPER: Final = re.compile(r"(?<!^)(?=[A-Z])")

Row = dict[str, Any]


def change_event_query(first: datetime, end: datetime, limit: int = CHANGE_EVENT_LIMIT) -> str:
    """Changes from ``first`` (inclusive) to ``end`` (exclusive), local account times, oldest first."""
    since, until = (m.strftime("%Y-%m-%d %H:%M:%S.%f") for m in (first, end))
    return (
        f"SELECT {', '.join(CHANGE_EVENT_FIELDS)} FROM change_event "  # noqa: S608 - GAQL of fixed fields
        f"WHERE change_event.change_date_time >= '{since}' AND change_event.change_date_time < '{until}' "
        f"ORDER BY change_event.change_date_time LIMIT {limit}"
    )


def day_start(day: date) -> datetime:
    return datetime(day.year, day.month, day.day)  # noqa: DTZ001 - a local account time, see change_event_query


def local_moment(value: str) -> datetime:
    """``2026-01-05 09:30:00.123456`` (the account's local time) → a naive datetime."""
    match = _MOMENT.match(value)
    if match is None:
        raise BadResponse(f"change_event.change_date_time {value!r} is not 'YYYY-MM-DD HH:MM:SS[.ffffff]'")
    try:
        return datetime.fromisoformat(
            f"{match.group(1)}T{match.group(2)}{(match.group(3) or '.').ljust(7, '0')}"
        )
    except ValueError:
        raise BadResponse(f"change_event.change_date_time {value!r} is not a calendar time") from None


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise BadResponse(f"customer.time_zone {name!r} is not an IANA time zone") from None


def _snake(path: str) -> str:
    return ".".join(_UPPER.sub("_", part).lower() for part in path.split("."))


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def changed_paths(value: object) -> list[str]:
    """``changed_fields`` (a FieldMask: ``"status,targetCpa.targetCpaMicros"`` in REST JSON) → snake paths."""
    if value is None or value == "":
        return []
    if isinstance(value, Mapping):
        value = value.get("paths") or []
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
        raise BadResponse("change_event.changed_fields is not a field mask")
    return sorted({_snake(p.strip()) for p in value if p.strip()})


def _resource(container: object, resource_type: str | None) -> Mapping[str, Any] | None:
    """The changed resource inside ``old_resource``/``new_resource`` (one field of ChangeEventResource)."""
    if not isinstance(container, Mapping) or not container:
        return None
    key = _camel(resource_type.lower()) if resource_type else None
    found = container.get(key) if key is not None else None
    if found is None and len(container) == 1:
        found = next(iter(container.values()))
    if found is not None and not isinstance(found, Mapping):
        raise BadResponse(f"change_event resource {key} is not an object")
    return found


def _value(resource: Mapping[str, Any] | None, path: str) -> str | None:
    value: Any = resource
    for part in path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(_camel(part))
    if value is None:
        return None
    return value if isinstance(value, str) else as_json(value)


def change_rows(result: Mapping[str, Any], tz_name: str, app_campaigns: Collection[str] | None) -> list[Row]:
    """The raw rows of one ``change_event`` result; none for a change of a campaign that is not an App one."""
    campaign = last_id(text(result, "change_event.campaign"))
    if campaign is not None and app_campaigns is not None and campaign not in app_campaigns:
        return []
    when = required(result, "change_event.change_date_time")
    local = local_moment(when)
    resource_type = text(result, "change_event.change_resource_type")
    old = _resource(pick(result, "change_event.old_resource"), resource_type)
    new = _resource(pick(result, "change_event.new_resource"), resource_type)
    base = {
        "source_date": local.date(),
        "source_tz": tz_name,
        "change_event_id": required(result, "change_event.resource_name"),
        "change_date_time": when,
        "effective_at": local.replace(tzinfo=zone(tz_name)).astimezone(UTC),
        "resource_type": resource_type,
        "resource_name": text(result, "change_event.change_resource_name"),
        "operation": text(result, "change_event.resource_change_operation"),
        "client_type": text(result, "change_event.client_type"),
        "user_email": text(result, "change_event.user_email"),
        "campaign_id": campaign,
        "ad_group_id": last_id(text(result, "change_event.ad_group")),
    }
    paths = changed_paths(pick(result, "change_event.changed_fields"))
    if not paths:
        return [{**base, "field": None, "old_value": None, "new_value": None}]
    return [
        {**base, "field": path, "old_value": _value(old, path), "new_value": _value(new, path)}
        for path in paths
    ]


def sort_rows(rows: list[Row]) -> list[Row]:
    return sorted(rows, key=lambda r: (r["effective_at"], r["change_event_id"], r["field"] or ""))


def window_end(last: date) -> datetime:
    return day_start(last + timedelta(days=1))


def local_now(now: datetime, tz_name: str) -> datetime:
    """The aware moment ``now`` as the account's naive local time (``change_date_time``'s frame)."""
    return now.astimezone(zone(tz_name)).replace(tzinfo=None)


def change_window(start: date, end: date, now: datetime, tz_name: str) -> tuple[date, date] | None:
    """The account days of ``[start, end]`` Google still serves in full at ``now``, up to local today;
    None when none is left (P11.42).

    The edge is local now - 30 days + 10 minutes, counted on the wall clock and in elapsed time (a DST change
    inside the 30 days moves them an hour apart), whichever is later. A window that starts after local today
    (a UTC date ahead of the account's, west of UTC) starts at local today, so today's changes are read."""
    now_local = local_now(now, tz_name)
    elapsed = local_now(now - CHANGE_EVENT_RETENTION + CHANGE_EVENT_MARGIN, tz_name)
    oldest = max(now_local - CHANGE_EVENT_RETENTION + CHANGE_EVENT_MARGIN, elapsed)
    first_full = oldest.date() if oldest == day_start(oldest.date()) else oldest.date() + timedelta(days=1)
    today = now_local.date()
    first, last = max(min(start, today), first_full), min(end, today)
    return (first, last) if first <= last else None


def change_bounds(first: date, last: date, now_local: datetime) -> tuple[datetime, datetime]:
    """The GAQL bounds of the clamped account days ``[first, last]``: never after local now."""
    return day_start(first), min(window_end(last), now_local)


def lookback_days(actions: Sequence[Mapping[str, Any]], declared: int) -> int:
    """The attribution maturity window: the longest click-through window of the actions not removed."""
    windows = [
        int(a["click_through_lookback_window_days"])
        for a in actions
        if a.get("status") != "REMOVED" and a.get("click_through_lookback_window_days") is not None
    ]
    return min(max(windows), MAX_LOOKBACK_DAYS) if windows else declared
