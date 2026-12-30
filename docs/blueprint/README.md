# Frozen blueprint

> Last updated: 2026-12-30 — P12.10 (install domain, pins refreshed); 2026-12-23 — P23.04 (pins refreshed after the service-initials redaction); 2026-10-30 — P0.01

`mia-blueprint-v1.md` is the product owner's approved blueprint (content v1.1), frozen on 2026-10-30 as the input of the blueprint-system setup. It is the English translation of the Turkish draft in [drafts/](drafts/README.md); the translation changes no content. Only the header's status line and the evaluation-record path were updated to describe the frozen state.

**Why frozen:** the blueprint is the reference that every living doc, ADR and TODO task traces back to ([blueprint map](../reference/blueprint-map.md)). The living docs evolve; this file does not. **A deviation is an ADR**, never an edit here. Source precedence puts this file last (see [AGENTS.md](../../AGENTS.md#source-precedence)).

**Translation check (2026-10-30):** 1,935 lines in both files; identical line-by-line structure (headings, table rows and columns, list items, code blocks); identical sets of IDs, 85 `§` references and 89 URLs; no Turkish text left.

## Integrity pins
`blueprint:check` fails if either file changes.

**Redaction (2026-12-23, P23.04):** by the owner's instruction of 2026-12-21 (no reference to a real intelligence service anywhere in the repository; it outranks the frozen-file rule), two table rows in each file were rewritten so that no service initials remain: the name row of the summary and decision D-01 with its rejected working name. Nothing else changed; the pins below are the redacted files. The deviation is recorded in [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md). The history of the public repository was rewritten on 2026-12-30 without the old text.

**Domain (2026-12-30):** `getmia.dev` was registered by someone else on 2026-12-27 and serves an unrelated `install.sh`, so the install command in both files names `getmia.download` (owner instruction). Nothing else changed; the pins below include it.

| File | SHA-256 |
|---|---|
| `docs/blueprint/mia-blueprint-v1.md` | `37d2e14b191db02196636a6c576c0a2bad00a21e6f61248b02a38ef135891e41` |
| `docs/blueprint/drafts/mia-blueprint-v1.1.tr.md` | `23403ceab57200c30a0ee7d1c79954cbf48aa37f4b7156d01b6bf80330e65daa` |
