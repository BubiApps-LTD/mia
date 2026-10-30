# ADR-0019: Repo reading through local shallow clones and ripgrep

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-19 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Rate limit, branch and file size restrictions. See [github](../../integrations/github.md).

## Decision
A local shallow clone + ripgrep for reading repos; GitHub code search is not used.

## Alternatives
Rejected: Code search API.

## Consequences
Search covers every branch and file size the clone holds; GitHub code search limits do not apply.

## Enforcement
`repo:test` (S-04 path safety).
