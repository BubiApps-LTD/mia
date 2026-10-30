# ADR-0013: Separate read and write credentials

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-13 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Least privilege. See [framework](../../connectors/framework.md), [approval engine](../../writes/approval-engine.md).

## Decision
Read and write credentials are separate; write scope is requested only when it is enabled.

## Alternatives
Rejected: Single credential.

## Consequences
Write scopes are requested and stored only after the user completes "enable writes" for a connection.

## Enforcement
Scenario tests in P9 (no write credential before enablement); `writes:guard`.
