# Upgrade and diagnostics

> Last updated: 2026-10-30 — P1.14 · Source: blueprint §16.3, §16.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Upgrade

- New image → version check at startup → automatic pre-upgrade backup (`state.sqlite` + DuckDB) → migrations → if warehouse models changed, rebuild of the affected tables (in the background; the old tables keep serving until the new ones are ready).
- If a migration fails, the pre-upgrade backup is restored and instructions for returning to the previous image version are logged.
- Built so far (P1.03): `state.sqlite` is upgraded to the head revision on startup before serving; each revision is one transaction, so a failure leaves the previous revision intact; a database from a newer image is refused. The pre-upgrade backup and restore arrive with P10.05 ([storage](../data/storage.md#state-database-statesqlite)).
- **Version policy:** SemVer. The raw lake format is versioned (`lake_format_version`); a converter is provided for major versions.

## Diagnostics

`mia doctor` checks the following and produces a shareable report with secrets redacted: disk, memory, clock sync, master key access, DuckDB integrity, source statuses, open ports and bind address.

Built so far (P1.14, `backend/mia/doctor.py`): `mia doctor [--json] [--data-dir] [--key-file]` prints one line per check with a status (`ok`, `info`, `warn`, `fail`) and exits 1 when any check fails. The doctor only reads: it never generates a master key, never creates or migrates `state.sqlite` and opens `mia.duckdb` read-only (a lock held by the writer is reported, not an error).

| Check | What it reads | Fails when |
|---|---|---|
| disk | free space of the data folder; the layout folders | the folder is missing or less than 1 GiB is free (missing layout folders only warn) |
| memory | `/proc/meminfo`, cgroup `memory.max` | never (warns below 512 MiB available) |
| clock sync | the kernel clock status (`adjtimex`, read-only; no time server is asked, U-05) | never (warns when unsynchronised) |
| master key | the key file or `MIA_MASTER_KEY`; opens every stored credential | the key is missing or malformed, or a stored credential does not open with it |
| state database | `PRAGMA quick_check`, current vs head revision | the file is missing or damaged (an old revision only warns) |
| duckdb | `mia.duckdb` read-only | the file exists but cannot be opened |
| sources | job counts per source and status, open gaps (`state.sqlite`) | never (warns on failed jobs) |
| ports | listening sockets from `/proc/net/tcp{,6}` | never (reports where 8790 is bound) |

Every stored credential is opened once so that the redactor knows it, and the whole report passes the redactor before it is printed ([secrets](../security/secrets.md)). `mia init` prepares a data folder idempotently: the layout folders of the [directory layout](../architecture/overview.md#directory-layout-data-volume) (`0700`), the master key on first start and `state.sqlite` at the head revision. `verify:smoke` runs both through `docker exec`.
