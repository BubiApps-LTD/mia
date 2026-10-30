# ADR-0012: DuckDB encryption optional; disk encryption recommended

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-12 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
Parquet is not encrypted; performance. See [secrets](../../security/secrets.md).

## Decision
DuckDB encryption is optional; disk encryption is recommended.

## Alternatives
Rejected: Mandatory encryption.

## Consequences
Parquet lake files are not encrypted by DuckDB; docs recommend LUKS/FileVault. DuckDB encryption is not NIST compliant yet.

## Enforcement
Configuration test for the optional `ENCRYPTION_KEY` attach path.
