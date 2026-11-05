# SPDX-License-Identifier: AGPL-3.0-only

"""Names of discovered parts in ``state.sqlite`` ``part_names`` (P13.26, docs/panel/panel.md).

A connection's discovery reports, next to each part's ID, the name the source gives it (the Google Ads
account "Snap Notes Ads" for customer ``1234567890``) and a short detail (its currency). The panel keeps the
last reported name so the Guardrails page, the Sources tab and the Manage dialog can name an account
instead of showing a bare ID. Names are source text: untrusted (S-08), never computed (U-01) and never a
credential (U-08). A part the next discovery no longer reports keeps its last name.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Engine, select
from sqlalchemy.dialects.sqlite import insert as upsert

from mia.state.schema import part_names

__all__ = ["MAX_NAME", "PartName", "PartNameStore"]

MAX_NAME: Final = 200
"""A longer reported name is cut; the panel shows it as text only."""


@dataclass(frozen=True)
class PartName:
    connection_id: str
    selector_type: str
    selector_value: str
    name: str
    detail: str | None
    updated_at: str = ""
    """When the last discovery reported it (ISO 8601 UTC); the newest discovery names the current account."""


def _clip(value: str | None) -> str | None:
    if value is None:
        return None
    text = " ".join(value.split())
    return text[:MAX_NAME] if text else None


class PartNameStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def save(self, connection_id: str, found: Iterable[tuple[str, str, str | None, str | None]]) -> None:
        """Keep the reported ``(selector_type, selector_value, name, detail)`` of each part with a name."""
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = [
            {
                "connection_id": connection_id,
                "selector_type": kind,
                "selector_value": value,
                "name": name,
                "detail": _clip(detail),
                "updated_at": now,
            }
            for kind, value, raw, detail in found
            if (name := _clip(raw)) is not None
        ]
        if not rows:
            return
        with self._engine.begin() as conn:
            for row in rows:
                statement = upsert(part_names).values(**row)
                conn.execute(
                    statement.on_conflict_do_update(
                        index_elements=["connection_id", "selector_type", "selector_value"],
                        set_={
                            "name": statement.excluded.name,
                            "detail": statement.excluded.detail,
                            "updated_at": statement.excluded.updated_at,
                        },
                    )
                )

    def all(self) -> dict[tuple[str, str, str], PartName]:
        """Every kept name by ``(connection_id, selector_type, selector_value)``."""
        with self._engine.connect() as conn:
            rows = conn.execute(select(part_names)).mappings().all()
        return {
            (r["connection_id"], r["selector_type"], r["selector_value"]): PartName(
                connection_id=r["connection_id"],
                selector_type=r["selector_type"],
                selector_value=r["selector_value"],
                name=r["name"],
                detail=r["detail"],
                updated_at=r["updated_at"],
            )
            for r in rows
        }
