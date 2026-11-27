# ADR-0022: Writer process + query worker + read-only published generations

> Last updated: 2026-11-27 — P11.33 · Status: Accepted · Blueprint decision D-22 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
DuckDB settings are global; agent queries must not choke ingestion, and sandbox settings must not restrict the writer; generations also give a boundary for backup consistency and for `as_of`. See [architecture overview](../../architecture/overview.md#process-model).

## Decision
Writer process + separate query worker process + read-only published generations (single container).

## Alternatives
Rejected: Single process + connection pool (not feasible), client/server with Quack (SP-01 fallback).

## Consequences
Agent SQL runs only in the worker on a published generation; a worker crash never stops ingestion. SP-01 confirmed the design; publish method, worker settings order and the missed 10 GB publish target are in [ADR-0025](0025-sp01-generation-publish-and-worker-settings.md). When the writer publishes (coalesced, at most a 10-minute freshness bound, never inside a pull job) is in [ADR-0037](0037-coalesced-warehouse-publishing.md).

## Enforcement
Architecture test + `sandbox:test` + SP-01 (worker OOM does not stop ingestion), T-01.
