# SPDX-License-Identifier: AGPL-3.0-only

"""Writer side of the published generations (T-01, ADR-0022, ADR-0025).

The writer process is the only owner of ``mia.duckdb``; the query worker cannot open it, not even
``READ_ONLY``, while the writer holds the file lock. After a warehouse run the writer therefore publishes a
consistent read-only copy, ``<data dir>/published/gen-<n>.duckdb``:

1. ``ATTACH`` a hidden partial file ``.gen-<n>.duckdb.partial`` and ``COPY FROM DATABASE`` into it from a
   transaction snapshot on its own cursor, so warehouse writes keep running during the copy (MVCC);
2. ``DETACH``, fsync the file, rename it to ``gen-<n>.duckdb`` and fsync the folder;
3. record the generation and switch the pointer in ``state.sqlite`` in one transaction
   (``mia.state.generations.GenerationStore``).

At most one publish runs at a time; a publish requested while one runs is coalesced into one more publish
after it. After every publish, generations beyond the newest ``keep`` (default 2) are deleted unless the
pointer names them or a query worker still has them open (``in_use``).
"""

import os
import threading
from collections.abc import Callable, Collection
from contextlib import ExitStack
from pathlib import Path
from typing import Final

import duckdb

from mia.lake.barrier import publishing
from mia.state.generations import PUBLISHED_DIR, Generation, GenerationStore, generation_file
from mia.state.settings import MODELS_DIGEST_KEY, set_setting
from mia.warehouse.graph import models_digest

KEEP: Final = 2


def _sql_str(value: str | Path) -> str:
    """A SQL string literal (paths in ``ATTACH`` cannot be bound as parameters)."""
    return "'" + str(value).replace("'", "''") + "'"


def _fsync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _number(path: Path) -> int | None:
    stem = path.name.removeprefix("gen-").removesuffix(".duckdb")
    return int(stem) if stem.isdigit() else None


class GenerationPublisher:
    """Publishes generations of the writer's connection ``conn`` and prunes old ones."""

    def __init__(
        self,
        conn: duckdb.DuckDBPyConnection,
        data_dir: Path,
        store: GenerationStore,
        *,
        keep: int = KEEP,
        in_use: Callable[[], Collection[Path]] = frozenset,
    ) -> None:
        if keep < 1:
            raise ValueError("keep must be at least 1")
        self._conn = conn
        self._data_dir = data_dir
        self.published = data_dir / PUBLISHED_DIR
        self.published.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._store = store
        self._keep = keep
        self._in_use = in_use
        self._guard = threading.Lock()
        self._running = False
        self._pending = False
        self.publishes = 0
        """Number of generations this publisher has written (coalesced requests do not count)."""

    def publish(self) -> Generation | None:
        """Publish a generation and prune; ``None`` if coalesced into a publish already running."""
        with self._guard:
            if self._running:
                self._pending = True
                return None
            self._running = True
        try:
            while True:
                with self._guard:
                    self._pending = False
                generation = self._publish_once()
                with self._guard:
                    if not self._pending:
                        self._running = False
                        break
        except BaseException:
            with self._guard:
                self._running = False
            raise
        self.prune()
        return generation

    def prune(self) -> list[Generation]:
        """Delete generations beyond the newest ``keep``, except the current one and those in use."""
        busy = {Path(p).resolve() for p in self._in_use()}
        deleted = []
        with publishing(self._data_dir):  # P10.05: a backup snapshot pins the current generation first
            current = self._store.current()
            for generation in self._store.live()[self._keep :]:
                path = generation.path(self._data_dir)
                if (current is not None and generation.n == current.n) or path.resolve() in busy:
                    continue
                path.unlink(missing_ok=True)
                path.with_name(path.name + ".wal").unlink(missing_ok=True)
                self._store.mark_pruned(generation.n)
                deleted.append(generation)
        return deleted

    # -------------------------------------------------------------------------------------------------------

    def _next_number(self) -> int:
        # A file renamed into place by a publish that crashed before its pointer switch is never reused.
        on_disk = (_number(p) for p in self.published.glob("gen-*.duckdb"))
        return max([self._store.next_number(), *(n + 1 for n in on_disk if n is not None)])

    def _publish_once(self) -> Generation:
        n = self._next_number()
        final = self.published / generation_file(n)
        partial = self.published / f".{final.name}.partial"
        leftovers = (partial, partial.with_name(partial.name + ".wal"))
        for leftover in leftovers:
            leftover.unlink(missing_ok=True)
        cur = self._conn.cursor()
        guard = ExitStack()  # P10.05: the rename and the pointer switch land on one side of a backup snapshot
        try:
            row = cur.execute("SELECT current_database()").fetchone()
            if row is None:  # pragma: no cover - current_database() always returns a row
                raise RuntimeError("the writer connection has no database")
            source, alias = str(row[0]), f"mia_gen_{n}"
            cur.execute(f"ATTACH {_sql_str(partial)} AS {alias}")
            try:
                # Identifiers are ours: the writer's catalog name and a generated alias.
                cur.execute(f'COPY FROM DATABASE "{source}" TO {alias}')
            finally:
                cur.execute(f"DETACH {alias}")
            _fsync(partial)
            guard.enter_context(publishing(self._data_dir))
            os.replace(partial, final)
            _fsync(self.published)
        except BaseException:
            guard.close()
            for leftover in leftovers:
                leftover.unlink(missing_ok=True)
            raise
        finally:
            cur.close()
        with guard:
            generation = self._store.record_and_switch(n, final.stat().st_size)
        self.publishes += 1
        return generation


def publish_warehouse(warehouse: Path, data_dir: Path, store: GenerationStore) -> Generation:
    """Publish the warehouse file ``warehouse`` as the next generation and switch the pointer to it.

    For a process that writes ``mia.duckdb`` outside the writer loop (``mia rebuild-warehouse``): it opens
    the file as its writer for the copy, so it fails while another process holds the file (T-01). Without a
    published generation the query worker has nothing to read and every MCP data tool answers "no data".
    """
    with duckdb.connect(str(warehouse)) as conn:
        generation = GenerationPublisher(conn, data_dir, store).publish()
    if generation is None:  # pragma: no cover - a fresh publisher never coalesces
        raise RuntimeError("the publish was coalesced into another publish")
    # P10.06: the model version this generation was built with; a startup after an upgrade that changed
    # the models rebuilds in the background (mia.upgrade.models_changed).
    set_setting(store.engine, MODELS_DIGEST_KEY, models_digest())
    return generation
