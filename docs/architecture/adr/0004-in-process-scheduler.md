# ADR-0004: In-process scheduler, no external queue

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-04 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
U-06. See [architecture overview](../../architecture/overview.md).

## Decision
In-process scheduler; no external queue.

## Alternatives
Rejected: Celery/Redis, Temporal.

## Consequences
The job queue lives in `state.sqlite`; installation stays one container with one data folder.

## Enforcement
U-06 via `verify:smoke` on a clean environment; `deps:check` rejects queue servers (Celery, Redis, Temporal).
