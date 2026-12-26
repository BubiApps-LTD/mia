# SPDX-License-Identifier: AGPL-3.0-only

"""Issuing and revoking an MCP token wait for another writer (P20 review r1).

K2 met ``sqlite3.OperationalError: database is locked`` on ``INSERT INTO mcp_tokens`` in
``test_a_pasted_secret_is_refused_and_never_audited`` while the service's background loops wrote
``state.sqlite``: ``TokenStore.create`` reads the projects and ``TokenStore.revoke`` reads the token before
they write, so a deferred transaction whose WAL snapshot another connection overtook fails at once with
``SQLITE_BUSY_SNAPSHOT``. Both now begin ``IMMEDIATE`` (``mia.state.db.immediate``).
"""

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, event

from mia.mcp.tokens import TokenStore
from mia.state import open_state
from mia.state.projects import ProjectStore
from mia.state.settings import get_setting, set_setting


def _other_commits_after(engine: Engine, other: Engine, marker: str) -> Callable[[], None]:
    """After the first statement containing ``marker``, another connection writes and commits (or waits)."""
    writers: list[threading.Thread] = []

    def after(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        if writers or marker not in statement:
            return
        writer = threading.Thread(target=set_setting, args=(other, "test.other_writer", 1), daemon=True)
        writers.append(writer)
        writer.start()
        writer.join(timeout=1.0)  # commits now unless the token transaction holds the write lock

    event.listen(engine, "after_cursor_execute", after)

    def finish() -> None:
        event.remove(engine, "after_cursor_execute", after)
        for writer in writers:
            writer.join(timeout=10)
        assert writers, f"no statement read {marker!r}"

    return finish


def test_create_waits_for_a_writer_that_commits_after_its_project_check(tmp_path: Path) -> None:
    engine = open_state(tmp_path / "state.sqlite")
    other = open_state(tmp_path / "state.sqlite")  # the service's loops: another connection
    try:
        ProjectStore(engine).create_project("Alpha", project_id="prj-a")
        finish = _other_commits_after(engine, other, "FROM projects")
        issued = TokenStore(engine).create("agent", scopes=["read"], projects=["prj-a"])
        finish()
        assert [t.token_id for t in TokenStore(engine).list()] == [issued.info.token_id]
        assert get_setting(engine, "test.other_writer") == 1  # the other writer waited, then committed
    finally:
        engine.dispose()
        other.dispose()


def test_revoke_waits_for_a_writer_that_commits_after_its_read(tmp_path: Path) -> None:
    engine = open_state(tmp_path / "state.sqlite")
    other = open_state(tmp_path / "state.sqlite")
    try:
        issued = TokenStore(engine).create("agent", scopes=["read"])
        finish = _other_commits_after(engine, other, "mcp_tokens.revoked_at")
        assert TokenStore(engine).revoke(issued.info.token_id) is True
        finish()
        assert TokenStore(engine).list()[0].revoked_at is not None
        assert get_setting(engine, "test.other_writer") == 1
    finally:
        engine.dispose()
        other.dispose()
