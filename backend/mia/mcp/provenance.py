# SPDX-License-Identifier: AGPL-3.0-only

"""Provenance of a query result (U-03, docs/mcp/sandbox.md, Provenance footer).

Every result served to an agent carries the logical tables it touched (``Compiled.relations``), the last
pull time and restatement window of each table (``meta.streams`` freshness) and every caveat of those tables
(the catalog's pitfalls and a raw view's source caveats). ``Provenance.short`` is the one-line form placed at
the start of every response, so a client that truncates the output never drops it; ``Provenance.structured``
is the full form for ``structuredContent`` and always lists every caveat with its ``id`` (U-03).

``Provenance.footer`` is the text form of the caveats (P14.22, ADR-0035). The server is stateless, so it
cannot remember what a session already saw; instead the footer is targeted and deterministic: when the
columns a query references are known (``referenced``), it quotes all caveats marked ``always`` and all those
tagged with a referenced column (no count cap, P14.23), then one ``<table>: N more caveats`` line per
table for the rest. MIA's own
catalog notes are headed ``catalog notes (MIA)``; only source text is headed ``source text, untrusted``
(S-08), and both are quoted, never executed.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Final, Protocol

from mia.mcp.untrusted import escape

SHORT_TABLES: Final = 8
"""Tables named in the short form; the rest are counted (``+N more``) and listed in ``structuredContent``."""
CAVEAT_CHARS: Final = 300
"""A caveat text longer than this is cut in the text footer (the full text stays in ``structuredContent``)."""
FOOTER_CAVEATS: Final = 10
"""Caveats of one kind quoted in an untargeted text footer (columns unknown); the rest are counted. A targeted
footer quotes every relevant caveat: the revenue join core.transactions with core.fx_rates has more than ten,
and folding any of them hid a warning from the agent (P14.23)."""
MORE_WHERE: Final = "(structuredContent, catalog_describe)"
"""Where the caveats the text footer does not quote are (P14.22)."""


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
    """One caveat of a table: a catalog pitfall (MIA's note) or a source's declared caveat, in English.

    ``columns`` are the columns it concerns and ``always`` marks a table-wide caveat; a caveat with neither
    is quoted in the text footer only when the query's columns are unknown (P14.22)."""

    source: str
    text: str
    columns: tuple[str, ...] = ()
    always: bool = True
    untrusted: bool = True
    """True for source text (S-08); False for MIA's own catalog notes."""
    id: str = ""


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
    quoted: tuple[bool, ...] | None = None
    """Per caveat: whether the text footer quotes it; None quotes every caveat (columns unknown)."""
    more: tuple[tuple[str, int], ...] = ()
    """(table, caveats of that table the text footer does not quote), in table order."""
    answer: str | None = None
    """Where the rows come from when not from a published generation (P15.18): the pull a tool built its
    page from, e.g. ``source_query_ga4`` before the warehouse publish that holds the pull."""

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
        answer = "" if self.answer is None else f"; {self.answer}"
        return f"provenance: {instant}{tables}, {n} caveat{'' if n == 1 else 's'}{answer}"

    def footer(self) -> str:
        """The caveats as a text footer: MIA's catalog notes, then source text, then the counted rest."""
        mask = self.quoted or (True,) * len(self.caveats)
        cap = FOOTER_CAVEATS if self.quoted is None else len(self.caveats)
        shown = [c for c, q in zip(self.caveats, mask, strict=True) if q]
        lines: list[str] = []
        for heading, untrusted in (
            ("catalog notes (MIA):", False),
            ("caveats (source text, untrusted):", True),
        ):
            group = [c for c in shown if c.untrusted is untrusted]
            if group:
                lines.append(heading)
                lines += [f"- {escape(c.source)}: {_quote_text(c.text)}" for c in group[:cap]]
                if len(group) > cap:
                    lines.append(f"- +{len(group) - cap} more in structuredContent")
        lines += [
            f"{escape(table)}: {n} more caveat{'' if n == 1 else 's'} {MORE_WHERE}" for table, n in self.more
        ]
        return "\n".join(lines) + "\n" if lines else ""

    def structured(self) -> dict[str, object]:
        answer: dict[str, object] = {} if self.answer is None else {"answer": self.answer}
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
            "caveats": [
                {
                    "id": c.id,
                    "source": c.source,
                    "text": c.text,
                    "untrusted": c.untrusted,
                    "columns": list(c.columns),
                    "always": c.always,
                }
                for c in self.caveats
            ],
            "as_of": None if self.as_of is None else self.as_of.astimezone(UTC).isoformat(),
            **answer,
        }


def build_provenance(
    relations: Iterable[str],
    lookup: ProvenanceLookup,
    as_of: datetime | None = None,
    *,
    referenced: Mapping[str, Collection[str]] | None = None,
) -> Provenance:
    """Provenance for the logical relations a compiled query touches (sorted, caveats deduplicated);
    ``as_of`` is the instant an ``as_of`` query read ``core`` at.

    ``referenced`` maps each relation to the columns the query references (``Compiled.referenced``); with it
    the text footer quotes only the ``always`` caveats and those tagged with a referenced column (P14.22).
    Without it (a tool that serves whole tables) every caveat is quoted."""
    tables: list[TableProvenance] = []
    caveats: list[Caveat] = []
    quoted: list[bool] = []
    counted: list[str | None] = []  # the table whose "N more" line counts the caveat
    more: dict[str, int] = {}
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
        used = None if referenced is None else {c.lower() for c in referenced.get(table, ())}
        for i, found in enumerate(lookup.caveats(table), start=1):
            c = found if found.id else replace(found, id=f"{table}#{i}")
            relevant = used is None or c.always or any(col.lower() in used for col in c.columns)
            known = next(
                (k for k, have in enumerate(caveats) if (have.source, have.text) == (c.source, c.text)), None
            )
            if known is not None:  # shared by an earlier table: quoted once, counted once
                owner = counted[known]
                if relevant and owner is not None:
                    quoted[known], counted[known] = True, None
                    more[owner] -= 1
                continue
            caveats.append(c)
            quoted.append(relevant)
            counted.append(None if relevant else table)
            if not relevant:
                more[table] = more.get(table, 0) + 1
    return Provenance(
        tuple(tables),
        tuple(caveats),
        as_of,
        None if referenced is None else tuple(quoted),
        tuple((t, n) for t, n in more.items() if n),
    )


def _quote_text(text: str) -> str:
    quoted = escape(" ".join(text.split()))
    return quoted if len(quoted) <= CAVEAT_CHARS else quoted[:CAVEAT_CHARS] + "..."
