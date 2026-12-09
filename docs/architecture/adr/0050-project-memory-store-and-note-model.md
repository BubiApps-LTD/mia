# ADR-0050: Project memory lives in state.sqlite as Markdown notes with append-only revisions

> Last updated: 2026-12-09 — P18 plan · Status: Proposed · Tasks: [P18.03, P18.04, P19.06, P19.07](../../product/project-memory-tasks.md) · Research: [project-memory-2026-12](../../research/project-memory-2026-12/README.md)

## Context
The owner wants each project to keep what agents learn in conversations (what the app is, ads, revenue, decisions, a runlog) so the next conversation starts with that context. MIA runs as one container with one data folder (U-06); `state.sqlite` already holds the project model, tokens, proposals and their append-only audit tables, and is part of every backup. Agent memory products differ in where notes live: plain files (Claude Code auto memory, Anthropic memory tool, Basic Memory, Obsidian), a database with blocks (Letta), or a vector or graph store (Mem0, Zep/Graphiti). MIA computes no embeddings and runs no extra service.

## Decision
- **Storage:** tables in `state.sqlite`: `memory_notes` (current state per `project_id` × `slug`), `memory_proposals` (writes held for review, ADR-0052) and `memory_revisions` (one full snapshot per write, append-only by trigger, deletable only inside a project deletion). An SQLite FTS5 external-content table indexes title, summary and body of current notes for `memory_search`. No vector index.
- **Format:** the body is Markdown; links are `[[slug]]` wikilinks; per-note fields are columns that export as YAML frontmatter, so the export ([P19.06](../../product/project-memory-tasks.md#p1906)) opens as an Obsidian vault.
- **Note model:** eight hub kinds (`overview`, `product`, `ads`, `revenue`, `data-notes`, `decisions`, `glossary`, `conventions`) once per project, any number of atomic `topic` notes, the system-kept `runlog` with archived monthly pages; `index` and `rules` are generated or packaged pages, never stored. Notes carry `summary`, `verified_at`, `review_by`, optional `as_of` and `supersedes`.
- **History:** every write (agent, panel, import, system) is a revision with its author, client, reason and sources; revert writes a new revision; the newest 50 revisions per note and every revision of the last 365 days are kept (ADR-0054). Deleting an archived note (owner-approved) removes its revisions. Memory is user content, not raw source data: U-04 does not apply, but nothing is overwritten without a revision.

## Alternatives
- **Markdown files in the data folder (`data/memory/<project>/*.md`):** directly Obsidian-compatible, but needs a file lock or second writer discipline, a watcher for outside edits, its own history (git in the container) and per-file permission checks for isolation; the export gives the same portability.
- **DuckDB warehouse tables:** only the writer process writes `mia.duckdb` (T-01) and generations are rebuilt from the lake (U-04); notes are neither source data nor rebuildable.
- **Vector store with semantic recall (Mem0-like):** needs an embedding model (a call outside the allowlist or a model in the image), makes recall non-deterministic and hard to audit; at ≤ 40 notes per project an index plus FTS is enough.
- **Free-form notes without kinds:** Obsidian-style freedom grows without shape; fixed hubs give agents a predictable place to look and write.

## Consequences
- Backup, restore and project deletion cover memory with the existing `state.sqlite` paths (P18.14 adds memory to `delete_project`).
- Obsidian users edit through export and import, not live sync; live two-way sync is out of scope.
- A new Alembic revision; the next free number is taken when P18.03 is built (other phases may add revisions first).

## Enforcement
`backend/tests/unit/test_memory_store.py` (append-only triggers, revert, conflicts), `migrations:test`, `isolation:test` memory cases, `backend/tests/unit/test_memory_export.py` (vault round trip).
