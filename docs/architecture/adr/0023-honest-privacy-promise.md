# ADR-0023: Honest privacy promise and per-field `mcp_exposure`

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-23 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
A cloud agent sees query results; platform terms may restrict onward sharing. See [overview](../../product/overview.md), [core tables](../../data/core-tables.md).

## Decision
The privacy promise was made honest as "MIA sends data to no one; the user chooses what goes to the agent's LLM provider"; per-field `mcp_exposure`; erasure exception.

## Alternatives
Rejected: "No data goes to any third party" (would be false); collecting restricted data in MIA and serving summaries (violates U-01).

## Consequences
MIA itself sends data to no one; what reaches the agent's LLM provider is the user's choice, controlled per field (`show`/`hash`/`hide`); personal data can be erased (V-01 exception). Defaults follow the legal review (M12).

## Enforcement
`isolation:test` + `secrets:test` extensions (S-10), `erasure:test`.
