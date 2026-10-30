# ADR-0011: MCP prompts are optional method templates

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-11 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
A quick start for the user; consistent with U-01. See [instructions](../../mcp/instructions.md).

## Decision
MCP prompts are optional method templates; they contain no formulas and no thresholds.

## Alternatives
Rejected: No prompts at all.

## Consequences
The six prompts describe which tables and caveats to check, never formulas, thresholds or ready decisions.

## Enforcement
`instructions:lint` over `instructions.md` and `prompts/`.
