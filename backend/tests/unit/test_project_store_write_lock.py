# SPDX-License-Identifier: AGPL-3.0-only

"""A project-model change that reads before it writes waits for another writer (P17 review r1).

K2 met ``sqlite3.OperationalError: database is locked`` in ``ProjectStore.bind`` while the service's
background loops wrote ``state.sqlite``: a deferred transaction reads from a WAL snapshot, and when another
connection commits before its first write, that write fails with ``SQLITE_BUSY_SNAPSHOT`` at once (no busy
wait helps). ``ProjectStore`` now begins its write transactions ``IMMEDIATE`` (``mia.state.db.immediate``).
"""

import threading
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Connection

from mia.state import open_state
from mia.state.projects import ProjectStore
from mia.state.settings import get_setting, set_setting


def test_bind_waits_for_a_writer_that_commits_after_its_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = open_state(tmp_path / "state.sqlite")
    other = open_state(tmp_path / "state.sqlite")  # the service's loops: another connection
    try:
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id="prj-alpha")
        store.add_connection("conn-asc-a", source="app_store_connect", level="account", display_name="ASC")
        original = ProjectStore._check_owner
        writes: list[threading.Thread] = []

        def check_then_other_commits(conn: Connection, *args: Any) -> Any:
            result = original(conn, *args)  # the bind's transaction has read
            writer = threading.Thread(target=set_setting, args=(other, "test.other_writer", 1), daemon=True)
            writer.start()
            writer.join(timeout=1.0)  # commits now unless the bind holds the write lock
            writes.append(writer)
            return result

        monkeypatch.setattr(ProjectStore, "_check_owner", staticmethod(check_then_other_commits))
        store.bind("prj-alpha", "conn-asc-a", "store_app", "1500000001")
        for writer in writes:
            writer.join(timeout=10)
        assert [b.selector_value for b in store.snapshot().bindings] == ["1500000001"]
        assert get_setting(engine, "test.other_writer") == 1  # the other writer waited, then committed
    finally:
        engine.dispose()
        other.dispose()
