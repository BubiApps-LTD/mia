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
| P16 | IN_PROGRESS | MCP parity infrastructure and agent-first setup | phase review: no open task (P16.35 done: mcp_token_create checks a replaced link's expiry with its clock read under the write lock; P16.34 done: a requestState poll reports the step finished on a printed replacement; P16.33 done: a replacement checks expiry with the clock read after the write lock; P16.32 done: a finished reveal is never reported for a fresh new_link link made in the same second; P16.31 done: no replacement link once its step was used; P16.29 done: a completed older link is reported over a newer unused one, a token reveal ends its replacement links; P16.30 dropped: revision 0040 never left this branch; P16.28 done: unused links from before revision 0040 count as elicited; P16.27 done: the setup token reads the guides; P16.26 done; P16.01–P16.03 decided; P16.10 printed link; P16.14 `mia setup-token`; P16.15 admin setup page) ([notes](docs/todo/status-notes.md#p16)) |
| P17 | DONE | MCP tools for every panel screen | — (phase review: no findings; P17.45 reveal page no-read table access done; P17.44 reveal page table access done; P17.33 strict `mcp:parity` done) ([notes](docs/todo/status-notes.md#p17)) |
| P18 | DONE | Project memory: store, budgets and agent access | — (phase review: no open findings; P18.19–P18.25 done; P18.07 figure check built, ADR-0053) ([notes](docs/todo/status-notes.md#p18)) |
| P19 | DONE | Project memory: panel, curation and portability | — (phase review r1: no open findings; P19.16–P19.26 done, P19.27 covered by P19.25; P19.28–P19.32 done) ([notes](docs/todo/status-notes.md#p19)) |
| P20 | DONE | Public-readiness UX blockers | — (phase review r0: no findings; P20.18 done: an exported empty `MIA_PORT` counts as no port given; P20.17 done: the installer takes the port from `docker compose config` and parses no `.env`; P20.01–P20.16 done) |
| P21 | DONE | Agent-first setup | — (phase review r0: no findings, K2 PASS; P21.06 done with the smoke measurement; P21.09–P21.14 done) ([notes](docs/todo/status-notes.md#p21)) |
| P22 | DONE | Demo story | — (P22.01–P22.08 done; phase review r0–r2 fixed; the r2 K2 red `test_callers_use_the_name_constants` fixed in 654ee9f5) ([notes](docs/todo/status-notes.md#p22)) |
| P23 | IN_PROGRESS | Brand system | review follow-up open: P23.09 (one-letter uppercase extensions .C, .H, .R, .S in the name scan); done so far (P23.01–P23.08 done: the nameplate files, one token set, vendor files or text tiles behind one flag, the brand page, the hashed forbidden-name scan and filling marks under the MIA mark, ECB and GitHub tiles in the site grid, the name scan matching file-name stems) |
| P24 | BLOCKED | Panel console | P24.08 (⏸M43: both judge rounds below the mean of 8; the owner decides the judge gate) and review follow-ups P24.71–P24.76, P24.77 (known issue) open; fix tasks P24.22–P24.70 done ([notes](docs/todo/status-notes.md#p24)) |
| P25 | IN_PROGRESS | README, media, docs and discoverability | review follow-ups open: P25.20 and P25.21 (README phone and dark reduced-motion sources); done so far (P25.19 done: the hero's close and the loop caption say that revenue counts only events with an exchange rate; P25.18 done: `record REC-3` runs conversation one again unless the running container served it; P25.17 done: a still frame whose answer opens with a table without data rows falls back to the cut text frame; P25.16 done: the Connect tab offers VS Code with its `code --add-mcp` line; P25.15 done: the loop caption names its own question, Saffron Ladder, instead of «the same question»; P25.14 done: the recorder's demo check is bound to the container that served the session; P25.13 done: REC-6's still phone frame shows the whole weekly table; P25.12 done: REC-1 re-recorded down to the pull request, the hero's finding names PR #212; P25.11 done: `mia setup-token` prints the Cursor, Gemini CLI and VS Code lines); P25.06 done: `readme:truth` and the README swapped, its judges and K4 row move to M43; P25.09 done: the launch kit `docs/product/launch-kit.md`, nothing sent; P25.10 (⏸M43) is next (P25.08 done: the landing hero and loop from `site/public/media/`, the comparison page, `llms.txt` and `server.json`; P25.04 done: the section figures and panel stills in `docs/assets/readme/`; P25.01 done: `docs/assets/media.json`, `media:check`, named recordings; P25.02 done: REC-0…REC-6 in `docs/assets/recordings/`; P25.03 done: the hero in `docs/assets/readme/`, MV-14 open; P25.05 done: the linked pages and `docs/assets/readme-claims.json`) |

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
- 19 closed tasks of P16, P19, P23, P24 and P25 moved to [docs/todo/archive.md](docs/todo/archive.md#closed-tasks-of-p16-p19-p23-p24-p25-moved-2026-12-23) for the TODO budget.
- 12 closed leftover tasks of P16–P21 moved to [docs/todo/archive.md](docs/todo/archive.md#p16p21-leftover-tasks-closed-moved-2026-12-22) for the TODO budget.
- 6 closed tasks of the 2026-12-21 chain moved to [docs/todo/archive.md](docs/todo/archive.md#p16-p17-p18-p19-p20-chain-tasks-closed-moved-2026-12-21) for the TODO budget.
- 19 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p0-p10-p16-p17-p18-p19-closed-tasks-moved-2026-12-21) on 2026-12-21 for the TODO budget.
- [x] ⛓P16.10 **P16.35 — `mcp_token_create` replaces a link that expired while the call waited for the write lock.** `backend/mia/mcp/admin_tools.py:1313`: the call passes `now=at` to `replace`, and `_now(now)` returns the given time unchanged, so a call started at 10:14:59 whose lock frees at 10:15:01 still returns a fresh usable link for the expired one. Kaynak: P16 faz review.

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

- **Durum:** DONE
- **Bağımlılık:** P18
- **Amaç:** The owner reads, edits, confirms, reviews, reverts, exports and imports each project's memory in a finished panel tab, and an agent provably recalls in a new conversation what it learned in an earlier one ([specs](docs/product/project-memory-tasks.md)).

### Tasks
- 2 closed tasks of the 2026-12-21 chain moved to [docs/todo/archive.md](docs/todo/archive.md#p16-p17-p18-p19-p20-chain-tasks-closed-moved-2026-12-21) for the TODO budget.
- 13 closed tasks moved to [docs/todo/archive.md](docs/todo/archive.md#p0-p10-p16-p17-p18-p19-closed-tasks-moved-2026-12-21) on 2026-12-21 for the TODO budget.
- 6 closed tasks (P19.16–P19.21) moved to [docs/todo/archive.md](docs/todo/archive.md#p19-phase-review-leftovers-closed-moved-2026-12-22) for the TODO budget.

- [x] **P19.32 — Approve my version stays enabled while the post-midnight queue read retries.** `panel/src/projects/memory/memory-review.tsx:99`: TanStack Query keeps the cached data and a success state during the retry after a 503, so the error stays hidden and the owner can approve under yesterday's dates while the server stamps today's. Kaynak: P19 faz review.

### Kabul kriterleri
- `scn_project_memory` passes on the demo site; `mcp:parity` lists every memory tool with its panel route or a reasoned exemption.
- Smoke screenshots of the Memory tab (index, editor, conflict, history, review) in light and dark meet the ADR-0035 visual language.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P20 — Public-readiness UX blockers

- **Durum:** DONE · 2 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p20)

## P21 — Agent-first setup

- **Durum:** DONE · 3 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p21)

## P22 — Demo story

- **Durum:** DONE · 8 iş · ayrıntı: [docs/todo/archive.md](docs/todo/archive.md#p22)

## P23 — Brand system

- **Durum:** NOT_STARTED
- **Bağımlılık:** P22
- **Amaç:** One brand system before any later surface is drawn: the owner's nameplate (`M.I.A` in heavy condensed capitals over MOBILE INTELLIGENCE AGENT in a double-ruled rectangle) in every needed form, one ink/paper/brass token set with violet retired, real vendor source marks behind one text-tile flag with a trademark footnote and no Apple logo, a brand guidelines page and a hashed forbidden-name scan ([specs](docs/product/public-readiness-demo-brand-tasks.md#p2301), [ADR-0057](docs/architecture/adr/0057-brand-system-nameplate-and-source-marks.md)).

### Tasks
- [x] **P23.08 — The forbidden-name scan matches a file name's stem, so no extension changes what it finds (root cause of P23.05 and P23.08).** `infra/scripts/forbidden_names.py:49`: the pattern runs over the whole file name, so the letter after the last dot joins the match (`.md` was special-cased in P23.05; `X.Q.Z.c` and `X.Q.Z.h` still pass). Split every path component into stem and extensions first and match dotted abbreviations on the stem and on the full name; test a table of stems against `.md`, `.c`, `.h`, `.tar.gz`, no extension and a dotfile, each red before the change where it passes today. Kaynak: P23 faz review.
- [ ] ⛓P23.08 **P23.09 — A one-letter uppercase extension (.C, .H, .R, .S) no longer hides a dotted forbidden acronym in a file name.** `infra/scripts/forbidden_names.py:172`: `_stems()` keeps a lone uppercase letter after the last dot as part of the name, so `X.Q.Z.C` gives no hit while `X.Q.Z.c` does; decide which uppercase one-letter suffixes count as extensions (or accept the over-match and change the `X.Q.Z.A` test) and add the red-first table rows. Kaynak: P23 faz review.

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
- 50 closed tasks of P16, P19, P23, P24 and P25 moved to [docs/todo/archive.md](docs/todo/archive.md#closed-tasks-of-p16-p19-p23-p24-p25-moved-2026-12-24) for the TODO budget.
- [ ] ⏸M43 ⛓P24.48,P24.49,P24.50,P24.51,P24.52,P24.53,P24.54,P24.55,P24.56,P24.57,P24.58,P24.59,P24.60,P24.61,P24.62,P24.63,P24.64,P24.65,P24.66,P24.67,P24.68,P24.69,P24.70,P24.44,P24.46,P24.47 **P24.08 — Command palette, empty states and operator microcopy without internal words.** Spec: [P24](docs/product/public-readiness-panel-readme-tasks.md#p2408). Built and every fix task P24.22–P24.70 checked; both G-JUDGE (panel) rounds stay below the mean of 8 (7.00–7.33 in round 2), so it stays open until the owner decides the judge gate at approval point 2 (M43).
- [x] **P24.44 — A panel password pasted into a reject note is refused for sessions from before the upgrade.** `backend/mia/panel_api/security.py:130`: with no stored password length the check validates only the whole note and single words, so a multi-word password in an old session's reject note is saved and `actions_get` serves it; check every word window. Kaynak: P24 faz review.
- [x] **P24.46 — The Approvals summary counts manual changes of proposals past the first page.** `panel/src/actions/actions-page.tsx:200`: with 51 open proposals each needing a manual change, the kind counters say `50+` but the top summary shows exactly 50; say `50+` or load the rest. Kaynak: P24 faz review.
- [x] **P24.47 — Back up now follows the job it started, not the latest backup job.** `panel/src/settings/backups-section.tsx:152`: the panel polls the newest job, so a retry by an MCP client replaces the watched job and the panel's own failure is never shown; match on the job id from the POST answer. Kaynak: P24 faz review.
- [x] **P24.48 — A read hit by a one-off network abort is retried; every failed read shows one error block with its time, Retry and a logs link.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2448). Kaynak: panel hakem turu 2.
- [x] ⛓P24.48 **P24.49 — A sent change says per field what is live now; 'Partially applied' only when a field reads back as applied; a guardrail refusal reads as blocked.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2449). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.49 **P24.50 — While ad account changes are off no Approve button is live, and the engine leaves the change waiting instead of failing it.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2450). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.50 **P24.51 — Re-authentication follows one rule and reads one way everywhere; with two-factor on, every confirm asks for the password and the code.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2451). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.49,P24.50,P24.51 **P24.52 — Approvals uses one verb pair (Reject, Approve), one label pair (Before, After) and titles that name the concrete action.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2452). Kaynak: panel hakem turu 2.
- [x] ⛓P24.52 **P24.53 — The approval trail and the evidence read in words: each table by its catalog title, the evidence as label, query and result.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2453). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.52 **P24.54 — Every proposal, dialog, review page and outcome of a demo ad connection says "Demo sandbox: nothing is sent to <platform>".** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2454). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.54 **P24.55 — Outbound calls, the ECB tile and the demo Meta and TikTok rows show their real state with its reason.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2455). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.48 **P24.56 — A connection with an open sync error says so in its header, and its failed run stays in Recent runs and in `connection_get`.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2456). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.56 **P24.57 — The data feed table never pairs "Not scheduled" with a schedule and states a feed's cap once.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2457). Kaynak: panel hakem turu 2.
- [x] ⛓P24.56 **P24.58 — A source card that needs sign-in has a Sign in button; that state has one name and one colour in the card, the pill and on Home.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2458). Kaynak: panel hakem turu 2.
- [x] **P24.59 — Setup step 8 is "Agent access", and the local agent's access is always listed.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2459). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.59 **P24.60 — New tokens default to 90 days, a never-expiring token says so, and Home's Needs you names unassigned items, failing sources and expiring tokens.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2460). Kaynak: panel hakem turu 2.
- [x] ⛓P24.59,P24.60 **P24.61 — System & security opens with what needs a check, lists access tokens and says only what MIA knows about backups, the key copy and ports.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2461). Kaynak: panel hakem turu 2.
- [x] ⛓P24.61,P24.55 **P24.62 — Every wildcard host in Outbound calls carries its reason; `settings_get` returns the same reasons.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2462). Kaynak: panel hakem turu 2. Kritik yol.
- [x] **P24.63 — Every token, command and config snippet sits in one copy box that wraps without clipping and never breaks inside a word or key.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2463). Kaynak: panel hakem turu 2.
- [x] ⛓P24.63,P24.59 **P24.64 — On a phone the setup step opens with a one-row step indicator; the focused heading shows no box; link actions are underlined.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2464). Kaynak: panel hakem turu 2.
- [x] ⛓P24.52 **P24.65 — Every single-use link page opens with one nameplate and "Back to the panel"; the reject sheet fills a phone screen; one Cancel style.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2465). Kaynak: panel hakem turu 2.
- [x] ⛓P24.65 **P24.66 — Activity shows a repeated quote once, the palette finds project tabs and settings pages, and source cards say "to set up".** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2466). Kaynak: panel hakem turu 2.
- [x] ⛓P24.52 **P24.67 — Every status chip is a wash with a border, and in the dark theme solid brass fills only the primary action.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2467). Kaynak: panel hakem turu 2.
- [x] **P24.68 — The Data explorer's table tree reads "All" first, breaks names only at underscores and keeps each sync time on one line.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2468). Kaynak: panel hakem turu 2.
- [x] **P24.69 — A held memory edit shows a coloured diff and names its source in words; the Memory footer and reader line agree with the list.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2469). Kaynak: panel hakem turu 2. Kritik yol.
- [x] **P24.70 — A tab clicked with the mouse shows only its underline; the Guardrails ceiling note sits on its own line.** Spec: [polish](docs/product/public-readiness-panel-polish-tasks.md#p2470). Kaynak: panel hakem turu 2.
- [ ] **P24.71 — A panel password pasted into a reject note of a pre-upgrade session is still refused when the note carries a trailing comma.** `backend/mia/panel_api/security.py:158`: with no stored length and a multi-word password ending in `!`, a note like `<password>,` is checked as the comma text or as text without `!` and `,`, never as the password, so the reject is saved and `actions_get` serves it; add the end-trimmed variants that keep the `!`. Kaynak: P24 faz review.
- [ ] **P24.72 — The proposal page and the approve answer say 'Not confirmed' and 'Blocked' like the approval box.** `panel/src/actions/proposal-page.tsx:443`: with `outcome_kind` not_confirmed (budget already at the sent amount) the status chip and answer read the raw status 'Partially applied', and a guardrail block reads 'Apply failed'; use `outcome_kind` there. Kaynak: P24 faz review.
- [ ] **P24.73 — A reject note typed by a person that starts with `guardrail: ` is not classified as a guardrail decision.** `backend/mia/actions/proposals.py:219`: the classifier reads the text prefix without checking the event status or actor, so `actions_get` and `actions_list` return status=rejected with outcome_kind=guardrail for a manual reject the engine never stopped; classify only an engine-written event. Kaynak: P24 faz review.
- [ ] **P24.74 — A live check that read a field and found it unchanged shows 'Not read' for that field.** `panel/src/actions/inbox-detail.tsx:439`: the budget amount is unchanged and the campaign status changed, the server reads both but records only the changed one in the staleness event, so the panel prints 'Not read' for the budget; record the read fields or show unchanged. Kaynak: P24 faz review.
- [ ] **P24.75 — A review link form sent from a second tab after the change was applied in the first does not say 'Nothing was sent'.** `panel/src/review/review-page.tsx:160`: the 404 is read as 'expired' from the clock, although the first tab already sent the change to the ad account; tell a used link from an expired one. Kaynak: P24 faz review.
- [ ] **P24.76 — P24.08 has no panel K1 acceptance receipt.** `RUNLOG.md:32`: the recorded `infra/scripts/gate verify:task panel` passes `panel` as a backend pytest target and ends `file or directory not found: panel`; record a K1 run of the panel checks (lint, typecheck, test, budget) at the phase end. Kaynak: P24 faz review.
- [ ] **P24.77 — Bilinen sorun: the demo generator budget test no longer guards the 5 s completion limit.** `backend/tests/unit/test_demo_generator.py:539`: one run finished in 7.99 s with about 3.5 s of CPU and the test now compares CPU time (about 3.5 s) with the budget, so it passes; the generator is unchanged, so the 5 s wall-clock limit on a developer machine is untested; restore a wall-clock bound or move the limit to CPU time in the spec. Kaynak: P24 faz review.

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
- [x] ⛓P21.06,P22.07,P23.01,P24.01,P24.02,P24.03,P24.04,P24.05,P24.06,P24.07,P24.08,P24.09,P25.02,P25.03,P25.04,P25.05,P20.07,P23.04,P25.07,P25.08 **P25.06 — README swap behind the truth gate (last README change of the round).** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2506).
- [x] ⛓P25.06,P25.08 **P25.09 — Launch kit: description, topics, directory checklist and fact skeletons (nothing sent).** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2509).
- [ ] ⏸M43 ⛓P25.06 **P25.10 — Apply the owner's picks of approval point 2.** Spec: [P25](docs/product/public-readiness-panel-readme-tasks.md#p2510).
- [x] ⛓P25.11 **P25.16 — Bilinen sorun: the Connect tab never shows the VS Code `code --add-mcp` line.** `backend/mia/mcp/tokens.py:937`: the API returns `vscode` in `snippets`, but the Agents page Connect tab does not render it and the client picker has no VS Code, so the line the quick start promises cannot be copied after setup (scenario: finish setup in VS Code, setup token expires, create a permanent token on Agents). Kaynak: P25 faz review.
- [x] ⛓P25.02 **P25.17 — A recording whose answer is a table without data rows still renders its reduced-motion figure.** `infra/scripts/session_recording.py:242`: `_still_table()` passes an empty body to `_grid()` and `max()` raises `ValueError`; fall back to the truncated text frame. Kaynak: P25 faz review.
- [x] ⛓P25.02 **P25.18 — `record REC-3` works again after `instance`.** `infra/scripts/record_sessions.py:546`: a leftover `REC-3a.jsonl` makes the new container skip turn one, so the note proposal turn two approves does not exist; `instance` must clear or ignore the stale part file. Kaynak: P25 faz review.
- [x] ⛓P25.03 **P25.19 — The hero and the loop say that Google Play revenue covers only events with an exchange rate.** `docs/assets/readme/hero.json:25`: REC-1's query leaves out events without a rate and the recording says so, but the hero shows only the pull date; add that limit to the hero and the 15 s video caption. Kaynak: P25 faz review.
- [ ] ⛓P25.06,P25.13 **P25.20 — The README points REC-6, REC-4 and the hero's reduced-motion sources at the phone variants on a phone.** `README.md:37` (REC-6), `README.md:139` (REC-4), `README.md:14-15` (hero): no `(max-width: 600px)` source, so a 324 px reader gets 838 px or 1280 px art scaled to about 5 px text; add the `REC-{4,6}-phone-*` and `hero-phone-*-static` sources and make `media:check` test the variant the README markup selects (media-plan rule 14). Kaynak: P25 faz review.
- [ ] ⛓P25.06 **P25.21 — Dark readers with reduced motion get the dark still of REC-6 and REC-4.** `README.md:38` and `README.md:140`: add a `(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)` source before the light still, as the hero does at `README.md:14`. Kaynak: P25 faz review.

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
| M16 | Launch posts and MCP directory listings, including the official MCP registry from `server.json` (P25.08): each row of the directory checklist, the About box and social preview, and each post written by the owner from the fact skeletons of [`docs/product/launch-kit.md`](docs/product/launch-kit.md) (P25.09) ([launch sequence](docs/product/launch.md#launch-sequence-undated)) | Public announcement | after P12 | OPEN |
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
| M43 | Approval point 2: pick the brass variant, approve the demo app names, the panel screens, the hero and the README in the private repo; decide the panel judge gate of P24.08 (two rounds below a mean of 8: accept the built panel or name the tasks to reopen) | Owner taste and naming calls (P23.01, P22.01, G-VISUAL, G-JUDGE) | P24.08, P25.10 | OPEN |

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
