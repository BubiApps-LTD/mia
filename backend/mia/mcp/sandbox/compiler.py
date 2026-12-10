# SPDX-License-Identifier: AGPL-3.0-only

"""The permission-aware SQL compiler of the query sandbox (U-09, ADR-0021, docs/mcp/sandbox.md).

A filtered view alone is not a security boundary, so every agent query is compiled before it runs:

1. ``precheck`` (P3.04) lets through one read statement without file, extension, system or dynamic-SQL
   access.
2. The scope is resolved from the token: a project the token may read, or the portfolio, which only a
   token for all projects may ask for (``resolve_scope``).
3. Every relation is resolved against the relations of the published generation (``Relations``). Only
   logical ``<schema>.<table>`` names and CTEs **visible at the reference** are accepted; catalog-qualified
   names, system views (``information_schema``, ``duckdb_*``) and a CTE name used outside its scope (which
   DuckDB would resolve to a system view) are refused.
4. Every function is resolved against ``ALLOWED_FUNCTIONS`` by the name DuckDB will run; everything else,
   including dynamic SQL (``query``, ``query_table``) and persisted macros, is refused.
5. In project scope each logical relation is rewritten into a filtered physical one,
   ``(SELECT * FROM <schema>.<table> WHERE <filter>) AS <name>``, by the relation's ``Rule``:

   - ``project_column``: tables with ``project_id`` (``core``/``hist``/``link``) keep that project's rows;
     unassigned rows (``project_id`` NULL) appear only in the portfolio;
   - ``connections``: ``core.connections`` keeps the connections bound to the project;
   - ``campaign``: mixed raw pulls with a campaign column are filtered **row by row** through
     ``link.campaign_app`` (an account-level pull of one ad account holds many projects' campaigns);
   - ``store_app``: raw store pulls with a ``store_item_ref`` column (the app key every App Store Connect and
     Google Play raw view declares, P14.02) are filtered **row by row** through ``link.store_item_app`` (an
     account-level store pull holds every app of the developer account); a row without a mapped key stays
     portfolio-only;
   - ``pull``: pull metadata (``meta.pulls``, ``raw.published_pulls``, ``meta.retention_log``; P14.03): a pull
     that read one store app (``store_app_ref``) is kept where that app is bound to the project; any other
     pull where its lake account (or the account it is a part of) is one of the project's own
     (``LakeAccounts``, the ``OwnAccounts`` rule of ``sync_status``; without them, the accounts it binds);
   - ``account``: rows without a campaign column are kept only for accounts bound to this project alone,
     through a connection no other project uses (otherwise the rows cannot be split by project), compared by
     the root of the account family (a GA4 part account ``<property>:<report_def_id>``, P14.03); a store
     account whose ``link.store_app`` apps are confirmed for this project and for no other one counts as
     bound (P14.02);
   - ``global``: catalog documentation and public reference data with no project data
     (``meta.datasets``, ``meta.columns``, ``core.fx_rates``, ``meta.ga4_report_defs``);
   - ``portfolio_only``: a relation that cannot be filtered is not visible in project scope.

   ``DESCRIBE``/``SUMMARIZE`` of a table become ``DESCRIBE``/``SUMMARIZE SELECT * FROM <filtered>`` so
   statistics never cover another project's rows. In portfolio scope nothing is filtered.
6. The exposure policy (P3.09, S-10, ``mia.mcp.sandbox.exposure``) applies in every scope: a relation outside
   the token's table allowlist, or a user-level relation for a token with user-level tables disabled, is
   refused; a relation with ``hash`` or ``hide`` columns becomes ``(SELECT <columns> FROM ...) AS <name>``
   where a ``hash`` column is ``sha256(<installation key> || CAST(<column> AS VARCHAR)) AS <column>`` (NULL
   stays NULL) and a ``hide`` column is left out. ``EXPLAIN`` of a query that hashes is refused so the
   plan never shows the key.
7. ``as_of`` (P7.06, ADR-0026): every ``core.<table>`` is read from ``core_as_of.<table>(TIMESTAMPTZ
   '<as_of>')``, the generation's table macro over the ``hist`` versions whose validity interval contains
   that instant (``mia.warehouse.asof``), inside the same filtered and projected subquery as above. A
   ``core`` table without versions is refused (its past cannot be told); ``raw``, ``hist``, ``link`` and
   ``meta`` relations are read as they are. The agent never names the macros (the pre-check rejects the
   schema); no session state is used.

The result is the regenerated text of the rewritten tree (``Compiled.sql``); the worker never sees the
agent's own text. ``Compiled.relations`` lists the logical relations the query touches (provenance, P3.06).
``Compiled.referenced`` names the columns the query references per relation, ``Compiled.aggregates`` the
``sum``/``avg`` applied to a relation's column and ``Compiled.outer_limit`` the literal LIMIT of the outermost
query (P14.22): the read tools quote only the caveats of referenced columns, quote the catalog's additivity
of a summed column and note when the statement's own LIMIT was reached. They are read from the agent's tree
before the rewrite and only steer documentation; they never widen or narrow access.

A name the generation does not hold is refused with an actionable text (P14.07): a relation the catalog
documents but the build left out names its ``not_built_reason`` and the generation; any other name says it
does not exist and offers up to three close names of the same schema the token may read. The pre-check
answers a system schema (``information_schema``, ``pg_catalog``, ``main``, ``system``, ``temp``) by pointing
to ``meta.datasets``/``meta.columns`` and the catalog tools. Access is never widened.
"""

import difflib
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Final

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope as SqlScope
from sqlglot.optimizer.scope import traverse_scope

from mia.lake.accounts import PART_SEPARATOR
from mia.mcp.sandbox.exposure import HASH, HIDE, SHOW, Exposure, Policy
from mia.mcp.sandbox.precheck import AS_OF_SCHEMA, DIALECT, SCHEMAS, Checked, SandboxRejected, precheck

PROJECT_COLUMN: Final = "project_id"
STORE_ITEM_COLUMN: Final = "store_item_ref"
"""The app key column every store raw view declares (``mia.warehouse.raw``, P14.02)."""
STORE_ITEM_LINK: Final = "link.store_item_app"
STORE_APP_LINK: Final = "link.store_app"
PULL_APP_COLUMN: Final = "store_app_ref"
"""The app a per-app pull read (``mia.lake.manifest.PullRecord.store_app_ref``, P14.03)."""
PULL_RELATIONS: Final = frozenset({"meta.pulls", "raw.published_pulls", "meta.retention_log"})
"""Pull metadata: filtered by the project's own lake accounts and, per pull, by the app it read (P14.03)."""
GLOBAL_RELATIONS: Final = frozenset(
    {"meta.datasets", "meta.columns", "core.fx_rates", "meta.ga4_report_defs"}
)
"""Catalog documentation and public reference data (ECB rates): the same for every project, free of project
data. ``meta.ga4_report_defs`` holds only MIA's shipped default GA4 report definitions (``origin`` =
``default``, ``mia.warehouse.reportdefs``); agent-defined reports stay per project in ``state.sqlite``. If
they are ever published there, they must carry ``project_id`` and the rule moves to ``project_column``
(P14.07)."""

_IDENT: Final = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\Z")
_HEAD: Final = re.compile(r"\A\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")

# Table clauses that a filtered subquery can carry; any other clause on a relation is refused.
_TABLE_KEEP: Final = frozenset({"this", "db", "catalog", "alias"})
_TABLE_MOVE: Final = ("sample", "pivots")

_ALLOWED_NAMES: Final = """
    abs acos acosh asin asinh atan atan2 atanh cbrt ceil ceiling cos cosh cot degrees even exp factorial
    floor gamma gcd isfinite isinf isnan lcm lgamma ln log log10 log2 mod nextafter pi pow power radians
    round round_even roundbankers sign signbit sin sinh sqrt tan tanh trunc xor bit_count
    add subtract multiply divide fdiv fmod
    ascii bar bit_length char_length character_length chr concat concat_ws contains ends_with format
    formatreadabledecimalsize formatreadablesize format_bytes hamming ilike_escape initcap instr jaccard
    jaro_similarity jaro_winkler_similarity damerau_levenshtein left length length_grapheme levenshtein
    like_escape lcase lower lpad ltrim md5 md5_number mismatches nfc_normalize not_ilike_escape
    not_like_escape octet_length ord parse_dirname parse_dirpath parse_filename parse_path position
    prefix printf regexp_escape regexp_extract regexp_extract_all regexp_full_match regexp_matches
    regexp_replace regexp_split_to_array regexp_split_to_table repeat replace reverse right rpad rtrim
    sha1 sha256 split split_part starts_with str_split str_split_regex string_split string_split_regex
    string_to_array strip_accents strlen strpos strptime strftime substr substring substring_grapheme
    suffix to_base to_base64 from_base64 translate trim ucase unicode upper url_decode url_encode
    hash base64 encode decode hex unhex bin to_binary from_binary from_hex to_hex editdist3 like ilike
    not_like not_ilike similar_to regexp_like
    age century current_date current_localtime current_localtimestamp current_time current_timestamp
    date_add date_diff date_part date_sub date_trunc datediff datepart datesub datetrunc day dayname
    dayofmonth dayofweek dayofyear decade epoch epoch_ms epoch_ns epoch_us era extract get_current_time
    get_current_timestamp hour isodow isoyear julian last_day make_date make_time make_timestamp
    make_timestamptz microsecond millennium millisecond minute month monthname nanosecond now quarter
    second time_bucket timezone timezone_hour timezone_minute to_centuries to_days to_decades to_hours
    to_microseconds to_milliseconds to_millennia to_minutes to_months to_quarters to_seconds to_timestamp
    to_weeks to_years today transaction_timestamp try_strptime week weekday weekofyear year yearweek
    to_date to_char str_to_date time_to_str str_to_time ts_or_ds_to_date
    cast try_cast typeof coalesce nullif ifnull nvl greatest least if iff ifnull
    alias constant_or_null error
    array_agg any_value approx_count_distinct approx_quantile arbitrary arg_max arg_max_null arg_min
    arg_min_null argmax argmin avg bit_and bit_or bit_xor bitstring_agg bool_and bool_or count count_if
    count_star countif entropy favg first fsum geomean geometric_mean group_concat histogram
    histogram_exact kahan_sum kurtosis kurtosis_pop last list listagg mad max max_by mean median min
    min_by mode product quantile quantile_cont quantile_disc reservoir_quantile sem skewness stddev
    stddev_pop stddev_samp string_agg sum sum_no_overflow sumkahan var_pop var_samp variance corr
    covar_pop covar_samp regr_avgx regr_avgy regr_count regr_intercept regr_r2 regr_slope regr_sxx
    regr_sxy regr_syy weighted_avg wavg approx_top_k
    row_number rank dense_rank percent_rank cume_dist ntile lag lead first_value last_value nth_value
    fill
    array_append array_concat array_contains array_distinct array_extract array_filter array_has
    array_has_all array_has_any array_length array_position array_prepend array_reduce array_reverse
    array_slice array_sort array_reverse_sort array_to_string array_transform array_unique array_value
    array_zip array_cat array_apply array_aggregate array_aggr array_cosine_similarity array_distance
    array_inner_product array_cross_product array_dot_product array_negative_inner_product array_select
    array_where array_indexof array_pop_back array_pop_front array_grade_up array_resize array_size
    flatten generate_subscripts len list_aggr list_aggregate list_any_value list_append list_apply
    list_approx_count_distinct list_avg list_bit_and list_bit_or list_bit_xor list_bool_and list_bool_or
    list_cat list_concat list_contains list_count list_distinct list_element list_entropy list_extract
    list_filter list_first list_grade_up list_has list_has_all list_has_any list_histogram list_indexof
    list_kurtosis list_last list_mad list_max list_median list_min list_mode list_pack list_position
    list_prepend list_product list_reduce list_resize list_reverse list_reverse_sort list_select
    list_sem list_skewness list_slice list_sort list_stddev_pop list_stddev_samp list_string_agg
    list_sum list_transform list_unique list_value list_var_pop list_var_samp list_where list_zip
    list_cosine_similarity list_distance list_inner_product list_dot_product list_negative_inner_product
    list_has_any list_intersect array_intersect range generate_series unnest
    cardinality element_at map map_concat map_contains map_entries map_extract map_from_entries
    map_keys map_values struct_extract struct_insert struct_pack row struct_concat
    json json_array json_array_length json_contains json_exists json_extract json_extract_path
    json_extract_path_text json_extract_string json_group_array json_group_object json_group_structure
    json_keys json_merge_patch json_object json_pretty json_quote json_structure json_transform
    json_transform_strict json_type json_valid json_value to_json array_to_json row_to_json
    from_json from_json_strict
    union_extract union_tag union_value
    uuid gen_random_uuid exists
"""
ALLOWED_FUNCTIONS: Final = frozenset(_ALLOWED_NAMES.split())
"""Functions an agent query may call, by the name DuckDB runs (lower case). Everything else is refused."""


class Filter(StrEnum):
    PROJECT_COLUMN = "project_column"
    CONNECTIONS = "connections"
    CAMPAIGN = "campaign"
    STORE_APP = "store_app"
    PULL = "pull"
    ACCOUNT = "account"
    GLOBAL = "global"
    PORTFOLIO_ONLY = "portfolio_only"


@dataclass(frozen=True)
class Rule:
    """How a logical relation is filtered in project scope."""

    filter: Filter
    source_column: str | None = None  # CAMPAIGN/STORE_APP/ACCOUNT: the column holding the connector id


def rule_for(relation: str, columns: Iterable[str]) -> Rule:
    """The project-scope rule of ``relation`` (``<schema>.<table>``) with the given column names."""
    name = relation.lower()
    cols = {c.lower() for c in columns}
    if PROJECT_COLUMN in cols:
        return Rule(Filter.PROJECT_COLUMN)
    if name == "core.connections":
        return Rule(Filter.CONNECTIONS)
    if name in GLOBAL_RELATIONS:
        return Rule(Filter.GLOBAL)
    source = next((c for c in ("source", "platform") if c in cols), None)
    if name in PULL_RELATIONS and source is not None and "account_id" in cols:
        return Rule(Filter.PULL, source)
    if source is not None and "campaign_id" in cols:
        return Rule(Filter.CAMPAIGN, source)
    if source is not None and STORE_ITEM_COLUMN in cols:
        return Rule(Filter.STORE_APP, source)
    if source is not None and "account_id" in cols:
        return Rule(Filter.ACCOUNT, source)
    return Rule(Filter.PORTFOLIO_ONLY)


@dataclass(frozen=True)
class Relations:
    """The logical relations of a published generation: project-scope rules, columns and exposure."""

    rules: Mapping[str, Rule]
    columns: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # relation -> columns in order
    exposure: Exposure = field(default_factory=Exposure)
    as_of: frozenset[str] = frozenset()
    """``core.<table>`` relations the generation has a ``core_as_of.<table>`` macro for."""
    unbuilt: Mapping[str, str] = field(default_factory=dict)
    """Relations the catalog documents but the generation does not hold, with the reason (P14.07)."""
    generation: int | None = None
    """The generation's number, named in the refusal of an unbuilt relation."""
    aliases: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    """relation -> {alias: column}: the other names the catalog declares for a column (P15.17)."""

    @classmethod
    def from_columns(
        cls,
        tables: Mapping[str, Iterable[str]],
        exposure: Exposure | None = None,
        as_of: Iterable[str] = (),
        *,
        unbuilt: Mapping[str, str] | None = None,
        generation: int | None = None,
        aliases: Mapping[str, Mapping[str, str]] | None = None,
    ) -> "Relations":
        """Build the rules from ``{"<schema>.<table>": [column, ...]}`` of the generation; ``as_of`` names the
        ``core`` tables (bare table names) that have an ``as_of`` macro. ``unbuilt`` maps the documented
        relations the generation lacks (``meta.datasets.not_built_reason``) to why. ``aliases`` maps a
        relation to ``{alias: column}`` from ``meta.columns.aliases`` (P15.17); an alias of a column the
        relation lacks, or one that is itself a column, is left out."""
        rules: dict[str, Rule] = {}
        ordered: dict[str, tuple[str, ...]] = {}
        for relation, columns in tables.items():
            name = relation.lower()
            schema, _, table = name.partition(".")
            if schema not in SCHEMAS or not _IDENT.match(table):
                raise ValueError(f"not a generation relation: {relation}")
            ordered[name] = tuple(columns)
            rules[name] = rule_for(name, ordered[name])
        macros: set[str] = set()
        for table in as_of:
            name = f"core.{table.lower()}"
            if not _IDENT.match(table) or name not in rules:
                raise ValueError(f"an as_of macro without its core table: {table}")
            macros.add(name)
        missing = {k.lower(): v for k, v in (unbuilt or {}).items() if k.lower() not in rules}
        named: dict[str, dict[str, str]] = {}
        for relation, pairs in (aliases or {}).items():
            cols = {c.lower() for c in ordered.get(relation.lower(), ())}
            for alias, column in pairs.items():
                if column.lower() in cols and alias.lower() not in cols:
                    named.setdefault(relation.lower(), {})[alias.lower()] = column.lower()
        return cls(rules, ordered, exposure or Exposure(), frozenset(macros), missing, generation, named)

    def get(self, relation: str) -> Rule | None:
        return self.rules.get(relation.lower())


@dataclass(frozen=True)
class Scope:
    """Exactly one of: a project (``project``) or the portfolio (``portfolio``)."""

    project: str | None
    portfolio: bool = False

    def __post_init__(self) -> None:
        if self.portfolio == (self.project is not None):
            raise ValueError("a scope is either one project or the portfolio")
        if self.project is not None and (not isinstance(self.project, str) or not self.project):
            raise ValueError("the project id must be a non-empty string")


class ScopeDenied(SandboxRejected):
    """The token may not read the requested scope."""

    def __init__(self, message: str) -> None:
        super().__init__("scope", message)


def resolve_scope(
    token_projects: Collection[str] | None, *, project: str | None = None, portfolio: bool = False
) -> Scope:
    """The scope a token asks for; ``token_projects=None`` is a token for all projects and the portfolio."""
    if portfolio:
        if project is not None:
            raise ScopeDenied("ask for one project or for the portfolio, not both")
        if token_projects is not None:
            raise ScopeDenied("the portfolio scope needs a token for all projects")
        return Scope(None, portfolio=True)
    if not project:
        raise ScopeDenied("a project is required (use project_resolve), or scope portfolio")
    if token_projects is not None and project not in token_projects:
        raise ScopeDenied("this token may not read that project")
    return Scope(project)


@dataclass(frozen=True)
class Compiled:
    """A checked query compiled for one scope."""

    kind: str
    sql: str  # the text the worker runs
    scope: Scope
    relations: tuple[str, ...]  # logical relations touched, sorted
    hashed: bool = False  # a hash projection is in ``sql`` (the text holds the installation key)
    as_of: datetime | None = None  # the instant ``core`` was read at (UTC)
    aliases: tuple[tuple[str, str], ...] = ()
    """(alias of a rewritten subquery, logical relation): a DuckDB binder error names the alias as a 'Values
    list', which ``binder_message`` maps back to the relation (P14.21)."""
    referenced: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """(relation, the columns the query references, sorted), one entry per touched relation (P14.22). A
    reference whose relation is not certain counts for every touched relation that has the column; ``*`` in
    a select list references every column of its relations; ``count(*)`` references none."""
    aggregates: tuple[tuple[str, str, str], ...] = ()
    """(``sum`` or ``avg``, relation, column) per column summed or averaged, also as a window (P14.22)."""
    outer_limit: int | None = None
    """The literal LIMIT of the statement's outermost query; None without one (P14.22)."""

    def columns_of(self) -> dict[str, frozenset[str]]:
        """``referenced`` as a mapping, every touched relation included."""
        out = {r: frozenset[str]() for r in self.relations}
        out.update({r: frozenset(cols) for r, cols in self.referenced})
        return out

    def binder_message(self, message: str) -> str:
        """``message`` with each ``Values list "<alias>"`` of a rewritten relation named by its relation."""
        names = dict(self.aliases)

        def name(match: re.Match[str]) -> str:
            relation = names.get(match.group(1).lower())
            return f"{relation} (as {match.group(1)})" if relation else match.group(0)

        return _VALUES_LIST.sub(name, message)


_VALUES_LIST: Final = re.compile(r'Values list "([^"]+)"')


_AS_OF_FORMAT: Final = "as_of must be an ISO 8601 date or date-time, e.g. 2026-01-15T00:00Z"


def parse_as_of(value: object) -> datetime:
    """The ``as_of`` instant: an ISO 8601 date or date-time; without an offset it is UTC (V-03).

    A date is its start in UTC. The literal the compiler writes is built from the parsed value, never from
    the agent's text.
    """
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime(value.year, value.month, value.day, tzinfo=UTC)
    elif isinstance(value, str) and 0 < len(value.strip()) <= 64:
        text = value.strip()
        try:
            moment = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
        except ValueError as exc:
            raise SandboxRejected("as_of", _AS_OF_FORMAT) from exc
    else:
        raise SandboxRejected("as_of", _AS_OF_FORMAT)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    try:
        return moment.astimezone(UTC)
    except OverflowError as exc:  # e.g. 9999-12-31T23:59:59-05:00 is past datetime.max in UTC
        raise SandboxRejected("as_of", _AS_OF_FORMAT) from exc


@dataclass(frozen=True)
class LakeAccounts:
    """The lake accounts of a project's own connections (``mia.mcp.reader.OwnAccounts``, P14.03)."""

    accounts: frozenset[tuple[str, str]]
    whole_sources: frozenset[str] = frozenset()


def compile_query(
    sql: str,
    scope: Scope,
    relations: Relations,
    policy: Policy | None = None,
    as_of: datetime | None = None,
    *,
    lake_accounts: LakeAccounts | None = None,
) -> Compiled:
    """Pre-check ``sql``, resolve its relations and functions, and rewrite it for ``scope`` and ``policy``.

    ``policy=None`` is a token with every table and no hash key: a relation with a ``hash`` column then
    cannot be read. ``as_of`` (from ``parse_as_of``) reads every ``core`` table as it was at that instant.
    """
    instant = None if as_of is None else parse_as_of(as_of)
    checked = precheck(sql)
    tree = checked.tree.copy()
    head = _head(checked)
    if isinstance(tree, exp.Table):  # DESCRIBE/SUMMARIZE <table>: statistics of the filtered rows only
        tree = exp.select("*").from_(tree)
    _check_functions(tree)
    _check_columns(tree, relations)
    referenced, aggregates = _usage(tree, relations)
    outer_limit = _outer_limit(tree) if checked.kind in {"SELECT", "WITH"} else None
    touched, hashed, aliases = _rewrite_relations(
        tree, scope, relations, policy or Policy(), instant, lake_accounts
    )
    if hashed and checked.kind == "EXPLAIN":
        raise SandboxRejected("exposure", "EXPLAIN is not available for queries over hashed columns (S-10)")
    body = tree.sql(dialect=DIALECT, comments=False)
    sql_text = f"{head} {body}" if head else body
    return Compiled(
        checked.kind,
        sql_text,
        scope,
        tuple(sorted(touched)),
        hashed,
        instant,
        tuple(sorted(aliases.items())),
        tuple((r, tuple(sorted(cols))) for r, cols in sorted(referenced.items()) if r in touched),
        tuple(sorted(a for a in aggregates if a[1] in touched)),
        outer_limit,
    )


# --- statement head --------------------------------------------------------------------------------------


def _head(checked: Checked) -> str:
    if checked.kind in {"SELECT", "WITH"}:
        return ""
    body = checked.tree.sql(dialect=DIALECT, comments=False)
    return checked.sql.removesuffix(body).strip()


# --- functions -------------------------------------------------------------------------------------------


def _function_name(node: exp.Func) -> str | None:
    """The name DuckDB runs for ``node``; ``None`` when it renders as an operator or literal form."""
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    match = _HEAD.match(node.sql(dialect=DIALECT, comments=False))
    return match.group(1).lower() if match else None


def _check_functions(tree: exp.Expr) -> None:
    for node in tree.walk():
        if isinstance(node, exp.Func):
            name = _function_name(node)
            if name is not None and name not in ALLOWED_FUNCTIONS:
                raise SandboxRejected("function", f"function {name} is not allowed")


# --- columns ---------------------------------------------------------------------------------------------

_PSEUDO_COLUMNS: Final = frozenset({"rowid"})


def _visible_columns(relation: str, relations: Relations) -> list[str]:
    """The columns of ``relation`` an agent can see (``hide`` columns are left out, S-10)."""
    return [c for c in relations.columns.get(relation, ()) if relations.exposure.of(relation, c) != HIDE]


def unknown_column(relation: str, column: str, relations: Relations) -> SandboxRejected:
    """The refusal of a column ``relation`` does not have, in MIA's words (P14.21): the table's columns, the
    closest names and where their meanings are. A name the catalog declares as an alias of a visible column
    puts that column first with ``did you mean`` (P15.17); the spelling neighbours follow."""
    visible = _visible_columns(relation, relations)
    wanted = column.lower()
    meant = relations.aliases.get(relation, {}).get(wanted)
    closest = [c for c in visible if c.lower() == meant]
    closest += [
        c
        for c in visible
        if len(c) >= 3 and (c.lower() in wanted or wanted in c.lower()) and c not in closest
    ]
    for c in difflib.get_close_matches(column, visible, n=CLOSEST, cutoff=0.5):
        if c not in closest:
            closest.append(c)
    hint = f"; closest: {', '.join(closest[:CLOSEST])}" if closest else ""
    if closest and closest[0].lower() == meant:
        hint += f"; did you mean {closest[0]}"
    return SandboxRejected(
        "column",
        f"{relation} has no column {column}; columns: {', '.join(visible)}{hint}; "
        f"see catalog_describe {relation}",
    )


def _logical(source: object, relations: Relations) -> str | None:
    """The logical relation a scope source is, when it is a ``<schema>.<table>`` of the generation."""
    if not isinstance(source, exp.Table) or isinstance(source.this, exp.Func):
        return None
    db = source.args.get("db")
    alias = source.args.get("alias")
    renamed = isinstance(alias, exp.TableAlias) and bool(alias.columns)  # AS p(a, b) renames the columns
    if db is None or source.args.get("catalog") is not None or source.args.get("pivots") or renamed:
        return None
    relation = f"{str(db.name).lower()}.{str(source.name).lower()}"
    return relation if relation in relations.columns else None


def _lambda_parameter(column: exp.Column) -> bool:
    node = column.find_ancestor(exp.Lambda)
    while node is not None:
        if column.name.lower() in {str(p.name).lower() for p in node.expressions}:
            return True
        node = node.find_ancestor(exp.Lambda)
    return False


def _source_names(source: object, relations: Relations) -> set[str] | None:
    """The column names a scope source offers to correlated references; None when they are not known.

    A logical relation offers only its visible columns: a hidden one (S-10) is no name an inner scope can
    bind to, so a reference to it is refused like any unknown name (P14 review r2). A derived table's ``*``
    (or ``t.*``) is its sources' names (review r2)."""
    relation = _logical(source, relations)
    if relation is not None:
        return {c.lower() for c in _visible_columns(relation, relations)}
    if isinstance(source, SqlScope) and isinstance(source.expression, exp.Select):
        return _select_names(source, relations)
    if isinstance(source, SqlScope) and isinstance(source.expression, exp.Query):
        names = {str(n).lower() for n in source.expression.named_selects}
        return None if "*" in names or not names else names
    return None


def _select_names(scope: SqlScope, relations: Relations) -> set[str] | None:
    """The output names of a derived SELECT, its ``*`` and ``t.*`` expanded from its sources; None when one
    of them is not known. A superset (``* EXCLUDE``, ``USING``) only leaves more names to DuckDB."""
    select = scope.expression
    if not isinstance(select, exp.Select):
        return None
    names: set[str] = set()
    for projection in select.selects:
        star = isinstance(projection, exp.Star) or (
            isinstance(projection, exp.Column) and isinstance(projection.this, exp.Star)
        )
        if not star:
            name = str(projection.alias_or_name).lower()
            if not name:
                return None
            names.add(name)
            continue
        table = projection.table.lower() if isinstance(projection, exp.Column) else ""
        if table and table not in scope.sources:
            return None
        for source in [scope.sources[table]] if table else list(scope.sources.values()):
            offered = _source_names(source, relations)
            if offered is None:
                return None
            names |= offered
    return names or None


def _outer_names(scope: SqlScope, relations: Relations) -> set[str] | None:
    """The names an unqualified column of ``scope`` can bind to in an enclosing scope (P14 review r1): the
    sources of every enclosing scope (a derived table also sees its sibling FROM sources, an implicit
    LATERAL), except that a CTE does not see the FROM of the query its WITH belongs to. None when some of
    those names are not known."""
    out: set[str] = set()
    child, parent = scope, scope.parent
    while parent is not None:
        if not child.is_cte:
            for source in parent.sources.values():
                if source is child:
                    continue
                names = _source_names(source, relations)
                if names is None:
                    return None
                out |= names
        child, parent = parent, parent.parent
    return out


def _owner(column: exp.Column, scope: SqlScope, relations: Relations) -> str | None:
    """The logical relation ``column`` must belong to in ``scope``; ``None`` when that is not certain (a CTE,
    subquery or unnest output, a select alias, a struct field, a possibly correlated outer column: a name an
    enclosing scope has, P14 review r1)."""
    if column.find_ancestor(exp.Select) is not scope.expression or _lambda_parameter(column):
        return None
    db = column.args.get("db")
    if db is not None:  # <schema>.<table>.<column> of an unaliased relation; else a struct field
        if column.args.get("catalog") is not None:
            return None
        relation = f"{str(db.name).lower()}.{column.table.lower()}"
        source = scope.sources.get(column.table.lower())
        return relation if _logical(source, relations) == relation else None
    if column.table:
        return _logical(scope.sources.get(column.table.lower()), relations)
    if scope.is_subquery or len(scope.sources) != 1:
        return None
    name = column.name.lower()
    select = scope.expression
    aliases = {str(s.alias).lower() for s in select.selects if isinstance(s, exp.Alias)}
    if name in aliases or name in scope.sources or name in _PSEUDO_COLUMNS:
        return None
    owner = _logical(next(iter(scope.sources.values())), relations)
    if owner is None or name in {c.lower() for c in relations.columns.get(owner, ())}:
        return owner
    outer = _outer_names(scope, relations)
    return None if outer is None or name in outer else owner


def _check_columns(tree: exp.Expr, relations: Relations) -> None:
    """Refuse a column reference that certainly belongs to one logical relation that lacks it (P14.21).

    Only references whose relation is certain are checked: qualified by a relation's alias or name, or
    unqualified in a query over one relation (not a select alias, not inside a possibly correlated
    subquery). CTE, subquery and unnest outputs are left to DuckDB."""
    try:
        scopes = traverse_scope(tree)
    except (SqlglotError, ValueError, KeyError):
        return
    for scope in scopes:
        if not isinstance(scope.expression, exp.Select):
            continue
        for column in scope.columns:
            if not isinstance(column, exp.Column) or isinstance(column.this, exp.Star):
                continue
            relation = _owner(column, scope, relations)
            if relation is None:
                continue
            known = {c.lower() for c in _visible_columns(relation, relations)}
            if column.name.lower() not in known:
                raise unknown_column(relation, column.name, relations)


# --- column usage (P14.22) --------------------------------------------------------------------------------

_SUMS: Final[Mapping[type[exp.Expr], str]] = {exp.Sum: "sum", exp.Avg: "avg"}


def _usage(tree: exp.Expr, relations: Relations) -> tuple[dict[str, set[str]], set[tuple[str, str, str]]]:
    """The columns ``tree`` references per logical relation and the (function, relation, column) of each
    column a ``sum``/``avg`` applies to. Lenient: a reference whose relation is not certain counts for every
    relation of the statement that has the column. Never raises; the result only steers documentation."""
    referenced: dict[str, set[str]] = {}
    aggregates: set[tuple[str, str, str]] = set()
    try:
        logical = {r for t in tree.find_all(exp.Table) if (r := _logical(t, relations)) is not None}
        columns = {r: {c.lower() for c in relations.columns.get(r, ())} for r in logical}
        owners: dict[int, list[str]] = {}
        for scope in traverse_scope(tree):
            if not isinstance(scope.expression, exp.Select):
                continue
            if any(_is_star(s) for s in scope.expression.selects):
                for source in scope.sources.values():
                    relation = _logical(source, relations)
                    if relation is not None:
                        referenced.setdefault(relation, set()).update(columns.get(relation, ()))
            for column in scope.columns:
                if not isinstance(column, exp.Column) or isinstance(column.this, exp.Star):
                    continue
                owner = _owner(column, scope, relations)
                name = column.name.lower()
                found = [owner] if owner is not None else [r for r in sorted(logical) if name in columns[r]]
                owners[id(column)] = found
                for relation in found:
                    referenced.setdefault(relation, set()).add(name)
        for kind, function in _SUMS.items():
            for node in tree.find_all(kind):
                for column in node.this.find_all(exp.Column) if node.this is not None else ():
                    if column.find_ancestor(exp.Predicate, kind) is not node:
                        continue  # a column inside a condition (sum(CASE WHEN x > 0 ...)) is not summed
                    for relation in owners.get(id(column), ()):
                        aggregates.add((function, relation, column.name.lower()))
    except (SqlglotError, ValueError, KeyError, AttributeError):
        return referenced, aggregates
    return referenced, aggregates


def _is_star(node: exp.Expr) -> bool:
    return isinstance(node, exp.Star) or (isinstance(node, exp.Column) and isinstance(node.this, exp.Star))


def _outer_limit(tree: exp.Expr) -> int | None:
    """The literal ``LIMIT n`` of the outermost query (a set operation's own LIMIT included)."""
    limit = tree.args.get("limit")
    value = limit.expression if isinstance(limit, exp.Limit) else None
    if isinstance(value, exp.Literal) and value.is_int:
        return int(value.this)
    return None


# --- relations -------------------------------------------------------------------------------------------


def _with_of(node: exp.Expr) -> exp.With | None:
    found = node.args.get("with_") or node.args.get("with")
    return found if isinstance(found, exp.With) else None


def _visible_ctes(table: exp.Table) -> set[str]:
    """CTE names a reference may use: those of enclosing queries, and in a CTE body only earlier CTEs."""
    visible: set[str] = set()
    child: exp.Expr = table
    came_from: exp.CTE | None = None
    parent = table.parent
    while parent is not None:
        if isinstance(parent, exp.CTE):
            came_from = parent
        clause = _with_of(parent)
        if clause is not None:
            names = [cte.alias_or_name.lower() for cte in clause.expressions]
            if child is clause and came_from is not None:
                index = next(i for i, cte in enumerate(clause.expressions) if cte is came_from)
                visible.update(names[:index])
            else:
                visible.update(names)
        child, parent = parent, parent.parent
    return visible


_P: Final = "__mia_scope_project__"
"""Placeholder column in the filter templates, replaced by the quoted project literal."""
_S: Final = "__mia_scope_source__"
"""Placeholder column for the relation's connector-id column."""
_SEP: Final = "__mia_part_separator__"
"""Placeholder column for ``mia.lake.accounts.PART_SEPARATOR``."""

_TEMPLATES: Final[Mapping[Filter, str]] = {
    Filter.PROJECT_COLUMN: "project_id = __mia_scope_project__",
    Filter.CONNECTIONS: (
        "owner_project_id = __mia_scope_project__ OR connection_id IN "
        "(SELECT connection_id FROM core.project_bindings WHERE project_id = __mia_scope_project__)"
    ),
    # mixed raw pulls: row by row through the campaign link
    Filter.CAMPAIGN: (
        "(__mia_scope_source__, campaign_id) IN (SELECT platform, campaign_id FROM link.campaign_app "
        "WHERE project_id = __mia_scope_project__)"
    ),
    # store pulls: row by row through the store item -> app -> project link (P14.02)
    Filter.STORE_APP: (
        "(__mia_scope_source__, store_item_ref) IN (SELECT source, item_ref FROM link.store_item_app "
        "WHERE project_id = __mia_scope_project__)"
    ),
    # accounts bound to this project alone, through connections no other project uses; a part account
    # '<account>:<part>' (GA4 agent_reports) follows its account (P14.03)
    Filter.ACCOUNT: (
        "(__mia_scope_source__, split_part(account_id, __mia_part_separator__, 1)) IN ("
        "SELECT source, selector_value FROM core.project_bindings "
        "WHERE selector_type <> 'campaign' AND project_id = __mia_scope_project__ "
        "EXCEPT SELECT source, selector_value FROM core.project_bindings "
        "WHERE selector_type <> 'campaign' AND (project_id IS DISTINCT FROM __mia_scope_project__ "
        "OR connection_id IN (SELECT connection_id FROM core.project_bindings "
        "WHERE project_id IS DISTINCT FROM __mia_scope_project__)))"
    ),
}
_STORE_ACCOUNT: Final = (
    # P14.02: the account filter where the generation has link.store_app. A store account counts as bound
    # through the store apps confirmed for this project, minus every account with an app confirmed for another
    # project or bound to several (conflict), so the rows still belong to this project alone.
    "(__mia_scope_source__, split_part(account_id, __mia_part_separator__, 1)) IN ("
    "SELECT source, account FROM ("
    "SELECT source, selector_value AS account FROM core.project_bindings "
    "WHERE selector_type <> 'campaign' AND project_id = __mia_scope_project__ "
    "UNION SELECT source, account_id FROM link.store_app "
    "WHERE project_id = __mia_scope_project__ AND account_id IS NOT NULL) AS bound "
    "EXCEPT SELECT source, selector_value FROM core.project_bindings "
    "WHERE selector_type <> 'campaign' AND (project_id IS DISTINCT FROM __mia_scope_project__ "
    "OR connection_id IN (SELECT connection_id FROM core.project_bindings "
    "WHERE project_id IS DISTINCT FROM __mia_scope_project__)) "
    "EXCEPT SELECT source, account_id FROM link.store_app WHERE account_id IS NOT NULL "
    "AND (status = 'conflict' OR project_id <> __mia_scope_project__))"
)
_PARSED: Final[Mapping[Filter, exp.Expr]] = {
    kind: sqlglot.parse_one(text, read=DIALECT) for kind, text in _TEMPLATES.items()
}
_PARSED_STORE_ACCOUNT: Final[exp.Expr] = sqlglot.parse_one(_STORE_ACCOUNT, read=DIALECT)
_ROOT: Final = "(__mia_scope_source__, split_part(account_id, __mia_part_separator__, 1))"
_OWN_FROM_BINDINGS: Final = (
    # P14.03, without the state's lake accounts (a generation read alone): the accounts the project binds,
    # plus the store accounts of its confirmed apps
    "SELECT source, selector_value FROM core.project_bindings "
    "WHERE selector_type <> 'campaign' AND project_id = __mia_scope_project__"
)
_OWN_FROM_STORE_APPS: Final = (
    " UNION SELECT source, account_id FROM link.store_app "
    "WHERE project_id = __mia_scope_project__ AND account_id IS NOT NULL"
)
_PULL_APP: Final = (
    "(__mia_scope_source__, store_app_ref) IN (SELECT source, selector_value FROM core.project_bindings "
    "WHERE selector_type = 'store_app' AND project_id = __mia_scope_project__)"
)


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _own_accounts(lake_accounts: LakeAccounts | None, relations: Relations | None) -> str:
    """The predicate "the row's lake account (or the account it is a part of) is one of the project's own".

    With ``lake_accounts`` (the state's ``connection_lake_accounts`` of the project's connections) it is the
    ``OwnAccounts`` rule of ``sync_status`` as literals; without, the accounts the project binds."""
    if lake_accounts is None:
        own = _OWN_FROM_BINDINGS
        if relations is not None and relations.get(STORE_APP_LINK) is not None:
            own += _OWN_FROM_STORE_APPS
        return f"{_ROOT} IN ({own})"
    terms = []
    if lake_accounts.whole_sources:
        listed = ", ".join(_quote(s) for s in sorted(lake_accounts.whole_sources))
        terms.append(f"__mia_scope_source__ IN ({listed})")
    if lake_accounts.accounts:
        listed = ", ".join(f"({_quote(s)}, {_quote(a)})" for s, a in sorted(lake_accounts.accounts))
        terms.append(f"(__mia_scope_source__, account_id) IN ({listed})")
        terms.append(f"{_ROOT} IN ({listed})")
    return "(" + " OR ".join(terms) + ")" if terms else "FALSE"


def _pull_filter(relation: str, lake_accounts: LakeAccounts | None, relations: Relations | None) -> exp.Expr:
    """``Filter.PULL`` (P14.03): a pull that read one app (``store_app_ref``) shows where that app is bound to
    the project; any other pull where its lake account is one of the project's own (account-wide pulls of a
    shared store account included: counts, times and windows, no app rows)."""
    own = _own_accounts(lake_accounts, relations)
    columns = () if relations is None else relations.columns.get(relation, ())
    if PULL_APP_COLUMN in columns:
        own = f"(store_app_ref IS NULL AND {own}) OR (store_app_ref IS NOT NULL AND {_PULL_APP})"
    return sqlglot.parse_one(own, read=DIALECT)


def _portfolio_only(relation: str) -> SandboxRejected:
    return SandboxRejected(
        "scope", f"{relation} cannot be split by project; it is available only in portfolio scope"
    )


def _filter(
    relation: str,
    rule: Rule,
    scope: Scope,
    relations: Relations | None = None,
    lake_accounts: LakeAccounts | None = None,
) -> exp.Expr | None:
    """The row filter of ``relation`` in ``scope``; ``None`` for no filter.

    ``relations`` tells which link tables the generation has: a store pull without ``link.store_item_app`` is
    refused, and the account filter counts store accounts only where ``link.store_app`` exists.
    """
    if scope.portfolio or rule.filter is Filter.GLOBAL:
        return None
    if rule.filter is Filter.PORTFOLIO_ONLY:
        raise _portfolio_only(relation)
    if rule.filter is Filter.PULL:
        template = _pull_filter(relation, lake_accounts, relations)
    else:
        template = _PARSED[rule.filter]
    if rule.filter is Filter.STORE_APP and (relations is None or relations.get(STORE_ITEM_LINK) is None):
        raise _portfolio_only(relation)
    if rule.filter is Filter.ACCOUNT and relations is not None and relations.get(STORE_APP_LINK) is not None:
        template = _PARSED_STORE_ACCOUNT
    project = exp.Literal.string(str(scope.project))
    source = rule.source_column or ""

    def fill(node: exp.Expr) -> exp.Expr:
        if isinstance(node, exp.Column) and not node.table:
            if node.name == _P:
                return project.copy()
            if node.name == _S:
                return exp.column(source)
            if node.name == _SEP:
                return exp.Literal.string(PART_SEPARATOR)
        return node

    return template.copy().transform(fill)


def _projection(relation: str, relations: Relations, policy: Policy) -> list[exp.Expr] | None:
    """The select list of ``relation`` under the exposure policy; ``None`` when every column is shown."""
    columns = relations.columns.get(relation, ())
    marks = [relations.exposure.of(relation, c) for c in columns]
    if all(m == SHOW for m in marks):
        return None
    out: list[exp.Expr] = []
    for column, mark in zip(columns, marks, strict=True):
        ident = exp.to_identifier(column, quoted=not _IDENT.match(column))
        if mark == HIDE:
            continue
        if mark == HASH:
            if not policy.hash_key:
                raise SandboxRejected("exposure", f"{relation} has hashed columns and no hash key is set")
            text = exp.Cast(this=exp.column(ident.copy()), to=exp.DataType.build("VARCHAR"))
            hashed = exp.Anonymous(
                this="sha256",
                expressions=[exp.DPipe(this=exp.Literal.string(policy.hash_key), expression=text)],
            )
            out.append(exp.alias_(hashed, ident.copy()))
        else:
            out.append(exp.column(ident.copy()))
    if not out:
        raise SandboxRejected("exposure", f"every column of {relation} is hidden (S-10)")
    return out


def _as_of_source(table: str, instant: datetime) -> exp.Table:
    """``core_as_of.<table>(CAST('<instant>' AS TIMESTAMPTZ))``."""
    # The year is padded by hand: strftime("%Y") does not zero-pad years below 1000 on every platform.
    stamp = f"{instant.year:04d}-{instant.strftime('%m-%d %H:%M:%S.%f')}+00"
    literal = exp.cast(exp.Literal.string(stamp), "TIMESTAMPTZ")
    call = exp.Anonymous(this=exp.to_identifier(table), expressions=[literal])
    return exp.Table(this=call, db=exp.to_identifier(AS_OF_SCHEMA))


CLOSEST: Final = 3
"""Most near-miss names a refusal of an unknown relation offers."""


def _unknown_relation(relation: str, relations: Relations, policy: Policy) -> SandboxRejected:
    """The refusal of a name the generation does not hold, made actionable (P14.07).

    A relation the catalog documents but the generation lacks names the reason (``meta.datasets``); any other
    name says it does not exist and offers up to three close names of the same schema the token may read, so
    a refusal never reveals more than ``catalog_list`` shows."""
    refusal = policy.refusal(relation, relations.exposure)
    if refusal is not None:
        return SandboxRejected("exposure", refusal)
    reason = relations.unbuilt.get(relation)
    if reason is not None:
        where = "this generation" if relations.generation is None else f"generation {relations.generation}"
        return SandboxRejected(
            "relation", f"{relation} is documented but not built in {where}: {reason}; see sync_status"
        )
    schema = relation.partition(".")[0]
    names = sorted(
        r for r in relations.rules if r.partition(".")[0] == schema and policy.readable(r, relations.exposure)
    )
    closest = difflib.get_close_matches(relation, names, n=CLOSEST, cutoff=0.6)
    hint = f"; closest: {', '.join(closest)}" if closest else ""
    return SandboxRejected("relation", f"{relation} does not exist{hint}; see catalog_list")


def _rewrite_relations(
    tree: exp.Expr,
    scope: Scope,
    relations: Relations,
    policy: Policy,
    as_of: datetime | None = None,
    lake_accounts: LakeAccounts | None = None,
) -> tuple[set[str], bool, dict[str, str]]:
    touched: set[str] = set()
    hashed = False
    aliases: dict[str, str] = {}
    replacements: list[tuple[exp.Table, exp.Expr]] = []
    renamed: set[tuple[str, str]] = set()
    for table in list(tree.find_all(exp.Table)):
        if isinstance(table.this, exp.Func):
            continue  # unnest/range/generate_series, checked by the pre-check
        name = str(table.name).lower()
        db = table.args.get("db")
        if db is None:
            if name not in _visible_ctes(table):
                raise SandboxRejected("relation", f"{name} is not a CTE of this query; use <schema>.<table>")
            continue
        if table.args.get("catalog") is not None:
            raise SandboxRejected("relation", "catalog-qualified names are not allowed")
        schema = str(db.this).lower() if isinstance(db, exp.Identifier) else ""
        relation = f"{schema}.{name}"
        rule = relations.get(relation)
        if rule is None:
            raise _unknown_relation(relation, relations, policy)
        extra = sorted(
            k for k, v in table.args.items() if v and k not in _TABLE_KEEP and k not in _TABLE_MOVE
        )
        if extra:
            raise SandboxRejected("relation", f"table clause {extra[0]} is not allowed")
        refusal = policy.refusal(relation, relations.exposure)
        if refusal is not None:
            raise SandboxRejected("exposure", refusal)
        touched.add(relation)
        condition = _filter(relation, rule, scope, relations, lake_accounts)
        projection = _projection(relation, relations, policy)
        source: exp.Table = exp.table_(name, db=schema)
        if as_of is not None and schema == "core":
            if relation not in relations.as_of:
                raise SandboxRejected(
                    "as_of",
                    f"{relation} has no version history, so as_of cannot read its past; "
                    "query it without as_of or use the hist tables",
                )
            source = _as_of_source(name, as_of)
        elif condition is None and projection is None:
            continue
        if projection is not None:
            hashed = hashed or any(isinstance(p, exp.Alias) for p in projection)
            inner = exp.select(*projection).from_(source)
        else:
            inner = exp.select("*").from_(source)
        if condition is not None:
            inner = inner.where(condition)
        alias = table.args.get("alias")
        if alias is None:
            alias = exp.TableAlias(this=exp.to_identifier(name))
            renamed.add((schema, name))
        aliases[str(alias.name).lower()] = relation
        subquery = exp.Subquery(this=inner, alias=alias.copy())
        for key in _TABLE_MOVE:
            if table.args.get(key):
                subquery.set(key, table.args[key])
        replacements.append((table, subquery))
    for original, filtered in replacements:
        original.replace(filtered)
    if renamed:
        for column in tree.find_all(exp.Column):
            db = column.args.get("db")
            if db is not None and (str(db.name).lower(), str(column.table).lower()) in renamed:
                column.set("db", None)
                column.set("catalog", None)
    return touched, hashed, aliases
