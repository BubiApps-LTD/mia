# SPDX-License-Identifier: AGPL-3.0-only

"""The live entity reads ``live_entity_get`` served (P9.18), as ``state.sqlite`` keeps them and the
warehouse publishes them.

``record_live_read`` keeps one read: the entity's values as the platform returned them, its project, the
connection it was read through and the campaign whose project binding was checked (U-09). ``live_reads``
returns one ``LiveReadField`` per field of every read, the value as text (``value_text``: strings as is,
anything else as canonical JSON), in a fixed order (read time, read, field; T-04). The writer copies them
into ``hist.live_entity_reads`` (``mia.warehouse.live_reads``).

Retention (P9.19): keeping a read prunes the same project's reads older than ``MAX_READ_AGE`` before the new
read's time and, beyond the newest ``MAX_READS_PER_PROJECT``, the oldest ones, in the same transaction. These
rows are observations kept in ``state.sqlite``, not raw pull files (V-01/U-04 do not apply); the next
warehouse run republishes ``hist.live_entity_reads`` without them. Since a read only prunes on insert, a
project already over the limits (reads kept before P9.19, or limits lowered) would stay over them; so
``live_reads``, which every publisher calls to feed the warehouse, first prunes each project against its own
newest read (P9.20).

Nothing secret is kept: no token, credential or agent text (U-08). This module holds no DuckDB code
(``sandbox:test``).
"""

import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import Connection, Engine, delete, insert, select

from mia.state.action_log import value_text
from mia.state.schema import live_entity_reads

MAX_READ_AGE: Final = timedelta(days=90)
"""A project's live reads older than this (before its newest read) are pruned."""
MAX_READS_PER_PROJECT: Final = 5000
"""At most this many live reads are kept per project; the oldest go first."""
_DELETE_CHUNK: Final = 500


@dataclass(frozen=True)
class LiveReadField:
    """One field of one live read of an ad entity."""

    read_id: str
    project_id: str
    connection_id: str
    platform: str
    entity_type: str
    entity_id: str
    campaign_id: str
    field: str
    value: str | None
    read_at: datetime


def _iso(moment: datetime) -> str:
    # Always with microseconds; reads kept before P9.19 may lack them, so order and retention parse the times.
    return moment.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _when(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _prune(conn: Connection, project_id: str, newest: datetime, max_age: timedelta, max_rows: int) -> None:
    """Drop project reads older than ``max_age`` before ``newest`` and beyond the newest ``max_rows``."""
    r = live_entity_reads.c
    # Decided on parsed times, not stored texts: reads kept before P9.19 lack zero microseconds,
    # so their texts do not sort as their times do.
    rows = conn.execute(select(r.read_id, r.read_at).where(r.project_id == project_id)).all()
    cutoff = _when(_iso(newest - max_age))
    by_age = sorted(((_when(row.read_at), row.read_id) for row in rows), reverse=True)
    doomed = [rid for i, (moment, rid) in enumerate(by_age) if i >= max_rows or moment < cutoff]
    for start in range(0, len(doomed), _DELETE_CHUNK):
        chunk = doomed[start : start + _DELETE_CHUNK]
        conn.execute(delete(live_entity_reads).where(r.project_id == project_id, r.read_id.in_(chunk)))


def record_live_read(
    engine: Engine,
    *,
    project_id: str,
    connection_id: str,
    source: str,
    entity_kind: str,
    entity_id: str,
    campaign_id: str,
    fields: Mapping[str, Any],
    read_at: datetime,
    max_age: timedelta = MAX_READ_AGE,
    max_rows: int = MAX_READS_PER_PROJECT,
) -> str:
    """Keep one live read and prune the project's reads past the retention limits; returns its ``read_id``."""
    read_id = f"read_{secrets.token_hex(8)}"
    with engine.begin() as conn:
        conn.execute(
            insert(live_entity_reads).values(
                read_id=read_id,
                project_id=project_id,
                connection_id=connection_id,
                source=source,
                entity_kind=entity_kind,
                entity_id=entity_id,
                campaign_id=campaign_id,
                fields=json.dumps(dict(fields), sort_keys=True, default=str),
                read_at=_iso(read_at),
            )
        )
        _prune(conn, project_id, read_at, max_age, max_rows)
    return read_id


def live_reads(
    engine: Engine, *, max_age: timedelta = MAX_READ_AGE, max_rows: int = MAX_READS_PER_PROJECT
) -> tuple[LiveReadField, ...]:
    """Every field of every kept live read, ordered by read time, read and field (T-04).

    Each project is first pruned to the retention limits against its newest read (P9.20), in the same
    transaction as the read, so the publisher never republishes an over-limit project.
    """
    r = live_entity_reads.c
    with engine.begin() as conn:
        newest: dict[str, datetime] = {}
        for row in conn.execute(select(r.project_id, r.read_at)).all():
            moment = _when(row.read_at)
            newest[row.project_id] = max(moment, newest.get(row.project_id, moment))
        for project_id in sorted(newest):
            _prune(conn, project_id, newest[project_id], max_age, max_rows)
        stored = conn.execute(select(live_entity_reads)).all()
    out: list[LiveReadField] = []
    for row in sorted(stored, key=lambda row: (_when(row.read_at), row.read_id)):  # by time, not stored text
        fields: dict[str, Any] = json.loads(row.fields)
        out.extend(
            LiveReadField(
                read_id=row.read_id,
                project_id=row.project_id,
                connection_id=row.connection_id,
                platform=row.source,
                entity_type=row.entity_kind,
                entity_id=row.entity_id,
                campaign_id=row.campaign_id,
                field=name,
                value=value_text(fields[name]),
                read_at=_when(row.read_at),
            )
            for name in sorted(fields)
        )
    return tuple(out)
