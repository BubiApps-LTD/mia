> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: owner brief of 2026-12-21, kept outside the repo (O-07); CEO decisions `decisions.md` appendix A §1 and §3; `diagnosis.md` §2–§4; base h1 the round-1 hero design A and `raw/hero-a/build/build_hero.py`; judge: the round-1 hero judge (kept outside the repo); `followup/m08-hero/build_hero_compliant.py` and `followup/m08-hero-variants.md`; `followup/cross-engine-render.md`; `legal-brand.md` §3.1–§3.3 and §4.2; `demo-story.md` §1; `readme-teardown.md` (rows 1–14 of its rendering table); tokens `brand-tokens.json`; logo `raw/logo-v2/` (logo design v2, superseded); marks `panel/src/sources/marks/*.svg` and `panel/src/sources/provider-marks.ts`. All images named below were generated and rendered in this task, and I looked at each one.

# README hero v2: "Signal flow", developed

`raw/` = `raw/hero-v2/`

**Look first:** `raw/hero-v2/compare.png` (end frames of the two desktop options), then `raw/hero-v2/storyboard.png` (six moments of the loop), then `raw/hero-v2/readme-mock-light.png` and `raw/hero-v2/readme-mock-mobile.png`.

## 1. What it is, in one paragraph

One frame tells the whole story, in the order the eye reads it: seventeen sources, grouped and named → MIA on your server, watching (the v2a insignia with a slow brass scan ring; project memory and ECB FX rates built in) → one MCP channel → your agent (named in text) → the question in 40 px → five evidence chips with values → the finding in 30 px bold, naming the bug → "Fix suggested · saved to project memory". The animation only builds up to that frame. It never adds anything the frame lacks. That frame is also the resting state: no animation, reduced motion, and WebKit `<img>` all show it. The motion is calm. A slow scan ring turns all the time, and only one other thing moves at a time: a fade or a single travelling pulse.

Superseded 2026-12-21: the owner chose the nameplate (decisions.md). Read every "v2a insignia", "v2a lockup" and "converging" mark reference below as the nameplate.

## 2. Deliverables

| File | What | Size |
|---|---|---|
| `raw/hero-v2/hero.svg` | Desktop, 1280×640, the panel's bundled source marks on paper tiles. Agents are names. Owner-requested version, **pending M08** | 51,835 B (18,461 gzip) |
| `raw/hero-v2/hero-free.svg` | Same layout and timing. Every source is a name plus a MIA-drawn category glyph. No third-party mark | 25,158 B (5,513 gzip) |
| `raw/hero-v2/hero-mobile.svg` | Portrait recomposition, 760×1110, for `(max-width: 600px)`, with marks | 47,126 B (17,425 gzip) |
| `raw/hero-v2/hero-mobile-free.svg` | Extra (not asked for): the permission-free phone file. The band shows the five categories as named chips | 19,153 B (4,608 gzip) |
| `raw/hero-v2/hero-static.png` | 1280×640 end frame (reduced-motion source and fallback); RGBA with transparent rounded corners | 191 KB |
| `raw/hero-v2/hero-mobile-static.png` | 760×1110 end frame | 170 KB |
| `raw/hero-v2/hero-free-static.png`, `raw/hero-v2/hero-mobile-free-static.png` | End frames of the permission-free pair | 191 / 165 KB |
| `raw/hero-v2/storyboard.png` | Six exact frames of `hero.svg` (0, 2, 5, 9, 13, 16 s) with beat captions | — |
| `raw/hero-v2/storyboard-free.png`, `raw/hero-v2/storyboard-mobile.png`, `raw/hero-v2/storyboard-mobile-free.png` | The same six moments for the other files (phone files at 324 px, DPR 2) | — |
| `raw/hero-v2/compare.png` | `hero.svg` and `hero-free.svg` end frames side by side | — |
| `raw/hero-v2/readme-mock-light.png`, `raw/hero-v2/readme-mock-dark.png` | A GitHub-like README column at 838 px, light and dark page, using the markup in §6 and the live animation at about 13.5 s | — |
| `raw/hero-v2/readme-mock-mobile.png`, `raw/hero-v2/readme-mock-mobile-dark.png` | 390 px viewport, 324 px column, DPR 2. The `<picture>` picked `hero-mobile.svg` | — |
| `raw/hero-v2/readme-mock-reduced.png`, `raw/hero-v2/readme-mock-mobile-reduced.png` | Reduced motion emulated on the page. The `<picture>` picked the static PNGs | — |
| `raw/hero-v2/engines.png` | WebKit 27.2 and Firefox 157 through `<img>` (desktop and phone) | — |
| `raw/frames/` | 72 exact frames: `{hero,free}-{1280,838,400}-t{00,02,05,09,13,16}.png`, `{mobile,mobile-free}-{400,324}-t…png` (DPR 2), plus `mobile-324-t13-dpr1.png`, the DejaVu worst-case renders `*-dejavu-static.png`, the live-playback check `live-hero-1280-wait5000.png`, the seam frames `hero-1280-t17.65-seam.png` / `…-t17.99-seam.png`, the in-SVG reduced-motion shots `direct-reduced-hero*.png` and the engine shots `engine-*.png` | — |
| `raw/rounds/` | Self-critique evidence, rounds 1–5 (§9) | — |
| `raw/hero-v2/text-metrics.json` | Every text run (147) with its box and its DejaVu width, plus per-file layout facts | — |

Tooling (all in `raw/`): `build_hero_v2.py` (the one generator, one `COPY` dict), `check_hero.py` (rules), `render_v2.mjs` (exact-frame renderer through `<img>`), `frames_jobs.py` (the frame list), `make_sheets.py` (storyboards and sheets), `mocks.mjs` (README mocks and `<picture>` source selection, log in `raw/mock/picture-selection.json`), `engines.mjs` (WebKit and Firefox spot check).

## 3. Beat-by-beat timeline (loop T = 18.0 s; constants at the top of `build_hero_v2.py`)

| Time (s) | Left (sources) | Centre (MIA) | Right (MCP + agent card) | Moving at once |
|---|---|---|---|---|
| always | — | Scan ring: one brass arc, one turn per 18 s | — | 1 |
| 0.0–0.6 | Base: all lines grey | — | Question already on screen (40 px); evidence area empty | scan |
| 0.6–1.3 | — | — | Request pulse: card → MCP → MIA | scan + pulse |
| 1.5 / 2.8 / 4.1 / 5.4 / 6.7 | Read *k* starts: brass frame around the whole chip plus its brass line to MIA, fade 0.3 s. Order: RevenueCat, Google Play, GA4, GitHub, then project memory (in the server box) | — | — | scan + fade |
| read +0.3 → +0.95 | — | Pulse passes under the plate | Pulse: source → MIA → MCP → card | scan + pulse |
| read +0.95 → +1.25 | — | — | Evidence chip *k* fades in | scan + fade |
| 8.2–9.8 | — | — | "Your agent compares the numbers…" fades in, holds, fades out (MIA computes nothing) | scan + fade |
| 10.0–10.3 | — | — | Finding fades in | scan + fade |
| 10.8–11.5 | — | Pulse card → MIA → project memory | — | scan + pulse |
| 11.5–11.8 | — | Memory frame | "✓ Fix suggested · saved to project memory" (the frame and the line are one group) | scan + fade |
| 12.2 / 13.2 / 14.2 / 15.2 / 16.2 (0.75 s each) | A dim grey sync pulse runs from one group into MIA, ADS → CODE: "the sources keep syncing" | — | Hold: the finding is readable | scan + pulse |
| 17.4–17.9 | The whole story layer fades out as **one** group (frames, lit lines, chips, finding, close) | | | scan + fade |
| 17.9–18.0 | Base frame = t 0 | | | scan |

- **Finding fully visible:** 10.3–17.4 s, that is **7.1 s** (the requirement is ≥ 6 s).
- **Loop seam:** the frame at t = 17.99 s and the frame at t = 0 differ in 0.0 % of pixels (`raw/frames/hero-1280-t17.99-seam.png` vs `hero-1280-t00.png`). The scan ring turns once per loop, so it has no seam either.
- **Motion budget, checked by script:** `check_hero.py` samples every 10 ms. It finds at most **2** elements changing at once in all four files, and those two are always the scan ring plus one beat. Things that start together, such as a frame and its lit line, are one `<g>` with one animation.
- **Easing:** linear only. There is no scale, bounce, glow or particle. Ads are never read: their lines only carry the dim sync pulse, which shows that the agent pulls what the question needs and nothing more.

## 4. Layout and type (desktop 1280×640; phone 760×1110)

- **Header:** the v2a lockup (mark + constructed "M.I.A", paths from `raw/logo-v2/logo-dark.svg`, no `<text>`), then "Mobile Intelligence Agent".
  - Superseded 2026-12-21: the owner chose the nameplate (decisions.md).
- **Sources:** 17 connectors as chips (tile + name, 17 px) in five labelled groups. ADS: Google Ads, Meta Ads, TikTok Ads, Apple Ads. REVENUE: RevenueCat, Adapty, Superwall, AdMob, AppLovin MAX. STORES: App Store Connect, Google Play. ANALYTICS: GA4, BigQuery, AppsFlyer, Adjust, Tenjin. CODE: GitHub. Each row feeds a spine, and each group feeds one curve that converges on MIA, echoing the mark's converging diagonals.
- **ECB FX is not under REVENUE.** It sits inside the "your server" box with project memory, as a built-in. MIA fetches it without a credential, and it is not a source the developer connects. It uses an MIA glyph, because legal-brand.md §3.1 says the ECB grants no logo use.
- **MIA node:** the v2a insignia (`raw/logo-v2/mark.svg`) at 74 px, larger than any vendor tile (22 px), as legal-brand.md §3.2 rule 4 requires. A track ring and a brass scan arc sit around it. The "MCP" tag sits on the server boundary above the channel, so the channel itself stays visible for the pulses.
  - Superseded 2026-12-21: the owner chose the nameplate (decisions.md).
- **Agent card:** "YOUR AGENT" with **"Claude Code · Codex · Cursor · ChatGPT · any MCP client"** in text. Below that comes the question at **40 px** (letter-spacing −0.8 px, 2 lines). Then come **five evidence chips on one left edge**: glyph, source in bold, what, and the value right-aligned in brass. Then the finding at **30 px bold** (4 lines, a brass rule at its left), then the close line with a drawn check mark.
- **Phone:** the sources form one band of tiles (2 rows, 58 px tiles), a funnel (base line, two converging diagonals, trunk) leads into MIA, and the MCP line runs down to the card. The question is 40 px, the chips 26 px and the finding 30 px bold. **The smallest text is 26 SVG px, which is 11.08 CSS px at 324 px wide** (checked by script). The phone chips use shorter wording of the same five facts (`COPY["evidence_mobile"]`), and the close line drops "project" ("saved to memory").
- **Copy deck changes, and why** (facts unchanged, `decisions.md` appendix A §3):
  - The finding drops its first sentence, because the RevenueCat and Stores chips directly above already state "Android 7% to 2%" and "4.12.0, 100% on Aug 21". It now reads: *Commit #212 picks the annual plan by an ID that Google Play writes differently, so "Start free trial" does nothing.*
  - Arrows became words ("7% to 2%", "paywall tap to purchase"). Noto Sans, the font Linux uses here, has no U+2192 (`fc-query` charset), so a fallback font drew the arrow.
  - No-break spaces keep "Google Play" and the button label on one line. In round 3 the line broke inside the quote.
- **Text wrap** is computed, never typed: a balanced wrap that uses the fewest lines that fit with 15 % headroom, then the shortest longest line.
- **Colours:** `tokens.json` only, checked by script. The checked colours exclude the vendor marks' own colours inside their `<symbol>`s. The neutral mark tile is `paper-raised #fffefb`; the panel uses pure white (open question 7).

## 5. What is real and what is seeded

| Element | Status | Evidence |
|---|---|---|
| The 17 connectors, ECB FX built in, project memory, one MCP server, repo reading | **Real** capabilities. 8 connectors are checked on real accounts, 9 only against the vendor docs; the hero shows them as equals | `diagnosis.md` §2 |
| Agents: Claude Code, Codex, Cursor, ChatGPT | Real MCP clients. ChatGPT connects through a custom MCP server: OAuth or none only, and plan availability is unknown | `agent-setup.md:40,46-47` |
| Evidence sources RevenueCat, Google Play releases, GA4, GitHub, memory | Real data paths: `core.revenue_events`, `hist.app_builds` (it keeps Play's `user_fraction`), GA4 report rows, `repo_log`/`repo_read`, the memory tools | `demo-story.md:29`, `:175-195`; `diagnosis.md` §2 |
| "Snap Recipes", every number, the dates, version 4.12.0, commit #212 and the finding | **Seeded.** They are the planned parameters of demo-story.md §1.2–§1.3. **The demo today has no GA4 rows, no store releases, no trials and no repo** (`demo-story.md:20`, ledger C-03), so the story **cannot be reproduced yet**. The README must not call it reproducible until the generator tasks (`demo-story.md` §4) land and a recorded run (§5) replaces `COPY` | `demo-story.md:37-110` |
| "Your agent compares the numbers…" | True to U-01: MIA returns rows and the agent computes | `AGENTS.md` U-01 |
| "Fix suggested" | The agent suggests a fix. MIA writes no code | — |
| "saved to project memory" | Real tool (`memory_write`). The note itself is seeded | `demo-story.md:260-261` |
| Commit #212 named as the cause | Possible today in principle: `repo_log` gives the subject and paths, `repo_read` gives the file at HEAD, and the bug is still there. **Commit diffs are not readable** (`diagnosis.md` §2), and the hero does not claim they are | `demo-story.md:111-140` |

## 6. README markup (proposed; dark card on both themes)

One dark card serves both GitHub themes, so there is no `prefers-color-scheme` source. The phone and reduced-motion sources come first, because the first matching `<source>` wins. Proposed repo path `docs/assets/hero/`, **not** `docs/assets/brand/`: the brand test forbids `<text>` in brand files (`infra/scripts/test_brand.py`, via `diagnosis.md` §3).

```html
<p align="center">
  <picture>
    <source media="(max-width: 600px) and (prefers-reduced-motion: reduce)" srcset="docs/assets/hero/hero-mobile-static.png">
    <source media="(max-width: 600px)" srcset="docs/assets/hero/hero-mobile.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/hero/hero-static.png">
    <img src="docs/assets/hero/hero.svg" width="100%" alt="Animated diagram: app data sources feed MIA on your server; one MCP channel leads to your agent, which reads RevenueCat, Google Play, GA4, GitHub and project memory and finds the bug behind lower revenue.">
  </picture>
</p>
```

For the permission-free option, swap in `hero-free.svg`, `hero-mobile-free.svg` and their static PNGs. Put the attribution footer from legal-brand.md §4.2 at the README end in both cases.

| Claim | Status | Evidence |
|---|---|---|
| Chromium picks `hero.svg` at 1280 (light and dark page), `hero-mobile.svg` at a 390 px viewport, `hero-static.png` / `hero-mobile-static.png` with reduced motion emulated on the page | **Verified in Chromium** (not on github.com) | `raw/mock/picture-selection.json`; `readme-mock-*.png` |
| Rendered width is 838 CSS px (desktop) and 324 (phone) | Verified in the mock | same log |
| The SVG's own `@media (prefers-reduced-motion: reduce)` stops every animation when the file is opened as a page | Verified: 0 running animations | `raw/frames/direct-reduced-hero.png`, `…-hero-mobile.png` |
| WebKit `<img>` shows the complete end frame | Verified with Playwright WebKit 27.2 on Linux. It differs from the Chromium static by 0.28 % of pixels | `raw/engines.png`, `raw/frames/engine-webkit-*.png` |
| Firefox 157 animates the file in `<img>` | Verified | `raw/frames/engine-firefox-*.png` |
| Chromium `<img>` playback matches the exact-frame renders | Verified: live at 5 s vs injected t = 5 s, 0.04 % of pixels differ | `raw/frames/live-hero-1280-wait5000.png` |
| The GitHub sanitizer keeps `(max-width: 600px)` sources | Reported preserved by the round-1 sanitizer probe; **not re-run here** | `readme-teardown.md` table row 4 |
| The GitHub sanitizer keeps `(prefers-reduced-motion: reduce)` and the combined `and` query | **NOT VERIFIED.** If it strips them, the SVG's internal media query is the second layer, but whether an OS setting reaches an SVG inside `<img>` is itself unknown (`cross-engine-render.md` summary item 3) | — |
| GitHub mobile app honours width media queries | **Unknown** | `readme-teardown.md` table row 14 |
| Real Safari (macOS/iOS), camo/raw serving, github.com itself | **NOT RUN**: no Apple device was used, and the repo is private | — |

## 7. Third-party marks in `hero.svg` and their status (legal-brand.md §3.1)

Decided 2026-12-21 by the owner (M08): `hero.svg` with real marks is the default, except Apple: Apple Ads and App Store Connect become text tiles in the same tile shape (J-10); one flag builds the permission-free variant (P23.03, P25.03; [decisions.md](decisions.md)).

All marks are the panel's bundled files, inlined unmodified as `<symbol>`s. Only the XML prolog and `<title>` are dropped, and the root `fill` is carried over. They are static, at full opacity, on a paper tile, and never recoloured. The read highlight is a frame 3.5 px outside the whole chip. Anything that fades, such as the evidence chips, uses MIA glyphs only (§3.2 rule 2). The agents appear as text only.

| Mark in `hero.svg` | File (tier) | legal-brand.md verdict |
|---|---|---|
| RevenueCat | full-colour app icon (vendor) | **Allowed (cond.)**. "Fix needed": the press kit prefers the monochrome logomark, but this file is the red app icon (open question 2) |
| AppLovin MAX | vendor mark with its own clear space | **Allowed (cond.)** |
| GitHub | Invertocat black (vendor) | **Allowed (cond.)**. Residual risk: "combining with other words" (`raw/legal-brand/github-logos.txt:99`) |
| Google Ads, AdMob, GA4, BigQuery | Simple Icons | **Ask** (Google Partner Marketing Hub approval) |
| Adapty | site favicon | **Ask** (no licence published) |
| Superwall | site favicon | **Ask** (the ToS requires written consent; the brand page conflicts with it) |
| AppsFlyer | press-kit symbol | **Ask** |
| Tenjin | site header logo | **Ask** (ToS: no licence) |
| Meta Ads | Simple Icons Meta | **No** |
| TikTok Ads | Simple Icons | **No** |
| Apple Ads | Simple Icons Apple | **No** |
| App Store Connect | Simple Icons App Store | **No** |
| Google Play | Simple Icons | **No** ("Don't use the icon in marketing materials") |
| Adjust | none: a MIA glyph (no vector file exists; the panel shows a monogram) | — |
| ECB | none: a MIA glyph as a built-in | **No**, use a monogram (`legal-brand.md:148`, citing `provider-marks.md:26`) |

Tally: 3 marks are allowed with conditions, 8 need permission (Ask) and 5 are forbidden without written permission. **`hero.svg` cannot ship publicly without the M08 permissions.** `hero-free.svg` needs none, and it is the shippable default (`m08-hero-variants.md` §4, legal-brand.md §3.3 Option A).

## 8. Checks run (`check_hero.py`, result ALL OK)

- XML parses. Bytes: 51.8 / 25.2 / 47.1 / 19.2 KB against a limit of 120 KB.
- No `<script>`, `<image>`, `<foreignObject>`, `<a>`, SMIL, `@import`, `@font-face` or external `href`/`url()`. CSS `@keyframes` only. No agency initials.
- Every animation is exactly 18 s long, with no delay.
- At most 2 elements move at once. The finding is fully visible for ≥ 6 s.
- Desktop type: question 40 px, finding 30 px bold. Phone type: smallest 26 SVG px = 11.08 CSS px at 324 px.
- Text headroom: 147 runs, smallest headroom **15.0 %** against DejaVu Sans (Bold for weight ≥ 600). The generator refuses to build if any run falls below that. A visual DejaVu render of each file shows no overflow (`raw/frames/*-dejavu-static.png`).
- **Negative test:** a copy with violet `#6d5efc`, an external `<image>`, two pulses at once, a 22 px phone chip and a 5 % headroom run failed on all of these, with seven FAIL lines (copy in the scratchpad, deleted afterwards).

## 9. Self-critique rounds (render → defects → fix → render)

| Round | Looked at | Wrong | Fixed |
|---|---|---|---|
| 1 | `raw/rounds/r1-*.png` | The CODE row was clipped at the bottom edge (y 612–642). ADS packed into 3 rows. The phone file was 1224 tall. Agent names wrapped with a leading "·". One phone chip had only 12.4 % headroom | Wider source column (28–326), 28 px chips, card moved to x 572. Name wrapping works on whole names. Tighter phone layout. Chip padding adjusted |
| 2 | `raw/rounds/r2-*.png`, `r2-crop-pulse.png` | The pulse (brass-pulse on a brass lit line) was nearly invisible. `"Start / free trial"` broke inside the quote. The phone diagonals touched the memory tile | Pulse in paper, 5 px wide and 22 px long. No-break spaces. The diagonals now meet the ring's shoulders |
| 3 | `raw/rounds/r3-*.png` incl. DejaVu renders | With the no-break spaces the phone finding went to 5 lines. "Google / Play" broke | "Google Play" non-breaking. Phone finding at 30 px (4 lines). "that" restored to the copy-deck wording |
| 4 | `raw/rounds/r4-subpath-dash-defect.png`, `r4-pulses-*.png` | **Chromium restarts a dash pattern on each subpath**, so the "jump across the node" path drew a second dash on the MCP tag. Beats that start together counted as 2 moving things | One continuous path through the node centre, with the plate and the MCP tag drawn above the pulse layer. Simultaneous beats merged into one `<g>` |
| 5 | `raw/rounds/r5-mcp-tag.png` | The MCP pill covered most of the short channel, so the request pulse barely showed | The tag moved off the line (above it on desktop, beside it on the phone) |

## 10. Regenerate

```sh
# from the repository root; <out> is any scratch folder (the SVG output carries vendor marks and is not committed)
python3 -I docs/research/public-readiness-2026-12/hero-builder/build_hero_v2.py . <out>   # 4 SVGs + text-metrics.json; fails on < 15 % headroom
python3 -I docs/research/public-readiness-2026-12/hero-builder/check_hero.py   . <out>   # rules above
# the render helpers below stayed in the raw folder (not in the repo)
python3 -I frames_jobs.py && node render_v2.mjs jobs.json && rm jobs.json            # frames + static PNGs (TMPDIR set inside)
python3 -I make_sheets.py && node mocks.mjs && node engines.mjs                       # sheets, README mocks, WebKit/Firefox
```

The build is deterministic: two runs gave the same `hero.svg` bytes. To put a recorded run in, edit `COPY` only. Layout, wrap and headroom follow from it, and the build stops if a line no longer fits.

## 11. Known weaknesses

- **The left column is dense.** It holds 17 chips with 17 px names, about 11 CSS px at 838 px wide, and group labels of 14 px, about 9 CSS px. It reads on desktop. Through the desktop file on a phone it is texture only (`raw/review-400.png`), which is why the phone file exists.
- **The phone file is 760×1110** (aspect 0.68), taller than the asked "about 800×1000". It is 460 CSS px tall at 324 px wide, about two thirds of a phone screen.
- **In `hero.svg` the RevenueCat red app icon is the loudest tile.** Next to the white tiles the Adjust glyph tile looks different, which is honest because no mark exists for it.
- **The DejaVu headroom rule leaves visible slack in Noto**, for example to the right of the finding. That is the price of the 15 % rule.
- **The first 1.5 s show an empty evidence area.** The finding area stays empty until 10 s, which is inherent to a build-up. The resting frame is complete.
- **Only Linux fonts were measured.** SF Pro and Segoe UI were not; DejaVu stands in as the wide case.

## 12. Open questions for the owner (each with my default)

1. **M08:** which file goes into the README at launch? *Default: `hero-free.svg` + `hero-mobile-free.svg`. Keep `hero.svg` ready for when permissions arrive, tile by tile.*
   - Decided 2026-12-21: real marks except Apple, one flag for the permission-free variant (section 7, [decisions.md](decisions.md)).
2. **RevenueCat mark** in `hero.svg`: keep the panel's red app icon, or switch to the press kit's monochrome logomark as legal-brand.md recommends? *Default: switch, in the panel and the hero together.*
3. **Finding wording:** OK to state only the cause in the finding, with "7% to 2%" and "4.12.0 at 100% on Aug 21" carried by the chips above it? *Default: yes.*
4. **Unverified connectors:** show all 17 sources the same way even though 9 are only checked against docs? *Default: yes in the hero, with the honest status column in the README's sources table.*
5. **Phone height** 1110: acceptable, or cut the agent-names block to one line ("Claude Code · Codex · Cursor · …") to get about 1075? *Default: keep, because the names are part of the brief.*
6. **Before launch, test on github.com** in a throwaway private repo, on desktop Safari (Mac mini), the iOS and Android GitHub apps and Windows: sanitizer handling of the reduced-motion `<source>`, mobile-app source selection, and real font widths. *Default: yes; this is owner/ops time and not done here.*
7. **Mark tile colour:** paper-raised `#fffefb` (tokens only) instead of the panel's pure white. *Default: keep the token. It changes nothing in the marks.*
8. **When the demo story lands (C-03),** regenerate `COPY` from the recorded session, and only then call the hero "reproducible on `mia demo`". *Default: yes, as a hard gate in the README task.*
