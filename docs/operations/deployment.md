# Deployment

> Last updated: 2026-12-26 — P24.78 pre-merge review (the unreadable-key line names the file in words, with no command, path guess or image name; the commands per install are here); 2026-12-25 — P25.39 (the key backup goes to the home folder); 2026-12-25 — P24.95 (the throwaway demo banner names the mia-demo container and server); 2026-12-25 — P25.26 (tested environments: Linux tested, macOS and WSL2 not yet; the measured build time); 2026-12-25 — P25.25 (today's path builds `mia:local` and runs it on the key volume with no key file or `sudo`; the taken-port line; the throwaway demo on today's build; hardened compose from a checkout); 2026-12-25 — P24.76 (the key-volume fix is described without an inline `docker run` line, install-paths rule); 2026-12-25 — P24.78 (failure cases: an unreadable master key stops MIA with one line and the chown to run); 2026-12-23 — P25.11 (`mia setup-token` prints the Cursor, Gemini CLI and VS Code lines); 2026-12-23 — P21.14 (the CDPATH test resolves its temp folder); 2026-12-22 — P20.18 (an exported empty `MIA_PORT` counts as no port given: the free-port search runs and `.env` is read); 2026-12-22 — P21.13 (a relative `MIA_DIR` resolves to one folder under an exported `CDPATH`); 2026-12-22 — P21.12 (the printed backup command shell-quotes the key path: a `'` is written `'\''`); 2026-12-22 — P20.17 (the installer takes the port from `docker compose config` and parses no `.env`); 2026-12-22 — P21 root cause (the installer reads the key path back from compose's escaped YAML: `$$` is `$`, `''` is `'`; a path with a control character or line break stops it); 2026-12-22 — P21 review r2 (the key is the secret file compose resolves; concurrent backup refreshes use their own temporary file); 2026-12-22 — P21 review r1 (the installer keeps a configured `MIA_MASTER_KEY_FILE` as the key; the printed backup command never truncates an old copy); 2026-12-22 — P21.09 (compose keeps the file secret, the key volume is the `docker run` path, ADR-0062; the installer makes the key file again and names one compose file); 2026-12-22 — P21 review r2 (the host-key override is compose.override.yaml); 2026-12-22 — P21.07 (install paths: build from source, pinned one-liner, hardened compose, throwaway demo, trust boundary; the installer makes no host key); 2026-12-22 — P21.02 (the first-start banner, `MIA_TRY`); 2026-12-22 — P20 review r2 (a quoted `.env` value spanning lines is not read as assignments); 2026-12-21 — P20 review r1 (the installer reads `.env` as compose does); 2026-12-21 — P20.09 (the installer prints the published port); 2026-12-21 — P16.14 (the log never holds a setup token); 2026-12-21 — P20.03 (`MIA_LOCAL_URL`, `MIA_PORT`, `container_name: mia`); 2026-11-27 — P11.48 · Source: blueprint §16.1 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Install paths

Every path below keeps MIA on `127.0.0.1`; for another machine see [remote access](remote-access.md). **Trust boundary:** an agent whose shell can run `docker` on the MIA host is an administrator of MIA ([threat model](../security/threat-model.md#trust-boundary)); the `agent-header` client lines rely on that.

### Build from source (today)

No release image is published yet (M19: `CHANGELOG.md` holds only `## [Unreleased]`), so today's path builds the image from a checkout and runs it on the key volume. There is no key file to make and no `sudo`: MIA creates its master key on the `mia-keys` volume at its first start ([P21.01](../security/secrets.md)).

```bash
git clone https://github.com/BubiApps-LTD/mia.git && cd mia
docker build -t mia:local .
docker run -d --name mia --restart unless-stopped \
  -p 127.0.0.1:8790:8790 \
  -v mia-data:/data -v mia-keys:/keys \
  mia:local
docker logs mia
```

`docker logs mia` shows the first-start banner with the panel address and the client lines; if it is not there yet, MIA is still starting, so run it again. Port `8790` taken? Change both places in the `docker run` line: `-p 127.0.0.1:8797:8790 -e MIA_LOCAL_URL=http://127.0.0.1:8797`; the banner then names your port. `docker rm -f mia` and the same line again reuse the key and the data.

Back up the key apart from the data; without it, saved keys cannot be opened ([secrets](../security/secrets.md)):

```bash
(umask 077 && touch ~/mia_master_key.backup \
  && chmod 600 ~/mia_master_key.backup \
  && docker exec mia cat /keys/mia_master_key > ~/mia_master_key.backup)
```

This line has no `read_only`, `cap_drop` or ulimits; for those use compose. Another host port: change the `-p` port and add `-e MIA_LOCAL_URL=http://127.0.0.1:<port>` together.

**Throwaway demo (today).** To try MIA on the demo data without touching an install, beside it on port `8791`. It runs in the foreground; Ctrl-C (or `docker stop mia-demo`) removes the container and both anonymous volumes with it:

```bash
docker run --rm --name mia-demo -p 127.0.0.1:8791:8790 \
  -e MIA_LOCAL_URL=http://127.0.0.1:8791 \
  -v /data -v /keys -e MIA_TRY=demo mia:local
```

`MIA_TRY=demo` only makes the banner say `Then tell your agent: "Set up MIA with the demo data."` (P21.02). Its banner names this container and server in every line (P24.95): `docker exec mia-demo agent-header`, `claude mcp add-json mia-demo ...`, `[mcp_servers.mia-demo]` and `docker exec mia-demo mia setup-token`, so a line pasted beside a real install neither mints a token on `mia` nor replaces its client entry. A real install starts clean, and MIA has no "remove demo data": raw data is never deleted (U-04), so demo data loaded into a real install stays there. Try the demo here, then install for real.

### Hardened compose from a checkout (today)

`deploy/compose.yaml` builds the same image from the checkout and runs it as a non-root user with a read-only root, no capabilities and the key as a file secret:

```bash
cd mia/deploy
head -c 32 /dev/urandom > mia_master_key && chmod 0400 mia_master_key
sudo chown 10001:10001 mia_master_key   # the container reads it as uid 10001
docker compose up -d --build --wait
docker logs mia
```

The key file is the compose key place: `deploy/compose.yaml` mounts it as the Docker secret `mia_master_key` ([ADR-0062](../architecture/adr/0062-compose-keeps-the-file-secret-key-volume-is-the-docker-run-path.md)); back it up somewhere other than this server. The `chown` needs `sudo`; without it, use the key-volume path above, which needs none.

The build tags the image with the compose default `ghcr.io/bubiapps-ltd/mia:<version>` on this machine, so the lines below also work here after it.

### After the first release

The image tag is `[project].version` of `backend/pyproject.toml`, never `latest` (`infra/scripts/test_install_paths.py` and `container:check` hold the docs, `deploy/compose.yaml` and `deploy/install.sh` to it).

**One line (After the first release).** The line above with the published image in place of `mia:local`; the same two named volumes: `mia-data` for the data, `mia-keys` for the master key MIA creates on its first start.

```bash
docker run -d --name mia --restart unless-stopped \
  -p 127.0.0.1:8790:8790 \
  -v mia-data:/data -v mia-keys:/keys \
  ghcr.io/bubiapps-ltd/mia:0.0.0
```

**Hardened compose (After the first release).** `deploy/compose.yaml`: non-root user, read-only root, `cap_drop: ALL`, `no-new-privileges`, the open-file limit, log rotation, the pinned image default, the file secret `mia_master_key` and `container_name: mia` (details below). In a folder holding that file and the key file `mia_master_key`:

```bash
docker compose up -d --wait
```

`deploy/install.sh` (below) is this path in one command.

**Throwaway demo (After the first release).** The demo line with the published image:

```bash
docker run --rm --name mia-demo -p 127.0.0.1:8790:8790 \
  -v /data -v /keys -e MIA_TRY=demo \
  ghcr.io/bubiapps-ltd/mia:0.0.0
```

## Failure cases

### Container mia is unhealthy

`docker logs mia` shows why. A master key file the container user (uid 10001) cannot read stops MIA before anything else with exactly one line, exit code 78 and no traceback (P24.78), for example on a compose install:

```text
MIA cannot start: it runs as uid 10001 and cannot read the master key file /run/secrets/mia_master_key (owner uid 1000, mode 0400). It is the key file compose mounts: mia_master_key beside compose.yaml, or the file MIA_MASTER_KEY_FILE names. On the host, make uid 10001 the owner of that file: with sudo, or as root in a throwaway container of the image you run MIA with. MIA starts on its next restart.
```

- **Fix:** make uid 10001 the owner of the key file. MIA knows only the path inside the container, so the line names the file in words and prints no command. **Compose:** `sudo chown 10001:10001 mia_master_key` in the folder of `compose.yaml`; when `MIA_MASTER_KEY_FILE` (environment or `.env`) names another file, give that path instead. `docker compose config` shows the path compose really mounts, under `secrets`. Without `sudo`, run the same `chown` as root in a throwaway container of the image you run MIA with (`docker inspect mia` shows its name; a source build has its own tag), with the key file bind-mounted by `--mount type=bind`, which stops on a missing source where `-v` creates an empty folder. **Key volume:** the same throwaway container with the volume you mount at `/keys` (`mia-keys` in the lines above) and the path `/keys/mia_master_key`. **`MIA_MASTER_KEY_PATH` or `--key-file`:** the line shows the path as MIA sees it; on the host, change the file you mount there.
- **Restart:** `restart: unless-stopped` stays; each restart repeats the same line, and the first restart after the chown starts MIA with no further command. `mia doctor` and `system_doctor` show the same line on their master key row.
- A malformed key, a directory or a symbolic link at the key path stops startup with its own message from the vault (see [secrets](../security/secrets.md)).

## Reference

- **Image:** `ghcr.io/bubiapps-ltd/mia:<semver>` (multi-arch: amd64, arm64). Target size < 600 MB ([ADR-0028](../architecture/adr/0028-pyarrow-and-600-mb-image-limit.md)). Cosign signature and SBOM, built by the maintainer-dispatched [release workflow](../product/open-source.md#release-workflow) (P12.04).
- **Compose file** (`deploy/compose.yaml` in the repo):
  - `mia` service with `container_name: mia` (so `docker exec mia …`, e.g. `mia reset-password` and `mia rotate-key`, works on a compose install, P20.03); volume `mia-data:/data`; secret `mia_master_key`, the same as before P21, so an install upgrades with the same command and the same key (P21.09, [ADR-0062](../architecture/adr/0062-compose-keeps-the-file-secret-key-volume-is-the-docker-run-path.md): the key volume `mia-keys` is the one-line `docker run` path only); port `127.0.0.1:${MIA_PORT:-8790}:8790`; `read_only: true`, `tmpfs: /tmp`, `user: 10001`, `security_opt: no-new-privileges`.
  - `cap_drop: [ALL]`; the secret file is `${MIA_MASTER_KEY_FILE:-./mia_master_key}` next to the compose file (`deploy/.gitignore` keeps it out of git); a secret path that is a directory stops the start; `container:check` requires either the secret or a volume at `/keys` and fails on a key mount or `MIA_MASTER_KEY_PATH` inside `/data`. One-line start without compose: the [key-volume line](#build-from-source-today) (pinned after the first release); re-creating the container with the same line reuses the key, and the [throwaway demo](#build-from-source-today) line leaves nothing behind (`verify:smoke` checks all three). Without a volume at `/keys` and without the secret, startup stops and names the fix; `MIA_IMAGE` overrides the image (local builds use `mia:dev`).
  - `ulimits: nofile: {soft: 65536, hard: 65536}` (P11.29): DuckDB scans every Parquet file of a raw stream at once, and the usual soft limit of 1,024 failed every rebuild on the pilot's lake of about 13,000 Play pull files ("Too many open files"). At startup `mia.runtime.raise_nofile()` lifts the soft limit to the hard one (at most 1,048,576; no privilege needed, so the non-root user and `cap_drop: [ALL]` stay), in `create_app` before the query worker starts (it inherits the limit) and again in the worker's `main()`. When the hard limit is below 65,536 the writer logs a warning and Settings → About shows it. `container:check` requires the key; `verify:smoke` checks the writer's and the query worker's soft limit in the container.
  - **Log rotation and stderr format (P11.48):** `logging: {driver: json-file, options: {max-size: "10m", max-file: "5"}}` caps container logs at 50 MB even on a host with no Docker daemon `log-opts`; `container:check` requires it. At startup `create_app` calls `mia.panel_api.logs.configure_logging()`, which quiets `httpx` and `httpcore` to `WARNING` and attaches a stderr handler with `UtcFormatter` (`YYYY-MM-DDTHH:MM:SS.mmmZ LEVEL logger: message`) on an unconfigured root logger so `docker logs` carries ISO UTC timestamps, levels and logger names.
  - S-07 is enforced by `container:check`; the live check (P0.05) showed uid 10001, read-only `/` and `/app`, writable `/data` and `/tmp`, `NoNewPrivs: 1`, no effective capabilities, healthy `/healthz`.
  - Plain Compose bind-mounts file secrets with the host owner and mode, so a `0400` key file must be owned by uid 10001 on the host to be readable inside the container (`sudo chown 10001:10001 mia_master_key`; `install.sh` does it). The key volume of the one-line path needs none of this.
  - `public` profile (P10.04): a `caddy` service with automatic HTTPS for `MIA_DOMAIN`, configured by `deploy/Caddyfile`; `docker compose --profile public up -d` starts it, a plain `up` starts `mia` alone. Guides for Caddy, Cloudflare Tunnel and Tailscale Funnel: [remote access](remote-access.md).
  - **Host port (P20.03):** the container always listens on 8790; `MIA_LOCAL_URL` (default `http://127.0.0.1:8790`) is the host-side address of the panel and `/mcp`, so every human-page link, client line, the 421 hint, `setup_status.panel_url`, the doctor's exposure line and Settings → General ("On this server", read-only; `settings_get` `public_url.local_url`) name the port you really open. To move the port on compose, set `MIA_PORT` (the compose file passes `MIA_LOCAL_URL: http://127.0.0.1:${MIA_PORT:-8790}`); with `docker run`, change the `-p 127.0.0.1:<port>:8790` port and `-e MIA_LOCAL_URL=http://127.0.0.1:<port>` together. Only plain `http` on `127.0.0.1`, `localhost` or `[::1]` with a port 1–65535 and no path is accepted; anything else stops startup ("MIA_LOCAL_URL must be http://127.0.0.1:<port> …", S-09: remote access uses the public URL over HTTPS). `container:check` requires `container_name: mia` and a `MIA_LOCAL_URL` equal to the published host port.
  - `MIA_TRUSTED_PROXIES` (P2.15, empty by default): the reverse proxy addresses, IPs or CIDRs, whose `X-Forwarded-For`/`X-Forwarded-Proto` MIA honours. Behind a TLS proxy every request arrives from the proxy or the Docker gateway (e.g. `172.17.0.1`), so without it the login rate limit is shared by every visitor ([panel](../panel/panel.md#authentication)). The image starts uvicorn with `--no-proxy-headers`, so this setting is the only switch.
- **Setup token (P16.14, M33 option 2):** an agent that sets MIA up from the start gets its one-time token from `docker exec mia mia setup-token`, printed on that command's stdout only, with the filled-in Cursor, Gemini CLI and VS Code lines (P25.11) (60 minutes, setup tools only, dead once setup completes; a new one revokes the old one). `mia init`, the container start and every log line never hold a token, so the container log can be shared ([server](../mcp/server.md#authentication)).
- **First start (P21.02, AS-2, M33 option 2):** after each start while setup is open (`setup.completed_at` unset) and once the app's own `/healthz` answered 200, the writer logs one banner (logger `mia.banner`), so `docker logs mia` shows: the panel address (`MIA_LOCAL_URL`), the token-less Claude Code line (`claude mcp add-json mia '{"type": "http", "url": "<origin>/mcp", "headersHelper": "docker exec mia agent-header"}'`), the Codex `~/.codex/config.toml` block (`url`, `http_headers_helper`), "Others (Cursor, Gemini CLI, VS Code): `docker exec mia mia setup-token` prints a 60-minute token and your line.", the first sentence for the agent, the SSH-tunnel line (`ssh -L <port>:127.0.0.1:<port> <server>`, then [remote access](remote-access.md)) and "Named the container differently? Use that name in the lines above." It never holds a token; the log redactor stays a second fence. English, ASCII, at most 20 lines of at most 160 characters (`mia.mcp.tokens.first_start_banner`). The first sentence: a persistent install says `Then tell your agent: "Set up MIA with my apps."` and points to the throwaway demo container; a container started with `MIA_TRY=demo` (only the throwaway demo line of P21.07) says `Then tell your agent: "Set up MIA with the demo data."` and names the `mia-demo` container and server in its lines (P24.95). `MIA_TRY` accepts only `demo` or empty; any other value stops startup with "MIA_TRY must be demo or unset". It changes only the banner. Test: `backend/tests/unit/test_first_start_banner.py`.
- **Image layout** (`Dockerfile`, multi-stage): `node:22-slim` builds the panel (`pnpm build`), `python:3.13-slim` + `uv sync --frozen --no-dev` builds `/app/.venv` (the state migrations `backend/migrations` ship inside the wheel as `mia/_migrations`; PyArrow's unused Flight, S3, header, source and test files are removed and native libraries are stripped of debug symbols, ADR-0028), and the `python:3.13-slim` runtime copies the venv and the panel to `/app/panel` (`MIA_PANEL_DIR`; FastAPI serves it on the same port, [panel API](../panel/panel.md#panel-api-and-client)), runs as `10001:10001`, owns `/data` (`0700`), exposes 8790 with a `/healthz` health check and starts `uvicorn mia.app:create_app --factory`. `.dockerignore` admits only the backend sources (`pyproject.toml`, `uv.lock`, `mia/`, `migrations/`) and the panel. `image:size` keeps it under 600 MB (234 MB at P0.05, 371 MB at P1.03 after SQLAlchemy and Alembic, 598 MB with untrimmed PyArrow, 494 MB at P1.04 after trimming).
- **One-command installation:** `curl -fsSL https://getmia.download/install.sh | sh`
  - It checks Docker, creates a `~/mia` folder, creates the master key file `mia_master_key` once, downloads the compose file, starts the pinned image and prints MIA's first-start banner.
  - The script is short and readable; it lives in the repo. The installation docs link to it with a "read it first" note.
  - As built (P12.03, P21.07): [`deploy/install.sh`](../../deploy/install.sh), POSIX `sh`, at most 120 lines, `set -eu`. Steps: Docker installed, daemon reachable and Compose v2 present (else it stops before touching the disk) → `${MIA_DIR:-~/mia}` with `umask 077`, made absolute with `CDPATH` cleared so a relative `MIA_DIR` under an exported `CDPATH` stays one path (P21.13) → `compose.yaml` and `Caddyfile` from `${MIA_BASE_URL}` (default `raw.githubusercontent.com/BubiApps-LTD/mia/${MIA_REF:-main}/deploy`) → every compose call names one file (`-f compose.yaml`), so a `COMPOSE_FILE` in the environment or in `.env` never points the installer at another stack (P21-R2-1) → the host port is the one `docker compose config mia` publishes for `mia` (P20.17): the installer takes the port from compose and parses no `.env`, so it reads every `.env` shape exactly as a start does (compose gives `MIA_PORT` of the environment precedence over `.env`, default 8790); a value compose refuses stops it with compose's own message, and a published port outside 1–65535 stops it; when that port is taken (`nc -z`, else `ss`) and no `mia` container exists, it stops and names the port if `MIA_PORT` is in the environment and not empty (an exported empty `MIA_PORT` is unset first, so compose reads `.env` and the port can move, P20.18), else it appends the next free loopback port up to 8889 to `.env` as `MIA_PORT=<n>` (a re-run keeps it), says so and asks compose again; the printed URL and SSH tunnel hint name the port compose then reports, and compose derives `MIA_LOCAL_URL` from the same value (P20.03); the same `config` output gives the key path → the master key `mia_master_key`: 32 bytes from `/dev/urandom`, mode `0400`, created once and kept on a re-run (P21.09: the compose file secret as before P21); the key is the secret file `docker compose config` resolves (`MIA_MASTER_KEY_FILE` from the environment, an exported empty value included, else `.env` with its interpolation such as `${KEY_HOME}/mia.key`, relative to `$MIA_DIR`; P21 review r2), read back from the YAML `config` prints: compose writes every literal `$` as `$$` and quotes a path with ` #` or `: ` in single quotes (`''` for a quote), so a `$` in the key path or the install folder works; a path compose can only print with escapes (a control character or a line break) stops the installer before it writes a key (P21 root cause); so the installer makes no second key beside `compose.yaml`, chowns and names that file, and stops when a configured key does not exist (P21 review r1) → `docker compose pull mia` of `MIA_IMAGE`, default `ghcr.io/bubiapps-ltd/mia:<[project].version>` (a failed pull falls back to an existing local image) → a `chown 10001:10001` of the key in a throwaway container (a file secret keeps the host owner) → `docker compose up -d --no-build --wait` → the first-start banner of this start read from `docker logs --since <start> mia` (P21.02, up to 10 s; with setup complete or an unchanged container there is none, and it prints the panel URL and the SSH tunnel), the hint to back up the key file: `(umask 077 && t=$(mktemp mia_master_key.backup.XXXXXX) && { sudo cat '<key>' >"$t" && mv -f "$t" mia_master_key.backup || { rm -f "$t"; false; }; })`, with each `'` of the key path written `'\''` so a path such as `/home/operator/keys/owner's.key` pastes as a working command (P21.12), so a failed read (sudo denied) leaves an older backup untouched (P21 review r1) and two refreshes in one folder never rename each other's half-written copy (each has its own temporary file, P21 review r2). Re-running it is the upgrade path (new compose file and image, same key, data and port). It sends nothing anywhere else.
  - `https://getmia.download/install.sh` needs the site deploy (P12.08); until then the README pipes the raw GitHub file. The image must be published (P12.04) for a clean machine; locally `MIA_IMAGE=mia:dev` uses the built image.
  - Test: `infra/scripts/test_install_sh.py` (`gates:test`) runs the script under `sh` with a fake `docker` and `nc` (missing Docker, unreachable daemon, no Compose v2, a fresh install that makes the `0400` key file and no override, a re-run that keeps the key, a folder of the `main` installer (`0700`, a backup beside the key) that upgrades with calls naming only `-f compose.yaml`, an ambient `COMPOSE_FILE`, a `MIA_MASTER_KEY_FILE` (environment, `.env`, relative, interpolated in `.env`, exported empty, with `$`, a quote and ` #` in the path, an install folder with `$` in its name, a tab that stops it; the fake prints a `$` as `$$` as compose does and hands `compose config` to the real Compose when one is installed) and a missing one, the backup command that copies a key path with an apostrophe (P21.12) and keeps an older copy on a failed read and under a concurrent canceled refresh, `MIA_DIR` (relative, with an exported `CDPATH`, P21.13; its temp folder resolved so a `TMPDIR` behind a symlink passes, P21.14), the pinned image, the port as one invariant over a `.env` corpus run against the real Compose (P20.17: every shape of P20.09 and P20.14–P20.16, an escaped backslash before a closing quote, CRLF, `export`, a duplicate `MIA_PORT`, no `.env`: the printed port, the `up` port and `MIA_LOCAL_URL` equal the port `docker compose config` publishes), `MIA_PORT` of the environment over `.env`, an exported empty `MIA_PORT` (P20.18: the next free port, a port saved in `.env`), a taken given port that stops it, the next free port when the resolved port is taken (saved in `.env`, kept on a re-run), a static check that the script holds no `.env` read loop, the banner of this start read from `docker logs`, a bad `MIA_PORT`, shellcheck). `infra/scripts/test_install_paths.py` (`gates:test`) holds every `docker run` line of `docs/operations/*.md` to the rules of [install paths](#install-paths). A real run with `mia:dev` (P12.03) reached `healthy` and `/healthz` 200.
- **Minimum hardware:**
  - Without deep mode: 2 vCPU, 2 GB RAM, 10 GB disk.
  - With deep mode: 4 vCPU, 8 GB RAM, disk according to event volume ([§8.9](../data/storage.md)).
- **Build time (measured 2026-12-25):** from a fresh clone on a 24-core, 40 GB Linux host, `docker compose up -d --build --wait` returned after 116 s, with the apt and Python dependency layers already in Docker's cache and the panel dependencies not. That time includes a first start that failed on the key file, so the build alone took less. A cold build and the 2 vCPU minimum are not measured.
- **Tested environments (2026-12-25):** Linux (Ubuntu with Docker Engine): `verify:smoke` at every phase end and the clean README walkthrough of 2026-12-25. Not tested yet: macOS with Docker Desktop or OrbStack, Windows with WSL2, a server at the 2 vCPU minimum. Coolify, Railway and Render templates are a deferred decision.
