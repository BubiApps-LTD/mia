# Upgrade and diagnostics

> Last updated: 2026-10-30 — P1.03 · Source: blueprint §16.3, §16.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Upgrade

- New image → version check at startup → automatic pre-upgrade backup (`state.sqlite` + DuckDB) → migrations → if warehouse models changed, rebuild of the affected tables (in the background; the old tables keep serving until the new ones are ready).
- If a migration fails, the pre-upgrade backup is restored and instructions for returning to the previous image version are logged.
- Built so far (P1.03): `state.sqlite` is upgraded to the head revision on startup before serving; each revision is one transaction, so a failure leaves the previous revision intact; a database from a newer image is refused. The pre-upgrade backup and restore arrive with P10.05 ([storage](../data/storage.md#state-database-statesqlite)).
- **Version policy:** SemVer. The raw lake format is versioned (`lake_format_version`); a converter is provided for major versions.

## Diagnostics

`mia doctor` checks the following and produces a shareable report with secrets redacted: disk, memory, clock sync, master key access, DuckDB integrity, source statuses, open ports and bind address.
