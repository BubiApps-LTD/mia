# MIA logo: three directions (O-10), round 1

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: brand tokens `docs/assets/brand/brand.css`; brand record `docs/product/launch.md`; brand test `infra/scripts/test_brand.py`; reference marks from Simple Icons 16.36.0 and fivetran.com (fetched 2026-11-05). Round-1 SVGs, contact sheets and crops are raw material kept outside the repo. Outcome: [ADR-0036](../../architecture/adr/0036-logo-precise-monogram.md); round 2 below.
> Paths under `raw/` name evidence files (fetched pages, logs, scripts, screenshots); they are raw material kept outside the repo. Bare file names (`crop-a.png`, `crop-b.png`, `crop-c.png`, `compare.png`, `compare2.png`, `fav16-zoom8.png`, the persona screenshot `20-home-projects.png`) name renders and screenshots that are raw material kept outside the repo too; they are missing on purpose.

## Summary

- Three different directions, all hand-written SVG, using brand.css colors only: **A Convergence** (three source lines merge into one node), **B Talk to your data** (a data cylinder that is also a speech bubble), **C Precise monogram** (a monoline lowercase m with a violet i-dot, on an ink tile).
- Each direction has a square mark, a light lockup and a dark lockup. The wordmark "mia" is drawn with strokes and circles: no `<text>`, no font, nothing loaded. All 9 files pass the same checks as `test_brand.py` (viewBox, `role="img"` + `<title>`, no `<text>`, no `href=`/`url(`/`<script`, every hex is a brand.css token, dark lockup uses paper). I ran these checks with a one-off script on the candidate files. I did not run `test_brand.py` itself, because it only reads `docs/assets/brand/`.
- **Recommendation: A (Convergence).** It tells the product story in one shape ("many sources, one place"). It is the most legible of the three at 16 px and is the least like the reference marks I checked. Its closest neighbour is n8n's node-graph mark (details below). Before a public launch, the mark should go through the existing manual trademark task M-09 (`docs/product/launch.md:34`).
- Accent: **no change proposed**. #6d5efc stays. There is one caveat that drives direction C (see "Color").

## Files

| Direction | Mark | Light lockup | Dark lockup |
|---|---|---|---|
| A Convergence | `dir-a-mark.svg` | `dir-a-logo.svg` | `dir-a-logo-dark.svg` |
| B Talk to your data | `dir-b-mark.svg` | `dir-b-logo.svg` | `dir-b-logo-dark.svg` |
| C Precise monogram | `dir-c-mark.svg` | `dir-c-logo.svg` | `dir-c-logo-dark.svg` |

- Contact sheet (every mark at 16/32/64/180 px on paper and ink, both lockups at 64 and 28 px, a panel header mock and a browser-tab favicon mock per direction, plus the current placeholder for comparison). It loads only the sibling SVGs and uses the system font stack.
- Rendered evidence (headless Chromium from the local Playwright cache): the full contact sheet, per-direction crops, a 16 px render zoomed 8x with nearest-neighbour, and side-by-side comparisons with reference marks.
- File sizes: 482–506 bytes per mark, 854–878 bytes per lockup.

## Shared construction

- **Grid:** the mark is 64×64 with a 14-unit corner radius, the same tile as the current placeholder (`docs/assets/brand/mia-mark.svg`). That keeps the site favicon and README layout unchanged if a direction replaces it. Lockups are 180×64, with the wordmark starting at x = 80.
- **Wordmark "mia":** a geometric lowercase built on a 20-unit x-height, scaled 1.15 (23 units in the 64 grid). It has a two-arch m (radius 7), an i stem with a round dot, and a single-storey a (circle + stem). Strokes are monoline with round caps. It is ink on light and paper on dark. Each direction varies it a little: A uses a 6-unit stroke, B a heavier 7-unit stroke to match its solid shape, and C a 6-unit stroke with the i-dot in accent (500 on light, 300 on dark) to echo the mark.
- **Lowercase vs. "MIA":** docs and the current wordmark write the name in capitals (`docs/product/launch.md:33`). The lowercase wordmark is my proposal: it is friendlier, it matches developer-tool convention, and the i-dot gives C its signature. If the owner wants capitals, the marks stay the same and only the wordmark is redrawn. This is an open question.
- **Contrast** (computed with the same WCAG formula `test_brand.py:44-53` uses): paper glyph on the violet tile 4.31:1, violet tile on paper 4.31:1, violet tile on ink 3.96:1, paper glyph on the ink tile 17.06:1, accent-300 dot on ink 8.68:1. Every pair is above the 3:1 non-text minimum (WCAG 2.2 SC 1.4.11).

## Color

- No adjusted accent is proposed. #6d5efc already has tested AA text pairs (`brand.css:11-21`, `test_brand.py:27-29`), and the site and README already use it (`docs/product/launch.md:34`).
- Caveat: violet is a crowded color in developer tools. Mastodon's primary is #6364ff ([joinmastodon.org/branding](https://joinmastodon.org/branding), [brandcolorcode.com](https://www.brandcolorcode.com/mastodon-social-network)), within about 10 per RGB channel of #6d5efc. A third-party profile lists Airbyte with #6B5FDD ([brandfetch.com/airbyte.io](https://brandfetch.com/airbyte.io)); unverified against Airbyte's own guidelines. So a violet tile alone does not make MIA recognisable. A and B rely on their shape for that. C goes further and puts the mark on an ink tile.

## Direction A: Convergence

**Philosophy:** many streams, one place. Three source lines (ads, revenue, store…) flow into one solid node, the store the agent reads.

- **Construction:** violet tile. Three paper strokes, 6 units wide with round caps, start at x = 13 (y = 19, 32, 45). The outer two follow cubic curves into (38, 32) and enter a solid paper node (r = 8, centre 45, 32). The glyph is optically centred (x 10–53, y 16–48).
- **Small sizes** (`fav16-zoom8.png`, `crop-a.png`): at 16 px the three line starts stay separate (about 2 px gaps) and the node is a clear 4 px dot, so it reads as "lines into a point". At 32 px and above every part is clean. It is the most legible of the three at 16 px. The light and dark tabs look the same because the tile carries the contrast.
- **Panel fit:** in the header mock the 26 px lockup sits next to the nav as well as the existing placeholder does (`crop-a.png`).
- **How it differs from the reference marks** (`compare.png`, `compare2.png`):
  - Snowflake and Claude: those are symmetric radiating bursts. A has three lines from one side that converge, inside a tile.
  - Linear: diagonal parallel lines cut into a circle. A has no circle and its lines are not parallel.
  - Fivetran (`raw/logo/official/fivetran-webclip.png`): slanted parallel blue bars.
  - Airbyte: a single curled stroke.
  - Vercel: a solid triangle. A's merging lines form a soft wedge at 16 px, never a filled triangle.
  - Databricks, Supabase, Anthropic, OpenAI, Mistral: unrelated shapes.
- **Trademark risk: low to moderate.** The closest family is node-graph marks:
  - n8n's mark is a horizontal chain of hollow dots that forks into two on the right.
  - Apache Kafka's mark is a vertical node cluster.
  - A runs the other way (many into one), has no hollow nodes and sits in a solid tile. The resemblance is conceptual (a "pipeline" idea), not visual.
  - Generic "merge" icons use the same idea, which weakens its distinctiveness somewhat.
  - At 180 px someone could read a stylised fork or a three-tailed tadpole. This is a subjective, untested impression. If it bothers the owner, swap the round node for a small rounded square (a "block" store).

## Direction B: Talk to your data

**Philosophy:** conversation with data. A database cylinder whose base grows a speech tail, so the store itself answers the agent and the founder.

- **Construction:** violet tile. A solid paper cylinder: elliptical top (rx 16, ry 6), straight sides, and an elliptical base with a speech tail to the lower right (tip at 52, 55). Two violet arcs, 5 units wide with butt caps, cut the body into a lid and two layers. They notch the outline on purpose, so the layers survive downscaling.
- **Small sizes:** at 16 px the layers still show as two light lines, but the tail shrinks to about 1–2 px and the mark reads as a plain database icon (`fav16-zoom8.png`). The chat meaning only appears from about 32 px (`crop-b.png`). I already widened the bands (4 → 5) and enlarged the tail once after the first render. Making it bigger would unbalance the 64 px and 180 px versions.
- **How it differs from the reference marks:**
  - Mastodon: a speech bubble with a negative rounded m and the tail at the lower left (`compare.png`). B has no letter, the tail sits at the lower right and the body is a cylinder.
  - Databricks: stacked isometric rhombus layers, not a cylinder.
  - Intercom: a tile with vertical bars and a smile line. B's lines are horizontal and elliptical.
  - PostgreSQL and MySQL: animal figures.
- **Trademark risk: low conflict, but low distinctiveness.** "Database + chat bubble" is a stock pictogram used by many "chat with your SQL" tools (general observation; I did not survey these tools). Others are unlikely to object, but the mark would be hard to own or register and easy to confuse with generic icons in a README badge row.

## Direction C: Precise monogram

**Philosophy:** one letter, one dot. A monoline lowercase m (the data, three stems) with the i-dot set over its valley (the human who approves). The tile is ink, so it never reads as just another violet app icon.

- **Construction:** ink tile (#0f172a). Paper m with stems at x = 16.5 / 32 / 47.5, arches r = 7.75, 6-unit stroke with round caps. Accent-300 dot (r = 5) centred over the middle stem. The dark lockup uses an ink-raised tile (#1e293b) because an ink tile disappears on an ink ground.
- **Small sizes:** at 16 px the m keeps three stems and the dot stays a separate violet pixel cluster. The m's inner counters go grey from anti-aliasing but stay open (`fav16-zoom8.png`). On a dark ground the bare mark loses its tile and the glyph floats (`crop-c.png`, dark panel). The glyph stays legible, but the favicon has no frame in a dark tab strip.
- **How it differs from the reference marks:**
  - Mastodon (`compare.png`): a rounded m. Mastodon's m is negative space inside a violet speech bubble. C is a stroked m with an accent dot on an ink square.
  - McDonald's: tall pointed arches as a single shape, different color world, no dot.
  - Medium: a serif "M" on a black tile. C is a lowercase monoline m with a dot.
  - Mistral: a pixel M.
  - Its new color story (ink first, violet as a detail) also separates it from the violet field.
- **Trademark risk: moderate.** A rounded lowercase m is common. With the dot on top, at 64 px and above the mark also reads as a person pictogram (head over shoulders); see `crop-c.png`. That fits "the human approves", but it overlaps generic "user/account" icons. In a panel this could be confused with the account avatar slot, which sits in the same header.

## Comparison

| | A Convergence | B Talk to your data | C Precise monogram |
|---|---|---|---|
| Tells the product story | Best: many sources → one store | Good: store + conversation | Weak without explanation |
| 16 px favicon | Clear | Tail lost; reads as a database | Clear; no frame on dark |
| Distinctiveness / ownability | Medium-high | Low (stock pictogram) | Medium (common m; reads as a person) |
| Closest reference | n8n (concept) | Mastodon (bubble), generic database icons | Mastodon (rounded m) |
| Uses existing tile and accent | Yes | Yes | No (ink tile; accent only as the dot) |

## Round-1 recommendation (superseded: the owner chose C after round 2)

Adopt **A (Convergence)**, keep the accent, and keep the lowercase wordmark unless the owner prefers capitals.

If the owner approves A, these are the adoption steps. They are out of scope for this research task and would be a normal repo task:
1. Copy `dir-a-*.svg` to `docs/assets/brand/mia-mark.svg`, `mia-logo.svg` and `mia-logo-dark.svg`, and also to the byte-identical site copies that `site:check` enforces (`docs/product/launch.md:34`).
2. Give the panel the same favicon and header lockup. Today the panel does not use the brand (see the persona screenshot `20-home-projects.png`, which has no logo in the header).
3. Run `infra/scripts/test_brand.py`.
4. Add a trademark search for the mark to M-09.

The second choice is C, if the owner wants a monogram with a clearly separate color story. B is not recommended as the primary mark, because it loses its meaning at favicon size and is hard to own.

## Limits and unknowns

- **Segment: not verified.** Simple Icons 16.36.0 has no `segment` icon (the download returned 404, and the same happened for `fivetran`). segment.com now serves Twilio-branded favicon assets (link tags `/aem-static/content/dam/twilio-com/core-assets/social/...` on segment.com, fetched 2026-11-05). I could not compare against the current standalone Segment mark: unknown.
- **What the checks cover:** the resemblance checks cover only the brands the task listed plus the extra references shown in `compare.png` and `compare2.png` (Mastodon, McDonald's, Intercom, Medium, n8n, Apache Kafka, Apache Airflow, PostHog, DuckDB, the Model Context Protocol, RevenueCat, PostgreSQL, MySQL). This is not a legal trademark search; that remains M-09.
- **Readings are untested:** the "tadpole" reading (A) and the "person" reading (C) are my own impressions, not tested with users.
- **Where the SVGs live:** the round-1 SVGs, the contact sheet and the renders are raw material kept outside the repo (not in git). The chosen mark (C, round 2) is recorded in [ADR-0036](../../architecture/adr/0036-logo-precise-monogram.md).

## Round 2 and the outcome (owner chose C)

Round 1 recommended A. CEO notes on the renders sent all three directions to a second round; the owner then chose **C** ([ADR-0036](../../architecture/adr/0036-logo-precise-monogram.md); scores in [judging](judging.md)).

- **A Convergence:** the free stream ends read as scissors at 16–32 px and as a jellyfish at 180 px. Final round 2: three 7.5-unit streams start at the tile's left edge (butt caps) and end inside one solid paper node, with no free ends. Two of three evaluators still rejected it for an unfortunate organic reading.
- **B Talk to your data:** bands cut from three to two and widened; the speech-bubble tail is now part of the cylinder's right wall, so it survives at 16 px as a hook. Evaluators found it legible but generic ("database + chat").
- **C Precise monogram:** glyph unchanged (monoline lowercase m, violet dot). The fix was the ink-on-ink problem on dark grounds: a dark-ground variant with a raised tile (`#1e293b`) and a 3-unit accent-500 keyline 1.5 units inside the tile edge. The raised tile alone is only 1.22:1 against ink; the keyline is 3.96:1 on ink and 3.24:1 on the raised tile. Glyph contrast on the raised tile: paper m 13.98:1, accent-300 dot 7.11:1. On a dark browser tab strip the light mark floats, so both marks ship (`media="(prefers-color-scheme: dark)"` for the dark one) unless P13.03 unifies them into one tile that reads on both grounds.
- **Checks:** all ten round-2 files pass the `test_brand.py` rules (viewBox, `role="img"` + `<title>`, SPDX comment, no `<text>`, no `href=`/`url(`/`<script`, brand.css hex only, dark lockups draw the wordmark in paper). Marks are 476–587 bytes, lockups 848–959 bytes.
- **Distinctness (visual, not legal):** C shares only the letter with Mastodon (negative m inside a violet bubble vs a stroked m with a dot on an ink tile). It can read as a person, which may clash with an avatar slot; a sidebar header separates them. The trademark search stays with M09.

### Source of the chosen files

The round-2 contact sheet and renders are raw material kept outside the repo; the four C files are recorded here so P13.03 can rebuild them exactly.

`c-mark.svg` (light grounds):

```svg
<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64" role="img" aria-labelledby="t">
  <!-- SPDX-License-Identifier: AGPL-3.0-only -->
  <title id="t">MIA</title>
  <rect width="64" height="64" rx="14" fill="#0f172a"/>
  <path d="M16.5 47V36A7.75 7.75 0 0 1 32 36V47M32 36A7.75 7.75 0 0 1 47.5 36V47" fill="none" stroke="#f8fafc" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="32" cy="18" r="5" fill="#b4abff"/>
</svg>
```

`c-mark-dark.svg` (dark grounds):

```svg
<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64" role="img" aria-labelledby="t">
  <!-- SPDX-License-Identifier: AGPL-3.0-only -->
  <title id="t">MIA</title>
  <rect width="64" height="64" rx="14" fill="#1e293b"/>
  <rect x="1.5" y="1.5" width="61" height="61" rx="12.5" fill="none" stroke="#6d5efc" stroke-width="3"/>
  <path d="M16.5 47V36A7.75 7.75 0 0 1 32 36V47M32 36A7.75 7.75 0 0 1 47.5 36V47" fill="none" stroke="#f8fafc" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="32" cy="18" r="5" fill="#b4abff"/>
</svg>
```

`c-logo.svg` (light lockup):

```svg
<svg xmlns="http://www.w3.org/2000/svg" width="180" height="64" viewBox="0 0 180 64" role="img" aria-labelledby="t">
  <!-- SPDX-License-Identifier: AGPL-3.0-only -->
  <title id="t">MIA</title>
  <rect width="64" height="64" rx="14" fill="#0f172a"/>
  <path d="M16.5 47V36A7.75 7.75 0 0 1 32 36V47M32 36A7.75 7.75 0 0 1 47.5 36V47" fill="none" stroke="#f8fafc" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="32" cy="18" r="5" fill="#b4abff"/>
  <g transform="translate(83.5 20.5) scale(1.15)">
    <path d="M3 20V7A7 7 0 0 1 17 7V20M17 7A7 7 0 0 1 31 7V20M45 0V20M78 0V20" fill="none" stroke="#0f172a" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
    <circle cx="68" cy="10" r="10" fill="none" stroke="#0f172a" stroke-width="6"/>
    <circle cx="45" cy="-10" r="3.75" fill="#6d5efc"/>
  </g>
</svg>
```

`c-logo-dark.svg` (dark lockup):

```svg
<svg xmlns="http://www.w3.org/2000/svg" width="180" height="64" viewBox="0 0 180 64" role="img" aria-labelledby="t">
  <!-- SPDX-License-Identifier: AGPL-3.0-only -->
  <title id="t">MIA</title>
  <rect width="64" height="64" rx="14" fill="#1e293b"/>
  <rect x="1.5" y="1.5" width="61" height="61" rx="12.5" fill="none" stroke="#6d5efc" stroke-width="3"/>
  <path d="M16.5 47V36A7.75 7.75 0 0 1 32 36V47M32 36A7.75 7.75 0 0 1 47.5 36V47" fill="none" stroke="#f8fafc" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="32" cy="18" r="5" fill="#b4abff"/>
  <g transform="translate(83.5 20.5) scale(1.15)">
    <path d="M3 20V7A7 7 0 0 1 17 7V20M17 7A7 7 0 0 1 31 7V20M45 0V20M78 0V20" fill="none" stroke="#f8fafc" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
    <circle cx="68" cy="10" r="10" fill="none" stroke="#f8fafc" stroke-width="6"/>
    <circle cx="45" cy="-10" r="3.75" fill="#b4abff"/>
  </g>
</svg>
```
