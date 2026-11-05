# Code conventions

> Last updated: 2026-11-05 — P13.01 · Source: blueprint §18.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- Everything is in English (U-07). Docstrings only when needed; no comments that repeat the code.
- Connectors use only the `connectors/base` interfaces. `httpx.AsyncClient()` is never opened directly (T-07).
- Money is `Decimal`/`DECIMAL`, time is `datetime` (tz-aware). `float` is forbidden for money.
- Warehouse SQL: uses CTEs, one model per file, `-- grain:` and `-- keys:` comments in the header (read by `catalog:check`).
- Panel: shadcn components; theme tokens; no raw color or spacing values (colours: the token test in `panel/src/theme/theme.test.tsx` enforces it; form control borders are 2 px `border-input` from `panel/src/theme/controls.ts`; `border` is for decorative edges).

## Repository conventions (setup, 2026-10-30)

- Commits: English, one descriptive title `<type>(<scope>): <summary> (P<n>.<nn>)` (types: feat, fix, refactor, chore, docs, perf, test); no AI attribution lines.
- Every source file starts with `SPDX-License-Identifier: AGPL-3.0-only` in its first 5 lines, as a comment in the file's syntax (`#`, `//`, `/* */`, `<!-- -->`; after a shebang or doctype). Enforced by `spdx:check`; the scripts vendored from the blueprint-system skill are exempt.
- Every gate and workflow command runs through `infra/scripts/gate <command>` ([commands](commands.md)).
- A living doc starts with `> Last updated: YYYY-MM-DD — <task ID>`; one topic per file; a fact lives in one place and other files link to it.
- Fixtures contain no real credentials or personal data; record them only with `mia dev record` (mandatory redaction).
