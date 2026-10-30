# ADR-0006: Single user; no roles, no multi-tenancy

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-06 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Product owner decision. See [scope](../../product/scope.md).

## Decision
Single user; no roles and no multi-tenancy.

## Alternatives
Rejected: Single team with many members, agency workspaces.

## Consequences
Auth, sessions and audit assume one person. Multi-user and agency modes are deferred decisions with explicit triggers.

## Enforcement
Review only.
