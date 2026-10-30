# ADR-0003: Storage: DuckDB + hive Parquet lake + SQLite

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-03 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
blueprint §8.1. See [storage](../../data/storage.md).

## Decision
Storage: DuckDB + hive Parquet lake + SQLite.

## Alternatives
Rejected: Postgres, ClickHouse, NoSQL, mandatory BigQuery, DuckLake (v1).

## Consequences
No database server; the lake is the source of truth and DuckDB is always rebuildable from it (U-04, T-04). Postgres, ClickHouse and DuckLake stay deferred (ARCHITECTURE.md).

## Enforcement
`warehouse:rebuild`, `deps:check` (pinned DuckDB version), single-container `verify:smoke` (U-06).
