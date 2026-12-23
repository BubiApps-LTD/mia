# Project memory

> Last updated: 2026-12-23 — P25.05 · Source: [project memory spec](product/project-memory.md), `backend/mia/memory/budget.py`, [ADR-0050](architecture/adr/0050-project-memory-store-and-note-model.md)

Each project has a memory that your agent writes and reads: Markdown notes on what the app is for, its products and releases, ad and revenue notes, data quirks, a glossary, your conventions and dated decisions with the reason behind each. A project is one product: its iOS and Android apps, their sources and their repositories. Notes link with `[[wikilinks]]`, and a run log keeps one line per conversation: what was asked and what was found.

## The brief

The next conversation starts with a short brief of the memory (the overview, the note index and the newest run log lines), so your agent picks up where you stopped. The brief is at most 8,500 bytes. [REC-3](assets/recordings/REC-3-dark.svg) shows a second conversation starting from a decision the first one saved.

## What goes in

- **Findings, not figures.** Notes hold causes, decisions and context; current numbers come from the data. A note that does quote a figure must carry its date and source, or the write is refused.
- **Every write is checked** for size, keys, personal data and instructions hidden in text. A write over a limit is refused with the reason, never cut.
- **No transcripts.** MIA keeps what a conversation found, not the conversation. You can turn memory off for a project; nothing is deleted.
- **You decide on held writes.** Edits of notes you confirmed, and decisions, wait for you in the panel's Approvals.

## Revisions

Every edit is a revision you can compare and revert. The retention rule keeps every revision of the last 365 days and the newest 50 of each note; only a revision outside both may be dropped. No job applies that rule yet, so today MIA keeps every revision. Separately, when the archived run log pages of a project pass 1,000,000 bytes, the oldest archived month is emptied first (its revisions stay).

## Obsidian

Export a project's memory as an Obsidian vault, or import a vault, a `CLAUDE.md` or loose Markdown notes. A vault MIA exported imports back with no changes.

## Why not just `CLAUDE.md`?

It lives in one repository, for one client, and is cut off when it grows too long. MIA's notes sit next to the data they describe, every client you connect reads the same notes, and a write over the limit is refused instead of truncated. If you only need memory, a memory tool is enough ([alternatives](alternatives.md#agent-memory-tools)).
