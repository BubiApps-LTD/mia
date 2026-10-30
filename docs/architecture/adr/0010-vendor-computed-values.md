# ADR-0010: Source-computed values stored raw with `vendor_computed`

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-10 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Source data is stored, but it does not count as a MIA computation. See [philosophy](../../product/philosophy.md), [core tables](../../data/core-tables.md).

## Decision
Values that a source computes itself are presented raw with the `vendor_computed` label.

## Alternatives
Rejected: Not ingesting them at all.

## Consequences
RevenueCat Charts, Adapty analytics, Tenjin cohorts and similar are ingested but never merged, corrected or recomputed by MIA.

## Enforcement
`metrics:guard` allows such columns only when the catalog marks them `vendor_computed`; `catalog:check`.
