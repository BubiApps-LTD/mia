# SPDX-License-Identifier: AGPL-3.0-only

"""Pull windows (blueprint §9.2 step 2).

The window of an incremental pull is ``[last_successful_end - restatement_days, today]`` clipped to the
source's history depth, split into consecutive ``max_window_days`` chunks without gaps or overlaps.
"""

from datetime import date, timedelta


def split_window(start: date, end: date, max_days: int) -> list[tuple[date, date]]:
    """Inclusive chunks of at most ``max_days`` covering ``[start, end]``, oldest first."""
    if max_days < 1:
        raise ValueError("max_days must be at least 1")
    if end < start:
        raise ValueError(f"window end {end} is before its start {start}")
    chunks: list[tuple[date, date]] = []
    cur = start
    while cur <= end:
        last = min(cur + timedelta(days=max_days - 1), end)
        chunks.append((cur, last))
        cur = last + timedelta(days=1)
    return chunks


def backfill_windows(start: date, end: date, max_days: int) -> list[tuple[date, date]]:
    """Inclusive chunks of at most ``max_days`` covering ``[start, end]``, **newest first** and aligned to
    ``end``: the first chunk is the newest ``max_days`` days (a new user sees the last month first, then
    history fills in backward; blueprint §9.2 step 6)."""
    if max_days < 1:
        raise ValueError("max_days must be at least 1")
    if end < start:
        raise ValueError(f"window end {end} is before its start {start}")
    chunks: list[tuple[date, date]] = []
    cur = end
    while cur >= start:
        first = max(cur - timedelta(days=max_days - 1), start)
        chunks.append((first, cur))
        cur = first - timedelta(days=1)
    return chunks


def pull_window(
    last_successful_end: date | None,
    *,
    restatement_days: int,
    backfill_depth_days: int,
    today: date,
    publication_lag_days: int = 0,
) -> tuple[date, date] | None:
    """The window an incremental pull re-reads, or ``None`` when nothing is published yet.

    A stream that never pulled starts at ``today`` (history is backfilled separately, newest first);
    the restatement window re-reads days the source may still change; nothing older than the source's
    history depth is requested.
    """
    if restatement_days < 0 or backfill_depth_days < 0 or publication_lag_days < 0:
        raise ValueError("window parameters must not be negative")
    newest = today - timedelta(days=publication_lag_days)
    oldest_allowed = today - timedelta(days=backfill_depth_days)
    start = newest if last_successful_end is None else last_successful_end - timedelta(days=restatement_days)
    start = max(start, oldest_allowed)
    if start > newest:
        return None
    return start, newest


def attribution_window(
    lookback_days: int,
    *,
    restatement_days: int,
    backfill_depth_days: int,
    today: date,
) -> tuple[date, date] | None:
    """The older days an attribution window still matures: ``[today - lookback, today - restatement - 1]``.

    The restatement window (publication delay) already re-reads the newest days on every pull; the days
    before it keep changing until the source's attribution (conversion) window closes, so they are read again
    separately (blueprint §9.1: publication delay ≠ attribution maturity). ``None`` when the attribution
    window is not longer than the restatement window.
    """
    if lookback_days < 0 or restatement_days < 0 or backfill_depth_days < 0:
        raise ValueError("window parameters must not be negative")
    end = today - timedelta(days=restatement_days + 1)
    start = max(today - timedelta(days=lookback_days), today - timedelta(days=backfill_depth_days))
    return None if start > end else (start, end)


def deep_reconcile_window(
    last_reconciled: date | None,
    *,
    every_days: int,
    depth_days: int,
    backfill_depth_days: int,
    today: date,
    publication_lag_days: int = 0,
) -> tuple[date, date] | None:
    """The window of a deep reconciliation when one is due, else ``None`` (blueprint §9.1 ``deep_reconcile``).

    It is due when none ran yet or the last one is ``every_days`` or more ago, and re-reads the last
    ``depth_days`` (clipped to the history depth) up to the newest published day; the newest pull of a day
    replaces it, so a difference becomes a new revision.
    """
    if every_days < 1 or depth_days < 1:
        raise ValueError("deep reconciliation needs a positive interval and depth")
    if last_reconciled is not None and (today - last_reconciled).days < every_days:
        return None
    newest = today - timedelta(days=publication_lag_days)
    start = max(today - timedelta(days=depth_days), today - timedelta(days=backfill_depth_days))
    return None if start > newest else (start, newest)
