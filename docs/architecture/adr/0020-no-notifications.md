# ADR-0020: No notifications

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-20 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Product owner decision. See [scope](../../product/scope.md).

## Decision
No notifications.

## Alternatives
Rejected: Telegram/email alerts.

## Consequences
Freshness and errors surface only in the panel, `mia_overview` and `sync_status`.

## Enforcement
Review; `egress:test` allowlist has no messaging hosts.
