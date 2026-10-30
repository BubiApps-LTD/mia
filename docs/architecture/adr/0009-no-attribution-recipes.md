# ADR-0009: No attribution setup recipes

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-09 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Product owner decision; recipes go stale quickly. See [philosophy](../../product/philosophy.md), [instructions](../../mcp/instructions.md).

## Decision
No attribution setup recipe; the agent suggests one by examining the repo and current sources.

## Alternatives
Rejected: Official code recipes, small packages.

## Consequences
MIA ships no setup recipe for Install Referrer, AdServices or ID matching; server instructions tell the agent to inspect the repo and current official docs instead.

## Enforcement
`instructions:lint` (no fixed recipes, thresholds or decisions in instructions and prompts).
