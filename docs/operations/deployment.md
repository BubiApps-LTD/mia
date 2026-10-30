# Deployment

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §16.1 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Image:** `ghcr.io/bubiapps-ltd/mia:<semver>` (multi-arch: amd64, arm64). Target size < 400 MB. Cosign signature and SBOM.
- **Compose file** (`deploy/compose.yaml` in the repo):
  - `mia` service; volume `mia-data:/data`; secret `mia_master_key`; port `127.0.0.1:8790:8790`; `read_only: true`, `tmpfs: /tmp`, `user: 10001`, `security_opt: no-new-privileges`.
  - `public` profile: automatic HTTPS with Caddy (domain name from an environment variable).
- **One-command installation:** `curl -fsSL https://getmia.download/install.sh | sh`
  - It checks Docker, creates a `~/mia` folder, generates the master key, downloads the compose file, starts it and prints the panel address.
  - The script is short and readable; it lives in the repo. The installation docs link to it with a "read it first" note.
- **Minimum hardware:**
  - Without deep mode: 2 vCPU, 2 GB RAM, 10 GB disk.
  - With deep mode: 4 vCPU, 8 GB RAM, disk according to event volume ([§8.9](../data/storage.md)).
- **Supported environments:** Linux VPS, home server, macOS (Docker Desktop/OrbStack), Windows (WSL2). Coolify, Railway and Render templates are a deferred decision.
