# SPDX-License-Identifier: AGPL-3.0-only

"""The duplicate connection guard's identity fingerprint (P11.49, U-08, U-09).

A connection's ``connections.identity_hash`` is a salted SHA-256 of who its credential is: the service
account's ``client_email`` (or the OAuth subject) plus the account, app or key ids the owner typed in
visible fields. "Test and save" computes it from the credential the request already carries, after the
source accepted it, so no vault record is decrypted for it and no ``client_email`` is stored in clear text.
The salt is a per-install random value in ``settings`` (``connections.identity_salt``), so the hash of one
install never matches another's. Existing connections get their hash on their next passed test; until then
they never match.

The hash is compared only with connections of the same source and the same owner project (an
account-level connection has none), so a project never learns another project's connections (U-09).
"""

import hashlib
import json
import secrets
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Final, NamedTuple

from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.sqlite import insert

from mia.state.schema import connections, settings

__all__ = ["IDENTITY_SALT_KEY", "IdentityMatch", "identity_hash", "same_identity", "set_identity_hash"]

IDENTITY_SALT_KEY: Final = "connections.identity_salt"
"""``settings`` key of the per-install salt (hex); written by MIA itself, never by the panel."""


class IdentityMatch(NamedTuple):
    connection_id: str
    display_name: str


def _salt(engine: Engine) -> bytes:
    """The install's salt, created once; a concurrent first call keeps whichever row landed first."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    fresh = json.dumps(secrets.token_hex(32))
    with engine.begin() as conn:
        conn.execute(
            insert(settings)
            .values(key=IDENTITY_SALT_KEY, value=fresh, updated_at=now)
            .on_conflict_do_nothing(index_elements=[settings.c.key])
        )
        stored = conn.execute(
            select(settings.c.value).where(settings.c.key == IDENTITY_SALT_KEY)
        ).scalar_one()
    return bytes.fromhex(str(json.loads(stored)))


def identity_hash(engine: Engine, source: str, parts: Iterable[str]) -> str | None:
    """The salted hash of ``source`` and the identity ``parts``; ``None`` when there is no part to compare."""
    kept = sorted({p for p in parts if p})
    if not kept:
        return None
    payload = json.dumps([source, kept], separators=(",", ":")).encode()
    return hashlib.sha256(_salt(engine) + b"\0" + payload).hexdigest()


def same_identity(
    engine: Engine, source: str, owner_project_id: str | None, digest: str, *, exclude: str | None = None
) -> IdentityMatch | None:
    """An existing connection of ``source`` in the same owner scope whose identity hash is ``digest``."""
    c = connections.c
    owner = (
        c.owner_project_id.is_(None) if owner_project_id is None else c.owner_project_id == owner_project_id
    )
    query = (
        select(c.connection_id, c.display_name)
        .where(c.source == source, owner, c.identity_hash == digest)
        .order_by(c.created_at, c.connection_id)
    )
    if exclude is not None:
        query = query.where(c.connection_id != exclude)
    with engine.connect() as conn:
        row = conn.execute(query).first()
    return None if row is None else IdentityMatch(str(row.connection_id), str(row.display_name))


def set_identity_hash(engine: Engine, connection_id: str, digest: str | None) -> None:
    """Record the identity of a connection whose credential just passed a test (a no-op without one)."""
    if digest is None:
        return
    with engine.begin() as conn:
        conn.execute(
            update(connections)
            .where(connections.c.connection_id == connection_id)
            .values(identity_hash=digest)
        )
