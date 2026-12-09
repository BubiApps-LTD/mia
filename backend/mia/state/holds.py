# SPDX-License-Identifier: AGPL-3.0-only

"""A permanent error holds only the affected stream (P11.39).

A pull that stops with a permanent error kind (``permission``, ``config_unbound``, ``egress``,
``request_rejected`` after its one retry, ``unknown_stream``) puts its stream of the connection on a "Needs
attention" hold: the hold columns of ``connection_streams`` (revision 0025) keep the kind, the redacted
reason, when it was held and ``hold_basis``, the JSON of what the hold was decided against (the credential's
fingerprint, the connection's binding set, the build identity (``mia.build.build_id``, P14.05) and the
stream setting's ``updated_at``). A stream without a settings row gets one (switched on, declared
schedule) when it is held, so the panel's settings read as before.

The scheduler does not plan a held stream (no scheduled pull, no gap scan). The hold lapses when its basis no
longer matches (a new credential, a changed binding, a changed stream setting, another build of the code)
or when the owner presses Test or Sync now (``release``). Nothing here reads or shows a credential value
(U-08): the fingerprint is a hash of the sealed record's ciphertext.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.sqlite import insert

from mia.state.records import credential_record_id
from mia.state.schema import connection_streams, project_bindings, vault_records
from mia.vault import REDACTOR

__all__ = ["StreamHold", "StreamHoldStore", "current_basis"]

MAX_REASON_CHARS = 500


@dataclass(frozen=True)
class StreamHold:
    connection_id: str
    stream: str
    kind: str
    reason: str
    held_at: str
    basis: Mapping[str, Any]
    setting_updated_at: str
    """The stream setting's ``updated_at`` now: a change after the hold releases it."""


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def current_basis(engine: Engine, connection_id: str, version: str) -> dict[str, Any]:
    """What a hold of the connection is decided against now, without the stream setting.

    ``credential``: a SHA-256 fingerprint of the sealed record (a new credential has a new one; ``None``
    without one); ``bindings``: the connection's binding set; ``version``: the build identity
    (``mia.build.build_id``)."""
    b = project_bindings.c
    with engine.connect() as conn:
        sealed = conn.execute(
            select(vault_records.c.ciphertext).where(
                vault_records.c.record_id == credential_record_id(connection_id)
            )
        ).scalar_one_or_none()
        bound = conn.execute(
            select(b.selector_type, b.selector_value).where(b.connection_id == connection_id)
        ).all()
    return {
        "credential": None if sealed is None else hashlib.sha256(bytes(sealed)).hexdigest()[:32],
        "bindings": sorted([str(t), str(v)] for t, v in bound),
        "version": version,
    }


class StreamHoldStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def hold(
        self,
        connection_id: str,
        stream: str,
        *,
        kind: str,
        reason: str,
        basis: Mapping[str, Any],
        now: datetime,
    ) -> None:
        """Hold one stream of a connection; the stream setting's ``updated_at`` joins the basis."""
        s = connection_streams.c
        clean = REDACTOR.redact(reason)[:MAX_REASON_CHARS]
        with self._engine.begin() as conn:
            conn.execute(
                insert(connection_streams)
                .values(connection_id=connection_id, stream=stream, enabled=1, updated_at=_iso(now))
                .on_conflict_do_nothing()
            )
            updated = conn.execute(
                select(s.updated_at).where(s.connection_id == connection_id, s.stream == stream)
            ).scalar_one()
            conn.execute(
                update(connection_streams)
                .where(s.connection_id == connection_id, s.stream == stream)
                .values(
                    hold_kind=kind,
                    hold_reason=clean,
                    held_at=_iso(now),
                    hold_basis=json.dumps({**basis, "setting": str(updated)}, sort_keys=True),
                )
            )

    def holds(self, connection_id: str | None = None) -> dict[tuple[str, str], StreamHold]:
        """Every held stream (of one connection), by (connection, stream)."""
        s = connection_streams.c
        query = select(
            s.connection_id, s.stream, s.hold_kind, s.hold_reason, s.held_at, s.hold_basis, s.updated_at
        ).where(s.hold_kind.is_not(None))
        if connection_id is not None:
            query = query.where(s.connection_id == connection_id)
        with self._engine.connect() as conn:
            rows = conn.execute(query).all()
        out: dict[tuple[str, str], StreamHold] = {}
        for r in rows:
            try:
                basis = json.loads(r.hold_basis) if r.hold_basis else {}
            except ValueError:
                basis = {}
            out[(r.connection_id, r.stream)] = StreamHold(
                connection_id=r.connection_id,
                stream=r.stream,
                kind=str(r.hold_kind),
                reason=str(r.hold_reason or ""),
                held_at=str(r.held_at or ""),
                basis=basis if isinstance(basis, dict) else {},
                setting_updated_at=str(r.updated_at),
            )
        return out

    def release(self, connection_id: str, stream: str | None = None) -> int:
        """End the holds of a connection (or of one stream); returns how many ended."""
        s = connection_streams.c
        where = [s.connection_id == connection_id, s.hold_kind.is_not(None)]
        if stream is not None:
            where.append(s.stream == stream)
        with self._engine.begin() as conn:
            result = conn.execute(
                update(connection_streams)
                .where(*where)
                .values(hold_kind=None, hold_reason=None, held_at=None, hold_basis=None)
            )
        return int(result.rowcount)

    @staticmethod
    def lapsed(hold: StreamHold, basis: Mapping[str, Any]) -> bool:
        """Whether ``basis`` (``current_basis``) no longer matches what the hold was decided against."""
        return dict(hold.basis) != {**basis, "setting": hold.setting_updated_at}
