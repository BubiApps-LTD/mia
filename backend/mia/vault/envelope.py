# SPDX-License-Identifier: AGPL-3.0-only

"""Envelope encryption of credentials (S-01).

Each record gets its own random 256-bit data key. The value is sealed with AES-256-GCM under the data
key; the data key is wrapped with AES-256-GCM under the master key and stored with the master key's
``key_id``. Both layers use a fresh 96-bit nonce and bind the record id as associated data, so a sealed
value or wrapped key copied onto another record does not open. The wrap also binds ``key_id``.
Rotation (P1.02) re-wraps only the data keys. Persistence is a ``RecordStore``; ``state.sqlite``
implements it from P1.03, ``MemoryRecordStore`` serves tests.

Plain values exist only inside ``Secret`` objects and are registered with the log redactor when they
enter (``put``) or leave (``get``) the vault. Errors name the record and the ``key_id``, never a value.
"""

import os
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mia.vault.master import KEY_BYTES, MasterKey
from mia.vault.redact import REDACTOR, Redactor
from mia.vault.secret import Secret

FORMAT_VERSION: Final = 1
NONCE_BYTES: Final = 12
_VALUE_AAD: Final = b"mia-vault/v1/value\0"
_WRAP_AAD: Final = b"mia-vault/v1/data-key\0"


class VaultError(RuntimeError):
    """A record is missing or cannot be opened (the message never contains secret material)."""


class KeyMismatchError(VaultError):
    """A record is wrapped by another master key than the one this process holds (P24.98): the state between
    ``mia rotate-key`` and the restart with the new key, which every panel route answers with a 503."""


@dataclass(frozen=True)
class SealedRecord:
    """What is stored: no plain value, no plain data key."""

    record_id: str
    key_id: str
    wrapped_key: bytes
    """nonce || AES-GCM(master key, data key)"""
    ciphertext: bytes
    """nonce || AES-GCM(data key, value)"""
    version: int = FORMAT_VERSION

    def __repr__(self) -> str:
        return f"SealedRecord(record_id={self.record_id!r}, key_id={self.key_id!r}, version={self.version})"


@dataclass(frozen=True)
class KeyFence:
    """Which master key may write credentials (P1 review r1).

    ``rotating_to`` set: a rotation is running and no key may write. Otherwise only ``active_key_id`` may
    write, so a service that still holds the old key after a rotation cannot save a record the new key
    would not open. No fence (a store that was never rotated) lets any key write.
    """

    active_key_id: str
    rotating_to: str | None = None

    def allows(self, key_id: str) -> bool:
        return self.rotating_to is None and self.active_key_id == key_id


class RecordStore(Protocol):
    def save(self, record: SealedRecord) -> None:
        """Unconditional write (tests and repair tools); the vault writes through ``save_if_allowed``."""

    def save_if_allowed(self, record: SealedRecord) -> bool:
        """Atomically write ``record`` only when the fence lets ``record.key_id`` write."""

    def replace_wrapping(self, previous: SealedRecord, record: SealedRecord) -> bool:
        """Atomically swap the wrapping only when the stored record still equals ``previous``."""

    def load(self, record_id: str) -> SealedRecord | None: ...
    def delete(self, record_id: str) -> bool: ...
    def record_ids(self) -> list[str]: ...
    def fence(self) -> KeyFence | None: ...
    def set_fence(self, fence: KeyFence | None) -> None: ...


class MemoryRecordStore:
    def __init__(self) -> None:
        self._records: dict[str, SealedRecord] = {}
        self._fence: KeyFence | None = None
        self._lock = threading.Lock()

    def save(self, record: SealedRecord) -> None:
        with self._lock:
            self._records[record.record_id] = record

    def save_if_allowed(self, record: SealedRecord) -> bool:
        with self._lock:
            if self._fence is not None and not self._fence.allows(record.key_id):
                return False
            self._records[record.record_id] = record
            return True

    def replace_wrapping(self, previous: SealedRecord, record: SealedRecord) -> bool:
        with self._lock:
            if self._records.get(previous.record_id) != previous or record.record_id != previous.record_id:
                return False
            self._records[record.record_id] = record
            return True

    def fence(self) -> KeyFence | None:
        with self._lock:
            return self._fence

    def set_fence(self, fence: KeyFence | None) -> None:
        with self._lock:
            self._fence = fence

    def load(self, record_id: str) -> SealedRecord | None:
        with self._lock:
            return self._records.get(record_id)

    def delete(self, record_id: str) -> bool:
        with self._lock:
            return self._records.pop(record_id, None) is not None

    def record_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._records)


def _seal(key: bytes, plain: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plain, aad)


def _open(key: bytes, sealed: bytes, aad: bytes) -> bytes:
    return AESGCM(key).decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], aad)


def _value_aad(record_id: str) -> bytes:
    return _VALUE_AAD + record_id.encode()


def _wrap_aad(record_id: str, key_id: str) -> bytes:
    return _WRAP_AAD + key_id.encode() + b"\0" + record_id.encode()


def wrap_data_key(record_id: str, data_key: bytes, master: MasterKey) -> bytes:
    """``nonce || AES-GCM(master key, data key)`` bound to ``record_id`` and the master ``key_id``."""
    return _seal(master.material(), data_key, _wrap_aad(record_id, master.key_id))


def seal(record_id: str, value: Secret, master: MasterKey) -> SealedRecord:
    """Encrypt ``value`` under a new data key wrapped by ``master``."""
    if not record_id:
        raise VaultError("a record id is required")
    data_key = AESGCM.generate_key(bit_length=8 * KEY_BYTES)
    return SealedRecord(
        record_id=record_id,
        key_id=master.key_id,
        wrapped_key=wrap_data_key(record_id, data_key, master),
        ciphertext=_seal(data_key, value.reveal().encode(), _value_aad(record_id)),
    )


def unwrap_data_key(record: SealedRecord, master: MasterKey) -> bytes:
    if record.version != FORMAT_VERSION:
        raise VaultError(f"record {record.record_id!r} has unknown format version {record.version}")
    if record.key_id != master.key_id:
        raise KeyMismatchError(
            f"record {record.record_id!r} is wrapped by master key {record.key_id}, not {master.key_id}"
        )
    try:
        return _open(master.material(), record.wrapped_key, _wrap_aad(record.record_id, record.key_id))
    except (InvalidTag, ValueError):
        raise VaultError(f"cannot unwrap the data key of record {record.record_id!r}") from None


def fence_refusal(record: SealedRecord) -> VaultError:
    """The error of a write the key fence refused: a rotation runs, or moved away from ``record.key_id``."""
    return VaultError(
        f"record {record.record_id!r} was not saved: the master key is being rotated or was rotated away "
        f"from {record.key_id}; finish the rotation and restart the service"
    )


def open_record(record: SealedRecord, master: MasterKey) -> Secret:
    data_key = unwrap_data_key(record, master)
    try:
        plain = _open(data_key, record.ciphertext, _value_aad(record.record_id))
    except (InvalidTag, ValueError):
        raise VaultError(f"record {record.record_id!r} failed authentication") from None
    return Secret(plain.decode())


class Vault:
    """Stores and opens credentials. There is no listing of values and no bulk export."""

    def __init__(self, master: MasterKey, store: RecordStore, redactor: Redactor = REDACTOR) -> None:
        self._master = master
        self._store = store
        self._redactor = redactor

    @property
    def key_id(self) -> str:
        return self._master.key_id

    def put(self, record_id: str, value: Secret | str) -> SealedRecord:
        record = self.sealed(record_id, value)
        if not self._store.save_if_allowed(record):
            raise fence_refusal(record)
        return record

    def sealed(self, record_id: str, value: Secret | str) -> SealedRecord:
        """``value`` sealed for ``record_id`` but not stored (P11.17-P11.18 review r2).

        For a caller that saves the record in one transaction with the rows it belongs to (a connection's
        status), through the store's fenced write; ``put`` is this plus its own write.
        """
        secret = value if isinstance(value, Secret) else Secret(value)
        self._redactor.register(secret.reveal())
        return seal(record_id, secret, self._master)

    def get(self, record_id: str) -> Secret:
        record = self._store.load(record_id)
        if record is None:
            raise VaultError(f"no secret stored for record {record_id!r}")
        secret = open_record(record, self._master)
        self._redactor.register(secret.reveal())
        return secret

    def exists(self, record_id: str) -> bool:
        return self._store.load(record_id) is not None

    def matcher(self, values: Callable[[str, Secret], Iterable[str]] | None = None) -> Redactor:
        """A fresh ``Redactor`` that knows every stored value (P18.06, the memory screen).

        Each record is opened once and ``values(record_id, secret)`` (default: the whole value) names the
        strings to match; they are registered with the matcher and with the process redactor. The values
        never leave as a list: the caller can only ask the matcher where a form occurs (``find``) or redact.
        A record that does not open under this vault's key (a rotation in progress, tampering) is skipped,
        as it is for every other reader of the vault.
        """
        matcher = Redactor()
        for record_id in self._store.record_ids():
            record = self._store.load(record_id)
            if record is None:
                continue
            try:
                secret = open_record(record, self._master)
            except VaultError:
                continue
            for value in values(record_id, secret) if values is not None else (secret.reveal(),):
                matcher.register(value)
                self._redactor.register(value)
        return matcher

    def delete(self, record_id: str) -> bool:
        return self._store.delete(record_id)

    def __repr__(self) -> str:
        return f"Vault(key_id={self.key_id!r})"
