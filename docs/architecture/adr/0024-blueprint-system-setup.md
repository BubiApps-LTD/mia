# ADR-0024: blueprint-system v3 setup — layered verification, phase workflow, root budget

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Setup decision (not a blueprint D-row)

## Context
MIA is built by one product owner and AI agents. The blueprint (§19, §24) assumes the blueprint-system v3 project skeleton: a small root contract, living docs, ADRs, a machine-readable TODO, gates and phase workflows. Three facts shaped the setup:

1. Root files (`AGENTS.md`, `CLAUDE.md`) load into every session and every workflow agent. Long root files cost tokens on every call and lower instruction following.
2. The owner's workflow tooling (`/isler`, `/faz`, `chain_plan.py`, `next_task.py`) parses fixed markers in `TODO.md` that are Turkish (`Durum`, `Bağımlılık`, `Amaç`, "Kabul kriterleri", "Doğrulama", "Kritik yol."), and the `/faz` workflow writes Turkish notes into `TODO.md` and `RUNLOG.md`. <!-- lang-check: allow -->
3. U-07 requires every text in the repo to be English. The blueprint was drafted in Turkish.

## Decision
- **Frozen source:** the approved Turkish draft v1.1 was translated to English and frozen as `docs/blueprint/mia-blueprint-v1.md`. The Turkish drafts and reviews stay in `docs/blueprint/drafts/` as provenance. Both are pinned by SHA-256 in `docs/blueprint/README.md`.
- **Layered verification:** K1 per task, K2 (`verify:batch` + `verify:smoke`) once per phase and as the merge gate, K3 self-hosted CI on manual dispatch only, K4 human checks in the manual verification queue ([verification](../../development/verification.md)).
- **Execution:** phase workflows `/isler` (chain plan) and `/faz zincir` / `/faz <phases>` ([workflow](../../development/workflow.md)). No autonomous loop, no `BOOT.md`/`LOOP.md`.
- **Root budget:** `AGENTS.md` ≤ 120 lines and ≤ 10 KB, `CLAUDE.md` ≤ 20 lines, `TODO.md` ≤ 60 KB, `RUNLOG.md` ≤ 40 KB, path rules ≤ 60 lines.
- **Tracking files keep the tooling markers (owner decision 2026-10-30):** `TODO.md` content is English, but the markers the tooling parses stay as they are. `lang:check` exempts `TODO.md`, `RUNLOG.md`, `docs/todo/`, `docs/run-log/`, the provenance drafts, and the scripts vendored verbatim from the blueprint-system skill (`next_task.py`, `doc_budget.py`, `ci_guard.py` and their tests). Any other line that must quote a marker carries `lang-check: allow`.
- **One entry point:** `infra/scripts/gate <command>`; the command list is checked against [commands](../../development/commands.md).
- **Manual IDs:** blueprint M-01…M-13 are written M01…M13 in `TODO.md` because the tooling parses `M\d+`.

## Alternatives
- English markers in `TODO.md` plus English aliases in the shared skill tooling — rejected by the owner for now (shared tooling stays untouched).
- Keeping the Turkish blueprint as the frozen source — rejected: violates U-07 for the canonical document.
- An autonomous loop (`LOOP.md`) — rejected: unbounded scope, repeated full verification, no review stage.

## Consequences
- The workflow tooling works unchanged; English-only is enforced everywhere except the listed tracking and vendored files.
- Upgrading the vendored scripts is a verbatim re-copy from the skill; local changes to them are not allowed.
- If the shared tooling later accepts English markers, a follow-up ADR can drop the exemption for `TODO.md`.

## Enforcement
`docs:check` (links, blueprint map, ADR index, commands, doc stamps, `doc_budget.py`, `next --check-budget`), `blueprint:check` (SHA-256 pins), `invariants:check` (`lang:check` with the exempt list, `ci:guard`, CI triggers), `gates:test` (regression tests of every gate).
