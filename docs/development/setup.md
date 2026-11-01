# Environments and local setup

> Last updated: 2026-10-31 — P12.02 · Source: blueprint §18.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Development:** `make dev`. Backend `uvicorn --reload`, panel `vite`, demo data. No credentials needed.
- **Live check:** `mia dev live-check` with the developer's own credentials (local, manual; the maintainer routine runs it twice a week, [testing](../connectors/testing.md)).
- **Pilot (P11):** A real installation on BubiApps' own server (M-04).

## Current state (2026-10-30)

`backend/` (P0.02) and `panel/` (P0.03) exist as toolchain skeletons; the image builds with `docker build -t mia:dev .` and runs with `deploy/compose.yaml` ([deployment](../operations/deployment.md)). Backend: `cd backend && uv sync`. Panel: `cd panel && pnpm install` (or `corepack pnpm install`), then `pnpm dev`. Today a working copy needs only `git`, Python 3 and PyYAML to run the gates (`infra/scripts/gate verify:batch`). The planned toolchain: Python 3.13 with `uv`, Node with `pnpm`, Docker with compose ([stack](stack.md)). Long-running dev servers and emulators on the shared machine start through the machine's resource manager, never as stray background processes.
