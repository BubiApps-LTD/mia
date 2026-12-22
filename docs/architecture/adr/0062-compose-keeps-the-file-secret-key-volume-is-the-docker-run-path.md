# ADR-0062: Compose keeps the file secret; the key volume is the `docker run` path

> Last updated: 2026-12-22 — P21.09 (rewritten: replaces the compose folder mount of the first P21 root-cause fix) · Status: Accepted (autonomous phase decision under the source precedence rule; the owner may revisit it) · Source: P21 review findings P21-R0-1, P21-R2-1, P21-FIX-1 and P21-FIX-3 · Amends the compose part of P21.01 ([spec](../../product/public-readiness-setup-tasks.md#p2101)) · Touches S-01, U-06

## Context
- Before P21 the compose install was: `deploy/compose.yaml` mounts the file `./mia_master_key` (or the file `MIA_MASTER_KEY_FILE` names) as the Docker secret `mia_master_key`. `deploy/install.sh` created that file once (32 random bytes, mode `0400`) in a folder of mode `0700` and handed it to uid 10001; a source checkout created it by hand.
- P21.01 moved the compose key to the volume `mia-keys` and commented the secret out. A `git pull` (or an installer re-run) and the same `docker compose up` then started with an empty `/keys` and without the install's key (P21-R0-1). Since P21 review r1 MIA refuses to start over sealed credentials, so no data is lost, but the upgrade that worked before fails.
- Every repair that kept the volume in the compose file left one upgrade broken: refuse to start; an installer-written `compose.override.yaml` (only installs that re-run `install.sh`); the compose folder mounted as the secret (a legacy folder of mode `0700` that uid 10001 cannot enter, a backup file beside the key, P21-FIX-1). Compose cannot mount a file only when it exists, so no compose file serves both "no key yet" and "the key is this host file". The upgrade test also read the old compose file from git history and failed in a shallow clone (P21-FIX-3).

## Decision
- Each install family keeps one key place.
  - **One-line `docker run`:** the key volume `-v mia-keys:/keys`; MIA generates the key there on the first start (P21.01, unchanged).
  - **Compose (`deploy/compose.yaml`, `deploy/install.sh`):** the file secret `mia_master_key` with `file: ${MIA_MASTER_KEY_FILE:-./mia_master_key}`, as before P21. No `mia-keys` volume in the compose file, no folder mount, no override file. `install.sh` creates the key file once, keeps an existing one and hands it to uid 10001; a source checkout creates it by hand with the documented lines.
- `mia.vault.master.master_key_path`: `MIA_MASTER_KEY_PATH`, else the secret when it exists, else the key volume. A secret path that is a directory stops the start with "not a regular file"; MIA never falls through to the volume and never generates a key then. The guard of P21 review r1 stays: sealed records in `state.sqlite` and no key means no new key, and its message names the compose key file and `-v mia-keys:/keys`.
- `install.sh` names one compose file in every call (`-f "$MIA_DIR/compose.yaml"`), so a `COMPOSE_FILE` in the environment or in `.env` never points it at another stack (P21-R2-1).
- `container:check` keeps accepting either the secret or a volume at `/keys`.

## Alternatives
- **The key volume in the compose file plus a host-key fallback** (the folder mount or an override): rejected above; each variant leaves one legacy upgrade broken.
- **Declare a breaking upgrade step (CHANGELOG and docs only):** every existing install would fail on its next `up` until the operator reads the note.
- **The key volume as the only key place for every install:** existing compose installs would need a manual key move.

## Consequences
- A compose install upgrades with the same command and the same key, because nothing in the compose key handling changed since before P21. A fresh compose install from a source checkout needs a hand-made key file again; `install.sh` makes it.
- The one-line `docker run` needs no key file; its key lives in `mia-keys`, which is backed up apart from `mia-data`.
- Documented key backups keep a name other than `mia_master_key` (`mia_master_key.backup`), so a backup beside `compose.yaml` is never mistaken for the key.

## Enforcement
- `tests/unit/test_compose_key_upgrade.py`: the parsed `deploy/compose.yaml` and the fixture `tests/fixtures/compose_before_p21.yaml` (a byte copy of `main` at `368fda6b`, no git history read) have equal service secrets, top-level secrets and volume names, and no `/keys` mount; a real `docker compose config` in a `0700` folder with the key (and with a `mia_master_key.backup` beside it) resolves the secret to the key file; `MIA_MASTER_KEY_FILE` names a key elsewhere; the installer's `dc()` names one file.
- `tests/unit/test_master_key_upgrade.py`: a secret path that is a directory stops the start and writes nothing to the key volume; the four guard cases.
- `infra/scripts/test_install_sh.py` (`gates:test`): a fresh run makes the `0400` key file and no override; a re-run keeps the key; a folder of the `main` installer upgrades with calls that name only `-f compose.yaml`; `COMPOSE_FILE` is ignored.
- `infra/smoke/run.sh` (`verify:smoke`): the compose stack names the file secret as its key source; the one-line path reuses its key from the volume after `docker rm -f`.
