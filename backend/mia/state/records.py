# SPDX-License-Identifier: AGPL-3.0-only

"""The vault's ``RecordStore`` on ``state.sqlite``: sealed records only, never a plain value or data key."""

from sqlalchemy import Engine, delete, select
from sqlalchemy.dialects.sqlite import insert

from mia.state.schema import vault_records
from mia.vault import SealedRecord


class SqliteRecordStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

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
