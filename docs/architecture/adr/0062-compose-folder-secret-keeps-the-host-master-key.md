# ADR-0062: `deploy/compose.yaml` mounts its own folder as the key secret, so a host master key survives a plain upgrade

> Last updated: 2026-12-22 — P21 root cause · Status: Accepted (autonomous phase decision under the source precedence rule; the owner may revisit it) · Source: P21 review findings P21-R0-1 and P21-R2-1 · Amends the compose part of P21.01 ([spec](../../product/public-readiness-setup-tasks.md#p2101): "the file secret stays as a documented, commented alternative") · Touches S-01, U-06

## Context
- Before P21.01 the README install was: clone, `cd mia/deploy`, create `./mia_master_key` (owner 10001, mode `0400`), `docker compose up -d --build --wait`. `deploy/compose.yaml` mounted that file as the secret `mia_master_key`.
- P21.01 moved the default key to the volume `mia-keys` and commented the secret out. A checkout that runs `git pull` and the same `docker compose up` then starts with an empty `/keys` and without its key. Since P21 review r1, MIA refuses to start over sealed credentials, so no data is lost, but the upgrade that worked before fails.
- Compose cannot mount a file only when it exists. A file secret whose file is missing fails `docker compose up` ("bind source path does not exist"), and a short bind mount of a missing path makes a root-owned directory on the host. The two earlier fixes (refuse to start, then the `compose.override.yaml` that `install.sh` writes) covered only installs that run `install.sh`.
- A secret's source may be a directory. Compose then bind-mounts the directory read-only at `/run/secrets/<name>`, and the folder of `compose.yaml` always exists.

## Decision
- `deploy/compose.yaml` keeps the key volume `mia-keys:/keys` and also mounts the secret `mia_master_key` with `file: ${MIA_MASTER_KEY_FILE:-.}`. When the variable is not set, the secret is the compose folder. When it is set, the secret is the named key file, mounted as the file itself, as before P21.01.
- `mia.vault.master.master_key_path`: when `/run/secrets/mia_master_key` is a directory, its file `mia_master_key` is the key if that file exists. The key volume is used when the folder has no such file, or when uid 10001 cannot enter the folder (`install.sh` makes its folder `0700`, and its host key comes in through `compose.override.yaml`). A key file in the folder that MIA cannot read stops startup, so MIA never generates a second key beside an existing one. The location is reported as the secret file.
- Documented key backups never use the name `mia_master_key`, because a backup by that name in `deploy/` would become the next start's key (`tests/unit/test_key_backup_docs.py`).
- `install.sh` names its compose files in every call (`-f compose.yaml`, plus `-f compose.override.yaml` when it exists), so a `COMPOSE_FILE` in the environment or in `.env` never points it at another stack (P21-R2-1).

## Alternatives
- **Declare a breaking upgrade step (CHANGELOG and docs only):** every checkout install would fail on its next `docker compose up` until the operator reads the note. A refusal that fails closed is still an outage.
- **Restore the file secret as the only default:** fresh installs would again need a hand-made key, which P21.01 removed.
- **Commit a `deploy/compose.override.yaml` with the secret:** a fresh checkout has no key file, so its first `up` would fail.
- **A bind mount of `./mia_master_key`:** a fresh install would get a root-owned directory of that name on the host.

## Consequences
- The container sees the compose folder read-only at `/run/secrets/mia_master_key`: `compose.yaml`, `Caddyfile`, `.env` and the key file, if present. These are files the operator already gave to this one container. Nothing there is writable, and `/data` is unchanged (U-06). A folder the operator wants hidden from the container can be closed to uid 10001 (`chmod 0700`); MIA then uses the key volume, or `MIA_MASTER_KEY_FILE` names the key.
- A `mia_master_key` file beside `compose.yaml` wins over the key volume, as the secret always did (P21.01 (d)). The README backup line writes `mia_master_key.backup`.
- `mia rotate-key` treats the folder key as a mounted secret: it stages the new key with `--new-key-file`, and the operator copies it over the host file.

## Enforcement
- `tests/unit/test_p21_open_findings_repro.py`: a real `docker compose config` of the pre-P21.01 checkout (`./mia_master_key` beside `compose.yaml`) after the new `compose.yaml` still mounts the secret `mia_master_key`; the installer's `dc()` resolves to MIA's service while `COMPOSE_FILE` names another stack.
- `tests/unit/test_master_key_upgrade.py`: the folder key is the key (location secret file, nothing written to the volume); a folder without it, or closed to the user, falls back to the volume; an unreadable folder key stops the start.
- `tests/unit/test_key_backup_docs.py`: no documented key backup is named `mia_master_key`. `infra/scripts/test_install_sh.py` (`gates:test`): every installer compose call names `-f compose.yaml`, with an ambient `COMPOSE_FILE` in the environment and in `.env`. `container:check` keeps accepting the secret or the key volume.
