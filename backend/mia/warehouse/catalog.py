# SPDX-License-Identifier: AGPL-3.0-only

"""The catalog loader (§8.8/§8.10, S-10): ``warehouse/catalog`` → ``meta.datasets``/``meta.columns``.

One YAML file per table, ``warehouse/catalog/<layer>/<table>.yaml`` (or ``<layer>.<table>.yaml``, or any
path with a ``table:`` key), the same resolution as ``catalog:check``::

    table: core.ad_spend
    description: Daily spend per campaign.
    grain: one row per campaign and source day
    keys: [campaign_id, source_date]
    sources: [meta_ads/insights]          # optional
    join_recipes: ["..."]                 # optional: which keys join which tables, never a formula
    pitfalls:                             # optional: a text, or {text, columns: [...]} / {text, always: true}
      - "..."
    restatement_window: 28 days           # optional
    columns:
      - name: spend
        description: Spend in account currency.
        type: DECIMAL(38,9)               # optional; required for tables written from Python
        unit: currency
        additivity: sum_safe              # sum_safe | not_additive | overlaps_with:<column or table>
        pii_class: none                   # none | pseudonymous_id | ad_id | direct   (default none)
        mcp_exposure: show                # show | hash | hide   (default from pii_class)
        aliases: [cost]                   # optional: other names agents write for this column (P15.17)

A pitfall may name the ``columns`` it concerns or be marked ``always`` (table-wide); ``sql_query``'s text
footer quotes only those two kinds for the columns a query references and counts the rest (P14.22), while
``meta.datasets.pitfall_tags`` (parallel to ``pitfalls``: ``*`` = always, ``a,b`` = columns, empty = untagged)
keeps the tags for every reader.

``additivity`` is a documentation property and never a calculation (U-01). ``mcp_exposure`` defaults to
``hash`` for advertising IDs and direct identifiers and to ``show`` otherwise (S-10); a file may set it
explicitly. Unknown keys are rejected, so a misspelt ``pii_class`` cannot silently fall back to a default.

``aliases`` (P15.17) lists the names an agent may write for a column because MIA names the same concept
differently in another table (``event_at`` for ``occurred_at``, ``rate_date`` for ``source_date``). An alias
is a lower-case identifier, never a column of the same table and never shared by two columns of one table;
the sandbox compiler names the aliased column first when a query uses the alias, and catalog search finds
it. It is documentation, deterministic, never a rename.

``publish_catalog`` writes the two tables in one transaction and then refuses the result when the
warehouse holds a ``core``/``hist``/``link``/``meta`` table or column the catalog does not document, a
documented column the table lacks, or a column whose type differs from the declared one: no undocumented
table or column reaches an agent. ``raw.<source>__<stream>`` pull views may be documented too
(``warehouse/catalog/raw/<source>__<stream>.yaml``, P14.09) and every other one is documented from its
connector's declaration and the raw column glossary (``mia.warehouse.raw_catalog``, P14.19): every raw view is
held to its entry the same way, and a raw file may add ``json_fields``, the keys of ``fields_json`` with
their type and text format, published as ``meta.columns`` rows with a ``json_path``. The rows are a pure
function of the catalog and the warehouse schema, so a rebuild from raw produces the same tables (T-04).

Every documented table stays in ``meta.datasets`` whether this build created it or not (P14.07): ``built``
says whether the generation holds it, and ``not_built_reason`` says why not, from the builder's waiting
models (``RunReport.not_built_reasons``, e.g. "waiting for the first pull of ecb_fx/daily_rates"). The read
tools and the sandbox compiler name that reason instead of advertising, or calling unknown, a table an agent
cannot query.
"""

import functools
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import duckdb
import yaml

from mia.warehouse.graph import LAYERS

if TYPE_CHECKING:
    from mia.warehouse.raw_catalog import RawDocs

RAW: Final = "raw"
CATALOG_LAYERS: Final = (*LAYERS, RAW)
"""Layers a catalog file may document: the model layers and ``raw`` (the pull views, P14.09)."""
ADDITIVITY: Final = ("sum_safe", "not_additive")
OVERLAPS_PREFIX: Final = "overlaps_with:"
PII_CLASSES: Final = ("none", "pseudonymous_id", "ad_id", "direct")
MCP_EXPOSURES: Final = ("show", "hash", "hide")
DEFAULT_EXPOSURE: Final[Mapping[str, str]] = {
    "none": "show",
    "pseudonymous_id": "show",
    "ad_id": "hash",
    "direct": "hash",
}
TABLE_KEYS: Final = frozenset(
    {
        "table",
        "title",
        "description",
        "grain",
        "keys",
        "key",
        "columns",
        "sources",
        "join_recipes",
        "pitfalls",
        "restatement_window",
        "json_fields",
    }
)
"""``json_fields`` is accepted on ``raw`` files only (P14.19)."""
JSON_FIELD_KEYS: Final = frozenset(
    {"key", "type", "format", "unit", "additivity", "vendor_computed", "description", "example"}
)
"""The keys of one ``json_fields`` entry: a key of a raw view's ``fields_json`` (P14.19)."""
COLUMN_KEYS: Final = frozenset(
    {
        "name",
        "description",
        "type",
        "unit",
        "example",
        "vendor_computed",
        "source_field",
        "additivity",
        "pii_class",
        "mcp_exposure",
        "aliases",
    }
)
JSON_COLUMN: Final = "fields_json"
"""The raw column holding a source line as JSON; its documented keys are ``meta.columns`` rows (P14.19)."""
PITFALL_KEYS: Final = frozenset({"text", "columns", "always"})
"""The keys of a tagged pitfall entry (P14.22)."""
ALWAYS: Final = "*"
"""The ``meta.datasets.pitfall_tags`` entry of a table-wide pitfall."""
DATASETS: Final = "meta.datasets"
COLUMNS: Final = "meta.columns"

_IDENT: Final = re.compile(r"[a-z_][a-z0-9_]*")
_TARGET: Final = re.compile(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*){0,2}")

_DDL: Final = (
    """CREATE OR REPLACE TABLE meta.datasets (
    dataset VARCHAR NOT NULL, layer VARCHAR NOT NULL, description VARCHAR NOT NULL, grain VARCHAR NOT NULL,
    keys VARCHAR[] NOT NULL, sources VARCHAR[] NOT NULL, join_recipes VARCHAR[] NOT NULL,
    pitfalls VARCHAR[] NOT NULL, restatement_window VARCHAR, catalog_file VARCHAR NOT NULL,
    built BOOLEAN NOT NULL, not_built_reason VARCHAR, pitfall_tags VARCHAR[] NOT NULL)""",
    """CREATE OR REPLACE TABLE meta.columns (
    dataset VARCHAR NOT NULL, column_name VARCHAR NOT NULL, ordinal INTEGER NOT NULL, data_type VARCHAR,
    description VARCHAR NOT NULL, unit VARCHAR, example VARCHAR, vendor_computed BOOLEAN NOT NULL,
    source_field VARCHAR, additivity VARCHAR, pii_class VARCHAR NOT NULL, mcp_exposure VARCHAR NOT NULL,
    json_path VARCHAR, value_format VARCHAR, aliases VARCHAR[] NOT NULL)""",
)


class CatalogError(ValueError):
    """Catalog files that do not load, or a warehouse with an undocumented table or column."""

    def __init__(self, problems: Iterable[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class CatalogColumn:
    name: str
    description: str
    type: str | None = None
    unit: str | None = None
    example: str | None = None
    vendor_computed: bool = False
    source_field: str | None = None
    additivity: str | None = None
    pii_class: str = "none"
    mcp_exposure: str = "show"
    aliases: tuple[str, ...] = ()
    """Other names agents write for this column (P15.17); never a column of the same table."""


@dataclass(frozen=True)
class JsonField:
    """One documented key of a raw view's ``fields_json`` (P14.19): its type once cast and its text format."""

    key: str
    description: str
    type: str
    """The DuckDB type the text converts to (``BIGINT``, ``DECIMAL(38,9)``, ``DATE``, ``VARCHAR``...)."""
    format: str | None = None
    """How the source writes the text, e.g. ``YYYY-MM-DD``, ``MMM d, yyyy`` or comma thousands separators."""
    unit: str | None = None
    additivity: str | None = None
    vendor_computed: bool = False
    example: str | None = None

    @property
    def json_path(self) -> str:
        """The ``json_extract`` path of the key: ``$."<key>"``."""
        return '$."' + self.key.replace('"', '\\"') + '"'


@dataclass(frozen=True)
class Dataset:
    name: str
    """Qualified table name, ``<layer>.<table>``."""
    description: str
    grain: str
    keys: tuple[str, ...]
    columns: tuple[CatalogColumn, ...]
    sources: tuple[str, ...] = ()
    join_recipes: tuple[str, ...] = ()
    pitfalls: tuple[str, ...] = ()
    restatement_window: str | None = None
    path: str = ""
    """The file it was loaded from, relative to the catalog folder."""
    json_fields: tuple[JsonField, ...] = ()
    """The documented ``fields_json`` keys of a raw view (P14.19)."""
    pitfall_tags: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """(pitfall text, its tags): ``("*",)`` = always, else the columns it concerns (P14.22). Keyed by text,
    so a pitfall keeps its tags when an entry is merged or reordered; an absent text is untagged."""
    title: str | None = None
    """A short plain-English name a person reads, e.g. in the approval trail (P24.53); ``None`` if unset."""

    def tags_of(self, pitfall: str) -> tuple[str, ...]:
        return next((tags for text, tags in self.pitfall_tags if text == pitfall), ())

    @property
    def layer(self) -> str:
        return self.name.split(".", 1)[0]

    def column(self, name: str) -> CatalogColumn | None:
        return next((c for c in self.columns if c.name == name), None)


@dataclass(frozen=True)
class Catalog:
    datasets: Mapping[str, Dataset]

    def __contains__(self, name: object) -> bool:
        return name in self.datasets

    def __getitem__(self, name: str) -> Dataset:
        return self.datasets[name]


# --- loading ----------------------------------------------------------------------------------------------


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _optional(value: Any) -> str | None:
    text = _text(value)
    return text or None


def _strings(value: Any, where: str, problems: list[str], *, comma: bool = False) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = value.split(",") if comma else [value]
    if not isinstance(value, list) or not all(isinstance(v, str | int | float) for v in value):
        problems.append(f"{where} must be a list of strings")
        return ()
    return tuple(t for t in (_text(v) for v in value) if t)


def _pitfalls(
    table: str, value: Any, columns: set[str], where: str, problems: list[str]
) -> tuple[tuple[str, ...], tuple[tuple[str, tuple[str, ...]], ...]]:
    """The pitfall texts and the tags of the tagged ones (P14.22): an entry is a text, or a mapping with
    ``text`` and either ``columns`` (documented columns of the table) or ``always: true``."""
    if value is None:
        return (), ()
    if not isinstance(value, list):
        problems.append(f"{where}: pitfalls must be a list")
        return (), ()
    texts: list[str] = []
    tags: list[tuple[str, tuple[str, ...]]] = []
    for i, entry in enumerate(value, start=1):
        at = f"{where}: pitfall {i} of {table}"
        if isinstance(entry, str | int | float):
            if _text(entry):
                texts.append(_text(entry))
            continue
        if not isinstance(entry, Mapping):
            problems.append(f"{at} must be a text or a mapping with text and columns or always")
            continue
        for key in sorted(set(entry) - PITFALL_KEYS):
            problems.append(f"{at}: unknown key `{key}`")
        text = _text(entry.get("text"))
        named = entry.get("columns")
        always = entry.get("always", False)
        if not text:
            problems.append(f"{at} has no `text`")
            continue
        if not isinstance(always, bool):
            problems.append(f"{at}: always must be true or false")
            continue
        if named is not None and (
            not isinstance(named, list) or not named or not all(isinstance(c, str) for c in named)
        ):
            problems.append(f"{at}: columns must be a non-empty list of column names")
            continue
        cols = tuple(str(c).strip().lower() for c in named or ())
        if always == bool(cols):
            problems.append(f"{at} needs exactly one of `columns` or `always: true`")
            continue
        for col in cols:
            if columns and col not in columns and not col.startswith(JSON_COLUMN + "."):
                problems.append(f"{at}: column `{col}` is not a documented column of {table}")
        texts.append(text)
        tags.append((text, (ALWAYS,) if always else cols))
    return tuple(texts), tuple(tags)


def pitfall_tag(dataset: "Dataset", pitfall: str) -> str:
    """The ``meta.datasets.pitfall_tags`` entry of ``pitfall``: ``*``, ``a,b`` or empty."""
    return ",".join(dataset.tags_of(pitfall))


def _table_name(rel: Path, data: Mapping[str, Any]) -> str:
    if isinstance(data.get("table"), str):
        return str(data["table"]).strip().lower()
    parts = list(rel.with_suffix("").parts)
    return ".".join(parts[-2:]).lower()


def column_from_mapping(where: str, raw: Any, problems: list[str], *, table: str) -> CatalogColumn | None:
    """One column entry (a catalog file's or the raw column glossary's), validated like a file's column."""
    return _column(table, raw, where, problems)


def _json_fields(table: str, value: Any, where: str, problems: list[str]) -> tuple[JsonField, ...]:
    if value is None:
        return ()
    if not table.startswith(f"{RAW}.") or not isinstance(value, list):
        problems.append(f"{where}: `json_fields` is a list and only a raw view has it")
        return ()
    out: list[JsonField] = []
    for entry in value:
        if not isinstance(entry, Mapping):
            problems.append(f"{where}: a json_fields entry must be a mapping")
            continue
        key = _text(entry.get("key"))
        at = f"{where}: json field {table}.fields_json[{key or '?'}]"
        for unknown in sorted(set(entry) - JSON_FIELD_KEYS):
            problems.append(f"{at}: unknown key `{unknown}`")
        description, kind = _text(entry.get("description")), _text(entry.get("type"))
        if not key or not description or not kind:
            problems.append(f"{at} needs `key`, `type` and `description`")
            continue
        vendor_computed = entry.get("vendor_computed", False)
        if not isinstance(vendor_computed, bool):
            problems.append(f"{at}: `vendor_computed` must be true or false")
            vendor_computed = False
        additivity = _optional(entry.get("additivity"))
        if additivity is not None and additivity not in ADDITIVITY:
            target = additivity.removeprefix(OVERLAPS_PREFIX)
            if not additivity.startswith(OVERLAPS_PREFIX) or not _TARGET.fullmatch(target):
                problems.append(f"{at}: additivity `{additivity}` is not one of {', '.join(ADDITIVITY)}")
        example = entry.get("example")
        out.append(
            JsonField(
                key=key,
                description=description,
                type=kind.upper(),
                format=_optional(entry.get("format")),
                unit=_optional(entry.get("unit")),
                additivity=additivity,
                vendor_computed=vendor_computed,
                example=None if example is None else str(example),
            )
        )
    keys = [f.key for f in out]
    for dup in sorted({k for k in keys if keys.count(k) > 1}):
        problems.append(f"{where}: json field {dup} is documented twice")
    return tuple(out)


def _column(table: str, raw: Any, where: str, problems: list[str]) -> CatalogColumn | None:
    if not isinstance(raw, Mapping):
        problems.append(f"{where}: a column must be a mapping")
        return None
    name = _text(raw.get("name")).lower()
    at = f"{where}: column {table}.{name or '?'}"
    if not _IDENT.fullmatch(name):
        problems.append(f"{at}: `name` must be a lower-case identifier")
        return None
    for key in sorted(set(raw) - COLUMN_KEYS):
        problems.append(f"{at}: unknown key `{key}`")
    description = _text(raw.get("description"))
    if not description:
        problems.append(f"{at} has no description")
    vendor_computed = raw.get("vendor_computed", False)
    if not isinstance(vendor_computed, bool):
        problems.append(f"{at}: `vendor_computed` must be true or false")
        vendor_computed = False
    additivity = _optional(raw.get("additivity"))
    if additivity is not None and additivity not in ADDITIVITY:
        target = additivity.removeprefix(OVERLAPS_PREFIX)
        if not additivity.startswith(OVERLAPS_PREFIX) or not _TARGET.fullmatch(target):
            problems.append(
                f"{at}: additivity `{additivity}` is not one of {', '.join(ADDITIVITY)},"
                f" {OVERLAPS_PREFIX}<column>"
            )
    pii_class = _text(raw.get("pii_class")) or "none"
    if pii_class not in PII_CLASSES:
        problems.append(f"{at}: pii_class `{pii_class}` is not one of {', '.join(PII_CLASSES)}")
        pii_class = "none"
    exposure = _text(raw.get("mcp_exposure")) or DEFAULT_EXPOSURE[pii_class]
    if exposure not in MCP_EXPOSURES:
        problems.append(f"{at}: mcp_exposure `{exposure}` is not one of {', '.join(MCP_EXPOSURES)}")
    example = raw.get("example")
    aliases = raw.get("aliases", [])
    if not isinstance(aliases, list) or not all(isinstance(a, str) and _IDENT.fullmatch(a) for a in aliases):
        problems.append(f"{at}: aliases must be a list of lower-case identifiers")
        aliases = []
    return CatalogColumn(
        name=name,
        description=description,
        type=_optional(raw.get("type")),
        unit=_optional(raw.get("unit")),
        example=None if example is None else str(example),
        vendor_computed=vendor_computed,
        source_field=_optional(raw.get("source_field")),
        additivity=additivity,
        pii_class=pii_class,
        mcp_exposure=exposure,
        aliases=tuple(dict.fromkeys(aliases)),
    )


def alias_problems(table: str, columns: Iterable[CatalogColumn]) -> list[str]:
    """Why the column ``aliases`` of ``table`` cannot be served (P15.17): an alias that is a column of the
    same table, or one that two columns declare."""
    columns = tuple(columns)
    names = {c.name for c in columns}
    owners: dict[str, list[str]] = {}
    problems: list[str] = []
    for c in columns:
        for alias in c.aliases:
            if alias in names:
                problems.append(f"alias `{alias}` of {table}.{c.name} is a column of {table}")
            owners.setdefault(alias, []).append(c.name)
    for alias, owner in sorted(owners.items()):
        if len(owner) > 1:
            problems.append(
                f"alias `{alias}` of {table} is declared by more than one column: {', '.join(owner)}"
            )
    return problems


def parse_dataset(rel: Path, data: Any) -> Dataset:
    """Validate one catalog file's content; ``rel`` is its path relative to the catalog folder."""
    where = rel.as_posix()
    if not isinstance(data, Mapping):
        raise CatalogError([f"{where}: a catalog file must be a mapping"])
    problems: list[str] = []
    name = _table_name(rel, data)
    layer, _, table = name.partition(".")
    if layer not in CATALOG_LAYERS or not _IDENT.fullmatch(table):
        problems.append(
            f"{where}: table `{name}` is not <layer>.<table> with layer in {', '.join(CATALOG_LAYERS)}"
        )
    for key in sorted(set(data) - TABLE_KEYS):
        problems.append(f"{where}: unknown key `{key}`")
    description, grain = _text(data.get("description")), _text(data.get("grain"))
    for key, value in (("description", description), ("grain", grain)):
        if not value:
            problems.append(f"{where}: {name} has no `{key}`")
    keys = tuple(
        k.lower() for k in _strings(data.get("keys", data.get("key")), f"{where}: keys", problems, comma=True)
    )
    if not keys:
        problems.append(f"{where}: {name} has no `keys`")
    raw_columns = data.get("columns")
    if isinstance(raw_columns, Mapping):
        raw_columns = [{"name": k, **(v if isinstance(v, Mapping) else {})} for k, v in raw_columns.items()]
    if raw_columns is None and layer == RAW:
        raw_columns = []  # a raw view's columns may come from the glossary (mia.warehouse.raw_catalog)
    elif not isinstance(raw_columns, list) or not raw_columns:
        problems.append(f"{where}: {name} documents no `columns`")
        raw_columns = []
    columns = [c for c in (_column(name, r, where, problems) for r in raw_columns) if c is not None]
    names = [c.name for c in columns]
    for dup in sorted({n for n in names if names.count(n) > 1}):
        problems.append(f"{where}: column {dup} is documented twice")
    problems += [f"{where}: {p}" for p in alias_problems(name, columns)]
    for key in keys:
        if columns and key not in names:
            problems.append(f"{where}: key `{key}` is not a documented column of {name}")
    sources = _strings(data.get("sources"), f"{where}: sources", problems)
    join_recipes = _strings(data.get("join_recipes"), f"{where}: join_recipes", problems)
    pitfalls, pitfall_tags = _pitfalls(name, data.get("pitfalls"), set(names), where, problems)
    json_fields = _json_fields(name, data.get("json_fields"), where, problems)
    if problems:
        raise CatalogError(problems)
    return Dataset(
        name=name,
        description=description,
        grain=grain,
        keys=keys,
        columns=tuple(columns),
        sources=sources,
        join_recipes=join_recipes,
        pitfalls=pitfalls,
        restatement_window=_optional(data.get("restatement_window")),
        path=where,
        json_fields=json_fields,
        pitfall_tags=pitfall_tags,
        title=_optional(data.get("title")),
    )


@functools.lru_cache(maxsize=1024)
def _parse_file(rel: Path, text: str) -> Dataset:
    """The entry of a catalog file with this content. Every rebuild loads the whole catalog, twice: a file is
    parsed again only when its text changes (the key is the text itself; a failure is never kept)."""
    return parse_dataset(rel, yaml.safe_load(text) or {})


def load_catalog(root: Path) -> Catalog:
    """Every ``*.yaml``/``*.yml`` under ``root``; a missing folder is an empty catalog.

    Folders whose name starts with ``_`` hold no table files (``raw/_columns``, the raw column glossary)."""
    problems: list[str] = []
    datasets: dict[str, Dataset] = {}
    files = (
        sorted(
            p
            for p in root.rglob("*")
            if p.suffix in (".yaml", ".yml")
            and not any(part.startswith("_") for part in p.relative_to(root).parent.parts)
        )
        if root.is_dir()
        else []
    )
    for path in files:
        rel = path.relative_to(root)
        try:
            dataset = _parse_file(rel, path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            problems.append(f"{rel.as_posix()}: invalid YAML ({exc.__class__.__name__})")
            continue
        except CatalogError as exc:
            problems.extend(exc.problems)
            continue
        if dataset.name in datasets:
            problems.append(
                f"{dataset.path}: table {dataset.name} is already documented in {datasets[dataset.name].path}"
            )
            continue
        datasets[dataset.name] = dataset
    if problems:
        raise CatalogError(problems)
    return Catalog({k: datasets[k] for k in sorted(datasets)})


# --- publishing -------------------------------------------------------------------------------------------


def _schema(conn: duckdb.DuckDBPyConnection) -> dict[str, dict[str, str]]:
    """``<layer>.<table>`` → {column: DuckDB type} for every table and view of a catalog layer."""
    rows = conn.execute(
        "SELECT schema_name, table_name, column_name, data_type FROM duckdb_columns()"
        " WHERE database_name = current_database() AND schema_name IN (SELECT unnest($1))"
        " ORDER BY schema_name, table_name, column_index",
        [list(CATALOG_LAYERS)],
    ).fetchall()
    out: dict[str, dict[str, str]] = {}
    for schema, table, column, data_type in rows:
        out.setdefault(f"{schema}.{table}".lower(), {})[str(column).lower()] = str(data_type)
    return out


def _norm_type(text: str) -> str:
    return "".join(text.upper().split())


def undocumented(conn: duckdb.DuckDBPyConnection, catalog: Catalog) -> list[str]:
    """Every way the warehouse and the catalog disagree; empty when every table and column is documented.

    ``raw`` views are held to their entries like model tables (P14.19): ``publish_catalog`` first completes
    the catalog with every declared stream's entry (``mia.warehouse.raw_catalog``), so a declared raw view
    never serves an undocumented column."""
    problems: list[str] = []
    for table, columns in sorted(_schema(conn).items()):
        dataset = catalog.datasets.get(table)
        if dataset is None:
            problems.append(f"table {table} is not documented in warehouse/catalog")
            continue
        for column, data_type in columns.items():
            documented = dataset.column(column)
            if documented is None:
                problems.append(f"column {table}.{column} is not documented in {dataset.path}")
            elif documented.type and _norm_type(documented.type) != _norm_type(data_type):
                problems.append(
                    f"column {table}.{column} is {data_type} but {dataset.path} declares {documented.type}"
                )
        for spec in dataset.columns:
            if spec.name not in columns:
                problems.append(f"column {table}.{spec.name} is documented in {dataset.path} but missing")
    return problems


def _insert_rows(conn: duckdb.DuckDBPyConnection, table: str, rows: Sequence[tuple[Any, ...]]) -> None:
    """Insert ``rows`` (in order) with one statement, a list parameter per column cast to its column's type.

    ``executemany`` runs one INSERT per row: the thousands of rows of ``meta.columns`` took most of a rebuild.
    """
    if not rows:
        return
    types = [str(r[1]) for r in conn.execute(f"DESCRIBE {table}").fetchall()]
    values = ", ".join(f"unnest(${i}::{kind}[])" for i, kind in enumerate(types, start=1))
    conn.execute(
        f"INSERT INTO {table} SELECT {values}",
        [list(column) for column in zip(*rows, strict=True)],
    )


NOT_BUILT: Final = "not built by this warehouse build"
"""The reason of a documented table the build neither created nor reported waiting."""


def publish_catalog(
    conn: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    not_built: Mapping[str, str] | None = None,
    raw_docs: "RawDocs | None" = None,
) -> None:
    """(Re)write ``meta.datasets`` and ``meta.columns``; refuses an undocumented table or column.

    ``not_built`` maps the tables the build left out to the reason (``RunReport.not_built_reasons``). The
    catalog is first completed with the entry of every raw view (``complete_raw_catalog`` over ``raw_docs``,
    default: the shipped connectors' declarations, P14.19); a raw view's ``json_fields`` become rows of
    ``meta.columns`` named ``fields_json.<key>`` with their ``json_path`` and ``value_format``."""
    from mia.warehouse.raw_catalog import complete_raw_catalog  # imports this module

    reasons = dict(not_built or {})
    catalog = complete_raw_catalog(catalog, raw_docs, _schema(conn))
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS meta")
        for ddl in _DDL:
            conn.execute(ddl)
        problems = undocumented(conn, catalog) + [
            p for d in catalog.datasets.values() for p in alias_problems(d.name, d.columns)
        ]
        if problems:
            raise CatalogError(problems)
        types = _schema(conn)
        _insert_rows(
            conn,
            "meta.datasets",
            [
                (
                    d.name,
                    d.layer,
                    d.description,
                    d.grain,
                    list(d.keys),
                    list(d.sources),
                    list(d.join_recipes),
                    list(d.pitfalls),
                    d.restatement_window,
                    d.path,
                    d.name in types,
                    None if d.name in types else reasons.get(d.name, NOT_BUILT),
                    [pitfall_tag(d, p) for p in d.pitfalls],
                )
                for d in catalog.datasets.values()
            ],
        )
        _insert_rows(
            conn,
            "meta.columns",
            [
                (
                    d.name,
                    c.name,
                    i,
                    types.get(d.name, {}).get(c.name, c.type),
                    c.description,
                    c.unit,
                    c.example,
                    c.vendor_computed,
                    c.source_field,
                    c.additivity,
                    c.pii_class,
                    c.mcp_exposure,
                    None,
                    None,
                    list(c.aliases),
                )
                for d in catalog.datasets.values()
                for i, c in enumerate(d.columns, start=1)
            ]
            + [
                (
                    d.name,
                    f"{JSON_COLUMN}.{f.key}",
                    len(d.columns) + i,
                    f.type,
                    f.description,
                    f.unit,
                    f.example,
                    f.vendor_computed,
                    f.key,
                    f.additivity,
                    "none",
                    "show",
                    f.json_path,
                    f.format,
                    [],
                )
                for d in catalog.datasets.values()
                for i, f in enumerate(d.json_fields, start=1)
            ],
        )
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


_PACKAGED: Final = Path(__file__).resolve().parents[1] / "_warehouse_catalog"
_SOURCE_TREE: Final = Path(__file__).resolve().parents[3] / "warehouse" / "catalog"


def catalog_dir() -> Path:
    """The packaged catalog when installed with it, else ``warehouse/catalog`` of the source tree."""
    return _PACKAGED if _PACKAGED.is_dir() else _SOURCE_TREE


@functools.cache
def table_titles() -> Mapping[str, str]:
    """Each catalogued table's ``title`` by qualified name, from the shipped catalog (P24.53): the approval
    trail names a table by it. Read once per process; an unreadable catalog gives no titles."""
    try:
        catalog = load_catalog(catalog_dir())
    except CatalogError:
        return {}
    return {name: d.title for name, d in catalog.datasets.items() if d.title}


def table_title(table: str) -> str | None:
    """The catalog title of ``table`` (``<layer>.<table>``); ``None`` when it is not catalogued."""
    return table_titles().get(table)
