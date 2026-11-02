# SPDX-License-Identifier: AGPL-3.0-only

"""The applied changes of the action log, as the warehouse publishes them (P9.16).

``applied_changes`` reads the proposal actions of ``state.sqlite`` whose outcome is ``applied``,
``partially_applied``, ``reconciled_applied`` or ``reconciled_partially_applied`` (a manual step verified in
the panel ends ``applied`` too) and returns one ``AppliedChange`` per field the action changed and its
read-back confirmed: a field whose proposed value equals its value before (a routing dependency such as
Google's budget resource) is no change, and a partially applied action keeps only the fields its read-back
names as applied. Each change carries the values before and after as text, the time the request was sent
(the move to ``dispatching``, or to ``manual_required`` for a manual step), the time of the read-back that
settled it and the read-back's audit note.

Nothing secret leaves ``state.sqlite``: no approval, signature, payload digest, panel session, token,
idempotency key, rationale or evidence; only the action's own ids, its project, connection and entity, and
the touched field values the platform reported (U-08, U-09). The writer copies the rows into
``core.mia_actions`` (``mia.warehouse.actions``); ``hist.ad_entity_changes`` lists them as
``evidence = mia_action:<id>``.

This module holds no DuckDB code (``sandbox:test``).
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import Engine, select

from mia.state.schema import action_events, proposal_actions

APPLIED_STATUSES: Final = (
    "applied",
    "partially_applied",
    "reconciled_applied",
    "reconciled_partially_applied",
)
"""Final outcomes whose read-back confirmed at least one changed field."""

PARTIAL_STATUSES: Final = frozenset({"partially_applied", "reconciled_partially_applied"})
SENT_STATUSES: Final = frozenset({"dispatching", "manual_required"})
_APPLIED: Final = "applied "
_NOT_APPLIED: Final = "; not applied"


@dataclass(frozen=True)
class AppliedChange:
    """One field an approved MIA action changed, confirmed by its read-back."""

    action_id: str
    proposal_id: str
    project_id: str
    connection_id: str
    platform: str
    entity_type: str
    entity_id: str
    campaign_id: str
    action_type: str
    status: str
    field: str
    old_value: str | None
    new_value: str | None
    sent_at: datetime | None
    applied_at: datetime
    read_back: str | None


def value_text(value: Any) -> str | None:
    """A field value as text: a string as is, anything else as canonical JSON; ``None`` stays NULL."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def held_fields(status: str, changed: list[str], read_back: str | None) -> list[str]:
    """The changed fields the read-back confirmed.

    A fully applied action confirmed every changed field. A partially applied one names them in its audit
    note (``... applied a, b; not applied c``, ``mia.actions.approval``); only fields named there count, so a
    note cut at its length limit drops a field rather than claim it."""
    if status not in PARTIAL_STATUSES:
        return changed
    note = read_back or ""
    start = note.find(_APPLIED)
    end = note.find(_NOT_APPLIED, start + 1)
    if start < 0 or end < 0:
        return []
    listed = f", {note[start + len(_APPLIED) : end]}, "
    return [f for f in changed if f", {f}, " in listed]


def _when(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _changes(row: Mapping[str, Any], events: list[Mapping[str, Any]]) -> list[AppliedChange]:
    status = row["status"]
    final = next((e for e in reversed(events) if e["to_status"] == status and e["from_status"]), None)
    if final is None:  # pragma: no cover - every status move appends its event in the same transaction
        return []
    sent = next(
        (
            e
            for e in reversed(events)
            if e["event_id"] < final["event_id"] and e["to_status"] in SENT_STATUSES
        ),
        None,
    )
    before: dict[str, Any] = json.loads(row["before_state"])
    after: dict[str, Any] = json.loads(row["after_state"])
    changed = [f for f in sorted(after) if before.get(f) != after[f]]
    kind, _, entity_id = str(row["entity"]).partition("/")
    return [
        AppliedChange(
            action_id=row["action_id"],
            proposal_id=row["proposal_id"],
            project_id=row["project_id"],
            connection_id=row["connection_id"],
            platform=row["source"],
            entity_type=kind,
            entity_id=entity_id,
            campaign_id=row["campaign_id"],
            action_type=row["action_type"],
            status=status,
            field=f,
            old_value=value_text(before.get(f)),
            new_value=value_text(after[f]),
            sent_at=_when(sent["at"]) if sent is not None else None,
            applied_at=_when(final["at"]),
            read_back=final["detail"],
        )
        for f in held_fields(status, changed, final["detail"])
    ]


def applied_changes(engine: Engine) -> tuple[AppliedChange, ...]:
    """Every applied change of the action log, in a fixed order (action, field; T-04)."""
    a, e = proposal_actions.c, action_events.c
    with engine.connect() as conn:
        rows = conn.execute(
            select(proposal_actions).where(a.status.in_(APPLIED_STATUSES)).order_by(a.action_id)
        ).all()
        if not rows:
            return ()
        ids = [r.action_id for r in rows]
        by_action: dict[str, list[Mapping[str, Any]]] = {i: [] for i in ids}
        for chunk in range(0, len(ids), 500):
            for event in conn.execute(
                select(e.event_id, e.action_id, e.at, e.from_status, e.to_status, e.detail)
                .where(e.action_id.in_(ids[chunk : chunk + 500]))
                .order_by(e.action_id, e.event_id)
            ).all():
                by_action[event.action_id].append(dict(event._mapping))
    out: list[AppliedChange] = []
    for row in rows:
        out.extend(_changes(dict(row._mapping), by_action[row.action_id]))
    return tuple(out)
