# SPDX-License-Identifier: AGPL-3.0-only

"""Master key rotation (P1.02, S-01): ``mia rotate-key``.

Only the data keys are re-wrapped; the sealed values keep their data keys and are not re-encrypted. The
key file is switched in crash-safe steps:

1. A new key is written to ``<key file>.pending`` (``0400``, exclusive create). If a pending file is
   already there, an earlier run was interrupted and its key is reused.
2. The store's key fence is set to "rotating": from then on no vault, including a running service that
   still holds the old key, can save a credential (``Vault.put`` checks the fence in the same write).
   Every record is then checked (each must open under the current or the pending key; anything else
   restores the fence and stops the run before a single write), and each record under the current key is
   re-wrapped with a compare-and-swap, so a record deleted meanwhile is not brought back. Records already
   under the pending key are skipped, so a rerun finishes an interrupted rotation. The fence then names
   the new key, which keeps a service that still holds the old key from writing until it is restarted.
3. Only when the user asks to keep it, the current key is copied to ``<key file>.<key_id>.retired``
   (``0400``) so that older backups can still be opened. Then the pending file atomically replaces the
   key file.

A key file that cannot be replaced in place (a read-only folder, or a mounted Docker secret such as
``/run/secrets/mia_master_key`` in ``deploy/compose.yaml``) is refused before anything changes. There the
operator passes ``new_key_path`` (``--new-key-file``) on a writable volume: the new key is written there
instead of the pending file (a rerun reuses it), the retired key goes next to it, the key file is left
alone, and the operator installs the new file as the secret and restarts the service.

Nothing here logs, prints or raises with key material or a secret value in it.
"""

import contextlib
import hmac
import os
from dataclasses import dataclass
from pathlib import Path

from mia.vault.envelope import (
    KeyFence,
    RecordStore,
    SealedRecord,
    VaultError,
    unwrap_data_key,
    wrap_data_key,
)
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
    new_key_path: Path
    """Where the new key is now: the key file itself, or the staged file the operator must install."""
    installed: bool
    """False for a staged rotation: the key file still holds the old key until the operator installs it."""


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


MAX_PASSES = 3


def _start_fence(store: RecordStore, old: MasterKey, new: MasterKey) -> KeyFence | None:
    """Close the store to writes for this rotation; return the fence to restore when it is refused."""
    previous = store.fence()
    if previous is not None:
        ours = {old.key_id, new.key_id}
        resumable = (previous.rotating_to is None and previous.active_key_id in ours) or (
            previous.active_key_id == old.key_id and previous.rotating_to == new.key_id
        )
        if not resumable:
            raise VaultError(
                f"the store's active master key is {previous.active_key_id}"
                + (f" (rotating to {previous.rotating_to})" if previous.rotating_to else "")
                + f", not the key file's {old.key_id}; rotate with that key"
            )
    store.set_fence(KeyFence(active_key_id=old.key_id, rotating_to=new.key_id))
    return previous


def _plan(
    store: RecordStore, old: MasterKey, new: MasterKey
) -> tuple[list[tuple[SealedRecord, SealedRecord]], int]:
    pending: list[tuple[SealedRecord, SealedRecord]] = []
    current = 0
    for record_id in store.record_ids():
        record = store.load(record_id)
        if record is None:  # deleted while listing
            continue
        if record.key_id == new.key_id:
            unwrap_data_key(record, new)  # proves an earlier run left it readable
            current += 1
        else:
            pending.append((record, rewrap(record, old, new)))  # raises for a foreign key or tampering
    return pending, current


def rotate_records(store: RecordStore, old: MasterKey, new: MasterKey) -> RecordRotation:
    """Re-wrap every record of ``store`` from ``old`` to ``new``; resumable, idempotent, writes fenced."""
    if old.key_id == new.key_id:
        raise VaultError("the new master key is the same as the current one")
    previous = _start_fence(store, old, new)
    try:
        pending, current = _plan(store, old, new)
    except BaseException:
        store.set_fence(previous)  # nothing was written: let the service keep saving credentials
        raise
    rewrapped = 0
    for _ in range(MAX_PASSES):
        for before, after in pending:
            if store.replace_wrapping(before, after):
                rewrapped += 1
        pending, _current = _plan(store, old, new)
        if not pending:
            break
    else:
        raise VaultError("records kept changing during the rotation; run it again")
    store.set_fence(KeyFence(active_key_id=new.key_id))
    return RecordRotation(rewrapped=rewrapped, already_current=current)


def _fsync_dir(path: Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _retire(folder: Path, key_path: Path, old: MasterKey) -> Path:
    retired = retired_key_path(folder / key_path.name, old.key_id)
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


def _is_mount_point(path: Path) -> bool:
    """True when ``path`` is itself mounted (a Docker secret or bind-mounted file cannot be replaced)."""
    try:
        if path.stat().st_dev != path.parent.stat().st_dev:
            return True
    except OSError:
        return False
    try:
        mountinfo = Path("/proc/self/mountinfo").read_text()
    except OSError:
        return False
    target = str(path.resolve())
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) > 4 and fields[4].replace("\\040", " ") == target:
            return True
    return False


def _check_replaceable(key_path: Path) -> None:
    hint = (
        "; pass --new-key-file PATH on a writable volume (for example /data/mia_master_key.new), "
        "then install that file as the master key secret and restart the service"
    )
    if _is_mount_point(key_path):
        raise MasterKeyError(
            f"the master key file {key_path} is a mount (a Docker secret) and cannot be replaced{hint}"
        )
    if not os.access(key_path.parent, os.W_OK | os.X_OK):
        raise MasterKeyError(f"the folder of the master key file {key_path} is read-only{hint}")


def rotate_key(
    key_path: Path, store: RecordStore, *, keep_old: bool = False, new_key_path: Path | None = None
) -> KeyRotation:
    """Rotate the master key in ``key_path`` and re-wrap every data key in ``store``.

    With ``new_key_path`` the new key is staged in that file and ``key_path`` is left as it is.
    """
    if not (key_path.exists() or key_path.is_symlink()):
        raise MasterKeyError(
            f"the master key file {key_path} does not exist; rotation needs the key in a file"
        )
    staged = new_key_path is not None
    if new_key_path is not None:
        if new_key_path.absolute() == key_path.absolute():
            raise MasterKeyError("--new-key-file must differ from the master key file")
        pending_path = new_key_path
    else:
        _check_replaceable(key_path)
        pending_path = pending_key_path(key_path)
    old = read_key_file(key_path)
    if pending_path.exists() or pending_path.is_symlink():
        new = read_key_file(pending_path)
        if new == old:
            raise MasterKeyError(f"{pending_path} holds the current key; remove it and run again")
    else:
        new = MasterKey.generate()
        write_key_file(pending_path, new)
    retired = _retire(pending_path.parent, key_path, old) if keep_old else None
    result = rotate_records(store, old, new)
    if not staged:
        os.replace(pending_path, key_path)
        _fsync_dir(key_path.parent)
    return KeyRotation(
        old_key_id=old.key_id,
        new_key_id=new.key_id,
        rewrapped=result.rewrapped,
        already_current=result.already_current,
        retired_key_path=retired,
        new_key_path=pending_path if staged else key_path,
        installed=not staged,
    )
