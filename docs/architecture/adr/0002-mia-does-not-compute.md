# ADR-0002: MIA does not compute metrics

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-02 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Product owner decision; consistency lives in the agent; the scope stays small; the product does not become outdated as agents improve. See [philosophy](../../product/philosophy.md), U-01 in [invariants](../invariants.md).

## Decision
MIA does not compute; it is a data warehouse and an entry and exit point.

## Alternatives
Rejected: Metric + signal layer, LTV projection.

## Consequences
No business metric, score, signal, forecast or summary table exists in `core`, `hist` or `link`; agents compute at query time. Source-computed values are kept raw (ADR-0010).

## Enforcement
`metrics:guard` (forbidden column names and ratio expressions in `warehouse/sql` and `catalog`), `instructions:lint`, review checklist.
