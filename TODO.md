# MIA Master TODO — P0 → P13

- **Plan version:** 1.0 · **Baseline:** 2026-10-30 · **Source blueprint:** v1 ([docs/blueprint/mia-blueprint-v1.md](docs/blueprint/mia-blueprint-v1.md) §24–§28)
- **Overall status:** v1 built through P10; internal pilot on BubiApps' own apps runs before going public ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)); the panel UX round (P13) comes first ([ADR-0035](docs/architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md)).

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
| P4 | BLOCKED | Connector wave 1 | P4.17 (⏸M22; P4.18, P4.25 ⏸M22; P4.22 ⏸M23; P4.01–P4.16, P4.19–P4.21, P4.23, P4.24, P4.26 done, phase recorded; Meta docs-verified, ADR-0033; Apple Ads checked on the owner's account in P11.19–P11.24) |
| P5 | DONE | Connector wave 2 | — (P5.09 skipped, ADR-0033; P5.01–P5.08, P5.10 done, phase recorded) |
| P6 | DONE | Connector wave 3 | — (P6.09, P6.10 skipped, ADR-0033; P6.01–P6.08, P6.11, P6.12 done, phase recorded) |
| P7 | DONE | Link layer and automatic assignment | — (P7.01–P7.17 done, phase recorded) |
| P8 | DONE | GitHub integration | — (P8.01–P8.11 done, phase recorded) |
| P9 | BLOCKED | Approved write engine | P9.12 (⏸M22; P9.01–P9.11, P9.13–P9.17 done, phase recorded) |
| P10 | BLOCKED | Remote access, OAuth, backup | P10.07 (⏸M24 public HTTPS name; P10.01–P10.06, P10.08 done, phase recorded) |
| P11 | BLOCKED | Pilot | P11.03 (waits on P13 (O-06, closed with G-VISUAL M25) and ⏸M22 owner panel setup; pilot server up 2026-11-04; P11.04–P11.09 wait on P11.03; P11.01, P11.02, P11.10, P11.11, P11.12 done, phase recorded; P11.13 done: the app's scheduler pulls connections; P11.14 done: pilot connectors pull through the app with backfill and gap scan; P11.15 done: Superwall paywall_configs pulls through the app; P11.16 done; P11.19–P11.24 done: Apple Ads on the real Platform API; P11.25–P11.27 open (Apple Ads entity parsing, write field names, pagination totals; P11 review); phase recorded after P11.13, after P11.14–P11.16 and after P11.19–P11.24, K2 PASS) |
| P12 | BLOCKED | Open source launch preparation | P12.12 (⏸M21 waits on the first scheduled routine run; P12.09 ⏸M20 needs a person; P12.07 ⏸M12, P12.08 ⏸M02,M08, P12.10 ⏸M07,M08,M13,M14; P12.01–P12.06, P12.11, P12.13, P12.14 done, phase recorded) |
| P13 | DONE | Panel UX round | — (P13.01–P13.35 done; G-JUDGE waived by the owner, M25 done; phase recorded) |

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

- **Durum:** DONE · 18 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p2)

## P3 — MCP core

- **Durum:** DONE · 18 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p3)

## P4 — Connector wave 1 (critical for the pilot)

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P2, P3
- **Amaç:** The main data for Q-01…Q-05 from RevenueCat, App Store Connect, Google Play, Google Ads, Meta Ads, Apple Ads and ECB FX ([source catalog](docs/connectors/README.md)).

Each connector task covers auth, `discover()`, `test_connection()`, streams, normalized models and catalog files, contract and golden tests, `scn_connect_source_fixture`, `live_get` for ad networks and the panel setup guide. Until M04 is done, fixtures are built from the official API documentation and marked `fixture_origin: docs`; P4.14 re-records them from real accounts.

**Owner accounts are read-only (owner rule, 2026-11-04).** The M04 credentials are the owner's live production accounts: only read calls are allowed. Any state-changing call needs the owner's explicit permission first, including hidden ones: RevenueCat v1 `GET /v1/subscribers/<id>` creates the customer, Google Play `POST …/edits` opens an edit, App Store Connect `POST /analyticsReportRequests` creates a request. A step that only a write could do is recorded `NOT RUN` with the reason and raised as a product question; it is never run to make a task pass.

### Tasks
- [x] **P4.01 — SP-03 spike: RevenueCat.** Real key: the PX Clip Downloader (PX v4) project key from M04; no export bucket is available yet, so the export column mapping is taken from the official docs and marked as such. Map export columns to `core.transactions`, `core.customer_attributes` and attribution fields; time the REST scan at 10k/100k/1M customers. Result → ADR and [revenuecat](docs/connectors/revenuecat.md).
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
- [x] **P4.14 — Real-account fixtures and live-check (K4): RevenueCat, Google Play.** Re-record these fixtures with `mia dev record`, run `mia dev live-check` per connector, fix differences (App Store Connect moved to P4.25: it needs the vendor number). Credentials from M04: `~/.config/mia/credentials/live.env` (outside the repo, same keys as the owner routine's `~/.config/routines/mia-connector-health.env`, where the ASC and Play lines stay commented `#PENDING-P4.19` until P4.19 is on `main`). Every live call runs through the P4.19 read-only guard; App Store Connect Analytics Reports requests are not created (read only the ones that already exist). P4.15 found two differences to fix here: the real Play report bucket is named `pubsite_prod_<number>` (no `rev_`) and `MIA_PLAY_BUCKET` holds a folder path, which the connector's bucket check refuses; the docs-built App Downloads Standard header carries the Detailed-only `Source Info`, `Campaign` and `Page Title` (`test_sp06_asc` pins the gap; moved to P4.25 with the other ASC fixtures). Outcome: account fixtures `tests/fixtures/connectors/{revenuecat,google_play}/account/` (`mia dev record --probe`, `fixture_origin: account`, RevenueCat account rules pseudonymise customer ids in paths, cursors and objects), live check ok for both (revenuecat 33 rows, google_play 356 rows with the bucket probe); fixed: the bucket URI folder path, `freeform_<package>.csv` cancellation files (no month), the cohortless `subscription_status` chart; Play track releases stay skipped (an edit is a write).
- [x] ⛓P4.19 **P4.15 — Account spikes: SP-06 (ASC), SP-16 (product page experiments).** Run against the M04 ASC key; each result → ADR or connector doc. Outcome: [app-store-connect](docs/connectors/app-store-connect.md#spike-outcome-sp-06-sp-16-p415); the measured SP-06 part waits on M23 (P4.22).
- [x] ⛓P4.13 **P4.16 — `sync_status` clears a stream's `last_error` and failed count once it recovers (J-09).** `sync_status` (`backend/mia/mcp/reader.py:947`) sets `last_error` on every failed job and never clears it on a later `done` job, and `failed` counts every failed job ever recorded; after an expired credential is renewed and the stream pulls again, `streams[].last_error` still shows `stopped: AuthError ...` and `mia_overview` still reports `failed_jobs > 0`, while the warning list says the stream is fine. Report only the current failure state (clear `last_error` and leave the stream out of the failed count once a later job is `done`, or label them as historical); extend `scn_expired_credential_recovery` to check both after renewal. Kritik yol. Kaynak: P4 faz review.

- [ ] ⏸M22 **P4.17 — Real-account fixtures and live-check (K4): Google Ads.** Same as P4.14 for Google Ads with the refresh token and customer ID the owner gives the agent (M22, `~/.config/mia/credentials/live.env`). Meta Ads stays docs-verified: BubiApps has no Meta account; Apple Ads is checked in P11.19–P11.25 ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [ ] ⏸M22 **P4.18 — Account spike SP-09 (Google Ads).** Split from P4.15; result → ADR or connector doc. SP-02 (Meta) stays on the docs; SP-10 (Apple Ads) ran read-only in P11.19–P11.24 ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [x] **P4.19 — Read-only guard for owner accounts in `mia dev live-check` and `mia dev record`.** Both commands send every request through a transport that passes GET/HEAD and an explicit per-connector allowlist of read-only POSTs (token exchange, GA4 `runReport`, BigQuery read sessions and query jobs, Apple Ads report queries, Superwall SQL query, …) and refuses any other method or path before it leaves the process; a stream that needs a write (App Store Connect Analytics Reports request creation, Google Play `edits` for releases) is reported as skipped with the reason instead of being called. Tests: under live-check and record, the ASC analytics and Play releases paths send no POST/DELETE to their fakes, and an allowlisted read POST still passes. After it is merged, re-enable the `#PENDING-P4.19` ASC and Play lines in `~/.config/routines/mia-connector-health.env` (owner routine, outside the repo).
- [x] **P4.20 — RevenueCat export: keep the columns the parser drops (SP-03).** Per [ADR-0032](docs/architecture/adr/0032-sp03-revenuecat-export-mapping-and-rest-scan-budget.md): add `country_source`, `product_display_name`, `effective_end_time`, `first_seen_time`, `auto_resume_time`, `enrolled_experiments_by_layer` and, when present, `first_seen_or_purchased_time`, `cancel_survey_reason` (untrusted free text, S-08), `payment_objects` to `raw.revenuecat__transactions` (NULL in older files); surface `effective_end_time`, `country_source`, `product_display_name`, `auto_resume_time` in `core.transactions` with catalog entries; update the SP-03 mapping test (`gap` → `kept`). Kritik yol.
- [x] **P4.21 — RevenueCat REST scan within budget for large projects (SP-03).** Per ADR-0032: keep three requests in flight so the scan reaches but never exceeds the declared 8/s; when the estimate at that pace exceeds 6 hours, read the customer list every night but send per-customer reads only to new customers, customers whose `last_seen_at` moved since their last complete read and a rolling slice so every customer is re-read within a bounded number of days; declare and test the new per-customer replacement rule (V-02: a failed read publishes nothing for that customer); the panel card shows the estimated duration and recommends the export and webhook paths. Tests: request pacing with a fake clock, the bounded selection, `connector:contract`, `scn_connect_source_fixture`, `replacement:test`. Kritik yol.
- [ ] ⏸M23 **P4.22 — SP-06 measured part (after the owner's permission).** On the app named in M23, create one `ONGOING` and one `ONE_TIME_SNAPSHOT` Analytics Reports request (the only write), then run `python -m spikes.sp06 probe` on the first available day and daily for a week: earliest `Date` of the snapshot (Apple documents 2024-01-01), instance cadence per granularity, segment host, Apple's day boundary; set `backfill_depth_days` and `retention_window_days` of `analytics_engagement_daily` and `analytics_downloads_daily` from the measurement (35 today, unmeasured) and update the catalog text. Finance parameters with a real `GET /v1/financeReports` once the vendor number arrives (M22). Result → [app-store-connect](docs/connectors/app-store-connect.md#spike-outcome-sp-06-sp-16-p415). Kritik yol.
- [x] **P4.23 — C-04 product page metadata snapshot (SP-16).** Results of Product Page Optimization are not in any API, but the experiments and custom product pages are: daily full snapshots of `GET /v1/apps/{id}/appCustomProductPages` (name, visible) and `/appStoreVersionExperimentsV2` with treatments (name, state, traffic share, start and end dates) → raw + `hist`, so an agent can see which page test ran when next to `core.store_installs_daily`; needs the App Manager role like P7.11 (403 → `PermissionMissing`). Fake API from the documentation, contract + golden tests, catalog, `meta.capabilities` entries stay `unavailable` for results. Kritik yol.
- [x] ⛓P4.21 **P4.24 — RevenueCat bounded scan: a refresh bound the nightly capacity can satisfy.** `plan_scan` (`backend/mia/connectors/revenuecat/budget.py:127`) caps nightly per-customer reads at what the 6-hour budget leaves (54,266 at 8/s for 1,000,000 customers), so 14 nights refresh at most 759,724 distinct customers and full coverage needs at least 19 nights, yet `bounded_advice` and the connector caveats promise every customer is re-read within 14 days, a size SP-03 explicitly considers. Derive the refresh bound from the customer count and the nightly read limit (e.g. `ceil(customers / read_limit)` nights, never below 14) and use that value in the overdue selection, `bounded_advice`, the caveats and the card text, or state honestly when no bound is reachable; test that 1M customers at 8/s report a bound of at least 19 days and that the selection meets it with a fake clock. Kritik yol. Kaynak: P4 faz review.
- [ ] ⏸M22 **P4.25 — Real-account fixtures and live-check (K4): App Store Connect.** Split from P4.14: `mia dev live-check app_store_connect` reports not_configured until `MIA_ASC_VENDOR_NUMBER` is filled (Payments and Financial Reports, M22); then re-record the ASC fixtures with `mia dev record` through the P4.19 guard, and drop the Detailed-only `Source Info`, `Campaign` and `Page Title` from the fake's App Downloads Standard header (moved from P4.14; `test_sp06_asc` pins the gap).
- [x] ⛓P4.24 **P4.26 — RevenueCat read history survives a schema-promoting compaction.** `read_history` (`backend/mia/connectors/revenuecat/budget.py:271`) counts legacy customers rows (written before `details_read` existed) as successful reads, but after the compactor merges a closed month that holds a legacy file and a newer file with the column, schema promotion fills the legacy rows with NULL and the check drops them (reproduced with in-memory Parquet files); previously read customers become "never read" and take priority capacity ahead of customers whose source state changed. Treat NULL `details_read` from a promoted legacy row as a read (or carry the legacy origin through compaction) so the history is the same before and after compaction; test with a compacted mixed-schema month. Kritik yol. Kaynak: P4 faz review.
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

- **Durum:** DONE · 10 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p5)

## P6 — Connector wave 3: revenue alternatives, TikTok and MMPs

- **Durum:** DONE · 12 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p6)

## P7 — Link layer and automatic assignment

- **Durum:** DONE · 17 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p7)

## P8 — GitHub integration

- **Durum:** DONE · 11 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p8)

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
- [ ] ⏸M22 ⛓P9.11 **P9.12 — Real-account write (K4).** One small reversible action on a real account through the full flow; MV row (may run with P11).
- [x] ⛓P9.11 **P9.13 — Do not count unchanged dependencies as partially applied changes.** Reconciliation (`backend/mia/actions/approval.py:560`) matches routing or strategy dependencies against `action.after`: a Google campaign budget change from USD 50 to 60 that gets HTTP 503 without applying becomes unknown, then the unchanged `budget_resource` matches and the action is reported `reconciled_partially_applied` although the budget stays 50, the increase reservation is kept and an unusable undo is offered. Decide partial success only from fields whose proposed value differs from before; test the 503-without-apply case reconciles as not applied. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.11 **P9.14 — Enforce the response budget after removing evidence and events.** `_fit` (`backend/mia/mcp/action_tools.py:226`) only drops evidence rows and events, so a valid Apple `keywords_add` proposal with fifty 80-character keywords still serializes to at least 26,753 bytes (default budget 24,000) and larger plans exceed the maximum budget because `params`, `before`, `diff` and `inverse` are never reduced or paged. Clip or page those fields with a truncation flag (or refuse with a clear error) so every result fits the budget; test the fifty-keyword proposal stays within the default budget and reports truncation. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.11 **P9.15 — Proposal evidence scrub covers numeric JSON cells.** `_scrub_json` (`backend/mia/lake/erasure.py:339`) scrubs only `str` values, while `_cell` in `mcp/action_tools.py` keeps int and float evidence cells as JSON numbers; an erased identifier that is numeric in a query result (for example an integer user id) stays in `action_proposals.evidence` after erasure, although the sibling `_scrub_audit` would remove it from raw JSON text. Scrub the raw JSON text or match `str(number)` in `_scrub_json`; test an erased integer id is removed from saved evidence. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P7.05 **P9.16 — `mia_action` evidence in `hist.ad_entity_changes`.** Publish the applied actions of the action log into the warehouse (no secrets, project-scoped) and add `evidence = mia_action:<id>` rows (field, old, new, applied time, read-back) next to the change events and snapshot diffs. Kritik yol.
- [x] ⛓P9.14 **P9.17 — Budget clipping keeps the guardrail check outcome.** `_clip` in `_fit` (`backend/mia/mcp/action_tools.py:251`) keeps only max(items,3)=3 keys of a nested dict, so at the (3,40), (1,24) and (0,0) clip levels a stored guardrail check `{rule, limit, value, result}` (`backend/mia/actions/guardrails.py:417`) loses `result` in `action.guardrails` and in `actions_propose` `guardrails[].checks`, and the agent sees checks with no outcome (low impact: the action is marked truncated and stored checks are always `pass`). Keep `result` (and the other outcome keys) when clipping guardrail checks, or drop whole checks with a note; test a proposal clipped to the (0,0) level still shows every kept check's result. Kritik yol. Kaynak: P9 faz review.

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
- [ ] ⏸M24 ⛓P10.03 **P10.07 — Real remote clients (K4).** claude.ai custom connector and ChatGPT developer mode against a public HTTPS install; MV row.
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
- **Bağımlılık:** P10, P13
- **Amaç:** Proof that v1 is useful on real data ([core questions](docs/product/core-questions.md)).

### Tasks
- [x] **P11.01 — Pilot app proposal.** List BubiApps apps that use RevenueCat and Firebase and have ad spend; propose 2–3 (at least one iOS + Android, at least one with ad revenue) for M06.
- [x] **P11.02 — eval_agent_pack.** A fixed agent answers Q-01…Q-08 over MCP on demo data; an external evaluator compares numbers with the known truths; expected refusals on unsupported questions. Kritik yol.
- [ ] ⏸M22 **P11.03 — Pilot install and backfill.** Pilot server on this machine (compose project `mia-pilot`, key in `~/.config/mia/pilot/`, tailnet-only `https://mia-pilot.example.ts.net:8790`; installed 2026-11-04, [pilot apps](docs/product/pilot-apps.md#pilot-server)). The owner creates the projects, adds the apps and connects the available sources in the panel (M22); the agent then checks every connection syncs, backfill completes, and records friction per step.
- [ ] ⛓P11.03 **P11.04 — Reconciliation test.** Script compares 30-day spend per network, store revenue and RevenueCat revenue with platform UI totals (±2% with a known-reasons list); ingestion quality, not a MIA metric.
- [ ] ⛓P11.03 **P11.05 — Q-01…Q-08 sessions (K4).** One Claude Code session per question with provenance, the agent connected to the pilot server over MCP; MV rows for the product owner's judgment. Q-05 uses Simple Kashbok's Apple Ads data (ADR-0033 note 2026-11-05); Meta and TikTok parts are stated as unsupported in the pilot ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [ ] ⏸M22 ⛓P11.03 **P11.06 — Pilot write.** One approved write applied and verified on a pilot app (closes P9.12 if still open).
- [ ] ⛓P11.03 **P11.07 — Write semantics documented.** Validation and read-back meaning per platform × action type in [action catalog](docs/writes/action-catalog.md).
- [ ] ⛓P11.03 **P11.08 — Friction fixes.** Fix the recorded setup friction (top 3 credential steps get extra automation, R-02) before P12.
- [ ] ⏸M11 ⛓P11.03 **P11.09 — GitHub repos in the pilot.** Bind pilot repos with the M11 PAT and check J-06/J-08 paths on real code.
- [x] **P11.10 — eval_agent_pack checks app and country breakdowns on their own.** `evaluate()` (`backend/tests/eval/evaluator.py:238`) never checks Q-01's app breakdowns and checks country amounts only by their sum, so fabricated app values or every amount on an invalid country still pass; compare each app/platform and country row with the known truths; test with a tampered answer. Source: P11 phase review (late review, P11-RX-1).
- [x] **P11.11 — eval_agent_pack checks the Q-08 attribution figures.** `evaluate()` (`backend/tests/eval/evaluator.py:284`) never validates `claimed_installs`, `paying_users` and `paying_users_with_claim`, so negative or impossible figures (or a regression that loses every user-to-claim match) pass; compare them with independent expectations from the demo truths; test with a tampered answer. Source: P11 phase review (late review, P11-RX-2).
- [x] **P11.12 — Known-truths format paragraph describes version 3.** The 'Known-truths format (P0.14)' bullet in `docs/connectors/testing.md:12` still describes version 1 (`{"format", "version": 1, "seed", "computed_by_mia", "spend", "installs", "cohort_revenue"}`), while `backend/mia/demo/truths.py:34` writes version 3 with `country` on spend and cohort rows, `installs_claimed` on spend rows and a `paying_users` list; the 'Demo generator v1 (P1.13)' bullet already says version 3, so the file contradicts itself and a truths file built from the P0.14 bullet is rejected by the loader. Update the bullet to the version 3 shape. Kaynak: P11 faz review.
- [x] **P11.13 — Connector pulls run in the app's scheduler.** The app's in-process scheduler (`backend/mia/app.py`, `Scheduler(..., {JobKind.REPO_SYNC: repo_sync.handle}, only_handled=True)`) has no handler for `pull`, `backfill` or `gap_fill` jobs and no `StreamPlan`s for the saved connections, so no connector is ever pulled on the pilot server: a scheduled pull is never queued, a "Sync now" pull (P13.18) waits in the queue and the panel truthfully shows "First sync queued". Register the connections' plans (`ConnectionStreamStore.plans`, held by `credential_hold`) and one pull handler per connector wrapped in `credential_guard` that decrypts the credential in the writer, writes the pull to the lake and triggers the warehouse run (T-01, U-06); test that a queued manual pull of a fake connector runs and the connection reaches "Data available". P11.03 needs it. Kaynak: P13.18 (found while building Sync now).
- [x] **P11.14 — Pilot connectors pull through the app.** The app's scheduler pulls a connection only through its connector's `pull_stream_to_lake(client, writer, stream, start, end)` (P11.13, `backend/mia/connectors/pulls.py`); RevenueCat, App Store Connect, Google Play, GA4 and Google Ads have per-stream `pull_*_to_lake` methods but no such entry point, so their jobs stop with "MIA can't pull … in this version yet". Add the entry point to each pilot connector (per-stream dispatch, the arguments it needs from the credential or the connection's bindings), queue the history backfill of a newly verified connection (`enqueue_backfill`, newest first) and give the app's scheduler a per-connection gap-scan coverage; test each with its fake API. P11.03 needs it. Kaynak: P11.13.
- [x] **P11.15 — Superwall's paywall_configs stream pulls through the app.** `connector.yaml` declares the full_snapshot stream `paywall_configs`, so the app's scheduler plans it and calls `SuperwallConnector.pull_stream_to_lake(..., 'paywall_configs', ...)` (`backend/mia/connectors/pulls.py:153`), but that method only handles `history_start` and `DATA_STREAMS` (events, transactions, hourly_summary) and raises `KeyError`; the scheduler treats it as transient, retries 5 times, ends FAILED every day, the panel shows a permanent 'Sync failed' and `hist.paywall_config` never reaches the lake. Dispatch `paywall_configs` to `pull_paywall_configs_to_lake` (and make an unknown stream a `ConnectorError`, not `KeyError`); test a planned `paywall_configs` pull with the fake API. Kaynak: P11 faz review.
- [x] **P11.19 — Apple Ads ACL and account on the real Platform API shape.** The owner's real account (2026-11-05, read-only probe) answers `GET /v1/acls` with `{"result":{"acls":[{"roles":[...],"adAccount":{"id","name","orgId"}}]}}` and currency/time zone only from `GET /v1/ad-accounts/{id}` (`timezone`, `currency`); the connector expects `data[].adAccountId/currency/timeZone/roleNames`, so `test` and `discover` fail with PermissionMissing. Parse the real shape, accept every read-capable role (Admin, API Account Manager, API Campaign Manager — returned by the real account though missing from Apple's role table —, API Account Read Only, Limited Access: API Read & Write, Limited Access: API Read Only), make `test` and `discover` report the same reason; fake API and a redacted `acls` fixture follow the real shape (no real names or IDs). Kritik yol. Kaynak: P11.19 probe (owner gave Apple Ads API access 2026-11-05).
- [x] ⛓P11.19 **P11.20 — Apple Ads entities through /query.** Every answer is wrapped in `result`; lists are `POST /v1/<entity>/query` with filters, sorting and `pagination:{offset,pageSize,fetchTotalCount}` in the body (`GET /v1/campaigns` is 404); campaigns, ad groups and keywords (`POST /v1/keywords/query` with an `adGroupId` filter) on that envelope; fake API and fixtures follow. Kritik yol.
- [x] ⛓P11.20 **P11.21 — Apple Ads reports and insights on the real shape.** Report and insights requests take `timeRange`/`filters`/`sorting` and answer in `result` with `pagination`; impression share and search term popularity included; daily report history depth recorded in the connector doc. Kritik yol.
- [x] ⛓P11.21 **P11.22 — Apple Ads audit history and scheduler pulls.** Audit history on the real shape; then `pull_stream_to_lake`, history backfill and gap scan for Apple Ads like the other pilot connectors (P11.14); fake API test that a queued pull reaches "Data available". Kritik yol.
- [x] ⛓P11.22 **P11.23 — Apple Ads write paths re-checked.** P9.08 writes against the real Platform API shape (bulk create `/v1/keywords/bulk-create` with `items[{correlationId,data}]`, PUT bodies without the entity wrapper); fake API follows; no real write (U-02, K4 rows only with the owner's approval). Kritik yol.
- [x] ⛓P11.23 **P11.24 — Apple Ads in the pilot docs.** docs/connectors/apple-ads.md "Not verified yet" items replaced by what the real account showed; pilot docs: Apple Ads in the pilot for Simple Kashbok (owner 2026-11-05, ADR-0033 note), Q-05 no longer stated as unsupported in P11.05; `docs-verified` label removed for Apple Ads.
- [ ] **P11.25 — Apple Ads entity queries on the probed shape.** The P11.21 read-only probe (2026-11-05) found the P11.20 entity query refused by the owner's real account: `sorting` takes `{field, order: ASC}` (HTTP 400 `Unrecognized field [sortOrder]`), and campaigns carry `promotedObjectId`, `dailyBudget` and `targeting` instead of `adamId`, `dailyBudgetAmount` and `countriesOrRegions` (search term popularity reads its countries from them). Fix the query body and the campaign, ad group and keyword parsing on the real shape; fake API and `entities_query.json` follow. The P11.24 probe adds: filters take `value` (`values` is HTTP 400 `REQUEST_UNRECOGNIZED_PROPERTY`), ad groups carry their bid in `bidStrategy.bid` and keywords in `bid`, and `POST /v1/negative-keywords/query` needs an `adGroupId` condition, so a campaign's own negative keywords (`live_get` of a campaign) are `campaignId` `EQUALS` plus `adGroupId` `IS_NULL` ([apple-ads](docs/connectors/apple-ads.md)). The query body (`order`, `value`, campaign negatives with `adGroupId IS_NULL`) was fixed in P11 review r1 (08800cd); the parsing is still open: P11 phase review (P11-R0-2, `backend/mia/connectors/apple_ads/entities.py:287`) found an ad group with `bidStrategy={bidStrategyType: MANUAL_CPT, bid: {...}}` raises BadResponse because `text()` rejects objects, campaigns with `promotedObjectId`, `dailyBudget.value` and `targeting.countryOrRegion` give NULL app/budget and empty countries, and keywords with `bid` give NULL bids; `live.py` parses the same way and follows. Kritik yol. Kaynak: P11.21 probe, P11.24 probe, P11 faz review.
- [ ] **P11.26 — Apple Ads writes send the Platform API field names.** P11.23 removed the entity wrapper but `request_of` (`backend/mia/connectors/apple_ads/writes.py:533`) still sends the legacy fields: `set_daily_budget` with `after.daily_budget=60` USD emits `PUT campaigns/1` with `dailyBudgetAmount`, and the builder keeps `countriesOrRegions`, `defaultBidAmount` and `bidAmount`, so the real API refuses approved writes. Send `dailyBudget`, `targeting.countryOrRegion`, `bidStrategy` and `bid` as the connector doc records; fake API refuses the legacy fields; read-back reads the same fields as P11.25; no real write (U-02). Kritik yol. Kaynak: P11 faz review.
- [ ] **P11.27 — Apple Ads pagination stops only at the advertised total.** `report_query` (`backend/mia/connectors/apple_ads/connector.py:421`) ends on an empty page even when `pagination.totalCount` says more rows exist: one row with `totalCount=2` followed by an empty page returns one row, and `pull_window_to_lake` publishes it as a complete `replace_scope` pull that removes stored rows (V-02). Raise a transient error when the rows read fall short of `totalCount` in the report, entity and audit loops, so nothing incomplete is published; fake API test with a short page. Kritik yol. Kaynak: P11 faz review.
- [x] **P11.16 — RUNLOG row with missing cells breaks gates:test.** The P13.16 row in `RUNLOG.md` (line 34, `/ceo-workflow panel UX round`) has 6 cells while the header has 9 (Artifacts, Risk/blocker, Handoff missing), so `infra/scripts/test_receipts.py::test_every_runlog_row_fills_all_cells` fails deterministically and K2 `verify:batch` is red (preexisting, not caused by P11.13). Fill the missing cells of that row (or correct it per the RUNLOG rules so the receipts test accepts it) and rerun `gates:test`. Kaynak: P11 faz review.
- [x] **P11.17 — Connect dialog: one click, a visible result, then it closes.** Pilot friction (owner, 2026-11-05): in the setup Sources step the owner pasted a RevenueCat key and clicked "Test and save"; a toast said it was added, but the dialog stayed open with an empty key field, so he could not tell whether it was saved and pasted the key twice more. Target flow for a key source: "Test and save" shows a busy state on the button ("Testing the key…" then "Saving…", inputs disabled, no double submit) → on success an inline "Connected · key works" state with the source logo for about a second → the dialog closes by itself and the list shows the source with its readiness; a shared source goes on to its Assign step instead of closing, never back to an empty form; on failure the typed key stays in the field with the error under it. Saving the same project-only source again replaces its key after a confirm instead of creating a second connection. Tests: unit for each state and the double-submit guard, e2e for setup and project Sources (dialog closed and source listed after one click). Review fix (P11.17 review): the key is tested before it is saved (`POST /api/sources/{source}/connect`), so a failed key saves nothing and no saved secret stays in a field (U-08); Replace key targets the connection Manage shows, and a replacement is refused for another project or source (U-09).
- [x] **P11.18 — "Save and exit" leaves the wizard, not the session.** Pilot friction (owner, 2026-11-05): "Save and exit" in the setup wizard signs out (`POST /api/auth/logout`), so signing in again lands on the same step. Rename it "Finish later" and send the owner to the panel (Projects) with the session kept and a "Continue setup" item at the top of the setup checklist that returns to the saved step; Sign out stays only in the account menu and the wizard header; tests that the session survives and the checklist links back to the step.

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
- [ ] ⏸M07,M08,M13,M14 ⛓P12.09 **P12.10 — Go public.** Enable Discussions and the public roadmap, confirm the CLA bot and isolated runner, flip visibility.
- [x] **P12.11 — ECB Accept drift (live-check finding).** The P12.02 live check got HTTP 406 from `data-api.ecb.europa.eu` for the pinned `Accept: application/vnd.sdmx.data+csv;version=1.0.0` (`text/csv` answers 200): find the media type the portal serves now, update the T-08 constant, `docs/deprecations.yaml`, fixtures and the connector doc; `mia dev live-check ecb_fx` ok.
- [ ] ⏸M21 **P12.12 — Install the live-check routine (P12.02 follow-up).** After the P12.02 work is merged to `main` (the routine runs `run.sh` from `/home/mahir/Documents/mia`), run `infra/routines/mia-connector-health/install.sh`, `bin/routine-run mia-connector-health --dry-run`, `bin/routine-sync --only mia-connector-health` and commit it through the routines repo's PR flow; one scheduled run writes `~/.local/state/mia-connector-health/latest.md`. Live credentials stay empty until M04/M17. `test_connector_health_routine` checks the installed copy matches. Install, dry run, sync and routines PR #15 are done (2026-11-03); the report so far came from a manual `run.sh` run, so the box stays open until the first scheduled run (M21) is confirmed.
- [x] ⛓P12.05 **P12.13 — Landing session recording (P12.05 follow-up).** Replace the landing's "Talk to your agent" text transcript (`site/src/content/docs/index.mdx`) with a short recording of a real Claude Code session against the demo data (launch block 4); keep the file small and free of third-party players; `site:check` green.
- [x] **P12.14 — Credential file parser: quoted value with trailing space or comment.** `open()` in `infra/routines/mia-connector-health/run.sh:43` treats `MIA_A_ID="abc" ` (trailing space or ` # note` after the closing quote) as an unclosed quote and swallows the following lines into that value, so later connectors are never exported, report `not_configured` and silently drop out of monitoring; close the quote at the matching quote, ignore trailing whitespace/comments, add a regression test. Kaynak: P12 faz review.
- [ ] **P12.15 — Docs-verified connector label and report template.** Connectors without a real-account check (AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, BigQuery bridge) declare `verification: docs` in `connector.yaml` (the others `account`); the source catalog, README, site and the panel source cards show the label; add a `connector-report.yml` issue template (connector, API version, `mia dev live-check` output, redacted response shape, never a credential); a test checks every connector declares its level and the docs-verified set matches the catalog ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [ ] **P12.17 — Delete a project.** Project Settings danger zone with a typed-name confirm; decide and document what happens to the project's bindings, project-only connections and synced data (U-04 raw data is never deleted; erasure keeps its own path) before building. Kaynak: P13 defect check (R-28).
- [ ] **P12.16 — `mia reset-password` (P13.28 follow-up, R-22).** The blueprint lists `reset-password` in the CLI but `backend/mia/cli.py` has none, so a forgotten admin password has no way back: add `docker exec -it mia mia reset-password` (prompts twice, never echoes, revokes every panel session, works with TOTP on); the sign-in page then names that command instead of "Ask the server owner to reset it with the MIA CLI" (the shell test fails until it does); docs/panel/panel.md and the overview CLI row.

### Kabul kriterleri
- A new person (or a fresh agent) completes J-01 from the README without help on a clean machine.
- All gates green; product owner approval.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P13 — Panel UX round

- **Durum:** DONE · 35 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p13)

## Manual tasks — outside the system

| # | Task | Why | Blocks | Durum |
|---|---|---|---|---|
| M01 | Approve the private repo `BubiApps-LTD/mia` | Development home | P0 | DONE (repo exists, private; 2026-10-30) |
| M02 | Register `getmia.dev` (optional `usemia.dev`); choose hosting (Cloudflare Pages / GitHub Pages) and site analytics (default: cookieless Cloudflare Web Analytics or none) | Landing and docs site; register early | P12.08 | OPEN |
| M03 | Register the self-hosted runner on this Ubuntu machine with labels `self-hosted, linux, mia-ci`, as a service (location decided 2026-10-30) | Manual CI runs | P0.13 | OPEN |
| M04 | Pilot read credentials: RevenueCat v2 key (+ export bucket), ASC API key (Admin for first setup), Play service account, Google Cloud OAuth client (Google Ads + AdMob), Meta system user token, Apple Ads API user + ES256 key, GA4 service account, MAX report key, MMP tokens if any; write credentials in P9 | Real fixtures, spikes, live-check, pilot | P4.01, P4.14, P4.15, P5.07, P9.12, P11.03 | DONE (2026-11-04: found on the owner's machines and verified with read-only calls; stored outside the repo in `~/.config/mia/credentials/` and `~/.config/routines/mia-connector-health.env`: RevenueCat v2 keys for four projects incl. PX Clip Downloader (PX v4), ASC keys for both teams (Admin), Play service accounts and the PX v4 report bucket, GA4 for the PX v4 property, MAX report key; the rest moved to M22) |
| M05 | TikTok for Business developer registration and app approval (company email and site; 2–3 business days) | TikTok onboarding (SP-11) | P6.09 | CLOSED (not pursued 2026-11-04: no TikTok ads; docs-verified, [ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)) |
| M06 | Confirm the pilot app list proposed by P11.01 ([pilot apps](docs/product/pilot-apps.md)) | Pilot scope | P11.03–P11.05 | DONE (2026-11-04: PX v4, Simple Kashbok, VPN Atlantica) |
| M07 | Approve making the repo public. Before the switch: scan every ref GitHub holds (`git clone --mirror`, which includes `refs/pull/*`) with gitleaks and the owner's known credential values, and ask GitHub Support to purge unreachable objects (a deleted chain branch from 2026-11-04 still answers by SHA with an exact customer count; real-account recordings never reached GitHub); provider marks without permission are removed from history or cleared (ADR-0035) | Launch (D-15) | P12.10 | OPEN |
| M08 | Approve source logo usage for the landing page and the panel; for each provider get permission or swap to a monogram before the repo goes public (owner chose real logos for the internal pilot, [ADR-0035](docs/architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md)) | Brand compliance; Apple, TikTok, Superwall and ECB forbid or restrict logo use without permission | P12.08, P12.10 | OPEN |
| M09 | Trademark search for "MIA – Mobile Intelligence Agent" (TÜRKPATENT, EUIPO/WIPO) | "MIA" alone is weak (R-07) | — | OPEN |
| M10 | Pilot server (an existing BubiApps server or this machine) and a public HTTPS name | Pilot and remote clients | P11.03 | DONE (2026-11-04: this machine, tailnet-only HTTPS through `tailscale serve`; the public name moved to M24) |
| M11 | GitHub fine-grained PAT for the pilot repos (Contents: read, Metadata: read) | Repo sync on real code | P11.09 | OPEN |
| M12 | Legal review of platform data terms vs sending data to the user's LLM provider over MCP (D-23) | `mcp_exposure` defaults | P12.07 | OPEN |
| M13 | Approve the CLA text and install CLA Assistant | No external PR without CLA (D-17) | P12.10 | OPEN |
| M14 | Move the CI runner to an isolated VM before the repo goes public | Fork-safety (D-16) | P12.10 | OPEN |
| M15 | Set the GitHub Actions budget to $0 with stop-at-limit; keep CodeQL default setup, Copilot code review and Pages "build with Actions" off | No hosted minutes | — | OPEN |
| M16 | Launch posts and MCP directory listings ([launch sequence](docs/product/launch.md#launch-sequence-undated)) | Public announcement | after P12 | OPEN |
| M17 | Read access for the P6 account checks: Superwall org API key (`data:read`), Adapty export bucket, Adjust API token, Tenjin access token, AppsFlyer V2 token with SKAN access | Facts the official docs leave open in SP-14, SP-15, SP-17 | P6.10 | CLOSED (not pursued 2026-11-04: BubiApps uses none of these vendors; docs-verified, [ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)) |
| M18 | Publish a conduct reporting contact on the BubiApps-LTD GitHub organization profile (or give a dedicated address for `CODE_OF_CONDUCT.md`) | Code of Conduct enforcement contact | P12.10 | OPEN |
| M19 | Install `cosign`, `syft` and arm64 binfmt/QEMU on the runner (with M03), then dispatch the first `release` on a `v*` tag after the version bump and changelog section | First published, signed multi-arch image ([release workflow](docs/product/open-source.md#release-workflow)) | P12.09 | OPEN |
| M20 | Have a new person (or a fresh agent you start yourself) follow the README on a clean machine through J-01 without help, and record the result as an MV row | K4 fresh-install evidence; the /faz chain cannot judge its own README run | P12.09 | OPEN |
| M21 | After the first scheduled `mia-connector-health` run (Thu 2026-11-05 07:30 Istanbul), check that its T3 thread finished and `~/.local/state/mia-connector-health/latest.md` points at that day's report; then mark this row DONE | P12.12 acceptance: one scheduled run writes the report; the /faz chain cannot wait for the schedule | P12.12 | OPEN |
| M22 | Pilot setup by the owner (narrowed 2026-11-04, [ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)): in the panel at `https://mia-pilot.example.ts.net:8790` set the admin password, create the projects PX v4, Simple Kashbok and VPN Atlantica, add their apps and connect the sources you have (RevenueCat, App Store Connect with the vendor number, Google Play, GA4, AppLovin MAX, Google Ads), then tell the agent "done"; give the agent the Google Ads refresh token + customer ID and the ASC vendor number for `live.env`; approve the one real write in the panel (P11.06). AdMob, Meta and the BigQuery export are not provided; Apple Ads API access was given on 2026-11-05 (P11.19–P11.25) | Pilot install, Google Ads and ASC real-account checks, the real write | P4.17, P4.18, P4.25, P9.12, P11.03, P11.06 | OPEN |
| M23 | Allow one write on the Exampleco App Store Connect team for SP-06: MIA creates one `ONGOING` and one `ONE_TIME_SNAPSHOT` Analytics Reports request for one app you name (Apple then generates reports daily; the requests can be left running or stop by themselves when nobody reads them). Name the app, or answer "no" to keep SP-06 on the documentation | The team has no Analytics Reports request, so the real history depth, instance cadence, segment host and inactivity stop cannot be read (P4.15, owner accounts are read-only) | P4.22 | OPEN |
| M24 | A public HTTPS name for the MIA server (Tailscale Funnel, Cloudflare Tunnel or Caddy, [remote access](docs/operations/remote-access.md)) — before going public | claude.ai and ChatGPT connect from the internet | P10.07 | OPEN |
| M25 | Review the light and dark walkthrough captures of the new panel (P13.16) and approve them or list what to change (G-VISUAL, approval point 2 of the panel UX round) | The round closes only with the owner's visual approval; the chain cannot judge taste for the owner | P13 phase close, P11.03 | DONE (2026-11-05: owner approved the captures and waived the G-JUDGE threshold after two rounds, [judging](docs/research/panel-ux-2026-11/judging.md)) |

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
