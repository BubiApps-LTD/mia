# SPDX-License-Identifier: AGPL-3.0-only

"""Token budget and paging of query results (U-03, docs/mcp/sandbox.md, Limits).

- ``render(result, budget)`` turns a result into one page: the short provenance first (truncation never
  drops it), the untrusted marker and the result's warnings (a sum over a not_additive column, P14.22), then
  a compact CSV table, then the paging note, the statement's own LIMIT note and the caveat footer. The page
  fits about 8,000 tokens by default and at most about 20,000 even when more is asked for; tokens are counted
  conservatively as one per three UTF-8 bytes. Rows that do not fit are paged with a ``query_id`` and a
  "filter or aggregate in SQL" warning. ``Page.structured`` holds the same page for ``structuredContent``
  (the text is not repeated as JSON).
- ``ResultCache`` keeps results for ``sql_page``. A ``query_id`` is bound to a ``Binding`` (token ID +
  project scope + permission version); any other binding, an expired or an unknown ``query_id`` gets the
  same ``QueryIdDenied`` so nothing leaks about other tokens or projects (U-09).
"""

import csv
import hashlib
import io
import json
import math
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from datetime import time as dtime
from decimal import Decimal
from typing import Final, Protocol
from uuid import UUID

from mia.mcp.provenance import SHORT_TABLES, Provenance
from mia.mcp.sandbox.compiler import Scope
from mia.mcp.tokens import MiaAccessToken
from mia.mcp.untrusted import escape, marker_line, page_mark, text_columns

DEFAULT_BUDGET: Final = 8_000
MAX_BUDGET: Final = 20_000
MIN_BUDGET: Final = 1_000
BYTES_PER_TOKEN: Final = 3
CELL_CHARS: Final = 200
"""A cell longer than this is cut and marked with ``...`` (text and structured form alike)."""
WARNING: Final = "more rows: call sql_page with this query_id, or filter/aggregate in SQL"
SOURCE_LIMIT_NOTE: Final = "the query returned more rows than the worker keeps; filter/aggregate in SQL"
OWN_LIMIT_NOTE: Final = "the statement's own LIMIT {n} was reached; more rows may match"
"""A result of exactly the outermost LIMIT's rows may be cut by it (P14.22); ``complete`` keeps its paging
meaning (every row of the result was served)."""
_QID_BYTES: Final = 16
_TAIL_RESERVE: Final = 200  # bytes for the rows line, warning and query_id line
_ROW_RESERVE: Final = 400
"""Bytes an oversized footer always leaves for the column header and at least one row while rows remain
(P14.25): without them a long caveat footer took the whole page, no row was shown and paging never ended."""


def tokens(text: str) -> int:
    """Conservative token count: one token per three UTF-8 bytes."""
    return math.ceil(len(text.encode("utf-8")) / BYTES_PER_TOKEN)


def resolve_budget(budget: int | None) -> int:
    """The page budget in tokens: 8,000 by default, capped at 20,000, at least 1,000."""
    if budget is None:
        return DEFAULT_BUDGET
    if isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0:
        raise ValueError("the token budget must be a positive integer")
    return max(MIN_BUDGET, min(budget, MAX_BUDGET))


def new_query_id() -> str:
    return "q-" + secrets.token_hex(_QID_BYTES)


class Renderable(Protocol):
    @property
    def columns(self) -> Sequence[str]: ...

    @property
    def rows(self) -> Sequence[Sequence[object]]: ...

    @property
    def provenance(self) -> str: ...


@dataclass(frozen=True)
class QueryResult:
    """A worker result with its provenance; ``provenance`` is the short form, ``detail`` the full one."""

    columns: tuple[str, ...]
    rows: Sequence[Sequence[object]]
    provenance: str
    detail: Provenance | None = None
    source_truncated: bool = False  # the worker stopped at its row cap
    warnings: tuple[str, ...] = ()
    """Documentation the query's use of a column calls for, e.g. a sum over a not_additive column (P14.22)."""
    outer_limit: int | None = None
    """The literal LIMIT of the statement's outermost query (``Compiled.outer_limit``)."""

    @classmethod
    def of(
        cls,
        columns: Sequence[str],
        rows: Sequence[Sequence[object]],
        provenance: Provenance,
        *,
        source_truncated: bool = False,
        warnings: Sequence[str] = (),
        outer_limit: int | None = None,
    ) -> "QueryResult":
        return cls(
            tuple(columns),
            rows,
            provenance.short(),
            provenance,
            source_truncated,
            tuple(warnings),
            outer_limit,
        )


@dataclass(frozen=True)
class Page:
    text: str
    rows_shown: int
    query_id: str | None  # handle for the next page; None when this page ends the result
    offset: int = 0
    structured: dict[str, object] = field(default_factory=dict)


def _cut(text: str, chars: int = CELL_CHARS) -> str:
    return text if len(text) <= chars else text[:chars] + "..."


def _plain(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime | date | dtime):
        return value.isoformat()
    if isinstance(value, bytes | bytearray | memoryview):
        return "0x" + bytes(value).hex()
    return str(value)


def _text(value: object) -> object:
    """A cell of the text form (S-08): a number stays bare; anything else becomes one visible, quoted line
    (``mia.mcp.untrusted.escape``), cut at 200 chars. Every text cell is quoted, so no row line can start
    with source text that poses as MIA output (a ``provenance:`` or marker line, a heading)."""
    if isinstance(value, int | float | Decimal) and not isinstance(value, bool):
        return value
    return _cut(escape(_plain(value)))


def _json_cell(value: object) -> object:
    """JSON-safe cell: money stays exact (``Decimal`` as string, V-04), long values are cut."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal | UUID):
        return str(value)
    if isinstance(value, list | tuple):
        return _cut(json.dumps([_json_cell(v) for v in value], ensure_ascii=False))
    if isinstance(value, dict):
        return _cut(json.dumps({str(k): _json_cell(v) for k, v in value.items()}, ensure_ascii=False))
    return _cut(_plain(value))


def _line(values: Sequence[object]) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n", quoting=csv.QUOTE_NONNUMERIC).writerow([_text(v) for v in values])
    return buf.getvalue()


def _clip(line: str, max_bytes: int) -> str:
    """Cut a line to ``max_bytes`` UTF-8 bytes (on a character boundary), marked with ``...``."""
    raw = line.encode("utf-8")
    if len(raw) <= max_bytes:
        return line
    keep = max(0, max_bytes - 5)
    return raw[:keep].decode("utf-8", errors="ignore") + "...\n"


TRUNCATED_NOTE: Final = (
    "caveat footer truncated: {n} of {total} caveats not shown here; the full list is in structuredContent "
    "(provenance.caveats) and catalog_describe {tables}"
)
"""The line that ends a clipped caveat footer (P14.25 check): the agent always learns caveats are missing."""


def _fit_footer(footer: str, max_bytes: int, detail: Provenance) -> str:
    """The caveat footer cut to whole lines within ``max_bytes``, ended by ``TRUNCATED_NOTE``.

    A caveat line is never cut mid-text; the note counts the caveats the kept lines do not quote and names
    where the full list is (``structuredContent`` always carries every caveat, U-03)."""
    total = len(detail.caveats)
    tables = ", ".join(t.table for t in detail.tables[:SHORT_TABLES]) or "<table>"
    lines = footer.splitlines(keepends=True)
    kept: list[str] = []
    used = 0
    while True:
        quoted = sum(1 for line in kept if line.startswith("- ") and not line.startswith("- +"))
        note = TRUNCATED_NOTE.format(n=total - quoted, total=total, tables=tables) + "\n"
        nxt = lines[len(kept)] if len(kept) < len(lines) else None
        if nxt is None or used + len(nxt.encode("utf-8")) + len(note.encode("utf-8")) > max_bytes:
            break
        kept.append(nxt)
        used += len(nxt.encode("utf-8"))
    while kept and kept[-1].rstrip("\n").endswith(":") and not kept[-1].startswith("- "):
        kept.pop()  # never end on a heading with no caveat under it
    quoted = sum(1 for line in kept if line.startswith("- ") and not line.startswith("- +"))
    note = TRUNCATED_NOTE.format(n=total - quoted, total=total, tables=tables) + "\n"
    return _clip("".join(kept) + note, max_bytes)


def render(
    result: Renderable, budget: int | None = None, *, offset: int = 0, query_id: str | None = None
) -> Page:
    """One page of ``result`` from row ``offset``, within the token budget, provenance first.

    When rows remain, the page carries ``query_id`` (a new one unless given) for the next page.
    """
    limit_bytes = resolve_budget(budget) * BYTES_PER_TOKEN
    rows = result.rows
    total = len(rows)
    if offset < 0 or offset > total:
        raise ValueError("offset outside the result")
    detail: Provenance | None = getattr(result, "detail", None)
    source_truncated = bool(getattr(result, "source_truncated", False))
    warnings = [str(w) for w in getattr(result, "warnings", ())]
    outer_limit = getattr(result, "outer_limit", None)
    limit_reached = (
        outer_limit if outer_limit is not None and outer_limit > 0 and total == outer_limit else None
    )

    untrusted = [result.columns[i] for i in text_columns(len(result.columns), rows)]
    head = result.provenance + "\n" + marker_line(untrusted) + "".join(f"{escape(w)}\n" for w in warnings)
    footer = detail.footer() if detail is not None else ""
    note = SOURCE_LIMIT_NOTE + "\n" if source_truncated else ""
    if limit_reached is not None:
        note += OWN_LIMIT_NOTE.format(n=limit_reached) + "\n"
    reserve = _TAIL_RESERVE + (_ROW_RESERVE if offset < total else 0)
    fixed = len((head + footer + note).encode("utf-8")) + reserve
    if fixed > limit_bytes:  # an oversized footer gives way; the provenance line never does
        room_left = max(0, limit_bytes - len((head + note).encode("utf-8")) - reserve)
        footer = _fit_footer(footer, room_left, detail) if detail is not None else _clip(footer, room_left)
    fixed = len((head + footer + note).encode("utf-8")) + _TAIL_RESERVE
    room = limit_bytes - fixed

    header = _clip(_line(result.columns), max(0, room // 2))
    room -= len(header.encode("utf-8"))
    body: list[str] = []
    shown = 0
    for row in rows[offset:]:
        line = _line(row)
        size = len(line.encode("utf-8"))
        if size > room:
            if shown == 0 and room > 5:  # a single huge row still makes progress
                body.append(_clip(line, room))
                shown = 1
            break
        body.append(line)
        room -= size
        shown += 1

    end = offset + shown
    more = end < total
    next_id = (query_id or new_query_id()) if more else None
    tail = f"rows {offset + 1 if shown else offset}-{end} of {total}\n" if (more or offset) else ""
    if more:
        tail += f"{WARNING}\nquery_id: {next_id}\n"
    text = head + header + "".join(body) + tail + note + footer

    structured: dict[str, object] = {
        "provenance": detail.structured() if detail is not None else {"summary": result.provenance},
        "untrusted": page_mark([_cut(str(c)) for c in untrusted]),
        "columns": [_cut(str(c)) for c in result.columns],
        "rows": [[_json_cell(v) for v in row] for row in rows[offset:end]],
        "offset": offset,
        "rows_shown": shown,
        "total_rows": total,
        "complete": not more and not source_truncated,
        "query_id": next_id,
        "warning": WARNING if more else (SOURCE_LIMIT_NOTE if source_truncated else None),
        "warnings": warnings,
        "limit_reached": limit_reached,
    }
    return Page(text, shown, next_id, offset, structured)


# --- query_id handles ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Binding:
    """What a ``query_id`` is bound to: the token, the project scope and the permission version."""

    token_id: str
    project: str  # a project ID, or "portfolio"
    permission_version: str


def permission_version(scopes: Collection[str], projects: Collection[str] | None, *extra: str) -> str:
    """A digest of what a token may read; any change makes earlier ``query_id`` handles unusable."""
    payload = json.dumps(
        {
            "scopes": sorted(scopes),
            "projects": None if projects is None else sorted(projects),
            "extra": list(extra),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def binding_for(token: MiaAccessToken, scope: Scope, *extra: str) -> Binding:
    """The binding of a result read with ``token`` in ``scope`` (``extra``: later policy inputs, P3.09)."""
    project = "portfolio" if scope.portfolio else str(scope.project)
    return Binding(token.token_id, project, permission_version(token.scopes, token.projects, *extra))


class QueryIdDenied(LookupError):  # noqa: N818 - names the event
    """The ``query_id`` is unknown, expired or bound to another token, project or permission version."""

    def __init__(self) -> None:
        super().__init__("unknown or expired query_id; run the query again")


@dataclass
class _Entry:
    binding: Binding
    result: Renderable
    expires: float
    cursors: list[str]


class ResultCache:
    """Results kept for ``sql_page``, bound per ``Binding``; least recently used first out, with a TTL."""

    def __init__(
        self,
        *,
        ttl_s: float = 900.0,
        max_results: int = 32,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_s
        self._max = max_results
        self._clock = clock
        self._results: OrderedDict[str, _Entry] = OrderedDict()
        self._cursors: dict[str, tuple[str, int]] = {}
        self._lock = threading.Lock()

    def _drop(self, rid: str) -> None:
        entry = self._results.pop(rid, None)
        if entry is not None:
            for qid in entry.cursors:
                self._cursors.pop(qid, None)

    def _expire(self, now: float) -> None:
        for rid in [r for r, e in self._results.items() if e.expires <= now]:
            self._drop(rid)

    def _page(self, rid: str, entry: _Entry, offset: int, budget: int | None) -> Page:
        page = render(entry.result, budget, offset=offset)
        if page.query_id is not None:
            self._cursors[page.query_id] = (rid, offset + page.rows_shown)
            entry.cursors.append(page.query_id)
        return page

    def first_page(self, binding: Binding, result: Renderable, budget: int | None = None) -> Page:
        with self._lock:
            now = self._clock()
            self._expire(now)
            rid = secrets.token_hex(_QID_BYTES)
            entry = _Entry(binding, result, now + self._ttl, [])
            page = self._page(rid, entry, 0, budget)
            if page.query_id is not None:  # only a paged result is kept
                self._results[rid] = entry
                while len(self._results) > self._max:
                    self._drop(next(iter(self._results)))
            return page

    def clear(self) -> None:
        """Forget every kept result (an erasure, P17.30: a kept page may hold the erased person's rows)."""
        with self._lock:
            self._results.clear()
            self._cursors.clear()

    def next_page(self, binding: Binding, query_id: str, budget: int | None = None) -> Page:
        with self._lock:
            now = self._clock()
            self._expire(now)
            cursor = self._cursors.get(query_id)
            entry = None if cursor is None else self._results.get(cursor[0])
            if cursor is None or entry is None or entry.binding != binding:
                raise QueryIdDenied
            rid, offset = cursor
            self._results.move_to_end(rid)
            entry.expires = now + self._ttl
            return self._page(rid, entry, offset, budget)
