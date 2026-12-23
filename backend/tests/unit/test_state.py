# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.03: ``state.sqlite`` in WAL mode with forward-only Alembic migrations.

The upgrade from the previous release's fixture is ``migrations:test`` (``tests/gates/test_migrations.py``);
this file covers opening the database, the revision bookkeeping, the code/migration schema match, the
vault record store and the app and CLI wiring.
"""

import importlib.util
import sqlite3
import stat
from pathlib import Path

import pytest
from alembic import op
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from mia import cli
from mia.app import create_app
from mia.state import (
    MigrationError,
    SqliteRecordStore,
    create_state_engine,
    current_revision,
    head_revision,
    open_state,
    state_path,
    upgrade,
    upgrade_engine,
)
from mia.state.schema import metadata
from mia.vault import KeyFence, MasterKey, Secret, Vault, VaultError, read_key_file
from mia.vault.rotate import rewrap

BACKEND = Path(__file__).resolve().parents[2]


def test_open_state_creates_a_private_wal_database_at_head(tmp_path: Path) -> None:
    path = tmp_path / "data" / "state.sqlite"
    engine = open_state(path)
    try:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert current_revision(engine) == head_revision()
    finally:
        engine.dispose()


def test_upgrade_is_a_no_op_at_head(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    open_state(path).dispose()
    before = sqlite3.connect(path).execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    engine = open_state(path)
    engine.dispose()
    after = sqlite3.connect(path).execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    assert before == after


def test_schema_module_matches_the_migrated_schema() -> None:
    conn = sqlite3.connect(":memory:")
    upgrade(conn)
    engine = create_engine("sqlite://", creator=lambda: conn, poolclass=StaticPool)
    with engine.connect() as sa_conn:
        # memory_fts and its shadow tables are an SQLite FTS5 index, kept by raw SQL (revision 0036, P18.03)
        context = MigrationContext.configure(
            sa_conn,
            opts={"include_name": lambda name, type_, _parent: not (type_ == "table" and _is_fts(name))},
        )
        diff = compare_metadata(context, metadata)
    assert diff == []
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {t for t in tables if _is_fts(t)} == {
        "memory_fts",
        "memory_fts_config",
        "memory_fts_data",
        "memory_fts_docsize",
        "memory_fts_idx",
    }


def _is_fts(name: str | None) -> bool:
    return name is not None and (name == "memory_fts" or name.startswith("memory_fts_"))


def test_upgrade_leaves_the_callers_connection_usable() -> None:
    conn = sqlite3.connect(":memory:")
    level = conn.isolation_level
    upgrade(conn)
    assert conn.isolation_level == level
    assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(head_revision(),)]
    conn.execute("INSERT INTO settings VALUES ('k', '1', '2026-10-30T00:00:00Z')")
    conn.commit()


def test_upgrade_refuses_an_open_transaction() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (x)")
    conn.execute("INSERT INTO t VALUES (1)")
    assert conn.in_transaction
    with pytest.raises(MigrationError):
        upgrade(conn)


def test_a_database_from_a_newer_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    open_state(path).dispose()
    raw = sqlite3.connect(path)
    raw.execute("UPDATE alembic_version SET version_num = '9999'")
    raw.commit()
    raw.close()
    engine = create_state_engine(path)
    try:
        with pytest.raises(MigrationError, match="forward-only"):
            upgrade_engine(engine)
    finally:
        engine.dispose()


def test_every_revision_refuses_to_downgrade() -> None:
    for path in sorted((BACKEND / "migrations" / "versions").glob("*.py")):
        spec = importlib.util.spec_from_file_location(f"_rev_{path.stem}", path)
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with pytest.raises(NotImplementedError):
            module.downgrade()


def test_a_failed_revision_leaves_no_partial_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Revisions run in a transaction with their DDL: a failure rolls the whole revision back."""
    real_create_index = op.create_index

    def failing_create_index(*args: object, **kwargs: object) -> None:
        raise RuntimeError("simulated crash in the middle of a revision")

    monkeypatch.setattr(op, "create_index", failing_create_index)
    path = tmp_path / "state.sqlite"
    with pytest.raises(RuntimeError, match="simulated crash"):
        open_state(path)
    tables = {r[0] for r in sqlite3.connect(path).execute("SELECT name FROM sqlite_master")}
    assert tables <= {"alembic_version"}

    monkeypatch.setattr(op, "create_index", real_create_index)
    engine = open_state(path)
    try:
        assert current_revision(engine) == head_revision()
    finally:
        engine.dispose()


def test_vault_records_persist_in_state_sqlite(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    master = MasterKey.generate()
    engine = open_state(path)
    vault = Vault(master, SqliteRecordStore(engine))
    vault.put("connection:c1", "s3cr3t-value-for-test")
    vault.put("connection:c2", "another-value-for-test")
    vault.put("connection:c1", "replaced-value-for-test")
    assert vault.delete("connection:c2")
    assert not vault.delete("connection:c2")
    engine.dispose()

    assert b"replaced-value-for-test" not in path.read_bytes()
    engine = open_state(path)
    try:
        store = SqliteRecordStore(engine)
        assert store.record_ids() == ["connection:c1"]
        assert store.load("missing") is None
        assert Vault(master, store).get("connection:c1").reveal() == "replaced-value-for-test"
    finally:
        engine.dispose()


async def test_app_startup_creates_and_upgrades_state(tmp_path: Path) -> None:
    app = create_app(data_dir=tmp_path)
    async with app.router.lifespan_context(app):
        assert current_revision(app.state.state_engine) == head_revision()
    assert state_path(tmp_path).is_file()


async def test_app_startup_uses_the_data_dir_from_the_environment(data_dir: Path) -> None:
    app = create_app()
    async with app.router.lifespan_context(app):
        pass
    assert state_path(data_dir).is_file()


def test_cli_rotate_key_rewraps_records_stored_in_state(
    tmp_path: Path, master_key_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = read_key_file(master_key_file)
    engine = open_state(state_path(tmp_path))
    Vault(old, SqliteRecordStore(engine)).put("connection:c1", "value-before-rotation")
    engine.dispose()

    code = cli.main(["rotate-key", "--key-file", str(master_key_file), "--data-dir", str(tmp_path)])
    assert code == 0
    assert "data keys re-wrapped: 1" in capsys.readouterr().out

    new = read_key_file(master_key_file)
    assert new.key_id != old.key_id
    engine = open_state(state_path(tmp_path))
    try:
        assert Vault(new, SqliteRecordStore(engine)).get("connection:c1") == Secret("value-before-rotation")
    finally:
        engine.dispose()


def test_cli_rotate_key_marks_the_new_key_as_made_by_mia_and_not_backed_up(
    tmp_path: Path, master_key_file: Path
) -> None:
    """P24 review r1 (P24-R0-7): after a rotation the key MIA made has no confirmed copy off the server; the
    backup state must say "generated, not downloaded", never "supplied by you"."""
    from mia.state.setup import confirm_master_key_backup, mark_master_key_generated, master_key_backup

    old = read_key_file(master_key_file)
    engine = open_state(state_path(tmp_path))
    try:
        mark_master_key_generated(engine, old.key_id)
        assert confirm_master_key_backup(engine, old.key_id)
        assert master_key_backup(engine, old.key_id).downloaded_at is not None
    finally:
        engine.dispose()
    assert cli.main(["rotate-key", "--key-file", str(master_key_file), "--data-dir", str(tmp_path)]) == 0
    new = read_key_file(master_key_file)
    engine = open_state(state_path(tmp_path))
    try:
        backup = master_key_backup(engine, new.key_id)
    finally:
        engine.dispose()
    assert (backup.generated, backup.downloaded_at) == (True, None)


def test_sqlite_store_fences_credential_writes_by_master_key(tmp_path: Path) -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    engine = open_state(state_path(tmp_path))
    try:
        store = SqliteRecordStore(engine)
        Vault(old, store).put("connection:c1", "value-before-the-fence")
        assert store.fence() is None
        store.set_fence(KeyFence(active_key_id=old.key_id, rotating_to=new.key_id))
        assert store.fence() == KeyFence(active_key_id=old.key_id, rotating_to=new.key_id)
        with pytest.raises(VaultError, match="rotat"):
            Vault(old, store).put("connection:c2", "value-during-rotation")
        with pytest.raises(VaultError, match="rotat"):
            Vault(new, store).put("connection:c2", "value-during-rotation")
        assert store.load("connection:c2") is None
        store.set_fence(KeyFence(active_key_id=new.key_id))
        with pytest.raises(VaultError, match="rotat"):
            Vault(old, store).put("connection:c1", "value-from-a-stale-service")
        Vault(new, store).put("connection:c2", "value-after-the-restart")
        store.set_fence(None)
        assert store.fence() is None
    finally:
        engine.dispose()


def test_sqlite_store_replaces_a_wrapping_only_when_the_record_is_unchanged(tmp_path: Path) -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    engine = open_state(state_path(tmp_path))
    try:
        store = SqliteRecordStore(engine)
        first = Vault(old, store).put("connection:c1", "first-value")
        moved = rewrap(first, old, new)
        Vault(old, store).put("connection:c1", "second-value")  # changed after it was read
        assert not store.replace_wrapping(first, moved)
        assert Vault(old, store).get("connection:c1").reveal() == "second-value"
        current = store.load("connection:c1")
        assert current is not None
        assert store.replace_wrapping(current, rewrap(current, old, new))
        assert Vault(new, store).get("connection:c1").reveal() == "second-value"
        store.delete("connection:c1")
        assert not store.replace_wrapping(current, rewrap(current, old, new))
        assert store.load("connection:c1") is None
    finally:
        engine.dispose()


def test_cli_rotation_fences_out_a_service_still_holding_the_old_key(
    tmp_path: Path, master_key_file: Path
) -> None:
    old = read_key_file(master_key_file)
    engine = open_state(state_path(tmp_path))
    try:
        service = Vault(old, SqliteRecordStore(engine))
        service.put("connection:c1", "value-before-rotation")
        assert cli.main(["rotate-key", "--key-file", str(master_key_file), "--data-dir", str(tmp_path)]) == 0
        with pytest.raises(VaultError, match="rotat"):
            service.put("connection:c2", "value-from-the-stale-service")
        new = read_key_file(master_key_file)
        Vault(new, SqliteRecordStore(engine)).put("connection:c2", "value-after-restart")
    finally:
        engine.dispose()
