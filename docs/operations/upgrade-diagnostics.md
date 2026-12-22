# Upgrade and diagnostics

> Last updated: 2026-12-22 — P21 root cause (the compose folder secret keeps the host key on a plain upgrade, ADR-0062); 2026-12-22 — P21 review r2 (the host-key override is compose.override.yaml, which a plain `docker compose up` loads); 2026-12-22 — P21 review r1 (no new master key over saved credentials); 2026-12-10 — P17.28 (`system_doctor`); 2026-12-09 — P14.29 · Source: blueprint §16.3, §16.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Upgrade

- New image → version check at startup → automatic pre-upgrade backup (`state.sqlite` + DuckDB) → migrations → if warehouse models changed, rebuild of the affected tables (in the background; the old tables keep serving until the new ones are ready).
- If a migration fails, the pre-upgrade backup is restored and instructions for returning to the previous image version are logged.
- Built so far (P1.03): `state.sqlite` is upgraded to the head revision on startup before serving; each revision is one transaction, so a failure leaves the previous revision intact; a database from a newer image is refused. The pre-upgrade backup and restore arrive with P10.05 ([storage](../data/storage.md#state-database-statesqlite)).
- **Version policy:** SemVer. The raw lake format is versioned (`lake_format_version`); a converter is provided for major versions.
- **Built (P10.06, `backend/mia/upgrade.py`):** `prepare_startup` runs at service startup (before `state.sqlite` opens) and in `mia init`:
  1. **Lake format:** `lake/_format.json` holds `lake_format_version` (now 1; a lake without the file is format 1 and gets it). A newer format stops startup; an older one is converted step by step by the converters of `CONVERTERS` after the pre-upgrade backup. Backups carry the file and record the format; `mia restore` refuses a backup whose lake format is newer than the running version's.
  2. **Version check:** the version that last finished a startup (`system.version` in `state.sqlite`), the schema revision and the lake format against this image. A fresh folder, or one at the head revision with no recorded version, is no upgrade.
  3. **Pre-upgrade backup:** when the revision is behind, the recorded version differs or the lake format is older, a local backup (`state.sqlite`, the published generation, the lake records; [backup](backup-restore.md)) goes to `<data dir>/backups` first. Migrations never change the lake (U-04).
  4. **Migrations** to the head revision. On a failure `state.sqlite` is put back from the pre-upgrade backup, startup stops, and the error (also logged) names the image to return to (`ghcr.io/bubiapps-ltd/mia:<previous version>`) and the backup for `mia restore`.
  5. `system.version` and `system.last_upgrade` (from, to, revisions, backup name) are recorded; the panel's About shows the last upgrade and the lake format.
- **Background model rebuild:** every publish records the SHA-256 of the warehouse models that built it (`warehouse.models`). When a started service finds another digest, it rebuilds from the lake in the background (`refresh_warehouse`); the old generation serves until the new one's pointer switch.
- **Rollback:** stop the container, set the image back to the previous version and start it on the same data folder. If the new version migrated `state.sqlite`, the previous image refuses the newer revision: run `mia restore <the pre-upgrade backup>` with the previous image first (the lake is never changed by an upgrade, so the local backup is enough). Daily retention (`backup.keep`) never deletes the pre-upgrade backup `system.last_upgrade` names; it becomes an ordinary backup only when a later upgrade records another.
- **Master key on upgrade (P21 review r1 and r2, `mia.vault.master.load_master_key(state_file=…)`):** a compose install made before P21.01 keeps its key as the host file `mia_master_key`, mounted as the Docker secret. The new `deploy/compose.yaml` keeps it with no step (P21 root cause, [ADR-0062](../architecture/adr/0062-compose-folder-secret-keeps-the-host-master-key.md)): besides the key volume `mia-keys` it mounts its own folder read-only as the secret `mia_master_key`, and MIA reads the file `mia_master_key` there when it exists, so `git pull` and the same `docker compose up -d --build --wait` in `deploy/` start with the install's key. A start that still finds no key (the folder closed to uid 10001, or the key kept elsewhere without `MIA_MASTER_KEY_FILE`) is caught as follows. When `state.sqlite` holds sealed vault records (saved credentials), the service start and `mia init` never generate a new key: startup stops with "no master key at …, but the data folder holds credentials sealed with mk_…" and nothing is written to the key volume. Re-running `deploy/install.sh`, the upgrade path, finds `mia_master_key` next to `compose.yaml` and writes `compose.override.yaml` with the secret; Compose loads that file by itself, so every later plain `docker compose up` in the folder mounts the key too (P21 review r2). An operator's own `compose.override.yaml` is never overwritten: when it lacks the secret, the script stops and asks to add it. Without the script, when uid 10001 cannot enter the folder (a `0700` folder), put this `compose.override.yaml` next to `compose.yaml`, or set `MIA_MASTER_KEY_FILE` to the key file:

  ```yaml
  services:
    mia:
      secrets:
        - mia_master_key
  secrets:
    mia_master_key:
      file: ${MIA_MASTER_KEY_FILE:-./mia_master_key}
  ```

  A data folder without sealed records still gets a new key on first start. Tests: `tests/unit/test_master_key_upgrade.py`, `tests/unit/test_p21_open_findings_repro.py` (a real `docker compose config` of the old checkout after the new `compose.yaml`), `infra/scripts/test_install_sh.py`.
- **Update check (opt-in, U-05):** off by default (`updates.check`). When on, the service asks once a day (checked hourly) for the newest release: one `GET https://api.github.com/repos/BubiApps-LTD/mia/releases/latest` through the allowlisted base client (`mia.connectors.base.releases`, allowlist `api.github.com`, every redirect hop checked, SSRF policy, body cap), with no version, instance id or credential in the request. The answer (`updates.latest`: newest version, newer or not, release page, or the error) shows on the panel's Settings page. MIA never updates itself.
- Tests: `tests/scenarios/test_scn_backup_restore_upgrade.py` (J-10), `tests/unit/test_upgrade.py`, `tests/gates/test_egress.py` (update check section).

## Diagnostics

`mia doctor` checks the following and produces a shareable report with secrets redacted: disk, memory, clock sync, master key access, DuckDB integrity, source statuses, the built-in ECB rates, open ports and bind address.

Built so far (P1.14, `backend/mia/doctor.py`): `mia doctor [--json] [--data-dir] [--key-file]` prints one line per check with a status (`ok`, `info`, `warn`, `fail`) and exits 1 when any check fails. The header and the JSON `build` field carry the build identity (`mia.build.build_id`, P14.05) next to the version. The doctor only reads: it never generates a master key, never creates or migrates `state.sqlite` and opens `mia.duckdb` read-only (a lock held by the writer is reported, not an error).

| Check | What it reads | Fails when |
|---|---|---|
| disk | free space of the data folder; the layout folders | the folder is missing or less than 1 GiB is free (missing layout folders only warn: the service start creates them, so on a running service a missing one is damage; hint 'restart the service or run `mia init`') |
| memory | `/proc/meminfo`, cgroup `memory.max` | never (warns below 512 MiB available) |
| clock sync | the kernel clock status (`adjtimex`, read-only; no time server is asked, U-05) | never (warns when unsynchronised) |
| master key | the key file or `MIA_MASTER_KEY`; opens every stored credential | the key is missing or malformed, or a stored credential does not open with it |
| state database | `PRAGMA quick_check`, current vs head revision | the file is missing or damaged (an old revision only warns) |
| duckdb | `mia.duckdb` read-only | the file exists but cannot be opened |
| sources | job counts per source and status, open gaps (`state.sqlite`) | never (warns on failed jobs) |
| ECB exchange rates | the built-in `builtin-ecb-fx` connection (P14.06): demo or not added yet (info), held (hold kind only) or never pulled (warn), else its last finished pull | never |
| ports | listening sockets from `/proc/net/tcp{,6}` | never (reports where 8790 is bound) |

Over MCP (P17.28): `system_doctor` (scope `admin`, all-projects token, read-only) returns the same report as `mia doctor --json` (`mia.manage.ops.doctor_report`), run in the service process; the detail texts are served escaped and marked untrusted.

Every stored credential is opened once so that the redactor knows it, and the whole report passes the redactor before it is printed ([secrets](../security/secrets.md)). `mia init` prepares a data folder idempotently: the layout folders of the [directory layout](../architecture/overview.md#directory-layout-data-volume) (`0700`), the master key on first start and `state.sqlite` at the head revision. The service start creates the same layout folders (`datadir.ensure_layout`, P14.29), because a compose install never runs `mia init`. `verify:smoke` runs `mia doctor` first, requires an OK disk check from the compose start alone, then runs `mia init` through `docker exec`.
