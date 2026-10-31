# Panel

> Last updated: 2026-10-31 — P2.03 · Source: blueprint §14.1, §14.2, §14.3 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Principles

- The panel is a **setup and control** surface; it is not an analysis surface. It has no business metric charts (U-01). It has only operational visuals: freshness, row counts, storage, quota.
- Single user. The session cookie is `HttpOnly`, `Secure` (on HTTPS), `SameSite=Strict`. Optional TOTP.
- Accessible (WCAG 2.2 AA), usable with the keyboard, light/dark theme.

## Panel API and client

- **Endpoints** live in `backend/mia/panel_api/` under `/api` (P2.01: `GET /api/system` → product name and version; P2.02: `/api/auth/*`, see [Authentication](#authentication)). Unknown `/api/*` paths are JSON 404s, never the SPA.
- **No runtime API docs:** the app serves no `/openapi.json`, `/docs` or `/redoc`. The OpenAPI 3.1 document of the panel routes is written into the repo as `panel/openapi.json` (`cd backend && uv run python -m mia.panel_api.openapi ../panel/openapi.json`; `--check` fails on drift).
- **Generated client:** `openapi-typescript` turns `openapi.json` into `panel/src/api/schema.d.ts` (`pnpm api:generate`); `src/api/client.ts` wraps it with `openapi-fetch` (same origin, `credentials: "same-origin"`). Two tests keep the chain in step: the backend test compares `openapi.json` with the code, the panel test compares `schema.d.ts` with `openapi.json`.
- **SPA serving:** with `MIA_PANEL_DIR` (the image sets `/app/panel`) or `create_app(panel_dir=...)`, a GET of an existing build file returns it (`assets/*` cached as immutable, everything else `no-cache`), a client route (last segment without a dot) returns `index.html`, and a missing file is 404. `/api*`, `/mcp/*` and `/healthz` are never shadowed, `/mcp` stays exact (ADR-0027) and paths cannot leave the build folder. A configured folder without `index.html` stops startup.

## Authentication

S-06, P2.02; code in `backend/mia/panel_api/auth.py` (routes, guard) and `security.py` (services); gate `panel:security`.

- **Password:** one admin, argon2id hash in `state.sqlite` → `panel_admin`, 12 to 1,024 characters. `POST /api/auth/setup` sets it on first launch only (409 afterwards) and logs in.
- **Sessions:** server-side rows in `panel_sessions`; the cookie `mia_session` holds 256 random bits and only their SHA-256 is stored. A session ends after 12 h without a request or 7 days after login. `POST /api/auth/logout`, `GET /api/auth/sessions` and `DELETE /api/auth/sessions/{id}` revoke on the server; a password change (`POST /api/auth/password`, current password required) revokes every session and issues a fresh one.
- **Cookie:** `HttpOnly`, `SameSite=Strict`, `Path=/`, `Secure` when the request is HTTPS or arrives at the configured public URL (TLS at a reverse proxy).
- **Rate limit:** 5 failed password checks per client in 15 minutes, 50 in total, then 429 with `Retry-After`; password re-authentication counts too. In memory (single process, U-06).
- **CSRF:** state-changing requests need `X-CSRF-Token` = HMAC of the session cookie (returned by setup, login and `GET /api/auth/status`; the generated client adds it, `setCsrfToken`), and a same-origin `Origin`/`Sec-Fetch-Site`; login and setup also refuse cross-origin requests.
- **TOTP (optional):** `POST /api/auth/totp/setup` (password) shows the secret and `otpauth://` URI once, `/totp/enable` confirms a code, `/totp/disable` needs password and code. RFC 6238, SHA-1, 6 digits, 30 s, one step of skew; the secret is sealed in the vault (`panel.totp`), a time step is never accepted twice.
- **Guard:** only `GET /api/system`, `GET /api/auth/status`, `POST /api/auth/setup` and `POST /api/auth/login` (`auth.PUBLIC_ROUTES`) answer without a session; every new panel router declares `dependencies=[Depends(require_session)]`.

## Setup wizard (first launch)

1. **Welcome:** What MIA does and does not do, in 3 points.
2. **Admin password** (+ optional TOTP).
3. **Master key:** Generated on first launch if `/run/secrets/mia_master_key` does not exist. A "Back up this key; if you lose it, you will have to re-enter your credentials" warning and a one-time download.
4. **Mode selection:** "Try with demo data" or "Connect a source".
5. **First project:** Name and aliases → apps (iOS/Android).
6. **The project's sources:** In category order: revenue → store → ads → analytics → ad revenue → MMP. For a project-level source, a key is entered; for an account-level source, a connection is created (or an existing connection is selected) and the part that belongs to this project is marked. Each card: a step-by-step guide to the official console (credential setup only; not an attribution recipe), form, test, discovery.
7. **GitHub:** Connect the project's repo (can be skipped).
   Later projects are added from the Projects page with the same flow; account-level connections are not asked for again.
8. **Connect your agent:** Create a token; copyable commands for Claude Code, Cursor, Codex and Gemini CLI. Public URL and OAuth guide for claude.ai and ChatGPT.
9. **Done:** "Ask your agent: *What's connected in MIA and how fresh is the data?*"

**Implementation (P2.03).** SPA route `/setup` (`panel/src/setup/`); the home route sends the browser there until the setup is complete, and to `/login` without a session. Steps 1-2 use `/api/auth/*` (setup, then the optional TOTP enrollment); steps 3-9 use `backend/mia/panel_api/setup.py`, every route behind `require_session`. Progress lives in `state.sqlite` → `settings` (`mia.state.setup`: `setup.master_key_backup`, `setup.mode`, `setup.project_id`, `setup.demo`, `setup.completed_at`), so a reload resumes at the right step.

| Endpoint | Step | Behaviour |
|---|---|---|
| `GET /api/setup` | all | Master key (`generated`, `downloadable`), mode, demo load status, first project, completion |
| `POST /api/setup/master-key` | 3 | The generated key file (`mia_master_key`, 32 raw bytes), once; 410 afterwards or for a key the owner supplied ([secrets](../security/secrets.md)) |
| `POST /api/setup/mode` | 4 | `demo` loads the demo set on a background thread of the writer process (`mia demo` + `mia rebuild-warehouse` + publish, T-01; idempotent, a failure is shown and can be retried); `connect` goes to step 5. The other mode is refused once demo data or a project exists |
| `POST /api/setup/project` | 5 | Connect mode: the first project's name and aliases |
| `POST /api/setup/agent-token` | 8 | A `read` token for all projects with the client snippets, shown once (`no-store`) |
| `POST /api/setup/complete` | 9 | Needs the demo data loaded or the first project; afterwards the mode, project and token routes answer 409 |

In demo mode steps 5-7 are skipped (marked in the progress list): the demo world brings its projects, connections and bindings. Until their tasks land, step 5 creates name and aliases only (apps: P2.04), step 6 lists the source categories in order (cards: P2.06; no connector ships yet) and step 7 is a skip (GitHub: P8.01); step 8's token flow moves to the MCP tab's endpoints with P2.12.

## Information architecture

| Section | Content |
|---|---|
| **Projects** (home page) | Project cards: apps, source statuses (green/yellow/red), pending approvals. Project page tabs: **Sources** (the project's sources and bindings), **Apps**, **Campaigns** (bound campaigns), **Repos**, **Actions** (the project's proposals), **Data** (project-scoped catalog and SQL console) |
| **Connections** | Account-level connections and the projects they are bound to; credentials (hidden, "change" only); streams (on/off, schedule, restatement window information); backfill progress; recent errors; token expiry dates |
| **Unassigned** | Campaigns, store apps and ad units that could not be bound to any project; one-click binding to a project |
| **Data** | Catalog browser, table preview, column dictionary, freshness, `meta.gaps`; read-only SQL console (the same sandbox as MCP) |
| **Actions** (all projects) | Pending proposals with project labels (rationale, evidence, before/after diff, guardrail results, approve/reject), history, undo, guardrail settings, write master switch |
| **MCP** | Endpoint, tokens (create, revoke, scope), client configuration snippets, OAuth settings, recent calls |
| **Settings** | Public URL, backups, retention, security (password, TOTP, key rotation), update check (off by default), logs, "about" |
