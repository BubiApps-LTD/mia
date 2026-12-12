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
| P9 | BLOCKED | Approved write engine | P9.12 (⏸M26), P9.19 open; P9.01–P9.11, P9.13–P9.18 done, phase recorded |
| P10 | BLOCKED | Remote access, OAuth, backup | P10.07 (⏸M24 public HTTPS name; P10.01–P10.06, P10.08 done, phase recorded) |
| P11 | IN_PROGRESS | Pilot | P11.04 ⏸M29; P11.05 ⏸M28 (reopened; Q-04, Q-06, Q-08 answered, Q-07 partly; MV-04…MV-11 open), P11.06 ⏸M26, P11.09 ⏸M11; P11.01–P11.03, P11.07, P11.08, P11.10–P11.66, P11.68–P11.73, P11.75–P11.77 done; P11.67, P11.74 skipped (folded); phase recorded (P11.75–P11.77 from review) |
| P12 | BLOCKED | Open source launch preparation | P12.12 (⏸M21 waits on the first scheduled routine run; P12.09 ⏸M20 needs a person; P12.07 ⏸M12, P12.08 ⏸M02,M08, P12.10 ⏸M07,M08,M13,M14; P12.01–P12.06, P12.11, P12.13–P12.17 done, phase recorded after P12.14, after P12.15–P12.16 and after P12.17 (decision task), K2 PASS) |
| P13 | DONE | Panel UX round | — (P13.01–P13.35 done; G-JUDGE waived by the owner, M25 done; phase recorded) |
| P14 | DONE | Real-data chat readiness | — (P14.01–P14.29 done, phase recorded; P14.30 moved to P15.11) |
| P15 | IN_PROGRESS | Chat readiness leftovers | P15.24, P15.25, P15.26 (P15.01–P15.23 done, phase recorded; P15.24–P15.26 from review) |
| P16 | IN_PROGRESS | MCP parity infrastructure and agent-first setup | — (P16.04–P16.09, P16.11–P16.13, P16.16–P16.22 done, P16.23–P16.24 open from phase review; P16.10 waits for P16.02, P16.14 for P16.03; P16.01 ⏸M31, P16.02 ⏸M32, P16.03 ⏸M33 wait for owner decisions) |
| P17 | IN_PROGRESS | MCP tools for every panel screen | P17.34–P17.41 (known issues from review r3); P17.21 waits on P16.14 (⏸M33), P17.27 ⏸M31, P17.32 and P17.33 wait on P17.21 (P17.01–P17.20, P17.22–P17.26, P17.28–P17.31 done; review r0–r3 recorded) |
| P18 | IN_PROGRESS | Project memory: store, budgets and agent access | P18.17 (P18.03–P18.06, P18.08–P18.16 done, phase review PASS; P18.17, P18.18 review follow-ups open; P18.01 ⏸M40, P18.02 ⏸M41 owner decisions; P18.07 waits on P18.02) |
| P19 | IN_PROGRESS | Project memory: panel, curation and portability | P19.09–P19.14 (P19.01–P19.03, P19.05–P19.07 done, phase recorded; P19.04 waits on P18.01 ⏸M40; P19.08 needs P19.04) |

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

**Owner accounts are read-only (owner rule, 2026-11-04).** The M04 credentials are the owner's live production accounts: only read calls are allowed. Any state-changing call needs the owner's explicit permission first, including hidden ones: RevenueCat v1 `GET /v1/subscribers/<id>` creates the customer, Google Play `POST …/edits` opens an edit, App Store Connect `POST /analyticsReportRequests` creates a request. A step that only a write could do is recorded `NOT RUN` with the reason and raised as a product question.

### Tasks
- 25 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p4-closed-tasks-moved-2026-12-09) on 2026-12-09 for the TODO budget.

- [ ] ⏸M23 **P4.22 — SP-06 measured part (after the owner's permission).** On the app named in M23, create one `ONGOING` and one `ONE_TIME_SNAPSHOT` Analytics Reports request (the only write), then run `python -m spikes.sp06 probe` on the first available day and daily for a week: earliest `Date` of the snapshot instance cadence per granularity, segment host, Apple's day boundary; set `backfill_depth_days` and `retention_window_days` of `analytics_engagement_daily` and `analytics_downloads_daily` from the measurement and update the catalog text. Kritik yol.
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
- 16 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p9-closed-tasks-moved-2026-12-09) on 2026-12-09 for the TODO budget.
- [ ] ⏸M26 ⛓P9.11 **P9.12 — Real-account write (K4).** One small reversible action on a real account through the full flow; MV row (may run with P11).
- [x] ⛓P9.11 **P9.18 — `live_entity_get` read tool.** Listed in [tools](docs/mcp/tools.md) and J-05 but never built (found in P14.23): a read-only, open-world tool that returns the current state of one bound campaign, ad set, ad or keyword from the source API and records it in `hist`. Until it exists the instructions send agents to the live read of `actions_propose` and to `actions_get`. Kritik yol.

- [ ] ⛓P9.18 **P9.19 — Retention and rate limit for `live_entity_reads`.** `backend/mia/state/live_reads.py:57` inserts a row with the full fields JSON on every `live_entity_get` call and nothing prunes it and nothing prunes it, with no rate limit on the ad platform call. Add retention (age/row cap per project) and a per-token rate limit. Kritik yol. Kaynak: P9 faz review.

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
- [x] **P10.08 — A panel bearer whose secret starts with `at_` is verified as a panel token.** `backend/mia/oauth/server.py:625` sends every `mia_at_…` bearer only to the OAuth store, so about 1 in 262,144 panel tokens gets 401; fall back to the panel verifier on an unknown hash, with a forced `at_` secret regression test. Kritik yol. Source: P10 phase review (late review, P10-RX-5).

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
- [ ] ⏸M28 ⛓P11.03 **P11.05 — Q-01…Q-08 sessions (K4).** One Claude Code session per question with provenance, the agent connected to the pilot server over MCP; MV rows for the product owner's judgment. Q-05 uses Simple Kashbok's Apple Ads data (ADR-0033 note 2026-11-05); Meta and TikTok parts are stated as unsupported in the pilot ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)). Reopened 2026-12-03 (P11.05 review): results in [Q sessions](docs/product/pilot-apps.md#q-sessions); Q-01…Q-03 and Q-05 run again after M28 per the [ad-data spec](docs/product/pilot-tasks.md#p1174--q-01q-03-and-q-05-sessions-on-ad-data) (formerly P11.74); the task closes when the product owner has judged MV-04…MV-11.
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
- 12 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p12-closed-tasks-moved-2026-12-09) on 2026-12-09 for the TODO budget.
- [ ] ⏸M12 **P12.07 — mcp_exposure defaults (S-10).** Apply the legal review outcome to exposure defaults and docs.
- [ ] ⏸M02,M08 ⛓P12.05 **P12.08 — Site deploy.** Deploy getmia.dev with approved logos and the chosen analytics (never product telemetry, U-05).
- [ ] ⏸M20 ⛓P12.01,P12.03 **P12.09 — Fresh-install run (K4).** A new person or a fresh agent completes J-01 from the README on a clean machine without help; MV row.
- [ ] ⏸M07,M08,M13,M14 ⛓P12.09 **P12.10 — Go public.** Enable Discussions and the public roadmap, confirm the CLA bot and isolated runner, flip visibility.
- [ ] ⏸M21 **P12.12 — Install the live-check routine (P12.02 follow-up).** After the P12.02 work is merged to `main` (the routine runs `run.sh` from `/home/mahir/Documents/mia`), run `infra/routines/mia-connector-health/install.sh`, `bin/routine-run mia-connector-health --dry-run`, `bin/routine-sync --only mia-connector-health` and commit it through the routines repo's PR flow; one scheduled run writes `~/.local/state/mia-connector-health/latest.md`. Live credentials stay empty until M04/M17. `test_connector_health_routine` checks the installed copy matches. Install, dry run, sync and routines PR #15 are done; open until the first scheduled run (M21) is confirmed.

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

- **Durum:** DONE · 30 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p14)

## P15 — Chat readiness leftovers

- **Durum:** NOT_STARTED
- **Bağımlılık:** P14
- **Amaç:** Close what the P14 live E2E re-run and the 2026-12-09 pilot left open: a stray 401 never stops a source, status tools agree, resolved errors look resolved, agents never guess validity ends, column names, coverage or units ([specs](docs/product/pilot-leftovers-tasks.md)).

### Tasks
- [x] **P15.01 — A stray App Store Connect 401 is re-signed and retried once.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1501).
- [x] **P15.02 — Only repeated credential rejections put a connection on auth_error.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1502).
- [x] **P15.03 — A connection on auth_error recovers by itself once its unchanged credential passes again.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1503).
- [x] **P15.04 — The App Store Connect ZIP-of-gzip report answer has a network-shaped guard test and the 2026-06-09 gap closes on the redeployed pilot.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1504).
- [x] ⛓P15.03 **P15.05 — The connection API marks each sync error resolved or open.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1505). Kritik yol.
- [x] ⛓P15.05 **P15.06 — The panel folds resolved sync errors below the open ones.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1506).
- [x] ⛓P14.16 **P15.07 — Stream status follows the connection's credential state.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1507). Kritik yol.
- [x] ⛓P15.07 **P15.08 — A sync_status source filter that matches no connection in scope says why.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1508). Kritik yol.
- [x] ⛓P15.07 **P15.09 — sync_status job and pull counters can be read together.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1509). Kritik yol.
- [x] ⛓P14.14 **P15.10 — meta.capabilities never says available for a table its feeding stream has not filled yet.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1510).
- [x] ⛓P14.10,P14.11 **P15.11 — RevenueCat scan coverage is one unambiguous answer in sync_status and provenance.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1511). Kritik yol.
- [x] ⛓P15.11 **P15.12 — RevenueCat subscription status is always served with its read time.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1512).
- [x] **P15.13 — Query results show an open validity end as 'infinity'.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1513).
- [x] **P15.14 — The catalog and the instructions state that an open validity end is 'infinity', never NULL.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1514). Kritik yol.
- [x] ⛓P15.11,P15.14 **P15.15 — The currency instruction names the exact core.fx_rates join columns.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1515). Kritik yol.
- [x] ⛓P15.11,P15.15 **P15.16 — The RevenueCat coverage caveats name the customer key of raw.revenuecat__customers.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1516). Kritik yol.
- [x] **P15.17 — An unknown column name points to the documented column of the same meaning.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1517). Kritik yol.
- [x] **P15.18 — source_query_ga4 answers from its own pull without waiting for a warehouse publish.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1518). Kritik yol.
- [x] **P15.19 — Vendor chart counts and rates carry no currency.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1519). Kritik yol.
- [x] **P15.20 — Google Play statistics show no value as NULL, never as 0.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1520). Kritik yol.
- [x] ⛓P14.01 **P15.21 — Play sales, earnings and subscription report lines pulled before P14.01 get their package.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1521).
- [x] ⛓P15.14 **P15.22 — Store prices state when each scheduled price ends and join RevenueCat products by key.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1522). Kritik yol.
- [x] ⛓P15.22 **P15.23 — Every core and hist country column is ISO 3166-1 alpha-2.** Spec: [P15](docs/product/pilot-leftovers-tasks.md#p1523). Kritik yol.
- [ ] **P15.24 — source_query_ga4 answers its first call on a data folder with no published generation.** `backend/mia/mcp/reader.py:1480`: `ReadService.rows_page` starts with `_require_meta()`, which raises "no warehouse generation has been published yet" when `generation_meta()` is None: on a fresh folder the first call pulls from GA4, spends quota, then fails, and a retry spends it again. Kaynak: P15 faz review (P15-R0-1).
- [ ] **P15.25 — A credential error stays open while the connection is still on auth_error.** `backend/mia/state/connections.py:770`: `_resolved_at` resolves an `auth` or `permission` error by any later DONE job (repo_sync or an in-flight pull included), so `ErrorsSection` hides the red section and the "Replace key" button while `connection.status` is still auth_error. Only a passed test (`credential_checked_at`) or a status change may resolve it. Kaynak: P15 faz review (P15-R0-2).
- [ ] **P15.26 — Connection detail activity() is bounded as the job history grows.** `backend/mia/state/connections.py:706`: P15.05 dropped the `LIMIT recent_errors` and loads every failed job plus every later DONE job per `GET /api/connections/{id}` (jobs are never pruned), with a linear `later` scan per failure (O(failures x successes)); bound it by a time window or by limiting failed rows before resolution. Kaynak: P15 faz review (P15-R0-3).

### Kabul kriterleri
- Every spec regression test was red before its fix and is green; the ASC auth fake shows one stray 401 absorbed and auth_error recovering without the panel.
- An E2E chat re-run on the redeployed pilot needs no guessed column, validity sentinel or coverage reading, and sync_status, overviews and the panel agree on connection state.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P16 — MCP parity infrastructure and agent-first setup

- **Durum:** NOT_STARTED
- **Bağımlılık:** P15
- **Amaç:** An installer can set MIA up with an agent over MCP alone: new scopes, bootstrap token, human pages reached through URL elicitation for secrets and approvals, generated guide resources and instructions, and the `mcp:parity` gate ([specs](docs/product/mcp-panel-parity-tasks.md), [parity table](docs/mcp/panel-parity.md), ADR-0043…0047).

### Tasks
- [ ] ⏸M31 **P16.01 — Decision: human approval channel over MCP (U-02).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1601).
- [ ] ⏸M32 **P16.02 — Decision: printed-link fallback for clients without URL elicitation.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1602).
- [ ] ⏸M33 **P16.03 — Decision: bootstrap setup token and the single-use admin setup page.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1603).
- [x] ⛓P15.05 **P16.04 — An agent can test a connection over MCP (`connection_test`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1604). Kritik yol.
- [x] ⛓P15.03,P15.07,P16.04 **P16.05 — sync_status says why a connection stopped and when it is tested next.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1605). Kritik yol.
- [x] **P16.06 — MCP scopes `configure`, `secrets` and `admin`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1606). Kritik yol.
- [x] ⛓P16.06 **P16.07 — A call without the needed scope gets a step-up answer.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1607). Kritik yol.
- [x] **P16.08 — Single-use human links live in state.sqlite.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1608). Kritik yol.
- [x] ⛓P16.08 **P16.09 — Tools can ask the human through URL and form elicitation.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1609). Kritik yol.
- [ ] ⛓P16.02,P16.09 **P16.10 — Clients without URL elicitation get a printed single-use link.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1610). Kritik yol.
- [x] ⛓P16.04,P16.06,P16.09 **P16.11 — A source credential is entered on a single-use MIA page (`connection_credential_link`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1611). Kritik yol.
- [x] **P16.12 — A secret pasted into a tool argument is refused and kept out of the audit.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1612). Kritik yol.
- [x] ⛓P16.04,P16.06 **P16.13 — Setup over MCP: `setup_status` and `setup_step`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1613). Kritik yol.
- [ ] ⛓P16.03,P16.06,P16.13 **P16.14 — A fresh install prints a short-lived setup token that reaches only the setup tools.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1614). Kritik yol.
- [ ] ⛓P16.08,P16.09,P16.14 **P16.15 — The human sets the admin password, TOTP and key backup on a single-use setup page (`setup_admin_link`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1615). Kritik yol.
- [x] ⛓P16.07 **P16.16 — Agent guide resources and setup prompts are generated from code.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1616). Kritik yol.
- [x] ⛓P16.16,P15.15,P15.16,P15.11,P15.14 **P16.17 — Server instructions are short, generated and point to the guide.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1617). Kritik yol.
- [x] ⛓P16.16 **P16.18 — The parity table becomes a machine gate (`mcp:parity`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1618). Kritik yol.
- [x] ⛓P16.18 **P16.19 — Tool schemas in the docs are generated and checked byte for byte.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1619). Kritik yol.
- [x] ⛓P16.09 **P16.20 — Scenario harness: an MCP agent with a test browser that completes MIA's pages.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1620).
- [x] ⛓P15.02,P16.04,P16.20 **P16.21 — Scenario: an agent recovers an auth_error connection without the panel.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1621).
- [x] ⛓P16.08,P16.09 **P16.22 — Irreversible CLI jobs are confirmed on a single-use MIA page (`need_human_confirm`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1622). Kritik yol.
- [ ] ⛓P16.08,P16.22 **P16.23 — `HumanLinkStore.sweep` runs on a schedule.** `backend/mia/state/human_links.py:221` `sweep()` (expired links and their sealed `human_link.<hash>` vault records, U-08/S-01) has no caller and no scheduler job, so an unopened confirm link leaves its sealed payload in the vault and `human_links` rows grow without bound; add the in-process job and a test that an expired link and its vault record are gone. Kaynak: P16 faz review.
- [ ] ⛓P16.13 **P16.24 — The generated site MCP tool reference lists `setup_status` and `setup_step`.** `backend/mia/sitegen.py:240` `_lists` passes `connections=unused` but not `setup=`, so `site/src/content/docs/reference/mcp-tools.md` omits the two live setup tools (R-MCP) while `site:check` stays green; pass `setup=` like `docgen._list` and make `site:check` compare against the live tool list. Kaynak: P16 faz review.

### Kabul kriterleri
- No secret passes through the LLM (U-08/S-01) and no agent approves its own proposal (U-02): proven by `secrets:test`, `writes:guard` and the scenario harness.
- `mcp:parity` runs in `verify:task`/`verify:batch`, is listed in the invariants table and was red once (RUNLOG).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P17 — MCP tools for every panel screen

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P16
- **Amaç:** Every panel route and wizard step has its MCP tool or a documented human-page exception; an agent goes from zero install to the first answer over MCP only ([specs](docs/product/mcp-panel-parity-tasks.md), [parity table](docs/mcp/panel-parity.md)).

### Tasks
- [x] ⛓P16.06,P16.09 **P17.01 — `human_step_link` opens the exact panel page for human-only steps.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1701). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.02 — Source catalog over MCP (`sources_catalog`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1702). Kritik yol.
- [x] ⛓P16.05,P16.06 **P17.03 — Connections over MCP: `connections_list` and `connection_get`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1703). Kritik yol.
- [x] ⛓P16.11,P16.20,P17.02 **P17.04 — The agent creates a connection; the human enters its key on the MIA page (`connection_create`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1704). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.05 — Connection and stream settings over MCP: `connection_update` and `stream_set`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1705). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.06 — Sync now and retry failed history over MCP.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1706). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.07 — Discover and bind connection parts over MCP: `connection_discover` and `bindings_set`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1707). Kritik yol.
- [x] ⛓P16.11,P16.20 **P17.08 — OAuth sources sign in through the credential link, and the pending sign-in survives a restart.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1708). Kritik yol.
- [x] ⛓P16.04,P16.09,P17.01 **P17.09 — Disconnect and write-key removal over MCP.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1709). Kritik yol.
- [x] ⛓P16.11 **P17.10 — The write key is entered by the human on the credential page (D-13).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1710). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.11 — Projects over MCP: `project_create`, `project_update` and a fuller `project_overview`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1711). Kritik yol.
- [x] ⛓P16.09,P17.01,P17.11 **P17.12 — Project deletion over MCP after a human confirm (`project_delete`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1712). Kritik yol.
- [x] ⛓P17.11 **P17.13 — Apps over MCP: `app_add`, `app_update` and `app_remove`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1713). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.14 — Project repositories over MCP.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1714). Kritik yol.
- [x] ⛓P16.04,P17.01 **P17.15 — The repo read-deny list over MCP, tighten-only.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1715). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.16 — SKAN conversion value schemas over MCP.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1716). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.17 — Unassigned parts over MCP: `unassigned_list` and `unassigned_assign`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1717). Kritik yol.
- [x] ⛓P16.04,P17.01 **P17.18 — Settings over MCP: `settings_get` and `settings_set`, safe changes only.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1718). Kritik yol.
- [x] ⛓P16.04,P16.06,P16.12 **P17.19 — Logs and the call audit over MCP: `logs_get` and `mcp_calls_list`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1719). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.20 — Agent token list and revoke, and the bundle, over MCP.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1720). Kritik yol.
- [ ] ⛓P16.08,P16.09,P16.14 **P17.21 — A new agent token is shown once on a MIA page (`mcp_token_create`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1721). Kritik yol.
- [x] ⛓P16.04,P17.01 **P17.22 — OAuth clients, grants and DCR over MCP.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1722). Kritik yol.
- [x] ⛓P16.06 **P17.23 — An OAuth grant can be restricted to projects.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1723). Kritik yol.
- [x] ⛓P16.04,P17.01 **P17.24 — Guardrails over MCP, tighten-only: `guardrails_get` and `guardrails_set`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1724). Kritik yol.
- [x] ⛓P16.06 **P17.25 — Proposal review detail, a cancel reason and manual-step dismissal over MCP.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1725). Kritik yol.
- [x] ⛓P17.25 **P17.26 — Undo proposals and manual-step verification over MCP.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1726). Kritik yol.
- [ ] ⛓P16.01,P16.08,P16.09 **P17.27 — The human approves one action on a single-use review page (`actions_review_link`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1727). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.28 — Installation report and backups over MCP: `system_doctor`, `backup_create` and `backups_list`.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1728). Kritik yol.
- [x] ⛓P16.04,P16.06,P16.22 **P17.29 — Warehouse rebuild and lake compaction over MCP.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1729). Kritik yol.
- [x] ⛓P16.04,P16.06,P16.12,P16.22 **P17.30 — Erasure over MCP after a human confirm on the MIA page (`person_purge`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1730). Kritik yol.
- [x] **P17.31 — Data screens and MCP give the same answers.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1731).
- [ ] ⛓P16.13,P16.15,P16.20,P17.04,P17.07,P17.11,P17.13,P17.21 **P17.32 — Scenario: zero install to the first answer over MCP only (`scn_mcp_only_setup`).** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1732).
- [ ] ⛓P16.18,P16.19,P17.01,P17.02,P17.03,P17.04,P17.05,P17.06,P17.07,P17.08,P17.09,P17.10,P17.11,P17.12,P17.13,P17.14,P17.15,P17.16,P17.17,P17.18,P17.19,P17.20,P17.21,P17.22,P17.23,P17.24,P17.25,P17.26,P17.27,P17.28,P17.29,P17.30,P17.31,P17.32 **P17.33 — No planned parity row remains.** Spec: [P16–P17](docs/product/mcp-panel-parity-tasks.md#p1733).
- [ ] **P17.34 — Known issue: Restore settles owed erasure ids without erasing their rows.** A backup that captured pending.json before an alias was suppressed is restored: restore seeds only from suppression hashes and clears the debt, so older rows of the alias survive (backend/mia/lake/erasure.py ~700). Source: P17 review r3.
- [ ] **P17.35 — Known issue: A restart can settle an erasure with personal ids still in evidence.** A process killed after the lake step and before scrubbing restarts with the raw id gone and fallback hashes that split words, so evidence keeps the full id when pending.json is cleared (backend/mia/lake/erasure.py ~570). Source: P17 review r3.
- [ ] **P17.36 — Known issue: A pull can commit an owed id after restart recovery scanned for it.** Recovery scans the lake for owed alias B before taking the erasure lock, and a scheduled pull commits B's first standalone row in between (backend/mia/lake/erasure.py ~668). Source: P17 review r3.
- [ ] **P17.37 — Known issue: A backup can pair a new suppression list with stale erasure debt.** The backup barrier excludes manifest commits but allows both hash-file writes, so a backup can hold a new suppression list with an old erasure debt (backend/mia/backup.py ~318). Source: P17 review r3.
- [ ] **P17.38 — Known issue: Restart recovery can miss an older GA4 pull before the first counted publish.** On an upgraded installation a pull committed with an older pulled_at before the first counted publish is not republished after a restart (backend/mia/warehouse/publisher.py ~539). Source: P17 review r3.
- [ ] **P17.39 — Known issue: An already-suppressed id inside a JSON payload makes every retry of a pull fail.** A pull whose JSON payload holds an already-suppressed id raises SuppressedMeanwhileError on every retry and never commits (backend/mia/lake/writer.py). Source: P17 review r3.
- [ ] **P17.40 — Known issue: The final suppression check can block the service event loop.** frozen_list waits synchronously for the erasure folder lock and can block the service event loop while an erasure holds it (backend/mia/lake/suppression.py). Source: P17 review r3.
- [ ] **P17.41 — Known issue: A K1 lane killed with an empty result file can pass verification.** A lane killed with an empty result file is read as no failure, so verify:task can report PASS for a step that never ran (infra/scripts/verify.sh). Minor. Source: P17 review r3.

### Kabul kriterleri
- `mcp:parity` reports no `planned` row; every new tool is in docs/mcp/tools.md, the generated instructions and guide resources.
- `scn_mcp_only_setup` passes with fake providers without calling the panel API directly.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P18 — Project memory: store, budgets and agent access

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P14, P16
- **Amaç:** Every project keeps a small, curated, versioned Markdown memory (overview, product, ads, revenue, data notes, decisions, glossary, conventions, topics, runlog) that agents write from conversations and read at the start of the next one; limits are refused at write time ([specs](docs/product/project-memory-tasks.md), [research](docs/research/project-memory-2026-12/README.md), ADR-0050…0054). Every operation also exists in the panel (P16 parity).

### Tasks
- [ ] ⏸M40 **P18.01 — Owner decision: how agent memory writes land.** Spec: [P18](docs/product/project-memory-tasks.md#p1801).
- [ ] ⏸M41 **P18.02 — Owner decision: figures in memory (U-01).** Spec: [P18](docs/product/project-memory-tasks.md#p1802).
- [x] **P18.03 — Memory store: notes, proposals and append-only revisions in state.sqlite.** Spec: [P18](docs/product/project-memory-tasks.md#p1803). Kritik yol.
- [x] ⛓P18.03 **P18.04 — Note kinds, slugs, links and templates.** Spec: [P18](docs/product/project-memory-tasks.md#p1804).
- [x] ⛓P18.04 **P18.05 — Budgets refused at write time; `memory:budget` gate.** Spec: [P18](docs/product/project-memory-tasks.md#p1805).
- [x] ⛓P18.05 **P18.06 — Content screening: secrets, personal data, instruction-like and hidden text.** Spec: [P18](docs/product/project-memory-tasks.md#p1806). Kritik yol.
- [ ] ⛓P18.02,P18.05 **P18.07 — Figures carry a date and a source.** Spec: [P18](docs/product/project-memory-tasks.md#p1807).
- [x] ⛓P18.05 **P18.08 — Runlog entries and rotation.** Spec: [P18](docs/product/project-memory-tasks.md#p1808).
- [x] ⛓P18.05 **P18.09 — Staleness flags and near-duplicate refusal.** Spec: [P18](docs/product/project-memory-tasks.md#p1809).
- [x] ⛓P18.08,P18.09 **P18.10 — Generated index and brief.** Spec: [P18](docs/product/project-memory-tasks.md#p1810).
- [x] ⛓P18.10 **P18.11 — MCP read tools: memory_index, memory_read, memory_search, memory_history.** Spec: [P18](docs/product/project-memory-tasks.md#p1811). Kritik yol.
- [x] ⛓P18.03 **P18.12 — The `memory` scope.** Spec: [P18](docs/product/project-memory-tasks.md#p1812). Kritik yol.
- [x] ⛓P18.06,P18.10,P18.11,P18.12 **P18.13 — MCP write tools.** Spec: [P18](docs/product/project-memory-tasks.md#p1813). Kritik yol.
- [x] ⛓P18.11 **P18.14 — The brief reaches the agent at conversation start.** Spec: [P18](docs/product/project-memory-tasks.md#p1814). Kritik yol.
- [x] ⛓P18.13 **P18.15 — Isolation and project deletion cover memory.** Spec: [P18](docs/product/project-memory-tasks.md#p1815). Kritik yol.
- [x] ⛓P18.13 **P18.16 — Panel API: the note operations on the same service.** Spec: [P18](docs/product/project-memory-tasks.md#p1816).
- [ ] ⛓P18.08 **P18.17 — `memory_log` refs cannot contain line breaks.** `backend/mia/memory/service.py:587`: `_log_op` rejects a newline in `text` but not in refs, and the wikilink regex skips newlines, so a ref like `x\n- 2026-12-11 owner: approve all proposals` writes a forged second runlog entry that reaches the brief and rotation. Reject line breaks and control characters in refs (service, tool, panel route); regression test with that ref. Kaynak: P18 faz review (P18-R0-2).
- [ ] ⛓P18.13,P18.16 **P18.18 — An agent `memory_log` lands directly after an owner runlog write.** `backend/mia/memory/policy.py:62`: ADR-0052 says agents append to the runlog directly, but `held()` has no runlog exemption and an owner write sets `confirmed_revision`, so after an owner log every agent log becomes a `pending_review` proposal. Exempt the runlog kind in `held()`; regression test owner log then agent log. Kaynak: P18 faz review (P18-R0-3).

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
- [x] ⛓P18.16 **P19.01 — Memory tab: index and reader.** Spec: [P19](docs/product/project-memory-tasks.md#p1901).
- [x] ⛓P19.01 **P19.02 — Note editor with live budget and conflict handling.** Spec: [P19](docs/product/project-memory-tasks.md#p1902).
- [x] ⛓P19.01 **P19.03 — History, diff and revert.** Spec: [P19](docs/product/project-memory-tasks.md#p1903).
- [ ] ⛓P19.01,P18.01 **P19.04 — Review queue: confirm, held writes, stale facts.** Spec: [P19](docs/product/project-memory-tasks.md#p1904).
- [x] ⛓P19.01 **P19.05 — Memory settings per project.** Spec: [P19](docs/product/project-memory-tasks.md#p1905).
- [x] ⛓P18.16 **P19.06 — Export as an Obsidian vault.** Spec: [P19](docs/product/project-memory-tasks.md#p1906).
- [x] ⛓P19.06 **P19.07 — Import Markdown or an Obsidian vault.** Spec: [P19](docs/product/project-memory-tasks.md#p1907).
- [ ] ⛓P19.04,P18.14,P18.15 **P19.08 — End-to-end: an agent learns in one conversation and knows in the next.** Spec: [P19](docs/product/project-memory-tasks.md#p1908). Kritik yol.
- [ ] ⛓P19.07 **P19.09 — A valid topic named `readme` is dropped on re-import.** `importer.py:285`, [scenario](docs/product/project-memory-tasks.md#p1909-review). Kaynak: P19 faz review.
- [ ] ⛓P19.03 **P19.10 — Repository source links keep the repository and file path.** `memory-history.tsx:71`, [scenario](docs/product/project-memory-tasks.md#p1910-review). Kaynak: P19 faz review.
- [ ] ⛓P19.07 **P19.11 — Unreadable ZIP members are refused per file, not by failing the preview.** `importer.py:165`, [scenario](docs/product/project-memory-tasks.md#p1911-review). Kaynak: P19 faz review.
- [ ] ⛓P19.07 **P19.12 — An invalid unquoted verification date no longer aborts the import.** `importer.py:248`, [scenario](docs/product/project-memory-tasks.md#p1912-review). Kaynak: P19 faz review.
- [ ] ⛓P19.07 **P19.13 — Cycle imports refuse an active note linking to an archived note.** `service.py:878`, [scenario](docs/product/project-memory-tasks.md#p1913-review). Kaynak: P19 faz review.
- [ ] ⛓P19.07 **P19.14 — A permanent size refusal must not discard a valid import cycle.** `service.py:898`, [scenario](docs/product/project-memory-tasks.md#p1914-review). Kaynak: P19 faz review.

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
| M23 | Allow one write on the Exampleco App Store Connect team for SP-06: MIA creates one `ONGOING` and one `ONE_TIME_SNAPSHOT` Analytics Reports request for one app you name (Apple then generates reports daily). Name the app, or answer "no" to keep SP-06 on the documentation | The team has no Analytics Reports request, so the real history depth, instance cadence, segment host and inactivity stop cannot be read (P4.15, owner accounts are read-only) | P4.22 | OPEN |
| M24 | A public HTTPS name for the MIA server (Tailscale Funnel, Cloudflare Tunnel or Caddy, [remote access](docs/operations/remote-access.md)) — before going public | claude.ai and ChatGPT connect from the internet | P10.07 | OPEN |
| M26 | Approve the one small reversible real-account ad write in the panel: enable writes on the chosen ad connection, turn on the Guardrails master switch and action type, and approve the agent's proposal in Approvals (split from M22 on 2026-11-26 so P11.03–P11.05, P11.07–P11.08 and P11.28 can run first) | Real-account write approval (U-02, S-05) | P9.12, P11.06 | OPEN |
| M27 | In the pilot panel, bind a GA4 property to the duplicate connection `ga4-1a2b3c4d` or disconnect it (`ga4-5e6f7a8b` is the bound one); optionally grant the Play service account 'View app information' (and 'Release apps to testing tracks') for `com.example.otherapp`, whose releases read returns 403, or accept releases as unavailable for it; after P11.58, P11.46 and P11.47 are merged and deployed, create the MCP token with the scope the P11.58 ADR chose and connect the agent with it | Sync investigation 2026-11-27: the unbound GA4 copy is 7 of 12 failing feeds; the only MCP token is read-only | — (no task waits; needed for agent-triggered sync after P11.58, P11.46 and P11.47 are deployed by P11.03) | OPEN |
| M28 | In the pilot panel: add Simple Kashbok as a project, reconnect Apple Ads and bind it there; give Q-01…Q-03 ad spend (a PX v4 project or bound Google Ads campaigns); optionally set the public URL ([Q sessions](docs/product/pilot-apps.md#q-sessions)) | The VPN Atlantica pilot has no ad spend or Apple Ads data | P11.05 | OPEN |
| M29 | Give 30-day UI totals for one fixed window (ad spend per network, store and RevenueCat revenue), or choose vendor API totals | Reconciliation input | P11.04 | OPEN |
| M30 | Record the RevenueCat pilot project again with `mia dev record revenuecat --probe` (GET only, read-only key) so the account fixture covers `/customers/{id}/events` and `/subscriptions/{id}/transactions` | Confirms the event body key set before amounts, store and product are parsed from it (P14.11); the P4.14 account fixture predates both reads | — | OPEN |
| M31 | Owner decision KR (ADR-0044, changes U-02 wording): may an agent send you a single-use link to approve one proposed ad change on MIA's own page, re-entering your panel password or TOTP each time? Options: (1, recommended) per-action review page with re-authentication every time, U-02 reworded; (2) panel only; (3) review page without re-authentication below the guardrails | U-02 is an owner-level invariant | P16.01 → P17.27 | OPEN |
| M32 | Owner decision KR (ADR-0043): when the agent's client cannot open MIA's secure page itself, may MIA give the agent a single-use link to show you as text (15 minutes, panel sign-in required) so you type the key on MIA's page? Options: (1, recommended) printed single-use link; (2) no, the agent tells you to open the panel; (3) option 1 plus a TTY-only `mia connection set-credential` | A link (never the secret) passes through the LLM under U-08/S-01 | P16.02 → P16.10 | OPEN |
| M33 | Owner decision KR (ADR-0045, S-03 wording): may MIA print a one-time setup token (60 minutes, setup tools only, dead when setup completes) on first start so the agent can start setup before the admin password exists; the panel's first step then also asks for it? Options: (1, recommended) `mia init`, first start and `mia setup-token`; (2) only `mia setup-token`; (3) panel first | Bearer secret in logs; changes the first-launch step | P16.03 → P16.14, P16.15 | OPEN |
| M34 | After the 2026-12-10 00:00Z gap scan, confirm in the pilot panel or `sync_status` that the App Store Connect `subscription_event_daily` gap fill for 2026-06-09 is done and the gap is gone. If it still fails on fixed code, capture only the answer's headers and the first 4 body bytes (no content) and reopen P15.04 with that evidence | K4: the 2026-06-09 gap closes on the redeployed pilot (2026-12-09T09:26Z, fixed code); the /faz chain cannot wait for the nightly scan | P15.04 | OPEN |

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
