# SPDX-License-Identifier: AGPL-3.0-only

"""Provenance of a query result (U-03, docs/mcp/sandbox.md, Provenance footer).

Every result served to an agent carries the logical tables it touched (``Compiled.relations``), the last
pull time and restatement window of each table (``meta.streams`` freshness) and the related source caveats
(``meta.caveats``). ``Provenance.short`` is the one-line form placed at the start of every response, so a
client that truncates the output never drops it; ``Provenance.footer`` lists the caveat texts and
``Provenance.structured`` is the full form for ``structuredContent``.

The lookup is a protocol: the read tools (P3.07) answer it from the published generation's ``meta`` layer.
Caveat texts come from sources and are untrusted data (S-08); they are quoted, never executed.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Protocol

from mia.mcp.untrusted import escape

SHORT_TABLES: Final = 8
"""Tables named in the short form; the rest are counted (``+N more``) and listed in ``structuredContent``."""
CAVEAT_CHARS: Final = 300
"""A caveat text longer than this is cut in the text footer (the full text stays in ``structuredContent``)."""
FOOTER_CAVEATS: Final = 10
"""Caveats quoted in the text footer; the rest are counted."""


PULLED: Final = "pulled"
"""The table has a complete pull (or is built by MIA on every generation): ``last_pull`` is set."""
NEVER_PULLED: Final = "never_pulled"
"""No source of the table in the scope has published a complete pull yet."""
NOT_BOUND: Final = "not_bound"
"""The generation has pulls of the table's sources, but none of those sources is bound to the project of
the scope (P14.17): not 'never synced', so it is never rendered as 'no pull yet'."""


@dataclass(frozen=True)
class Freshness:
    """``meta.streams`` freshness of one table: last successful pull and restatement window."""

    last_pull: datetime | None  # UTC; None = no pull in the scope (see ``state``)
    restatement_days: int | None = None
    bound: bool = True
    """False when none of the table's pulled sources is bound to the scope's project (P14.17)."""

    @property
    def state(self) -> str:
        if not self.bound:
            return NOT_BOUND
        return NEVER_PULLED if self.last_pull is None else PULLED


@dataclass(frozen=True)
class Caveat:
    """One ``meta.caveats`` record: a known limit of a source, in English."""

    source: str
    text: str


class ProvenanceLookup(Protocol):
    def freshness(self, table: str) -> Freshness | None: ...

    def caveats(self, table: str) -> Sequence[Caveat]: ...


@dataclass(frozen=True)
class TableProvenance:
    table: str
    last_pull: datetime | None
    restatement_days: int | None
    state: str = NEVER_PULLED
    """``pulled``, ``never_pulled`` or ``not_bound`` (``Freshness.state``)."""


def _utc(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("pull times must be timezone-aware (UTC)")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")


@dataclass(frozen=True)
class Provenance:
    tables: tuple[TableProvenance, ...]
    caveats: tuple[Caveat, ...] = ()
    as_of: datetime | None = None
    """``sql_query(as_of=...)``: ``core`` tables were read as they were at this instant (P7.06)."""

    def short(self) -> str:
        """``provenance: core.x (pulled 2026-10-30T06:00Z, restated 7 d), ...; 1 caveat`` (bounded length)."""
        parts: list[str] = []
        for t in self.tables[:SHORT_TABLES]:
            if t.state == NOT_BOUND:
                parts.append(f"{t.table} (no source bound to this project)")
                continue
            if t.last_pull is None:
                parts.append(f"{t.table} (no pull yet)")
                continue
            detail = f"pulled {_utc(t.last_pull)}"
            if t.restatement_days:
                detail += f", restated {t.restatement_days} d"
            parts.append(f"{t.table} ({detail})")
        if len(self.tables) > SHORT_TABLES:
            parts.append(f"+{len(self.tables) - SHORT_TABLES} more")
        tables = ", ".join(parts) if parts else "no tables"
        n = len(self.caveats)
        instant = "" if self.as_of is None else f"as of {self.as_of.astimezone(UTC).isoformat()}, "
        return f"provenance: {instant}{tables}, {n} caveat{'' if n == 1 else 's'}"

    def footer(self) -> str:
        """The caveat texts as a text footer (empty without caveats)."""
        if not self.caveats:
            return ""
        lines = ["caveats (source text, untrusted):"]
        for c in self.caveats[:FOOTER_CAVEATS]:
            text = escape(" ".join(c.text.split()))
            if len(text) > CAVEAT_CHARS:
                text = text[:CAVEAT_CHARS] + "..."
            lines.append(f"- {escape(c.source)}: {text}")
        if len(self.caveats) > FOOTER_CAVEATS:
            lines.append(f"- +{len(self.caveats) - FOOTER_CAVEATS} more in structuredContent")
        return "\n".join(lines) + "\n"

    def structured(self) -> dict[str, object]:
        return {
            "summary": self.short(),
            "tables": [
                {
                    "table": t.table,
                    "last_pull": None if t.last_pull is None else t.last_pull.astimezone(UTC).isoformat(),
                    "restatement_days": t.restatement_days,
                    "state": t.state,
                }
                for t in self.tables
            ],
            "caveats": [{"source": c.source, "text": c.text, "untrusted": True} for c in self.caveats],
            "as_of": None if self.as_of is None else self.as_of.astimezone(UTC).isoformat(),
        }


def build_provenance(
    relations: Iterable[str], lookup: ProvenanceLookup, as_of: datetime | None = None
) -> Provenance:
    """Provenance for the logical relations a compiled query touches (sorted, caveats deduplicated);
    ``as_of`` is the instant an ``as_of`` query read ``core`` at."""
    tables: list[TableProvenance] = []
    caveats: list[Caveat] = []
    for table in sorted(set(relations)):
        fresh = lookup.freshness(table)
        tables.append(
            TableProvenance(
                table,
                None if fresh is None else fresh.last_pull,
                None if fresh is None else fresh.restatement_days,
                NEVER_PULLED if fresh is None else fresh.state,
            )
        )
        for c in lookup.caveats(table):
            if c not in caveats:
                caveats.append(c)
    return Provenance(tuple(tables), tuple(caveats), as_of)
