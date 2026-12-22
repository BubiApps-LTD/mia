# SPDX-License-Identifier: AGPL-3.0-only

"""The demo window (P20.06, ADR-0059): which dates the demo covers.

By default the window ends **yesterday (UTC)** and covers ``months`` calendar months before it: the start is
the end minus ``months`` months plus one day, a missing day of month clamped to that month's last day (end
2026-12-20 -> start 2025-12-21; end 2028-02-29 -> start 2027-03-01), so the first and last months are
usually partial. ``mia demo --end`` and ``setup_step(step="mode", mode="demo", end=...)`` pin the end with
the same validation and the same refusal texts (R-MCP). The window is fixed at the first load and kept in
the ``setup.demo`` setting (``mia.state.setup``); a later load reuses it, so it writes nothing new (V-08).
"""

import calendar
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Final

__all__ = [
    "EARLIEST_END",
    "END_EARLY",
    "END_NOT_A_DATE",
    "END_NOT_BEFORE_TODAY",
    "LEGACY_WINDOW",
    "SEED_FIXED",
    "WINDOW_FIXED",
    "DemoWindowError",
    "default_end",
    "parse_end",
    "pull_ceiling",
    "window_start",
]

EARLIEST_END: Final = date(2000, 1, 1)
LEGACY_WINDOW: Final = (date(2025, 10, 1), date(2026, 9, 30))
"""The fixed window of every demo written before P20.06; a folder that holds one keeps it (P20 review r1)."""
END_NOT_A_DATE: Final = "--end must be a date written YYYY-MM-DD"
END_NOT_BEFORE_TODAY: Final = "--end must be before today (UTC)"
END_EARLY: Final = "--end must be on or after 2000-01-01"
WINDOW_FIXED: Final = "the demo window is fixed at the first load"
SEED_FIXED: Final = "the demo seed is fixed at the first load"
_ISO_DAY: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)


class DemoWindowError(ValueError):
    """An ``end`` (or a ``--seed`` other than the stored one) refused; the message is the text the CLI and MCP
    both show."""


def default_end(now: datetime) -> date:
    """Yesterday in UTC, seen from ``now`` (an aware datetime)."""
    return now.astimezone(UTC).date() - timedelta(days=1)


def window_start(end: date, months: int) -> date:
    """The first day of a ``months``-month window that ends on ``end`` (inclusive)."""
    if months < 1:
        raise ValueError("months must be at least 1")
    total = end.year * 12 + (end.month - 1) - months
    year, month = divmod(total, 12)
    month += 1
    day = min(end.day, calendar.monthrange(year, month)[1])
    return date(year, month, day) + timedelta(days=1)


def pull_ceiling(end: date) -> datetime:
    """No demo pull lies after this moment: the start of the day after the window, 00:00 UTC."""
    return datetime.combine(end + timedelta(days=1), time(0), tzinfo=UTC)


def parse_end(text: str, today: date) -> date:
    """``--end`` / ``end``: ASCII ``YYYY-MM-DD``, on or after 2000-01-01 and before ``today`` (UTC)."""
    if not _ISO_DAY.fullmatch(text):
        raise DemoWindowError(END_NOT_A_DATE)
    try:
        end = date.fromisoformat(text)
    except ValueError:
        raise DemoWindowError(END_NOT_A_DATE) from None
    if end >= today:
        raise DemoWindowError(END_NOT_BEFORE_TODAY)
    if end < EARLIEST_END:
        raise DemoWindowError(END_EARLY)
    return end
