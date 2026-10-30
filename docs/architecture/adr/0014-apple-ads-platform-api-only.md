# ADR-0014: Apple Ads: Platform API 1.0 only

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-14 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
v5 shuts down on 2027-01-26. See [apple ads](../../connectors/apple-ads.md).

## Decision
Only Platform API 1.0 for Apple Ads.

## Alternatives
Rejected: v5 + migration.

## Consequences
No code path for Campaign Management API v5 (shuts down 2027-01-26).

## Enforcement
T-08 API version constant; `deprecations:check`; `egress:test` allowlist has only the Platform API host.
