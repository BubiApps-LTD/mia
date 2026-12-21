# SPDX-License-Identifier: AGPL-3.0-only

"""A manual pull ("Sync now", ``sync_request``) waits for another writer (P17.32).

``scn_mcp_only_setup`` met ``sqlite3.OperationalError: database is locked`` in ``JobQueue.enqueue_manual``
while the scheduler wrote ``state.sqlite``: the method reads the stream's active job, then inserts or promotes
it. A deferred transaction reads from a WAL snapshot, and when another connection commits before its first
write, that write fails with ``SQLITE_BUSY_SNAPSHOT`` at once (no busy wait helps). ``enqueue_manual`` now
begins ``IMMEDIATE`` (``mia.state.db.immediate``).
"""

import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import event

from mia.scheduler import JobQueue
from mia.state import open_state
from mia.state.settings import get_setting, set_setting

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


def test_enqueue_manual_waits_for_a_writer_that_commits_after_its_read(tmp_path: Path) -> None:
    engine = open_state(tmp_path / "state.sqlite")
    other = open_state(tmp_path / "state.sqlite")  # the scheduler's loop: another connection
    writes: list[threading.Thread] = []

    def after_read(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if writes or not statement.lstrip().upper().startswith("SELECT") or "FROM jobs" not in statement:
            return
        writer = threading.Thread(target=set_setting, args=(other, "test.other_writer", 1), daemon=True)
        writer.start()
        writer.join(timeout=1.0)  # commits now unless the enqueue holds the write lock
        writes.append(writer)

    try:
        event.listen(engine, "after_cursor_execute", after_read)
        queued = JobQueue(engine).enqueue_manual("conn-rc", "customers", NOW, requested_by="mcp:tok")
        event.remove(engine, "after_cursor_execute", after_read)
        for writer in writes:
            writer.join(timeout=10)
        assert writes, "the read did not run"
        assert queued.state == "queued"
        assert [j.stream for j in JobQueue(engine).jobs()] == ["customers"]
        assert get_setting(engine, "test.other_writer") == 1  # the other writer waited, then committed
    finally:
        engine.dispose()
        other.dispose()
