# ADR-0007: Chat only through MCP; no LLM in the panel

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-07 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Product owner decision. See [scope](../../product/scope.md).

## Decision
Chat only through MCP; no LLM in the panel.

## Alternatives
Rejected: BYO-key chat in the panel.

## Consequences
The panel never embeds a model or chat; every analysis happens in the user's own agent.

## Enforcement
Review; `deps:check` flags LLM SDKs in panel/backend dependencies.
