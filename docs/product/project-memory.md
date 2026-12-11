# Project memory

> Last updated: 2026-12-12 — P18.04 · Plan: [P18–P19 task specs](project-memory-tasks.md) · ADR: [0050](../architecture/adr/0050-project-memory-store-and-note-model.md)

Each project keeps curated Markdown notes that agents and the owner write and read: what the app is for, ads, revenue, decisions and a runlog. MIA computes nothing into them (U-01); they are untrusted text, served escaped with provenance (U-03, S-08). Storage and revisions: [storage](../data/storage.md) and ADR-0050.

## Note kinds

Code: `backend/mia/memory/kinds.py`. Every write runs `check_note` before it reaches the store.

| Kind | Slug | What belongs there |
|---|---|---|
| `overview` | `overview` | What the app is for, audience, business model, positioning: only what MIA's tools cannot show (apps, IDs and connected sources come from `project_overview`) |
| `product` | `product` | Features, releases, paywall and onboarding flow, repo pointers |
| `ads` | `ads` | Networks, campaign structure and naming, what was tried and why |
| `revenue` | `revenue` | Monetisation model, products and prices by name, which source is the revenue truth |
| `data-notes` | `data-notes` | This project's data quirks: missing sources, known gaps, event meanings, tracking changes |
| `decisions` | `decisions` | Dated owner decisions, newest first, each with a one-line reason; superseded, never deleted |
| `glossary` | `glossary` | Project terms, campaign codes, event names |
| `conventions` | `conventions` | The owner's rules for agents on this project (e.g. reporting currency) |
| `topic` | kebab-case, e.g. `competitors`, `aso-keywords` | Any other subject, one subject per note |
| `runlog` | `runlog`; archived months `runlog-YYYY-MM` | Kept by the system: one line per conversation that learned or changed something |

- The first eight are **hubs**: at most one per project, and the slug equals the kind. A second hub is refused (`memory_kind`), also when the first one is archived: restore it instead.
- A topic slug matches `[a-z0-9]+(-[a-z0-9]+)*`, is at most 40 bytes, and is not reserved: no kind name, no generated page (`index`, `rules`) and nothing starting with `runlog-`.
- A note's kind never changes on edit.
- `index` (generated on read) and `rules` (packaged) are pages, never stored notes.

## Links

- `[[slug]]` and `[[slug#heading]]` (and Obsidian's `[[slug|alias]]`) are parsed on write and stored as the note's `links`; the heading part is not checked, headings change.
- A link to a missing or archived slug is refused (`memory_link`) with the nearest slugs of the same project as hints. A note may link to itself and to `index` or `rules`.
- Backlinks are computed on read from the active notes (`backlinks`), never stored.
- Text inside code spans and fenced code is literal: it is not parsed for links or HTML.

## Markdown rules

- No raw HTML (tags, comments, processing instructions): refused with `memory_markdown`. Comparison text such as `CPI < 2` is not HTML.
- Markdown links, images, reference definitions and autolinks go only to `http://` or `https://`; link notes with `[[slug]]`.

## Templates

Each kind has an English template made of headings only; a new note starts from it. Notes themselves may be written in any language.

| Kind | Headings |
|---|---|
| `overview` | Overview · What the app is for · Audience · Business model · Positioning |
| `product` | Product · Features · Releases · Paywall and onboarding · Repo pointers |
| `ads` | Ads · Networks · Campaign structure and naming · What was tried and why |
| `revenue` | Revenue · Monetisation model · Products and prices · Revenue source of truth |
| `data-notes` | Data notes · Missing sources · Known gaps · Event meanings · Tracking changes |
| `decisions` | Decisions · YYYY-MM-DD: decision |
| `glossary` | Glossary · Terms · Campaign codes · Event names |
| `conventions` | Conventions · Rules for agents on this project |
| `topic` | Topic · Facts · Sources |
| `runlog` | Runlog |

`backend/tests/unit/test_memory_kinds.py` checks that every kind and template heading appears on this page.
