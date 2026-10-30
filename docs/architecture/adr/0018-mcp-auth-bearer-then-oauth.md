# ADR-0018: MCP auth: bearer first, OAuth 2.1 + CIMD later

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-18 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Local clients right away; claude.ai and ChatGPT later. See [server](../../mcp/server.md).

## Decision
MCP authentication: bearer (P3) + OAuth 2.1 / CIMD (P10).

## Alternatives
Rejected: Bearer only.

## Consequences
Local clients use bearer tokens from P3; claude.ai and ChatGPT use OAuth 2.1 from P10. No configuration exposes MCP without auth (S-03).

## Enforcement
`mcp:conformance` (unauthenticated → 401), `oauth:test`, `scn_oauth_remote_client`.
