# SPDX-License-Identifier: AGPL-3.0-only

"""The service behind the MCP read tools (P3.07, docs/mcp/tools.md): the project model, the catalog, sync
state and sandboxed SQL, always within what the calling token may read (U-09).

Where each answer comes from:

- the project model (``projects_list``, ``project_resolve``, ``project_overview``, ``mia_overview``) and the
  sync state (jobs, schedule, gaps) are read from ``state.sqlite``; a token restricted to some projects
  sees only those projects and the connections and sources bound to them;
- everything read from the warehouse goes through the query worker, which has the published generation
  open READ_ONLY (T-01). Agent SQL (``sql_query``, ``entity_history``, ``catalog_describe`` samples) is
  compiled for the requested scope by the permission-aware compiler (U-09, S-02) and rendered within the
  token budget with its provenance first (U-03, ``mia.mcp.budget``); the fixed metadata queries of this
  module (``duckdb_columns()``, ``meta.datasets``, ``meta.columns``, ``meta.pulls``) carry no agent text;
- the exposure policy (P3.09, S-10) comes with every compile: the generation's ``mcp_exposure`` per column
  (consistent hash, hide) and the token's table allowlist and user-level switch. The catalog tools list only
  the tables the token may read, and a ``query_id`` is bound to the policy as well;
- freshness is the last complete pull of each ``<source>/<stream>`` a table is built from; in project scope
  only the sources bound to the project count. Tables built from MIA's own state carry the generation's
  publish time. Caveats are the table's documented pitfalls from the catalog.

Nothing here computes a metric (U-01): counts of bindings, pulls, jobs and gaps are bookkeeping, and the
SQL an agent sends is the only analysis.
"""

import difflib
import functools
import hashlib
import json
import re
import threading
import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

from mcp.server.auth.provider import AccessToken
from sqlalchemy import Engine, select
from sqlglot import exp

from mia import __version__
from mia.actions.store import pending_counts
from mia.build import build_id
from mia.connectors.stale_auth import AuthRecovery
from mia.manage.projects import project_bindings, usable_connections
from mia.manage.publish import published_of, warehouse_publish
from mia.mcp.budget import (
    BYTES_PER_TOKEN,
    Binding,
    Page,
    QueryIdDenied,
    QueryResult,
    ResultCache,
    binding_for,
    resolve_budget,
)
from mia.mcp.provenance import Caveat, Freshness, build_provenance
from mia.mcp.sandbox.compiler import (
    Compiled,
    LakeAccounts,
    Relations,
    Scope,
    compile_query,
    parse_as_of,
    resolve_scope,
)
from mia.mcp.sandbox.exposure import HASH, HIDE, Exposure, Policy
from mia.mcp.sandbox.precheck import AS_OF_SCHEMA, DIALECT, SCHEMAS, SandboxRejected, precheck
from mia.mcp.sandbox.runner import QuerySandbox, Worker
from mia.mcp.scan_coverage import (
    STATUS_STREAM,
    ScanCoverage,
    coverage_sql,
    coverage_streams,
    parse_rows,
    table_stream,
)
from mia.mcp.scan_coverage import merge as merge_coverage
from mia.mcp.status import (
    STOPPED_STATUSES,
    OwnAccounts,
    StatusKey,
    StreamHealth,
    StreamPulls,
    attribute_pulls,
    blank_health,
    gap_warning,
    hold_warning,
    merge_pulls,
    stopped_reason,
    stream_health,
    writers_of,
)
from mia.mcp.tokens import (
    BOOTSTRAP_DEMO_READS,
    BOOTSTRAP_REFUSAL,
    BOOTSTRAP_TOOLS,
    DEMO_READ_SCOPES,
    SCOPES,
    MiaAccessToken,
)
from mia.mcp.tools import TOOL_SCOPES
from mia.mcp.untrusted import escape, field_mark, scrub_foreign_parts
from mia.memory import settings as memory_settings
from mia.memory.index import summary_for
from mia.memory.store import MemoryStore
from mia.repos.sync import DEMO_SYNC, GITHUB_SYNC
from mia.scheduler.model import RATE_LIMITED
from mia.state.builtin import builtin_pulls_on, finished_ecb_pulls, is_builtin
from mia.state.connections import ConnectionStreamStore, StreamSetting
from mia.state.demo import demo_repositories
from mia.state.generations import Generation, GenerationStore
from mia.state.holds import StreamHoldStore
from mia.state.part_names import PartNameStore
from mia.state.projects import ProjectSnapshot, ProjectStore
from mia.state.repos import RepoSyncStore
from mia.state.schema import connections as connections_table
from mia.state.schema import gaps, jobs
from mia.state.settings import get_setting, mcp_hash_key
from mia.state.setup import MODE_KEY
from mia.supervisor import QueryError
from mia.warehouse.catalog import ALWAYS, JSON_COLUMN, JsonField, catalog_dir, load_catalog, pitfall_tag
from mia.warehouse.publish_state import read_publish_state
from mia.warehouse.raw_current import (
    current_view,
    raw_stream,
    superseded_pitfall,
    undocumented_raw_description,
)

READ_SCOPE: Final = "read"
SCOPE_IMPLIED_BY: Final = {"sync": ("propose",)}
"""The one scope implication (ADR-0039): ``propose`` also allows what ``sync`` allows. The scopes
``memory`` (ADR-0051), ``configure``, ``secrets`` and ``admin`` (ADR-0045) imply nothing and are implied by
nothing; there is never an ``approve`` scope (U-02)."""
PORTFOLIO: Final = "portfolio"
AUTH_ERROR: Final = "auth_error"  # a connection whose credential the source rejected (J-09)
NOT_SCHEDULED: Final = "not_scheduled"
"""``sync_status`` health of a stream its connector cannot schedule for the connection (P14.14)."""
DEFAULT_MAX_ROWS: Final = 10_000
MAX_ROWS: Final = 100_000
SAMPLE_ROWS: Final = 3
HISTORY_ROWS: Final = 1_000
"""Job kinds of a stream's history lane (P11.37): they never set or clear its health."""
CANDIDATES: Final = 5
RESOLVE_AT: Final = 0.75
"""Lowest match score that resolves a project on its own; below it only candidates are returned."""
RESOLVE_MARGIN: Final = 0.15
"""How far the best match must lead the next project to be resolved; closer matches are ambiguous."""
CANDIDATE_AT: Final = 0.3
APP_SELECTORS: Final = ("store_app", "mmp_app")
PROJECT_UNTRUSTED: Final = (
    "name",
    "aliases[]",
    "description",
    "bindings[].selector_value",
    "bindings[].name",
    "usable_connections[].display_name",
    "warnings[]",
    "memory.brief",
)
"""``project_overview`` fields typed by people or reported by sources (S-08, P17.11); the memory brief is
text people and agents wrote (P18.14, ADR-0051)."""
PUBLIC_SOURCES: Final = frozenset({"ecb_fx"})
"""Public reference sources (the ECB rates of ``core.fx_rates``, a ``GLOBAL_RELATIONS`` table): no account
and no project data, so every scope sees their freshness (U-03; found by ``eval_agent_pack``, P11.02)."""
DEMO_PREFIX: Final = "demo/"
"""``demo/<source>/<stream>``: a stream only the demo feed writes, no connector (P14.23). Provenance still
reads its pulls, so a demo generation shows them; the prefix tells an agent no connected source fills it."""
STATE_SOURCES: Final = ("state/", "lake/", "warehouse/", "connectors/", "core.", "link.", "meta.", "hist.")
"""``sources`` entries that name MIA's own inputs rather than a pulled ``<source>/<stream>``
(``connectors/...``: the shipped connector declarations, read on every build, P14.17). catalog:check
refuses any other ``<source>/<stream>`` entry that no connector or the demo declares."""
ENTITY_HISTORY: Final = "hist.ad_entity_changes"
_DAYS: Final = re.compile(r"(\d+)\s*day", re.IGNORECASE)
_WORD: Final = re.compile(r"[a-z0-9]+")
_COLUMNS_SQL: Final = (
    "SELECT schema_name, table_name, column_name, data_type FROM duckdb_columns() "
    "WHERE database_name = current_database() AND schema_name IN ({schemas}) "
    "ORDER BY schema_name, table_name, column_index"
)
_AS_OF_MACROS_SQL: Final = (
    "SELECT DISTINCT function_name FROM duckdb_functions() WHERE database_name = current_database() "  # noqa: S608 - a fixed schema name
    f"AND schema_name = '{AS_OF_SCHEMA}' AND function_type = 'table_macro' ORDER BY function_name"
)
"""The ``core`` tables the generation has a ``core_as_of`` macro for (``mia.warehouse.asof``, P7.06)."""
_DATASETS_SQL: Final = (
    "SELECT dataset, layer, description, grain, keys, sources, join_recipes, pitfalls, "
    "restatement_window{reason}{tags} FROM meta.datasets ORDER BY dataset"
)
"""``not_built_reason`` exists from P14.07 on and ``pitfall_tags`` from P14.22 on; an older generation's
catalog is read without them (its pitfalls are then untagged)."""
ADDITIVITY_WARNING: Final = (
    "{function}({relation}.{column}): the catalog marks this column {additivity}: {doc}"
)
"""The warning of a sum or average over a column the catalog marks not_additive or overlaps_with (P14.22):
it quotes the catalog (the pitfall tagged with the column, else the column description) and computes
nothing (U-01, D-11)."""
WARNING_CHARS: Final = 300
_CATALOG_COLUMNS_SQL: Final = (
    "SELECT dataset, column_name, data_type, description, unit, example, vendor_computed, source_field, "
    "additivity, pii_class, mcp_exposure{json}{aliases} FROM meta.columns ORDER BY dataset, ordinal"
)
"""``json_path``/``value_format`` exist from P14.19 on (the documented ``fields_json`` keys of raw views),
``aliases`` from P15.17 on (an older generation's columns have none)."""
JSON_KEY_ROWS: Final = 500
ROWS_CHUNK: Final = 40
"""Relations one ``has_rows`` probe query asks about (``catalog_list`` with ``project``, P14.21)."""
CATALOG_CURSOR: Final = re.compile(r"\Ac(\d{1,6})\.([0-9a-f]{12})\Z")
CATALOG_HEAD: Final = "table | grain | columns"
CATALOG_HINT: Final = (
    "narrow with project, layer or search; column meanings, units, keys, pitfalls: catalog_describe <table>"
)
_CATALOG_RESERVE: Final = 600  # bytes for the summary, hint and cursor lines of a catalog_list page
"""Newest rows (by ``pulled_at``) ``catalog_describe`` reads for undocumented ``fields_json`` keys."""
_PULLS_SQL: Final = (
    "SELECT source, stream, CAST(account_id AS VARCHAR) AS account_id, count(*) AS pulls, "
    "epoch_ms(max(pulled_at)) AS last_pull_ms, "
    "epoch_ms(max(pulled_at) FILTER (WHERE complete)) AS last_complete_ms, "
    "arg_max(status, pulled_at) AS last_status, "
    "CAST({covered} AS VARCHAR) AS covered_through, "
    "count(*) FILTER (WHERE NOT complete) AS truncated, "
    "CAST(max(least(window_end, CAST(pulled_at AS DATE))) FILTER (WHERE complete) AS VARCHAR) "
    "AS requested_through "
    "FROM meta.pulls GROUP BY source, stream, account_id ORDER BY source, stream, account_id"
)
"""Per lake account (P11.47): a project's ``sync_status`` counts only its own connections' accounts (U-09).
``covered_through`` is the newest day complete pulls wrote (``data_end``, P14.15); a generation built before
``data_end`` existed has only the requested window end."""
_COVERED: Final = "max(data_end) FILTER (WHERE complete)"
_COVERED_BEFORE_P1415: Final = "max(window_end) FILTER (WHERE complete)"
_PULL_KINDS: Final = ("pull", "backfill", "gap_fill")
"""Job kinds that write a connection's data to the lake (``mia.warehouse.publisher.BUSY_KINDS``)."""
MAX_JOB_IDS: Final = 50
"""Most job IDs one ``sync_status`` call tracks (P11.47)."""
JOB_ERROR_CHARS: Final = 100
POLL_OPEN_GAPS: Final = 3
"""Open gap days per stream in a ``job_ids`` poll (P14.16); ``open_gap_count`` still counts them all."""
"""With ``job_ids``, a job's error and its stream's error texts are cut to this many characters, so 50 tracked
jobs fit the token budget; a call without ``job_ids`` keeps the whole text."""
TYPICAL_JOBS: Final = 10
"""Recent finished pulls of a stream whose median run time is its ``typical_seconds`` hint (P11.47)."""


def json_path(key: str) -> str:
    """The ``json_extract`` path of a ``fields_json`` key (``$."<key>"``)."""
    return JsonField(key=key, description="", type="VARCHAR").json_path


class ReadError(Exception):
    """A request the read tools refuse; the message is safe to show to the agent."""


# --- the caller ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Caller:
    """What the bearer token allows: token ID, scopes and projects (``None`` = all, portfolio included)."""

    token_id: str
    scopes: tuple[str, ...]
    projects: tuple[str, ...] | None
    tables: tuple[str, ...] | None = None  # None = every table (S-10 allowlist)
    user_level_tables: bool = True
    oauth_client: str | None = None
    """OAuth client ID when authenticated with an OAuth access token; ``None`` for a panel bearer token."""
    bootstrap: bool = False
    """The setup token (P16.14): it passes ``require`` only for a tool in ``BOOTSTRAP_TOOLS``."""
    setup_hash: str | None = None
    """The setup token only: the SHA-256 of the token that authenticated this call (P16.15)."""
    demo_reads: bool = False
    """The setup principal inside one admitted demo read (P21.04): ``read`` and ``memory`` checks pass."""
    demo_portfolio: bool = False
    """Inside a demo read: a ``portfolio`` read would be admitted now (P21.11); ``portfolio_access`` says
    so (P24.95)."""

    @classmethod
    def of(cls, token: AccessToken | None) -> "Caller":
        if token is None:
            raise ReadError("not authenticated")
        if isinstance(token, MiaAccessToken):
            projects = None if token.projects is None else tuple(token.projects)
            tables = None if token.tables is None else tuple(token.tables)
            oauth_client = token.client_id if token.resource is not None else None
            return cls(
                token.token_id,
                tuple(token.scopes),
                projects,
                tables,
                token.user_level_tables,
                oauth_client,
                token.bootstrap,
                token.setup_hash if token.bootstrap else None,
                token.bootstrap and token.demo_reads,
                token.bootstrap and token.demo_reads and token.demo_portfolio,
            )
        # Any other token type (a custom ``token_verifier`` returning a plain SDK token) carries no
        # restriction we can trust: fail closed with no project, no portfolio and no table (U-09).
        return cls(token.client_id or "", tuple(token.scopes), (), (), False)

    @property
    def portfolio_access(self) -> bool:
        """Whether a ``project="portfolio"`` read is allowed on this caller's path: a token for all projects,
        or the setup principal's demo read while every project is a demo project (P21.11, P24.95)."""
        return self.projects is None or self.demo_portfolio

    def has(self, scope: str) -> bool:
        """Whether the token holds ``scope`` itself or a scope that implies it (``SCOPE_IMPLIED_BY``)."""
        if scope not in SCOPES:
            raise ValueError(f"unknown scope: {scope}")
        return scope in self.scopes or any(s in self.scopes for s in SCOPE_IMPLIED_BY.get(scope, ()))

    def require(self, scope: str, *, tool: str | None = None) -> None:
        """The one scope check every tool runs (P16.06); the message names the missing scope.

        ``tool`` adds what the tool needs (``…; sync_request needs sync (or propose)``). The setup token
        (``bootstrap``) passes only for a tool in ``BOOTSTRAP_TOOLS``, whatever its usual scope, and never
        for a check that names no tool (resources, P16.14). Inside a demo read that ``call_tool`` admitted
        (``demo_reads``, P21.04) its ``read`` and ``memory`` checks pass too."""
        if self.admits(scope, tool=tool):
            return
        if self.bootstrap:
            raise ReadError(BOOTSTRAP_REFUSAL)
        message = f"this token has no {scope} scope"
        if tool is not None:
            wider = " or ".join(SCOPE_IMPLIED_BY.get(scope, ()))
            message += f"; {tool} needs {scope}" + (f" (or {wider})" if wider else "")
        raise ReadError(message)

    def admits(self, scope: str, *, tool: str | None = None, demo_open: bool = False) -> bool:
        """The one decision behind ``require`` and the token's ``tools/list`` (P25.22, ADR-0065).

        The setup token (``bootstrap``) is admitted for a ``BOOTSTRAP_TOOLS`` tool, inside an admitted demo
        read (``demo_reads``) for the ``read`` and ``memory`` checks, and, when ``demo_open`` says the install
        holds only demo data, for a ``BOOTSTRAP_DEMO_READS`` tool (``call_tool`` then admits the read per
        call, P21.04). Any other token is admitted when it holds ``scope`` or a scope implying it."""
        if self.bootstrap:
            if tool in BOOTSTRAP_TOOLS:
                return True
            if self.demo_reads and scope in DEMO_READ_SCOPES:
                return True  # P21.04: call_tool admitted this demo read for this call only
            return demo_open and tool in BOOTSTRAP_DEMO_READS
        return self.has(scope)

    def may_call(self, tool: str, *, demo_open: bool = False) -> bool:
        """Whether ``tools/list`` shows ``tool`` to this token (P25.22): ``admits`` with the tool's scope from
        ``TOOL_SCOPES``; a tool without a scope there is never listed (fail closed)."""
        scope = TOOL_SCOPES.get(tool)
        return scope is not None and self.admits(scope, tool=tool, demo_open=demo_open)

    def require_read(self) -> None:
        self.require(READ_SCOPE)

    def may_read(self, project_id: str) -> bool:
        return self.projects is None or project_id in self.projects

    def access_token(self) -> MiaAccessToken:
        return MiaAccessToken(
            token=self.token_id,
            client_id=self.oauth_client if self.oauth_client is not None else self.token_id,
            token_id=self.token_id,
            scopes=list(self.scopes),
            projects=None if self.projects is None else list(self.projects),
            tables=None if self.tables is None else list(self.tables),
            user_level_tables=self.user_level_tables,
            bootstrap=self.bootstrap,
            setup_hash=self.setup_hash,
            demo_reads=self.demo_reads,
        )


# --- the published generation ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Dataset:
    name: str
    layer: str
    description: str
    grain: str | None
    keys: tuple[str, ...]
    sources: tuple[str, ...]
    join_recipes: tuple[str, ...]
    pitfalls: tuple[str, ...]
    restatement_window: str | None
    not_built_reason: str | None = None
    """Why the generation lacks the table (``meta.datasets.not_built_reason``, P14.07); None when built."""
    pitfall_tags: tuple[str, ...] = ()
    """Parallel to ``pitfalls``: ``*`` = always, ``a,b`` = its columns, empty = untagged (P14.22)."""

    def tags(self, index: int) -> tuple[str, ...]:
        tag = self.pitfall_tags[index] if index < len(self.pitfall_tags) else ""
        return tuple(t for t in tag.split(",") if t)

    @property
    def restatement_days(self) -> int | None:
        found = _DAYS.search(self.restatement_window or "")
        return int(found.group(1)) if found else None

    @property
    def streams(self) -> tuple[tuple[str, str], ...]:
        out = []
        for item in self.sources:
            if item.startswith(STATE_SOURCES) or "/" not in item:
                continue
            source, _, stream = item.removeprefix(DEMO_PREFIX).partition("/")
            out.append((source, stream))
        return tuple(out)


@dataclass(frozen=True)
class GenerationMeta:
    """What the read tools need from one published generation, read once per generation."""

    n: int
    published_at: datetime
    columns: Mapping[str, tuple[tuple[str, str], ...]]  # relation -> ((column, type), ...)
    relations: Relations
    datasets: Mapping[str, Dataset]
    catalog_columns: Mapping[str, tuple[dict[str, Any], ...]]
    pulls: tuple[StreamPulls, ...]
    accounts: frozenset[tuple[str, str]] = frozenset()
    """Every (source, lake account) with a pull in ``meta.pulls`` of this generation (the panel's "Data
    available" reads it per connection, P11.50); never served to an agent."""
    account_pulls: tuple[StreamPulls, ...] = ()
    """``pulls`` per lake account (P11.47): a project scope merges only its own accounts' rows (U-09)."""
    json_fields: Mapping[str, tuple[dict[str, Any], ...]] = field(default_factory=dict)
    """relation → its documented ``fields_json`` keys (``meta.columns`` rows with a ``json_path``, P14.19)."""
    scan_coverage: Mapping[tuple[str, str], ScanCoverage] = field(default_factory=dict)
    """(source, lake account) → the RevenueCat REST scan's coverage (P15.11); served only through
    ``sync_status`` and provenance, per the scope's own accounts (U-09), never raw."""


NOT_BUILT: Final = "not built in this generation"
"""The reason of a documented table an older generation (before P14.07) left out without one."""


def _not_built(meta: GenerationMeta, name: str) -> str | None:
    """Why ``name`` cannot be queried in ``meta``'s generation; None when it can (P14.07)."""
    if name in meta.columns:
        return None
    d = meta.datasets.get(name)
    return (d.not_built_reason if d is not None else None) or NOT_BUILT


def _ms(value: object) -> datetime | None:
    return None if value is None else datetime.fromtimestamp(int(str(value)) / 1000, tz=UTC)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _strings(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, list | tuple):
        return tuple(str(v) for v in value)
    return (str(value),)


def _literal(value: object) -> exp.Expr:
    """A SQL literal built by the parser library (quoted and escaped), never by string formatting."""
    if value is None or isinstance(value, bool | int | float | str):
        return exp.convert(value)
    raise ReadError("parameters must be strings, numbers, booleans or null")


def _quote(value: str) -> str:
    return _literal(value).sql(dialect=DIALECT)


class FreshnessLookup:
    """``ProvenanceLookup`` over one generation, limited to the lake accounts a scope owns (P14.16, U-09).

    ``own`` is the scope's ``OwnAccounts`` (``None`` = every account: portfolio or a token for all projects).
    Freshness is merged over the scope's own accounts only, never another project's connection of the same
    connector; public reference data (ECB rates) is visible in every scope. In a project scope a table none
    of whose sources the project has a connection of is ``not_bound`` rather than 'no pull yet' (P14.17),
    decided from the scope alone: whether another project pulled the source never shows (review r1, U-09)."""

    def __init__(self, meta: GenerationMeta, own: OwnAccounts | None) -> None:
        self._meta = meta
        self._own = own
        self._last: dict[tuple[str, str], datetime] = {}
        rows = meta.account_pulls or meta.pulls
        for p in rows:
            if p.last_complete is None:
                continue
            key = (p.source, p.stream)
            visible = own is None or p.source in PUBLIC_SOURCES or own.holds(p.source, p.account_id)
            if not visible:
                continue
            if key not in self._last or p.last_complete > self._last[key]:
                self._last[key] = p.last_complete

    def _bound(self, source: str) -> bool:
        """Whether the scope may hold pulls of ``source``: portfolio, public data or its connections."""
        return self._own is None or source in PUBLIC_SOURCES or self._own.covers(source)

    def _dataset(self, table: str) -> Dataset | None:
        return self._meta.datasets.get(table)

    def _streams_freshness(self, streams: Sequence[tuple[str, str]], restatement: int | None) -> Freshness:
        times = [self._last[s] for s in streams if s in self._last]
        if times:
            return Freshness(max(times), restatement)
        return Freshness(None, restatement, bound=any(self._bound(source) for source, _ in streams))

    def freshness(self, table: str) -> Freshness | None:
        dataset = self._dataset(table)
        if dataset is None:
            stream = raw_stream(table)
            if stream is not None:  # a raw view or its __current view (P14.18)
                return self._streams_freshness((stream,), None)
            return None
        streams = dataset.streams
        if not streams:  # built from MIA's own state or catalog: as fresh as the generation
            return Freshness(self._meta.published_at, dataset.restatement_days)
        return self._streams_freshness(streams, dataset.restatement_days)

    def caveats(self, table: str) -> Sequence[Caveat]:
        coverage = self._coverage_caveat(table)
        return (*coverage, *self._table_caveats(table))

    def _coverage_caveat(self, table: str) -> tuple[Caveat, ...]:
        """P15.11: the scan coverage of the scope's own RevenueCat accounts, as one generated line."""
        quotes, stream = table_stream(table)
        if not quotes:
            return ()
        own = self._own
        merged = merge_coverage(
            [
                c
                for (source, account), c in sorted(self._meta.scan_coverage.items())
                if own is None or own.holds(source, account)
            ]
        )
        if merged is None:
            return ()
        return (
            Caveat(
                f"MIA {table}", merged.caveat_text(stream), untrusted=False, id=f"{table}{SCAN_COVERAGE_ID}"
            ),
        )

    def _table_caveats(self, table: str) -> Sequence[Caveat]:
        dataset = self._dataset(table)
        if dataset is not None:
            caveats = tuple(_catalog_caveat(table, dataset, i) for i in range(len(dataset.pitfalls)))
            if raw_stream(table) is not None and dataset.description:
                # a raw view's description is its stream's declared caveats (P14.19): table-wide source text
                caveats = (Caveat(f"source {table}", dataset.description, id=f"{table}#source"), *caveats)
            return caveats
        pitfall = superseded_pitfall(table)
        if pitfall is None or current_view(table) not in self._meta.columns:
            return ()
        return (Caveat(f"catalog {table}", pitfall, untrusted=False, id=f"{table}#1"),)


CATALOG_CAVEAT: Final = "catalog"
SOURCE_CAVEAT: Final = "source"
GENERATED_CAVEAT: Final = "generated"
SCAN_COVERAGE_ID: Final = "#scan_coverage"


def _caveat_origin(caveat: Caveat) -> str:
    """Where a provenance caveat comes from (P24.91): MIA's generated scan-coverage line, a source's declared
    caveat (untrusted text, S-08) or a catalog note."""
    if caveat.id.endswith(SCAN_COVERAGE_ID):
        return GENERATED_CAVEAT
    return SOURCE_CAVEAT if caveat.untrusted else CATALOG_CAVEAT


def _catalog_caveat(table: str, dataset: Dataset, index: int) -> Caveat:
    """Pitfall ``index`` of ``dataset`` as a caveat: MIA's own note, with its columns or ``always``."""
    tags = dataset.tags(index)
    always = tags == (ALWAYS,)
    return Caveat(
        f"catalog {table}",
        dataset.pitfalls[index],
        () if always else tags,
        always,
        untrusted=False,
        id=f"{table}#{index + 1}",
    )


def additivity_warnings(compiled: Compiled, meta: GenerationMeta) -> tuple[str, ...]:
    """One warning per ``sum``/``avg`` of a column the catalog marks not_additive or overlaps_with (P14.22).

    It quotes the pitfall tagged with the column, else the column's description; MIA computes nothing."""
    out: list[str] = []
    for function, relation, column in compiled.aggregates:
        doc = next(
            (c for c in meta.catalog_columns.get(relation, ()) if c.get("column_name") == column), None
        )
        additivity = str((doc or {}).get("additivity") or "")
        if additivity != "not_additive" and not additivity.startswith("overlaps_with:"):
            continue
        dataset = meta.datasets.get(relation)
        tagged = next(
            (p for i, p in enumerate(dataset.pitfalls) if column in dataset.tags(i)), None
        ) if dataset is not None else None  # fmt: skip
        text = " ".join(str(tagged or (doc or {}).get("description") or "").split())
        if len(text) > WARNING_CHARS:
            text = text[:WARNING_CHARS] + "..."
        out.append(
            ADDITIVITY_WARNING.format(
                function=function, relation=relation, column=column, additivity=additivity, doc=text
            )
        )
    return tuple(out)


# --- fuzzy project matching ------------------------------------------------------------------------------


def _norm(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(_WORD.findall(plain))


def match_score(query: str, value: str) -> float:
    """How well ``query`` matches ``value`` (0..1): exact, word prefixes, run-together words, spelling."""
    q, v = _norm(query), _norm(value)
    if not q or not v:
        return 0.0
    if q == v:
        return 1.0
    qc, vc = q.replace(" ", ""), v.replace(" ", "")
    if qc == vc:
        return 0.98
    words = v.split()
    q_words = q.split()
    covered = sum(
        1 for w in q_words if any(t.startswith(w) or (len(t) >= 4 and w.startswith(t)) for t in words)
    )
    prefix = covered / len(q_words)
    prefix_score = 0.9 + 0.05 * min(1.0, len(qc) / len(vc)) if prefix == 1.0 else 0.7 * prefix
    joined = 0.9 if len(qc) >= 4 and qc in vc.replace(".", "") else 0.0
    spelling = difflib.SequenceMatcher(None, qc, vc).ratio() * 0.9
    return round(max(prefix_score, joined, spelling), 3)


CONTAINED_AT: Final = 4
"""Fewest characters a field value needs before its occurrence inside a longer text counts (P14.26)."""
_PREFIX_WORD: Final = 3
"""Fewest characters a text word needs to stand for a longer word of a contained field ("pal" → "pals")."""


def _stands_for(word: str, value_word: str) -> bool:
    return len(word) >= _PREFIX_WORD and not value_word.isdigit() and value_word.startswith(word)


def contained_score(query: str, value: str) -> float:
    """How well ``value`` occurs inside ``query`` (0..1), the other direction of ``match_score`` (P14.26).

    A field value whose normalized words all occur in the text as a contiguous run is named by the text even
    when the text says more (several identifiers, extra words): an exact numeric app ID or dotted package
    scores 1.0, other exact runs 0.95 and a run of a multi-word value whose text words are the value's words
    or their prefixes, at least one word whole, 0.9 (a lone prefix such as "the" never stands for "Therapy").
    Values under ``CONTAINED_AT`` characters never count; a number is matched whole, never by a prefix.
    """
    q_words, v_words = _norm(query).split(), _norm(value).split()
    if not q_words or not v_words or len("".join(v_words)) < CONTAINED_AT:
        return 0.0
    n = len(v_words)
    exact = prefix = False
    for i in range(len(q_words) - n + 1):
        run = q_words[i : i + n]
        if run == v_words:
            exact = True
            break
        # a prefix only stands for a word next to a whole word of the same value ("mossy rid"), never alone
        # ("the" is not "Therapy", "game" is not "Gamebox")
        whole = sum(q == v for q, v in zip(run, v_words, strict=True))
        if n > 1 and whole and all(q == v or _stands_for(q, v) for q, v in zip(run, v_words, strict=True)):
            prefix = True
    if exact:
        identifier = v_words[0].isdigit() if n == 1 else "." in value and " " not in value.strip()
        return 1.0 if identifier else 0.95
    return 0.9 if prefix else 0.0


# --- the service -----------------------------------------------------------------------------------------


_Entries = dict[str, tuple[dict[str, Any], ...]]


@functools.cache
def _shipped_catalog(root: Path) -> tuple[dict[str, Dataset], _Entries, Exposure]:
    """The shipped catalog's datasets, column entries and ``mcp_exposure`` (P15.24), read once per folder."""
    catalog = load_catalog(root)
    datasets = {
        d.name: Dataset(
            d.name, d.layer, d.description, d.grain, d.keys, d.sources, d.join_recipes, d.pitfalls,
            d.restatement_window, None, tuple(pitfall_tag(d, p) for p in d.pitfalls),
        )
        for d in catalog.datasets.values()
    }  # fmt: skip
    entries: _Entries = {
        d.name: tuple(
            {"column_name": c.name, "pii_class": c.pii_class, "mcp_exposure": c.mcp_exposure}
            for c in d.columns
        )
        for d in catalog.datasets.values()
    }
    exposure = Exposure.from_catalog(
        (name, str(c["column_name"]), c["pii_class"], c["mcp_exposure"])
        for name, columns in entries.items()
        for c in columns
    )
    return datasets, entries, exposure


def shipped_meta(published_at: datetime, root: Path | None = None) -> GenerationMeta:
    """What ``rows_page`` needs when no generation was published yet (P15.24): the shipped catalog's
    datasets (caveats), ``mcp_exposure`` (S-10) and no relation or pull. Only MIA-built rows are served
    with it (``rows_page``); agent SQL still needs a published generation."""
    datasets, entries, exposure = _shipped_catalog(root or catalog_dir())
    return GenerationMeta(0, published_at, {}, Relations.from_columns({}, exposure), datasets, entries, ())


@dataclass
class _MetaCache:
    meta: GenerationMeta | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


class ReadService:
    """The read tools' logic; ``state`` gives the ``state.sqlite`` engine and ``worker`` the query worker."""

    def __init__(
        self,
        state: Callable[[], Engine | None],
        worker: Callable[[], Worker | None],
        *,
        cache: ResultCache | None = None,
        clock: Callable[[], datetime] | None = None,
        version: str = __version__,
    ) -> None:
        self._state = state
        self._worker = worker
        self._cache = cache if cache is not None else ResultCache()
        self._clock = clock or (lambda: datetime.now(UTC))
        self._version = version
        self._meta = _MetaCache()
        self._rows: dict[tuple[object, ...], dict[str, bool | None]] = {}
        self._rows_lock = threading.Lock()
        self._hash_key: str | None = None
        self._specs: Callable[[], Mapping[str, Any]] | None = None
        self._connectors: Callable[[], Mapping[str, object]] | None = None
        self._recovery: Callable[[], AuthRecovery | None] = lambda: None

    def query_worker(self) -> Worker | None:
        """The query worker on the published generation (T-01), ``None`` while MIA starts."""
        return self._worker()

    def forget_results(self) -> None:
        """Drop every result kept for ``sql_page`` (an erasure, P17.30)."""
        self._cache.clear()

    def configure_recovery(self, recovery: Callable[[], AuthRecovery | None]) -> None:
        """The writer's credential recovery memory ``sync_status`` lists per connection (P16.05)."""
        self._recovery = recovery

    def configure_sources(
        self, specs: Callable[[], Mapping[str, Any]], connectors: Callable[[], Mapping[str, object]]
    ) -> None:
        """The connector specs and connectors ``sync_status`` asks which streams never sync (P11.47)."""
        self._specs = specs
        self._connectors = connectors

    # --- plumbing ----------------------------------------------------------------------------------------

    def _engine(self) -> Engine:
        engine = self._state()
        if engine is None:
            raise ReadError("MIA is starting; try again in a moment")
        return engine

    def _snapshot(self) -> ProjectSnapshot:
        return ProjectStore(self._engine()).snapshot()

    def _generation(self) -> Generation | None:
        return GenerationStore(self._engine()).current()

    def _run(
        self, sql: str, *, max_rows: int = DEFAULT_MAX_ROWS
    ) -> tuple[tuple[str, ...], tuple[tuple[Any, ...], ...]]:
        worker = self._worker()
        if worker is None:
            raise ReadError("no warehouse generation has been published yet")
        try:
            result = worker.query(sql, timeout=60.0, max_rows=max_rows, interrupt_after=30.0)
        except QueryError as exc:
            raise ReadError(_query_error(exc)) from exc
        return result.columns, result.rows

    def generation_meta(self) -> GenerationMeta | None:
        """The current generation's relations, catalog and pull summary (cached per generation)."""
        generation = self._generation()
        if generation is None:
            return None
        with self._meta.lock:
            cached = self._meta.meta
            if cached is not None and cached.n == generation.n:
                return cached
            meta = self._load_meta(generation)
            self._meta.meta = meta
            return meta

    def _load_meta(self, generation: Generation) -> GenerationMeta:
        schemas = ", ".join(_quote(s) for s in sorted(SCHEMAS))
        _, rows = self._run(_COLUMNS_SQL.format(schemas=schemas), max_rows=MAX_ROWS)
        columns: dict[str, list[tuple[str, str]]] = {}
        for schema, table, column, dtype in rows:
            columns.setdefault(f"{schema}.{table}".lower(), []).append((str(column), str(dtype)))
        datasets: dict[str, Dataset] = {}
        if "meta.datasets" in columns:
            has_reason = any(c == "not_built_reason" for c, _ in columns["meta.datasets"])
            has_tags = any(c == "pitfall_tags" for c, _ in columns["meta.datasets"])
            sql = _DATASETS_SQL.format(
                reason=", not_built_reason" if has_reason else "", tags=", pitfall_tags" if has_tags else ""
            )
            for r in self._run(sql, max_rows=MAX_ROWS)[1]:
                datasets[str(r[0])] = Dataset(
                    str(r[0]), str(r[1]), str(r[2] or ""), None if r[3] is None else str(r[3]),
                    _strings(r[4]), _strings(r[5]), _strings(r[6]), _strings(r[7]),
                    None if r[8] is None else str(r[8]),
                    None if not has_reason or r[9] is None else str(r[9]),
                    _strings(r[-1]) if has_tags else (),
                )  # fmt: skip
        catalog_columns: dict[str, list[dict[str, Any]]] = {}
        json_fields: dict[str, list[dict[str, Any]]] = {}
        if "meta.columns" in columns:
            has_json = any(c == "json_path" for c, _ in columns["meta.columns"])
            has_aliases = any(c == "aliases" for c, _ in columns["meta.columns"])
            sql = _CATALOG_COLUMNS_SQL.format(
                json=", json_path, value_format" if has_json else "",
                aliases=", aliases" if has_aliases else "",
            )
            names, crow = self._run(sql, max_rows=MAX_ROWS)
            for r in crow:
                entry = dict(zip(names[1:], r[1:], strict=True))
                entry["aliases"] = list(_strings(entry.get("aliases")))
                target = json_fields if entry.get("json_path") else catalog_columns
                target.setdefault(str(r[0]), []).append(entry)
        exposure = Exposure.from_catalog(
            (dataset, str(c["column_name"]), c.get("pii_class"), c.get("mcp_exposure"))
            for dataset, entries in catalog_columns.items()
            for c in entries
        )
        as_of = [str(r[0]) for r in self._run(_AS_OF_MACROS_SQL, max_rows=MAX_ROWS)[1]]
        as_of = [t for t in as_of if f"core.{t.lower()}" in columns]
        unbuilt = {
            name: d.not_built_reason or NOT_BUILT for name, d in datasets.items() if name not in columns
        }
        aliases = {
            dataset: {
                alias: str(c["column_name"])
                for c in entries
                if exposure.of(dataset, str(c["column_name"])) != HIDE  # never name a hidden column (S-10)
                for alias in c["aliases"]
            }
            for dataset, entries in catalog_columns.items()
        }
        relations = Relations.from_columns(
            {k: [c for c, _ in v] for k, v in columns.items()},
            exposure,
            as_of,
            unbuilt=unbuilt,
            generation=generation.n,
            aliases=aliases,
        )
        account_pulls: list[StreamPulls] = []
        accounts: set[tuple[str, str]] = set()
        if "meta.pulls" in columns:
            ranged = any(c == "data_end" for c, _ in columns["meta.pulls"])
            sql = _PULLS_SQL.format(covered=_COVERED if ranged else _COVERED_BEFORE_P1415)
            for r in self._run(sql, max_rows=MAX_ROWS)[1]:
                account = None if r[2] is None else str(r[2])
                if account is not None:
                    accounts.add((str(r[0]), account))
                account_pulls.append(
                    StreamPulls(
                        str(r[0]), str(r[1]), int(r[3]), _ms(r[4]), _ms(r[5]),
                        None if r[6] is None else str(r[6]), None if r[7] is None else str(r[7]), int(r[8]),
                        account, None if len(r) < 10 or r[9] is None else str(r[9]),
                    )
                )  # fmt: skip
        pulls = merge_pulls(account_pulls)
        return GenerationMeta(
            generation.n,
            generation.published_at,
            {k: tuple(v) for k, v in columns.items()},
            relations,
            datasets,
            {k: tuple(v) for k, v in catalog_columns.items()},
            tuple(pulls),
            frozenset(accounts),
            tuple(account_pulls),
            {k: tuple(v) for k, v in json_fields.items()},
            self._scan_coverage(columns),
        )

    def _scan_coverage(self, relations: Collection[str]) -> dict[tuple[str, str], ScanCoverage]:
        """The RevenueCat REST scan's coverage per lake account (P15.11): one read-only query over the
        generation's raw views; empty when the generation has none or the query fails (status still works)."""
        sql = coverage_sql(relations)
        if sql is None:
            return {}
        try:
            rows = self._run(sql, max_rows=MAX_ROWS)[1]
        except ReadError:
            return {}
        return parse_rows(rows, coverage_streams(relations), _ms)

    # --- scope -------------------------------------------------------------------------------------------

    def _policy(self, caller: Caller) -> Policy:
        """The exposure policy of a caller: the installation hash key and the token's table access."""
        key = self._hash_key
        if key is None:
            key = self._hash_key = mcp_hash_key(self._engine())
        return Policy.of(key, caller.tables, caller.user_level_tables)

    def _scope(self, caller: Caller, project: str, snapshot: ProjectSnapshot | None = None) -> Scope:
        caller.require_read()
        if not isinstance(project, str) or not project.strip():
            raise ReadError("project is required: a project ID (see project_resolve) or 'portfolio'")
        try:
            if project == PORTFOLIO:
                return resolve_scope(caller.projects, portfolio=True)
            scope = resolve_scope(caller.projects, project=project)
        except SandboxRejected as exc:
            raise ReadError(exc.message) from exc
        known = {p.project_id for p in (snapshot or self._snapshot()).projects}
        if project not in known:
            raise ReadError("unknown project; use project_resolve or projects_list")
        return scope

    @staticmethod
    def _visible_projects(caller: Caller, snapshot: ProjectSnapshot) -> list[Any]:
        return [p for p in snapshot.projects if caller.may_read(p.project_id)]

    @staticmethod
    def _project_sources(
        snapshot: ProjectSnapshot, project_ids: Collection[str]
    ) -> tuple[set[str], set[str]]:
        """Sources and connection IDs bound to (or owned by) the projects."""
        connection_ids = {b.connection_id for b in snapshot.bindings if b.project_id in project_ids}
        connection_ids |= {c.connection_id for c in snapshot.connections if c.owner_project_id in project_ids}
        sources = {c.source for c in snapshot.connections if c.connection_id in connection_ids}
        return sources, connection_ids

    @classmethod
    def _status_sources(
        cls, snapshot: ProjectSnapshot, project_ids: Collection[str]
    ) -> tuple[set[str], set[str]]:
        """``_project_sources`` plus the built-in connections (ECB rates, P14.06): reference data with no
        project rows and no account beyond ``ecb``, so every scope's status tools list them (U-09 safe)."""
        sources, connection_ids = cls._project_sources(snapshot, project_ids)
        for c in snapshot.connections:
            if is_builtin(c.connection_id):
                sources.add(c.source)
                connection_ids.add(c.connection_id)
        return sources, connection_ids

    def _scope_sources(
        self, caller: Caller, snapshot: ProjectSnapshot, scope: Scope | None
    ) -> set[str] | None:
        """Sources whose pulls a scope may see; ``None`` = all (portfolio or a token for all projects)."""
        if scope is not None and scope.portfolio:
            return None
        if scope is not None and scope.project is not None:
            return self._project_sources(snapshot, {scope.project})[0]
        if caller.projects is None:
            return None
        return self._project_sources(snapshot, set(caller.projects))[0]

    def _scope_own(
        self, caller: Caller, snapshot: ProjectSnapshot, scope: Scope | None
    ) -> OwnAccounts | None:
        """The lake accounts whose freshness a scope may see (P14.16): the scope's project, else the token's
        projects; ``None`` = all (portfolio or a token for all projects)."""
        if scope is not None and scope.portfolio:
            return None
        if scope is not None and scope.project is not None:
            project_ids: set[str] = {str(scope.project)}
        elif caller.projects is None:
            return None
        else:
            project_ids = set(caller.projects)
        return self._own_accounts(snapshot, self._status_sources(snapshot, project_ids)[1])

    # --- tools: setup and projects -----------------------------------------------------------------------

    def mia_overview(self, caller: Caller) -> dict[str, Any]:
        caller.require_read()
        snapshot = self._snapshot()
        visible = self._visible_projects(caller, snapshot)
        ids = {p.project_id for p in visible}
        if caller.projects is None:
            connection_ids = {c.connection_id for c in snapshot.connections}
        else:
            connection_ids = self._status_sources(snapshot, ids)[1]
        now = self._clock()
        generation = self._generation()
        meta = self.generation_meta() if generation is not None else None
        sources = self._scope_sources(caller, snapshot, None)
        if sources is not None:
            sources |= self._status_sources(snapshot, ())[0]
        restricted = None if caller.projects is None else connection_ids
        # one row per connection and stream (P14.15)
        attributed = self._attributed(snapshot, meta, restricted)
        connections = [
            self._with_last_pull(self._connection(c, now), attributed)
            for c in snapshot.connections
            if c.connection_id in connection_ids
        ]
        writers = self._writers()
        streams = [
            {
                "connection_id": key[0],
                **self._stream(attributed[key]),
                "written_by": writers.get((key[1], key[2])),
            }
            for key in sorted(attributed, key=_status_order)
        ]
        # a hold's reason is scrubbed for one project; a token for several projects is pointed to sync_status
        only = sorted(ids)[0] if caller.projects is not None and len(ids) == 1 else None
        state = self._state_rows(
            sources,
            restricted,
            snapshot=snapshot,
            project_id=only,
            scrub=caller.projects is None or only is not None,
        )
        warnings = (
            self._warnings(connections, state, self._binding_waits(snapshot, restricted, state))
            + self._builtin_warnings(snapshot, meta, now)
            + self._publish_warnings(generation)
        )
        return {
            "provenance": self._state_provenance(generation),
            "untrusted": field_mark(["warnings[]"]),
            "mia_version": self._version,
            "mia_build": build_id(),
            "projects": [
                {"project_id": p.project_id, "name": p.name, "apps": len(self._apps(snapshot, p.project_id))}
                for p in visible
            ],
            "connections": connections,
            "streams": streams,
            "warnings": warnings,
            **self._counters(state),
            "pending_proposals": sum(
                pending_counts(self._engine(), None if caller.projects is None else ids, now).values()
            ),
            "generation": None
            if generation is None
            else {"n": generation.n, "published_at": _iso(generation.published_at)},
            "portfolio_access": caller.portfolio_access,
        }

    def projects_list(self, caller: Caller) -> dict[str, Any]:
        caller.require_read()
        snapshot = self._snapshot()
        out = []
        for p in self._visible_projects(caller, snapshot):
            sources, _ = self._project_sources(snapshot, {p.project_id})
            out.append(
                {
                    "project_id": p.project_id,
                    "name": p.name,
                    "aliases": list(p.aliases),
                    "apps": self._apps(snapshot, p.project_id),
                    "sources": sorted(sources),
                }
            )
        return {
            "provenance": self._state_provenance(None),
            "projects": out,
            "portfolio_access": caller.portfolio_access,
        }

    def project_resolve(self, caller: Caller, text: str) -> dict[str, Any]:
        caller.require_read()
        if not isinstance(text, str) or not _norm(text):
            raise ReadError("text must name a project, app, alias, bundle or package name, or repo")
        snapshot = self._snapshot()
        scored = []
        for p in self._visible_projects(caller, snapshot):
            fields = [("name", p.name), *(("alias", a) for a in p.aliases), ("project_id", p.project_id)]
            for b in snapshot.bindings:
                if b.project_id == p.project_id and b.selector_type in (*APP_SELECTORS, "repo"):
                    fields.append(("repo" if b.selector_type == "repo" else "app", b.selector_value))
            # both directions (P14.26): the text against each field, and each field inside the text
            ranked = [
                (max(match_score(text, value), inside), kind, value, inside)
                for kind, value in fields
                for inside in (contained_score(text, value),)
            ]
            best = max(ranked, key=lambda t: t[0])
            contained = list(dict.fromkeys(value for _, _, value, inside in ranked if inside > 0))
            scored.append((best[0], p, best[1], best[2], contained))
        scored.sort(key=lambda t: (-t[0], t[1].project_id))
        candidates = [
            {
                "project_id": p.project_id,
                "name": p.name,
                "confidence": score,
                "matched_on": kind,
                "matched_value": value,
                "matched_values": contained,
            }
            for score, p, kind, value, contained in scored
            if score >= CANDIDATE_AT
        ][:CANDIDATES]
        resolved = None
        if (
            scored
            and scored[0][0] >= RESOLVE_AT
            and (len(scored) == 1 or scored[0][0] - scored[1][0] >= RESOLVE_MARGIN)
        ):
            resolved = scored[0][1].project_id
        if resolved is not None:
            status = "resolved"
        elif candidates:
            status = "ambiguous"
        else:
            status = "no_match"
        return {
            "provenance": self._state_provenance(None),
            "query": text,
            "status": status,
            "project_id": resolved,
            "candidates": candidates,
        }

    def project_overview(self, caller: Caller, project: str) -> dict[str, Any]:
        snapshot = self._snapshot()
        scope = self._scope(caller, project, snapshot)
        if scope.portfolio:
            raise ReadError("project_overview takes one project; use mia_overview for the portfolio")
        pid = str(scope.project)
        p = next(x for x in snapshot.projects if x.project_id == pid)
        sources, connection_ids = self._status_sources(snapshot, {pid})
        now = self._clock()
        generation = self._generation()
        meta = self.generation_meta() if generation is not None else None
        bindings = [b for b in snapshot.bindings if b.project_id == pid]
        attributed = self._attributed(snapshot, meta, connection_ids)
        connections = []
        for c in snapshot.connections:
            if c.connection_id not in connection_ids:
                continue
            item = self._connection(c, now)
            item["selectors"] = _count(
                b.selector_type for b in bindings if b.connection_id == c.connection_id
            )
            connections.append(self._with_last_pull(item, attributed))
        state = self._state_rows(sources, connection_ids, snapshot=snapshot, project_id=pid)
        engine = self._engine()
        store = ProjectStore(engine)
        # P17.11: the panel Overview's bindings, usable connections and publish state (mia.manage, R-MCP);
        # campaign bindings stay counted in ``campaigns`` (a project can hold hundreds of them)
        bound = [
            {
                "connection_id": b.connection_id,
                "source": b.source,
                "selector_type": b.selector_type,
                "selector_value": escape(b.selector_value),
                "method": b.method,
                "name": None if b.name is None else escape(b.name),
            }
            for b in project_bindings(store, snapshot, pid)
            if b.selector_type != "campaign"
        ]
        usable = [
            {
                "connection_id": c.connection_id,
                "source": c.source,
                "level": c.level,
                "display_name": escape(c.display_name),
                "status": c.status,
            }
            for c in usable_connections(snapshot, pid)
        ]
        # the publish error text stays in the panel; an agent gets the classified reason only (U-09)
        publish = warehouse_publish(engine, published_of(self)).model_copy(update={"error": None})
        # P18.14: the project memory brief reaches the agent with the overview (ADR-0051), escaped (S-08)
        memory = summary_for(MemoryStore(engine), pid, p.name, today=now.astimezone(UTC).date())
        memory_on = memory_settings.load(engine, pid).enabled  # P19.05: memory off omits the brief
        return {
            "provenance": self._state_provenance(generation),
            "project_id": pid,
            "name": escape(p.name),
            "aliases": [escape(a) for a in p.aliases],
            "description": None if p.description is None else escape(p.description),
            "reporting_currency_hint": p.reporting_currency_hint,
            "apps": self._apps(snapshot, pid),
            "connections": connections,
            "campaigns": _count(b.source for b in bindings if b.selector_type == "campaign"),
            "repos": [b.selector_value for b in bindings if b.selector_type == "repo"],
            "bindings": bound,
            "usable_connections": usable,
            "publish": publish.model_dump(),
            "pending_proposals": pending_counts(engine, [pid], now).get(pid, 0),
            "memory": {
                "enabled": memory_on,
                "brief": escape(memory.brief) if memory_on else None,
                "notes": memory.notes,
                "bytes_used": memory.bytes_used,
                "limit": memory.limit,
                "unconfirmed": memory.unconfirmed,
                "stale": memory.stale,
                "pending_review": memory.pending_review,
            },
            "untrusted": field_mark(PROJECT_UNTRUSTED),
            "warnings": self._warnings(
                connections, state, self._binding_waits(snapshot, connection_ids, state)
            )
            + self._builtin_warnings(snapshot, meta, now)
            + self._publish_warnings(generation),
            **self._counters(state),
        }

    # --- tools: catalog ----------------------------------------------------------------------------------

    def _require_meta(self) -> GenerationMeta:
        meta = self.generation_meta()
        if meta is None:
            raise ReadError("no warehouse generation has been published yet")
        return meta

    def catalog_list(
        self,
        caller: Caller,
        layer: str | None = None,
        search: str | None = None,
        project: str | None = None,
        include_empty: bool = False,
    ) -> dict[str, Any]:
        """Every table the caller may read with its columns (P14.21); with ``project``, each table's
        ``has_rows`` in that scope, and the tables without rows left out (counted in ``hidden``) unless
        ``include_empty``. A documented table the generation did not build stays listed with its
        ``not_built_reason`` (``has_rows`` null, counted in ``not_built``; review r1)."""
        caller.require_read()
        meta = self._require_meta()
        snapshot = self._snapshot()
        scope = self._scope(caller, project, snapshot) if project is not None else None
        lookup = FreshnessLookup(meta, self._scope_own(caller, snapshot, scope))
        policy = self._policy(caller)
        tables: list[dict[str, Any]] = []
        for name in sorted(set(meta.datasets) | {r for r in meta.columns if r.startswith("raw.")}):
            if not policy.readable(name, meta.relations.exposure):
                continue
            schema = name.partition(".")[0]
            if layer is not None and schema != layer.lower():
                continue
            d = meta.datasets.get(name)
            texts = (name, d.description if d else "", *_aliases(meta, name))
            if search and not any(_norm(search) in _norm(t) for t in texts):
                continue
            fresh = lookup.freshness(name)
            tables.append(
                {
                    "table": name,
                    "layer": schema,
                    "description": d.description if d else undocumented_raw_description(name),
                    "grain": d.grain if d else None,
                    "sources": list(d.sources) if d else [],
                    "last_pull": _iso(fresh.last_pull) if fresh else None,
                    "restatement_window": d.restatement_window if d else None,
                    "in_generation": name in meta.columns,
                    "not_built_reason": _not_built(meta, name),
                    "columns": _catalog_columns(meta, name),
                    "has_rows": None,
                }
            )
        hidden = 0
        if scope is not None:
            rows = self._has_rows(caller, scope, meta, snapshot, [t["table"] for t in tables])
            for t in tables:
                t["has_rows"] = rows.get(t["table"]) if t["in_generation"] else None
            if not include_empty:
                kept = [t for t in tables if t["has_rows"] is not False]
                hidden = len(tables) - len(kept)
                tables = kept
        return {
            "provenance": self._generation_provenance(meta),
            "scope": project,
            "hidden": hidden,
            "not_built": sum(1 for t in tables if not t["in_generation"]),
            "tables": tables,
        }

    def catalog_page(
        self,
        caller: Caller,
        layer: str | None = None,
        search: str | None = None,
        project: str | None = None,
        include_empty: bool = False,
        cursor: str | None = None,
        budget: int | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """One page of ``catalog_list`` within the token budget (P14.21): the text form is one compact line
        per table (``table | grain | columns``) and the structured form holds the same tables; more tables
        page with ``next_cursor``. Returns (text, structured)."""
        try:
            limit = resolve_budget(budget) * BYTES_PER_TOKEN
        except ValueError as exc:
            raise ReadError(str(exc)) from exc
        listed = self.catalog_list(caller, layer, search, project, include_empty)
        meta = self._require_meta()
        key = hashlib.sha256(
            json.dumps([layer, search, project, bool(include_empty), meta.n]).encode("utf-8")
        ).hexdigest()[:12]
        offset = 0
        if cursor is not None:
            found = CATALOG_CURSOR.match(cursor or "")
            if found is None or found.group(2) != key or int(found.group(1)) > len(listed["tables"]):
                raise ReadError(
                    "unknown or stale cursor; call catalog_list again with the same filters and no cursor"
                )
            offset = int(found.group(1))
        tables: list[dict[str, Any]] = listed["tables"]
        total = len(tables)
        head = listed["provenance"] + "\n"
        room = limit - len(head.encode("utf-8")) - _CATALOG_RESERVE - len(CATALOG_HEAD) - 1
        json_room = limit - _CATALOG_RESERVE - len(listed["provenance"].encode("utf-8"))
        lines: list[str] = []
        shown: list[dict[str, Any]] = []
        for t in tables[offset:]:
            line = _catalog_line(t)
            size = len(line.encode("utf-8")) + 1
            weight = len(json.dumps(t, ensure_ascii=False).encode("utf-8")) + 2
            if shown and (size > room or weight > json_room):
                break
            lines.append(line)
            shown.append(t)
            room -= size
            json_room -= weight
        end = offset + len(shown)
        next_cursor = f"c{end}.{key}" if end < total else None
        summary = f"catalog: tables {offset + 1 if shown else offset}-{end} of {total}"
        if project is not None:
            summary += f" in project {project}"
            if listed["hidden"]:
                summary += (
                    f"; {listed['hidden']} table(s) with no rows in this project left out "
                    "(include_empty: true lists them)"
                )
            if listed["not_built"]:
                summary += (
                    f"; {listed['not_built']} table(s) not built in this generation are listed with "
                    "not_built_reason (tell the user the reason)"
                )
        text = head + summary + "\n" + CATALOG_HINT + "\n" + CATALOG_HEAD + "\n"
        text += "".join(line + "\n" for line in lines)
        if next_cursor is not None:
            text += f"next_cursor: {next_cursor} (call catalog_list with this cursor and the same filters)\n"
        structured = {
            "provenance": listed["provenance"],
            "untrusted": field_mark([]),
            "scope": project,
            "tables": shown,
            "hidden": listed["hidden"],
            "not_built": listed["not_built"],
            "total_tables": total,
            "offset": offset,
            "next_cursor": next_cursor,
        }
        return text, structured

    def _has_rows(
        self, caller: Caller, scope: Scope, meta: GenerationMeta, snapshot: ProjectSnapshot,
        names: Sequence[str],
    ) -> dict[str, bool | None]:  # fmt: skip
        """Whether each relation has a row in ``scope`` (one cheap probe through the compiler, cached per
        generation, scope, table access and lake accounts); ``None`` when the probe could not answer (never
        cached: asked again next time)."""
        lake = self._lake_accounts(snapshot, scope)
        key = (
            meta.n,
            "portfolio" if scope.portfolio else scope.project,
            self._policy(caller).digest(),
            None if lake is None else (tuple(sorted(lake.accounts)), tuple(sorted(lake.whole_sources))),
        )
        with self._rows_lock:
            cached = dict(self._rows.get(key, {}))
        missing = [n for n in names if n not in cached]
        built = [n for n in missing if n in meta.columns]
        for n in missing:
            if n not in meta.columns:
                cached[n] = False  # documented but not built: no rows to read
        for start in range(0, len(built), ROWS_CHUNK):
            chunk = built[start : start + ROWS_CHUNK]
            sql = " UNION ALL ".join(
                f"(SELECT {_literal(n).sql(dialect=DIALECT)} AS t FROM {n} LIMIT 1)"  # noqa: S608 - catalog names
                for n in chunk
            )
            try:
                found = {str(r[0]) for r in self._query(scope, sql, meta, snapshot, caller).rows}
                cached.update({n: n in found for n in chunk})
            except ReadError:
                for n in chunk:  # one relation the scope cannot read must not hide the others' answer
                    try:
                        probe = f"SELECT 1 AS t FROM {n} LIMIT 1"  # noqa: S608 - a catalog name
                        cached[n] = bool(self._query(scope, probe, meta, snapshot, caller).rows)
                    except ReadError:
                        cached[n] = None
        with self._rows_lock:
            for old in [k for k in self._rows if k[0] != meta.n]:
                del self._rows[old]
            # review r1: a probe that failed (None, e.g. a query worker timeout) is answered once and asked
            # again next time, never kept for the generation
            self._rows[key] = {n: v for n, v in cached.items() if v is not None}
        return {n: cached.get(n) for n in names}

    def catalog_describe(self, caller: Caller, table: str, project: str | None = None) -> dict[str, Any]:
        caller.require_read()
        meta = self._require_meta()
        name = (table or "").strip().lower()
        if name not in meta.datasets and name not in meta.columns:
            raise ReadError("unknown table; see catalog_list")
        refusal = self._policy(caller).refusal(name, meta.relations.exposure)
        if refusal is not None:
            raise ReadError(refusal)
        snapshot = self._snapshot()
        scope = self._scope(caller, project, snapshot) if project is not None else None
        lookup = FreshnessLookup(meta, self._scope_own(caller, snapshot, scope))
        d = meta.datasets.get(name)
        documented = {c["column_name"]: c for c in meta.catalog_columns.get(name, ())}
        built = dict(meta.columns.get(name, ()))
        columns = []
        for col in [*documented, *(c for c in built if c not in documented)]:
            doc = documented.get(col, {})
            columns.append(
                {
                    "name": col,
                    "type": built.get(col) or doc.get("data_type"),
                    "description": doc.get("description"),
                    "unit": doc.get("unit"),
                    "source_field": doc.get("source_field"),
                    "vendor_computed": doc.get("vendor_computed"),
                    "additivity": doc.get("additivity"),
                    "pii_class": doc.get("pii_class"),
                    "mcp_exposure": doc.get("mcp_exposure"),
                    "example": doc.get("example"),
                    "aliases": list(doc.get("aliases") or []),
                }
            )
        fresh = lookup.freshness(name)
        json_fields = [
            {
                "key": f["source_field"],
                "json_path": f["json_path"],
                "type": f.get("data_type"),
                "format": f.get("value_format"),
                "unit": f.get("unit"),
                "additivity": f.get("additivity"),
                "vendor_computed": f.get("vendor_computed"),
                "description": f.get("description"),
                "example": f.get("example"),
                "documented": True,
            }
            for f in meta.json_fields.get(name, ())
        ]
        samples: dict[str, Any] | None = None
        if scope is not None and name in meta.columns and JSON_COLUMN in built:
            json_fields += self._undocumented_json_keys(
                scope, name, {f["key"] for f in json_fields}, meta, snapshot, caller
            )
        if scope is not None and name in meta.columns:
            # hashed columns are hashed by the compiler; hidden ones are not in the relation (S-10)
            shown = [c for c in built if meta.relations.exposure.of(name, c) != HIDE]
            if shown:
                select_list = ", ".join(exp.to_identifier(c).sql(dialect=DIALECT) for c in shown)
                result = self._query(
                    scope,
                    f"SELECT {select_list} FROM {name} LIMIT {SAMPLE_ROWS}",  # noqa: S608 - quoted identifiers
                    meta,
                    snapshot,
                    caller,
                )
                samples = {
                    "columns": list(result.columns),
                    "rows": [list(map(_cell, r)) for r in result.rows],
                }
        prov = build_provenance([name], lookup)
        caveats = [{"text": c.text, "origin": _caveat_origin(c)} for c in prov.caveats]
        marked = (["sample.rows"] if samples is not None else []) + (
            ["caveats[].text"] if any(c["origin"] == SOURCE_CAVEAT for c in caveats) else []
        )
        return {
            "provenance": prov.short(),
            "untrusted": field_mark(marked),
            "table": name,
            "description": d.description if d else None,
            "grain": d.grain if d else None,
            "keys": list(d.keys) if d else [],
            "sources": list(d.sources) if d else [],
            "join_recipes": list(d.join_recipes) if d else [],
            "pitfalls": list(d.pitfalls) if d else [],
            "caveats": caveats,
            "restatement_window": d.restatement_window if d else None,
            "last_pull": _iso(fresh.last_pull) if fresh else None,
            "in_generation": name in meta.columns,
            "not_built_reason": _not_built(meta, name),
            "columns": columns,
            "json_fields": json_fields,
            "sample": samples,
            "sample_note": None if scope is not None else "pass project to see sample rows of that project",
        }

    def _undocumented_json_keys(
        self, scope: Scope, name: str, documented: set[str], meta: GenerationMeta, snapshot: ProjectSnapshot,
        caller: Caller,
    ) -> list[dict[str, Any]]:  # fmt: skip
        """The ``fields_json`` keys of the scope's newest rows of ``name`` (by ``pulled_at``) the catalog does
        not document (P14.19): an agent sees a key Google or Apple added without running ``json_keys``."""
        sql = (
            f"SELECT DISTINCT unnest(json_keys({JSON_COLUMN})) AS k FROM ("  # noqa: S608 - fixed names
            f"SELECT {JSON_COLUMN} FROM {name} ORDER BY pulled_at DESC LIMIT {JSON_KEY_ROWS}) ORDER BY k"
        )
        try:
            result = self._query(scope, sql, meta, snapshot, caller)
        except ReadError:
            return []  # documentation is still served when the scope cannot read the view
        return [
            {
                "key": str(r[0]),
                "json_path": json_path(str(r[0])),
                "type": "VARCHAR",
                "format": None,
                "unit": None,
                "additivity": None,
                "vendor_computed": None,
                "description": "Not in the catalog: a key of the newest pulls; its value is text.",
                "example": None,
                "documented": False,
            }
            for r in result.rows
            if r[0] is not None and str(r[0]) not in documented
        ]

    def caveats(self, caller: Caller) -> dict[str, Any]:
        """Every documented caveat of the generation's catalog, per table (``mia://caveats``)."""
        caller.require_read()
        meta = self._require_meta()
        policy = self._policy(caller)
        tables = [
            {"table": name, "sources": list(d.sources), "caveats": list(d.pitfalls)}
            for name, d in sorted(meta.datasets.items())
            if d.pitfalls and policy.readable(name, meta.relations.exposure)
        ]
        return {"provenance": self._generation_provenance(meta), "tables": tables}

    # --- tools: SQL --------------------------------------------------------------------------------------

    def _query(
        self, scope: Scope, sql: str, meta: GenerationMeta, snapshot: ProjectSnapshot, caller: Caller,
        *, max_rows: int = DEFAULT_MAX_ROWS, timeout: float | None = None, as_of: datetime | None = None,
    ) -> QueryResult:  # fmt: skip
        worker = self._worker()
        if worker is None:
            raise ReadError("no warehouse generation has been published yet")
        policy = self._policy(caller)
        compiled = None
        try:
            compiled = compile_query(
                sql, scope, meta.relations, policy, as_of, lake_accounts=self._lake_accounts(snapshot, scope)
            )
            ran = QuerySandbox(worker).run(
                compiled.sql, timeout=timeout, max_rows=max_rows, as_of=compiled.as_of is not None
            )
        except SandboxRejected as exc:
            raise ReadError(policy.redact(f"query rejected: {exc}")) from exc
        except QueryError as exc:
            message = _query_error(exc)
            if compiled is not None:  # a binder error names the relation, never the rewrite's alias (P14.21)
                message = compiled.binder_message(message)
            raise ReadError(policy.redact(message)) from exc
        except ValueError as exc:
            raise ReadError(policy.redact(str(exc))) from exc
        lookup = FreshnessLookup(meta, self._scope_own(caller, snapshot, scope))
        provenance = build_provenance(
            compiled.relations, lookup, compiled.as_of, referenced=compiled.columns_of()
        )
        return QueryResult.of(
            ran.columns,
            ran.rows,
            provenance,
            source_truncated=ran.truncated,
            warnings=additivity_warnings(compiled, meta),
            outer_limit=compiled.outer_limit,
        )

    def _binding(self, caller: Caller, scope: Scope) -> Binding:
        """Token + scope + permission version, which covers the token's table access and the generation's
        exposure policy: a ``query_id`` read under one policy does not open under another (S-10)."""
        meta = self.generation_meta()
        exposure = "" if meta is None else meta.relations.exposure.digest()
        return binding_for(caller.access_token(), scope, self._policy(caller).digest(), exposure)

    def access_digest(self, caller: Caller) -> str:
        """The caller's table access and the generation's exposure policy as one digest: a snapshot read
        under one digest (a saved evidence result) is shown only to a caller with the same digest (S-10)."""
        meta = self.generation_meta()
        exposure = "" if meta is None else meta.relations.exposure.digest()
        return f"{self._policy(caller).digest()}:{exposure}"

    def sql_query(
        self,
        caller: Caller,
        project: str,
        sql: str,
        *,
        params: Sequence[object] | Mapping[str, object] | None = None,
        max_rows: int | None = None,
        as_of: str | None = None,
        budget: int | None = None,
        timeout: float | None = None,
    ) -> Page:
        snapshot = self._snapshot()
        scope = self._scope(caller, project, snapshot)
        try:
            instant = None if as_of is None else parse_as_of(as_of)
        except SandboxRejected as exc:
            raise ReadError(f"query rejected: {exc}") from exc
        rows = DEFAULT_MAX_ROWS if max_rows is None else max_rows
        if isinstance(rows, bool) or not isinstance(rows, int) or not 1 <= rows <= MAX_ROWS:
            raise ReadError(f"max_rows must be between 1 and {MAX_ROWS}")
        text = bind_params(sql, params)
        meta = self._require_meta()
        result = self._query(
            scope, text, meta, snapshot, caller, max_rows=rows, timeout=timeout, as_of=instant
        )
        try:
            return self._cache.first_page(self._binding(caller, scope), result, budget)
        except ValueError as exc:
            raise ReadError(str(exc)) from exc

    def campaign_assignment(self, platform: str, campaign_id: str) -> str | None:
        """The project the published ``link.campaign_app`` assigns a campaign to (status ``assigned``);
        ``None`` when it assigns none or no generation has the link yet. MIA's own lookup, not agent SQL
        (the write proposals' binding check, U-09)."""
        sql = (
            "SELECT project_id FROM link.campaign_app WHERE platform = "  # noqa: S608 - parser-built literals
            f"{_quote(platform)} AND campaign_id = {_quote(campaign_id)} "
            "AND status = 'assigned' AND project_id IS NOT NULL"
        )
        try:
            _, rows = self._run(sql, max_rows=2)
        except ReadError:
            return None
        projects = {str(r[0]) for r in rows}
        return projects.pop() if len(projects) == 1 else None

    def project_scope(self, caller: Caller, project: str) -> str:
        """The one project a tool that reaches a source API runs for; ``portfolio`` is refused (U-09)."""
        if project == PORTFOLIO:
            caller.require_read()
            raise ReadError("this tool runs for one project: give a project ID, not 'portfolio'")
        scope = self._scope(caller, project)
        if scope.project is None:  # pragma: no cover - _scope gives a project for a project ID
            raise ReadError("unknown project; use project_resolve or projects_list")
        return str(scope.project)

    def rows_page(
        self,
        caller: Caller,
        project: str,
        relation: str,
        columns: Sequence[str],
        rows: Sequence[Sequence[object]],
        budget: int | None = None,
        *,
        pending: "LakeAnswer | None" = None,
    ) -> Page:
        """A page of rows MIA built itself (not agent SQL), with the provenance of ``relation`` in the
        project's scope, paged by ``query_id`` like ``sql_query`` (U-03).

        The generation's ``mcp_exposure`` of ``relation`` applies as in ``sql_query`` (S-10): a token that
        may not read the relation is refused, ``hide`` columns are left out and ``hash`` columns hashed.
        ``pending`` names the lake pull the rows come from when no published generation holds it yet
        (P15.18): the provenance summary and its structured form say so, with the catalog caveats of
        ``relation`` kept. With no published generation at all (a fresh data folder, P15.24) the shipped
        catalog gives the exposure and the caveats, so the call that already spent its pull still answers."""
        snapshot = self._snapshot()
        scope = self._scope(caller, project, snapshot)
        meta = self.generation_meta() or shipped_meta(self._clock())  # a fresh data folder (P15.24)
        policy = self._policy(caller)
        refusal = policy.refusal(relation, meta.relations.exposure)
        if refusal is not None:
            raise ReadError(refusal)
        shown_columns, shown_rows = _exposed(relation, columns, rows, meta.relations.exposure, policy)
        lookup = FreshnessLookup(meta, self._scope_own(caller, snapshot, scope))
        provenance = build_provenance([relation], lookup)
        if pending is not None:
            provenance = replace(provenance, answer=pending.line())
        result = QueryResult.of(shown_columns, shown_rows, provenance)
        try:
            return self._cache.first_page(self._binding(caller, scope), result, budget)
        except ValueError as exc:
            raise ReadError(str(exc)) from exc

    def query(
        self,
        caller: Caller,
        project: str,
        sql: str,
        *,
        max_rows: int = DEFAULT_MAX_ROWS,
        timeout: float | None = None,
    ) -> QueryResult:
        """``sql_query`` without the token budget and paging: the whole (row-capped) result with its
        provenance, through the same compiler and sandbox (the panel's SQL console and preview, P2.08)."""
        snapshot = self._snapshot()
        scope = self._scope(caller, project, snapshot)
        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or not 1 <= max_rows <= MAX_ROWS:
            raise ReadError(f"max_rows must be between 1 and {MAX_ROWS}")
        text = bind_params(sql, None)
        meta = self._require_meta()
        return self._query(scope, text, meta, snapshot, caller, max_rows=max_rows, timeout=timeout)

    def gaps(self, caller: Caller, project: str) -> list[dict[str, Any]]:
        """The ``state.sqlite`` ``gaps`` records of the sources a scope may see, by date (panel list)."""
        snapshot = self._snapshot()
        scope = self._scope(caller, project, snapshot)
        sources = self._scope_sources(caller, snapshot, scope)
        connection_ids = None if scope.portfolio else self._project_sources(snapshot, {str(scope.project)})[1]
        out = []
        with self._engine().connect() as conn:
            for r in conn.execute(select(gaps).order_by(gaps.c.source_date, gaps.c.source_id)).all():
                visible = (sources is None and connection_ids is None) or r.source_id in (
                    (sources or set()) | (connection_ids or set())
                )
                if not visible:
                    continue
                out.append(
                    {
                        "source": r.source_id,
                        "stream": r.stream,
                        "source_date": r.source_date,
                        "status": r.status,
                        "reason": escape(str(r.reason)),
                        "detected_at": r.detected_at,
                    }
                )
        return out

    def sql_page(self, caller: Caller, project: str, query_id: str, *, budget: int | None = None) -> Page:
        scope = self._scope(caller, project)
        try:
            return self._cache.next_page(self._binding(caller, scope), query_id, budget)
        except QueryIdDenied as exc:
            raise ReadError(str(exc)) from exc
        except ValueError as exc:
            raise ReadError(str(exc)) from exc

    def entity_history(
        self,
        caller: Caller,
        project: str,
        entity_id: str,
        *,
        platform: str | None = None,
        field_name: str | None = None,
        budget: int | None = None,
    ) -> Page:
        snapshot = self._snapshot()
        scope = self._scope(caller, project, snapshot)
        if not isinstance(entity_id, str) or not entity_id.strip():
            raise ReadError("entity_id is required")
        meta = self._require_meta()
        columns = [c for c, _ in meta.columns.get(ENTITY_HISTORY, ())]
        if not columns:
            lookup = FreshnessLookup(meta, self._scope_own(caller, snapshot, scope))
            empty = QueryResult.of(("note",), [], build_provenance([ENTITY_HISTORY], lookup))
            page = self._cache.first_page(self._binding(caller, scope), empty, budget)
            page.structured["warning"] = "no entity change history in this warehouse yet"
            return page
        where = [f"{_entity_column(columns)} = {_quote(entity_id)}"]
        if platform is not None:
            where.append(f"{_first(columns, ('platform', 'source'))} = {_quote(platform)}")
        if field_name is not None:
            where.append(f"{_first(columns, ('field', 'field_name'))} = {_quote(field_name)}")
        order = _first(columns, ("changed_at", "detected_at", "observed_at", "pulled_at"), required=False)
        sql = f"SELECT * FROM {ENTITY_HISTORY} WHERE {' AND '.join(where)}"  # noqa: S608 - parser-built literals
        if order:
            sql += f" ORDER BY {order} DESC"
        result = self._query(scope, sql, meta, snapshot, caller, max_rows=HISTORY_ROWS)
        return self._cache.first_page(self._binding(caller, scope), result, budget)

    # --- tools: sync state -------------------------------------------------------------------------------

    def sync_status(
        self,
        caller: Caller,
        project: str,
        source: str | None = None,
        job_ids: Sequence[int] | None = None,
    ) -> dict[str, Any]:
        snapshot = self._snapshot()
        scope = self._scope(caller, project, snapshot)
        if job_ids is not None and len(job_ids) > MAX_JOB_IDS:
            raise ReadError(f"at most {MAX_JOB_IDS} job_ids per sync_status call")
        sources = self._scope_sources(caller, snapshot, scope)
        project_id = None if scope.portfolio else scope.project
        connection_ids = None if project_id is None else self._status_sources(snapshot, {str(project_id)})[1]
        if sources is not None:
            sources |= self._status_sources(snapshot, ())[0]
        generation = self._generation()
        meta = self.generation_meta() if generation is not None else None
        state = self._state_rows(
            sources,
            connection_ids,
            detail=True,
            snapshot=snapshot,
            project_id=project_id,
        )
        # P14.15: one row per (connection, stream). The lake pulls of the scope's connections are attributed
        # to the connection that owns each account (``mia.mcp.status``) and meet its jobs in the same row;
        # U-09 (P11.47): never another project's connection of the same connector.
        streams: dict[StatusKey, dict[str, Any]] = {}
        for (cid, src, stream), p in self._attributed(snapshot, meta, connection_ids).items():
            streams[(cid, src, stream)] = {
                "connection_id": cid,
                **self._stream(p),
                **_state_defaults(),
                "last_published_at": _iso(p.last_complete),
                "visible_to_queries": p.last_complete is not None,
            }
        progress = self._stream_progress(connection_ids)
        for (sid, stream), info in state["streams"].items():
            entry = self._status_entry(snapshot, streams, sid, stream)
            entry.update(info)
            entry.update(progress.get((sid, stream), {}))
        for (sid, stream), (reason, unscheduled) in self._will_not_sync(
            snapshot, connection_ids, state["streams"]
        ).items():
            entry = self._status_entry(snapshot, streams, sid, stream)
            entry["will_not_sync"] = reason
            if unscheduled:
                # P14.14: a stream that cannot have data is never "ok", whatever an earlier no-op run left
                entry["health"] = NOT_SCHEDULED
        self._fold_builtin(snapshot, streams)
        self._connection_states(snapshot, streams)
        self._attach_scan_coverage(snapshot, meta, streams)
        writers = self._writers()
        for (_, src, stream), e in streams.items():
            e["written_by"] = writers.get((src, stream))
        filter_warnings: list[str] = []
        if source is not None:
            streams = {k: e for k, e in streams.items() if source in (e["source"], e["connection_id"])}
            if not streams:
                filter_warnings = self._source_filter_warning(snapshot, connection_ids, project_id, source)
        rows: list[dict[str, Any]] = [streams[k] for k in sorted(streams, key=_status_order)]
        tracked: list[dict[str, Any]] | None = None
        if job_ids is not None:
            tracked = self._job_states(job_ids, sources, connection_ids, snapshot, project_id, generation)
            # a poll stays small: only the streams of the tracked jobs (their visibility and publish state)
            found = [j for j in tracked if j["status"] != "not_found"]
            by_connection = {(j["connection_id"], j["stream"]) for j in found}
            by_connector = {(j["source"], j["stream"]) for j in found}
            rows = [
                e
                for e in rows
                if (e["connection_id"], e["stream"]) in by_connection
                or (e["connection_id"] is None and (e["source"], e["stream"]) in by_connector)
            ]
            errors = {(j["connection_id"], j["stream"], j["error"]): j["job_id"] for j in found if j["error"]}
            for e in rows:  # the whole text stays in a call without job_ids
                for name in ("last_error", "will_not_sync", "history_last_error"):
                    if e.get(name) is not None:
                        e[name] = _clip(str(e[name]), JOB_ERROR_CHARS)
                same = errors.get((e["connection_id"], e["stream"], e["last_error"]))
                if same is not None:  # P14.16: the tracked job carries this text already (jobs[].error)
                    e["last_error"] = f"see jobs[] job {same}"
                if e.get("hold") is not None:
                    e["hold"] = {**e["hold"], "reason": _clip(str(e["hold"]["reason"]), JOB_ERROR_CHARS)}
                e["open_gaps"] = [
                    {**g, "reason": _clip(str(g["reason"]), JOB_ERROR_CHARS)}
                    | (
                        {}
                        if g["last_fill_error"] is None
                        else {"last_fill_error": _clip(str(g["last_fill_error"]), JOB_ERROR_CHARS)}
                    )
                    for g in e["open_gaps"][:POLL_OPEN_GAPS]
                ]
                if not e["open_gap_count"]:  # P15.07: a stream with no open gap leaves its schema defaults
                    for name in ("open_gaps", "open_gap_count", "coverage"):
                        e.pop(name, None)
                # P15.09: the writer and the recent job counts likewise leave their defaults (null, {})
                for name, default in (("written_by", None), ("jobs_recent", {})):
                    if e.get(name) == default:
                        e.pop(name, None)
        return {
            "provenance": self._state_provenance(generation),
            "untrusted": field_mark(
                [
                    "streams[].last_error",
                    "streams[].hold.reason",
                    "streams[].will_not_sync",
                    "streams[].history_last_error",
                    "streams[].open_gaps[].reason",
                    "streams[].open_gaps[].last_fill_error",
                    "jobs[].error",
                    "jobs[].waiting_for",
                    "connections[].last_test_result",
                    "repositories[].error",
                ]
            ),
            "scope": PORTFOLIO if scope.portfolio else scope.project,
            "streams": rows,
            "repositories": [] if job_ids is not None else self._repository_rows(snapshot, project_id),
            "connections": self._recovery_rows(snapshot, connection_ids, project_id),
            "jobs": tracked,
            "warehouse": self._warehouse(generation),
            "warnings": self._connection_warnings(
                [
                    self._connection(c, self._clock())
                    for c in snapshot.connections
                    if connection_ids is None or c.connection_id in connection_ids
                ],
                self._binding_waits(snapshot, connection_ids, state),
            )
            + self._builtin_warnings(snapshot, meta, self._clock())
            + self._publish_warnings(generation)
            + filter_warnings,
        }

    def _repository_rows(self, snapshot: ProjectSnapshot, project_id: str | None) -> list[dict[str, Any]]:
        """P22.05: the repositories bound in the scope (U-09: one project's own bindings), each once, with how
        MIA keeps it; the demo's local copy reads ``demo (local, no sync)`` and has no job."""
        engine = self._engine()
        records = {r.repo: r for r in RepoSyncStore(engine).all()}
        demo = demo_repositories(engine)
        seen: dict[str, dict[str, Any]] = {}
        for b in sorted(snapshot.repos, key=lambda b: (b.repo.lower(), b.created_at)):
            if (project_id is not None and b.project_id != project_id) or b.repo in seen:
                continue
            rec = records.get(b.repo)
            seen[b.repo] = {
                "repo": b.repo,
                "connection_id": b.connection_id,
                "sync": DEMO_SYNC if b.repo.lower() in demo else GITHUB_SYNC,
                "status": rec.status if rec is not None else "never",
                "head_commit": rec.head_commit if rec is not None else None,
                "commits": rec.commits if rec is not None else None,
                "synced_at": rec.synced_at if rec is not None else None,
                "error": None if rec is None or rec.error is None else escape(rec.error),
            }
        return list(seen.values())

    def _recovery_rows(
        self, snapshot: ProjectSnapshot, connection_ids: set[str] | None, project_id: str | None
    ) -> list[dict[str, Any]]:
        """P16.05: per connection of the scope (U-09) on ``auth_error``, or with 401 strikes below the P15.02
        threshold: why it stopped, its last test and its next automatic test (``mia.connectors.stale_auth``).
        The test result is redacted (S-01), scrubbed of other projects' parts (U-09) and escaped (S-08)."""
        recovery = self._recovery() or AuthRecovery()
        engine = self._engine()
        connectors = self._connectors() if self._connectors is not None else {}
        with engine.connect() as conn:
            checked = {
                str(r.connection_id): r.credential_checked_at
                for r in conn.execute(
                    select(connections_table.c.connection_id, connections_table.c.credential_checked_at)
                ).all()
            }
        part_names = PartNameStore(engine).all() if project_id is not None else None
        out: list[dict[str, Any]] = []
        for c in sorted(snapshot.connections, key=lambda c: c.connection_id):
            if connection_ids is not None and c.connection_id not in connection_ids:
                continue
            if c.status != AUTH_ERROR and recovery.strike_count(c.connection_id) == 0:
                continue
            stamp = checked.get(c.connection_id)
            state = recovery.of(
                engine,
                c.connection_id,
                status=c.status,
                connector=connectors.get(c.source),
                checked_at=datetime.fromisoformat(str(stamp)) if stamp else None,
            )
            result = None
            if state.last_test is not None:
                text = state.last_test.result
                if project_id is not None:
                    text = scrub_foreign_parts(text, snapshot, project_id, part_names)
                result = escape(text)
            if c.status != AUTH_ERROR:
                step = "MIA retries the rejected pulls by itself; the status is unchanged"
            elif state.next_test_at is not None:
                step = (
                    "MIA tests the saved credential again by itself at next_test_at and resumes on a pass; "
                    "run connection_test to test it now"
                )
            elif state.cause == "permission_403":
                step = "needs a human: grant the missing permission at the source, then run connection_test"
            else:
                step = "needs a human: renew the credential on MIA's own page or run connection_test"
            out.append(
                {
                    "connection_id": c.connection_id,
                    "source": c.source,
                    "connection_status": c.status,
                    "auth_error_cause": state.cause,
                    "last_test_at": _iso(state.last_test.at) if state.last_test is not None else None,
                    "last_test_result": result,
                    "next_test_at": _iso(state.next_test_at),
                    "auth_strikes": state.strikes,
                    "next_step": step,
                }
            )
        return out

    def _attach_scan_coverage(
        self, snapshot: ProjectSnapshot, meta: GenerationMeta | None, streams: dict[StatusKey, dict[str, Any]]
    ) -> None:
        """P15.11: ``scan_coverage`` on the scan stream's row of each connection, over the lake accounts that
        connection owns (the attribution of the pull summary, U-09)."""
        if meta is None or not meta.scan_coverage:
            return
        recorded = ConnectionStreamStore(self._engine()).lake_accounts()
        for (cid, src, stream), entry in streams.items():
            if cid is None or stream != STATUS_STREAM:
                continue
            own = OwnAccounts.of(snapshot, {cid}, recorded)
            merged = merge_coverage(
                [c for (s, a), c in sorted(meta.scan_coverage.items()) if s == src and own.holds(s, a)]
            )
            if merged is not None:
                entry["scan_coverage"] = merged.as_dict()

    @staticmethod
    def _source_filter_warning(
        snapshot: ProjectSnapshot, connection_ids: set[str] | None, project_id: str | None, source: str
    ) -> list[str]:
        """P15.08: a ``source`` filter that matches no connection of the scope says so and names the scope's
        own connectors, so 'not bound', a typo and 'never synced' differ. It never says whether another
        project or an unbound connection of that connector exists (U-09: no foreign ID, status or time)."""
        in_scope = [
            c for c in snapshot.connections if connection_ids is None or c.connection_id in connection_ids
        ]
        if any(source in (c.source, c.connection_id) for c in in_scope):
            return []
        connectors = ", ".join(sorted({c.source for c in in_scope})) or "none"
        if project_id is None:
            return [
                f"no connection of '{source}' exists; the connectors in this scope are: {connectors}; "
                "a connector appears here once one of its connections is added"
            ]
        return [
            f"no connection of '{source}' is used by project {project_id}; this project's connectors are: "
            f"{connectors}; a connection must be bound to the project (panel or project_overview) before its "
            "streams appear here"
        ]

    # --- sync_status: requested jobs and stream progress (P11.47) ------------------------------------------

    @staticmethod
    def _source_of(snapshot: ProjectSnapshot, source_id: str) -> str:
        """The connector of a jobs/schedule ``source_id`` (a connection ID, else already a connector)."""
        c = next((c for c in snapshot.connections if c.connection_id == source_id), None)
        return source_id if c is None else c.source

    def _own_accounts(
        self, snapshot: ProjectSnapshot, connection_ids: set[str] | None
    ) -> "OwnAccounts | None":
        """The lake accounts of ``connection_ids`` (``None`` = every account: portfolio scope)."""
        if connection_ids is None:
            return None
        recorded = ConnectionStreamStore(self._engine()).lake_accounts()
        return OwnAccounts.of(snapshot, connection_ids, recorded)

    def _lake_accounts(self, snapshot: ProjectSnapshot, scope: Scope) -> LakeAccounts | None:
        """The project's own lake accounts for the pull metadata filter of SQL (P14.03): the same
        ``OwnAccounts`` as ``sync_status``, so SQL on ``meta.pulls`` and the status tools agree: the built-in
        shared reference connections (ECB rates) included, another project's connections never (review r1)."""
        if scope.portfolio:
            return None
        own = self._own_accounts(snapshot, self._status_sources(snapshot, {str(scope.project)})[1])
        return None if own is None else LakeAccounts(own.accounts, own.whole_sources)

    def _attributed(
        self, snapshot: ProjectSnapshot, meta: GenerationMeta | None, connection_ids: set[str] | None
    ) -> dict[StatusKey, StreamPulls]:
        """The published pull summary per (connection, connector, stream) of ``connection_ids`` (``None`` =
        every connection plus the pulls none claims; P14.15, ``mia.mcp.status``)."""
        if meta is None:
            return {}
        recorded = ConnectionStreamStore(self._engine()).lake_accounts()
        return attribute_pulls(snapshot, meta.account_pulls, recorded, connection_ids)

    def _status_entry(
        self, snapshot: ProjectSnapshot, streams: dict[StatusKey, dict[str, Any]], sid: str, stream: str
    ) -> dict[str, Any]:
        """The status row of a jobs/schedule/gaps ``source_id`` and stream: a connection ID, or a connector ID
        (records written before connections had IDs) that belongs to the connector's only connection, else
        to no connection."""
        connector = self._source_of(snapshot, sid)
        cid: str | None = sid
        if connector == sid:
            same = [c.connection_id for c in snapshot.connections if c.source == sid]
            cid = same[0] if len(same) == 1 else None
        return streams.setdefault(
            (cid, connector, stream),
            {"connection_id": cid, **_empty_stream(connector, stream), **_state_defaults()},
        )

    def _stream_progress(self, connection_ids: set[str] | None) -> dict[tuple[str, str], dict[str, Any]]:
        """Per (connection, stream): the newest finished pull job, unpublished data and a typical run time."""
        current_generation = self._generation()
        current = None if current_generation is None else current_generation.n
        out: dict[tuple[str, str], dict[str, Any]] = {}
        durations: dict[tuple[str, str], list[float]] = {}
        j = jobs.c
        stmt = (
            select(j.source_id, j.stream, j.kind, j.started_at, j.finished_at, j.published_generation)
            .where(j.status == "done", j.kind.in_(_PULL_KINDS), j.finished_at.is_not(None))
            .order_by(j.finished_at, j.job_id)
        )
        if connection_ids is not None:
            stmt = stmt.where(j.source_id.in_(sorted(connection_ids)))
        with self._engine().connect() as conn:
            rows = conn.execute(stmt).all()
        for r in rows:
            e = out.setdefault(
                (r.source_id, r.stream), {"last_job_finished_at": None, "pending_publish": False}
            )
            finished = _when(r.finished_at)
            e["last_job_finished_at"] = _iso(finished)
            published = r.published_generation
            if published is None or current is None or int(published) > current:
                e["pending_publish"] = True
            started = _when(r.started_at)
            if r.kind == "pull" and started is not None and finished is not None:
                durations.setdefault((r.source_id, r.stream), []).append((finished - started).total_seconds())
        for key, seconds in durations.items():
            recent = sorted(seconds[-TYPICAL_JOBS:])
            out[key]["typical_seconds"] = round(recent[len(recent) // 2])
        return out

    def _writers(self) -> dict[tuple[str, str], str]:
        """Per (connector, stream): the stream whose job writes its pulls when that is another stream's job
        (a connector's ``written_by``, P15.09); a stream its own job writes is not listed."""
        connectors = self._connectors() if self._connectors is not None else {}
        return {
            (source, stream): writer
            for source, connector in connectors.items()
            for stream, writer in writers_of(connector).items()
        }

    def _will_not_sync(
        self,
        snapshot: ProjectSnapshot,
        connection_ids: set[str] | None,
        state_streams: Mapping[tuple[str, str], Mapping[str, Any]],
    ) -> dict[tuple[str, str], tuple[str, bool]]:
        """Streams the scheduler never pulls, with why: a hold (P11.39), a binding wait (P11.51), a stream
        that cannot have data (P11.52) or a data feed switched off; the flag marks the P11.52 kind (its
        health is ``not_scheduled``, P14.14)."""
        from mia.scheduler.manual import binding_refusal, unscheduled_streams, waiting_part

        engine = self._engine()
        specs = self._specs() if self._specs is not None else {}
        connectors = self._connectors() if self._connectors is not None else {}
        store = ConnectionStreamStore(engine)
        out: dict[tuple[str, str], tuple[str, bool]] = {}
        for c in snapshot.connections:
            if connection_ids is not None and c.connection_id not in connection_ids:
                continue
            spec = specs.get(c.source)
            connector = connectors.get(c.source)
            settings = store.settings(c.connection_id)
            names = [s.name for s in spec.streams] if spec is not None else []
            names += [stream for stream in sorted(settings) if stream not in names]
            names += [
                stream for sid, stream in state_streams if sid == c.connection_id and stream not in names
            ]
            selector = getattr(connector, "bound_selector", None)
            part = waiting_part(snapshot, c, selector if isinstance(selector, str) else None)
            unscheduled = unscheduled_streams(engine, connector, spec, c.connection_id)
            written_by = writers_of(connector)
            for stream in names:
                hold = state_streams.get((c.connection_id, stream), {}).get("hold")
                never = False
                if hold is not None:
                    reason = f"held ({hold['kind']}): {hold['reason']}"
                elif c.status in STOPPED_STATUSES:
                    reason = stopped_reason(c.connection_id, c.status)
                elif not settings.get(stream, _ENABLED).enabled:
                    reason = "the data feed is off"
                elif part is not None:
                    reason = binding_refusal(part)
                elif stream in unscheduled and stream in written_by:
                    # P15.09: another stream's job writes its pulls; that row holds the jobs behind them
                    reason = f"written by the {written_by[stream]} job; see that row for its jobs"
                    never = True
                elif stream in unscheduled:
                    reason, never = f"not scheduled: {escape(unscheduled[stream])}", True
                else:
                    continue
                out[(c.connection_id, stream)] = (reason, never)
        return out

    def _job_states(
        self,
        job_ids: Sequence[int],
        sources: set[str] | None,
        connection_ids: set[str] | None,
        snapshot: ProjectSnapshot,
        project_id: str | None,
        generation: Generation | None,
    ) -> list[dict[str, Any]]:
        """The requested jobs; another project's job (or an unknown ID) is ``not_found`` with no detail."""
        wanted = list(dict.fromkeys(int(i) for i in job_ids))
        if not wanted:
            return []
        engine = self._engine()
        with engine.connect() as conn:
            rows = {
                int(r.job_id): r for r in conn.execute(select(jobs).where(jobs.c.job_id.in_(wanted))).all()
            }
        holds = StreamHoldStore(engine).holds()
        part_names = PartNameStore(engine).all() if project_id is not None else None
        current = None if generation is None else generation.n
        now = self._clock()

        def clean(raw: str) -> str:
            text = (
                scrub_foreign_parts(raw, snapshot, project_id, part_names) if project_id is not None else raw
            )
            return escape(text)

        out: list[dict[str, Any]] = []
        for job_id in wanted:
            r = rows.get(job_id)
            # the same visibility as the stream rows (``_state_rows``): the scope's connections and sources
            if r is None or (
                connection_ids is not None
                and r.source_id not in connection_ids
                and r.source_id not in (sources or set())
            ):
                out.append({"job_id": job_id, "status": "not_found"})
                continue
            connection = next((c for c in snapshot.connections if c.connection_id == r.source_id), None)
            not_before = _when(r.not_before)
            waiting: str | None = None
            if r.status == "queued":
                hold = holds.get((r.source_id, r.stream))
                if hold is not None:
                    waiting = f"source held: {clean(hold.reason)}"
                elif connection is not None and connection.status == AUTH_ERROR:
                    waiting = "source held: the source rejected the saved credential"
                elif r.error_kind == RATE_LIMITED and not_before is not None and not_before > now:
                    waiting = f"rate limit until {_iso(not_before)}"
                elif not_before is not None and not_before > now:
                    waiting = f"retry after {_iso(not_before)}"
                else:
                    waiting = "source slot"
            published = None if r.published_generation is None else int(r.published_generation)
            out.append(
                {
                    "job_id": job_id,
                    "connection_id": r.source_id,
                    "source": r.source_id if connection is None else connection.source,
                    "stream": r.stream,
                    "kind": r.kind,
                    "priority": int(r.priority),
                    "status": r.status,
                    "created_at": _iso(_when(r.created_at)),
                    "started_at": _iso(_when(r.started_at)),
                    "finished_at": _iso(_when(r.finished_at)),
                    "attempts": int(r.attempts),
                    "not_before": _iso(not_before),
                    "error": None if r.error is None else _clip(clean(str(r.error)), JOB_ERROR_CHARS),
                    "waiting_for": waiting,
                    "published_generation": published,
                    "visible": published is not None and current is not None and published <= current,
                }
            )
        return out

    # --- helpers -----------------------------------------------------------------------------------------

    def _state_rows(
        self,
        sources: set[str] | None,
        connection_ids: set[str] | None,
        *,
        detail: bool = False,
        snapshot: ProjectSnapshot | None = None,
        project_id: str | None = None,
        scrub: bool = True,
    ) -> dict[str, Any]:
        """Jobs, schedule, holds and gaps of the visible sources (``source_id`` is a source or a connection
        ID), read through the shared stream health (``mia.mcp.status.stream_health``, P14.16). Stored error
        texts are scrubbed of other projects' parts when ``project_id`` is set (U-09) and escaped (S-08)."""
        part_names = PartNameStore(self._engine()).all() if snapshot is not None and project_id else None

        def clean_error(raw: str) -> str:
            text = (
                scrub_foreign_parts(raw, snapshot, project_id, part_names)
                if snapshot is not None and project_id is not None
                else raw
            )
            return escape(text)

        def visible(source_id: str) -> bool:
            if sources is None and connection_ids is None:
                return True
            return source_id in (sources or set()) or source_id in (connection_ids or set())

        health = stream_health(self._engine(), now=self._clock(), visible=visible, clean=clean_error)
        return {
            "streams": health.streams if detail else {},
            "failed": health.failed_jobs,
            "open_gaps": health.open_gap_days,
            "all": health.streams,
            "failing": set(health.failing),
            "health": health,
            "texts": scrub,
        }

    def _counters(self, state: Mapping[str, Any]) -> dict[str, int]:
        """The status counters every overview reports from the shared stream health (P14.16)."""
        health: StreamHealth = state["health"]
        return {
            "failed_jobs": health.failed_jobs,
            "failing_streams": len(health.failing),
            "held_streams": len(health.held),
            "stopped_streams": health.stopped_streams,
            "open_gaps": health.open_gap_days,
            "history_failed_recent": health.history_failed_recent,
        }

    def _binding_waits(
        self, snapshot: ProjectSnapshot, connection_ids: Collection[str] | None, state: Mapping[str, Any]
    ) -> set[str]:
        """Active connections that wait for a binding and pull nothing (P11.51): the connector's bound
        selector has no binding, or (connectors not configured, as in older records) the connection's newest
        pulls stopped only because nothing was bound and none of its streams pulls."""
        from mia.scheduler.manual import waiting_part

        health: StreamHealth = state["health"]
        connectors = self._connectors() if self._connectors is not None else {}
        out: set[str] = set()
        for c in snapshot.connections:
            if connection_ids is not None and c.connection_id not in connection_ids:
                continue
            if c.status != "active" or is_builtin(c.connection_id):
                continue
            selector = getattr(connectors.get(c.source), "bound_selector", None)
            if waiting_part(snapshot, c, selector if isinstance(selector, str) else None) is not None:
                out.add(c.connection_id)
                continue
            mine = {k: e for k, e in health.streams.items() if k[0] == c.connection_id}
            waiting = {k for k in mine if k in health.binding_waits}
            if waiting and not [e for e in mine.values() if e["health"] in ("ok", "failed", "retrying")]:
                out.add(c.connection_id)
        return out

    @staticmethod
    def _connection(c: Any, now: datetime) -> dict[str, Any]:
        return {
            "connection_id": c.connection_id,
            "source": c.source,
            "level": c.level,
            "display_name": c.display_name,
            "status": c.status,
            "expires_at": _iso(c.expires_at),
            "expired": c.expires_at is not None and c.expires_at <= now,
        }

    @staticmethod
    def _with_last_pull(item: dict[str, Any], attributed: Mapping[StatusKey, StreamPulls]) -> dict[str, Any]:
        """``last_pull``: the newest complete pull of the connection's own lake accounts (P14.15, P14.16),
        never another connection of the same connector; the same time sync_status reports."""
        times = [
            p.last_complete
            for (cid, _, _), p in attributed.items()
            if cid == item["connection_id"] and p.last_complete is not None
        ]
        return {**item, "last_pull": _iso(max(times)) if times else None}

    @staticmethod
    def _stream(p: StreamPulls) -> dict[str, Any]:
        return {
            "source": p.source,
            "stream": p.stream,
            "pulls": p.pulls,
            "last_pull": _iso(p.last_pull),
            "last_complete_pull": _iso(p.last_complete),
            "last_status": p.last_status,
            "covered_through": p.covered_through,
            "requested_through": p.requested_through,
            "truncated_pulls": p.truncated,
        }

    @staticmethod
    def _connection_states(snapshot: ProjectSnapshot, streams: dict[StatusKey, dict[str, Any]]) -> None:
        """Every row's ``connection_status`` (P15.07); a row of a rejected or disconnected connection that is
        not held is ``stopped``, also one no job has mentioned yet (a configured stream never pulled)."""
        status = {c.connection_id: c.status for c in snapshot.connections}
        for (cid, _, _), e in streams.items():
            e["connection_status"] = None if cid is None else status.get(cid)
            if e["connection_status"] in STOPPED_STATUSES and e.get("hold") is None:
                e["health"] = "stopped"
                if e.get("stopped") is None:
                    e["stopped"] = {"connection_status": e["connection_status"], "since": None}
            elif e.get("stopped") is None:
                e.pop("stopped", None)  # set only while stopped: 50 tracked rows stay in the budget

    @classmethod
    def _warnings(
        cls,
        connections: Iterable[Mapping[str, Any]],
        state: Mapping[str, Any],
        waits: Collection[str] = (),
    ) -> list[str]:
        """Credential, connection, failing, held, binding-wait and open-gap warnings (P14.16): the same
        stream health as ``sync_status``. A hold's reason is quoted only where its text was scrubbed for the
        scope (``state['texts']``); otherwise ``sync_status`` of the project has it."""
        out = cls._connection_warnings(connections, waits)
        for (sid, stream), e in sorted(state["all"].items()):
            if (sid, stream) in state["failing"]:
                out.append(f"stream {sid}/{stream}: last pull failed")
            if e["hold"] is not None:
                hold = e["hold"] if state.get("texts", True) else {**e["hold"], "reason": "see sync_status"}
                out.append(hold_warning(f"{sid}/{stream}", hold))
            gap = gap_warning(f"{sid}/{stream}", e)
            if gap is not None:
                out.append(gap)
        return out

    @staticmethod
    def _connection_warnings(
        connections: Iterable[Mapping[str, Any]], waits: Collection[str] = ()
    ) -> list[str]:
        """The connection part of the warnings (credential expiry, status, binding wait), shared by
        ``sync_status`` and both overviews (P15.07); only the scope's own connections are passed (U-09)."""
        out = []
        for c in connections:
            name = f"connection {c['connection_id']} ({c['source']})"
            if c["expired"]:
                out.append(f"{name}: credential expired at {c['expires_at']}")
            elif c["expires_at"] is not None:
                out.append(f"{name}: credential expires at {c['expires_at']}")
            if c["status"] == AUTH_ERROR:
                out.append(
                    f"{name}: status {AUTH_ERROR}: the source rejected the credential, so its streams are "
                    "stopped and their data ends at the last successful pull until the credential is renewed "
                    "in the panel (see sync_status for the error)"
                )
            elif c["status"] != "active":
                out.append(f"{name}: status {c['status']}")
            elif c["connection_id"] in waits:
                out.append(f"{name}: waiting for a binding, nothing is pulled")
        return out

    @staticmethod
    def _fold_builtin(snapshot: ProjectSnapshot, streams: dict[StatusKey, dict[str, Any]]) -> None:
        """One row per built-in stream (P14.06), listed with its health even before the first pull."""
        from mia.connectors.ecb_fx.connector import SOURCE as ECB
        from mia.connectors.ecb_fx.connector import STREAM as ECB_STREAM

        for c in snapshot.connections:
            if is_builtin(c.connection_id) and c.source == ECB:
                streams.setdefault(
                    (c.connection_id, ECB, ECB_STREAM),
                    {"connection_id": c.connection_id, **_empty_stream(ECB, ECB_STREAM), **_state_defaults()},
                )

    def _builtin_warnings(
        self, snapshot: ProjectSnapshot, meta: "GenerationMeta | None", now: datetime
    ) -> list[str]:
        """A warning while a built-in ECB source has never completed a pull, is held or is stale (P14.06)."""
        from mia.connectors.ecb_fx.connector import (
            SOURCE as ECB,
        )
        from mia.connectors.ecb_fx.connector import (
            STREAM as ECB_STREAM,
        )
        from mia.connectors.ecb_fx.connector import (
            last_fixing_day,
            rates_stale,
        )

        builtin = [c for c in snapshot.connections if is_builtin(c.connection_id) and c.source == ECB]
        if not builtin:
            return []
        name = "ECB exchange rates (built-in source ecb_fx/daily_rates)"
        holds = StreamHoldStore(self._engine()).holds()
        out: list[str] = []
        for c in builtin:
            hold = holds.get((c.connection_id, ECB_STREAM))
            if hold is not None:
                out.append(
                    f"{name}: held ({hold.kind}), so core.fx_rates gets no new rates; "
                    "see sync_status for the reason"
                )
        pulls = [] if meta is None else [p for p in meta.pulls if (p.source, p.stream) == (ECB, ECB_STREAM)]
        covered = max(
            (p.covered_through for p in pulls if p.last_complete and p.covered_through), default=None
        )
        today = now.astimezone(UTC).date()
        if not builtin_pulls_on(self._engine()):
            # P24.85: the built-in pull waits for the install's first real source, so rates an earlier version
            # pulled are old on purpose: said first, never as "stale"
            demo = get_setting(self._engine(), MODE_KEY) == "demo"
            text = f"{name}: off until the first real source is connected"
            if demo:
                text += "; core.fx_rates holds the demo's sample rates"
            # the finished jobs decide, not the lake: the demo's sample rates are ecb_fx pulls there too
            done, last = finished_ecb_pulls(self._engine())
            if done:
                pulls_stay, replace_ = ("pull stays", "replaces") if done == 1 else ("pulls stay", "replace")
                text += f"; {done} earlier {pulls_stay} in the lake (last {last})"
                text += f" and {replace_} the sample rates on overlapping days" if demo else ""
            out.append(text)
        elif covered is None:
            out.append(
                f"{name}: never pulled yet, so core.fx_rates is empty until the first pull completes "
                "(see sync_status)"
            )
        elif rates_stale(date.fromisoformat(covered[:10]), today):
            out.append(
                f"{name}: the newest rate is for {covered[:10]}, older than the last fixing day "
                f"{last_fixing_day(today).isoformat()}; see sync_status"
            )
        return out

    def _warehouse(self, generation: Generation | None) -> dict[str, Any]:
        """The published generation and the publish state (P11.32); only the classified reason, never the
        raw error text, which can name another project's lake path (U-09)."""
        state = read_publish_state(self._engine())
        return {
            "generation": None if generation is None else generation.n,
            "published_at": None if generation is None else _iso(generation.published_at),
            "last_publish_ok": not state.failing,
            "last_attempt_at": _iso(state.last_attempt_at),
            "publish_failing_since": _iso(state.failing_since),
            "reason": state.reason,
        }

    def _publish_warnings(self, generation: Generation | None) -> list[str]:
        state = read_publish_state(self._engine())
        if not state.failing:
            return []
        if generation is None:
            visible = "no generation is published yet, so pulled data is not visible yet"
        else:
            visible = (
                f"data pulled after generation {generation.n} ({_iso(generation.published_at)}) is not "
                "visible yet"
            )
        return [f"warehouse publish failing since {_iso(state.failing_since)} ({state.reason}); {visible}"]

    @staticmethod
    def _apps(snapshot: ProjectSnapshot, project_id: str) -> list[dict[str, str]]:
        return [
            {"source": b.source, "selector_type": b.selector_type, "app": b.selector_value}
            for b in snapshot.bindings
            if b.project_id == project_id and b.selector_type in APP_SELECTORS
        ]

    def _state_provenance(self, generation: Generation | None) -> str:
        at = _iso(self._clock())
        text = f"provenance: MIA project model and sync state (state.sqlite), read {at}"
        if generation is not None:
            text += f"; warehouse generation {generation.n} published {_iso(generation.published_at)}"
        return text

    @staticmethod
    def _generation_provenance(meta: GenerationMeta) -> str:
        return (
            f"provenance: catalog of warehouse generation {meta.n} published {_iso(meta.published_at)} "
            "(meta.datasets, meta.columns, meta.pulls)"
        )


_ENABLED: Final = StreamSetting()


def _when(value: object) -> datetime | None:
    """A ``state.sqlite`` scheduler time (``mia.scheduler.model.to_text``), or ``None``."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _state_defaults() -> dict[str, Any]:
    return {
        **blank_health(),
        "last_job_finished_at": None,
        "last_published_at": None,
        "pending_publish": False,
        "visible_to_queries": False,
        "will_not_sync": None,
        "typical_seconds": None,
        "connection_status": None,
    }


def _empty_stream(source: str, stream: str) -> dict[str, Any]:
    return {
        "source": source,
        "stream": stream,
        "pulls": 0,
        "last_pull": None,
        "last_complete_pull": None,
        "last_status": None,
        "covered_through": None,
        "requested_through": None,
        "truncated_pulls": 0,
    }


def _status_order(key: StatusKey) -> tuple[str, str, str, str]:
    """Rows by connection (pulls no connection claims last), then connector and stream."""
    cid, source, stream = key
    return ("1" if cid is None else "0", cid or "", source, stream)


def _count(values: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items()))


def _cell(value: object) -> object:
    if value is None or isinstance(value, bool | int | float):
        return value
    text = str(value)
    return text if len(text) <= 200 else text[:200] + "..."


def _first(columns: Sequence[str], names: Sequence[str], *, required: bool = True) -> str:
    for name in names:
        if name in columns:
            return name
    if required:
        raise ReadError(f"the entity history has no {names[0]} column in this version")
    return ""


@dataclass(frozen=True)
class LakeAnswer:
    """The lake pull a page was built from before any published generation holds it (P15.18)."""

    pull_id: str
    pulled_at: datetime
    relation: str
    """The raw relation the pull belongs to, e.g. ``raw.ga4__agent_reports``."""

    def line(self) -> str:
        pulled = self.pulled_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return (
            f"this answer: lake pull {self.pull_id} ({self.relation}), pulled {pulled}, not yet in a "
            "published warehouse generation"
        )


def _exposed(
    relation: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[object]],
    exposure: Exposure,
    policy: Policy,
) -> tuple[tuple[str, ...], list[tuple[object, ...]]]:
    """``columns`` and ``rows`` under the relation's ``mcp_exposure`` (S-10), as the compiler projects it:
    ``hide`` columns left out, ``hash`` columns as ``sha256(key || CAST(value AS VARCHAR))``."""
    marks = [exposure.of(relation, c) for c in columns]
    if any(m == HASH for m in marks) and not policy.hash_key:
        raise ReadError(f"{relation} has hashed columns and no hash key is set")
    keep = [i for i, m in enumerate(marks) if m != HIDE]
    if columns and not keep:
        raise ReadError(f"every column of {relation} is hidden (S-10)")

    def cell(value: object, mark: str) -> object:
        if mark != HASH or value is None:
            return value
        text = value.isoformat() if isinstance(value, date) else str(value)
        return hashlib.sha256((policy.hash_key + text).encode("utf-8")).hexdigest()

    return (
        tuple(columns[i] for i in keep),
        [tuple(cell(r[i], marks[i]) for i in keep) for r in rows],
    )


def _entity_column(columns: Sequence[str]) -> str:
    return _first(columns, ("entity_id", "object_id", "campaign_id"))


def _aliases(meta: GenerationMeta, name: str) -> list[str]:
    """The column aliases the catalog declares for ``name`` (P15.17), also of a table the generation did not
    build, without those of ``hide`` columns (S-10): ``catalog_list`` search finds a table by them."""
    return [
        alias
        for c in meta.catalog_columns.get(name, ())
        if meta.relations.exposure.of(name, str(c["column_name"])) != HIDE
        for alias in c.get("aliases") or ()
    ]


def _catalog_columns(meta: GenerationMeta, name: str) -> list[str]:
    """The columns of ``name`` in ``catalog_describe``'s order (documented first, then the built ones the
    catalog does not document), without ``hide`` columns (S-10)."""
    documented = [str(c["column_name"]) for c in meta.catalog_columns.get(name, ())]
    built = [c for c, _ in meta.columns.get(name, ())]
    ordered = [*documented, *(c for c in built if c not in documented)]
    return [c for c in ordered if meta.relations.exposure.of(name, c) != HIDE]


_CONTROL: Final = re.compile(
    r"[\x00-\x1f\x7f\u0085\u2028\u2029\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"
)


def _flat(text: object) -> str:
    """One line of catalog text: no line breaks or control and format characters."""
    return _CONTROL.sub(" ", str(text)).strip()


def _catalog_line(t: Mapping[str, Any]) -> str:
    """``table | grain | columns`` (P14.21); a table the generation lacks says why instead of columns."""
    if not t["in_generation"]:
        return f"{t['table']} | {_flat(t['grain'] or '-')} | not built: {_flat(t['not_built_reason'] or '')}"
    return f"{t['table']} | {_flat(t['grain'] or '-')} | {', '.join(_flat(c) for c in t['columns'])}"


def _query_error(exc: QueryError) -> str:
    return f"query failed: {exc.kind}: {exc.message}"


def bind_params(sql: str, params: Sequence[object] | Mapping[str, object] | None) -> str:
    """Replace ``$1``/``$name`` placeholders with literals built by the parser (never string formatting).

    The statement keyword (``EXPLAIN [ANALYZE]``, ``DESCRIBE``, ``SUMMARIZE``) is kept in front of the
    re-rendered query, so a bound statement returns the same kind of result as an unbound one."""
    if not isinstance(sql, str) or not sql.strip():
        raise ReadError("sql is required")
    try:
        checked = precheck(sql)
    except SandboxRejected as exc:
        raise ReadError(f"query rejected: {exc}") from exc
    tree = checked.tree.copy()
    holders = list(tree.find_all(exp.Placeholder))
    if not holders:
        if params:
            raise ReadError("params given but the query has no $1 or $name placeholder")
        return sql
    if params is None:
        raise ReadError("the query has placeholders; pass params")
    for holder in holders:
        key = holder.this
        if key is None:
            raise ReadError("use $1 or $name placeholders, not ?")
        if isinstance(params, Mapping):
            if str(key) not in params:
                raise ReadError(f"no value for ${key}")
            value = params[str(key)]
        else:
            if not str(key).isdigit() or not 1 <= int(str(key)) <= len(params):
                raise ReadError(f"no value for ${key}")
            value = params[int(str(key)) - 1]
        holder.replace(_literal(value))
    body = tree.sql(dialect=DIALECT)
    return f"{checked.head} {body}" if checked.head else body


def dumps(data: Mapping[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def generation_path(engine: Callable[[], Engine | None], data_dir: Path) -> Callable[[], Path | None]:
    """The path of the generation the ``state.sqlite`` pointer names (for the worker supervisor)."""

    def current() -> Path | None:
        e = engine()
        if e is None:
            return None
        generation = GenerationStore(e).current()
        return None if generation is None else generation.path(data_dir)

    return current
