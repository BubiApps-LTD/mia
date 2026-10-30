# ADR-0017: License AGPL-3.0-only + CLA

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-17 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Protection against closed SaaS; keeps the door open for a paid hosted/enterprise version later. See [overview](../../product/overview.md), [open source](../../product/open-source.md).

## Decision
License AGPL-3.0-only + **CLA** (the dual-licensing right stays with BubiApps).

## Alternatives
Rejected: MIT, Apache-2.0; DCO (makes a commercial license impossible).

## Consequences
Every source file carries an SPDX header; no external PR merges without a signed CLA (M13).

## Enforcement
`spdx:check` (P0.04); `deps:check` rejects AGPL-incompatible licenses; CLA Assistant bot.
