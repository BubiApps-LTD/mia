# Technology stack and repo structure

> Last updated: 2026-11-02 — P0.18 · Source: blueprint §18.1, §18.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Stack (D-05)

| Layer | Choice | Rationale |
|---|---|---|
| Language (backend) | Python 3.13, `uv` | Data ecosystem; Google, Meta and Apple API examples; first-class Arrow/DuckDB/Parquet; official MCP Python SDK |
| Web | FastAPI + Uvicorn | ASGI; the MCP SDK is mounted into the same app |
| MCP | `mcp` 2.x (`MCPServer`, streamable HTTP) | Official SDK; 2026-07-28 + 2025-11-25 |
| Analytics | DuckDB 2.0.0 (locked by ADR; patch versions after tests), PyArrow | [§8.1](../data/storage.md) |
| SQL parsing | `sqlglot` (DuckDB dialect, pinned exact version) | Query sandbox pre-check and permission-aware compiler ([sandbox](../mcp/sandbox.md)) |
| Time zones for DuckDB results | `pytz` | DuckDB's Python client needs it to return `TIMESTAMPTZ` values from the query worker (P3.07) |
| State | SQLite (WAL) + SQLAlchemy Core + Alembic | Small and robust; migrations |
| HTTP | `httpx` (async) | Uniform client; allowlist wrapper (U-05). Official SDKs only where the protocol requires them; the BigQuery Storage Read API uses its REST mapping through the same client ([ADR-0029](../architecture/adr/0029-bigquery-storage-read-over-rest.md)). |
| Encryption | `cryptography` (AESGCM), `argon2-cffi` | S-01, S-06 |
| Scheduler | In-process asyncio + `state.sqlite` job table | No extra service (U-06) |
| Panel | React 19 + Vite + TypeScript (strict) + Tailwind + shadcn/ui + TanStack Router/Query | Static build; served by FastAPI |
| Panel ↔ API | OpenAPI → generated TypeScript client | Type safety |
| Test | pytest, pytest-asyncio, hypothesis (normalization models), Playwright (panel E2E), MCP SDK client (end-to-end tool tests) | [§19](verification.md) |
| Lint and format | ruff, mypy (strict), import-linter (T-07); eslint, prettier, tsc | |
| Packaging | Multi-stage Dockerfile (panel build → Python wheel → distroless-like runtime image); buildx multi-arch | < 600 MB ([ADR-0028](../architecture/adr/0028-pyarrow-and-600-mb-image-limit.md)) |
| Documentation site | Astro Starlight (getmia.download) | Static; `site/` in the repo; Astro 7.4.1 + Starlight 0.42.8 pinned exactly (Astro 7.4.2+ needs Node >= 22.23.4), pnpm via `packageManager`; generated reference pages from `mia dev site-reference` ([launch](../product/launch.md#site)) |

## Backend toolchain

`backend/pyproject.toml` pins Python 3.13 (`.python-version`) and holds every tool's config; `uv.lock` is committed. `cd backend && uv sync` installs the app and the `dev` group. Configured there: ruff (lint + format), mypy `strict` over `mia` and `tests`, pytest with `asyncio_mode = "auto"`, hypothesis and pytest-xdist (K2 runs the suite with one worker per core, `MIA_PYTEST_WORKERS` overrides; P0.18), and import-linter contracts (`lint-imports`; T-07 forbids `httpx`/`httpx2`/`requests`/`urllib3`/`aiohttp` in `mia` except `mia.connectors.base.http`, which only `mia.connectors.*` may import). `mia.app.create_app()` is the FastAPI factory; `/healthz` returns `{"status": "ok"}`. `gate verify:task` and `gate verify:batch` run the set ([commands](commands.md)).

## Panel toolchain

`panel/package.json` pins pnpm through `packageManager` (`corepack pnpm` works when `pnpm` is not on PATH) and requires Node >= 22.12; `pnpm-lock.yaml` is committed. Stack: React 19, Vite, TypeScript 6 (`strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`; typescript-eslint does not support TypeScript 7 yet), Tailwind 4 via `@tailwindcss/vite`, shadcn/ui (`components.json`, tokens in `src/index.css`, components in `src/components/ui/`), TanStack Router (code-based route tree in `src/router.tsx`) and TanStack Query (one `QueryClient` in `src/app.tsx`). Scripts: `lint` (eslint `strictTypeChecked` + react-hooks, then `prettier --check`), `typecheck` (`tsc -b`), `test` (vitest + jsdom + Testing Library, `src/**/*.test.{ts,tsx}`), `build`, `api:generate` (rewrites the generated API types, see [panel API](../panel/panel.md#panel-api-and-client)), `dev` (proxies `/api` and `/healthz` to `127.0.0.1:8790`) and `e2e` (Playwright in `e2e/`: the `shell` project under `vite preview`, the `wizard` project against the real backend (P2.11); browsers are installed on demand with `pnpm exec playwright install chromium`; `verify:smoke` runs the wizard project). `gate verify:task` (when `panel/` changed) and `gate verify:batch` run lint, typecheck and test, installing from the lockfile first when `node_modules` is missing.

## Repo structure

```
mia/
├── AGENTS.md · CLAUDE.md · TODO.md · RUNLOG.md · ARCHITECTURE.md      # blueprint-system skeleton
├── README.md · LICENSE (AGPL-3.0) · SECURITY.md · CONTRIBUTING.md · CODE_OF_CONDUCT.md
├── backend/
│   ├── pyproject.toml · uv.lock
│   ├── mia/
│   │   ├── app.py                 # FastAPI setup, lifespan, mounts
│   │   ├── config.py
│   │   ├── cli.py                 # mia init|backup|restore|rotate-key|doctor|demo|rebuild-warehouse|compact|mcp-token|mcp-calls|mcp-stdio|mcp-bundle|dev record
│   │   ├── datadir.py             # data folder layout, mia init
│   │   ├── doctor.py              # mia doctor checks and redacted report
│   │   ├── vault/                 # S-01
│   │   ├── scheduler/
│   │   ├── lake/                  # Parquet writer, manifest, retention
│   │   ├── warehouse/             # Model runner, as-of, catalog loader
│   │   ├── connectors/
│   │   │   ├── base/              # Contract, http wrapper, rate limit, window splitting, fixture recorder
│   │   │   ├── registry.py        # CONNECTORS: every shipped connector (connector:contract, mia dev record)
│   │   │   ├── revenuecat/ adapty/ superwall/ appstoreconnect/ googleplay/
│   │   │   ├── ga4/ bigquery_bridge/ googleads/ meta/ appleads/ tiktok/
│   │   │   ├── admob/ applovin_max/ appsflyer/ adjust/ tenjin/ ecb_fx/
│   │   ├── mcp/                   # MCPServer, tools, sandbox, instructions.md, prompts/
│   │   ├── actions/               # Proposal, validation, guardrails, approval, executor, audit
│   │   ├── repos/                 # Git sync, ripgrep, path protection
│   │   ├── panel_api/             # Panel REST endpoints
│   │   ├── oauth/                 # P10: authorization server
│   │   └── demo/                  # Synthetic data generator
│   └── tests/ (unit · contract · golden · scenario · sandbox · perf)
├── warehouse/
│   ├── sql/<layer>/<model>.sql    # core, hist, link models
│   └── catalog/<table>.yaml       # Data dictionary
├── panel/                         # React SPA
├── deploy/ (Dockerfile · compose.yaml · Caddyfile · install.sh)
├── site/                          # getmia.download (Astro Starlight)
├── docs/                          # blueprint-system docs tree (English)
└── infra/scripts/                 # Gates: next_task.py, doc_budget.py, hosted_ci_guard.py, metrics_guard.py…
```
