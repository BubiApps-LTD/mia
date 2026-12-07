# SPDX-License-Identifier: AGPL-3.0-only

"""The warehouse builder (T-04, U-04): runs the model graph of ``warehouse/sql`` into DuckDB.

``WarehouseBuilder.build`` creates every model table from scratch in graph order. ``run`` is the
incremental run after new pulls: it takes the changed inputs, each with the partition values that changed
(or ``ALL``), and walks the graph once:

- a model none of whose inputs changed is left alone;
- a partition-local model (``-- partition:``) deletes and re-inserts only the changed partition values,
  computed from **all** of its input rows for those values, never from the new rows alone;
- any other model, or one with an input that changed in full, is rebuilt in full;
- what a model recomputed becomes a change of its own for the models downstream.

A model whose external input does not exist yet (a stream without any published pull) waits, and so do
the models that read it; the run after its first pull creates it. Every run is one transaction: a failing
model leaves the previous tables in place. Models are pure SQL without clocks or randomness (checked by
``mia.warehouse.graph``) and the builder adds no build metadata to the tables, so a build from raw equals
any sequence of incremental runs over the same raw data (``warehouse:rebuild``).

``BUILDER`` is the ``warehouse:rebuild`` gate's entry point: it feeds raw batches through this builder
with a small fixture graph (``raw`` → ``hist`` versions → ``core`` by source revision).
"""

from collections.abc import Collection, Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

import duckdb

from mia.warehouse.graph import ModelGraph, build_graph, parse_model


class _All:
    def __repr__(self) -> str:
        return "ALL"


ALL: Final = _All()
"""Change marker: every partition of the relation changed."""

Partitions = Collection[Hashable] | _All
Changes = Mapping[str, Partitions]


@dataclass(frozen=True)
class RunReport:
    rebuilt: tuple[str, ...] = ()
    """Models rebuilt in full."""
    partitions: Mapping[str, tuple[Hashable, ...]] = field(default_factory=dict)
    """Partition-local models and the partition values they recomputed."""
    waiting: tuple[str, ...] = ()
    """Models not built because an input does not exist yet."""
    waiting_for: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    """Each waiting model and the relations outside the graph it waits for, through the waiting models it
    reads too (P14.07): ``raw.<source>__<stream>`` views without any published pull, or tables MIA writes
    from Python that this build did not write."""

    def not_built_reasons(self) -> dict[str, str]:
        """Each waiting model and why, in words (``meta.datasets.not_built_reason``, P14.07)."""
        return {name: not_built_reason(self.waiting_for.get(name, ())) for name in self.waiting}


def _missing_input(relation: str) -> str:
    schema, _, table = relation.partition(".")
    if schema == "raw" and "__" in table:
        source, _, stream = table.partition("__")
        return f"the first pull of {source}/{stream}"
    return relation


def not_built_reason(missing: Iterable[str]) -> str:
    """ "waiting for the first pull of ecb_fx/daily_rates" for ``raw.ecb_fx__daily_rates``, and so on."""
    names = [_missing_input(r) for r in sorted(set(missing))]
    if not names:
        return "waiting for an input that does not exist yet"
    return "waiting for " + ", ".join(names)


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _qualified(name: str) -> str:
    schema, _, table = name.partition(".")
    return f"{quote_identifier(schema)}.{quote_identifier(table)}"


def _relations(conn: duckdb.DuckDBPyConnection) -> set[str]:
    rows = conn.execute(
        "SELECT schema_name || '.' || table_name FROM duckdb_tables()"
        " WHERE database_name = current_database()"
        " UNION SELECT schema_name || '.' || view_name FROM duckdb_views()"
        " WHERE database_name = current_database() AND NOT internal"
    ).fetchall()
    return {str(r[0]).lower() for r in rows}


def _sort_key(value: Hashable) -> tuple[str, str]:
    return (type(value).__name__, repr(value))


class WarehouseBuilder:
    def __init__(self, graph: ModelGraph) -> None:
        self.graph = graph

    def build(self, conn: duckdb.DuckDBPyConnection) -> RunReport:
        """Create every model table from its inputs, from scratch."""
        return self._run(conn, None)

    def run(self, conn: duckdb.DuckDBPyConnection, changes: Changes) -> RunReport:
        """Recompute what ``changes`` (relation → changed partition values or ``ALL``) affects."""
        return self._run(conn, {k.lower(): v for k, v in changes.items()})

    # -------------------------------------------------------------------------------------------------------

    def _run(self, conn: duckdb.DuckDBPyConnection, changes: dict[str, Partitions] | None) -> RunReport:
        conn.execute("BEGIN TRANSACTION")
        try:
            report = self._walk(conn, changes)
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        return report

    def _walk(self, conn: duckdb.DuckDBPyConnection, changes: dict[str, Partitions] | None) -> RunReport:
        existing = _relations(conn)
        dirty: dict[str, Partitions] = dict(changes or {})
        rebuilt: list[str] = []
        recomputed: dict[str, tuple[Hashable, ...]] = {}
        waiting: list[str] = []
        waiting_for: dict[str, tuple[str, ...]] = {}
        for name in self.graph.order:
            model = self.graph.models[name]
            absent = sorted(i for i in model.inputs if i not in existing)
            if absent:
                waiting.append(name)
                roots: set[str] = set()
                for i in absent:
                    roots.update(waiting_for.get(i, (i,)))
                waiting_for[name] = tuple(sorted(roots))
                continue
            if changes is not None and name in existing:
                touched = [dirty[i] for i in sorted(model.inputs) if i in dirty]
                if not touched:
                    continue
                if model.partition is not None and not any(isinstance(t, _All) for t in touched):
                    values = {v for t in touched if not isinstance(t, _All) for v in t}
                    if not values:
                        continue
                    ordered = tuple(sorted(values, key=_sort_key))
                    self._replace_partitions(conn, name, model.partition, ordered)
                    recomputed[name] = ordered
                    dirty[name] = ordered
                    continue
            self._create(conn, name)
            existing.add(name)
            rebuilt.append(name)
            dirty[name] = ALL
        return RunReport(tuple(rebuilt), recomputed, tuple(waiting), waiting_for)

    def _create(self, conn: duckdb.DuckDBPyConnection, name: str) -> None:
        model = self.graph.models[name]
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {quote_identifier(model.layer)}")
        # Model SQL comes from the repository's warehouse/sql (reviewed code), never from input.
        conn.execute(f"CREATE OR REPLACE TABLE {_qualified(name)} AS {model.sql}")

    def _replace_partitions(
        self, conn: duckdb.DuckDBPyConnection, name: str, column: str, values: tuple[Hashable, ...]
    ) -> None:
        model = self.graph.models[name]
        table, col = _qualified(name), quote_identifier(column)
        conn.execute("CREATE OR REPLACE TEMP TABLE _mia_changed AS SELECT unnest($1) AS p", [list(values)])
        hit = f"EXISTS (SELECT 1 FROM _mia_changed c WHERE c.p IS NOT DISTINCT FROM m.{col})"  # noqa: S608
        conn.execute(f"DELETE FROM {table} AS m WHERE {hit}")  # noqa: S608 - identifiers are validated
        conn.execute(
            f"INSERT INTO {table} BY NAME SELECT * FROM ({model.sql}) AS m WHERE {hit}"  # noqa: S608
        )
        conn.execute("DROP TABLE _mia_changed")


# --- warehouse:rebuild gate entry point ------------------------------------------------------------------

RawRow = tuple[str, str, int, str]  # (source_date, key, source_revision, value)
_RAW: Final = "raw.gate__campaign_days"
_GATE_MODELS: Final = (
    parse_model(
        "hist.campaign_day_versions",
        """-- grain: one row per pulled version of a campaign day
-- keys: source_date, key, source_revision, value
-- partition: source_date
SELECT DISTINCT source_date, key, source_revision, value
FROM raw.gate__campaign_days
""",
    ),
    parse_model(
        "core.campaign_days",
        """-- grain: one row per campaign day, the newest source revision
-- keys: source_date, key
-- partition: source_date
SELECT source_date, key, value
FROM hist.campaign_day_versions
QUALIFY row_number() OVER (PARTITION BY source_date, key ORDER BY source_revision DESC, value DESC) = 1
""",
    ),
)


class RawBatchBuilder:
    """``warehouse:rebuild`` adapter: each ``apply`` appends a raw batch and runs the builder incrementally.

    The state is an in-memory DuckDB database; ``apply`` advances it in place and returns it.
    """

    def __init__(self) -> None:
        self.builder = WarehouseBuilder(build_graph(_GATE_MODELS))

    def empty(self) -> object:
        conn = duckdb.connect(":memory:")
        conn.execute("CREATE SCHEMA raw")
        conn.execute(
            f"CREATE TABLE {_RAW} (source_date VARCHAR, key VARCHAR, source_revision BIGINT, value VARCHAR)"
        )
        return conn

    def apply(self, state: object, batch: Iterable[RawRow]) -> object:
        if not isinstance(state, duckdb.DuckDBPyConnection):
            raise TypeError("state must come from empty()")
        rows = list(batch)
        if rows:
            state.executemany(f"INSERT INTO {_RAW} VALUES (?, ?, ?, ?)", rows)  # noqa: S608
        self.builder.run(state, {_RAW: {r[0] for r in rows}})
        return state

    def tables(self, state: object) -> dict[str, frozenset[tuple[object, ...]]]:
        if not isinstance(state, duckdb.DuckDBPyConnection):
            raise TypeError("state must come from empty()")
        out = {}
        for name in self.builder.graph.order:
            if name in _relations(state):
                rows = state.execute(f"SELECT * FROM {_qualified(name)}").fetchall()  # noqa: S608
                out[name] = frozenset(tuple(r) for r in rows)
        return out


BUILDER: Final = RawBatchBuilder()
