---
title: Backup and upgrade
description: Back up MIA, restore it, upgrade it and check an installation with mia doctor.
---

All commands run inside the container: `docker exec mia mia <command>`.

## What to back up

- **The master key** (`mia_master_key` next to `compose.yaml`). It is never inside a backup. Keep a copy somewhere other than the server.
- **The data volume** through `mia backup`. The raw lake (Parquet) is the source of truth; the DuckDB warehouse can always be rebuilt from it.

## Backups

- **Daily, automatic:** a local backup in `/data/backups` of `state.sqlite`, the published warehouse generation and the lake records, without the Parquet files. The newest 7 are kept (panel → Settings). This protects your settings, not against losing the disk.
- **Full archive:** `mia backup --out /path/backup.tar` adds every lake file.
- **Incremental to another disk:** `mia backup --out /mnt/other-disk/mia` copies only the lake files missing there (checked by SHA-256) and writes an archive next to them. Point it at another disk or a mounted remote (NFS, SSHFS, an rclone mount of S3/B2, a folder you sync with rsync). MIA itself opens no network connection for a backup.

A backup is taken at a consistent point: new pulls wait behind a short barrier while the snapshot is made.

## Restore

Stop the service, then `mia restore <archive or folder> [--lake DIR]`. MIA checks every file's SHA-256 and the database integrity before changing anything, adds missing lake files (it never overwrites or deletes raw data), restores the state and rebuilds the warehouse from the lake when needed. People erased with `mia purge` stay erased after a restore.

## Upgrade

Run the installer again, or set the new image and `docker compose up -d`. At startup the new version takes a pre-upgrade backup, migrates the state database and, if the warehouse models changed, rebuilds them in the background while the old data keeps serving. If a migration fails, the state is put back and the log names the previous image to return to.

**Rollback:** stop the container, set the previous image and start it on the same data. If the new version already migrated the state, first run `mia restore <the pre-upgrade backup>` with the previous image; upgrades never change the lake.

MIA never updates itself. An optional update check (off by default) asks GitHub once a day for the newest release and shows it in the panel; it sends no version or instance id.

## Diagnostics

`mia doctor` checks disk, memory, clock sync, the master key, the state database, the warehouse, source statuses and listening ports, and prints a report with every secret redacted, ready to paste into an issue. `mia doctor --json` gives the same as JSON.
