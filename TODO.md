# MIA Master TODO — P0 → P25

- **Plan version:** 1.0 · **Baseline:** 2026-10-30 · **Source blueprint:** v1 ([docs/blueprint/mia-blueprint-v1.md](docs/blueprint/mia-blueprint-v1.md) §24–§28)
- **Overall status:** v1 built through P10; internal pilot on BubiApps' own apps runs before going public ([ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)); the panel UX round (P13) is done ([ADR-0035](docs/architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md)). The public-readiness round P20–P25 (owner-approved plan and decisions of 2026-12-21, [research and decisions](docs/research/public-readiness-2026-12/README.md), ADR-0057…0061) runs with the P16–P19 tasks those decisions released and before the repo goes public (P12.10).

> Format and markers: [docs/development/workflow.md](docs/development/workflow.md#todo-format). The field names `Durum` / `Bağımlılık` / `Amaç`, the headings "Kabul kriterleri" / "Doğrulama" and the phrase "Kritik yol." are parsed by the workflow tooling and stay as they are ([ADR-0024](docs/architecture/adr/0024-blueprint-system-setup.md)). Blueprint manual IDs M-01…M-13 are written M01…M13 here; M14–M16 were added at setup. Details of each task live in the linked docs; a task names only what to build and how it is proven.

## Status legend
NOT_STARTED · IN_PROGRESS (at least one task done) · BLOCKED (only manual tasks left) · DONE (all tasks `[x]`/`[~]`)

## Status summary
Longer per-phase history: [status notes](docs/todo/status-notes.md).

| Phase | Status | Theme | Next open task |
|---|---|---|---|
| P0 | BLOCKED | Foundation, gates and desk spikes | P0.13 (⏸M03) |
| P1 | DONE | Core platform | — |
| P2 | DONE | Panel shell and setup wizard | — |
| P3 | DONE | MCP core | — (MV-03 open) |
| P4 | BLOCKED | Connector wave 1 | P4.22 (⏸M23) ([notes](docs/todo/status-notes.md#p4)) |
| P5 | DONE | Connector wave 2 | — ([notes](docs/todo/status-notes.md#p5)) |
| P6 | DONE | Connector wave 3 | — ([notes](docs/todo/status-notes.md#p6)) |
| P7 | DONE | Link layer and automatic assignment | — ([notes](docs/todo/status-notes.md#p7)) |
| P8 | DONE | GitHub integration | — ([notes](docs/todo/status-notes.md#p8)) |
| P9 | BLOCKED | Approved write engine | P9.12 (⏸M26) ([notes](docs/todo/status-notes.md#p9)) |
| P10 | BLOCKED | Remote access, OAuth, backup | P10.07 (⏸M24) ([notes](docs/todo/status-notes.md#p10)) |
| P11 | IN_PROGRESS | Pilot | P11.04 ⏸M29; P11.05 ⏸M28, P11.06 ⏸M26, P11.09 ⏸M11 ([notes](docs/todo/status-notes.md#p11)) |
| P12 | BLOCKED | Open source launch preparation | P12.12 (⏸M21); P12.09 ⏸M20, P12.07 ⏸M12, P12.08 ⏸M02, P12.10 ⏸M07,M13,M14 ([notes](docs/todo/status-notes.md#p12)) |
| P13 | DONE | Panel UX round | — ([notes](docs/todo/status-notes.md#p13)) |
| P14 | DONE | Real-data chat readiness | — ([notes](docs/todo/status-notes.md#p14)) |
| P15 | DONE | Chat readiness leftovers | — ([notes](docs/todo/status-notes.md#p15)) |
| P16 | IN_PROGRESS | MCP parity infrastructure and agent-first setup | all tasks done (P16.32 done: a finished reveal is never reported for a fresh new_link link made in the same second; P16.31 done: no replacement link once its step was used; P16.29 done: a completed older link is reported over a newer unused one, a token reveal ends its replacement links; P16.30 dropped: revision 0040 never left this branch; P16.28 done: unused links from before revision 0040 count as elicited; P16.27 done: the setup token reads the guides; P16.26 done; P16.01–P16.03 decided; P16.10 printed link; P16.14 `mia setup-token`; P16.15 admin setup page) ([notes](docs/todo/status-notes.md#p16)) |
| P17 | DONE | MCP tools for every panel screen | — (phase review: no findings; P17.45 reveal page no-read table access done; P17.44 reveal page table access done; P17.33 strict `mcp:parity` done) ([notes](docs/todo/status-notes.md#p17)) |
| P18 | DONE | Project memory: store, budgets and agent access | — (phase review: no open findings; P18.19–P18.25 done; P18.07 figure check built, ADR-0053) ([notes](docs/todo/status-notes.md#p18)) |
| P19 | IN_PROGRESS | Project memory: panel, curation and portability | — (phase review: P19.16–P19.26 done, P19.27 covered by P19.25; P19.28–P19.30 done; open P19.31) ([notes](docs/todo/status-notes.md#p19)) |
| P20 | IN_PROGRESS | Public-readiness UX blockers | open P20.18 (phase review; P20.17 done: the installer takes the port from `docker compose config` and parses no `.env`; P20.01–P20.16 done) |
| P21 | IN_PROGRESS | Agent-first setup | open P21.14 (phase review; P21.06 done with the smoke measurement; P21.09–P21.13 done) ([notes](docs/todo/status-notes.md#p21)) |
| P22 | DONE | Demo story | — (P22.01–P22.08 done; phase review r0–r2 fixed; the r2 K2 red `test_callers_use_the_name_constants` fixed in 654ee9f5) ([notes](docs/todo/status-notes.md#p22)) |
| P23 | IN_PROGRESS | Brand system | open P23.05, P23.06, P23.07 (phase review; P23.01–P23.04 done: the nameplate files, one token set, vendor files or text tiles behind one flag, the brand page and the hashed forbidden-name scan) |
| P24 | IN_PROGRESS | Panel console | open P24.10, then review follow-ups P24.13-P24.16 (P24.09 done: the System & security page, `GET /api/system/doctor` ⇄ `system_doctor` and the switch history; P24.03 done: the Activity stream, `activity_list` and its export; P24.01 done: the ADR-0060 sidebar, the freshness pill, the disabled primary pair, published time in UTC, state headers; P24.12 done: reject reason codes) |
| P25 | IN_PROGRESS | README, media, docs and discoverability | open P25.04, then review follow-ups P25.11-P25.14 (P25.01 done: `docs/assets/media.json`, `media:check`, named recordings; P25.02 done: REC-0…REC-6 in `docs/assets/recordings/`; P25.03 done: the hero in `docs/assets/readme/`, MV-14 open; P25.05 done: the linked pages and `docs/assets/readme-claims.json`); P25.06 is the last README change; P25.09 and P25.10 (⏸M43) follow it |

## Next task
`infra/scripts/gate next` (one task) · `gate next --list` (everything an agent can do) · `gate next --summary` · workflow: `/isler` (chain plan), `/faz zincir`

## P0 — Foundation, gates and desk spikes

- **Durum:** BLOCKED
- **Bağımlılık:** —
- **Amaç:** Repo skeleton, toolchain, machine gates, the demo identity seed and the desk spikes, so that every later phase is built against enforced rules.

### Tasks
- 17 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p0-p10-p16-p17-p18-p19-closed-tasks-moved-2026-12-21) on 2026-12-21 for the TODO budget.
- [ ] ⏸M03 ⛓P0.12 **P0.13 — First manual CI run.** Dispatch `ci.yml` once on the registered runner; record the result (or NOT RUN + reason) in RUNLOG.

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
- **Amaç:** Agents propose; MIA applies only after per-action approval, within guardrails ([approval engine](docs/writes/approval-engine.md)).

### Tasks
- 16 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p9-closed-tasks-moved-2026-12-09) on 2026-12-09 for the TODO budget.
- [ ] ⏸M26 ⛓P9.11 **P9.12 — Real-account write (K4).** One small reversible action on a real account through the full flow; MV row (may run with P11).
- 4 more closed tasks (P9.18–P9.21) moved to [docs/todo/archive.md](docs/todo/archive.md#p9-p18-closed-tasks-moved-2026-12-13) on 2026-12-13 for the TODO budget.

- [x] ⛓P9.20 **P9.22 — Publisher prune ignores a future-dated read.** `live_reads.py:130`: prune anchors on the newest read per project, so one read stamped by a forward clock jump deletes the older history; anchor on the current time or skip future reads. Kritik yol. Kaynak: P9 faz review.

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
- 7 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p0-p10-p16-p17-p18-p19-closed-tasks-moved-2026-12-21) on 2026-12-21 for the TODO budget.
- [ ] ⏸M24 ⛓P10.03 **P10.07 — Real remote clients (K4).** claude.ai custom connector and ChatGPT developer mode against a public HTTPS install; MV row.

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
- [x] **P11.78 — App Store engagement builds on a real account's report history.** The 2026-12-17 pilot redeploy could not publish: the P15.23 `IN` join over both code columns of `link.country_codes` hits a DuckDB 2.0.0 internal error; now one equality lookup. Kaynak: pilot redeploy.
- [x] **P11.79 — The query worker writes JSON lines only.** DuckDB drew its progress bar on the worker's stdout from 2 s on; a query interrupted at its timeout had its JSON reply on the bar's line and the supervisor never saw it. Kaynak: P11.78 K2 (sandbox:test).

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
- [ ] ⏸M02 ⛓P12.05,P25.08,P23.03 **P12.08 — Site deploy.** Deploy getmia.dev with approved logos and the chosen analytics (never product telemetry, U-05).
- [ ] ⏸M20 ⛓P12.01,P12.03,P25.06,P21.06 **P12.09 — Fresh-install run (K4).** A new person or a fresh agent completes J-01 from the README on a clean machine without help; MV row.
- [ ] ⏸M07,M13,M14 ⛓P12.09,P25.06,P25.09,P25.10 **P12.10 — Go public.** Enable Discussions and the public roadmap, confirm the CLA bot and isolated runner, flip visibility.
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

- **Durum:** DONE · 32 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p15)

## P16 — MCP parity infrastructure and agent-first setup

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P15
- **Amaç:** An installer can set MIA up with an agent over MCP alone: new scopes, bootstrap token, human pages reached through URL elicitation for secrets and approvals, generated guide resources and instructions, and the `mcp:parity` gate ([specs](docs/product/mcp-panel-parity-tasks.md), [parity table](docs/mcp/panel-parity.md), ADR-0043…0047).

### Tasks
- 12 closed leftover tasks of P16–P21 moved to [docs/todo/archive.md](docs/todo/archive.md#p16p21-leftover-tasks-closed-moved-2026-12-22) for the TODO budget.
- 6 closed tasks of the 2026-12-21 chain moved to [docs/todo/archive.md](docs/todo/archive.md#p16-p17-p18-p19-p20-chain-tasks-closed-moved-2026-12-21) for the TODO budget.
- 19 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p0-p10-p16-p17-p18-p19-closed-tasks-moved-2026-12-21) on 2026-12-21 for the TODO budget.
- [x] ⛓P16.10 **P16.29 — A replacement printed link can hide a completed token reveal.** `backend/migrations/versions/0040_human_link_elicited.py:32`: a pending reveal link printed on revision 0039 is replaced after the upgrade, and the poll then reads only the newer unused link, so completing the original link leaves `pending` and a second completion makes a second active token. Kaynak: P16 faz review.
- [x] ⛓P16.10 **P16.31 — Bilinen sorun: a pending poll can issue a fresh reveal link after the step completes.** `backend/mia/state/human_links.py:217`: two polls select the same unused elicited link, the first replacement is completed (the original expires with `used_at` null), and the second poll's `replace()` checks only `used_at`, so it returns a second live link and completing it issues a second token. Kaynak: P16 faz review.
- [x] ⛓P16.10 **P16.32 — An older completion can be reported for a fresh link created in the same second.** `backend/mia/mcp/elicit.py:197`: `used_at` equals the fresh link's `created_at` at whole-second precision, so the poll returns done for the older reveal while the new page is pending. Kaynak: P16 faz review.

### Kabul kriterleri
- No secret passes through the LLM (U-08/S-01) and no agent approves its own proposal (U-02): proven by `secrets:test`, `writes:guard` and the scenario harness.
- `mcp:parity` runs in `verify:task`/`verify:batch`, is listed in the invariants table and was red once (RUNLOG).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P17 — MCP tools for every panel screen

- **Durum:** DONE · 2 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p17)

## P18 — Project memory: store, budgets and agent access

- **Durum:** DONE · 3 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p18)

## P19 — Project memory: panel, curation and portability

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P18
- **Amaç:** The owner reads, edits, confirms, reviews, reverts, exports and imports each project's memory in a finished panel tab, and an agent provably recalls in a new conversation what it learned in an earlier one ([specs](docs/product/project-memory-tasks.md)).

### Tasks
- 2 closed tasks of the 2026-12-21 chain moved to [docs/todo/archive.md](docs/todo/archive.md#p16-p17-p18-p19-p20-chain-tasks-closed-moved-2026-12-21) for the TODO budget.
- 13 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p0-p10-p16-p17-p18-p19-closed-tasks-moved-2026-12-21) on 2026-12-21 for the TODO budget.
- 6 closed tasks (P19.16–P19.21) moved to [docs/todo/archive.md](docs/todo/archive.md#p19-phase-review-leftovers-closed-moved-2026-12-22) for the TODO budget.

- [x] **P19.25 — The Facts to check card shows the text it verifies; Still true confirms exactly the shown revision (root cause of P19.21, P19.23, P19.25, P19.27).** [Design](docs/product/project-memory-tasks.md#p1925-review). Kaynak: P19 faz review.
- [x] **P19.26 — Edit and approve shows the dates the owner's own save will set, not the held update's.** `panel/src/projects/memory/memory-review.tsx:247`, [scenario](docs/product/project-memory-tasks.md#p1926-review). Kaynak: P19 faz review.
- [x] **P19.28 — A failed refetch disables both review actions and shows the read error.** `panel/src/projects/memory/memory-review.tsx:574`: React Query keeps the loaded revision next to the refetch error, so Still true and Archive stay enabled and the error is hidden. Kaynak: P19 faz review.
- [x] **P19.29 — Edit and approve shows today's dates on the day the owner saves.** `panel/src/projects/memory/memory-review.tsx:165`: a queue loaded before midnight UTC keeps yesterday's dates in the form, while the save stamps the server clock. Kaynak: P19 faz review.
- [x] **P19.30 — Still true checks `base_created_at` before it validates the note's links.** `backend/mia/memory/service.py:436`: an obsolete link in a replaced note returns `memory_link` instead of `memory_conflict`. Kaynak: P19 faz review.
- [ ] **P19.31 — A failed midnight refetch leaves Edit and approve showing yesterday's dates with approval enabled.** `panel/src/api/queries.ts:263`: when the post-midnight proposals read and its retry return 503 the cached proposal stays, the read error is hidden and the next periodic read is a night away, so the owner can approve under the 22 December dates while the server stamps 23 December. Kaynak: P19 faz review.

### Kabul kriterleri
- `scn_project_memory` passes on the demo site; `mcp:parity` lists every memory tool with its panel route or a reasoned exemption.
- Smoke screenshots of the Memory tab (index, editor, conflict, history, review) in light and dark meet the ADR-0035 visual language.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P20 — Public-readiness UX blockers

- **Durum:** NOT_STARTED
- **Bağımlılık:** P15
- **Amaç:** Remove the blockers between a newcomer and a first answer that need no owner decision: a capture pipeline that calls no real API, credential and confirm links that work on a loopback install, the host port and the container name `mia`, token presets whose default can set MIA up, a Data page that fits two screens, a demo window that ends yesterday and an admin-password precondition on `complete` ([specs](docs/product/public-readiness-setup-tasks.md), [research](docs/research/public-readiness-2026-12/README.md), [decisions](docs/research/public-readiness-2026-12/decisions.md); owner-approved plan of 2026-12-21).

### Tasks
- 7 closed tasks of the 2026-12-21 chain moved to [docs/todo/archive.md](docs/todo/archive.md#p16-p17-p18-p19-p20-chain-tasks-closed-moved-2026-12-21) for the TODO budget.
- 7 closed tasks (P20.10–P20.16) moved to [docs/todo/archive.md](docs/todo/archive.md#p20-phase-review-follow-ups-closed-moved-2026-12-22) for the TODO budget.
- [x] ⛓P20.09,P21.09 **P20.17 — The installer asks compose for the port and parses no `.env` (root cause of P20.14–P20.17).** Spec: [P20](docs/product/public-readiness-setup-tasks.md#p2017). Kaynak: P20 faz review.
- [ ] ⛓P20.17 **P20.18 — An empty exported `MIA_PORT` must fall through to the free-port search.** `deploy/install.sh:50`: `MIA_PORT= sh install.sh` with 8790 taken dies with "port 8790 (MIA_PORT) is taken" because the guard `[ -z "${MIA_PORT+x}" ]` treats set-but-empty as given; use `[ -z "${MIA_PORT:-}" ]`. Kaynak: P20 faz review.

### Kabul kriterleri
- No capture or test sends a request outside the machine; the capture tripwire was red once (RUNLOG) and both capture walks pass.
- On the default loopback install an agent hands the human MIA's key page and confirm page; no human-page link is built from the public URL alone (static test).
- A non-default host port appears in every link, client line, hint and setting; `docker exec mia …` works on a compose install.
- A token made with the form's defaults can create a project and connect a source (scenario); revoking a token asks first.
- The Data page is at most two screens at 1440×900 on every tab; J-19 (a)–(d) are closed.
- A demo loaded today returns rows for the last 30 days; the window shows in the panel and in `setup_status`; `--end` pins it.
- `complete` is refused without an admin password, and the agent keeps its access.
- UX-audit blockers X-14, X-18, X-25 and majors X-15, X-16, X-26, X-38 are closed; every changed route, wizard step or CLI command has its parity row, tools row and instructions (`mcp:parity`). No business metric (U-01), no outbound call (U-05), no saved credential shown again (U-08).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
cd panel && pnpm capture
```

## P21 — Agent-first setup

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P20, P16
- **Amaç:** A local install reaches a first demo answer with one `docker run` line, one client line and one sentence: the key in a volume, a first-start banner without a secret, the token-less `agent-header` helper, demo reads for the setup principal, a setup paragraph in the instructions, a measured time to the first answer and true install docs. The owner decisions of 2026-12-21 (M31 option 1, M32 option 1, M33 option 2 with the helper and demo-only reads) release P16.01–P16.03, P16.10, P16.14, P16.15, P17.21, P17.27, P17.32 and P17.33, which stay where they are ([specs](docs/product/public-readiness-setup-tasks.md#p2101), [ADR-0058](docs/architecture/adr/0058-agent-header-helper-and-demo-reads-for-setup.md)).

### Tasks
- 7 closed tasks (P21.01–P21.05, P21.07, P21.08) moved to [docs/todo/archive.md](docs/todo/archive.md#p21-tasks-closed-before-the-root-cause-task-moved-2026-12-22) for the TODO budget.

- [x] ⛓P21.09 **P21.12 — An apostrophe in the configured key path breaks the printed backup command.** `deploy/install.sh:119`: compose accepts `/home/operator/keys/owner's.key`, the installer puts it in single quotes unescaped, so the pasted command is a shell syntax error and makes no backup. Kaynak: P21 faz review.
- [x] ⛓P21.09 **P21.13 — An exported CDPATH breaks installation into a relative MIA_DIR.** `deploy/install.sh:73`: from `/srv` with `MIA_DIR=mia` and `CDPATH=/srv`, `cd` prints `/srv/mia` and `pwd` prints it again, so MIA_DIR holds two lines and curl writes the Compose file to a path with a newline. Kaynak: P21 faz review.
- [ ] ⛓P21.13 **P21.14 — The CDPATH test must canonicalize its temp folder.** `infra/scripts/test_install_sh.py:423`: with `TMPDIR` behind a symlink the test expects the alias path while `/bin/sh` prints the physical path, so the exact stdout assertion fails; resolve the fixture path before building the expected value. Kaynak: P21 faz review.

### Kabul kriterleri
- The one-line `docker run` with two named volumes starts healthy without a hand-made key; the same line after `docker rm -f` reuses the key.
- The first start prints the banner once with client lines and never a token (M33 option 2).
- Claude Code and Codex reach MCP through `agent-header` without a copied token; an expired token answers 401 and the next helper run recovers; Codex's value type was verified against the installed CLI (or is reported NOT RUN, never PASS); the real-client check is a K4 row.
- The setup principal reads the demo only while the install holds only demo data, and is refused once real data could exist (`isolation:test`).
- The server instructions stay under 4,000 characters, their first 512 characters start setup, and `prompts/list` has `setup`.
- `scn_time_to_first_answer` passes with 3 human actions on the demo path (stubbed load); the measured seconds of the real load in `verify:smoke` are recorded; the `tools/list` size is generated into the docs. Targets are stated as measured values only.
- Install docs: pinned tag, hardened compose, throwaway demo, SSH-tunnel remote path and the trust-boundary paragraph.
- The released tasks P16.01–P16.03, P16.10, P16.14, P16.15, P17.21, P17.27, P17.32 and P17.33 are closed by their own specs with the owner's options.
- No secret passes through the LLM (U-08, S-01), no approve tool in MCP (U-02), no telemetry (U-05), every new CLI command has its parity row (R-MCP).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
infra/scripts/gate mcp:parity
infra/scripts/gate secrets:test
```

## P22 — Demo story

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P21
- **Amaç:** The demo holds one planted main story and six secondary stories as seeded parameters with known truths (version 4): coined app names, trials and offerings, store releases and GA4 events, spend model v2 with weekly pulls, a local demo repository the planner skips, demo ad accounts on in-process fake platforms with the approval loop end to end, a memory seed, the story eval and the `mia demo` starter questions. MIA computes none of the story (U-01) ([specs](docs/product/public-readiness-demo-brand-tasks.md#p2201), [ADR-0059](docs/architecture/adr/0059-demo-story-rolling-window-local-repo-and-sandbox-platforms.md), [demo story](docs/research/public-readiness-2026-12/demo-story.md)).

### Tasks
- [x] **P22.01 — Coined names for the three demo apps.** Spec: [P22](docs/product/public-readiness-demo-brand-tasks.md#p2201).
- [x] ⛓P20.06,P22.01 **P22.02 — The recipe app's trial model, offerings and the refund story; truths version 4.** Spec: [P22](docs/product/public-readiness-demo-brand-tasks.md#p2202).
- [x] ⛓P22.02,P21.04 **P22.03 — Store releases for every demo app and GA4 `events_daily` for the recipe app.** Spec: [P22](docs/product/public-readiness-demo-brand-tasks.md#p2203). Kritik yol.
- [x] ⛓P22.02 **P22.04 — Spend model v2, portfolio calibration and weekly pulls in the last month.** Spec: [P22](docs/product/public-readiness-demo-brand-tasks.md#p2204).
- [x] ⛓P22.01,P22.03 **P22.05 — The demo repository as a local copy that the planner skips.** Spec: [P22](docs/product/public-readiness-demo-brand-tasks.md#p2205). Kritik yol.
- [x] ⛓P22.03 **P22.06 — Demo ad accounts on in-process fake platforms; the approval loop end to end.** Spec: [P22](docs/product/public-readiness-demo-brand-tasks.md#p2206). Kritik yol.
- [x] ⛓P22.02,P22.03,P22.04,P22.05,P22.06 **P22.07 — Memory seed and the story eval (S0 and S1–S6).** Spec: [P22](docs/product/public-readiness-demo-brand-tasks.md#p2207).
- [x] ⛓P20.06,P22.07 **P22.08 — `mia demo` output and the starter questions in `setup_status` and the panel.** Spec: [P22](docs/product/public-readiness-demo-brand-tasks.md#p2208). Kritik yol.

### Kabul kriterleri
- Every task's red-first test was red before its code and is green; `metrics:guard`, `warehouse:rebuild`, `replacement:test`, `egress:test` (zero outbound in demo mode), `writes:guard`, `writes:recovery`, `repo:test`, `isolation:test`, `mcp:conformance`, `mcp:parity` and `docs:check` are green.
- The story eval passes S0 and S1–S6 on `--end 2026-09-30` within 60 s, asserting only on tool outputs against the truths version 4; no MIA code computes a rate, and `hist.app_builds.repo_commit` is NULL in every demo row (U-01, V-07).
- On a fresh demo with the default window, a "last 30 days" question returns rows, `sync_status` shows no red source and no repository job, and the demo repository answers `repo_log`/`repo_read` without network.
- The approval loop runs on the demo sandbox: refused while the master switch is off, applied after the human's re-authenticated approval, read back as applied; no real connection can reach a fake platform and no demo connection a real API.
- The three demo apps carry the cleared coined names, with the search evidence in the research folder; budgets hold (`build_world()` ≤ 5 s, ≤ 450 pulls, ≤ 250,000 raw rows; repository ≤ 1 s and ≤ 300 KB; `mia demo` + `mia rebuild-warehouse` ≤ 60 s) and two runs are byte-identical.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
infra/scripts/gate writes:guard
infra/scripts/gate writes:recovery
infra/scripts/gate egress:test
infra/scripts/gate repo:test
infra/scripts/gate mcp:parity
infra/scripts/gate perf:bench
```

## P23 — Brand system

- **Durum:** NOT_STARTED
- **Bağımlılık:** P22
- **Amaç:** One brand system before any later surface is drawn: the owner's nameplate (`M.I.A` in heavy condensed capitals over MOBILE INTELLIGENCE AGENT in a double-ruled rectangle) in every needed form, one ink/paper/brass token set with violet retired, real vendor source marks behind one text-tile flag with a trademark footnote and no Apple logo, a brand guidelines page and a hashed forbidden-name scan ([specs](docs/product/public-readiness-demo-brand-tasks.md#p2301), [ADR-0057](docs/architecture/adr/0057-brand-system-nameplate-and-source-marks.md)).

### Tasks
- [x] ⛓P23.02 **P23.01 — Nameplate logo files from the owner's concept (J-01, J-02, J-03, J-38 re-read for the nameplate).** Spec: [P23](docs/product/public-readiness-demo-brand-tasks.md#p2301).
- [x] **P23.02 — One token set across panel and site; violet removed.** Spec: [P23](docs/product/public-readiness-demo-brand-tasks.md#p2302).
- [x] ⛓P23.02 **P23.03 — Source marks policy, `NOTICE`, trademark footnote and the one-flag fallback (J-10).** Spec: [P23](docs/product/public-readiness-demo-brand-tasks.md#p2303).
- [x] ⛓P23.01,P23.03 **P23.04 — Brand guidelines page and the forbidden-name test.** Spec: [P23](docs/product/public-readiness-demo-brand-tasks.md#p2304).
- [ ] **P23.05 — The forbidden-name scan finds a dotted abbreviation before a file extension.** `infra/scripts/forbidden_names.py:47`: the pattern takes the extension's first letter into the match, so `X.Q.Z.md` is dropped by the boundary check and the abbreviation is never tried alone. Kaynak: P23 faz review.
- [ ] **P23.06 — Source marks that fill their box stay under the MIA mark in the panel.** `panel/src/sources/provider-mark.tsx:45`: in logos mode the TikTok Ads image fills the 40 px box (border included) and is larger than the 32 px sidebar MIA mark, against the P23.03 size rule. Kaynak: P23 faz review.
- [ ] **P23.07 — ECB and GitHub cards follow the source-marks flag on the site home page.** `site/src/content/docs/index.mdx:67`: both sources stay plain text under the grid in `logos` mode and are no text cards in `text` mode, and `site:check` builds its expected cards from the same grid, so it misses them. Kaynak: P23 faz review.

### Kabul kriterleri
- Every task's red-first test was red before its code and is green; `gates:test` (`test_brand.py`, `test_forbidden_names.py`), `site:check`, `lang:check`, `invariants:check`, `docs:check` and the panel tests, budget and rendered-contrast e2e are green.
- The nameplate files exist in every listed form, built by `brand_build.py`, outlined only, on the token set; the 16 px favicon is legible, the avatar survives a circular crop, the plate's edge holds ≥ 3:1 on white, the social card uses one type family with a legible caption at 400 px, and the stops stay visible at a 20 px high plate (J-01, J-02, J-03, J-38 re-read for the nameplate). The three brass variants and the contact sheet are ready for the owner's pick at approval point 2.
- One token set (`docs/assets/brand/tokens.json`) drives `brand.css`, the panel and the site; every listed contrast pair passes; no violet value remains outside the exempt history paths.
- Every source shows the vendor's own unmodified file in its official colours or a text tile in the same shape; App Store Connect and Apple Ads are always text tiles; one flag switches the panel, the site and the media generators to text tiles; the trademark footnote is in the README, the site footer and `NOTICE` (G-LEGAL).
- The brand page exists and is linked; the repository has no real intelligence or security service name outside the frozen blueprint, proven by the hashed scan, and the test data holds no plain name.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
infra/scripts/gate gates:test
infra/scripts/gate site:check
infra/scripts/gate lang:check
cd panel && pnpm exec playwright test e2e/brand.spec.ts e2e/contrast-rendered.spec.ts e2e/sources.spec.ts
```

## P24 — Panel console

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P23
- **Amaç:** The panel becomes a console that answers "is MIA working, what did my agent do, does anything need me": one shell with two themes and a freshness pill, Home at `/`, an Activity stream with `activity_list`, one Approvals inbox with every state, the project, Connections and Memory screens, Agents & access with expiry and last call, human pages at 390 px, a command palette and a System & security page, each with its MCP counterpart or documented exception (R-MCP) ([specs](docs/product/public-readiness-panel-readme-tasks.md#p2401), [ADR-0060](docs/architecture/adr/0060-panel-information-architecture-home-activity-system.md), [mockups](docs/research/public-readiness-2026-12/panel-mockups/README.md)).

### Tasks
- [x] ⛓P23.01,P23.02,P20.01 **P24.01 — Shell: two themes, a freshness pill, the new nav and state headers.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2401). Kritik yol.
- [ ] ⛓P24.01,P24.03,P24.04,P24.09,P24.10,P22.08,P20.06 **P24.02 — Home at `/`: needs you, freshness, agent activity, memory changes.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2402). Kritik yol.
- [x] ⛓P24.01 **P24.03 — Activity page and `activity_list` with export.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2403). Kritik yol.
- [x] ⛓P24.01,P24.12,P19.04,P17.27,P22.06 **P24.04 — One Approvals inbox: ad proposals and held memory edits, every state, the reject sheet and the trail.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2404). Kritik yol.
- [ ] ⛓P24.01,P24.02,P24.04,P20.05 **P24.05 — Project overview, Connections with run history, and Memory.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2405). Kritik yol.
- [x] ⛓P24.01,P21.03,P21.08,P20.04,P17.21 **P24.06 — Agents & access: presets, expiry, last call, revoke with confirmation, hand-over prompt.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2406). Kritik yol.
- [ ] ⛓P24.01,P24.04,P16.10,P16.15,P17.27 **P24.07 — Human pages work at 390 px with every state.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2407). Kritik yol.
- [ ] ⛓P24.02,P24.03,P24.04,P24.05,P24.06,P24.07,P24.09,P24.10,P24.11 **P24.08 — Command palette, empty states and operator microcopy without internal words.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2408).
- [x] ⛓P24.01 **P24.09 — System & security page and its MCP counterpart.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2409). Kritik yol.
- [ ] ⛓P24.01,P16.10,P17.27 **P24.10 — Open key and review requests: the panel list and `human_requests_list`.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2410). Kritik yol.
- [ ] ⛓P24.01,P16.15,P21.08 **P24.11 — `/setup` keeps only the human steps (X-31).** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2411). Kritik yol.
- [x] **P24.12 — Reject reason codes: backend, migration and the agent's read.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2412). Kritik yol.
- [ ] **P24.13 — Bilinen sorun: a single-use review note can carry the panel password.** `backend/mia/actions/approval.py:328`: a valid word-based panel password pasted into the reject note passes the credential check (it is stored only as an Argon2id digest and matches no credential shape), lands in the audit trail, and an authorised read token gets it in clear text from `actions_get`. Kaynak: P24 faz review.
- [ ] **P24.14 — Activity paging repeats an entry after a session cleanup.** `backend/mia/manage/activity.py:603`: a page ending on the newest of two same-second entries, then an older panel session is cleaned up before the next page, shifts the `enumerate` ids down by one and the last entry of page one shows again on page two. Kaynak: P24 faz review.
- [ ] **P24.15 — Activity serves some stored secrets in old reject notes.** `backend/mia/manage/activity.py:737`: the vault scan added for new rejects is not applied to notes stored before it, so a vault refresh token pasted earlier (process redactor has no pattern for it) is returned by `activity_list`. Kaynak: P24 faz review.
- [ ] **P24.16 — `activity_list` JSONL export keeps a first line over the budget.** `backend/mia/mcp/admin_tools.py:617`: `_fit` keeps the first line without checking its size, so a pull event carrying 30 project names of 200 quote characters exceeds the token budget with `limit=1`. Kaynak: P24 faz review.

### Kabul kriterleri
- Every mockup screen in `docs/research/public-readiness-2026-12/panel-mockups/` is built or its cut is recorded; no "PROPOSED" label, no second human user, no business metric on any screen (U-01 render tests PASS).
- Every new route has its MCP tool or exception row: `activity_list`, `human_requests_list`, `system_doctor` route, `tokens_list` and `actions_get` field additions, and if needed `memory_proposals_list`.
- J-11…J-22 and J-40 each closed by the named task with a capture; ux-audit blocker X-08 (P24.04) and majors X-01, X-04, X-05, X-06, X-09, X-10, X-22, X-23, X-24, X-29, X-31, X-32, X-33, X-36, X-40 closed (G-UX; X-15, X-16, X-26, X-38 closed in P20).
- Human pages pass the 390 px Playwright run; every state listed in the phase rules exists.
- G-JUDGE (panel, in P24.08): the three persona judges and the cross-family judge rescore the built panel; a score below 8 mean or any dimension below 6 reopens the named task.
- `pnpm -C panel budget` under 300 KB gzip; rendered contrast and colour-vision simulation PASS in both themes.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
infra/scripts/gate mcp:parity
infra/scripts/gate mcp:conformance
infra/scripts/gate isolation:test
infra/scripts/gate writes:guard
infra/scripts/gate secrets:test
infra/scripts/gate panel:security
infra/scripts/gate migrations:test
pnpm -C panel budget
```

## P25 — README, media, docs and discoverability

- **Durum:** NOT_STARTED
- **Bağımlılık:** P24
- **Amaç:** A README whose every sentence and number is sourced and checked: a media manifest and `media:check`, recordings REC-0…REC-6 from real MCP sessions on pinned demo data, the hero and section visuals, linked docs pages, the README swap behind the `readme:truth` gate as the last README change, a video, the site, `llms.txt`, the MCP registry file and a launch kit. Nothing is published, uploaded, submitted or posted ([specs](docs/product/public-readiness-panel-readme-tasks.md#p2501), [ADR-0061](docs/architecture/adr/0061-readme-truth-gate-and-media-pipeline.md), [README draft](docs/research/public-readiness-2026-12/readme-draft.md)).

### Tasks
- [x] ⛓P23.02,P23.04,P22.07 **P25.01 — Media manifest, `media:check` gate and recorder upgrades.** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2501).
- [x] ⛓P25.01,P22.07,P22.08,P22.06,P21.03,P17.21,P20.06 **P25.02 — Recordings REC-0…REC-6 from real MCP sessions on pinned demo data (J-37).** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2502).
- [x] ⛓P25.01,P25.02,P23.01,P23.03 **P25.03 — Hero: desktop and phone animated SVGs with a complete first frame, static siblings and the mark flag.** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2503).
- [ ] ⛓P25.01,P25.02,P24.04,P24.05 **P25.04 — Section visuals from recordings and the scripted panel walk (J-35).** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2504).
- [x] ⛓P25.02,P21.07,P22.07 **P25.05 — Linked pages: quick start, questions, memory, alternatives, security model, FAQ and the use-case page.** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2505).
- [ ] ⛓P21.06,P22.07,P23.01,P24.01,P24.02,P24.03,P24.04,P24.05,P24.06,P24.07,P24.08,P24.09,P25.02,P25.03,P25.04,P25.05,P20.07,P23.04,P25.07,P25.08 **P25.06 — README swap behind the truth gate (last README change of the round).** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2506).
- [ ] ⛓P25.02,P25.04 **P25.07 — Video (60–90 s) and a 15 s loop from real recordings and the panel.** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2507).
- [ ] ⛓P25.03,P25.05,P25.07 **P25.08 — Site landing, comparison page, `llms.txt` and the MCP registry file.** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2508).
- [ ] ⛓P25.06,P25.08 **P25.09 — Launch kit: description, topics, directory checklist and fact skeletons (nothing sent).** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2509).
- [ ] ⏸M43 ⛓P25.06 **P25.10 — Apply the owner's picks of approval point 2.** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2510).
- [ ] ⛓P25.05 **P25.11 — Quick start gives Cursor, Gemini CLI and VS Code a connection step.** `docs/quickstart.md:78` promises client configuration that `mia setup-token` does not print; add the per-client step or print it. Kaynak: P25 faz review.
- [ ] ⛓P25.03 **P25.12 — The hero shows J-06's `PR #212` finding.** `docs/assets/readme/hero.json:57` says only that trial starts fell; REC-1 has no PR #212, so re-record or add the finding to the recording. Kaynak: P25 faz review.
- [ ] ⛓P25.02 **P25.13 — REC-6's still phone frame shows the whole weekly table.** `infra/scripts/session_recording.py:340`: at 324 px with reduced motion the table is cut before Mossy Riddle's `Left`, Saffron Ladder's amount and the -$543.87 spend. Kaynak: P25 faz review.
- [ ] ⛓P25.02 **P25.14 — Demo check is bound to the container that served the session.** `infra/scripts/record_sessions.py:408`: `image_demo()` finds `mia` by name, so a second recording that replaces it between `run_turns()` and the check passes the old demo's answers; bind to the container id. Kaynak: P25 faz review.

### Kabul kriterleri
- `README.md` is swapped only after P25.06's gate is green; no `TARGET` marker; one connector count; the trust boundary present; Install right after "What can I ask?"; ~30% shorter than the draft.
- Every README and landing visual is in `docs/assets/media.json` and passes `media:check`; recordings REC-0…REC-6 are real sessions on a pinned demo.
- J-05…J-10, J-23…J-37 and J-39 each closed by the named task.
- G-JUDGE and the K4 Safari and GitHub-app rows recorded in RUNLOG.
- Nothing was published, uploaded, submitted or posted.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
infra/scripts/gate media:check
infra/scripts/gate readme:truth
infra/scripts/gate site:check
infra/scripts/gate docs:check
```

## Manual tasks — outside the system

| # | Task | Why | Blocks | Durum |
|---|---|---|---|---|
| M02 | Register `getmia.dev` (optional `usemia.dev`); choose hosting (Cloudflare Pages / GitHub Pages) and site analytics (default: cookieless Cloudflare Web Analytics or none) | Landing and docs site; register early | P12.08 | OPEN |
| M03 | Register the self-hosted runner on this Ubuntu machine with labels `self-hosted, linux, mia-ci`, as a service (location decided 2026-10-30) | Manual CI runs | P0.13 | OPEN |
| M05 | TikTok for Business developer registration and app approval (company email and site; 2–3 business days) | TikTok onboarding (SP-11) | P6.09 | CLOSED (not pursued 2026-11-04: no TikTok ads; docs-verified, [ADR-0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)) |
| M07 | Approve making the repo public. Before the switch: scan every ref GitHub holds (`git clone --mirror`, which includes `refs/pull/*`) with gitleaks and the owner's known credential values, and ask GitHub Support to purge unreachable objects (a deleted chain branch from 2026-11-04 still answers by SHA with an exact customer count; real-account recordings never reached GitHub); marks follow ADR-0057 (owner accepted vendor marks; no Apple artwork; flag `text` if a vendor objects), incl. the mark copies in `docs/research/public-readiness-2026-12/panel-mockups/` | Launch (D-15) | P12.10 | OPEN |
| M08 | Approve source logo usage for the landing page and the panel. Decided 2026-12-21: real vendor logos, unmodified, in official colours, static, in a "works with" context with a trademark footnote; the Apple logo is never used (Apple sources are a text tile in the same tile shape); one flag switches every surface to the permission-free text tiles ([ADR-0057](docs/architecture/adr/0057-brand-system-nameplate-and-source-marks.md), built in P23.03); permission requests are optional (M42) | Brand compliance; Apple, TikTok, Superwall and ECB forbid or restrict logo use without permission | P12.08, P12.10, P23.03 | DONE (2026-12-21) |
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
| M31 | Owner decision (ADR-0044, U-02 wording): may an agent send you a single-use link to approve one proposed ad change on MIA's own page? Decided 2026-12-21: option 1, a per-action review page with re-authentication (panel password or TOTP) every time, U-02 reworded; no approve tool in MCP | U-02 is an owner-level invariant | P16.01 → P17.27 | DONE (2026-12-21) |
| M32 | Owner decision (ADR-0043): when the agent's client cannot open MIA's secure page itself, may MIA give the agent a single-use link to show you as text? Decided 2026-12-21: option 1, a printed single-use link (15 minutes, panel sign-in required); you type the key on MIA's page, never in chat | A link (never the secret) passes through the LLM under U-08/S-01 | P16.02 → P16.10 | DONE (2026-12-21) |
| M33 | Owner decision (ADR-0045, S-03 wording): how does the agent start setup before the admin password exists? Decided 2026-12-21: option 2, the setup token (60 minutes, setup tools only, dead when setup completes) comes only from `mia setup-token` and is never printed to a log; plus the token-less header helper `agent-header` and "the setup principal may read demo data while the install holds only demo data" ([ADR-0058](docs/architecture/adr/0058-agent-header-helper-and-demo-reads-for-setup.md)) | Bearer secret kept out of logs; changes the first-launch step | P16.03 → P16.14, P16.15; P21.03, P21.04 | DONE (2026-12-21) |
| M34 | After the 2026-12-10 00:00Z gap scan, confirm in the pilot panel or `sync_status` that the App Store Connect `subscription_event_daily` gap fill for 2026-06-09 is done and the gap is gone. If it still fails on fixed code, capture only the answer's headers and the first 4 body bytes (no content) and reopen P15.04 with that evidence | K4: the 2026-06-09 gap closes on the redeployed pilot (2026-12-09T09:26Z, fixed code); the /faz chain cannot wait for the nightly scan | P15.04 | OPEN |
| M42 | Optional: send logo permission requests to the source vendors (the Google Partner Marketing Hub form covers six sources; others by email) | Adds written permission on top of the 2026-12-21 source-marks decision (M08); the text-tile flag of ADR-0057 covers any refusal | — | OPEN |
| M43 | Approval point 2: pick the brass variant, approve the demo app names, the panel screens, the hero and the README in the private repo | Owner taste and naming calls (P23.01, P22.01, G-VISUAL) | P25.10 | OPEN |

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
| MV-12 | P21.03 | Claude Code and Codex reach a clean install via `agent-header`, no copied token; recover after 401 | desktop | OPEN |
| MV-13 | P21.06 | Clean VM: time demo `docker run` to answer | desktop | OPEN |
| MV-14 | P25.03 | K4 (G-VISUAL): open `docs/assets/readme/hero-dark.svg`, `hero-light.svg` and the phone files in Safari on the Mac mini, and the README hero in the GitHub iOS or Android app once P25.06 swaps it in; each shows the complete frame (question, five rows, finding) at rest | desktop + phone | OPEN |

## Release blockers above phases
- A `metrics:guard`, `writes:guard`, `sandbox:test`, `isolation:test` or `secrets:test` violation on the main branch.
- An open row in the manual verification queue.
- A restore drill from backup not yet done (`scn_backup_restore_upgrade`).
- Any GitHub-hosted runner or PR/push trigger in `.github/workflows/`.

## Run Log
The log lives in [RUNLOG.md](RUNLOG.md) (append-only). Archive: `docs/run-log/`. Closed phases: `docs/todo/archive.md`.
