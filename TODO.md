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
| P4 | BLOCKED | Connector wave 1 | P4.17 (⏸M22; P4.18, P4.25 ⏸M22; P4.22 ⏸M23; P4.01–P4.16, P4.19–P4.21, P4.23, P4.24, P4.26 done, phase recorded; Meta and Apple Ads docs-verified, ADR-0033) |
| P5 | DONE | Connector wave 2 | — (P5.09 skipped, ADR-0033; P5.01–P5.08, P5.10 done, phase recorded) |
| P6 | DONE | Connector wave 3 | — (P6.09, P6.10 skipped, ADR-0033; P6.01–P6.08, P6.11, P6.12 done, phase recorded) |
| P7 | DONE | Link layer and automatic assignment | — (P7.01–P7.17 done, phase recorded) |
| P8 | DONE | GitHub integration | — (P8.01–P8.11 done, phase recorded) |
| P9 | BLOCKED | Approved write engine | P9.12 (⏸M22; P9.01–P9.11, P9.13–P9.17 done, phase recorded) |
| P10 | BLOCKED | Remote access, OAuth, backup | P10.07 (⏸M24 public HTTPS name; P10.01–P10.06, P10.08 done, phase recorded) |
| P11 | BLOCKED | Pilot | P11.03 (waits on P13 (O-06, closed with G-VISUAL M25) and ⏸M22 owner panel setup; pilot server up 2026-11-04; P11.04–P11.09 wait on P11.03; P11.01, P11.02, P11.10, P11.11, P11.12 done, phase recorded; P11.13 open: connector pulls are not wired into the app's scheduler) |
| P12 | BLOCKED | Open source launch preparation | P12.12 (⏸M21 waits on the first scheduled routine run; P12.09 ⏸M20 needs a person; P12.07 ⏸M12, P12.08 ⏸M02,M08, P12.10 ⏸M07,M08,M13,M14; P12.01–P12.06, P12.11, P12.13, P12.14 done, phase recorded) |
| P13 | IN_PROGRESS | Panel UX round | P13.16 (judging round 2 failed on contradicting states; defect closure P13.25–P13.28 done, phase review r0/r1 recorded, minor follow-ups P13.29–P13.30 done, polish P13.31–P13.32 done, review after polish recorded; P13.33 open (minor, host-side key path); P13.16 closes with the owner, M25) |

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

- [ ] ⏸M22 **P4.17 — Real-account fixtures and live-check (K4): Google Ads.** Same as P4.14 for Google Ads with the refresh token and customer ID the owner gives the agent (M22, `~/.config/mia/credentials/live.env`). Meta Ads and Apple Ads stay docs-verified: BubiApps has no Meta account and no Apple Ads API access ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [ ] ⏸M22 **P4.18 — Account spike SP-09 (Google Ads).** Split from P4.15; result → ADR or connector doc. SP-02 (Meta) and SP-10 (Apple Ads) stay on the docs ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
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
- [ ] ⛓P11.03 **P11.05 — Q-01…Q-08 sessions (K4).** One Claude Code session per question with provenance, the agent connected to the pilot server over MCP; MV rows for the product owner's judgment. Apple Ads (Q-05), Meta and TikTok parts are stated as unsupported in the pilot ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [ ] ⏸M22 ⛓P11.03 **P11.06 — Pilot write.** One approved write applied and verified on a pilot app (closes P9.12 if still open).
- [ ] ⛓P11.03 **P11.07 — Write semantics documented.** Validation and read-back meaning per platform × action type in [action catalog](docs/writes/action-catalog.md).
- [ ] ⛓P11.03 **P11.08 — Friction fixes.** Fix the recorded setup friction (top 3 credential steps get extra automation, R-02) before P12.
- [ ] ⏸M11 ⛓P11.03 **P11.09 — GitHub repos in the pilot.** Bind pilot repos with the M11 PAT and check J-06/J-08 paths on real code.
- [x] **P11.10 — eval_agent_pack checks app and country breakdowns on their own.** `evaluate()` (`backend/tests/eval/evaluator.py:238`) never checks Q-01's app breakdowns and checks country amounts only by their sum, so fabricated app values or every amount on an invalid country still pass; compare each app/platform and country row with the known truths; test with a tampered answer. Source: P11 phase review (late review, P11-RX-1).
- [x] **P11.11 — eval_agent_pack checks the Q-08 attribution figures.** `evaluate()` (`backend/tests/eval/evaluator.py:284`) never validates `claimed_installs`, `paying_users` and `paying_users_with_claim`, so negative or impossible figures (or a regression that loses every user-to-claim match) pass; compare them with independent expectations from the demo truths; test with a tampered answer. Source: P11 phase review (late review, P11-RX-2).
- [x] **P11.12 — Known-truths format paragraph describes version 3.** The 'Known-truths format (P0.14)' bullet in `docs/connectors/testing.md:12` still describes version 1 (`{"format", "version": 1, "seed", "computed_by_mia", "spend", "installs", "cohort_revenue"}`), while `backend/mia/demo/truths.py:34` writes version 3 with `country` on spend and cohort rows, `installs_claimed` on spend rows and a `paying_users` list; the 'Demo generator v1 (P1.13)' bullet already says version 3, so the file contradicts itself and a truths file built from the P0.14 bullet is rejected by the loader. Update the bullet to the version 3 shape. Kaynak: P11 faz review.
- [ ] **P11.13 — Connector pulls run in the app's scheduler.** The app's in-process scheduler (`backend/mia/app.py`, `Scheduler(..., {JobKind.REPO_SYNC: repo_sync.handle}, only_handled=True)`) has no handler for `pull`, `backfill` or `gap_fill` jobs and no `StreamPlan`s for the saved connections, so no connector is ever pulled on the pilot server: a scheduled pull is never queued, a "Sync now" pull (P13.18) waits in the queue and the panel truthfully shows "First sync queued". Register the connections' plans (`ConnectionStreamStore.plans`, held by `credential_hold`) and one pull handler per connector wrapped in `credential_guard` that decrypts the credential in the writer, writes the pull to the lake and triggers the warehouse run (T-01, U-06); test that a queued manual pull of a fake connector runs and the connection reaches "Data available". P11.03 needs it. Kaynak: P13.18 (found while building Sync now).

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
- [ ] **P12.15 — Docs-verified connector label and report template.** Connectors without a real-account check (AdMob, Meta Ads, Apple Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, BigQuery bridge) declare `verification: docs` in `connector.yaml` (the others `account`); the source catalog, README, site and the panel source cards show the label; add a `connector-report.yml` issue template (connector, API version, `mia dev live-check` output, redacted response shape, never a credential); a test checks every connector declares its level and the docs-verified set matches the catalog ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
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

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P10
- **Amaç:** The panel becomes a product a founder finishes in one evening (setup → project → first source → agent → first question), legible in both themes, before the pilot continues (O-06); [research](docs/research/panel-ux-2026-11/README.md), [ADR-0034](docs/architecture/adr/0034-master-key-backup-confirm-to-close.md), [ADR-0035](docs/architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md), [ADR-0036](docs/architecture/adr/0036-logo-precise-monogram.md).

### Tasks
- [x] **P13.01 — Theme tokens and rendered contrast.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1301--theme-tokens-and-rendered-contrast).
- [x] ⛓P13.01 **P13.02 — Component kit and icons.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1302--component-kit-and-icons).
- [x] ⛓P13.02 **P13.03 — Brand logo C and provider marks.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1303--brand-logo-c-and-provider-marks).
- [x] ⛓P13.02,P13.03 **P13.04 — App shell and routes.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1304--app-shell-and-routes).
- [x] **P13.05 — Master-key backup contract B (backend).** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1305--master-key-backup-contract-b-backend).
- [x] ⛓P13.04,P13.05 **P13.06 — Setup wizard.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1306--setup-wizard).
- [x] ⛓P13.03,P13.04 **P13.07 — SourceCatalog and provider dialog.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1307--sourcecatalog-and-provider-dialog).
- [x] ⛓P13.07 **P13.08 — Home and project overview.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1308--home-and-project-overview).
- [x] ⛓P13.04 **P13.09 — Apps.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1309--apps).
- [x] ⛓P13.07 **P13.10 — Connections.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1310--connections).
- [x] ⛓P13.04 **P13.11 — Agents page.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1311--agents-page).
- [x] ⛓P13.04 **P13.12 — Approvals, Data and Settings in the new shell.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1312--approvals-data-and-settings-in-the-new-shell).
- [x] ⛓P13.06,P13.07,P13.08,P13.09,P13.10,P13.11,P13.12 **P13.13 — States and motion.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1313--states-and-motion).
- [x] ⛓P13.13 **P13.14 — Copy pass.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1314--copy-pass).
- [x] ⛓P13.14 **P13.15 — Screen capture harness.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1315--screen-capture-harness).
- [ ] ⛓P13.34 **P13.16 — End-to-end persona flow and round gates.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1316--end-to-end-persona-flow-and-round-gates).
- [x] **P13.17 — App-edit test picks apps by id.** Spec: [P13 tasks](docs/research/panel-ux-2026-11/p13-tasks.md#p1317--app-edit-test-picks-apps-by-id). Kaynak: P13 faz review.
- [x] **P13.18 — Data readiness instead of a bare "Connected".** Spec: [polish round 1](docs/research/panel-ux-2026-11/polish-round1.md#p1318--data-readiness-instead-of-a-bare-connected); fixes V-01.
- [x] **P13.19 — Connection detail page as a status summary.** Spec: [polish round 1](docs/research/panel-ux-2026-11/polish-round1.md#p1319--connection-detail-page-as-a-status-summary); fixes V-03, V-08, V-22.
- [x] ⛓P13.18 **P13.20 — Project Sources tab without internal terms.** Spec: [polish round 1](docs/research/panel-ux-2026-11/polish-round1.md#p1320--project-sources-tab-without-internal-terms); fixes V-04, V-05, V-29.
- [x] **P13.21 — Agent connection starts with where the agent runs.** Spec: [polish round 1](docs/research/panel-ux-2026-11/polish-round1.md#p1321--agent-connection-starts-with-where-the-agent-runs); fixes V-02, V-06, V-07, V-16, V-19, V-26.
- [x] **P13.22 — Wizard and sign-in fixes.** Spec: [polish round 1](docs/research/panel-ux-2026-11/polish-round1.md#p1322--wizard-and-sign-in-fixes); fixes V-09, V-13, V-14, V-23, V-24, V-25, V-31, V-32, V-33, V-21.
- [x] ⛓P13.22 **P13.23 — Copy and visual polish across the panel.** Spec: [polish round 1](docs/research/panel-ux-2026-11/polish-round1.md#p1323--copy-and-visual-polish-across-the-panel); fixes V-10, V-11, V-12, V-15, V-17, V-18, V-20, V-27, V-28, V-30, V-34–V-41.
- [x] ⛓P13.23 **P13.24 — Capture harness and e2e completeness.** Spec: [polish round 1](docs/research/panel-ux-2026-11/polish-round1.md#p1324--capture-harness-and-e2e-completeness); fixes V-42.
- [x] **P13.25 — One source state everywhere.** Spec: [polish round 2](docs/research/panel-ux-2026-11/polish-round2.md#p1325--one-source-state-everywhere); fixes R-01, R-02, R-03, R-05, R-06, R-13, R-25.
- [x] ⛓P13.25 **P13.26 — Google Ads, writes and guardrails in plain words.** Spec: [polish round 2](docs/research/panel-ux-2026-11/polish-round2.md#p1326--google-ads-writes-and-guardrails-in-plain-words); fixes R-07–R-10, R-12, R-27.
- [x] ⛓P13.25 **P13.27 — Demo path and agent placement.** Spec: [polish round 2](docs/research/panel-ux-2026-11/polish-round2.md#p1327--demo-path-and-agent-placement); fixes R-04, R-11, R-23, R-24.
- [x] ⛓P13.26,P13.27 **P13.28 — Accessibility and copy polish.** Spec: [polish round 2](docs/research/panel-ux-2026-11/polish-round2.md#p1328--accessibility-and-copy-polish); fixes R-14–R-22, R-26.
- [x] **P13.29 — Scope ceiling campaign names to the ceiling's connection.** `campaignNames` in `panel/src/actions/write-settings.tsx:467` keys only by `campaign_id`, so with Google Ads and Meta Ads campaigns that share an ID (123) the later account overwrites the earlier name and an existing ceiling (and its Remove button) shows the other platform's campaign name; resolve names by the ceiling's `connection_id` and campaign ID, with a test of two connections sharing a campaign ID. Kaynak: P13 faz review.
- [x] **P13.30 — Ceiling campaign picker survives a truncated campaign list.** `backend/mia/panel_api/actions.py:656` ignores `truncated`: with 5,000 Apple Ads campaigns and one Google Ads campaign the platform-ordered query returns only Apple rows, so the Google account gets an empty picker, a disabled Save ceiling and a "wait for sync" note although it has synced data, and manual entity entry was removed; page the lookup or scope it per connection, with a test at the cap. Kaynak: P13 faz review.
- [x] **P13.31 — Account names, first sync and the last state gaps.** Spec: [polish round 3](docs/research/panel-ux-2026-11/polish-round3.md#p1331--account-names-first-sync-and-the-last-state-gaps); fixes R-06, R-08, R-27, V-01, V-05 leftovers.
- [x] ⛓P13.31 **P13.32 — Demo names and copy leftovers.** Spec: [polish round 3](docs/research/panel-ux-2026-11/polish-round3.md#p1332--demo-names-and-copy-leftovers); fixes the defect check's new findings.
- [ ] **P13.33 — Host-side key location in the copy-key command.** `copyKeyCommand(key.path)` in `panel/src/settings/settings-page.tsx:435` builds the `scp` line from the in-container path: with the supplied Docker Compose deployment `key.path` is `/run/secrets/mia_master_key`, while the host file is `./mia_master_key` beside `deploy/compose.yaml` (or `MIA_MASTER_KEY_FILE`), so the `scp` line fails on the host; resolve the host location or give container-aware steps (`docker cp`), with a test for the Compose secret path. Kaynak: P13 faz review.
- [ ] **P13.34 — Log redaction keeps formatter arguments.** `scrub_record` (`backend/mia/vault/redact.py:84`) sets `record.args = None` once any secret is registered, so uvicorn's access formatter (`recordcopy.args` unpacked into five fields) raises `TypeError` and prints "--- Logging error ---" for every request after the first saved credential (seen in the P13 capture runs); keep the record's argument tuple with each string argument redacted (and the template redacted) when a formatter needs it, never let a secret through; regression test: with a registered secret, a `uvicorn.access` record formats without error and contains no secret, plus the existing redaction tests. Kritik yol. Kaynak: P13.16 CEO check.

### Kabul kriterleri
- Owner items O-01…O-05 visibly closed: sidebar on every page, Back everywhere, the key gate correct, Sources on one screen with a dialog per provider, real provider logos (by the ADR-0035 source rule; each monogram fallback listed with its reason), both themes legible as rendered.
- Every persona finding marked "this round" in [persona-consolidated](docs/research/panel-ux-2026-11/persona-consolidated.md) is closed or listed with a reason.
- Bundle ≤ 300 KB; axe and the rendered-contrast e2e pass; `secrets:test`, `isolation:test`, `writes:guard`, `metrics:guard`, `lang:check` pass; no business metric added (U-01).
- The end-to-end persona flow of P13.16 passes, including the real MCP client call and the first question.
- The persona verification tour finds no open "this round" finding; G-JUDGE passes (two judges, one from another model family: mean ≥ 8, lowest ≥ 6, empty defect list; or the owner's chosen version with its defects closed), recorded in [judging](docs/research/panel-ux-2026-11/judging.md).
- G-VISUAL: the owner approved the light and dark walkthrough captures (M25 DONE, approval point 2). The pilot (P11) does not resume until every line above holds.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
cd panel && pnpm budget
```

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
| M22 | Pilot setup by the owner (narrowed 2026-11-04, [ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)): in the panel at `https://mia-pilot.example.ts.net:8790` set the admin password, create the projects PX v4, Simple Kashbok and VPN Atlantica, add their apps and connect the sources you have (RevenueCat, App Store Connect with the vendor number, Google Play, GA4, AppLovin MAX, Google Ads), then tell the agent "done"; give the agent the Google Ads refresh token + customer ID and the ASC vendor number for `live.env`; approve the one real write in the panel (P11.06). AdMob, Meta, Apple Ads and the BigQuery export are not provided | Pilot install, Google Ads and ASC real-account checks, the real write | P4.17, P4.18, P4.25, P9.12, P11.03, P11.06 | OPEN |
| M23 | Allow one write on the Exampleco App Store Connect team for SP-06: MIA creates one `ONGOING` and one `ONE_TIME_SNAPSHOT` Analytics Reports request for one app you name (Apple then generates reports daily; the requests can be left running or stop by themselves when nobody reads them). Name the app, or answer "no" to keep SP-06 on the documentation | The team has no Analytics Reports request, so the real history depth, instance cadence, segment host and inactivity stop cannot be read (P4.15, owner accounts are read-only) | P4.22 | OPEN |
| M24 | A public HTTPS name for the MIA server (Tailscale Funnel, Cloudflare Tunnel or Caddy, [remote access](docs/operations/remote-access.md)) — before going public | claude.ai and ChatGPT connect from the internet | P10.07 | OPEN |
| M25 | Review the light and dark walkthrough captures of the new panel (P13.16) and approve them or list what to change (G-VISUAL, approval point 2 of the panel UX round) | The round closes only with the owner's visual approval; the chain cannot judge taste for the owner | P13 phase close, P11.03 | OPEN |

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
