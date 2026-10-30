# ADR-0021: The project is the main unit; account/project-level connections and bindings

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-21 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Users think in terms of their products; entering account-level keys again wears out both the quota and the user. See [project isolation](../../product/project-isolation.md).

## Decision
The main unit is the project; connections are at account or project level, and projects pick parts of them through assignments; MCP and writes are project-scoped.

## Alternatives
Rejected: Install-level shared sources (no isolation); separate credentials for each source in each project.

## Consequences
`project_id` is derived in models from bindings, never written to raw; MCP data tools and writes are project-scoped; portfolio scope is explicit.

## Enforcement
`isolation:test`, `scn_project_isolation` (query side P3, write side P9).
