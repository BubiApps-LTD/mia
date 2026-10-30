# ADR-0016: CI: self-hosted runners only, `workflow_dispatch` only

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-16 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
The user's machine rules; fork PR security. See [ci](../../development/ci.md), [verification](../../development/verification.md).

## Decision
CI only self-hosted, only `workflow_dispatch`; never a PR trigger in the public repo.

## Alternatives
Rejected: GitHub-hosted runner.

## Consequences
Runner: this machine, labels `[self-hosted, linux, mia-ci]` (decided 2026-10-30), isolated VM before going public. The merge gate is local K2; CI is never a merge gate.

## Enforcement
`ci:guard` (self-hosted literal labels, no hosted fallback) and the trigger check in `invariants:check` (only `workflow_dispatch`/`workflow_call`).
