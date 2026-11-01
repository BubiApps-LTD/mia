# SPDX-License-Identifier: AGPL-3.0-only

"""Published generations in ``state.sqlite``: the list and the atomic "current generation" pointer (T-01).

The writer (``mia.warehouse.generations``) publishes ``<data dir>/published/gen-<n>.duckdb`` and then calls
``record_and_switch``: the generation row and the pointer change in one SQLite transaction, so a reader
sees either the old generation or the new one, never a pointer to a file that is not complete. The query
worker's supervisor reads ``current`` and opens only that file (ADR-0022, ADR-0025). Pruned generations
keep their row with ``pruned_at`` set; ``n`` is never reused.

This module holds no DuckDB code: only the writer and the query worker import DuckDB (``sandbox:test``).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, func, select, update
from sqlalchemy.dialects.sqlite import insert

from mia.state.schema import current_generation, generations

PUBLISHED_DIR: Final = "published"
"""Folder of the published generations inside the data folder."""


def generation_file(n: int) -> str:
    return f"gen-{n}.duckdb"


@dataclass(frozen=True)
class Generation:
    n: int
    file: str
    size_bytes: int
    published_at: datetime
    pruned_at: datetime | None

    def path(self, data_dir: Path) -> Path:
        return data_dir / PUBLISHED_DIR / self.file


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


class GenerationStore:
    """The generation rows and the pointer; every write is one transaction."""

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def engine(self) -> Engine:
        return self._engine

    def next_number(self) -> int:
        """One above the highest generation ever recorded (numbers are never reused)."""
        with self._engine.connect() as conn:
            top = conn.execute(select(func.max(generations.c.n))).scalar()
        return int(top or 0) + 1

    def record_and_switch(self, n: int, size_bytes: int) -> Generation:
        """Record generation ``n`` (already renamed into place) and point ``current`` at it atomically."""
        now = _iso(self._clock())
        with self._engine.begin() as conn:
            conn.execute(
                generations.insert().values(
                    n=n, file=generation_file(n), size_bytes=size_bytes, published_at=now
                )
            )
            stmt = insert(current_generation).values(id=1, n=n, switched_at=now)
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[current_generation.c.id],
                    set_={"n": stmt.excluded.n, "switched_at": stmt.excluded.switched_at},
                )
            )
        return Generation(n, generation_file(n), size_bytes, _when(now), None)

    def current(self) -> Generation | None:
        query = select(generations).join(current_generation, current_generation.c.n == generations.c.n)
        with self._engine.connect() as conn:
            row = conn.execute(query).mappings().first()
        return None if row is None else self._generation(row)

    def live(self) -> list[Generation]:
        """Generations whose file has not been pruned, newest first."""
        query = select(generations).where(generations.c.pruned_at.is_(None)).order_by(generations.c.n.desc())
        with self._engine.connect() as conn:
            return [self._generation(r) for r in conn.execute(query).mappings()]

    def mark_pruned(self, n: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(generations).where(generations.c.n == n).values(pruned_at=_iso(self._clock()))
            )

    @staticmethod
    def _generation(row: object) -> Generation:
        m = dict(row)  # type: ignore[call-overload]
        pruned = m["pruned_at"]
        return Generation(
            int(m["n"]), str(m["file"]), int(m["size_bytes"]), _when(m["published_at"]),
            None if pruned is None else _when(pruned),
        )  # fmt: skip
