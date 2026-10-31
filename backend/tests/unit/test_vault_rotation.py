# SPDX-License-Identifier: AGPL-3.0-only

"""Master key rotation (P1.02, S-01): ``mia rotate-key`` re-wraps every data key with a new master key."""

import dataclasses
import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from mia import cli
from mia.vault import (
    KeyFence,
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
from mia.vault import rotate as rotate_module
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

    def crashing_replace(previous: SealedRecord, record: SealedRecord) -> bool:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise CrashError
        return MemoryRecordStore.replace_wrapping(store, previous, record)

    store.replace_wrapping = crashing_replace  # type: ignore[method-assign]
    with pytest.raises(CrashError):
        rotate_key(path, store)
    assert load_master_key(path, create=False).key == old  # the key file is not switched yet
    pending = load_master_key(pending_key_path(path), create=False).key
    with pytest.raises(VaultError, match="rotat"):
        Vault(old, store).put("conn/1", "written-while-the-rotation-is-interrupted")
    del store.replace_wrapping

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


# --- read-only key folder / mounted Docker secret (P1 review r1) ----------------------------------------


@pytest.fixture
def read_only_key(tmp_path: Path) -> Iterator[tuple[Path, MasterKey]]:
    """A key file in a folder the process cannot write, like ``/run/secrets`` on a read-only root."""
    path, key = _key_file(tmp_path)
    os.chmod(path.parent, 0o500)
    try:
        yield path, key
    finally:
        os.chmod(path.parent, 0o700)


def test_rotate_key_in_place_refuses_a_read_only_key_folder_before_any_change(
    read_only_key: tuple[Path, MasterKey],
) -> None:
    path, old = read_only_key
    store = _filled_store(old)
    before = _snapshot(store)
    with pytest.raises(MasterKeyError, match="--new-key-file"):
        rotate_key(path, store)
    assert _snapshot(store) == before
    assert store.fence() is None
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name]
    Vault(old, store).put("conn/1", "still-writable-after-the-refusal")


def test_rotate_key_in_place_refuses_a_mounted_key_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, old = _key_file(tmp_path)
    monkeypatch.setattr(rotate_module, "_is_mount_point", lambda p: p == path)
    with pytest.raises(MasterKeyError, match="mount"):
        rotate_key(path, _filled_store(old))
    assert load_master_key(path, create=False).key == old
    assert not pending_key_path(path).exists()


def test_staged_rotation_writes_the_new_key_to_a_writable_file_and_leaves_the_secret(
    read_only_key: tuple[Path, MasterKey], tmp_path: Path
) -> None:
    path, old = read_only_key
    store = _filled_store(old)
    backup = _snapshot(store)
    staged = tmp_path / "data" / "mia_master_key.new"
    result = rotate_key(path, store, keep_old=True, new_key_path=staged)
    assert not result.installed
    assert result.new_key_path == staged
    assert load_master_key(path, create=False).key == old  # the mounted secret is not touched
    new = load_master_key(staged, create=False).key
    assert stat.S_IMODE(staged.stat().st_mode) == 0o400
    assert result.new_key_id == new.key_id
    assert {rid: Vault(new, store).get(rid).reveal() for rid in VALUES} == VALUES
    retired = result.retired_key_path
    assert retired is not None
    assert retired.parent == staged.parent
    retired_key = load_master_key(retired, create=False).key
    for rid, record in backup.items():
        assert open_record(record, retired_key).reveal() == VALUES[rid]
    again = rotate_key(path, store, new_key_path=staged)  # a rerun before the install is a no-op
    assert (again.new_key_id, again.rewrapped, again.already_current) == (new.key_id, 0, 3)


def test_staged_rotation_refuses_the_key_file_itself(tmp_path: Path) -> None:
    path, old = _key_file(tmp_path)
    with pytest.raises(MasterKeyError, match="differ"):
        rotate_key(path, _filled_store(old), new_key_path=path)


def test_cli_rotate_key_with_a_new_key_file(
    read_only_key: tuple[Path, MasterKey], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path, old = read_only_key
    store = _filled_store(old)
    staged = tmp_path / "data" / "mia_master_key.new"
    code = cli.main(["rotate-key", "--key-file", str(path), "--new-key-file", str(staged)], store=store)
    assert code == 0
    out = capsys.readouterr().out
    assert str(staged) in out
    assert "install" in out
    assert "restart" in out
    new = load_master_key(staged, create=False).key
    assert Vault(new, store).get("conn/2").reveal() == VALUES["conn/2"]
    assert load_master_key(path, create=False).key == old


def test_cli_rotate_key_on_a_read_only_secret_explains_the_new_key_file_option(
    read_only_key: tuple[Path, MasterKey], capsys: pytest.CaptureFixture[str]
) -> None:
    path, old = read_only_key
    code = cli.main(["rotate-key", "--key-file", str(path)], store=_filled_store(old))
    assert code == 1
    err = capsys.readouterr().err
    assert "--new-key-file" in err
    assert "Traceback" not in err


# --- credential writes during rotation (P1 review r1) --------------------------------------------------


class _HookedStore(MemoryRecordStore):
    """Runs ``on_listed`` right after the rotation has listed the records."""

    def __init__(self) -> None:
        super().__init__()
        self.on_listed: list[object] = []

    def record_ids(self) -> list[str]:
        ids = super().record_ids()
        hooks, self.on_listed = self.on_listed, []
        for hook in hooks:
            hook()  # type: ignore[operator]
        return ids


def test_a_credential_saved_with_the_old_key_during_rotation_is_refused() -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    store = _HookedStore()
    service = Vault(old, store)  # the running service keeps the old key in memory
    for rid, value in VALUES.items():
        service.put(rid, value)
    refused: list[str] = []

    def concurrent_writes() -> None:
        for rid in ("conn/new", "conn/1"):
            try:
                service.put(rid, "saved-while-rotating")
            except VaultError as exc:
                refused.append(str(exc))

    store.on_listed.append(concurrent_writes)
    rotate_records(store, old, new)
    assert len(refused) == 2
    assert all("rotat" in msg for msg in refused)
    assert store.load("conn/new") is None
    assert {rid: Vault(new, store).get(rid).reveal() for rid in VALUES} == VALUES
    assert store.fence() == KeyFence(active_key_id=new.key_id)
    with pytest.raises(VaultError, match="rotat"):
        service.put("conn/late", "saved-after-the-rotation-with-the-old-key")
    Vault(new, store).put("conn/late", "saved-after-the-restart")


def test_a_credential_deleted_during_rotation_is_not_brought_back() -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    store = _HookedStore()
    for rid, value in VALUES.items():
        Vault(old, store).put(rid, value)
    store.on_listed.append(lambda: store.delete("conn/2"))
    result = rotate_records(store, old, new)
    assert store.load("conn/2") is None
    assert result.rewrapped == 2


def test_a_refused_rotation_restores_the_fence_so_writes_continue() -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    store = _filled_store(old)
    store.save(seal("conn/9", Secret("foreign"), MasterKey.generate()))
    with pytest.raises(VaultError, match="conn/9"):
        rotate_records(store, old, new)
    assert store.fence() is None
    Vault(old, store).put("conn/4", "written-after-the-refused-rotation")


def test_a_fence_naming_another_key_stops_rotation() -> None:
    old, new = MasterKey.generate(), MasterKey.generate()
    store = _filled_store(old)
    store.set_fence(KeyFence(active_key_id=MasterKey.generate().key_id))
    before = _snapshot(store)
    with pytest.raises(VaultError, match="active"):
        rotate_records(store, old, new)
    assert _snapshot(store) == before
