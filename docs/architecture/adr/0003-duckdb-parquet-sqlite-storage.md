# ADR-0003: Storage: DuckDB + hive Parquet lake + SQLite

> Last updated: 2026-10-30 — P0.11 · Status: Accepted · Blueprint decision D-03 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
blueprint §8.1. See [storage](../../data/storage.md).

## Decision
Storage: DuckDB + hive Parquet lake + SQLite.

## Approved versions
The DuckDB versions the backend may lock (T-06). `deps:check` reads this list: `duckdb` in `backend/uv.lock` must be one of them and `backend/pyproject.toml` must pin it with `==`. A patch release joins the list only after the SP-01 tests pass on it.

- `duckdb`: `2.0.0`

## Alternatives
Rejected: Postgres, ClickHouse, NoSQL, mandatory BigQuery, DuckLake (v1).

## Consequences
No database server; the lake is the source of truth and DuckDB is always rebuildable from it (U-04, T-04). Postgres, ClickHouse and DuckLake stay deferred (ARCHITECTURE.md).

## Enforcement
`warehouse:rebuild`, `deps:check` (DuckDB version from the approved list above), single-container `verify:smoke` (U-06).
