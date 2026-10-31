# Backup and restore

> Last updated: 2026-10-31 — P2.09 · Source: blueprint §16.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Consistency boundary:** A backup is taken at a **published generation** boundary: the writer stops publishing new pulls behind a short barrier; `state.sqlite` (online backup API), that generation's DuckDB file and the lake manifest committed up to that generation are saved together; during the backup, the lake files in the manifest are pinned against deletion.
- **Automatic:** Daily local backup (`/data/backups`, retention count 7 by default; the panel's Settings page sets it as `backup.keep` in `state.sqlite`, 1-90, and lists the files of the folder, P2.09). This local backup is "metadata recovery" (on the same disk). For **full recovery**, the lake must also be backed up: `mia backup` takes an incremental lake copy to another disk or to a remote target (the user's S3/B2/rsync target).
- **Manual:** `mia backup --out <file|target>`. Lake (Parquet) + `state.sqlite` + generation DuckDB + manual bindings and model version; the master key is **not included** (it is stored separately).
- **Restore:** `mia restore <file>` → integrity check → if DuckDB is missing or corrupt, rebuild from the lake (`mia rebuild-warehouse`).
- **Rule:** Raw data (the lake) is the source of truth; DuckDB can always be rebuilt (U-04, T-04).
