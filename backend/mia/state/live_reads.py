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
warehouse run republishes ``hist.live_entity_reads`` without them.

Nothing secret is kept: no token, credential or agent text (U-08). This module holds no DuckDB code
(``sandbox:test``).
"""

import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import Engine, delete, insert, select

from mia.state.action_log import value_text
from mia.state.schema import live_entity_reads

MAX_READ_AGE: Final = timedelta(days=90)
"""A project's live reads older than this (before its newest read) are pruned."""
MAX_READS_PER_PROJECT: Final = 5000
"""At most this many live reads are kept per project; the oldest go first."""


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
    # Always with microseconds, so the stored texts sort as their times do (the retention compares them).
    return moment.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _when(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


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
    r = live_entity_reads.c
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
        conn.execute(
            delete(live_entity_reads).where(r.project_id == project_id, r.read_at < _iso(read_at - max_age))
        )
        newest = (
            select(r.read_id)
            .where(r.project_id == project_id)
            .order_by(r.read_at.desc(), r.read_id.desc())
            .limit(max_rows)
        )
        conn.execute(delete(live_entity_reads).where(r.project_id == project_id, r.read_id.not_in(newest)))
    return read_id


def live_reads(engine: Engine) -> tuple[LiveReadField, ...]:
    """Every field of every kept live read, ordered by read time, read and field (T-04)."""
    r = live_entity_reads.c
    with engine.connect() as conn:
        rows = conn.execute(select(live_entity_reads).order_by(r.read_at, r.read_id)).all()
    out: list[LiveReadField] = []
    for row in rows:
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
