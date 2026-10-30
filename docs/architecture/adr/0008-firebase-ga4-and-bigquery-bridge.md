# ADR-0008: Firebase via GA4 Data API plus optional BigQuery bridge; no SDK

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-08 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Product owner decision; use without BigQuery. See [ga4](../../connectors/ga4.md), [bigquery bridge](../../connectors/bigquery-bridge.md).

## Decision
Firebase: GA4 Data API (standard) + optional BigQuery bridge (deep); no SDK.

## Alternatives
Rejected: Mandatory BigQuery, a MIA SDK.

## Consequences
Standard mode works without BigQuery but cannot join users; deep mode needs the user's BigQuery export. `meta.capabilities` states what each mode can answer.

## Enforcement
`connector:contract` for C-06/C-07; capability entries checked by tests.
