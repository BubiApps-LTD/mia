# Rendered contrast check for O-01 (both themes legible)

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: follow-up to the O-01 gap (token math vs drawn pixels). Inputs: [ui-stack](../ui-stack.md) §4.2, `panel/src/index.css`, `panel/src/components/ui/input.tsx` and `button.tsx`, persona screenshots `20-home-projects.png` and `41-dark-home.png`. Every number below comes from measurement files and renders that are raw material kept outside the repo.
> Paths under `raw/` name evidence files (fetched pages, logs, scripts, screenshots); they are raw material kept outside the repo. Bare file names (the persona screenshots `20-home-projects.png` and `41-dark-home.png`, `current-screens.txt`, `scale-test-results.txt`, `width-colour-matrix.txt`, `specimen-summary.txt`, `specimen-recommended-light@1x.png`) name raw material kept outside the repo too; they are missing on purpose.

## 0. Answer in five lines

1. The (188,188,188) pixels in `20-home-projects.png` are the **top edges of the two text inputs** ("Project name" and "Aliases"). They are not a different element. In each 1 px border, the token colour #8c8c8c is never drawn at full strength.
2. The cause is how the **screenshot** was made. The page was laid out in a **1440 px wide CSS viewport** and drawn at 0.889 scale into 1280×800, so each 1 CSS px border gets about 0.89 device px, smeared across two pixel rows. The input token is not wrong. Rendered at a true DPR 1 or 2, the current input border measures exactly the token value: 3.36:1 light and 3.30:1 dark.
3. The same smearing happens to real users at **fractional scales**: Windows 125 % (DPR 1.25), browser zoom 110 % or 90 %. At DPR 1.25 the current border drops to 2.38:1 light and 2.31:1 dark. The ui-stack proposed border drops to 2.32:1 light and 2.63:1 dark. Nobody had measured this, and token math cannot show it.
4. The ui-stack proposal keeps light-mode cards at 1.18/1.23:1 for the edge and 1.05:1 for the fill step. That is no better than today (1.07–1.23:1 measured in the screenshot), so on its own it does not fix the owner's "very hard to see".
5. Recommendation (§4):
   - `--input` light **#64748b**, dark **#94a3b8**, with the control fill equal to the card.
   - **2 px** borders on checkbox, radio and switch.
   - Light page background **#f1f5f9**, card border **#bcc6d3**, plus the shadow.
   - Dark hover **#2a3955**.

   With these, control boundaries render at ≥3:1 at DPR 1, 1.25, 1.5 and 2. Holding ≥3:1 at 90 % and 110 % zoom as well needs 2 px on every control. Add a rendered-pixel e2e check, because axe cannot catch any of this.

## 1. What draws the (188,188,188) pixels, and why they are lighter than the token

**Evidence:** `followup/raw/rendered-contrast/current-screens.txt`, `scale-test-results.txt`, `width-colour-matrix.txt`.

- **Which element.**
  - The colour histogram of `20-home-projects.png` has 1,645 pixels of (188,188,188). They are 822 px on row y=340, 822 px on row y=404 and one stray pixel at y=38. Rows 340 and 404 are the top borders of the "Project name" and "Aliases" `<Input>`s (`panel/src/projects/projects-list.tsx:117-140`; classes `h-9 rounded-md border border-input bg-background`, `panel/src/components/ui/input.tsx:11`).
  - Each border is split over two rows:
    - top edge: 188 then 226 → 1.90:1
    - bottom edge: 207 + 207 → 1.56:1
    - left edge: 169 + 241 → 2.35:1
  - The dark screenshot `41-dark-home.png` shows the same edges at 1.85:1 top, 1.48:1 bottom and 2.34:1 left (`current-screens.txt`).
- **Why it is lighter.**
  - The screenshot is scaled. Row y=300 has content from x=206 to x=1073, which is 868 px. The panel column is `max-w-5xl p-6` (`panel/src/routes/root.tsx:22`), so the content is 976 CSS px wide. The scale is therefore 868/976 = **0.8893**, and the implied CSS viewport is **1439 ≈ 1440 px** wide (`current-screens.txt`).
  - A 1 CSS px border becomes about 0.89 device px. It cannot fill one whole pixel, so its colour is shared between two rows.
- **Reproduction** (`scripts/gen_repro.py`, `scripts/render_scaled.mjs`, `scripts/scale_test.py` → `scale-test-results.txt`):
  - The current Input geometry and tokens were drawn in Chromium 156 at a 1440×900 CSS viewport with deviceScaleFactor 0.8889. The light top edge rendered as pairs such as 191/216 and 215/193, peaking at 1.80–2.68:1. Dark rendered at 1.71–2.61:1. Bilinear downscaling of a DPR 1 render gives the same pattern (peaks 1.82–2.55:1).
  - Both match the screenshot's 188/226 and 207/207 split. Which of the two pipelines the persona capture used is **unknown**; both give the observed pattern.
- **What it is not.**
  - Rounded corners: the 8 px radius only affects corners. Sampling mid-edge, `radius 8px` and `radius 0` render the same.
  - Sub-pixel layout at integer DPR: Chromium snaps borders. At DPR 1 and 2, inputs placed at y offsets 0, 0.25, 0.4, 0.5, 0.6 and 0.75 px all render as a solid #8c8c8c line (8c = 140) on white, with a 1-pixel line at DPR 1 and 2 pixels at DPR 2. The same holds in dark. Source: `raw/followup-1/repro-current-*@1x.png` / `@2x.png`, sampled in the session that produced `scale-test-results.txt`. The full matrix confirms it: current light 3.36:1 and current dark 3.30:1 at DSF 1, 1.5, 1.75 and 2 (`width-colour-matrix.txt`, `current-light` / `current-dark` blocks).
- **Consequence for the earlier numbers.**
  - The design judge's 1.85–1.90:1 is a true measurement of that PNG, but it measures a 0.889-scale capture, not DPR 1. Its note "DPR 1 for MIA" (`raw/design-judge/contrast-measurements.txt:1`) is wrong for these files.
  - The ux-audit's 3.36/3.30 and ui-stack's "78 pairs pass" are true only at integer and 1.5/1.75 scales.
  - Neither side covered the fractional scales real users run (§2).

## 2. The fractional-scale problem (real users, not only screenshots)

**Evidence:** `width-colour-matrix.txt`. Each cell is the worst of 8 boxes placed at 8 consecutive y positions, so every device-pixel phase is hit, and of 4 sides per box. Fractional deviceScaleFactor emulates OS scaling and zoom; real browser zoom was **not** measured.

| Border (1 px unless noted) | DSF 1 | DSF 2 | 1.5 / 1.75 | **1.25** | **1.1** | **0.9** |
|---|---|---|---|---|---|---|
| current light #8c8c8c on white | 3.36 | 3.36 | 3.36 | **2.38** | **1.73** | **1.71** |
| current dark #636363 on #0a0a0a | 3.30 | 3.30 | 3.30 | **2.31** | **1.64** | **1.64** |
| ui-stack light #7d8aa0 (card #fff / fill #f8fafc) | 3.49 / 3.34 | same | same | **2.43 / 2.32** | (fine-light: 1.76) | (fine-light: 1.74) |
| ui-stack dark #6b7a93 (card / fill) | 3.73 / 4.31 | same | same | **2.52 / 2.90** | (fine-dark: 1.91) | (fine-dark: 1.87) |
| light #64748b, fill = card | 4.76 | 4.76 | 4.76 | 3.00 | 1.98 | 1.96 |
| dark #8391a8, fill = card | 5.09 | 5.09 | 5.09 | 3.47 | 2.30 | 2.23 |
| any tested colour at **1.5 px** | = 1 px row in every cell | | | | | |
| any tested colour at **2 px** | token value at every DSF | | | | | |

Findings:
- **1.5 px does nothing.** Chromium rounds it down to 1 device px at DSF 1.25, so every 1.5 px row equals the 1 px row.
- **2 px holds the token value at every scale tested.** One exception: two 0.8889 cells come in a little lower, light #475569 at 5.84 against a token of 7.58 and dark #94a3b8 at 5.33 against 6.33. Both still pass.
- At DSF 1.1 and 0.9, **no 1 px colour reaches 3:1**. The darkest tested, light #556479 (token 6.03), still renders at 2.17 at 1.1 and 2.14 at 0.9 (`fine-light` block).
- Flat fills (cards, pills, the selected nav item, the primary button) render at exactly the token ratio at every DSF (`specimen-summary.txt`). **Token math is valid for fills and only fails for thin strokes.**

## 3. Rendered specimen: ui-stack proposed tokens, light and dark

**Files:**
- `raw/followup-1/specimen-proposed-{light,dark}.html`: inline CSS only, no URL, no script, `system-ui` stack.
- PNGs `@1x`, `@2x`, plus `@1.1x`, `@1.25x`, `@1.5x`, `@0.9x` and `@0.8889x`.
- Generator: `scripts/gen_specimen.py` + `scripts/tokensets.py`, with ui-stack §4.2 hex values verbatim.
- Renderer: `scripts/render.mjs`. It uses the existing Playwright 1.64.1 cache, `chromium_headless_shell-1248`, Chromium 156.0.8078.4, no download (`environment.txt`).
- Sampler: `scripts/sample.py` → `specimen-samples.txt`, condensed into `specimen-summary.txt`.

The specimen contains a page background, a sidebar with a selected item, a card, a popover with a hovered row, an input, a native select, a checkbox (shadcn-style box plus native), outline and primary buttons, five status pills, a 40 px provider tile inside a tile card, an info callout, a muted block, and a second card at a +0.5 px offset with the same controls.

Proposed tokens as rendered. Values are worst of 4 sides; for bordered items, min(edge vs outside, edge vs inside).

| Item | Token math | DSF 1 | DSF 2 | DSF 1.25 | DSF 1.1 |
|---|---|---|---|---|---|
| light input / select / checkbox / outline button | 3.49 / 3.34 | 3.34 | 3.34 | **2.32** | **1.72–2.19** |
| dark same | 3.73 / 4.31 | 3.73 | 3.73 | **2.63** | **1.91–2.47** |
| light card edge (vs page / vs card) | 1.18 / 1.23 | 1.18 | 1.18 | 1.18 | 1.15 |
| light card fill vs page | 1.05 | 1.05 | 1.05 | 1.05 | 1.05 |
| light tile card / 40 px tile edge | 1.23 | 1.23 | 1.23 | 1.17 | 1.11–1.16 |
| dark card edge | 1.71 / 1.48 | 1.48 | 1.48 | 1.48 | 1.26 |
| dark popover hovered row vs popover | 1.02 | 1.02 | 1.02 | 1.02 | 1.02 |
| light / dark selected nav fill vs sidebar | 1.25 / 1.28 | same at every DSF | | | |
| status pill fill vs card, light / dark | 1.07–1.15 / 1.03–1.06 | same at every DSF | | | |
| callout left/top edge (info), light | 5.83 / 5.09 | 5.09 | 5.09 | 3.15 | 3.23 |

Compared with the current screenshots:
- **Light cards:** the screenshot shows 1.07–1.23:1 (`current-screens.txt`). The proposal renders 1.18–1.23:1 for the edge and 1.05:1 for the fill. That is the same band, so the owner's "very hard to see" is **not** fixed in light mode.
- **Dark cards:** they improve from 1.07–1.21:1 to 1.48:1.
- **Controls:** at DPR 1 the proposal improves on the current tokens (3.34 vs 3.36 light, about equal; 3.73 vs 3.30 dark). At DPR 1.25 both fail.
- **Dark hover:** the popover's hovered row is invisible (1.02:1), because `accent = muted` (#1e293b) sits on popover #1b2740.

## 4. Recommendation (token and border-width changes)

Rendered as `raw/followup-1/specimen-recommended-{light,dark}.html` and PNGs, with the same scales and sampler (`specimen-summary.txt`, `specimen-recommended-*` rows).

| Change | Light | Dark | Rendered result (DSF 1 / 2 / 1.5 / 1.25 / 1.1 / 0.9) |
|---|---|---|---|
| `--input` (control boundary) | #7d8aa0 → **#64748b** (the brand "muted" neutral listed in ui-stack §4.1, `ui-stack.md:101`) | #6b7a93 → **#94a3b8** (brand neutral, same list) | input: light 4.76 / 4.76 / 4.76 / **3.00** / 1.98 / 1.98; dark 6.33 / 6.33 / 6.33 / **4.16** / 2.63 / 2.63 |
| Control fill = surface it sits on (Input `bg-transparent` or `bg-card`, not `bg-background`) | fill #fff on card | fill = card #162036 | removes the weaker inside-edge pair. Light edge-vs-fill rises from 3.34 to 4.76 at DSF 1 |
| **2 px** border on checkbox, radio, switch track | `border-2` | `border-2` | checkbox: light 4.76 at every DSF (3.96–3.97 at 0.9/0.889 in the +0.5 px card); dark 6.33 (5.39–5.41) |
| Page background | #f8fafc → **#f1f5f9** | unchanged | card fill vs page 1.05 → 1.10 |
| `--border` (cards, tiles, popover) | #e2e8f0 → **#bcc6d3** | #2f3d55 → **#3a4964** | card edge: light 1.18/1.23 → **1.58/1.73**; dark 1.48 → **1.79**; 40 px tile: light 1.23 → 1.73, dark 1.48 → 1.79 |
| Light card shadow | `shadow-xs` | (none, as ui-stack D6) | not measured as a ratio; visible in `specimen-recommended-light@1x.png` |
| Hover / `accent` split from `muted` in dark | muted #e9eef4 (popover hover 1.10 → 1.17) | hover **#2a3955** | popover hovered row: dark 1.02 → **1.29** |

Notes and open choices:
- **Meeting 3:1 at 90 % and 110 % zoom as well** means 2 px on inputs, selects and outline buttons too. With 1 px, inputs at DSF 1.1 render at 1.98 light and 2.63 dark, and the native select drops to 1.47 light (`specimen-summary.txt`). The matrix shows 2 px holding the token value at every tested scale. The cost is a heavier look; whether to accept it is a design call. A narrower variant would apply 2 px only below 1.5 dppx with a `resolution` media query, but that is **untested**: it is unknown whether browser zoom changes `resolution` the same way emulated DSF does.
- Light #64748b at DSF 1.25 lands at exactly **3.00**. If the team wants margin, #5b6a80 renders 3.31 at 1.25 (token 5.50; `width-colour-matrix.txt`, `fine-light`).
- The selected nav item (fill 1.25/1.28:1) and the status pills (fill 1.03–1.17:1) still rely on text colour, weight and dot. That is acceptable for 1.4.11 because the state is carried by text and icon, not by the fill. If the selected state should read at a glance, add a primary-coloured indicator bar; it was not rendered here.
- The dark specimen's native checkbox renders light because the specimen does not set `color-scheme: dark`. The panel does (`panel/src/index.css:26`), so this is a specimen artefact, not a finding.
- The 1.5–1.8:1 card-edge target is a judgement call to clear the 1.26:1 the owner rejected. No WCAG minimum applies to decorative borders.

## 5. How tests can catch rendered failures

Today's gates cannot see this:
- `theme.test.tsx` checks token pairs only (`PAIRS`, `panel/src/theme/theme.test.tsx:36-47`).
- axe-core 4.14.0 has 105 rules, and its only contrast rules are `color-contrast` and `color-contrast-enhanced`, which cover text only (`followup/raw/rendered-contrast/axe-rules.txt`). Non-text contrast (1.4.11) is not checked anywhere.

Proposals:

1. **`theme.test.tsx` (cheap, unit):**
   - Add `input` vs `card`, `popover` and `muted` pairs.
   - Raise the token floor for 1 px control boundaries from 3 to **4.5**. This is empirical: a 4.76 token rendered at 3.00 at DSF 1.25, and 3.49 rendered at 2.43 (`width-colour-matrix.txt`).
   - Add a decorative floor of `border` vs `background` and `card` ≥ 1.5 in light. This would have flagged ui-stack's 1.18.
   - Add `hover` vs `popover` ≥ 1.2. This would have flagged the dark 1.02.
2. **New e2e spec, `contrast-rendered.spec.ts`:**
   - Run in both themes at deviceScaleFactor **1, 1.25 and 2**, on the shell and on each wizard step.
   - For every `input, select, textarea, [role=checkbox], [role=switch], [data-variant=outline]`, take `page.screenshot({clip})` of the box plus 4 px.
   - Decode it in the page (`createImageBitmap` + `OffscreenCanvas`, so no new dependency; `pngjs` is not installed).
   - Find the strongest pixel in a ±1.5 CSS px band across each edge and assert it is ≥ 3:1 against both the pixel 4 px outside and the pixel 5 px inside. This is the method of `scripts/sample.py`.
   - Run it in the `wizard` project (full Chromium, `panel/playwright.config.ts:30-42`).
3. **Persona and judge captures** should use a 1280 CSS viewport at DPR 1 or 2, never a 1440 viewport scaled into 1280. If scaling is unavoidable, record the scale in `metrics.txt` so pixel measurements are not read as DPR 1.

## 6. Limits

- Fractional DSF is emulated with Playwright `deviceScaleFactor`. Real Windows 125 % scaling and real browser zoom were not measured, so their equivalence is assumed, not shown.
- Only Chromium 156 (headless shell) was tested. Firefox and Safari edge rendering is **unknown**.
- The specimen uses the `system-ui` font, so the text metrics differ from the panel's. The boundaries are positioned explicitly, so the measurements do not depend on the font.
- The exact pipeline behind the persona screenshots (fractional DSF or a downscale) is unknown. Both reproduce the pattern (§1).
- No panel code, tokens or git state were changed.

## Files
- Measurement outputs (current screens, scale tests, width × colour matrix, specimen samples and summary, axe rules, environment), the scripts that produce them, and the specimen pages with their renders at DSF 1, 2, 1.1, 1.25, 1.5, 0.9 and 0.889 are raw material kept outside the repo.

