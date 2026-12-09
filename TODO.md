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
| P4 | BLOCKED | Connector wave 1 | P4.22 (⏸M23; P4.01–P4.21, P4.23–P4.26 done, phase recorded; Meta docs-verified, ADR-0033; Apple Ads checked on the owner's account in P11.19–P11.24; Google Ads and ASC checked live on 2026-11-25) |
| P5 | DONE | Connector wave 2 | — (P5.09 skipped, ADR-0033; P5.01–P5.08, P5.10 done, phase recorded) |
| P6 | DONE | Connector wave 3 | — (P6.09, P6.10 skipped, ADR-0033; P6.01–P6.08, P6.11, P6.12 done, phase recorded) |
| P7 | DONE | Link layer and automatic assignment | — (P7.01–P7.17 done, phase recorded) |
| P8 | DONE | GitHub integration | — (P8.01–P8.11 done, phase recorded) |
| P9 | BLOCKED | Approved write engine | P9.12 (⏸M26; P9.01–P9.11, P9.13–P9.17 done, phase recorded; P9.18 live_entity_get open, P14.23) |
| P10 | BLOCKED | Remote access, OAuth, backup | P10.07 (⏸M24 public HTTPS name; P10.01–P10.06, P10.08 done, phase recorded) |
| P11 | IN_PROGRESS | Pilot | P11.04 ⏸M29; P11.05 ⏸M28 (reopened; Q-04, Q-06, Q-08 answered, Q-07 partly; MV-04…MV-11 open), P11.06 ⏸M26, P11.09 ⏸M11; P11.01–P11.03, P11.07, P11.08, P11.10–P11.66, P11.68–P11.73, P11.75–P11.77 done; P11.67, P11.74 skipped (folded); phase recorded (P11.75–P11.77 from review) |
| P12 | BLOCKED | Open source launch preparation | P12.12 (⏸M21 waits on the first scheduled routine run; P12.09 ⏸M20 needs a person; P12.07 ⏸M12, P12.08 ⏸M02,M08, P12.10 ⏸M07,M08,M13,M14; P12.01–P12.06, P12.11, P12.13–P12.17 done, phase recorded after P12.14, after P12.15–P12.16 and after P12.17 (decision task), K2 PASS) |
| P13 | DONE | Panel UX round | — (P13.01–P13.35 done; G-JUDGE waived by the owner, M25 done; phase recorded) |
| P14 | IN_PROGRESS | Real-data chat readiness | P14.30 (known issue from review r1; P14.01–P14.29 done, reviews r0–r1 fixed in r1–r2, phase recorded; K2 final: see RUNLOG) |
| P18 | NOT_STARTED | Project memory: store, budgets and agent access | P18.03 (P18.01 ⏸M40, P18.02 ⏸M41 owner decisions; P18.07 waits on P18.02) |
| P19 | NOT_STARTED | Project memory: panel, curation and portability | P19.01 (after P18.16; P19.04 waits on P18.01 ⏸M40) |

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
- [x] **P4.14 — Real-account fixtures and live-check (K4): RevenueCat, Google Play.** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
- [x] ⛓P4.19 **P4.15 — Account spikes: SP-06 (ASC), SP-16 (product page experiments).** Run against the M04 ASC key; each result → ADR or connector doc. Outcome: [app-store-connect](docs/connectors/app-store-connect.md#spike-outcome-sp-06-sp-16-p415); the measured SP-06 part waits on M23 (P4.22).
- [x] ⛓P4.13 **P4.16 — `sync_status` clears a stream's `last_error` and failed count once it recovers (J-09).** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).

- [x] **P4.17 — Real-account fixtures and live-check (K4): Google Ads.** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
- [x] **P4.18 — Account spike SP-09 (Google Ads).** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
- [x] **P4.19 — Read-only guard for owner accounts in `mia dev live-check` and `mia dev record`.** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
- [x] **P4.20 — RevenueCat export: keep the columns the parser drops (SP-03).** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
- [x] **P4.21 — RevenueCat REST scan within budget for large projects (SP-03).** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
- [ ] ⏸M23 **P4.22 — SP-06 measured part (after the owner's permission).** On the app named in M23, create one `ONGOING` and one `ONE_TIME_SNAPSHOT` Analytics Reports request (the only write), then run `python -m spikes.sp06 probe` on the first available day and daily for a week: earliest `Date` of the snapshot (Apple documents 2024-01-01), instance cadence per granularity, segment host, Apple's day boundary; set `backfill_depth_days` and `retention_window_days` of `analytics_engagement_daily` and `analytics_downloads_daily` from the measurement (35 today, unmeasured) and update the catalog text. Finance parameters with a real `GET /v1/financeReports` once the vendor number arrives (M22). Result → [app-store-connect](docs/connectors/app-store-connect.md#spike-outcome-sp-06-sp-16-p415). Kritik yol.
- [x] **P4.23 — C-04 product page metadata snapshot (SP-16).** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
- [x] ⛓P4.21 **P4.24 — RevenueCat bounded scan: a refresh bound the nightly capacity can satisfy.** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
- [x] **P4.25 — Real-account fixtures and live-check (K4): App Store Connect.** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
- [x] ⛓P4.24 **P4.26 — RevenueCat read history survives a schema-promoting compaction.** Detail: [P4 done tasks](docs/todo/p4-done-tasks.md).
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
- [ ] ⏸M26 ⛓P9.11 **P9.12 — Real-account write (K4).** One small reversible action on a real account through the full flow; MV row (may run with P11).
- [x] ⛓P9.11 **P9.13 — Do not count unchanged dependencies as partially applied changes.** Reconciliation (`backend/mia/actions/approval.py:560`) matches routing or strategy dependencies against `action.after`: a Google campaign budget change from USD 50 to 60 that gets HTTP 503 without applying becomes unknown, then the unchanged `budget_resource` matches and the action is reported `reconciled_partially_applied` although the budget stays 50, the increase reservation is kept and an unusable undo is offered. Decide partial success only from fields whose proposed value differs from before; test the 503-without-apply case reconciles as not applied. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.11 **P9.14 — Enforce the response budget after removing evidence and events.** `_fit` (`backend/mia/mcp/action_tools.py:226`) only drops evidence rows and events, so a valid Apple `keywords_add` proposal with fifty 80-character keywords still serializes to at least 26,753 bytes (default budget 24,000) and larger plans exceed the maximum budget because `params`, `before`, `diff` and `inverse` are never reduced or paged. Clip or page those fields with a truncation flag (or refuse with a clear error) so every result fits the budget; test the fifty-keyword proposal stays within the default budget and reports truncation. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.11 **P9.15 — Proposal evidence scrub covers numeric JSON cells.** `_scrub_json` (`backend/mia/lake/erasure.py:339`) scrubs only `str` values, while `_cell` in `mcp/action_tools.py` keeps int and float evidence cells as JSON numbers; an erased identifier that is numeric in a query result (for example an integer user id) stays in `action_proposals.evidence` after erasure, although the sibling `_scrub_audit` would remove it from raw JSON text. Scrub the raw JSON text or match `str(number)` in `_scrub_json`; test an erased integer id is removed from saved evidence. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P7.05 **P9.16 — `mia_action` evidence in `hist.ad_entity_changes`.** Publish the applied actions of the action log into the warehouse (no secrets, project-scoped) and add `evidence = mia_action:<id>` rows (field, old, new, applied time, read-back) next to the change events and snapshot diffs. Kritik yol.
- [x] ⛓P9.14 **P9.17 — Budget clipping keeps the guardrail check outcome.** `_clip` in `_fit` (`backend/mia/mcp/action_tools.py:251`) keeps only max(items,3)=3 keys of a nested dict, so at the (3,40), (1,24) and (0,0) clip levels a stored guardrail check `{rule, limit, value, result}` (`backend/mia/actions/guardrails.py:417`) loses `result` in `action.guardrails` and in `actions_propose` `guardrails[].checks`, and the agent sees checks with no outcome (low impact: the action is marked truncated and stored checks are always `pass`). Keep `result` (and the other outcome keys) when clipping guardrail checks, or drop whole checks with a note; test a proposal clipped to the (0,0) level still shows every kept check's result. Kritik yol. Kaynak: P9 faz review.
- [ ] ⛓P9.11 **P9.18 — `live_entity_get` read tool.** Listed in [tools](docs/mcp/tools.md) and J-05 but never built (found in P14.23): a read-only, open-world tool that returns the current state of one bound campaign, ad set, ad or keyword from the source API and records it in `hist`. Until it exists the instructions send agents to the live read of `actions_propose` and to `actions_get`. Kritik yol.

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

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P10, P13
- **Amaç:** Proof that v1 is useful on real data ([core questions](docs/product/core-questions.md)).

### Tasks
- 73 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p11-closed-tasks-moved-2026-12-07) on 2026-12-07 for the TODO budget.
- [ ] ⏸M29 ⛓P11.03 **P11.04 — Reconciliation test.** Spec: [P11 tasks](docs/product/pilot-tasks.md#p1104--reconciliation-test).
- [ ] ⏸M28 ⛓P11.03 **P11.05 — Q-01…Q-08 sessions (K4).** One Claude Code session per question with provenance, the agent connected to the pilot server over MCP; MV rows for the product owner's judgment. Q-05 uses Simple Kashbok's Apple Ads data (ADR-0033 note 2026-11-05); Meta and TikTok parts are stated as unsupported in the pilot ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)). Reopened 2026-12-03 (P11.05 review): the 8 sessions ran on the pilot's data and answered Q-04, Q-06, Q-08 and part of Q-07 ([Q sessions](docs/product/pilot-apps.md#q-sessions)); Q-01…Q-03 have no ad spend and Q-05 no Simple Kashbok Apple Ads data, so after M28 those four run again as the [ad-data spec](docs/product/pilot-tasks.md#p1174--q-01q-03-and-q-05-sessions-on-ad-data) says (formerly P11.74), and the task closes when the product owner has judged MV-04…MV-11.
- [ ] ⏸M26 ⛓P11.03 **P11.06 — Pilot write.** One approved write applied and verified on a pilot app (closes P9.12 if still open).
- [ ] ⏸M11 ⛓P11.03 **P11.09 — GitHub repos in the pilot.** Bind pilot repos with the M11 PAT and check J-06/J-08 paths on real code.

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
- [x] **P12.15 — Docs-verified connector label and report template.** Connectors without a real-account check (AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, BigQuery bridge) declare `verification: docs` in `connector.yaml` (the others `account`); the source catalog, README, site and the panel source cards show the label; add a `connector-report.yml` issue template (connector, API version, `mia dev live-check` output, redacted response shape, never a credential); a test checks every connector declares its level and the docs-verified set matches the catalog ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [x] **P12.17 — Delete a project.** Project Settings danger zone with a typed-name confirm; decide and document what happens to the project's bindings, project-only connections and synced data (U-04 raw data is never deleted; erasure keeps its own path) before building. Kaynak: P13 defect check (R-28).
- [x] **P12.16 — `mia reset-password` (P13.28 follow-up, R-22).** The blueprint lists `reset-password` in the CLI but `backend/mia/cli.py` has none, so a forgotten admin password has no way back: add `docker exec -it mia mia reset-password` (prompts twice, never echoes, revokes every panel session, works with TOTP on); the sign-in page then names that command instead of "Ask the server owner to reset it with the MIA CLI" (the shell test fails until it does); docs/panel/panel.md and the overview CLI row.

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

## P14 — Real-data chat readiness

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P11
- **Amaç:** An agent answers the owner's questions about a real app from MIA alone: no guessing, no empty project scope, revenue from RevenueCat, truthful status ([specs](docs/product/chat-readiness-tasks.md)).
- **Phase record (2026-12-09):** 29/29 tasks done (P14.01–P14.29). Review r0 (3 slices + 2 deep reviews): 2 major + 2 minor confirmed, fixed in 10 `P14 review r1` commits. Review r1: 2 major + 3 minor, fixed in 6 `P14 review r2` commits (incl. the K2 r1 timing test); r1 fix item 3a stays open as known issue P14.30. K2 r0 FAIL, K2 r1 FAIL (1 timing test, fixed); K2 final: see RUNLOG.

### Tasks
- [x] **P14.01 — Play account-wide report rows keep their app and day.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1401).
- [x] ⛓P14.01 **P14.02 — Store raw rows follow the store_app bindings in project scope.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1402). Kritik yol.
- [x] ⛓P14.02 **P14.03 — meta.pulls, raw.published_pulls and GA4 agent reports are visible in project scope.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1403). Kritik yol.
- [x] **P14.04 — Unbound apps never hold, fail or leak into a project.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1404). Kritik yol.
- [x] **P14.05 — Stream holds lapse when the code changes.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1405). Kritik yol.
- [x] **P14.06 — Built-in ECB FX is always on and core.fx_rates always exists.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1406).
- [x] ⛓P14.06 **P14.07 — The catalog never advertises a relation an agent cannot query.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1407). Kritik yol.
- [x] **P14.08 — Connectors that can be connected also sync.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1408).
- [x] **P14.09 — RevenueCat raw tables are documented and marker rows are explained.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1409). Kritik yol.
- [x] **P14.10 — RevenueCat nightly scan reads paying customers first.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1410).
- [x] ⛓P14.10 **P14.11 — RevenueCat subscription transactions and events through REST.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1411). Kritik yol.
- [x] **P14.12 — RevenueCat chart measures are identified by name.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1412). Kritik yol.
- [x] ⛓P14.12 **P14.13 — RevenueCat charts are segmented by store, country and product.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1413). Kritik yol.
- [x] ⛓P14.11,P14.13 **P14.14 — RevenueCat status, capabilities and field semantics are truthful.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1414).
- [x] **P14.15 — sync_status returns one truthful row per stream.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1415). Kritik yol.
- [x] ⛓P14.15 **P14.16 — Overviews agree with sync_status; holds, gaps and history errors are visible.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1416). Kritik yol.
- [x] ⛓P14.03 **P14.17 — Provenance never says 'no pull yet' for a populated relation.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1417). Kritik yol.
- [x] ⛓P14.02 **P14.18 — Current raw layer: one row per source key after the replacement rule.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1418). Kritik yol.
- [x] ⛓P14.18,P14.09 **P14.19 — Every raw view is documented.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1419). Kritik yol.
- [x] ⛓P14.18 **P14.20 — Google Play console statistics and ratings in core.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1420). Kritik yol.
- [x] ⛓P14.19 **P14.21 — catalog_list shows columns within budget; unknown columns get hints.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1421). Kritik yol.
- [x] ⛓P14.21 **P14.22 — Caveats once per relevant column; not-additive and own-LIMIT notes.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1422). Kritik yol.
- [x] ⛓P14.11 **P14.23 — Correct pitfalls and a revenue path in the instructions.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1423). Kritik yol.
- [x] **P14.24 — GA4 agent report definitions, funnel schema and tool timeout.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1424). Kritik yol.
- [x] **P14.25 — GA4 events_daily carries totalUsers.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1425).
- [x] **P14.26 — project_resolve resolves natural text with several identifiers.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1426). Kritik yol.
- [x] ⛓P14.02 **P14.27 — Store reviews are complete and dated.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1427). Kritik yol.
- [x] **P14.28 — App Store introductory offers are pulled.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1428). Kritik yol.
- [x] **P14.29 — Compose installs create the data folder layout.** Spec: [P14](docs/product/chat-readiness-tasks.md#p1429).
- [ ] **P14.30 — Bilinen sorun: RevenueCat nightly scan progress is not in sync_status or provenance.** RevenueCat nightly scan progress (customers read / total, last complete scan finished) is not shown in sync_status or provenance; agents see only an always pitfall and the instructions rule (P14 review r1 item 3a). Spec: [P14](docs/product/chat-readiness-tasks.md#p1430). Kritik yol.

### Kabul kriterleri
- Every spec regression test was red before its fix and is green; isolation:test covers store_app-bound shared accounts.
- The E2E chat test re-run on the redeployed pilot needs no guessed column or JSON key, no portfolio fallback and takes revenue from RevenueCat.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P18 — Project memory: store, budgets and agent access

- **Durum:** NOT_STARTED
- **Bağımlılık:** P14, P16
- **Amaç:** Every project keeps a small, curated, versioned Markdown memory (overview, product, ads, revenue, data notes, decisions, glossary, conventions, topics, runlog) that agents write from conversations and read at the start of the next one; limits are refused at write time ([specs](docs/product/project-memory-tasks.md), [research](docs/research/project-memory-2026-12/README.md), ADR-0050…0054). Every operation also exists in the panel (P16 parity).

### Tasks
- [ ] ⏸M40 **P18.01 — Owner decision: how agent memory writes land.** Spec: [P18](docs/product/project-memory-tasks.md#p1801).
- [ ] ⏸M41 **P18.02 — Owner decision: figures in memory (U-01).** Spec: [P18](docs/product/project-memory-tasks.md#p1802).
- [ ] **P18.03 — Memory store: notes, proposals and append-only revisions in state.sqlite.** Spec: [P18](docs/product/project-memory-tasks.md#p1803). Kritik yol.
- [ ] ⛓P18.03 **P18.04 — Note kinds, slugs, links and templates.** Spec: [P18](docs/product/project-memory-tasks.md#p1804).
- [ ] ⛓P18.04 **P18.05 — Budgets refused at write time; `memory:budget` gate.** Spec: [P18](docs/product/project-memory-tasks.md#p1805).
- [ ] ⛓P18.05 **P18.06 — Content screening: secrets, personal data, instruction-like and hidden text.** Spec: [P18](docs/product/project-memory-tasks.md#p1806). Kritik yol.
- [ ] ⛓P18.02,P18.05 **P18.07 — Figures carry a date and a source.** Spec: [P18](docs/product/project-memory-tasks.md#p1807).
- [ ] ⛓P18.05 **P18.08 — Runlog entries and rotation.** Spec: [P18](docs/product/project-memory-tasks.md#p1808).
- [ ] ⛓P18.05 **P18.09 — Staleness flags and near-duplicate refusal.** Spec: [P18](docs/product/project-memory-tasks.md#p1809).
- [ ] ⛓P18.08,P18.09 **P18.10 — Generated index and brief.** Spec: [P18](docs/product/project-memory-tasks.md#p1810).
- [ ] ⛓P18.10 **P18.11 — MCP read tools: memory_index, memory_read, memory_search, memory_history.** Spec: [P18](docs/product/project-memory-tasks.md#p1811). Kritik yol.
- [ ] ⛓P18.03 **P18.12 — The `memory` scope.** Spec: [P18](docs/product/project-memory-tasks.md#p1812). Kritik yol.
- [ ] ⛓P18.06,P18.10,P18.11,P18.12 **P18.13 — MCP write tools.** Spec: [P18](docs/product/project-memory-tasks.md#p1813). Kritik yol.
- [ ] ⛓P18.11 **P18.14 — The brief reaches the agent at conversation start.** Spec: [P18](docs/product/project-memory-tasks.md#p1814). Kritik yol.
- [ ] ⛓P18.13 **P18.15 — Isolation and project deletion cover memory.** Spec: [P18](docs/product/project-memory-tasks.md#p1815). Kritik yol.
- [ ] ⛓P18.13 **P18.16 — Panel API: the note operations on the same service.** Spec: [P18](docs/product/project-memory-tasks.md#p1816).

### Owner decisions
| M40 | Decide how agent memory writes land ([P18.01](docs/product/project-memory-tasks.md#p1801); recommended: direct for new knowledge, review for owner-confirmed text) | Write path | P18.01 | OPEN |
| M41 | Decide whether figures may be stored in memory ([P18.02](docs/product/project-memory-tasks.md#p1802); recommended: only with a date and a source) | U-01 | P18.02 | OPEN |

### Kabul kriterleri
- Every spec test was red before its code and is green; `memory:budget`, `isolation:test`, `secrets:test`, `mcp:conformance`, `mcp:budget` and `instructions:lint` are green.
- No write path (MCP, panel API, import, system) can exceed a limit or store a vault value; notes are served escaped with provenance; `oauth:test` covers the `memory` scope.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate memory:budget
```

## P19 — Project memory: panel, curation and portability

- **Durum:** NOT_STARTED
- **Bağımlılık:** P18
- **Amaç:** The owner reads, edits, confirms, reviews, reverts, exports and imports each project's memory in a finished panel tab, and an agent provably recalls in a new conversation what it learned in an earlier one ([specs](docs/product/project-memory-tasks.md)).

### Tasks
- [ ] ⛓P18.16 **P19.01 — Memory tab: index and reader.** Spec: [P19](docs/product/project-memory-tasks.md#p1901).
- [ ] ⛓P19.01 **P19.02 — Note editor with live budget and conflict handling.** Spec: [P19](docs/product/project-memory-tasks.md#p1902).
- [ ] ⛓P19.01 **P19.03 — History, diff and revert.** Spec: [P19](docs/product/project-memory-tasks.md#p1903).
- [ ] ⛓P19.01,P18.01 **P19.04 — Review queue: confirm, held writes, stale facts.** Spec: [P19](docs/product/project-memory-tasks.md#p1904).
- [ ] ⛓P19.01 **P19.05 — Memory settings per project.** Spec: [P19](docs/product/project-memory-tasks.md#p1905).
- [ ] ⛓P18.16 **P19.06 — Export as an Obsidian vault.** Spec: [P19](docs/product/project-memory-tasks.md#p1906).
- [ ] ⛓P19.06 **P19.07 — Import Markdown or an Obsidian vault.** Spec: [P19](docs/product/project-memory-tasks.md#p1907).
- [ ] ⛓P19.04,P18.14,P18.15 **P19.08 — End-to-end: an agent learns in one conversation and knows in the next.** Spec: [P19](docs/product/project-memory-tasks.md#p1908). Kritik yol.

### Kabul kriterleri
- `scn_project_memory` passes on the demo site; `mcp:parity` lists every memory tool with its panel route or a reasoned exemption.
- Smoke screenshots of the Memory tab (index, editor, conflict, history, review) in light and dark meet the ADR-0035 visual language.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## Manual tasks — outside the system

| # | Task | Why | Blocks | Durum |
|---|---|---|---|---|
| M02 | Register `getmia.dev` (optional `usemia.dev`); choose hosting (Cloudflare Pages / GitHub Pages) and site analytics (default: cookieless Cloudflare Web Analytics or none) | Landing and docs site; register early | P12.08 | OPEN |
| M03 | Register the self-hosted runner on this Ubuntu machine with labels `self-hosted, linux, mia-ci`, as a service (location decided 2026-10-30) | Manual CI runs | P0.13 | OPEN |
| M05 | TikTok for Business developer registration and app approval (company email and site; 2–3 business days) | TikTok onboarding (SP-11) | P6.09 | CLOSED (not pursued 2026-11-04: no TikTok ads; docs-verified, [ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)) |
| M07 | Approve making the repo public. Before the switch: scan every ref GitHub holds (`git clone --mirror`, which includes `refs/pull/*`) with gitleaks and the owner's known credential values, and ask GitHub Support to purge unreachable objects (a deleted chain branch from 2026-11-04 still answers by SHA with an exact customer count; real-account recordings never reached GitHub); provider marks without permission are removed from history or cleared (ADR-0035) | Launch (D-15) | P12.10 | OPEN |
| M08 | Approve source logo usage for the landing page and the panel; for each provider get permission or swap to a monogram before the repo goes public (owner chose real logos for the internal pilot, [ADR-0035](docs/architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md)) | Brand compliance; Apple, TikTok, Superwall and ECB forbid or restrict logo use without permission | P12.08, P12.10 | OPEN |
| M09 | Trademark search for "MIA – Mobile Intelligence Agent" (TÜRKPATENT, EUIPO/WIPO) | "MIA" alone is weak (R-07) | — | OPEN |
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
| M23 | Allow one write on the Exampleco App Store Connect team for SP-06: MIA creates one `ONGOING` and one `ONE_TIME_SNAPSHOT` Analytics Reports request for one app you name (Apple then generates reports daily; the requests can be left running or stop by themselves when nobody reads them). Name the app, or answer "no" to keep SP-06 on the documentation | The team has no Analytics Reports request, so the real history depth, instance cadence, segment host and inactivity stop cannot be read (P4.15, owner accounts are read-only) | P4.22 | OPEN |
| M24 | A public HTTPS name for the MIA server (Tailscale Funnel, Cloudflare Tunnel or Caddy, [remote access](docs/operations/remote-access.md)) — before going public | claude.ai and ChatGPT connect from the internet | P10.07 | OPEN |
| M26 | Approve the one small reversible real-account ad write in the panel: enable writes on the chosen ad connection, turn on the Guardrails master switch and action type, and approve the agent's proposal in Approvals (split from M22 on 2026-11-26 so P11.03–P11.05, P11.07–P11.08 and P11.28 can run first) | Real-account write approval (U-02, S-05) | P9.12, P11.06 | OPEN |
| M27 | In the pilot panel, bind a GA4 property to the duplicate connection `ga4-1a2b3c4d` or disconnect it (`ga4-5e6f7a8b` is the bound one); optionally grant the Play service account 'View app information' (and 'Release apps to testing tracks') for `com.example.otherapp`, whose releases read returns 403, or accept releases as unavailable for it; after P11.58, P11.46 and P11.47 are merged and deployed, create the MCP token with the scope the P11.58 ADR chose and connect the agent with it | Sync investigation 2026-11-27: the unbound GA4 copy is 7 of 12 failing feeds; the only MCP token is read-only | — (no task waits; needed for agent-triggered sync after P11.58, P11.46 and P11.47 are deployed by P11.03) | OPEN |
| M28 | In the pilot panel: add Simple Kashbok as a project, reconnect Apple Ads and bind it there; give Q-01…Q-03 ad spend (a PX v4 project or bound Google Ads campaigns); optionally set the public URL ([Q sessions](docs/product/pilot-apps.md#q-sessions)) | The VPN Atlantica pilot has no ad spend or Apple Ads data | P11.05 | OPEN |
| M29 | Give 30-day UI totals for one fixed window (ad spend per network, store and RevenueCat revenue), or choose vendor API totals | Reconciliation input | P11.04 | OPEN |
| M30 | Record the RevenueCat pilot project again with `mia dev record revenuecat --probe` (GET only, read-only key) so the account fixture covers `/customers/{id}/events` and `/subscriptions/{id}/transactions` | Confirms the event body key set before amounts, store and product are parsed from it (P14.11); the P4.14 account fixture predates both reads | — | OPEN |

## Manual verification queue

| # | Task | Steps (short) | Platform | Durum |
|---|---|---|---|---|
| MV-01 | P0.17 | Connect Cursor to `python -m spikes.sp08 serve` (or the P3 server) over HTTP with the bearer header; call `spike_echo` ([ADR-0027](docs/architecture/adr/0027-sp08-mcp-sdk-2-fastapi-mount-and-bearer-hook.md)) | desktop | OPEN |
| MV-02 | P0.17 | Gemini CLI with a signed-in Gemini account: let the model call `spike_echo` (connection and tool listing already verified) | desktop | OPEN |
| MV-03 | P3.16 | Demo install (`mia init`, `demo`, `rebuild-warehouse`, `mcp-token create`, server on `127.0.0.1:8790`): connect Cursor with the printed `.cursor/mcp.json`, let the model call `projects_list` and `sql_query`; screenshot Cursor, Claude Code and Codex CLI doing the same (CLI runs already verified headless, [server](docs/mcp/server.md#real-clients-p316-k4)) | desktop | OPEN |
| MV-04 | P11.05 | Judge the Q-01 answer: correct, provenance enough, unsupported parts right? ([Q sessions](docs/product/pilot-apps.md#q-sessions), transcript `Q-01.md`) | desktop | OPEN |
| MV-05 | P11.05 | Judge the Q-02 answer: correct, provenance enough, unsupported parts right? ([Q sessions](docs/product/pilot-apps.md#q-sessions), transcript `Q-02.md`) | desktop | OPEN |
| MV-06 | P11.05 | Judge the Q-03 answer: correct, provenance enough, unsupported parts right? ([Q sessions](docs/product/pilot-apps.md#q-sessions), transcript `Q-03.md`) | desktop | OPEN |
| MV-07 | P11.05 | Judge the Q-04 answer: correct, provenance enough, unsupported parts right? ([Q sessions](docs/product/pilot-apps.md#q-sessions), transcript `Q-04.md`) | desktop | OPEN |
| MV-08 | P11.05 | Judge the Q-05 answer: correct, provenance enough, unsupported parts right? ([Q sessions](docs/product/pilot-apps.md#q-sessions), transcript `Q-05.md`) | desktop | OPEN |
| MV-09 | P11.05 | Judge the Q-06 answer: correct, provenance enough, unsupported parts right? ([Q sessions](docs/product/pilot-apps.md#q-sessions), transcript `Q-06.md`) | desktop | OPEN |
| MV-10 | P11.05 | Judge the Q-07 answer: correct, provenance enough, unsupported parts right? ([Q sessions](docs/product/pilot-apps.md#q-sessions), transcript `Q-07.md`) | desktop | OPEN |
| MV-11 | P11.05 | Judge the Q-08 answer: correct, provenance enough, unsupported parts right? ([Q sessions](docs/product/pilot-apps.md#q-sessions), transcript `Q-08.md`) | desktop | OPEN |

## Release blockers above phases
- A `metrics:guard`, `writes:guard`, `sandbox:test`, `isolation:test` or `secrets:test` violation on the main branch.
- An open row in the manual verification queue.
- A restore drill from backup not yet done (`scn_backup_restore_upgrade`).
- Any GitHub-hosted runner or PR/push trigger in `.github/workflows/`.

## Run Log
The log lives in [RUNLOG.md](RUNLOG.md) (append-only). Archive: `docs/run-log/`. Closed phases: `docs/todo/archive.md`.
