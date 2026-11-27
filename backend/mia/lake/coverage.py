# SPDX-License-Identifier: AGPL-3.0-only

"""Which ``source_date`` days the lake holds per connection and stream: the gap scan's ``Coverage`` (V-06).

A day is covered when a complete pull's window contains it, whatever its row count: an empty pull is an
explicit "no rows that day" (V-02), not a gap. The scheduler names a stream by connection ID; the lake by
source and account, so ``LakeCoverage`` maps each connection to its source and the accounts it pulls. With
accounts given, a day is covered only when every one of them holds it; without, any account's pull counts.
The records are read from the manifest on every call (write-once, so a newer read only adds pulls), unless
an ``index`` is given: one gap scan reads the index once and shares it across its streams (P11.35), so the
coverage is the one the scan's start saw.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from mia.lake.manifest import LakeIndex

__all__ = ["ConnectionLake", "LakeCoverage"]


@dataclass(frozen=True)
class ConnectionLake:
    source: str
    accounts: Sequence[str] = ()


class LakeCoverage:
    def __init__(
        self, lake: Path, connections: Mapping[str, ConnectionLake], *, index: LakeIndex | None = None
    ) -> None:
        self._lake = lake
        self._connections = dict(connections)
        self._index = index

    def covered_days(self, source_id: str, stream: str) -> set[date]:
        target = self._connections.get(source_id)
        if target is None:
            return set()
        per_account: dict[str, set[date]] = {}
        index = self._index if self._index is not None else LakeIndex.read(self._lake)
        for record in index.pulls:
            if record.source != target.source or record.stream != stream or not record.complete:
                continue
            if record.window_start is None or record.window_end is None:
                continue
            days = per_account.setdefault(record.account_id, set())
            day = record.window_start
            while day <= record.window_end:
                days.add(day)
                day += timedelta(days=1)
        if not target.accounts:
            return set().union(*per_account.values())
        held = [per_account.get(a, set()) for a in target.accounts]
        return set.intersection(*held)
