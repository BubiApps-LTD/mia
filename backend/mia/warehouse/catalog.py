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
    pitfalls: ["..."]                     # optional
    restatement_window: 28 days           # optional
    columns:
      - name: spend
        description: Spend in account currency.
        type: DECIMAL(38,9)               # optional; required for tables written from Python
        unit: currency
        additivity: sum_safe              # sum_safe | not_additive | overlaps_with:<column or table>
        pii_class: none                   # none | pseudonymous_id | ad_id | direct   (default none)
        mcp_exposure: show                # show | hash | hide   (default from pii_class)

``additivity`` is a documentation property and never a calculation (U-01). ``mcp_exposure`` defaults to
``hash`` for advertising IDs and direct identifiers and to ``show`` otherwise (S-10); a file may set it
explicitly. Unknown keys are rejected, so a misspelt ``pii_class`` cannot silently fall back to a default.

``publish_catalog`` writes the two tables in one transaction and then refuses the result when the
warehouse holds a ``core``/``hist``/``link``/``meta`` table or column the catalog does not document, a
documented column the table lacks, or a column whose type differs from the declared one: no undocumented
table or column reaches an agent. ``raw.<source>__<stream>`` pull views may be documented too
(``warehouse/catalog/raw/<source>__<stream>.yaml``, P14.09): such a view is held to its file the same way,
and the read tools serve its description, grain, replacement rule and pitfalls; a raw view without a file is
not refused yet (P14.19 documents every connector's streams). The rows are a pure function of the catalog
and the warehouse schema, so a rebuild from raw produces the same tables (T-04).

Every documented table stays in ``meta.datasets`` whether this build created it or not (P14.07): ``built``
says whether the generation holds it, and ``not_built_reason`` says why not, from the builder's waiting
models (``RunReport.not_built_reasons``, e.g. "waiting for the first pull of ecb_fx/daily_rates"). The read
tools and the sandbox compiler name that reason instead of advertising, or calling unknown, a table an agent
cannot query.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import duckdb
import yaml

from mia.warehouse.graph import LAYERS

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
        "description",
        "grain",
        "keys",
        "key",
        "columns",
        "sources",
        "join_recipes",
        "pitfalls",
        "restatement_window",
    }
)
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
    }
)
DATASETS: Final = "meta.datasets"
COLUMNS: Final = "meta.columns"

_IDENT: Final = re.compile(r"[a-z_][a-z0-9_]*")
_TARGET: Final = re.compile(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*){0,2}")

_DDL: Final = (
    """CREATE OR REPLACE TABLE meta.datasets (
    dataset VARCHAR NOT NULL, layer VARCHAR NOT NULL, description VARCHAR NOT NULL, grain VARCHAR NOT NULL,
    keys VARCHAR[] NOT NULL, sources VARCHAR[] NOT NULL, join_recipes VARCHAR[] NOT NULL,
    pitfalls VARCHAR[] NOT NULL, restatement_window VARCHAR, catalog_file VARCHAR NOT NULL,
    built BOOLEAN NOT NULL, not_built_reason VARCHAR)""",
    """CREATE OR REPLACE TABLE meta.columns (
    dataset VARCHAR NOT NULL, column_name VARCHAR NOT NULL, ordinal INTEGER NOT NULL, data_type VARCHAR,
    description VARCHAR NOT NULL, unit VARCHAR, example VARCHAR, vendor_computed BOOLEAN NOT NULL,
    source_field VARCHAR, additivity VARCHAR, pii_class VARCHAR NOT NULL, mcp_exposure VARCHAR NOT NULL)""",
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


def _table_name(rel: Path, data: Mapping[str, Any]) -> str:
    if isinstance(data.get("table"), str):
        return str(data["table"]).strip().lower()
    parts = list(rel.with_suffix("").parts)
    return ".".join(parts[-2:]).lower()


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
    )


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
    if not isinstance(raw_columns, list) or not raw_columns:
        problems.append(f"{where}: {name} documents no `columns`")
        raw_columns = []
    columns = [c for c in (_column(name, r, where, problems) for r in raw_columns) if c is not None]
    names = [c.name for c in columns]
    for dup in sorted({n for n in names if names.count(n) > 1}):
        problems.append(f"{where}: column {dup} is documented twice")
    for key in keys:
        if columns and key not in names:
            problems.append(f"{where}: key `{key}` is not a documented column of {name}")
    sources = _strings(data.get("sources"), f"{where}: sources", problems)
    join_recipes = _strings(data.get("join_recipes"), f"{where}: join_recipes", problems)
    pitfalls = _strings(data.get("pitfalls"), f"{where}: pitfalls", problems)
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
    )


def load_catalog(root: Path) -> Catalog:
    """Every ``*.yaml``/``*.yml`` under ``root``; a missing folder is an empty catalog."""
    problems: list[str] = []
    datasets: dict[str, Dataset] = {}
    files = sorted(p for p in root.rglob("*") if p.suffix in (".yaml", ".yml")) if root.is_dir() else []
    for path in files:
        rel = path.relative_to(root)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            dataset = parse_dataset(rel, data)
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

    A ``raw`` view needs no catalog file yet (P14.19 documents the rest); one that has a file is held to it
    like a model table, so a documented raw view never serves an undocumented column (P14.09)."""
    problems: list[str] = []
    for table, columns in sorted(_schema(conn).items()):
        dataset = catalog.datasets.get(table)
        if dataset is None:
            if table.partition(".")[0] == RAW:
                continue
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


NOT_BUILT: Final = "not built by this warehouse build"
"""The reason of a documented table the build neither created nor reported waiting."""


def publish_catalog(
    conn: duckdb.DuckDBPyConnection, catalog: Catalog, not_built: Mapping[str, str] | None = None
) -> None:
    """(Re)write ``meta.datasets`` and ``meta.columns``; refuses an undocumented table or column.

    ``not_built`` maps the tables the build left out to the reason (``RunReport.not_built_reasons``)."""
    reasons = dict(not_built or {})
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS meta")
        for ddl in _DDL:
            conn.execute(ddl)
        problems = undocumented(conn, catalog)
        if problems:
            raise CatalogError(problems)
        types = _schema(conn)
        conn.executemany(
            "INSERT INTO meta.datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                )
                for d in catalog.datasets.values()
            ],
        )
        conn.executemany(
            "INSERT INTO meta.columns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                )
                for d in catalog.datasets.values()
                for i, c in enumerate(d.columns, start=1)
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
