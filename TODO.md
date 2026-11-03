# MIA Master TODO — P0 → P12

- **Plan version:** 1.0 · **Baseline:** 2026-10-30 · **Source blueprint:** v1 ([docs/blueprint/mia-blueprint-v1.md](docs/blueprint/mia-blueprint-v1.md) §24–§28)
- **Overall status:** Documentation system set up (P0.01). No product code yet.

> Format and markers: [docs/development/workflow.md](docs/development/workflow.md#todo-format). The field names `Durum` / `Bağımlılık` / `Amaç`, the headings "Kabul kriterleri" / "Doğrulama" and the phrase "Kritik yol." are parsed by the workflow tooling and stay as they are ([ADR-0024](docs/architecture/adr/0024-blueprint-system-setup.md)). Blueprint manual IDs M-01…M-13 are written M01…M13 here; M14–M16 were added at setup. Details of each task live in the linked docs; a task names only what to build and how it is proven.

## Status legend
NOT_STARTED · IN_PROGRESS (at least one task done) · BLOCKED (only manual tasks left) · DONE (all tasks `[x]`/`[~]`)

## Status summary
| Phase | Status | Theme | Next open task |
|---|---|---|---|
| P0 | BLOCKED | Foundation, gates and desk spikes | P0.13 (⏸M03) |
| P1 | DONE | Core platform | — |
| P2 | DONE | Panel shell and setup wizard | — |
| P3 | DONE | MCP core | — (MV-03 open) |
| P4 | BLOCKED | Connector wave 1 | P4.01 (⏸M04; P4.14, P4.15 ⏸M04) |
| P5 | BLOCKED | Connector wave 2 | P5.07 (⏸M04; P5.01–P5.06, P5.08 done, phase recorded) |
| P6 | IN_PROGRESS | Connector wave 3 | P6.12 (review follow-up; P6.01–P6.08, P6.11 done, phase recorded; P6.09 ⏸M05, P6.10 ⏸M17) |
| P7 | DONE | Link layer and automatic assignment | — (P7.01–P7.17 done, phase recorded) |
| P8 | IN_PROGRESS | GitHub integration | P8.09 (review follow-ups P8.09, P8.10; P8.01–P8.08 done, phase recorded) |
| P9 | IN_PROGRESS | Approved write engine | P9.17 (review follow-up; P9.01–P9.11, P9.13–P9.16 done, phase recorded; P9.12 ⏸M04) |
| P10 | BLOCKED | Remote access, OAuth, backup | P10.07 (⏸M10; P10.01–P10.06, P10.08 done, phase recorded) |
| P11 | BLOCKED | Pilot | P11.03 (⏸M04,M06,M10; P11.04–P11.09 wait on P11.03; P11.12 review follow-up open; P11.01, P11.02, P11.10, P11.11 done, phase recorded) |
| P12 | BLOCKED | Open source launch preparation | P12.12 (⏸M21 waits on the first scheduled routine run; P12.09 ⏸M20 needs a person; P12.07 ⏸M12, P12.08 ⏸M02,M08, P12.10 ⏸M07,M13,M14; P12.01–P12.06, P12.11, P12.13, P12.14 done, phase recorded) |

## Next task
`infra/scripts/gate next` (one task) · `gate next --list` (everything an agent can do) · `gate next --summary` · workflow: `/isler` (chain plan), `/faz zincir`

## P0 — Foundation, gates and desk spikes

- **Durum:** BLOCKED
- **Bağımlılık:** —
- **Amaç:** Repo skeleton, toolchain, machine gates, the demo identity seed and the desk spikes, so that every later phase is built against enforced rules.

### Tasks
- [x] **P0.01 — blueprint-system setup.** Frozen English blueprint, docs tree, ADRs 0001–0024, TODO/RUNLOG, `infra/scripts/gate` with `docs:check`, `blueprint:check`, `invariants:check` (`lang:check` U-07, `ci:guard`, CI triggers D-16) and their tests.
- [x] **P0.02 — Backend toolchain.** `backend/` per [stack](docs/development/stack.md): `uv`, Python 3.13, FastAPI app factory with `/healthz`, ruff, mypy strict, pytest + pytest-asyncio + hypothesis, import-linter; `verify.sh` runs them and they pass on the empty app.
- [x] **P0.03 — Panel toolchain.** `panel/` with pnpm, React 19 + Vite + TypeScript strict + Tailwind + shadcn/ui + TanStack Router/Query, eslint, prettier, tsc, vitest, Playwright skeleton; `verify.sh` runs lint/typecheck/test and they pass.
- [x] **P0.04 — SPDX headers and lang:check coverage.** `SPDX-License-Identifier: AGPL-3.0-only` on every source file, `spdx:check` in `invariants:check`; extend `lang:check` to panel UI strings. Prove each fails once on a deliberate violation.
- [x] **P0.05 — Container skeleton.** Multi-stage Dockerfile and `deploy/compose.yaml` per [deployment](docs/operations/deployment.md) (127.0.0.1:8790, read-only root, tmpfs /tmp, user 10001, no-new-privileges, `mia_master_key` secret); `image:size` gate (< 400 MB); S-07 settings test.
- [x] ⛓P0.05 **P0.06 — verify:smoke harness.** `infra/smoke/run.sh`: start the compose stack under a per-worktree project name, wait for health, run checks, always `docker compose down -v`. Grows each phase toward the [§19.1](docs/development/verification.md) flow.
- [x] **P0.07 — metrics:guard (U-01).** Scan `warehouse/sql/**` and `warehouse/catalog/**` for forbidden column names and cross-column ratio expressions; `vendor_computed` exception only when flagged in the catalog. Prove FAIL on a planted `roas` column.
- [x] **P0.08 — writes:guard skeleton (U-02, S-05).** import-linter contract: only `ApprovalService` may import the executor; test that the MCP tool list has no approve/execute tool. Prove both fail once.
- [x] **P0.09 — Security gate suites.** `sandbox:test`, `secrets:test` (+ gitleaks), `egress:test`, `ssrf:test` as pytest suites wired into `gate` and `verify:batch`, each with a probe showing it runs and fails on a violation. Kritik yol.
- [x] **P0.10 — Data and write gate suites.** `replacement:test`, `erasure:test`, `writes:recovery`, `mcp:budget`, `isolation:test`, `connector:contract`, `warehouse:rebuild`, `migrations:test` as wired pytest suites with a failing probe each.
- [x] **P0.11 — Static gates.** `catalog:check`, `instructions:lint`, `deprecations:check` + `docs/deprecations.yaml`, `deps:check` (lock files, DuckDB version from the ADR, AGPL-compatible licenses). Prove each once.
- [x] **P0.12 — CI workflow.** `.github/workflows/ci.yml`: `workflow_dispatch` + `workflow_call` only, `runs-on: [self-hosted, linux, mia-ci]`, concurrency `ci-${{ github.ref }}`, runs `verify:batch`, skips absent components; `invariants:check` PASS.
- [ ] ⏸M03 ⛓P0.12 **P0.13 — First manual CI run.** Dispatch `ci.yml` once on the registered runner; record the result (or NOT RUN + reason) in RUNLOG.
- [x] **P0.14 — Demo identity seed.** Deterministic seed for 3 projects, iOS/Android apps, 4 ad networks, accounts and campaigns, plus the known-truths file format ([testing](docs/connectors/testing.md)). Input of P1.13.
- [x] **P0.15 — SP-01 spike: writer, query worker, published generations.** DuckDB 2.0.0 load test (demo ×100): generation publish time and disk cost, READ_ONLY open, locked settings with Parquet reads, ingestion during worker OOM, `max_execution_time`. Result → ADR. Kritik yol.
- [x] **P0.16 — SP-07 spike: as-of design.** Prototype table macros vs schema redirection vs DuckLake; correct results at < 2× query time. Result → ADR.
- [x] **P0.17 — SP-08 spike: MCP SDK 2.x.** FastAPI mount, bearer hook, host validation, 2025-11-25 compatibility; connect Claude Code, Codex CLI and Gemini CLI locally (Cursor → MV row). Result → ADR.
- [x] **P0.18 — Parallel K2 pytest.** `verify:batch` ran the backend suite on one core (~17 min of a 20–90 min K2), so every phase end hit the 10-minute agent shell limit. `pytest-xdist` dev dependency; K2 runs `pytest -n auto --dist loadfile` (workers via `MIA_PYTEST_WORKERS`) without `tests/perf`, then `tests/perf` alone so perf timings are not measured under load; hypothesis drops its per-example deadline only under xdist. Same tests, same assertions.

### Kabul kriterleri
- `verify:batch` PASS; every gate showed FAIL once on a deliberate violation (RUNLOG row per gate).
- SP-01, SP-07 and SP-08 results recorded as ADRs.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
infra/scripts/gate next --check-budget
```

## P1 — Core platform

- **Durum:** DONE · 15 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p1)

## P2 — Panel shell and setup wizard

- **Durum:** DONE
- **Bağımlılık:** P1
- **Amaç:** A panel in which the user completes installation: auth, wizard, projects, connections, unassigned items, data explorer and settings ([panel](docs/panel/panel.md)).

### Tasks
- [x] **P2.01 — Panel API and client.** Panel REST endpoints, OpenAPI → generated TypeScript client, FastAPI serves the built SPA.
- [x] **P2.02 — Panel auth (S-06).** argon2id password, server-side expiring and revocable sessions, rate-limited login, CSRF, `HttpOnly`/`Secure`/`SameSite=Strict` cookies, optional TOTP; `panel:security` tests.
- [x] ⛓P2.02 **P2.03 — Setup wizard.** The nine steps of [panel](docs/panel/panel.md#setup-wizard-first-launch) incl. one-time master key download and demo/connect choice.
- [x] **P2.04 — Projects.** Create/edit with aliases, apps (from an account connection or bundle/package name), project sources and bindings, repos tab placeholder; `scn_app_registry_mapping` (J-03) basic path; wizard step 5 adds apps with the same flow.
- [x] **P2.05 — Connections.** Account-level connections and their project assignments, hidden credentials with replace-only (U-08), streams on/off and schedule, backfill progress, last errors, token expiry.
- [x] **P2.06 — Source card framework.** Form generated from the connector JSON schema, step-by-step official-console guide, test, discovery, readable error with fix link (J-02); wizard step 6 shows the same cards in category order.
- [x] **P2.07 — Unassigned.** Unassigned campaigns, store apps and ad units with one-click assignment to a project.
- [x] ⛓P3.05 **P2.08 — Data page.** Catalog explorer, table preview, column dictionary, freshness, `meta.gaps`, read-only SQL console through the same sandbox as MCP.
- [x] **P2.09 — Settings.** Public URL (HTTPS only, S-09), backups, retention, password/TOTP/key rotation, update check (off by default), logs, about.
- [x] **P2.10 — Theme, accessibility, budget.** Light/dark theme tokens only, keyboard use, WCAG 2.2 AA; axe audit zero critical; < 300 KB JS gzip.
- [x] ⛓P2.03 **P2.11 — Wizard E2E.** Playwright drives the wizard end to end in demo mode; added to `verify:smoke`.
- [x] ⛓P2.02,P3.02 **P2.12 — Panel MCP tab: tokens.** Authenticated panel endpoints and UI over `mia.mcp.tokens.TokenStore`: create (name, scopes, all/selected projects; token and client snippets shown once), list, revoke; the recent-calls view over `mia.mcp.audit.AuditLog.recent`; wizard step 8 uses the same flow (split from P3.02 and P3.12: the panel API and auth did not exist yet).
- [x] **P2.13 — Manual store-app binding respects one store key per project (U-09).** `ProjectStore.bind()` (`backend/mia/state/projects.py:388`) ignores the `apps` table, so `POST /api/projects/B/bindings` with `selector_type: store_app` for an App Store ID that project A registered is accepted; both bindings exist, Unassigned then reports the part as `conflict` and A loses its store data. Refuse (409) a store_app binding whose key belongs to another project's app, as `add_app()` and `assign_part()` already do; test the cross-project bind is refused and A keeps its scope. Kaynak: P2 faz review.
- [x] **P2.14 — SPA catch-all returns 404 for a path with a NUL byte.** `_inside()` (`backend/mia/panel_api/spa.py:55`) calls `Path.resolve()` on a path containing `\x00`, which raises `ValueError: embedded null byte`; `GET /%00` and `GET /a/%00b` return 500 and log a traceback on the unauthenticated shell. Treat an invalid path as outside the root (404); test both URLs give 404, not 500. Kaynak: P2 faz review.
- [x] **P2.15 — Login rate limit works behind the TLS reverse proxy (S-06, S-09).** The limiter (`backend/mia/panel_api/auth.py:109`) keys on `request.client.host`; behind the reverse proxy S-09 requires, every visitor shares the proxy or Docker gateway IP, so five wrong passwords from anyone lock the owner out for 15 minutes. Add an explicit trusted-proxy setting (uvicorn `--forwarded-allow-ips` or equivalent, off by default) and document it in [panel](docs/panel/panel.md) and deployment; test that with a trusted proxy two clients get separate buckets and an untrusted `X-Forwarded-For` is ignored. Kaynak: P2 faz review.
- [x] **P2.16 — Sign out of the current browser from the panel.** `panel/src/settings/settings-page.tsx:546` hides Sign out for the current session and nothing in `panel/src` calls `POST /api/auth/logout`, so the owner cannot end their own session on a shared machine (valid up to 12 h idle / 7 d). Add a Sign out control in the panel header that calls logout, clears the cache and goes to `/login`; test it with vitest and axe. Kaynak: P2 faz review.
- [x] ⛓P2.15 **P2.17 — Trusted proxy CIDRs with host bits are normalized (S-06, S-09).** `mia.panel_api.proxy` (`backend/mia/panel_api/proxy.py:30`) validates `MIA_TRUSTED_PROXIES` with `strict=False` but passes the original string on; uvicorn parses networks strictly and treats `172.17.0.1/16` as a literal host, so forwarded addresses and the HTTPS scheme from proxy `172.17.0.1` are silently ignored and five wrong passwords from one forwarded visitor lock out every other visitor. Pass the normalized network (or refuse a host-bit CIDR at startup); test that `172.17.0.1/16` gives separate rate-limit buckets for two forwarded clients. Kaynak: P2 faz review.
- [x] ⛓P2.16 **P2.18 — Sign out recovers from a network failure.** `SignOutButton` (`panel/src/components/sign-out-button.tsx:29`) does not catch a transport error: openapi-fetch rejects with `TypeError` on a connection failure, so `busy` stays true, no error is shown and Sign out stays disabled after connectivity returns. Catch transport errors, show the alert and reset `busy` in `finally`; vitest with a rejecting fetch checks the button is enabled again and the error is shown. Kaynak: P2 faz review.

### Kabul kriterleri
- Playwright: the wizard completes end to end in demo mode.
- Accessibility audit (axe): zero critical findings.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P3 — MCP core

- **Durum:** DONE · 18 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p3)

## P4 — Connector wave 1 (critical for the pilot)

- **Durum:** NOT_STARTED
- **Bağımlılık:** P2, P3
- **Amaç:** The main data for Q-01…Q-05 from RevenueCat, App Store Connect, Google Play, Google Ads, Meta Ads, Apple Ads and ECB FX ([source catalog](docs/connectors/README.md)).

Each connector task covers auth, `discover()`, `test_connection()`, streams, normalized models and catalog files, contract and golden tests, `scn_connect_source_fixture`, `live_get` for ad networks and the panel setup guide. Until M04 is done, fixtures are built from the official API documentation and marked `fixture_origin: docs`; P4.14 re-records them from real accounts.

### Tasks
- [ ] ⏸M04 **P4.01 — SP-03 spike: RevenueCat.** Map export columns to `core.transactions`, `core.customer_attributes` and attribution fields; time the REST scan at 10k/100k/1M customers. Result → ADR and [revenuecat](docs/connectors/revenuecat.md).
- [x] **P4.02 — C-17 ECB FX.** No-credential source end to end: daily reference rates → `core.fx_rates`, catalog, contract + golden tests, `scn_connect_source_fixture`. Kritik yol.
- [x] **P4.03 — C-01 RevenueCat REST path.** v2 key, permissions test, nightly full customer scan at 480/min, subscriptions, purchases, attributes → `core.customers`, `core.subscriptions`, `core.customer_attributes`, `core.products`, attribution claims. Kritik yol.
- [x] ⛓P4.03 **P4.04 — C-01 RevenueCat export, webhook, charts.** Bucket reader (S3/GCS/Azure, read-only) for Transactions with `keyed_upsert` on `updated_at` → `core.transactions`, `core.revenue_events`, `link.transaction_xref`; optional webhook dedupe; Charts → `core.vendor_charts` (vendor_computed). Kritik yol.
- [x] **P4.05 — C-04 App Store Connect sales.** ES256 JWT (< 20 min), Sales & Trends report types, immutable files keyed by vendor/type/frequency/date/version → `core.store_sales`; reviews; Finance stream. Kritik yol.
- [x] ⛓P4.05 **P4.06 — C-04 App Store Connect analytics.** ONGOING + ONE_TIME_SNAPSHOT request lifecycle, `replace_scope` by `processingDate`, privacy caveats (V-05), `stoppedDueToInactivity` handling → `core.store_engagement_daily`, `core.store_installs_daily`. Kritik yol.
- [x] **P4.07 — C-05 Google Play.** GCS bucket (UTF-16 → UTF-8, header-name mapping, `generation`-based re-download), Reporting API vitals, voided purchases with 30-day overlap, reviews → store tables. Kritik yol.
- [x] **P4.08 — C-08 Google Ads read.** User's OAuth client (loopback/PKCE, refresh token, `invalid_grant` hint), GAQL SearchStream with App campaign filters, conversions by action, SKAN fields, `core.conversion_actions`, asset performance. Kritik yol.
- [x] ⛓P4.08 **P4.09 — C-08 Google Ads history.** `change_event` daily → `core.ad_change_events`, attribution lookback from conversion action settings, monthly deep reconciliation, `live_get`. Kritik yol.
- [x] **P4.10 — C-09 Meta Ads insights.** System user token, async insights (`report_run_id` polling), breakdowns, attribution windows, BUC and insights throttle headers, chunked backfill (last 30 days first). Kritik yol.
- [x] ⛓P4.10 **P4.11 — C-09 Meta Ads entities.** Campaign/set/ad snapshots daily → hist, `activities` → `core.ad_change_events`, Advantage+ fields (`smart_promotion_type`, `advantage_state`, budget level), `live_get`. Kritik yol.
- [x] **P4.12 — C-10 Apple Ads.** Platform API 1.0 only (D-14): client-secret JWT renewal, `X-AP-Context`, reports in 90-day chunks, impression share, search term popularity, audit history, `live_get`. Kritik yol.
- [x] ⛓P4.02 **P4.13 — scn_expired_credential_recovery (J-09).** Auth error stops the stream, card turns red, `mia_overview`/`sync_status` report it, renewal re-pulls the missed window with no gap.
- [ ] ⏸M04 **P4.14 — Real-account fixtures and live-check (K4).** Re-record wave-1 fixtures with `mia dev record`, run `mia dev live-check` per connector, fix differences.
- [ ] ⏸M04 **P4.15 — Account spikes.** SP-02 (Meta), SP-06 (ASC), SP-09 (Google Ads), SP-10 (Apple Ads), SP-16 (product page experiments); each result → ADR or connector doc.
- [x] ⛓P4.13 **P4.16 — `sync_status` clears a stream's `last_error` and failed count once it recovers (J-09).** `sync_status` (`backend/mia/mcp/reader.py:947`) sets `last_error` on every failed job and never clears it on a later `done` job, and `failed` counts every failed job ever recorded; after an expired credential is renewed and the stream pulls again, `streams[].last_error` still shows `stopped: AuthError ...` and `mia_overview` still reports `failed_jobs > 0`, while the warning list says the stream is fine. Report only the current failure state (clear `last_error` and leave the stream out of the failed count once a later job is `done`, or label them as historical); extend `scn_expired_credential_recovery` to check both after renewal. Kritik yol. Kaynak: P4 faz review.

### Kabul kriterleri
- Every wave-1 connector passes `connector:contract` and `scn_connect_source_fixture`.
- `scn_expired_credential_recovery` passes.
- `live-check` with the developer's own accounts (K4).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P5 — Connector wave 2: analytics and ad revenue

- **Durum:** NOT_STARTED
- **Bağımlılık:** P4
- **Amaç:** GA4 standard mode, the BigQuery bridge, AdMob and AppLovin MAX, plus the capability matrix.

### Tasks
- [x] **P5.01 — C-06 GA4 reports.** Data API runReport with the five default report definitions, quota tracking via `returnPropertyQuota`, thresholding/sampling/other flags per row (V-05), cohorts → `core.ga4_report_rows`. Kritik yol.
- [x] ⛓P5.01 **P5.02 — source_query_ga4.** MCP tool for runReport and runFunnelReport (v1alpha) with a token budget, saved definitions and optional schedule; GA4 quota protection test.
- [x] **P5.03 — C-07 BigQuery bridge.** Storage Read API (Arrow) → Parquet for `events_YYYYMMDD`, D-1…D-3 restatement, warnings (sandbox 60 days, 1M events/day), extract → GCS fallback → `core.firebase_events`. Kritik yol.
- [x] **P5.04 — C-12 AdMob.** OAuth, network and mediation reports (micros), 30-day restatement → `core.ad_revenue_daily`; capability entry: no campaign-level ad revenue. Kritik yol.
- [x] **P5.05 — C-13 AppLovin MAX.** Revenue Reporting (45-day window) and User-Level Ad Revenue (CSV, 08:00 UTC) → `core.ad_revenue_daily`, `core.user_ad_revenue`; missed-day recovery test (V-06). Kritik yol.
- [x] **P5.06 — meta.capabilities.** Source × platform × question type matrix filled from connections and plan detection; `instructions` points agents to it.
- [ ] ⏸M04 **P5.07 — Account spikes.** SP-04 (GA4 quota budget), SP-05 (BigQuery cost), SP-12 (deep-mode storage and query), SP-13 (AdMob); results → ADR or docs; SP-12 fixes the deep-mode p95 target.
- [x] **P5.08 — BigQuery bridge connection test tries the configured extract fallback.** `test_connection` (`backend/mia/connectors/bigquery_bridge/connector.py:737`) calls `read_session` unconditionally and reports `PermissionMissing` when Storage Read answers 403, although a connection with a valid extract bucket and extract permissions pulls through the fallback (`read_day` returned four rows on the fake API with the same credential); when an extract bucket is configured, test the fallback and pass with a warning; regression test. Source: P5 phase review (late review, P5-RX-5).

### Kabul kriterleri
- Contract and golden tests pass for every wave-2 connector.
- GA4 quota protection test and MAX missed-day recovery test pass.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P6 — Connector wave 3: revenue alternatives, TikTok and MMPs

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P4
- **Amaç:** Adapty, Superwall, TikTok Ads, AppsFlyer, Adjust and Tenjin, with plan detection.

### Tasks
- [x] **P6.01 — Desk spikes.** SP-14 (Superwall retention and schema stability), SP-15 (Adjust/Tenjin/Adapty plan access), SP-17 (MMP SKAN/AAK reports, Meta AMM) from official docs; open a manual task if a trial account is needed.
- [x] **P6.02 — C-02 Adapty.** Bucket CSV export (04:00 UTC) incl. paywall visits, dedupe by `profile_event_id`, manual range exports ingested, analytics export → `core.vendor_charts`. Kritik yol.
- [x] **P6.03 — C-03 Superwall.** Query API (read-only ClickHouse SQL), hourly incremental with 48 h overlap, `FINAL` where needed, backfill chunks under 20 GB, hourly summaries as vendor_computed. Kritik yol.
- [x] **P6.04 — C-11 TikTok Ads.** Advertiser OAuth → permanent token, integrated report (30-day windows, async tasks), 40100 handling, panel warning on company requirement (R-03). Kritik yol.
- [x] **P6.05 — C-14 AppsFlyer.** v2 token, plan detection that disables inaccessible streams, aggregate and raw pulls with 1M-row hour splitting (V-06). Kritik yol.
- [x] **P6.06 — C-15 Adjust.** Report Service (Parquet), `cohort_maturity` and `attribution_source`, raw CSVs from the user's bucket. Kritik yol.
- [x] **P6.07 — C-16 Tenjin.** Reporting Metrics API tables; cohort tables vendor_computed. Kritik yol.
- [x] ⛓P6.01 **P6.08 — Apple attribution tables.** `core.ad_apple_attribution_daily` and `hist.conversion_value_schemas` from ad networks and MMPs per SP-17. Kritik yol.
- [ ] ⏸M05 **P6.09 — SP-11 TikTok onboarding and live-check.** BubiApps developer app approval, history depth and restatement window measured; fixtures re-recorded.
- [ ] ⏸M17 ⛓P6.01 **P6.10 — SP-14/15/17 account checks.** On real or trial accounts: Superwall earliest available row per table, Adjust and Tenjin history depth and 403 answers per plan, AppsFlyer SKAN CSV columns, Adapty Analytics Export point shape and `profile_event_id` presence in the export; results into the connector docs' "Spike outcome" sections and [ADR-0030](docs/architecture/adr/0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md).
- [x] ⛓P6.08 **P6.11 — Remaining SKAN sources.** Into `core.ad_apple_attribution_daily`: Tenjin `skan_ad_network`, `sk_ad_network` and `skan_apple` reports (metric names from Tenjin's metric definitions) and Adjust Report Service `skad_*` metrics (names from the Filters Data endpoint at connection), both with plan detection; into `hist.conversion_value_schemas`: user-entered schemas (panel) and MMP schemas where an MMP documents an API. Kritik yol.
- [ ] **P6.12 — Refresh discovered Adjust SKAN metrics before each pull.** `backend/mia/connectors/adjust/connector.py:475` reuses the cached `_skad_metrics` without `fresh=True`, so after Filters Data renames a `skad_*` count a later pull with the same connector still requests the old name and publishes zero-valued old measures instead of the replacement counts; rediscover at the start of each SKAN pull and add a fake-transport regression test. Kaynak: P6 faz review.

### Kabul kriterleri
- Contract and golden tests pass for every wave-3 connector.
- Plan detection disables the streams the account cannot reach.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P7 — Link layer and automatic assignment

- **Durum:** DONE
- **Bağımlılık:** P4
- **Amaç:** Cross-source links, automatic campaign → app → project assignment, entity history and as-of queries ([link layer](docs/data/link-layer.md), [hist layer](docs/data/hist-layer.md)).

### Tasks
- [x] **P7.01 — link.campaign_app.** Automatic assignment (Google `app_id`, Meta promoted object/store URL, Apple `promotedObjectId` for `APPSTORE_APP` only, TikTok `app_id`), manual override, unsupported types stored as such; panel Unassigned flow. Kritik yol.
- [x] **P7.02 — link.store_app.** Discovery candidates plus manual confirmation in the panel. Kritik yol.
- [x] **P7.03 — Identity links (V-07).** `link.user_alias` and `link.user_identity` from source-reported keys only; test that no probabilistic matching exists. Kritik yol.
- [x] ⛓P7.03 **P7.04 — Attribution claims.** `link.acquisition_episodes` and `link.attribution_claims` (many claims per user, claim sources of [link layer](docs/data/link-layer.md)); no arbitration. Kritik yol.
- [x] **P7.05 — Entity and configuration history.** `hist.*_versions`, `hist.ad_entity_changes` (change events ∪ snapshot diffs, intervals), `hist.product_prices`, `hist.offerings`, `hist.paywall_config`, `hist.app_builds`. Kritik yol.
- [x] ⛓P7.05 **P7.06 — as_of queries.** `sql_query(as_of=…)` per the SP-07 ADR; `scn_as_of_query` (J-11). Kritik yol.
- [x] ⛓P7.04 **P7.07 — Join recipes.** Catalog join recipes (keys only, no formulas) for revenue ↔ claims ↔ campaigns and the other core questions.
- [x] ⛓P7.07 **P7.08 — scn_agent_troas_data_path (J-04).** An MCP client finds and queries the tables Q-01 needs on demo data and gets provenance.
- [x] ⛓P7.03 **P7.09 — Personal data erasure (V-01 exception).** `mia purge --user-key`: rewrite affected Parquet via identity links, clean derived tables, caches, evidence and logs, suppress-on-restore list, no re-ingest, `meta.retention_log`; `erasure:test` real. Kritik yol.
- [x] ⛓P7.01 **P7.10 — scn_app_registry_mapping (J-03) full path.** Second project reuses account connections; unassigned campaigns land in Unassigned; manual assignment persists.
- [x] ⛓P7.05 **P7.11 — App Store Connect price schedules and builds (KR4).** Pull `app_store_connect/price_schedules` (in-app purchase and subscription price schedules with price points and proceeds) and `app_store_connect/builds` (builds, app store versions, release state) into the streams declared in `mia.warehouse.config_streams` (move them to the connector's `RAW_SCHEMAS`); document the App Manager role the key needs, fixtures and the empty-to-filled `hist.product_prices`/`hist.app_builds` path; repo tag → `repo_commit` when the build names it. Kritik yol.
- [x] ⛓P7.05 **P7.12 — Google Play base plan prices and releases (KR4).** Pull `google_play/base_plan_prices` (monetization API: subscription base plans, offers and one-time products by region) and `google_play/releases` (track releases with version codes); document the Play monetization/release read permission; fixtures; `hist.product_prices`/`hist.app_builds` rows. Kritik yol.
- [x] ⛓P7.05 **P7.13 — RevenueCat offerings (KR4).** Pull `revenuecat/offerings` (offerings, packages, products, metadata, targeting) with the project configuration read permission of the v2 key; fixtures; `hist.offerings` rows. Kritik yol.
- [x] ⛓P7.05 **P7.14 — Superwall and Adapty paywall configuration (KR4).** Find out whether Superwall has a public paywall/placement configuration API (if none, document it as not available like Meta install referrer); pull `adapty/paywall_configs` (placements, paywalls, A/B variants) and, if possible, `superwall/paywall_configs`; fixtures; `hist.paywall_config` rows. Kritik yol.
- [x] ⛓P7.05 **P7.15 — Versions of the remaining core facts.** `hist.<fact>_versions` with `valid_from`/`valid_to`/`retracted_at` (the P7.05 replay pattern, checked against `mia.lake.replacement.resolve`) for every other `core` fact table (store, revenue, MMP, GA4, ad revenue, Apple Ads and Google asset facts) under its declared rule; the open versions equal `core`. Kritik yol.
- [x] ⛓P7.06 **P7.16 — `parse_as_of` rejects out-of-range instants cleanly.** `parse_as_of` (`backend/mia/mcp/sandbox/compiler.py:291`) lets `OverflowError` escape from `moment.astimezone(UTC)` for `as_of="9999-12-31T23:59:59-05:00"` or `"0001-01-01T00:00:00+05:00"`; `ReadService.sql_query` catches only `SandboxRejected`, so the call ends as an unhandled tool exception instead of the clean `as_of must be an ISO 8601 ...` rejection. Catch `OverflowError` (and guard the `strftime` literal at `compiler.py:462` for years below 1000) and raise `SandboxRejected("as_of", _AS_OF_FORMAT)`; test both extreme values give the clean rejection. Kritik yol. Kaynak: KARAR faz review.
- [x] **P7.17 — Erasure matches integer identifier leaves.** Arrow integer leaves are never compared with erased ids in `backend/mia/lake/suppression.py`, so a GA4/BigQuery `user_id` event parameter sent as `int_value` (or any integer id column) is not erased; compare integer leaves under personal-id fields as their decimal text, without matching integer metadata siblings (P7 review rx2 rule); regression test on the GA4 export schema. Kritik yol. Source: P7 late review rx2 (preexisting).

### Kabul kriterleri
- `scn_app_registry_mapping`, `scn_agent_troas_data_path`, `scn_as_of_query` pass.
- V-07 test proves there is no probabilistic matching.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P8 — GitHub integration

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P4
- **Amaç:** Projects are linked to their repos and the agent can read code safely ([github](docs/integrations/github.md)).

### Tasks
- [x] **P8.01 — PAT connection and repo binding.** Account-level fine-grained PAT (several orgs allowed, expiry shown), project ↔ repo binding with monorepo `paths` and role; wizard step 7 offers the same binding (skippable).
- [x] ⛓P8.01 **P8.02 — Repo sync.** `git clone --depth 1 --filter=blob:none` into `/data/repos`, hourly fetch, `sync_request`, optional `repo_log` depth (default 500 commits); git subprocess egress inventoried (S-11).
- [x] ⛓P8.02 **P8.03 — Repo tools (S-04).** `repo_list`, `repo_tree`, `repo_search` (ripgrep), `repo_read`, `repo_log`; path normalization, `..`/symlink escape blocked, deny list, untrusted marking; `repo:test`. Kritik yol.
- [x] ⛓P8.03,P5.02 **P8.04 — scn_funnel_with_repo (J-06).** GA4 fixture + repo fixture: the agent locates the funnel break and answers with file and line references.
- [x] ⛓P8.03 **P8.05 — repo_search reports truncation caused by the per-file match cap.** `run_ripgrep` (`backend/mia/repos/ripgrep.py:90`) passes `--max-count 50`, so a file with more than 50 matching lines stops at 50, ripgrep exits successfully and `more=false`; with `max_results=200` the MCP response says `truncated=false` although matches were omitted (reproduced on the 579-line `read.py` with pattern `^`). Report truncation when a file hits the per-file cap (or raise the cap to the remaining budget); test a file with more matching lines than the cap gives `truncated=true`. Kritik yol. Kaynak: P8 faz review.
- [x] ⛓P8.03 **P8.06 — repo_read preserves or reports clipped long lines.** `_cut_line` (`backend/mia/repos/read.py:445`) drops everything after character 2,000 before budget handling, yet `repo_read` returns `truncated=false`, `notes=[]` and `next_start_line=null`, so a file with one 5,000-character line reaches the agent as an apparently complete read with no way to get the rest. Mark clipped lines (note + `truncated=true`) and give a way to read the remainder; test a 5,000-character line is reported as clipped. Kritik yol. Kaynak: P8 faz review.
- [x] ⛓P8.03 **P8.07 — Decode Git filenames before scope and deny-list checks.** The `repo_log` changed-file parser (`backend/mia/repos/read.py:560`) reads Git's default `--name-only` output, which C-quotes non-ASCII paths, as literal names: for `café/view.dart` and `café/.env` monorepo scope checks drop the legitimate file and the deny list misses the quoted `.env` (it ends with a quote). Use unambiguous framing (`-z` / `core.quotePath=false`) and decode paths before filtering; test both files with a non-ASCII directory. Kritik yol. Kaynak: P8 faz review.
- [x] ⛓P8.03 **P8.08 — Apply the response budget to repo_list.** `repo_list` (`backend/mia/mcp/repo_tools.py:248`) returns every repository row and monorepo path with no budget check, pagination or truncation flag; one repository with 50 paths of ~700 characters gives ~35 KB, above the default 24 KB budget, and more repositories exceed the maximum. Budget the response like the other repo tools (truncation flag + cursor or clipped paths); test an oversized binding set stays within the budget and reports truncation. Kritik yol. Kaynak: P8 faz review.
- [ ] ⛓P8.06 **P8.09 — repo_read fits the clipped-line metadata into the response budget.** `repo_read` (`backend/mia/mcp/repo_tools.py:439`) fits the lines to the budget first and adds `clipped_lines` and the explanatory notes afterwards, so a file of 100 ASCII lines of 3,000 characters read with `budget=20000` keeps 29 clipped lines and the response measures 60,769 bytes, above the 60,000-byte maximum. Budget the complete response including the clipping metadata; test that case stays within the budget. Kritik yol. Kaynak: P8 faz review.
- [ ] ⛓P8.08 **P8.10 — repo_list keeps a short sync error when the default branch is what overflows.** The row-cutting loop in `repo_list` (`backend/mia/mcp/repo_tools.py:261`) cuts the `error` key before `default_branch`: a first row with a short sync error (`auth failed`) and a 255-astral-character default branch exceeds the room, the error shrinks to `...` with a note saying the sync error was cut, and only then is the branch cut, so the agent loses the actionable error for no reason. Cut `default_branch` first, or cut a key only when cutting it can bring the row under the target; test that case keeps the full error. Kritik yol. Kaynak: P8 faz review.

### Kabul kriterleri
- `repo:test` and `scn_funnel_with_repo` pass.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P9 — Approved write engine

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P5, P6, P7, P8
- **Amaç:** Agents propose ad changes; MIA applies them only after per-action human approval in the panel, within guardrails, and proves the result ([approval engine](docs/writes/approval-engine.md)).

### Tasks
- [x] **P9.01 — Proposals and state machine.** `actions_propose` (binding check U-09, live read, validation, before/after diff, evidence snapshot, inverse), `actions_cancel`, `actions_list`/`actions_get`, `actions_capabilities`, 24 h expiry, plans. Kritik yol.
- [x] ⛓P9.01 **P9.02 — Guardrails (S-05).** Defaults of [guardrails](docs/writes/guardrails.md), write master switch off, per-platform/per-action enablement, reservation incl. pending and unknown actions. Kritik yol.
- [x] ⛓P9.02 **P9.03 — Approval and executor isolation.** `ApprovalService` with HMAC-signed single-use approvals bound to the payload digest, re-checks, stale detection, dispatch intent, per-entity lock, unknown → reconciliation, read-back, immutable audit; `writes:guard` and `writes:recovery` real. Kritik yol.
- [x] ⛓P9.03 **P9.04 — Panel Actions.** Per-action review with rationale as plain text below the platform diff (S-08), re-authentication for high-risk actions, approve-all rules, undo as a new proposal, guardrail settings and master switch. Kritik yol.
- [x] ⛓P9.03 **P9.05 — Write credentials (D-13).** "Enable writes" step per connection; write scopes requested and stored only then. Kritik yol.
- [x] ⛓P9.03 **P9.06 — Google Ads writes.** Status, campaign budget, tCPA/tROAS value (no strategy change), location criteria, App ad group pause per SP-09, legacy App campaigns rejected. Kritik yol.
- [x] ⛓P9.03 **P9.07 — Meta writes.** Status, budget at the right level, bid/ROAS floor, full-object `geo_locations` write, 4 budget changes per set per hour, `manual_required` for API-locked Advantage+. Kritik yol.
- [x] ⛓P9.03 **P9.08 — Apple Ads writes.** Campaign status/`dailyBudget`/`countryOrRegion`, ad group bid (`MANUAL_CPT`, `MAX_CONVERSIONS` warning), keywords add/status/bid, negative keywords. Kritik yol.
- [x] ⛓P9.03,P6.04 **P9.09 — TikTok writes.** Status, budget per CBO rule, bid fields (`roas_bid` 0.01–10), `location_ids`. Kritik yol.
- [x] ⛓P9.03 **P9.10 — manual_required fallback.** "Apply manually in the platform UI" step with direct link, verified by read-back and audited. Kritik yol.
- [x] ⛓P9.06,P9.07,P9.08 **P9.11 — scn_propose_approve_execute (J-05).** Fake APIs, every action type: stale, guardrail violation, partial success, undo; plus `scn_project_isolation` write side. Kritik yol.
- [ ] ⏸M04 ⛓P9.11 **P9.12 — Real-account write (K4).** One small reversible action on a real account through the full flow; MV row (may run with P11).
- [x] ⛓P9.11 **P9.13 — Do not count unchanged dependencies as partially applied changes.** Reconciliation (`backend/mia/actions/approval.py:560`) matches routing or strategy dependencies against `action.after`: a Google campaign budget change from USD 50 to 60 that gets HTTP 503 without applying becomes unknown, then the unchanged `budget_resource` matches and the action is reported `reconciled_partially_applied` although the budget stays 50, the increase reservation is kept and an unusable undo is offered. Decide partial success only from fields whose proposed value differs from before; test the 503-without-apply case reconciles as not applied. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.11 **P9.14 — Enforce the response budget after removing evidence and events.** `_fit` (`backend/mia/mcp/action_tools.py:226`) only drops evidence rows and events, so a valid Apple `keywords_add` proposal with fifty 80-character keywords still serializes to at least 26,753 bytes (default budget 24,000) and larger plans exceed the maximum budget because `params`, `before`, `diff` and `inverse` are never reduced or paged. Clip or page those fields with a truncation flag (or refuse with a clear error) so every result fits the budget; test the fifty-keyword proposal stays within the default budget and reports truncation. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.11 **P9.15 — Proposal evidence scrub covers numeric JSON cells.** `_scrub_json` (`backend/mia/lake/erasure.py:339`) scrubs only `str` values, while `_cell` in `mcp/action_tools.py` keeps int and float evidence cells as JSON numbers; an erased identifier that is numeric in a query result (for example an integer user id) stays in `action_proposals.evidence` after erasure, although the sibling `_scrub_audit` would remove it from raw JSON text. Scrub the raw JSON text or match `str(number)` in `_scrub_json`; test an erased integer id is removed from saved evidence. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P7.05 **P9.16 — `mia_action` evidence in `hist.ad_entity_changes`.** Publish the applied actions of the action log into the warehouse (no secrets, project-scoped) and add `evidence = mia_action:<id>` rows (field, old, new, applied time, read-back) next to the change events and snapshot diffs. Kritik yol.
- [ ] ⛓P9.14 **P9.17 — Budget clipping keeps the guardrail check outcome.** `_clip` in `_fit` (`backend/mia/mcp/action_tools.py:251`) keeps only max(items,3)=3 keys of a nested dict, so at the (3,40), (1,24) and (0,0) clip levels a stored guardrail check `{rule, limit, value, result}` (`backend/mia/actions/guardrails.py:417`) loses `result` in `action.guardrails` and in `actions_propose` `guardrails[].checks`, and the agent sees checks with no outcome (low impact: the action is marked truncated and stored checks are always `pass`). Keep `result` (and the other outcome keys) when clipping guardrail checks, or drop whole checks with a note; test a proposal clipped to the (0,0) level still shows every kept check's result. Kritik yol. Kaynak: P9 faz review.

### Kabul kriterleri
- `writes:guard` and `scn_propose_approve_execute` pass (all action types; stale, guardrail violation, partial success, undo).
- At least one small reversible action on a real account (K4; may happen in P11).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P10 — Remote access, OAuth, backup and upgrade

- **Durum:** BLOCKED
- **Bağımlılık:** P9
- **Amaç:** claude.ai and ChatGPT can connect over HTTPS with OAuth 2.1, and installs can be backed up, restored and upgraded before the pilot.

### Tasks
- [x] **P10.01 — OAuth 2.1 authorization server.** RFC 9728 metadata, 401 + `WWW-Authenticate`, PKCE, RFC 8707, RFC 9207 `iss`, consent = panel login; `oauth:test`. Kritik yol.
- [x] ⛓P10.01 **P10.02 — Client registration.** CIMD through a restricted fetcher (S-11), pre-registration, optional DCR; `ssrf:test` covers CIMD and download URLs. Kritik yol.
- [x] ⛓P10.02 **P10.03 — scn_oauth_remote_client.** A read-only token cannot reach write tools; full remote client flow on fixtures. Kritik yol.
- [x] **P10.04 — Public access paths (S-09).** Compose `public` profile with Caddy, Cloudflare Tunnel and Tailscale Funnel guides; the panel refuses an HTTP public URL.
- [x] **P10.05 — Backup and restore.** Generation-boundary backup (writer barrier, online `state.sqlite` backup, pinned lake manifest), daily local backups (keep 7), `mia backup` to a remote target, `mia restore` with integrity check and rebuild. Kritik yol.
- [x] ⛓P10.05 **P10.06 — Upgrade path.** Version check (and the opt-in update check of `updates.check`, P2.09, through an egress allowlist, U-05), automatic pre-backup, migrations, background model rebuild, rollback instructions, `lake_format_version`; `scn_backup_restore_upgrade` (J-10) incl. destroyed volume and crashes between ingestion steps. Kritik yol.
- [ ] ⏸M10 ⛓P10.03 **P10.07 — Real remote clients (K4).** claude.ai custom connector and ChatGPT developer mode against a public HTTPS install; MV row.
- [x] **P10.08 — A panel bearer whose secret starts with `at_` is verified as a panel token.** `OAuthTokenVerifier.verify_token` (`backend/mia/oauth/server.py:625`) sends every `mia_at_…` bearer only to `OAuthStore.verify`; a panel token is `mia_` + `token_urlsafe(32)`, so about 1 in 262,144 begins with `at_` and a valid panel token gets 401. Fall back to the panel verifier when the OAuth store does not know the hash (or give OAuth tokens a prefix panel tokens cannot produce); regression test with a forced `at_` secret. Kritik yol. Source: P10 phase review (late review, P10-RX-5).

### Kabul kriterleri
- `scn_oauth_remote_client` and `scn_backup_restore_upgrade` pass.
- Real connection with a claude.ai custom connector and ChatGPT developer mode (K4).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P11 — Pilot: BubiApps' own apps

- **Durum:** NOT_STARTED
- **Bağımlılık:** P10
- **Amaç:** Proof that v1 is useful on real data ([core questions](docs/product/core-questions.md)).

### Tasks
- [x] **P11.01 — Pilot app proposal.** List BubiApps apps that use RevenueCat and Firebase and have ad spend; propose 2–3 (at least one iOS + Android, at least one with ad revenue) for M06.
- [x] **P11.02 — eval_agent_pack.** A fixed agent answers Q-01…Q-08 over MCP on demo data; an external evaluator compares numbers with the known truths; expected refusals on unsupported questions. Kritik yol.
- [ ] ⏸M04,M06,M10 **P11.03 — Pilot install and backfill.** Install on the pilot server, connect every source of the pilot apps, complete backfill; record friction per step.
- [ ] ⏸M04,M06,M10 ⛓P11.03 **P11.04 — Reconciliation test.** Script compares 30-day spend per network, store revenue and RevenueCat revenue with platform UI totals (±2% with a known-reasons list); ingestion quality, not a MIA metric.
- [ ] ⏸M06 ⛓P11.03 **P11.05 — Q-01…Q-08 sessions (K4).** One Claude Code session per question with provenance; MV rows for the product owner's judgment.
- [ ] ⏸M04 ⛓P11.03 **P11.06 — Pilot write.** One approved write applied and verified on a pilot app (closes P9.12 if still open).
- [ ] ⛓P11.03 **P11.07 — Write semantics documented.** Validation and read-back meaning per platform × action type in [action catalog](docs/writes/action-catalog.md).
- [ ] ⛓P11.03 **P11.08 — Friction fixes.** Fix the recorded setup friction (top 3 credential steps get extra automation, R-02) before P12.
- [ ] ⛓P11.03 **P11.09 — GitHub repos in the pilot.** Bind pilot repos with the M11 PAT and check J-06/J-08 paths on real code.
- [x] **P11.10 — eval_agent_pack checks app and country breakdowns on their own.** `evaluate()` (`backend/tests/eval/evaluator.py:238`) never checks Q-01's app breakdowns and checks country amounts only by their sum, so fabricated app values or every amount on an invalid country still pass; compare each app/platform and country row with the known truths; test with a tampered answer. Source: P11 phase review (late review, P11-RX-1).
- [x] **P11.11 — eval_agent_pack checks the Q-08 attribution figures.** `evaluate()` (`backend/tests/eval/evaluator.py:284`) never validates `claimed_installs`, `paying_users` and `paying_users_with_claim`, so negative or impossible figures (or a regression that loses every user-to-claim match) pass; compare them with independent expectations from the demo truths; test with a tampered answer. Source: P11 phase review (late review, P11-RX-2).
- [ ] **P11.12 — Known-truths format paragraph describes version 3.** The 'Known-truths format (P0.14)' bullet in `docs/connectors/testing.md:12` still describes version 1 (`{"format", "version": 1, "seed", "computed_by_mia", "spend", "installs", "cohort_revenue"}`), while `backend/mia/demo/truths.py:34` writes version 3 with `country` on spend and cohort rows, `installs_claimed` on spend rows and a `paying_users` list; the 'Demo generator v1 (P1.13)' bullet already says version 3, so the file contradicts itself and a truths file built from the P0.14 bullet is rejected by the loader. Update the bullet to the version 3 shape. Kaynak: P11 faz review.

### Kabul kriterleri
- Reconciliation within tolerance; `eval_agent_pack` passes.
- The agent answers Q-01…Q-08 with MIA data and provenance in a way the product owner finds correct; unsupported parts stated explicitly.
- Write semantics documented; one approved write applied and verified; setup friction listed and closed.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P12 — Open source launch preparation

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P11
- **Amaç:** The repo is ready to go public: docs, governance, site, release pipeline and brand ([open source](docs/product/open-source.md), [launch](docs/product/launch.md)).

### Tasks
- [x] **P12.01 — Public repo files.** README (GIF/short video, 3-step install), CONTRIBUTING (connector guide), CODE_OF_CONDUCT, SECURITY.md, issue/PR templates, CHANGELOG (Keep a Changelog).
- [x] **P12.02 — Maintainer live-check routine (R-01).** `mia dev live-check` per connector, `connector-health` report, `docs/deprecations.yaml` dates, maintenance task opened 60 days before a shutdown; routine files for `/home/mahir/routines` in `infra/routines/mia-connector-health/` (install: P12.12).
- [x] **P12.03 — install.sh.** Short readable installer (checks Docker, creates `~/mia`, generates the master key, fetches compose, starts, prints the panel URL).
- [x] **P12.04 — Release workflow.** Maintainer-dispatched `release` on `v*` tags: buildx multi-arch, cosign signature, SBOM, release notes; self-hosted only.
- [x] **P12.05 — getmia.dev site.** Astro Starlight in `site/`: landing per [launch](docs/product/launch.md), docs with data dictionary generated from the catalog and MCP tool reference generated from schemas.
- [x] **P12.06 — Brand assets.** Logo, color and typography shared by `site/` and README.
- [ ] ⏸M12 **P12.07 — mcp_exposure defaults (S-10).** Apply the legal review outcome to exposure defaults and docs.
- [ ] ⏸M02,M08 ⛓P12.05 **P12.08 — Site deploy.** Deploy getmia.dev with approved logos and the chosen analytics (never product telemetry, U-05).
- [ ] ⏸M20 ⛓P12.01,P12.03 **P12.09 — Fresh-install run (K4).** A new person or a fresh agent completes J-01 from the README on a clean machine without help; MV row.
- [ ] ⏸M07,M13,M14 ⛓P12.09 **P12.10 — Go public.** Enable Discussions and the public roadmap, confirm the CLA bot and isolated runner, flip visibility.
- [x] **P12.11 — ECB Accept drift (live-check finding).** The P12.02 live check got HTTP 406 from `data-api.ecb.europa.eu` for the pinned `Accept: application/vnd.sdmx.data+csv;version=1.0.0` (`text/csv` answers 200): find the media type the portal serves now, update the T-08 constant, `docs/deprecations.yaml`, fixtures and the connector doc; `mia dev live-check ecb_fx` ok.
- [ ] ⏸M21 **P12.12 — Install the live-check routine (P12.02 follow-up).** After the P12.02 work is merged to `main` (the routine runs `run.sh` from `/home/mahir/Documents/mia`), run `infra/routines/mia-connector-health/install.sh`, `bin/routine-run mia-connector-health --dry-run`, `bin/routine-sync --only mia-connector-health` and commit it through the routines repo's PR flow; one scheduled run writes `~/.local/state/mia-connector-health/latest.md`. Live credentials stay empty until M04/M17. `test_connector_health_routine` checks the installed copy matches. Install, dry run, sync and routines PR #15 are done (2026-11-03); the report so far came from a manual `run.sh` run, so the box stays open until the first scheduled run (M21) is confirmed.
- [x] ⛓P12.05 **P12.13 — Landing session recording (P12.05 follow-up).** Replace the landing's "Talk to your agent" text transcript (`site/src/content/docs/index.mdx`) with a short recording of a real Claude Code session against the demo data (launch block 4); keep the file small and free of third-party players; `site:check` green.
- [x] **P12.14 — Credential file parser: quoted value with trailing space or comment.** `open()` in `infra/routines/mia-connector-health/run.sh:43` treats `MIA_A_ID="abc" ` (trailing space or ` # note` after the closing quote) as an unclosed quote and swallows the following lines into that value, so later connectors are never exported, report `not_configured` and silently drop out of monitoring; close the quote at the matching quote, ignore trailing whitespace/comments, add a regression test. Kaynak: P12 faz review.

### Kabul kriterleri
- A new person (or a fresh agent) completes J-01 from the README without help on a clean machine.
- All gates green; product owner approval.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## Manual tasks — outside the system

| # | Task | Why | Blocks | Durum |
|---|---|---|---|---|
| M01 | Approve the private repo `BubiApps-LTD/mia` | Development home | P0 | DONE (repo exists, private; 2026-10-30) |
| M02 | Register `getmia.dev` (optional `usemia.dev`); choose hosting (Cloudflare Pages / GitHub Pages) and site analytics (default: cookieless Cloudflare Web Analytics or none) | Landing and docs site; register early | P12.08 | OPEN |
| M03 | Register the self-hosted runner on this Ubuntu machine with labels `self-hosted, linux, mia-ci`, as a service (location decided 2026-10-30) | Manual CI runs | P0.13 | OPEN |
| M04 | Pilot read credentials: RevenueCat v2 key (+ export bucket), ASC API key (Admin for first setup), Play service account, Google Cloud OAuth client (Google Ads + AdMob), Meta system user token, Apple Ads API user + ES256 key, GA4 service account, MAX report key, MMP tokens if any; write credentials in P9 | Real fixtures, spikes, live-check, pilot | P4.01, P4.14, P4.15, P5.07, P9.12, P11.03 | OPEN |
| M05 | TikTok for Business developer registration and app approval (company email and site; 2–3 business days) | TikTok onboarding (SP-11) | P6.09 | OPEN |
| M06 | Confirm the pilot app list proposed by P11.01 ([pilot apps](docs/product/pilot-apps.md)) | Pilot scope | P11.03–P11.05 | OPEN |
| M07 | Approve making the repo public | Launch (D-15) | P12.10 | OPEN |
| M08 | Approve source logo usage guidelines for the landing page | Brand compliance | P12.08 | OPEN |
| M09 | Trademark search for "MIA – Mobile Intelligence Agent" (TÜRKPATENT, EUIPO/WIPO) | "MIA" alone is weak (R-07) | — | OPEN |
| M10 | Pilot server (an existing BubiApps server or this machine) and a public HTTPS name | Pilot and remote clients | P10.07, P11.03 | OPEN |
| M11 | GitHub fine-grained PAT for the pilot repos (Contents: read, Metadata: read) | Repo sync on real code | P11.09 | OPEN |
| M12 | Legal review of platform data terms vs sending data to the user's LLM provider over MCP (D-23) | `mcp_exposure` defaults | P12.07 | OPEN |
| M13 | Approve the CLA text and install CLA Assistant | No external PR without CLA (D-17) | P12.10 | OPEN |
| M14 | Move the CI runner to an isolated VM before the repo goes public | Fork-safety (D-16) | P12.10 | OPEN |
| M15 | Set the GitHub Actions budget to $0 with stop-at-limit; keep CodeQL default setup, Copilot code review and Pages "build with Actions" off | No hosted minutes | — | OPEN |
| M16 | Launch posts and MCP directory listings ([launch sequence](docs/product/launch.md#launch-sequence-undated)) | Public announcement | after P12 | OPEN |
| M17 | Read access for the P6 account checks: Superwall org API key (`data:read`), Adapty export bucket, Adjust API token, Tenjin access token (a free-plan token answers the per-plan question), AppsFlyer V2 token with SKAN access (trial accounts where BubiApps has none) | Facts the official docs leave open in SP-14, SP-15, SP-17 | P6.10 | OPEN |
| M18 | Publish a conduct reporting contact on the BubiApps-LTD GitHub organization profile (or give a dedicated address for `CODE_OF_CONDUCT.md`) | Code of Conduct enforcement contact | P12.10 | OPEN |
| M19 | Install `cosign`, `syft` and arm64 binfmt/QEMU on the runner (with M03), then dispatch the first `release` on a `v*` tag after the version bump and changelog section | First published, signed multi-arch image ([release workflow](docs/product/open-source.md#release-workflow)) | P12.09 | OPEN |
| M20 | Have a new person (or a fresh agent you start yourself) follow the README on a clean machine through J-01 without help, and record the result as an MV row | K4 fresh-install evidence; the /faz chain cannot judge its own README run | P12.09 | OPEN |
| M21 | After the first scheduled `mia-connector-health` run (Thu 2026-11-05 07:30 Istanbul), check that its T3 thread finished and `~/.local/state/mia-connector-health/latest.md` points at that day's report; then mark this row DONE | P12.12 acceptance: one scheduled run writes the report; the /faz chain cannot wait for the schedule | P12.12 | OPEN |

## Manual verification queue

| # | Task | Steps (short) | Platform | Durum |
|---|---|---|---|---|
| MV-01 | P0.17 | Connect Cursor to `python -m spikes.sp08 serve` (or the P3 server) over HTTP with the bearer header; call `spike_echo` ([ADR-0027](docs/architecture/adr/0027-sp08-mcp-sdk-2-fastapi-mount-and-bearer-hook.md)) | desktop | OPEN |
| MV-02 | P0.17 | Gemini CLI with a signed-in Gemini account: let the model call `spike_echo` (connection and tool listing already verified) | desktop | OPEN |
| MV-03 | P3.16 | Demo install (`mia init`, `demo`, `rebuild-warehouse`, `mcp-token create`, server on `127.0.0.1:8790`): connect Cursor with the printed `.cursor/mcp.json`, let the model call `projects_list` and `sql_query`; screenshot Cursor, Claude Code and Codex CLI doing the same (CLI runs already verified headless, [server](docs/mcp/server.md#real-clients-p316-k4)) | desktop | OPEN |

## Release blockers above phases
- A `metrics:guard`, `writes:guard`, `sandbox:test`, `isolation:test` or `secrets:test` violation on the main branch.
- An open row in the manual verification queue.
- A restore drill from backup not yet done (`scn_backup_restore_upgrade`).
- Any GitHub-hosted runner or PR/push trigger in `.github/workflows/`.

## Run Log
The log lives in [RUNLOG.md](RUNLOG.md) (append-only). Archive: `docs/run-log/`. Closed phases: `docs/todo/archive.md`.
