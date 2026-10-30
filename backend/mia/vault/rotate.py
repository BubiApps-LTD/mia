# SPDX-License-Identifier: AGPL-3.0-only

"""Master key rotation (P1.02, S-01): ``mia rotate-key``.

Only the data keys are re-wrapped; the sealed values keep their data keys and are not re-encrypted. The
key file is switched in three crash-safe steps:

1. A new key is written to ``<key file>.pending`` (``0400``, exclusive create). If a pending file is
   already there, an earlier run was interrupted and its key is reused.
2. Every record is checked first (each must open under the current or the pending key; anything else
   stops the run before a single write), then each record under the current key is re-wrapped and saved.
   Records already under the pending key are skipped, so a rerun finishes an interrupted rotation.
3. Only when the user asks to keep it, the current key is copied to ``<key file>.<key_id>.retired``
   (``0400``) so that older backups can still be opened. Then the pending file atomically replaces the
   key file.

Nothing here logs, prints or raises with key material or a secret value in it.
"""

import contextlib
import hmac
import os
from dataclasses import dataclass
from pathlib import Path

from mia.vault.envelope import RecordStore, SealedRecord, VaultError, unwrap_data_key, wrap_data_key
from mia.vault.master import MasterKey, MasterKeyError, read_key_file, write_key_file


@dataclass(frozen=True)
class RecordRotation:
    rewrapped: int
    already_current: int


@dataclass(frozen=True)
class KeyRotation:
    old_key_id: str
    new_key_id: str
    rewrapped: int
    already_current: int
    retired_key_path: Path | None


def pending_key_path(key_path: Path) -> Path:
    return key_path.with_name(key_path.name + ".pending")


def retired_key_path(key_path: Path, key_id: str) -> Path:
    return key_path.with_name(f"{key_path.name}.{key_id}.retired")


def rewrap(record: SealedRecord, old: MasterKey, new: MasterKey) -> SealedRecord:
    """The same record with its data key wrapped by ``new``; the ciphertext is unchanged."""
    data_key = unwrap_data_key(record, old)
    return SealedRecord(
        record_id=record.record_id,
        key_id=new.key_id,
        wrapped_key=wrap_data_key(record.record_id, data_key, new),
        ciphertext=record.ciphertext,
        version=record.version,
    )


def rotate_records(store: RecordStore, old: MasterKey, new: MasterKey) -> RecordRotation:
    """Re-wrap every record of ``store`` from ``old`` to ``new``; resumable and idempotent."""
    if old.key_id == new.key_id:
        raise VaultError("the new master key is the same as the current one")
    pending: list[SealedRecord] = []
    current = 0
    for record_id in store.record_ids():
        record = store.load(record_id)
        if record is None:  # deleted while listing
            continue
        if record.key_id == new.key_id:
            unwrap_data_key(record, new)  # proves an earlier run left it readable
            current += 1
        else:
            pending.append(rewrap(record, old, new))  # raises for a foreign key or tampering
    for record in pending:
        store.save(record)
    return RecordRotation(rewrapped=len(pending), already_current=current)


def _fsync_dir(path: Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _retire(key_path: Path, old: MasterKey) -> Path:
    retired = retired_key_path(key_path, old.key_id)
    if retired.exists() or retired.is_symlink():
        try:
            same = hmac.compare_digest(read_key_file(retired).material(), old.material())
        except MasterKeyError:
            same = False
        if not same:
            raise MasterKeyError(f"the retired key file {retired} already exists and holds another key")
        return retired  # an interrupted earlier run already kept it
    write_key_file(retired, old)
    return retired


def rotate_key(key_path: Path, store: RecordStore, *, keep_old: bool = False) -> KeyRotation:
    """Rotate the master key in ``key_path`` and re-wrap every data key in ``store``."""
    if not (key_path.exists() or key_path.is_symlink()):
        raise MasterKeyError(
            f"the master key file {key_path} does not exist; rotation needs the key in a file"
        )
    old = read_key_file(key_path)
    pending_path = pending_key_path(key_path)
    if pending_path.exists() or pending_path.is_symlink():
        new = read_key_file(pending_path)
        if new == old:
            raise MasterKeyError(f"{pending_path} holds the current key; remove it and run again")
    else:
        new = MasterKey.generate()
        write_key_file(pending_path, new)
    retired = _retire(key_path, old) if keep_old else None
    result = rotate_records(store, old, new)
    os.replace(pending_path, key_path)
    _fsync_dir(key_path.parent)
    return KeyRotation(
        old_key_id=old.key_id,
        new_key_id=new.key_id,
        rewrapped=result.rewrapped,
        already_current=result.already_current,
        retired_key_path=retired,
    )
