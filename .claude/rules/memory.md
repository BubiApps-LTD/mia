---
paths:
  - "backend/mia/memory/**"
---
# Project memory — critical path

- Extra K1 gate: `migrations:test` + `isolation:test` + `memory:budget`.
- Append-only revisions: every write (agent, owner, import, system) is one `memory_revisions` snapshot in the same `BEGIN IMMEDIATE` transaction as the note row and the `memory_fts` index; revert writes a new revision. Triggers refuse UPDATE and DELETE except inside a project deletion (`project_deletions`) or an owner-approved note deletion (`memory_note_deletions`). Never drop or weaken them.
- Optimistic concurrency: every write names its `base_revision`; a different current revision is `memory_conflict`, never a silent overwrite.
- Isolation (U-09): every read and write names one project; no portfolio memory; the full-text query joins on `project_id`.
- Limits are refused at write time by `MemoryService` (`mia/memory/service.py`, ADR-0054), inside the write's transaction (the store's `guard`); no write path bypasses it (MCP, panel, import, system). Limit changes are a constant change in `mia/memory/budget.py` plus the generated docs table.
- Screening (S-01, S-08): no vault value, credential or instruction-like text is stored; every text a write persists (note, revision, index, month page, proposal with its `rotated` list) was screened in that write or the one that first stored it, and a runlog entry is screened on its own, also when the byte cap rotates it out in the same write (P19.16); notes are untrusted text, served escaped with provenance (U-03, ADR-0051).
- U-01: memory holds text people and agents wrote; MIA computes nothing into it. Figures follow ADR-0053.
- Search input is data: split into words and quoted, never passed as FTS5 syntax.
- Details: [project memory tasks](../../docs/product/project-memory-tasks.md), [storage](../../docs/data/storage.md), ADR-0050…0054.
