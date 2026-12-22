# Frozen blueprint

> Last updated: 2026-12-23 — P23.04 (pins refreshed after the service-initials redaction); 2026-10-30 — P0.01

`mia-blueprint-v1.md` is the product owner's approved blueprint (content v1.1), frozen on 2026-10-30 as the input of the blueprint-system setup. It is the English translation of the Turkish draft in [drafts/](drafts/README.md); the translation changes no content. Only the header's status line and the evaluation-record path were updated to describe the frozen state.

**Why frozen:** the blueprint is the reference that every living doc, ADR and TODO task traces back to ([blueprint map](../reference/blueprint-map.md)). The living docs evolve; this file does not. **A deviation is an ADR**, never an edit here. Source precedence puts this file last (see [AGENTS.md](../../AGENTS.md#source-precedence)).

**Translation check (2026-10-30):** 1,935 lines in both files; identical line-by-line structure (headings, table rows and columns, list items, code blocks); identical sets of IDs, 85 `§` references and 89 URLs; no Turkish text left.

## Integrity pins
`blueprint:check` fails if either file changes.

**Redaction (2026-12-23, P23.04):** by the owner's instruction of 2026-12-21 (no reference to a real intelligence service anywhere in the repository; it outranks the frozen-file rule), two table rows in each file were rewritten so that no service initials remain: the name row of the summary and decision D-01 with its rejected working name. Nothing else changed; the pins below are the redacted files. The deviation is recorded in [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md). Git history keeps the old text (manual row M07).

| File | SHA-256 |
|---|---|
| `docs/blueprint/mia-blueprint-v1.md` | `7f0c6eb5ea339cf4646c7031f2cd7058d399cede3711a06073f5c5282ca1dafb` |
| `docs/blueprint/drafts/mia-blueprint-v1.1.tr.md` | `ad03a86e260fd7c7a5181362a592b7180f7cad1d668bab42dc257c3eeec31de2` |
