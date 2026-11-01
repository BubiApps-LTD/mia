# Deployment

> Last updated: 2026-10-31 — P10.04 · Source: blueprint §16.1 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Image:** `ghcr.io/bubiapps-ltd/mia:<semver>` (multi-arch: amd64, arm64). Target size < 600 MB ([ADR-0028](../architecture/adr/0028-pyarrow-and-600-mb-image-limit.md)). Cosign signature and SBOM.
- **Compose file** (`deploy/compose.yaml` in the repo):
  - `mia` service; volume `mia-data:/data`; secret `mia_master_key`; port `127.0.0.1:8790:8790`; `read_only: true`, `tmpfs: /tmp`, `user: 10001`, `security_opt: no-new-privileges`.
  - `cap_drop: [ALL]`; the secret file is `${MIA_MASTER_KEY_FILE:-./mia_master_key}` next to the compose file (`deploy/.gitignore` keeps it out of git); `MIA_IMAGE` overrides the image (local builds use `mia:dev`).
  - S-07 is enforced by `container:check`; the live check (P0.05) showed uid 10001, read-only `/` and `/app`, writable `/data` and `/tmp`, `NoNewPrivs: 1`, no effective capabilities, healthy `/healthz`.
  - Open point for P1.01/P12.03: plain Compose bind-mounts file secrets with the host owner and mode, so a `0400` key file must be owned by uid 10001 on the host to be readable inside the container.
  - `public` profile (P10.04): a `caddy` service with automatic HTTPS for `MIA_DOMAIN`, configured by `deploy/Caddyfile`; `docker compose --profile public up -d` starts it, a plain `up` starts `mia` alone. Guides for Caddy, Cloudflare Tunnel and Tailscale Funnel: [remote access](remote-access.md).
  - `MIA_TRUSTED_PROXIES` (P2.15, empty by default): the reverse proxy addresses, IPs or CIDRs, whose `X-Forwarded-For`/`X-Forwarded-Proto` MIA honours. Behind a TLS proxy every request arrives from the proxy or the Docker gateway (e.g. `172.17.0.1`), so without it the login rate limit is shared by every visitor ([panel](../panel/panel.md#authentication)). The image starts uvicorn with `--no-proxy-headers`, so this setting is the only switch.
- **Image layout** (`Dockerfile`, multi-stage): `node:22-slim` builds the panel (`pnpm build`), `python:3.13-slim` + `uv sync --frozen --no-dev` builds `/app/.venv` (the state migrations `backend/migrations` ship inside the wheel as `mia/_migrations`; PyArrow's unused Flight, S3, header, source and test files are removed and native libraries are stripped of debug symbols, ADR-0028), and the `python:3.13-slim` runtime copies the venv and the panel to `/app/panel` (`MIA_PANEL_DIR`; FastAPI serves it on the same port, [panel API](../panel/panel.md#panel-api-and-client)), runs as `10001:10001`, owns `/data` (`0700`), exposes 8790 with a `/healthz` health check and starts `uvicorn mia.app:create_app --factory`. `.dockerignore` admits only the backend sources (`pyproject.toml`, `uv.lock`, `mia/`, `migrations/`) and the panel. `image:size` keeps it under 600 MB (234 MB at P0.05, 371 MB at P1.03 after SQLAlchemy and Alembic, 598 MB with untrimmed PyArrow, 494 MB at P1.04 after trimming).
- **One-command installation:** `curl -fsSL https://getmia.download/install.sh | sh`
  - It checks Docker, creates a `~/mia` folder, generates the master key, downloads the compose file, starts it and prints the panel address.
  - The script is short and readable; it lives in the repo. The installation docs link to it with a "read it first" note.
- **Minimum hardware:**
  - Without deep mode: 2 vCPU, 2 GB RAM, 10 GB disk.
  - With deep mode: 4 vCPU, 8 GB RAM, disk according to event volume ([§8.9](../data/storage.md)).
- **Supported environments:** Linux VPS, home server, macOS (Docker Desktop/OrbStack), Windows (WSL2). Coolify, Railway and Render templates are a deferred decision.
