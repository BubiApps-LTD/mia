# Phase workflow — `/isler` and `/faz zincir`

> Last updated: 2026-12-12 — one fix round for non-critical findings; 2026-12-10 — P16.18 (parity row in the task steps); 2026-10-30 — P0.01 · Decision: [ADR-0024](../architecture/adr/0024-blueprint-system-setup.md)

MIA is built through owner-started phase workflows, not an autonomous loop. The orchestration (models, accounts, cross-model review, notifications) lives in the owner's global `/isler` and `/faz` commands; this repo only provides the plan (`TODO.md`), the slice tool (`next`) and the gates.

## Entry points

| Command | What it does | Changes nothing in |
|---|---|---|
| `/isler` | Shows the whole chain an agent can do, wave by wave (from `infra/scripts/gate next --list --json`), the manual tasks ranked by how many tasks they unblock, and any running chain | Files, git |
| `/faz zincir` | Runs every agent-doable phase in dependency order in one checkout; per-phase test + review + bounded fixes; one PR at the end | — |
| `/faz P3 P4` · `/faz P3.04` | Same flow for the given phases (missing agent-doable prerequisites are added) · only that task | — |
| `infra/scripts/gate next` | The next ready task with its phase's acceptance and verification blocks | — |

## One phase

1. **Implementation — a fresh agent per task, in order.** One writer per checkout. The agent gets the task slice (task + phase acceptance/verification), the docs/ADR it points to and short summaries of earlier tasks — never the whole `TODO.md`/`RUNLOG.md`. Per task: test first → K1 (`gate verify:task`; on a critical path also the area gate) → docs per [doc-protocol](doc-protocol.md) (a panel route, wizard step, CLI command or MCP tool change also updates its [panel-parity](../mcp/panel-parity.md) row, `docs/mcp/tools.md` and the guide; `mcp:parity` checks it) → checkbox `[x]` + one RUNLOG row → local commit.
2. **Per-task check:** a short review of that task's diff against its acceptance criterion and the invariants. Violations are fixed right away.
3. **Phase end, once:** K2 (`gate verify:batch` + `gate verify:smoke`), then a fresh-context review of the phase diff against the phase acceptance criteria and the invariants ("is a criterion or invariant violated?", not "what could be nicer").
4. **Fix loop:** only in-scope blocker/major findings and a red K2 keep it going. Round limit (owner decision 2026-12-12): a critical finding (red K2, `blocker`, or one the reviewer classes `hard`: security, data loss, irreversible migration, broken existing behavior) gets at most 2 rounds; when only non-critical findings are open they get 1 round, and those still open become "Known issue" TODO tasks without the decision layer (while a critical finding is open, every open finding follows the critical rule). Minor, pre-existing and new-scope findings become TODO tasks. Critical findings still open after the round limit go to the decision layer: closed → continue; soft → a "known issue" task + listed in the PR; hard (security, data loss, irreversible migration, red K2, broken existing behavior) → the phase is parked on `park/<chain>-<phase>` and reverted, dependent phases are skipped, independent ones continue.
5. **Product decisions** that the blueprint, ADRs and docs do not answer are asked with a code (e.g. `KR7`) and block only that task and its `⛓` dependents. Technical choices (libraries, internal structure) are not product decisions.

The chain never waits for CI. Manual tasks (`⏸M..`) and K4 checks are never done by the agent.

<a id="todo-format"></a>
## TODO format

`TODO.md` is machine-read. Keep these markers exactly; they are parsed by the workflow tooling and are exempt from `lang:check` (ADR-0024):

| Marker | Meaning |
|---|---|
| `## P<n> — <Theme>` | Phase block |
| `- **Durum:**` / `- **Bağımlılık:**` / `- **Amaç:**` | Phase status / dependencies / goal (dependency on `P<x>` is soft ordering; on `P<x>.<yy>` it is strict) <!-- lang-check: allow --> |
| `### Kabul kriterleri` / `### Doğrulama` | Phase acceptance criteria / verification commands, handed to every task agent <!-- lang-check: allow --> |
| `- [ ] **P<n>.<nn> — <Title>.** <text>` | Task; `[x]` done, `[~]` skipped with a reason |
| `⏸M04` / `⏸M04,M06` | Waits for an open manual task |
| `⛓P1.05` | Strict dependency on another task |
| `Kritik yol.` in the task text | Touches a critical path: area gate in K1, marked ⚠ in `/isler` <!-- lang-check: allow --> |
| `\| M04 \| … \| OPEN \|` | Manual task row; last cell is the status (`OPEN` → `DONE` releases the waiting tasks) |

A task is atomic: one session, one acceptance proof. New tasks continue the phase's numbering. Closed phases move to `docs/todo/archive.md` with `python3 infra/scripts/doc_budget.py --archive-phases`.

## State and git
- Chain state lives in `.faz/` (outside git); the canonical state is `TODO.md` + `RUNLOG.md` + git.
- One branch and one PR per chain; merge with a merge commit after local K2 is green.
- Long-running servers for `verify:smoke` start and stop inside the script; the shared machine runs one browser/emulator session per project at a time.
