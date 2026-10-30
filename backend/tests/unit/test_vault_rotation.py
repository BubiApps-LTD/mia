# SPDX-License-Identifier: AGPL-3.0-only

"""Master key rotation (P1.02, S-01): ``mia rotate-key`` re-wraps every data key with a new master key."""

import dataclasses
import stat
from pathlib import Path

import pytest

from mia import cli
from mia.vault import (
    MasterKey,
    MasterKeyError,
    MemoryRecordStore,
    SealedRecord,
    Secret,
    Vault,
    VaultError,
    load_master_key,
    open_record,
    seal,
)
from mia.vault.rotate import pending_key_path, retired_key_path, rewrap, rotate_key, rotate_records

VALUES = {"conn/1": "sk_live_rotation_canary_1", "conn/2": "refresh-token-rotation-2", "conn/3": "x" * 40}


def _key_file(tmp_path: Path) -> tuple[Path, MasterKey]:
    path = tmp_path / "secrets" / "mia_master_key"
    return path, load_master_key(path).key


def _filled_store(master: MasterKey) -> MemoryRecordStore:
    store = MemoryRecordStore()
    vault = Vault(master, store)
    for record_id, value in VALUES.items():
        vault.put(record_id, value)
    return store


def _snapshot(store: MemoryRecordStore) -> dict[str, SealedRecord]:
    return {rid: rec for rid in store.record_ids() if (rec := store.load(rid)) is not None}


# --- rewrap -----------------------------------------------------------------------------------------


def test_rewrap_changes_only_the_wrapped_key() -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    record = seal("conn/1", Secret("value"), old)
    rotated = rewrap(record, old, new)
    assert rotated.key_id == new.key_id
    assert rotated.ciphertext == record.ciphertext  # the value is not re-encrypted
    assert rotated.wrapped_key != record.wrapped_key
    assert open_record(rotated, new).reveal() == "value"
    with pytest.raises(VaultError):
        open_record(rotated, old)
    with pytest.raises(VaultError):
        open_record(dataclasses.replace(rotated, key_id=old.key_id), old)


def test_rewrap_with_a_wrong_old_key_fails_without_output() -> None:
    record = seal("r", Secret("value"), MasterKey.generate())
    with pytest.raises(VaultError, match="wrapped by master key"):
        rewrap(record, MasterKey.generate(), MasterKey.generate())


# --- rotate_records ---------------------------------------------------------------------------------


def test_rotated_secrets_decrypt_with_the_new_key_and_not_with_the_old_or_a_wrong_key() -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    store = _filled_store(old)
    result = rotate_records(store, old, new)
    assert (result.rewrapped, result.already_current) == (3, 0)
    vault = Vault(new, store)
    assert {rid: vault.get(rid).reveal() for rid in VALUES} == VALUES
    for wrong in (old, MasterKey.generate()):
        for rid in VALUES:
            with pytest.raises(VaultError):
                Vault(wrong, store).get(rid)


def test_rotation_is_resumable_and_idempotent() -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    store = _filled_store(old)
    first = store.load("conn/1")
    assert first is not None
    store.save(rewrap(first, old, new))  # an interrupted earlier run already moved one record
    result = rotate_records(store, old, new)
    assert (result.rewrapped, result.already_current) == (2, 1)
    again = rotate_records(store, old, new)
    assert (again.rewrapped, again.already_current) == (0, 3)
    assert Vault(new, store).get("conn/3").reveal() == VALUES["conn/3"]


def test_a_record_under_a_foreign_key_stops_rotation_before_any_write() -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    store = _filled_store(old)
    store.save(seal("conn/9", Secret("foreign"), MasterKey.generate()))
    before = _snapshot(store)
    with pytest.raises(VaultError, match="conn/9"):
        rotate_records(store, old, new)
    assert _snapshot(store) == before


def test_a_tampered_record_stops_rotation_before_any_write() -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    store = _filled_store(old)
    bad = store.load("conn/2")
    assert bad is not None
    store.save(dataclasses.replace(bad, wrapped_key=bad.wrapped_key[:-1] + bytes([bad.wrapped_key[-1] ^ 1])))
    before = _snapshot(store)
    with pytest.raises(VaultError, match="conn/2"):
        rotate_records(store, old, new)
    assert _snapshot(store) == before


def test_rotating_to_the_same_key_is_refused() -> None:
    key = MasterKey.generate()
    with pytest.raises(VaultError, match="same"):
        rotate_records(MemoryRecordStore(), key, key)


# --- rotate_key (key file) --------------------------------------------------------------------------


def test_rotate_key_replaces_the_key_file_and_drops_the_old_key_by_default(tmp_path: Path) -> None:
    path, old = _key_file(tmp_path)
    store = _filled_store(old)
    result = rotate_key(path, store)
    new = load_master_key(path, create=False).key
    assert new != old
    assert result.old_key_id == old.key_id
    assert result.new_key_id == new.key_id
    assert result.rewrapped == 3
    assert result.retired_key_path is None
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    assert not pending_key_path(path).exists()
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name]
    assert {rid: Vault(new, store).get(rid).reveal() for rid in VALUES} == VALUES
    with pytest.raises(VaultError):
        Vault(old, store).get("conn/1")


def test_keep_old_key_retires_it_so_old_backups_still_open(tmp_path: Path) -> None:
    path, old = _key_file(tmp_path)
    store = _filled_store(old)
    backup = _snapshot(store)  # what an earlier backup archive holds
    result = rotate_key(path, store, keep_old=True)
    retired = retired_key_path(path, old.key_id)
    assert result.retired_key_path == retired
    assert stat.S_IMODE(retired.stat().st_mode) == 0o400
    retired_key = load_master_key(retired, create=False).key
    assert retired_key == old
    for rid, record in backup.items():
        assert open_record(record, retired_key).reveal() == VALUES[rid]
        with pytest.raises(VaultError):
            open_record(record, load_master_key(path, create=False).key)


def test_an_interrupted_rotation_resumes_with_the_pending_key(tmp_path: Path) -> None:
    path, old = _key_file(tmp_path)
    store = _filled_store(old)

    class CrashError(Exception):
        pass

    calls = 0

    def crashing_save(record: SealedRecord) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise CrashError
        MemoryRecordStore.save(store, record)

    store.save = crashing_save  # type: ignore[method-assign]
    with pytest.raises(CrashError):
        rotate_key(path, store)
    assert load_master_key(path, create=False).key == old  # the key file is not switched yet
    pending = load_master_key(pending_key_path(path), create=False).key
    del store.save

    result = rotate_key(path, store)
    assert result.new_key_id == pending.key_id
    assert (result.rewrapped, result.already_current) == (2, 1)
    assert load_master_key(path, create=False).key == pending
    assert {rid: Vault(pending, store).get(rid).reveal() for rid in VALUES} == VALUES


def test_rotate_key_needs_an_existing_key_file(tmp_path: Path) -> None:
    with pytest.raises(MasterKeyError, match="does not exist"):
        rotate_key(tmp_path / "missing", MemoryRecordStore())
    assert not (tmp_path / "missing").exists()


def test_rotate_key_refuses_to_overwrite_a_retired_key_file(tmp_path: Path) -> None:
    path, old = _key_file(tmp_path)
    retired = retired_key_path(path, old.key_id)
    retired.write_bytes(b"\0" * 32)
    with pytest.raises(MasterKeyError, match="retired"):
        rotate_key(path, _filled_store(old), keep_old=True)
    assert load_master_key(path, create=False).key == old


# --- CLI --------------------------------------------------------------------------------------------


def test_cli_rotate_key(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path, old = _key_file(tmp_path)
    store = _filled_store(old)
    code = cli.main(["rotate-key", "--key-file", str(path), "--keep-old-key"], store=store)
    assert code == 0
    new = load_master_key(path, create=False).key
    out = capsys.readouterr().out
    assert old.key_id in out
    assert new.key_id in out
    assert str(retired_key_path(path, old.key_id)) in out
    assert "restart" in out
    for value in VALUES.values():
        assert value not in out
    assert Vault(new, store).get("conn/2").reveal() == VALUES["conn/2"]


def test_cli_reports_errors_without_a_traceback(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["rotate-key", "--key-file", str(tmp_path / "missing")], store=MemoryRecordStore())
    assert code == 1
    err = capsys.readouterr().err
    assert "does not exist" in err
    assert "Traceback" not in err
