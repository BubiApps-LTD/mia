# SPDX-License-Identifier: AGPL-3.0-only

"""The warehouse publish state as the panel shows it (P11.50, U-03 honest freshness); shared with MCP
(``connections_list``, P17.03) through ``mia.manage``.

P11.32 records each rebuild and publish in ``settings`` (``mia.warehouse.publish_state``). The Overview
(``GET /api/projects/{id}``) and ``GET /api/connections`` return it as ``WarehousePublish``; the panel draws
a banner on Overview, Connections and Data while publishing fails ("New data has not been published
since <time>: <reason>. Agents see data as of <published_at>."). It is a panel banner, not a notification
(ADR-0020), and the error text is the stored, redacted one (S-01); it is shown only to the signed-in owner,
never to an agent (MCP serves the classified reason only, U-09).

``published_of`` also reads which lake accounts the published generation holds (``meta.pulls``), so a
connection's "Data available" requires one of its own accounts there (``connection_lake_accounts``).
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine

from mia.warehouse.publish_state import read_publish_state

__all__ = ["Published", "WarehousePublish", "published_of", "warehouse_publish"]

Reason = Literal["open_file_limit", "disk_full", "model_error", "other"]


class WarehousePublish(BaseModel):
    """The warehouse's publish state (P11.32): no number here is computed from data (U-01)."""

    model_config = ConfigDict(extra="forbid")

    failing: bool
    """Publishing has failed since ``publish_failing_since``: data pulled since then is not visible yet."""
    last_attempt_at: str | None
    """When the last rebuild started (ISO 8601 UTC)."""
    last_success_at: str | None
    """When the last generation was published by this data folder's writer (ISO 8601 UTC)."""
    publish_failing_since: str | None
    """The start of the first failed attempt since the last success; ``None`` while publishing works."""
    reason: Reason | None
    """The classified reason of the failure; ``None`` while publishing works."""
    error: str | None
    """The last failure's error text, redacted (S-01); ``None`` while publishing works."""
    generation: int | None
    """The published generation agents read now; ``None`` before the first one."""
    published_at: str | None
    """When that generation was published (ISO 8601 UTC): agents see data as of then."""


@dataclass(frozen=True)
class Published:
    """What the published generation holds, for the connection states (read once per request)."""

    generation: int | None = None
    published_at: datetime | None = None
    covered: dict[str, str] = field(default_factory=dict)
    """Per source, the newest day of data the published warehouse holds (``covered_through``, the newest
    ``meta.pulls.data_end`` of complete pulls, P14.15; never a requested window end); read per connection
    only (U-09)."""
    accounts: frozenset[tuple[str, str]] = frozenset()
    """Every (source, lake account) with a published pull."""


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def published_of(reader: Any) -> Published:
    """The published generation's number, time, per-source days and accounts; empty before one.

    ``reader`` is the app's ``ReadService`` (``generation_meta``) or ``None``."""
    if reader is None:
        return Published()
    try:
        meta = reader.generation_meta()
    except (RuntimeError, OSError, ValueError):
        return Published()  # the warehouse is unreadable now: the queue state still answers
    if meta is None:
        return Published()
    newest: dict[str, str] = {}
    for p in meta.pulls:
        if p.covered_through is not None and p.covered_through > newest.get(p.source, ""):
            newest[p.source] = str(p.covered_through)
    return Published(
        generation=getattr(meta, "n", None),
        published_at=getattr(meta, "published_at", None),
        covered=newest,
        accounts=frozenset(getattr(meta, "accounts", frozenset())),
    )


def warehouse_publish(engine: Engine, published: Published) -> WarehousePublish:
    state = read_publish_state(engine)
    return WarehousePublish(
        failing=state.failing,
        last_attempt_at=_iso(state.last_attempt_at),
        last_success_at=_iso(state.last_success_at),
        publish_failing_since=_iso(state.failing_since),
        reason=state.reason,  # type: ignore[arg-type]  # read_publish_state admits only REASONS
        error=state.error,
        generation=published.generation,
        published_at=_iso(published.published_at),
    )
