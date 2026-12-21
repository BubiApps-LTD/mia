# ADR-0036: Logo C "Precise monogram"

> Last updated: 2026-12-21 — public-readiness plan (superseded); 2026-11-05 — P13 registration · Status: Superseded by [ADR-0057](0057-brand-system-nameplate-and-source-marks.md) (owner decision 2026-12-21) · Replaces the P12.06 placeholder mark and lockups in `docs/assets/brand/` (implementation: P13.03); research in [logo](../../research/panel-ux-2026-11/logo.md) and [judging](../../research/panel-ux-2026-11/judging.md)

## Context
P12.06 shipped a placeholder "M" mark and lockups in `docs/assets/brand/`, copied byte for byte into the site (`site:check`, `BRAND_COPIES`); the panel shows no brand at all. The owner asked for a real project logo as SVG (O-10). Three directions went through two rounds: A "Convergence" (three streams into one node), B "Talk to your data" (a data cylinder that is also a speech bubble) and C "Precise monogram" (a monoline lowercase m with a violet dot on an ink tile). After round 2 no candidate passed the judging gate (mean ≥ 8, lowest ≥ 6): the Claude logo judge ranked B first, the cross-family judge (Codex) ranked A first, and the persona chose C; two of the three evaluators rejected A for an unfortunate organic reading. By the two-round rule the candidates went to the owner with their scores.

## Decision
- The owner chose **C "Precise monogram"**: a monoline lowercase m (6-unit stroke, paper `#f8fafc`) with an accent-300 `#b4abff` dot, on an ink `#0f172a` tile with 14-unit corner radius (64-unit square); the wordmark is a lowercase "mia" drawn with strokes and circles (no `<text>`, no font), with the i-dot in accent-500 on light and accent-300 on dark grounds. The exact source of the four round-2 files (`c-mark.svg`, `c-mark-dark.svg`, `c-logo.svg`, `c-logo-dark.svg`) is recorded in [logo](../../research/panel-ux-2026-11/logo.md#source-of-the-chosen-files).
- **Dark grounds:** round 2 drew a dark-ground variant (raised tile `#1e293b` with a 3-unit accent-500 keyline, 3.96:1 on ink). P13.03 unifies the two into **one tile treatment that reads on light and dark grounds**, so the favicon, the sidebar header and the site use one mark.
- **Where it goes (P13.03):** `docs/assets/brand/mia-mark.svg`, `mia-logo.svg` and `mia-logo-dark.svg`; the site copies listed in `BRAND_COPIES`; the panel favicon and the sidebar header. Every file follows the existing brand rules (viewBox, `role="img"` with `<title>`, SPDX comment, no `<text>`, no external reference, brand.css colours only).
- The brand colours and the accent `#6d5efc` do not change.
- The trademark search for the name and the mark stays with **M09** before going public.

## Alternatives
- **B "Talk to your data":** the most legible meaning, but read as a generic database-and-chat icon and suggests a built-in chat, which MIA does not have ([ADR-0007](0007-chat-only-through-mcp.md)).
- **A "Convergence":** the best "many sources into one store" story (cross-family judge's first), but two evaluators read it as an organic shape; a reputational risk at an open-source launch.
- **Keep the placeholder "M":** no meaning, no distinctiveness, and it already sits next to a crowded set of violet marks.

## Consequences
- C's weak point is meaning (scored 4–5): the mark needs the wordmark or context to say what MIA does; the tagline carries that.
- C can read as a person and may resemble an avatar slot in a top bar; the sidebar header keeps them apart.
- P13.03 changes the canonical brand files and their site copies in one task; `test_brand.py` and `site:check` prove them.

## Revisit when
- M09 finds a conflicting mark.
- The unified tile cannot reach 3:1 against both light and dark grounds at 16 px.

## Enforcement
`infra/scripts/test_brand.py` (brand file rules and copies) and `site:check` (byte-identical site copies) in P13.03's K1; M09 in the manual table before P12.10.
