# ADR-0021: The project is the main unit; account/project-level connections and bindings

> Last updated: 2026-11-08 — KARAR root cause · Status: Accepted · Blueprint decision D-21 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Users think in terms of their products; entering account-level keys again wears out both the quota and the user. See [project isolation](../../product/project-isolation.md).

## Decision
The main unit is the project; connections are at account or project level, and projects pick parts of them through assignments; MCP and writes are project-scoped.

## Alternatives
Rejected: Install-level shared sources (no isolation); separate credentials for each source in each project.

## Consequences
`project_id` is derived in models from bindings, never written to raw; MCP data tools and writes are project-scoped; portfolio scope is explicit.

Deleting a project (P12.17, owner decision KR9, 2026-11-08) is a full delete: the project and every project row in `state.sqlite`, its proposal history and audit and its project-level connections included, leave, and its warehouse rows drop out at the next warehouse run, the data of its own connections' lake accounts included (KARAR review r1: their pulls up to the deletion are left out of every build; KARAR review r2: a compaction file that merged such a pull with a later one serves only the later pull's rows, a pull still running at the deletion writes nothing, and the accounts its connections' credentials name count as its own, so lakes pulled before revision 0023 recorded accounts lose them too; KARAR root cause: an account and its parts `<account>:<part>` are one family (`mia.lake.accounts`), so a deleted account takes the pulls of its parts with it, such as GA4 agent reports `<property>:<report_def_id>` whose ids no credential, binding or record names, and a part a remaining connection holds keeps its account); only raw lake files stay (U-04).

## Enforcement
`isolation:test`, `scn_project_isolation` (query side P3, write side P9).
