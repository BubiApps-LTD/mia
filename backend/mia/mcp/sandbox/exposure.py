# SPDX-License-Identifier: AGPL-3.0-only

"""The exposure policy of the query sandbox (P3.09, S-10, ADR-0023, docs/mcp/sandbox.md#exposure-policy).

Two inputs decide what an agent query may see beyond the project scope:

- ``Exposure`` comes from the published generation's catalog (``meta.columns``): every documented column's
  ``pii_class`` and ``mcp_exposure``. ``show`` columns pass unchanged, ``hash`` columns are replaced by a
  consistent keyed hash (the same value gives the same hash in every table and query, so the agent can still
  join on it), ``hide`` columns are not in the relation at all. A column without a catalog entry is ``show``.
  A relation is **user-level** when one of its documented columns has a ``pii_class`` other than ``none``;
  ``raw`` relations have no column catalog and are treated as user-level too (their columns are not
  classified, so the switch cannot vouch for them).
- ``Policy`` comes from the calling token and the installation: the per-installation hash key, the token's
  table allowlist (``None`` = every table) and its "user-level tables" switch.

The compiler applies both while it rewrites each relation (``mia.mcp.sandbox.compiler``). The hash key is a
random per-installation value (``mia.state.settings.mcp_hash_key``); it is in the compiled text only, never
in a result: ``EXPLAIN`` over a hashed column is refused and error text is redacted (``redact``).
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

SHOW: Final = "show"
HASH: Final = "hash"
HIDE: Final = "hide"
EXPOSURES: Final = (SHOW, HASH, HIDE)
NO_PII: Final = "none"
ALWAYS_READABLE: Final = frozenset({"meta.datasets", "meta.columns"})
"""Catalog documentation: readable by every token, whatever its table allowlist."""
UNCLASSIFIED_SCHEMAS: Final = frozenset({"raw"})
"""Schemas without a column catalog: user-level for the switch."""
_CONTEXT: Final = re.compile(r"\n?\s*LINE \d+:.*", re.DOTALL)


@dataclass(frozen=True)
class Exposure:
    """``mcp_exposure`` per documented column and the user-level relations of one generation."""

    columns: Mapping[str, Mapping[str, str]] = field(default_factory=dict)  # relation -> column -> exposure
    user_level: frozenset[str] = frozenset()

    @classmethod
    def from_catalog(cls, entries: Iterable[tuple[str, str, str | None, str | None]]) -> "Exposure":
        """Build from ``(relation, column, pii_class, mcp_exposure)`` rows of ``meta.columns``."""
        columns: dict[str, dict[str, str]] = {}
        user_level: set[str] = set()
        for relation, column, pii_class, exposure in entries:
            name = str(relation).lower()
            value = str(exposure or SHOW).lower()
            if value not in EXPOSURES:
                raise ValueError(f"{name}.{column}: unknown mcp_exposure {value!r}")
            columns.setdefault(name, {})[str(column).lower()] = value
            if (pii_class or NO_PII) != NO_PII:
                user_level.add(name)
        return cls(columns, frozenset(user_level))

    def of(self, relation: str, column: str) -> str:
        return self.columns.get(relation.lower(), {}).get(column.lower(), SHOW)

    def is_user_level(self, relation: str) -> bool:
        name = relation.lower()
        return name in self.user_level or name.partition(".")[0] in UNCLASSIFIED_SCHEMAS

    def digest(self) -> str:
        """A short digest of the policy; part of the ``query_id`` binding (a changed policy voids handles)."""
        payload = json.dumps(
            {
                "columns": {r: dict(sorted(c.items())) for r, c in sorted(self.columns.items())},
                "user_level": sorted(self.user_level),
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Policy:
    """What the caller may see: the installation's hash key and the token's table access."""

    hash_key: str = ""
    tables: frozenset[str] | None = None  # None = every table
    user_level_tables: bool = True

    @classmethod
    def of(cls, hash_key: str, tables: Iterable[str] | None, user_level_tables: bool) -> "Policy":
        allowed = None if tables is None else frozenset(t.lower() for t in tables)
        return cls(hash_key, allowed, bool(user_level_tables))

    def refusal(self, relation: str, exposure: Exposure) -> str | None:
        """Why this token may not read ``relation``; ``None`` when it may."""
        name = relation.lower()
        if name in ALWAYS_READABLE:
            return None
        if self.tables is not None and name not in self.tables:
            return f"{name} is not in this token's table allowlist"
        if not self.user_level_tables and exposure.is_user_level(name):
            return f"{name} is a user-level table and user-level tables are disabled for this token"
        return None

    def readable(self, relation: str, exposure: Exposure) -> bool:
        return self.refusal(relation, exposure) is None

    def digest(self) -> str:
        """The token side of the binding digest (never the hash key itself)."""
        payload = json.dumps(
            {
                "tables": None if self.tables is None else sorted(self.tables),
                "user_level_tables": self.user_level_tables,
                "key": hashlib.sha256(self.hash_key.encode("utf-8")).hexdigest()[:16],
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def redact(self, message: str) -> str:
        """Error text without the hash key or the query-text context DuckDB appends (``LINE n: ...``)."""
        text = message
        if self.hash_key and self.hash_key in text:
            text = text.replace(self.hash_key, "***")
        if self.hash_key:
            text = _CONTEXT.sub("", text)
        return text
