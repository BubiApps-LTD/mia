# ADR-0053: Figures in project memory carry a date and a source

> Last updated: 2026-12-21 — P18.07 (check built) · 2026-12-21 — P18.02 (owner decision M41 recorded) · 2026-12-09 — P18 plan · Status: Accepted (M41 option 1, owner decision 2026-12-21, [P18.02](../../product/project-memory-tasks.md#p1802)) · Relates to U-01 ([ADR-0002](0002-mia-does-not-compute.md))

## Context
U-01: MIA computes no business metric. A memory note is text written by a person or an agent, so storing it is not a MIA computation. But a figure in memory ("ROAS is 1.4") is served at the start of every later conversation, goes stale silently and can be mistaken for current data; the research found staleness and contradiction the main failure of long-lived agent memory (Zep/Graphiti keep validity intervals for this reason).

## Decision
Owner answer (M41, 2026-12-21): option 1 of [P18.02](../../product/project-memory-tasks.md#p1802), the recommended default — dated and sourced only. A body line that holds a number next to a metric word (a list kept in `mia/memory/figures.py`) or a currency amount must name its date (`as of YYYY-MM-DD`) and source (`sql:<query_id>`, `owner said`, `<source> UI`, `repo:`); otherwise the write is refused with the line quoted. Owner targets and plans are figures with the owner as source. The rules page and instructions say: memory explains, SQL answers. [P18.07](../../product/project-memory-tasks.md#p1807) builds the check.

## Alternatives
- **Only owner-stated figures:** loses the dated history of why something was decided.
- **No check:** the bloat and staleness the owner asked to prevent.
- **Forbid every number:** blocks versions, dates, IDs and targets that are plain context.

## Consequences
- The detector is a heuristic; false refusals name the line so the writer can add the tag or rephrase.
- MIA still computes nothing: it checks that a figure is dated and sourced, never its value.

## Enforcement
`backend/tests/unit/test_memory_figures.py` (P18.07): `mia.memory.figures.check_figures` runs in the `MemoryService` pipeline after screening and refuses with `memory_figure`, quoting the line.
