# SPDX-License-Identifier: AGPL-3.0-only

"""P11 review r1: setting the first admin password never fails with "database is locked".

Since P11.35 the scheduler plans in a worker thread, so ``state.sqlite`` sees writes while a panel request
runs. A transaction that reads first and writes later upgrades its read snapshot to a write lock; when
another connection committed in between, SQLite refuses at once (``SQLITE_BUSY_SNAPSHOT``, no busy wait).
The setup wizard used to hash the password (argon2id, slow) between its read and its write.
"""

import sqlite3
from pathlib import Path

import pytest
from argon2 import PasswordHasher

from mia.panel_api import security
from mia.panel_api.security import AuthError, PanelAuth
from mia.state import open_state, state_path
from mia.vault import load_master_key

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password


class _WritesWhileHashing(PasswordHasher):
    """A password hasher during whose work another connection commits a write (the scheduler's thread)."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    def hash(self, password: str | bytes, *, salt: bytes | None = None) -> str:
        other = sqlite3.connect(self.path, isolation_level=None)
        try:
            other.execute("CREATE TABLE IF NOT EXISTS other_writer (n INTEGER)")
            other.execute("INSERT INTO other_writer VALUES (1)")
        finally:
            other.close()
        return super().hash(password, salt=salt)


def test_a_write_by_another_connection_during_the_setup_does_not_lock_it_out(
    tmp_path: Path, master_key_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = state_path(tmp_path)
    engine = open_state(path)
    auth = PanelAuth(engine, load_master_key(master_key_file).key)
    monkeypatch.setattr(security, "_HASHER", _WritesWhileHashing(path))
    auth.set_initial_password(PASSWORD)
    assert not auth.setup_required()
    assert auth.check_password(PASSWORD) is not None
    with pytest.raises(AuthError, match="already set"):
        auth.set_initial_password(PASSWORD)
    engine.dispose()
