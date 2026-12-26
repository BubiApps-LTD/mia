# SPDX-License-Identifier: AGPL-3.0-only

"""The vault's ``RecordStore`` on ``state.sqlite``: sealed records only, never a plain value or data key.

The key fence (P1 review r1) is the ``settings`` row ``vault.key_fence``. A vault write checks it in the
same SQL statement that writes the record, so a rotation that has set the fence cannot miss a credential
saved by a service still holding the old key.

``save_in`` is that fenced write inside the caller's transaction (P11.17-P11.18 review r2): a connection's
credential and the connection row or status it belongs to commit together or not at all.
"""

import json
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Connection, Engine, delete, select, text, update
from sqlalchemy.dialects.sqlite import insert

from mia.state.demo import note_connection_data_in
from mia.state.schema import settings, vault_records
from mia.vault import KeyFence, SealedRecord, fence_refusal

FENCE_KEY: Final = "vault.key_fence"

# One statement: the insert happens only when no fence exists or the fence lets this key write.
_SAVE_IF_ALLOWED = text(
    """
    INSERT INTO vault_records (record_id, key_id, wrapped_key, ciphertext, version)
    SELECT :record_id, :key_id, :wrapped_key, :ciphertext, :version
    WHERE NOT EXISTS (SELECT 1 FROM settings WHERE key = :fence_key)
       OR EXISTS (
            SELECT 1 FROM settings
            WHERE key = :fence_key
              AND json_extract(value, '$.active_key_id') = :key_id
              AND json_extract(value, '$.rotating_to') IS NULL
       )
    ON CONFLICT (record_id) DO UPDATE SET
        key_id = excluded.key_id,
        wrapped_key = excluded.wrapped_key,
        ciphertext = excluded.ciphertext,
        version = excluded.version
    """
)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def credential_record_id(connection_id: str) -> str:
    """The vault record that holds the connection's credential (U-08: replaced, never shown)."""
    return f"connection.{connection_id}"


def _save_if_allowed(conn: Connection, record: SealedRecord) -> bool:
    params = {
        "record_id": record.record_id,
        "key_id": record.key_id,
        "wrapped_key": record.wrapped_key,
        "ciphertext": record.ciphertext,
        "version": record.version,
        "fence_key": FENCE_KEY,
    }
    saved = conn.execute(_SAVE_IF_ALLOWED, params).rowcount > 0
    if saved:
        _note_credential(conn, record.record_id)
    return saved


_CREDENTIAL_PREFIXES: Final = ("connection.", "connection_write.")


def _note_credential(conn: Connection, record_id: str) -> None:
    """P21.04: a read or write credential sealed for a non-demo connection sets ``setup.real_data_seen``
    in the same transaction (``mia.state.demo``); a removed key still counts, because the marker stays."""
    for prefix in _CREDENTIAL_PREFIXES:
        if record_id.startswith(prefix):
            note_connection_data_in(conn, record_id.removeprefix(prefix))
            return


def save_in(conn: Connection, record: SealedRecord) -> None:
    """Write ``record`` in the caller's open transaction, fenced like ``save_if_allowed``.

    A refused write raises ``VaultError``, so the caller's transaction rolls back and nothing it wrote with
    the record stays either.
    """
    if not _save_if_allowed(conn, record):
        raise fence_refusal(record)


class SqliteRecordStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        """The state database the records live in."""
        return self._engine

    def save_if_allowed(self, record: SealedRecord) -> bool:
        with self._engine.begin() as conn:
            return _save_if_allowed(conn, record)

    def replace_wrapping(self, previous: SealedRecord, record: SealedRecord) -> bool:
        if record.record_id != previous.record_id:
            return False
        c = vault_records.c
        stmt = (
            update(vault_records)
            .where(
                c.record_id == previous.record_id,
                c.key_id == previous.key_id,
                c.wrapped_key == previous.wrapped_key,
                c.ciphertext == previous.ciphertext,
                c.version == previous.version,
            )
            .values(
                key_id=record.key_id,
                wrapped_key=record.wrapped_key,
                ciphertext=record.ciphertext,
                version=record.version,
            )
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount > 0

    def fence(self) -> KeyFence | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                select(settings.c.value).where(settings.c.key == FENCE_KEY)
            ).scalar_one_or_none()
        if value is None:
            return None
        data = json.loads(value)
        return KeyFence(active_key_id=data["active_key_id"], rotating_to=data.get("rotating_to"))

    def set_fence(self, fence: KeyFence | None) -> None:
        with self._engine.begin() as conn:
            if fence is None:
                conn.execute(delete(settings).where(settings.c.key == FENCE_KEY))
                return
            value = json.dumps(
                {"active_key_id": fence.active_key_id, "rotating_to": fence.rotating_to}, sort_keys=True
            )
            stmt = insert(settings).values(key=FENCE_KEY, value=value, updated_at=_now())
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[settings.c.key],
                    set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
                )
            )

    def save(self, record: SealedRecord) -> None:
        values = {
            "record_id": record.record_id,
            "key_id": record.key_id,
            "wrapped_key": record.wrapped_key,
            "ciphertext": record.ciphertext,
            "version": record.version,
        }
        stmt = insert(vault_records).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=[vault_records.c.record_id],
            set_={k: stmt.excluded[k] for k in values if k != "record_id"},
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)
            _note_credential(conn, record.record_id)

    def load(self, record_id: str) -> SealedRecord | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(vault_records).where(vault_records.c.record_id == record_id)
            ).one_or_none()
        if row is None:
            return None
        return SealedRecord(
            record_id=row.record_id,
            key_id=row.key_id,
            wrapped_key=bytes(row.wrapped_key),
            ciphertext=bytes(row.ciphertext),
            version=row.version,
        )

    def delete(self, record_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(delete(vault_records).where(vault_records.c.record_id == record_id))
        return result.rowcount > 0

    def record_ids(self) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(select(vault_records.c.record_id).order_by(vault_records.c.record_id))
            return [r[0] for r in rows]
