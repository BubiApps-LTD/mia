# ADR-0054: Machine-enforced memory budgets and runlog rotation (`memory:budget`)

> Last updated: 2026-12-09 — P18 plan · Status: Proposed · Tasks: [P18.05, P18.08–P18.10](../../product/project-memory-tasks.md)

## Context
The owner's condition for project memory: it must never bloat until it floods the context, and the limits must be physical, not advice. Long context lowers model accuracy (Chroma, "Context Rot", 2025), and every always-loaded byte is paid in every conversation. Hand-kept budgets do not hold: MIA's own repo learned this (`doc_budget.py`), and the owner's brain index sits at 7,915 of its 8,000 characters after five weeks. Tools that cap do so silently (Claude Code drops `MEMORY.md` past 200 lines or 25 KB, Codex stops reading `AGENTS.md` at 32 KiB), which loses facts without telling anyone.

## Decision
- One limits table in `mia/memory/budget.py`, in UTF-8 bytes (tokens reported as one per three bytes, the `mcp:budget` convention): slug 40 B, title 80 B, summary one line 20–100 B; overview 2,000 B; runlog 6,000 B and 20 entries of ≤ 300 B; any other note 4,000 B; body line 500 B; 30 active notes (runlog included) and 80,000 active body bytes per project; index ≤ 5,600 B and brief ≤ 8,500 B, both bounded by construction (the sum of the maxima); archived bytes 1,000,000 B per project; read answers 12,000 B per call, paged; 60 agent writes per token, project and hour; revisions: the newest 50 per note and every revision of the last 365 days.
- `MemoryService` is the one write pipeline for every author (agent, panel, import, system); it refuses any write that would break a limit with an actionable message: the limit, the would-be size and what to shorten, split, merge or archive, by name. Nothing is ever cut silently.
- The runlog rotates in the same transaction: the oldest entries move to archived `runlog-YYYY-MM` pages; past the archive cap the oldest month is dropped as a system revision, and when none is left archiving is refused until an archived note is deleted.
- Staleness: `review_by` = `verified_at` + 90 days (facts) or + 180 days (`decisions`, `glossary`, `conventions`); stale notes are flagged, never deleted. A create whose title and summary words overlap an active note's by exact Jaccard ≥ 0.6 is refused with that note's slug unless `distinct_from` names it with a reason.

## Alternatives
- **Token counting with a model tokenizer:** depends on the client's model and, for a provider API, is an outbound call (U-05) and an estimate; bytes are deterministic and testable.
- **Summarize automatically when full:** MIA would have to call a model (U-05) or rewrite text itself; the agent or owner merges instead, guided by the refusal.
- **Soft warnings only, or accept and truncate:** advice is not a limit, and truncation loses facts silently; the owner asked for a physical limit.

## Consequences
- Agents meet refusals and must merge or archive; the refusal text is part of the product and is tested.
- Limit changes are an ADR update and a constant change; the docs table is generated from the constants.

## Enforcement
`memory:budget` gate (`backend/tests/gates/test_memory_budget.py`), `backend/tests/unit/test_memory_runlog.py`, `backend/tests/unit/test_memory_staleness.py`, `backend/tests/unit/test_memory_index.py`.
