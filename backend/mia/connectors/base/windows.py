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
