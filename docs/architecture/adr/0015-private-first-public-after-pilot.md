# ADR-0015: Private repo first; public after pilot acceptance

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-15 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
A strong first impression. See [open source](../../product/open-source.md).

## Decision
Private repo first; public after pilot acceptance.

## Alternatives
Rejected: Public from the first commit.

## Consequences
Visibility flips only in P12 after M07; CI runner moves to an isolated VM before that (M14).

## Enforcement
Manual tasks M07 and M14 gate P12.10.
