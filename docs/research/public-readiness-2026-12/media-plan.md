> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: owner brief of 2026-12-21, kept outside the repo (O-02, O-06, O-07), the CEO ledger (C-03, C-05, C-07), `diagnosis.md`, `readme-teardown.md`, `demo-story.md`, `launch-playbook.md`, `brand-voice.md`, the round-1 hero judge (judge file kept outside the repo); code in this worktree (file:line below); primary sources fetched 2026-12-21 (links inline, copies in `raw/media-plan/sources/`, GitHub metadata in `raw/media-plan/api/`); probes and encodes run on this machine (`raw/media-plan/{probes,renders,encode}/`).

# Media production plan: every visual of the launch

This is a plan, not a build. Nothing in the repo was changed. It covers owner items O-06 (high-quality animations, video and GIFs) and O-07 (animated hero), and CEO finding C-05 (the broken capture pipeline).

---

## 0. Summary

1. **One rule for every asset: a real run on demo data is the source, and a script turns that run into the picture.** There are three kinds of source:
   - a recorded agent session (`claude -p … --output-format stream-json`) becomes a transcript JSON;
   - a Playwright walk of the real panel becomes PNGs plus a manifest;
   - the demo's known truths (`demo-known-truths.json` v4, demo-story §4) supply anything seeded.

   Every number, tool name and file path shown in a hero, figure or video caption comes from one of these sources. A gate fails when they drift (§7).
2. **The README uses no GIFs.** The animated pieces are SVGs (the hero and the session transcripts), the stills are PNGs at 2× in light/dark `<picture>` pairs, and video is an MP4 below the fold. Measured here: 5.4 s of a cross-fading panel screen at 1200 px was **920–960 KB as GIF and 118–275 KB as MP4/WebM** (§6.2). GIF is only a fallback for X/Reddit and a Product Hunt thumbnail.
3. **Reduced motion needs a `<picture>` source, not only CSS inside the SVG.** I probed it here:
   - With Chromium's reduced-motion emulation, an SVG inside a plain `<img>` **kept animating** even though it carries an `@media (prefers-reduced-motion: reduce)` block.
   - A `<picture><source media="(prefers-reduced-motion: reduce)">` **switched to the static file** (`raw/media-plan/probes/reduced-*.png`).
   - GitHub's sanitizer keeps that `media` attribute (`raw/media-plan/probes/picture-probe.out.html`).

   So every animated asset ships a static sibling (§3.4). The hero judge had left this question open (round-1 hero judge, "Unknown").
4. **Two existing assets fail the quality bar today:**
   - The site's recorded session (`site/recordings/demo-session.json`) answers *"I can't answer for last month. MIA has no Puzzle Pals data for October 2026"*. Its prompt said "last month", and the demo data ends 2026-09-30. Its text is 13 px in an 812 px SVG, which is about **5 CSS px on a 324 px phone** (`raw/media-plan/renders/demo-session-w324-t22000.png`).
   - It is dark-only and 932 px tall, so it does not fit one screen.
   - Fix: recordings get fixed-period prompts, a fixed-height scrolling window, light and dark themes, and a phone fallback (§4 A2).
5. **C-05 root cause and fix.**
   - The panel's "Test and save" now posts to `POST /api/sources/{source}/connect` (`panel/src/sources/provider-dialog.tsx:645`). That endpoint runs the connector's real `test_connection` (`backend/mia/panel_api/sources.py:360`).
   - The capture harness only fakes the older `…/connections`, `…/test` and `…/discover` routes (`panel/e2e/capture.spec.ts:205-219`), so the RevenueCat key reached api.revenuecat.com.
   - The fix lives in the test only: route `/connect` to the backend's no-test create, answer like a passed test, and add a **tripwire** that aborts any provider-bound panel call the fake did not handle (§5). No app code changes.
6. **Video: use HyperFrames, not Remotion, a screen recorder or Playwright's recorder.**
   - HyperFrames is Apache-2.0, renders deterministically from HTML, and is already in the npx cache at v0.10.46.
   - Remotion's licence needs a paid company licence above 3 employees.
   - Screen Studio is macOS-only and manual.
   - Playwright's `recordVideo` defaults to 800×450.

   The film is built from real captures and real transcripts. Motion between real states is animated, and labelled as such (§3.2).
7. **Blocked on other decisions:** the demo-story generator work (G-01…G-12), the demo app rename (demo-story §6.1), the logo and palette (brand-voice §5), logo-use approval M08, the panel redesign (O-04), and the agent-first setup tasks (P16.14, P16.10, C-02). §10 gives the order. Assets that need none of these can start now: the C-05 fix, the gate, the recorder upgrades and the hero generator.

---

## 1. What I checked, and what is new

| Fact | Evidence |
|---|---|
| The recorder makes one dark SVG per fixed transcript path. It uses step-end opacity keyframes, 13 px mono text, a 48 KB cap, and `--check` compares against a fresh render | `infra/scripts/session_recording.py:30-48,157-196,208-246` |
| The current recording says "I can't answer for last month…", and the site's alt text says it shows "which Puzzle Pals campaigns lost installs" | `site/recordings/demo-session.json` (last step); `site/src/content/docs/index.mdx:59` |
| Mobile legibility of that SVG: 13 × 324/812 ≈ 5.2 CSS px | render `raw/media-plan/renders/demo-session-w324-t22000.png` |
| The install SVG (`docs/assets/readme-install.svg`) is dark-only, 860×420, 14 px mono, 16 s loop, and `test_brand.py:178-182` checks its colours | file header |
| Captures run at 1440×900, **DPR 1**, full-page PNGs in light and dark, into a git-ignored folder with `manifest.json`. A second instance on port 4176 walks the demo path | `panel/e2e/capture.spec.ts:11-27,29-34`; `panel/playwright.config.ts:92-122` |
| Panel captures on this machine use Noto Sans: `system-ui`, `ui-monospace` and `sans-serif` all resolve to Noto Sans or Noto Sans Mono | `fc-match` on 2026-12-21 |
| The memory page capture leaves about 60 % of the width empty when no note is open | `raw/media-plan/encode/gif-full-sierra-f60.png` (from a demo-path capture of 2026-12-21) |
| Provider marks: 17 local SVGs, **no Adjust mark**, no Claude/Codex/ChatGPT/Cursor marks in the repo | `ls panel/src/sources/marks/` |
| Hero candidates: 48–59 KB raw (19–21 KB gzip), viewBox 1280×640, dark-only, smallest text 22 SVG px (6.9 px on a phone). The judge recommends h1 + grafts | `raw/hero-{a,b,c}/hero.svg`; the round-1 hero judge |
| **Conflict:** the judge's suggested chips "REVENUE −34 %, TRIAL-TO-PAID 38 % → 21 % Android" contradict the planted story, in which trial→paid stays flat and Android trial *starts* fall from about 7 % to about 2 % | the round-1 hero judge; `demo-story.md:39,46,75-77` |
| HyperFrames v0.10.46 (Apache-2.0) is in the npx cache. Telemetry can be turned off with `HYPERFRAMES_NO_TELEMETRY=1`. Its compiler fetches font weights it lacks from Google Fonts | the package manifest in the local npx cache; skill refs `hyperframes-cli/references/upgrade-info-misc.md:100-108`, `hyperframes/references/format.md:94-98` |
| Tools on this machine: ffmpeg 8.0.1 with libx264, libvpx-vp9, libsvtav1, libwebp_anim and gif. **No gifski, svgo, vhs or agg** | `ffmpeg -encoders`; `which` |
| Creating a network namespace for the capture server is refused here, so the backend cannot be sandboxed from the network that way | `unshare -rn` → "Operation not permitted" |

---

## 2. Quality bar: how top repos produce and refresh their media

Star counts come from api.github.com on 2026-12-21 (`raw/media-plan/api/*.json`).

| Pipeline | Repo (stars, licence) | How it produces the asset | How it stays fresh | What MIA takes |
|---|---|---|---|---|
| **VHS tapes** | charmbracelet/vhs (21,647, MIT); used across Charm's READMEs, e.g. gum (24,807), whose README GIFs come from `vhs.charm.sh` | A `.tape` script (`Output`, `Set FontSize`, `Type`, `Wait /regex/`, `Hide`/`Show`). Defaults in the source: **50 fps**, font 22, typing 50 ms, `CursorBlink` on (`vhs.go:61-65`). GIF via ffmpeg `palettegen=max_colors=256` + `paletteuse=diff_mode=rectangle` (`ffmpeg.go:193,206`). MP4 libx264 **CRF 20**; WebM CRF 30 (`ffmpeg.go:321-341`). `Set LoopOffset` exists to "make the first frame… more interesting" (README l.535-543) | `charmbracelet/vhs-action` (280★) re-renders every tape on CI: "Anytime the action is triggered… VHS will regenerate the GIF" (README) | The script **is** the asset's source. `Wait` on real output, not sleeps. A meaningful first frame. One command re-renders everything. |
| **asciinema + agg** | asciinema/asciinema (18,044, GPL-3.0), asciinema/agg (1,767, GPL-3.0) | A real recorded session (`.cast`) → GIF through the **gifski** encoder. Defaults: `--fps-cap` 30, `--idle-time-limit` 5 s, `--last-frame-duration` 3 s, line height 1.4, named themes incl. github-dark/light ([agg usage](https://docs.asciinema.org/manual/agg/usage/)) | Re-render from the same `.cast` with new options | Record once, render many: theme, size and speed are render options, not re-recordings. Idle-time capping. A last-frame hold. |
| **Remotion** | remotion-dev/remotion (80,562, source-available "Remotion License") | React → video. Default CRF: H.264 18, VP8 9, VP9 28 ([encoding docs](https://www.remotion.dev/docs/encoding)) | Re-render the composition | **Not used.** Free only for individuals, companies of up to 3 employees and non-profits. Larger companies need a company licence (`raw/media-plan/sources/remotion-LICENSE.md`). BubiApps' headcount is unknown, and an AGPL repo should not need a paid tool to rebuild its own media. |
| **HyperFrames** (the replacement) | heygen-com/hyperframes (111,040, Apache-2.0) | HTML compositions rendered by seeking a paused timeline frame by frame, "so every render is identical". MP4, WebM/MOV with alpha, GIF (two-pass palette, ≤ 30 fps), PNG sequence. `--quality looks` = CRF 16 (skill `hyperframes-cli/references/preview-render.md:109-130`) | `render` from the committed project | Deterministic re-render, editable captions as variables, no licence cost. |
| **Playwright screenshots** | microsoft/playwright (102,992, Apache-2.0); simonw/shot-scraper (2,644, Apache-2.0), "automated screenshots for documentation, built on Playwright", one YAML file of shots, run from GitHub Actions ([README](https://github.com/simonw/shot-scraper)) | Scripted page states, element or clip shots, `animations: "disabled"`, `caret: "hide"`, `page.clock` (all in Playwright 1.64.1 types). Its `recordVideo` defaults to **800×450** ("scaled down to fit into 800x800"), so it is not delivery quality | Re-run the script; Playwright `toHaveScreenshot` for pixel diffs | MIA already has the harness (`panel/e2e/capture.spec.ts`). Add a README shot list, DPR 2, element crops, a frozen clock and recorded click-target boxes. |
| **Screen recorders** | Screen Studio (commercial, **macOS only**, $9/mo yearly): "automatically zooms in on your cursor", cursor smoothing, "optics-based motion blur", MP4 up to 4K at 60 fps or GIF ([screen.studio](https://screen.studio/)). CapSoftware/Cap (26,883, open source): "Studio Mode… backgrounds, zooms, trimming, captions" (README). wulkano/Kap (19,455, MIT; last push 2024-11-12) | Manual takes, polished in post | Not reproducible: a new take for every UI change | Take their **look** (auto-zoom on the action, smoothed cursor, motion blur on fast moves, 60 fps masters) and rebuild it deterministically in HyperFrames from real captures. |
| **Animated SVG in a README** (from readme-teardown) | browser-use (123,998): "FIG 0.0" diagram, 23 KB, CSS keyframes, nine reduced-motion blocks, phone variants. Scalar (16,578): 44 KB animated mock | Hand-built SVG, CSS keyframes, system fonts | Hand-edited | Generated, not hand-edited. Phone and theme variants through `<picture>`. |

**Encoders compared.**
- **gifski** "converts video frames to GIF… using pngquant's… cross-frame palettes and temporal dithering… thousands of colors per frame". It is AGPL-3.0 (gifski README).
- **ffmpeg** palettegen offers `stats_mode` full, diff or single. paletteuse offers `dither` (default sierra2_4a, or bayer with `bayer_scale` 0–5), `diff_mode=rectangle` and `new` (one palette per frame) (`ffmpeg -h filter=palettegen|paletteuse`, 8.0.1).
- gifski gives smoother gradients. Flat UI and terminal frames need few colours, and ffmpeg with `stats_mode=diff` + `diff_mode=rectangle` is enough. The GIF is only a fallback for MIA, so **ffmpeg is the default**. gifski is an optional local tool and is never required by a gate.

**SVG size.** The generators write compact SVG themselves: integer or 1-decimal coordinates, shared `<symbol>` marks reused with `<use href="#…">`, one `<style>` block and no editor metadata. svgo (22,877★, MIT) is not needed. It is also not installed, and a minifier would break the byte-exact `--check` re-render.

---

## 3. Rules that apply to every asset

### 3.1 Source of truth and honesty
- **Recorded, not authored.** Agent text, tool names, arguments and numbers come only from a committed transcript (`docs/assets/recordings/<rec>.json`, produced by `session_recording.py capture`). Panel images come only from the Playwright walk on a demo instance. Seeded facts (dates, versions, commit subject) come from the known truths.
- The hero and the video captions put a figure on screen only if it appears in a transcript. The manifest lists each such string as a `claim` and the gate checks it (§7).
- **Prompts name their period.** Prompts such as "last month" are only allowed if the demo dates roll. Today the demo ends 2026-09-30 (demo-story §1.2), and the current site recording already failed on "last month". REC-5's "last week" needs the same decision (demo-story §6.5). Default: rewrite it as "in the week of Sep 21, 2026".
- **Labels where time or motion was rebuilt.**
  - A shortened span carries a small caption: "58 s real time, shown at 6×".
  - The video's cursor and camera moves are animation between real captured states. The cursor clicks only the element whose box the capture recorded (§4 A8).
  - The video's first card says: "Recorded on MIA's demo data: three fictional apps."
- **Fictional names.** Nothing is recorded until the demo-story §6.1 rename is decided, because real apps named SnapRecipes and Puzzle Pal exist. If the old names stay, every asset carries "fictional demo app".
- **No identity leaks.** Fixed tokens never appear (the recorder already rejects `mia_…`). The host name, user name and home path are replaced by `~/mia`. The data folder is a fresh temp path.

### 3.2 Dark / light
- README stills and figures: a `<picture>` with `(prefers-color-scheme: dark)` and a **light `<img>` fallback**. The GitHub mobile apps may always resolve to light (unverified, readme-teardown §5 row 14).
- Generated SVGs: the theme is a generator argument (`--theme light|dark`) that maps to brand tokens. No `@media (prefers-color-scheme)` inside the SVG, because GitHub chooses the theme from its own setting through `<themed-picture>` (picture probe output).
- Panel shots: light and dark from the same walk, the same state and the same crop.
- Video and social preview: dark only (ink ground). They play outside GitHub, where no theme switch exists.

### 3.3 Typography
- **SVG figures** use the system stacks from `docs/assets/brand/brand.css:28-29`. Nothing is downloaded (U-05; GitHub blocks external fonts in `<img>` SVG anyway).
- **Brand lockups** are outlines with no `<text>` (`test_brand.py`). The wordmark face follows brand-voice §5.3 (IBM Plex Sans, recommended).
  - Superseded 2026-12-21: the owner chose the nameplate (decisions.md).
- **Minimum rendered size:** ≥ 14 CSS px at the 838 px desktop column, and ≥ 14 px at 324 px on a phone through the phone variant (readme-teardown §7 B7). The generator computes this and the gate checks it from the viewBox and the smallest `font-size`.
- **Video:** text ≥ 42 px at 1080p for captions and ≥ 26 px for anything read off the UI (HyperFrames launch reference: "Text stays at least 26 px at 1080p"). Captions stay in the 80 % title-safe box.
- **Fonts in the video:** vendor IBM Plex Sans/Mono woff2 (OFL) into the HyperFrames project's `assets/fonts/` with `@font-face`. The render then never fetches from Google Fonts, and every machine gives the same pixels.
- **Panel screenshots:** the panel uses the system stack, which is Noto Sans on this machine. Record `fc-match system-ui` in the capture manifest, and capture on one designated machine (this Ubuntu host), so that a re-capture is not a font change. Swapping in a font the product does not ship would misrepresent the product, so the captures do not do it.

### 3.4 Motion and reduced motion
- **Easing:**
  - fades and positional moves use `cubic-bezier(.2,.7,.2,1)` (ease-out) at 240–400 ms;
  - camera moves in video take 0.4–0.6 s with motion blur (HyperFrames launch reference);
  - nothing bounces;
  - transcript lines fade in over 120 ms instead of today's hard `step-end`.
- **Frame 0 and the loop seam carry the full story.** No empty first frame. The hero starts on its composed still, the VHS `LoopOffset` idea. The judge flagged empty seams in h2 (`hero-judge/b-w830-t17500.png`).
- **The finding stays on screen ≥ 40 % of each loop.**
- **Reduced motion, two layers.**
  - (a) A `<picture>` source `media="(prefers-reduced-motion: reduce)"` points to the static sibling SVG (probe in §0.3). It is listed **before** the colour-scheme sources, which means one combined source per theme: `(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)`.
  - (b) The animated SVG keeps its own `@media (prefers-reduced-motion: reduce)` final-state block for hosts that open it directly.
  - GIFs are paused by GitHub for reduced-motion users ([changelog 2022-05-19](https://github.blog/changelog/2022-05-19-option-to-prevent-animated-images-from-playing-automatically/)), so frame 1 of any GIF must be the result.
  - Video never autoplays on GitHub (readme-teardown §5 row 9).
  - On the site, the `<video>` is hidden under reduced motion by a CSS media query and its poster shows instead.
- **Untested:** whether GitHub's `<themed-picture>` script handles a source whose media query combines reduced motion and colour scheme. It rewrites colour-scheme sources by the GitHub theme. Verify on the public repo on launch day, or in a public scratch repo if the owner allows (§11).

### 3.5 Alt text
- Alt text says what the viewer learns, not what the picture contains, in one or two sentences of at most 250 characters. Example: "Claude asks MIA why Snap Recipes earns less; it reads revenue, store releases, GA4 and the repo and finds a paywall bug in commit #212."
- `<title>`/`<desc>` inside each SVG carry the full transcript text (the recorder already writes the full line list into `desc`).
- The alt text lives in the manifest. The gate checks that the README `alt` equals it.

### 3.6 Files, sizes, where they live

| Location | Content | In git? |
|---|---|---|
| `docs/assets/readme/` | README SVGs and PNGs (hero variants, figures, panel stills) | yes |
| `docs/assets/recordings/` | transcripts `rec-*.json` (moved from `site/recordings/`), plus their rendered SVGs | yes |
| `docs/assets/video/demo/` | HyperFrames project (`index.html`, `compositions/`, `assets/fonts/*.woff2` OFL, `assets/shots/` copied from the capture, `captions.json`, `SPEC.md`) | yes, without the renders |
| `docs/assets/media.json` | manifest (§7.2) | yes |
| `site/public/media/` | the site's copies of the loop and poster (WebM + MP4 ≤ 3 MB total) | yes, copied by the build and checked by `site:check` like the brand copies |
| `build/media/` | renders (MP4/WebM/GIF, PNG sequences), raw stream-json | **no** (`.gitignore`) |
| GitHub release `media-<date>` / user-attachment | the 60–90 s MP4 and the X/Reddit cuts | no. The URL and sha256 are in the manifest |

The README's total budget is ≤ 2.5 MB without the video, and ≤ 400 KB above the fold (readme-teardown §8).

---

## 4. The assets, one by one

Summary table (details below):

| ID | Asset | Technique | Size | Budget | Blocked by |
|---|---|---|---|---|---|
| A1 | README hero (O-07) | Hand-built generator → animated SVG ×4 + static ×2 | 1280×720 viewBox (phone 720×960) | ≤ 64 KB raw each | REC-1, logo, palette, M08, rename |
| A2 | "Talk to your data" session | `session_recording.py` (extended) → animated SVG | 838 px wide, 16:10 window | ≤ 64 KB each | G-01…G-12, rename |
| A3 | Memory / second brain | `readme_figures.py memory` → static SVG pair from REC-2/REC-3 data | 1280×640 | ≤ 40 KB | G-11, REC-3 |
| A4 | Agent-first setup in 60 s | recorded session REC-0 → animated SVG (replaces `readme-install.svg`) | 838 px wide | ≤ 64 KB | P16.14, P16.10, C-01, C-02 |
| A5 | Human-approved write | REC-4 excerpt SVG + panel still pair; motion only in the video | 1676×~900 PNG | ≤ 250 KB per PNG | G-10, approvals redesign |
| A6 | Sources map | `readme_figures.py sources` from the connector registry + marks | 1280×~560 | ≤ 48 KB | M08, Adjust mark |
| A7 | How it works | `readme_figures.py how` static SVG | 1280×560 | ≤ 40 KB | — |
| A8 | Panel stills (light/dark) | new `panel/e2e/readme.spec.ts`, DPR 2, element crops | 1676 px wide | ≤ 250 KB each | C-05, O-04 redesign |
| A9 | Social preview | the hero's static dark frame + lockup, rendered to PNG | 1280×640 | < 1 MB (target ≤ 300 KB) | A1 |
| A10 | Demo video 60–90 s | HyperFrames project; ffmpeg variants | 1920×1080, 30 fps (60 fps optional) | ≤ 10 MB MP4 | A2–A8 sources |
| A11 | 15 s loop (X, Reddit, README, site) | HyperFrames composition `loop15` | 1280×720, 30 fps | MP4 ≤ 3 MB, GIF ≤ 5 MB | A10 |
| A12 | 20–30 s X cut (launch-playbook) | HyperFrames composition `x25` | 1280×720 | ≤ 8 MB | A10 |
| A13 | Site hero | A1 SVG + optional A11 `<video>`, self-hosted | as A1 / A11 | as A1 / A11 | A1, A11, M02 |
| A14 | Product Hunt kit (optional) | stills from A8/A10, thumbnail from A11 | 1270×760; 240×240 | ≤ 2 MB thumb | A10 |

### A1. README hero (O-07)
- **Purpose.** In 5 seconds, the hero shows the whole system working on one question:
  - real source marks → MIA, which watches them;
  - one MCP channel → the agent (Claude and Codex marks with names);
  - the question → the agent reads revenue, releases, GA4 and the repo → a finding that names a file.
- **Technique and why.**
  - A **hand-built generator**, `infra/scripts/readme_hero.py` (stdlib Python, like `session_recording.py`). It reads a small spec `docs/assets/readme/hero.json`: layout, source list, agent list, beats and timings. It pulls the question, the evidence chips and the finding line **from the REC-1 transcript** by step index, plus the known truths for dates and versions.
  - It writes CSS-keyframe SVGs. Animated SVG is the only README format that autoplays, stays sharp at any DPR and stays small (readme-teardown §8).
  - Generating instead of hand-editing keeps the chips equal to the recording, and lets a demo-data change regenerate the hero instead of leaving it stale.
  - Base design: judge recommendation h1 with the grafts (the round-1 hero judge).
  - **Correction:** the judge's chip values are not the demo story. Chips come from REC-1:
    - Android trial starts per install, before → after;
    - trial→paid flat;
    - Play 4.12.0 at 20 % on Aug 18;
    - `paywall: preselect the annual trial plan (#212)`;
    - `src/paywall/usePaywallPackages.ts`.
- **Source of truth.**
  - REC-1 transcript.
  - `panel/src/sources/marks/*.svg`, inlined as `<symbol>`. Adjust has no mark yet, so it is left out or added before launch, never shown as a letter tile.
  - Agent marks are added only after M08 and each vendor's brand rules are cleared. Until then, use the names in text.
- **Dimensions.** Desktop viewBox 1280×720, shown at `width="838"` (scale 0.655, so a 22-unit font renders at 14.4 px). Phone variant 720×960 at 324 px (scale 0.45, so the minimum font is 32 units), with the 6 most common sources and the question and finding only.
- **Loop.** 18 s:
  - 0–1.5 s: question visible (the composed still is frame 0);
  - 1.5–8 s: sources light up as they are read;
  - 8–17 s: finding;
  - 17–18 s: crossfade back to frame 0.
- **Byte budget.** ≤ 64 KB raw per variant (candidates were 48–59 KB raw, about 19–21 KB gzip).
- **Dark/light.** Generator `--theme`. Palette A tokens if the owner picks A (brand-voice §5.1); amber appears on light grounds only inside ink tiles (1.93:1 on paper).
- **Reduced motion.** `hero-static-{light,dark}.svg` = the final composed frame with all evidence rows (the judge found h3's static frame dropped them).
- **Alt.** "MIA pulls ad, revenue, store and analytics data and your repo onto your server; your agent asks why Snap Recipes earns less and finds a paywall bug in commit #212." (rewritten from REC-1 after recording)
- **Files.**
  - `docs/assets/readme/hero-{light,dark}.svg`, `hero-phone-{light,dark}.svg`, `hero-static-{light,dark}.svg`.
  - Markup, in this order: reduced+dark, reduced, phone+dark (`(max-width: 600px) and (prefers-color-scheme: dark)`), phone, dark, then the light `<img>`.
- **Regenerate.** `python3 infra/scripts/readme_hero.py render --all`. Check: `readme_hero.py --check` (the bytes equal a fresh render, minimum font size, no external refs, claims ⊂ REC-1).

### A2. "Talk to your data" sessions (REC-1, REC-5, REC-6)
- **Purpose.** Show a real session: the prompt, each MIA tool call with its provenance line, and the answer.
- **Technique.** Extend `infra/scripts/session_recording.py`. These are the R-items from demo-story §5, plus four new ones:
  - **R-01** `--name` for several recordings; `--check` covers all of them.
  - **R-02** a capture script: fresh data folder → `mia demo` → `mia rebuild-warehouse` → server via `t3-resource` → token → `claude -p … --output-format stream-json --verbose` with a pinned model and MCP config. Each line is timestamped.
  - **R-03 (new)** `--theme light|dark` from brand tokens. Today `COLORS` is hard-coded dark (`:47-48`).
  - **R-04 (new)** a fixed window of 838×524 CSS px (16:10) in which lines scroll up through a `translateY` keyframe per line, instead of a canvas that grows to 932 px. An agg-style **idle cap** of 1.5 s per wait (the real gap is printed in dim text: "· 9.9 s"), and a **last-frame hold** of 6 s (today `HOLD = 8.0`).
  - **R-05 (new)** a 120 ms fade instead of hard `step-end`. The answer prints at an even line pace (today `LINE_STEP` 0.08 s; keep it).
  - **R-06 (new)** the phone fallback. A `(max-width: 600px)` `<picture>` source shows `rec-1-card-{theme}.svg`, a static card with the prompt and the first 6 answer lines at 32 units in a 720-wide viewBox. A terminal transcript cannot be legible at 324 px.
- **Why SVG and not agg or VHS.** The source is Claude Code's stream-json, not a TTY. A TTY recording would add the client's UI chrome and version churn, while the transcript keeps only what MIA did. SVG text stays sharp and searchable.
- **Dimensions and budget.** 838 px wide. ≤ 64 KB each (the cap is set per recording, as demo-story §5 allows); today's recording is 14,411 B.
- **Alt.** Summarises the question and the finding, from the manifest.
- **Files.** `docs/assets/recordings/rec-1.json`, `docs/assets/readme/rec-1-{light,dark}.svg`, `rec-1-card-{light,dark}.svg`. The site copy goes to `site/public/recordings/`, checked by `site:check`.
- **Regenerate.**
  - `python3 infra/scripts/session_recording.py record --name rec-1` (needs a server; dev only; writes `build/media/streams/rec-1.jsonl` and the transcript).
  - `session_recording.py render --name rec-1 --theme light|dark`.
  - `session_recording.py --check`.

### A3. Memory / second brain (O-02)
- **Purpose.** Show the before/after that demo-story §3 designed. Left: the brief that conversation 2 receives (overview, note index, runlog line). Right: the agent's first turn, which starts from the remembered decision.
- **Technique.**
  - `infra/scripts/readme_figures.py memory` writes a static SVG pair. The data comes from REC-3: the `project_overview` tool result is saved next to the transcript as `rec-3.brief.txt` at capture time, and the agent's first text block comes from the transcript.
  - A static figure fits better than an animation, because the point is a comparison.
  - It is paired with one A8 panel still of the Memory tab with a note open (not the empty right pane of today's capture).
- **Size and budget.** 1280×640 viewBox at 838; ≤ 40 KB. Light and dark.
- **Alt.** "Conversation 2 opens with the notes conversation 1 wrote: the agent recalls the decision to hold Android spend and checks whether the paywall fix shipped."
- **Regenerate.** `readme_figures.py memory --theme light|dark`; `readme_figures.py --check`.

### A4. Agent-first setup in 60 seconds (O-01)
- **Purpose.** Prove the zero-to-first-answer path over MCP only.
- **Technique.**
  - REC-0 recorded with the same recorder: `docker run …` output (a real shell capture, stored as transcript steps of kind `shell`, a new kind), then `claude mcp add …`, then the agent calling `setup_status` → `project_create` → `connection_create` → `connection_credential_link`, then the human page (one A8 still of `/connect/<id>` with the credential motif "saved · never shown again"), then the first answer.
  - A real clock is printed in the window header, "00:00 → 00:5x", from the recorded `t`. Any compression is labelled.
- **Blocked by** P16.14 (setup token), P16.10, C-01 (published image) and C-02 (credential link on loopback). Until then, keep `docs/assets/readme-install.svg` and update it to the true current path. The Quickstart must stay honest (readme-teardown §6 row 4).
- **Budget** ≤ 64 KB; light and dark; static sibling.

### A5. Human-approved write
- **Purpose.** Show that the agent proposes and the human approves on MIA's page, and that MIA reads the result back.
- **Technique.**
  - In the README: two stills. (1) A REC-4 excerpt SVG ending at "Approve it on MIA's Approvals page". (2) An A8 panel pair of the proposal page, with Approve visible and then "Applied · read back" (two crops, light/dark).
  - Motion (the click) lives in the video only. A GIF of a UI click is the most expensive and least legible option (§6.2).
- **Blocked by** G-10 (demo sandbox ad accounts). Until then, the README shows the proposal with the label "needs a real ad account" (demo-story S2). The Approvals redesign comes from O-04.
- **Budget** ≤ 250 KB per PNG.

### A6. Sources map
- **Purpose.** Show every source with its real mark and an honest status: "verified on a real account" or "built from vendor docs".
- **Technique.** `readme_figures.py sources` reads the connector registry (`backend/mia/connectors/*/connector.yaml`) for the names and categories and a status table in `docs/assets/readme/sources-status.json`. It inlines the marks from `panel/src/sources/marks/`. The diagnosis §2 lists which sources are verified.
- **Freshness.** The check fails when a connector is added or removed and the figure was not regenerated.
- **Blocked by** M08 (logo use) and the missing Adjust mark.
- **Budget** ≤ 48 KB; light and dark; static (no motion).

### A7. How it works
- **Purpose.** One diagram:
  - sources → raw pulls (write-once Parquet) → warehouse generations (DuckDB) → one MCP server (every answer with provenance) → any agent;
  - a return path: proposal → human approval → write → read-back;
  - three one-line rules: MIA does not compute metrics; provenance on every answer; writes need your approval.
- **Technique.** `readme_figures.py how`, labelled boxes as `<text>` with the system stack, in the "Fig. 2" caption style (brand-voice §6). Static.
- **Budget** ≤ 40 KB.

### A8. Panel stills (light/dark pairs)
- **Purpose.** Show the real product UI, one task per image (the Dify pattern, readme-teardown §3.6).
- **Technique.** A new spec, `panel/e2e/readme.spec.ts`, enabled with `MIA_CAPTURE=readme` (`pnpm capture:readme`). It reuses the demo instance on port 4176 and the C-05-fixed harness, and adds:
  - viewport 1280×800 at **DPR 2**, so the 1676 px output fits the 838 px column at 2× (the current harness runs at DPR 1, `playwright.config.ts:103`);
  - `page.clock.install({ time: <fixed> })` so every "x minutes ago" is stable;
  - `screenshot({ animations: "disabled", caret: "hide", scale: "device" })`;
  - element or clip crops, never a full page;
  - for every click target used by the video, its `boundingBox()` saved into `build/media/shots/manifest.json`. A10's cursor then clicks the real button position.
- **Shot list** (after the O-04 redesign; capture "before" images now for the design round):
  1. Projects / overview with freshness and agent activity (C-04).
  2. Memory tab with `android-paywall-preselect` open.
  3. Approvals proposal, then applied.
  4. Agents page "connect your agent".
  5. `/connect/<id>` credential page.
  6. Data explorer showing one table's provenance.
- **Post-process.**
  - PNG palette quantisation with `sharp` (already a site dependency, `site/package.json:19`): `png({ palette: true, quality: 90, effort: 10 })`. Keep the result only if a decoded diff against the original is ≤ 1 % of pixels (a visual check, recorded in the manifest).
  - Fallback: plain PNG with zlib level 9.
- **Budget** ≤ 250 KB each, at most 6 in the README.
- **Alt.** One task sentence each.
- **Regenerate.** `pnpm -C panel capture:readme`, then `python3 infra/scripts/media.py stills` (copies, quantises, updates the manifest hashes).

### A9. Social preview
- 1280×640 PNG, < 1 MB, at least 640×320 (GitHub docs, readme-teardown §5 row 12).
- **Technique.** `readme_figures.py social` composes the hero's static dark frame (desktop layout, cropped to 2:1), the lockup and one line of copy. It is rendered with the repo's Playwright: the round's Playwright render script, moved to `infra/scripts/render_png.mjs`. Target ≤ 300 KB.
- **Upload.** The owner uploads it in the repo settings: a manual item, since it changes a public-facing setting.
- **File.** `docs/assets/readme/social-preview.png`.

### A10. Demo video, 60–90 s (storyboard in §8)
- **Technique.** A HyperFrames project in `docs/assets/video/demo/`:
  - one sub-composition per shot;
  - captions as `data-var-text` variables from `captions.json`;
  - real UI from the A8 PNGs, shown at 1.6–2× and punched in;
  - agent sessions re-typeset in HTML **from the same transcript JSON**, with a small loader that reads `docs/assets/recordings/rec-*.json` at build time and writes them into the composition;
  - a cursor drawn in the composition that moves to recorded boxes only;
  - the end card performed per the launch reference.
- **Why HyperFrames.** See §2. It is deterministic, editable by the owner in its desktop app, and free under Apache-2.0.
- **Master and outputs.**
  - Master: 1920×1080, 30 fps, `--quality delivery`.
  - Delivery: `ffmpeg … -c:v libx264 -preset slow -crf 20 -pix_fmt yuv420p -movflags +faststart` (CRF 20, as VHS uses), ≤ 10 MB for the GitHub free-plan attachment (the org plan is unknown).
  - Plus `-c:v libvpx-vp9 -crf 34 -b:v 0` WebM for the site.
  - Silent by default: no voice-over (brief). Music is optional and an owner decision. HyperFrames suggests sound for films over 15 s, but captions carry this one.
- **Dark only.** Captions are burned in, and `captions.vtt` is written too for the site player.
- **Reduced motion.** The site shows the poster. GitHub never autoplays.
- **Regenerate.**
  - `HYPERFRAMES_NO_TELEMETRY=1 npx --yes hyperframes@0.10.46 check docs/assets/video/demo --json`
  - `… render docs/assets/video/demo --quality delivery -o build/media/demo-master.mp4`
  - `python3 infra/scripts/media.py encode demo`
  - Wrapped as `python3 infra/scripts/media.py video`.
  - The tool version is pinned in the manifest. Telemetry is off because MIA's own promise is "no telemetry" (U-05). It does not legally bind a build tool, but the project should not phone home when it builds itself.

### A11. 15 s loop (X, Reddit, README "see it work", site)
- **Content.** Question → 4 tool calls → the finding card, seamless: the last frame equals the first. It is a second composition `loop15` that reuses the A10 scenes.
- **Outputs.**
  - MP4 1280×720 at 30 fps, no audio, ≤ 3 MB.
  - WebM VP9 for the site.
  - A GIF fallback at 960×540, 15 fps, ≤ 225 frames, ≤ 5 MB. This fits X's simple-upload limit (X API: GIF ≤ 15 MB chunked / 5 MB simple, ≤ 1280×1080, ≤ 350 frames; [docs.x.com best practices](https://docs.x.com/x-api/media/quickstart/best-practices)). It is used only where video is not possible.
- **X video limits** (same source): ≤ 1280×1024, ≤ 60 fps, H.264 High, yuv420p, progressive, no open GOP; audio AAC-LC if any.
- **Reddit:** 1 GB / 15 min / MP4 per third-party pages only. The Reddit help centre was not reachable, so these are **unverified**.

### A12. 20–30 s X cut
- From launch-playbook §5: one continuous result. Composition `x25`, 1280×720 (the API limit is 1280×1024; the web upload took 1920×1080 in the Blender case).

### A13. Site hero
- **Content.** The A1 SVG inline as `<img>` (same files). Below it, optionally, the A11 `<video autoplay muted loop playsinline poster>` from `site/public/media/`.
- **Self-hosted only.** No YouTube embed: the site's `site:check` already refuses third-party scripts, and U-05 intent applies. This conflicts with launch-playbook §5 ("Host on YouTube for … the site"). Keep YouTube as a link only.
- **Reduced motion.** A media query hides the video and shows the poster.

### A14. Product Hunt kit (optional)
- Gallery 1270×760 stills from A8/A10 frames. A 240×240 animated thumbnail ≤ 2 MB from A11 (`palettegen stats_mode=diff`).
- Specs from launch-playbook §5.

---

## 5. C-05: fix the capture pipeline (test-only change)

**Root cause (verified).**
- `ProviderDialog.testAndSave` posts the typed key to `POST /api/sources/{source}/connect` (`panel/src/sources/provider-dialog.tsx:639-650`).
- The backend handler `test_and_save` calls `connector.test_connection(values)` before saving (`backend/mia/panel_api/sources.py:360`). That is the real RevenueCat API, so it returned HTTP 401 with the fixture key `sk_capturefixture0001` (`capture.spec.ts:40`).
- `fakeProviderApi` intercepts only `POST /api/sources/{source}/connections`, `POST /api/connections/{id}/test` and `…/discover` (`capture.spec.ts:205-235`), so `/connect` went through.

**Fix**, in `panel/e2e/capture.spec.ts` only:
1. In `fakeProviderApi`, handle `POST /api/sources/:source/connect`:
   - read `request.postDataJSON()`;
   - for a new connection, call the backend's no-test create with `route.fetch({ url: "<origin>/api/sources/<source>/connections", method: "POST", postData: JSON.stringify({ display_name, values, project_id }) })`. The original request's cookies and `X-CSRF-Token` header are kept by `route.fetch`;
   - for a key replacement (`connection_id`), call `PUT /api/connections/<id>/credential` with `{ values }` (the route `save()` uses, `provider-dialog.tsx:611`);
   - add the id to `fake.sources` and `fake.tested`;
   - fulfil with `{ ok: true, message: "Reached 1 RevenueCat project.", error: null, connection_id }`, the `TestAndSaveResult` shape (`sources.py:415-417`).
2. Add a **tripwire**: any `POST` whose path matches `/api/sources/[^/]+/connect$`, `/api/connections/[^/]+/(test|discover|live)` or another provider-bound panel route that the fake did not handle → `route.abort()` and fail the walk with "this step would call a provider: <path>". A later UI change can then never silently reach the internet again.
3. Regression first (CLAUDE.md rule): a small `panel/e2e/capture-offline.spec.ts`, run under `MIA_CAPTURE=1`, drives only the RevenueCat connect step. With the old fake it must fail at the tripwire (red); with the fix it passes.

**Optional backend guard (a separate task, not in this fix).** Process-level isolation is not available on this host (`unshare -rn` refused). A dev-only "offline" setting for `connectors/base/http.py` would close the gap for any future step, but it touches the U-05 egress path and needs a task with `egress:test`. Recorded as a proposal, not part of C-05.

**Status:** NOT RUN. The rules of this research round forbid starting servers and changing app or test code.

---

## 6. Encoding and rendering recipes

### 6.1 Commands (`media.py` wraps them; ffmpeg from `PATH` or `$FFMPEG`)

```sh
# master → MP4 for GitHub / X (CRF 20 like VHS; faststart for web playback)
ffmpeg -i demo-master.mp4 -c:v libx264 -preset slow -crf 20 -profile:v high -pix_fmt yuv420p \
       -movflags +faststart -an demo.mp4
# site WebM
ffmpeg -i loop15.mp4 -c:v libvpx-vp9 -crf 34 -b:v 0 -row-mt 1 -an loop15.webm
# GIF fallback: palette from changed areas only, rectangle diff, ordered dither (stable, compresses well on flat UI)
ffmpeg -i loop15.mp4 -vf "fps=15,scale=960:-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle" -loop 0 loop15.gif
# poster = first frame (which must be the result, §3.4)
ffmpeg -i loop15.mp4 -frames:v 1 -q:v 2 loop15-poster.jpg
```

### 6.2 Measured on this machine (5.4 s, 30 fps, 1200×752, two light demo captures with a 0.6 s fade; `raw/media-plan/encode/`)

| Encoding | Bytes |
|---|---|
| H.264 CRF 20, preset slow | 275,100 |
| H.264 CRF 26, `-tune stillimage` | 179,472 |
| VP9 CRF 34 | 205,501 |
| AV1 (SVT) CRF 38 | 118,059 |
| animated WebP q70, 15 fps | 292,234 |
| GIF 15 fps, palettegen full + sierra2_4a | 920,380 |
| GIF 15 fps, palettegen diff + bayer 5 + rectangle | 959,540 |

GIF costs 3–8× more than the video formats for the same content, even at half the frame rate. A scrolling or typing scene would widen the gap. AV1 is smallest, but X's documented codec is H.264 High, so AV1 is at most a site option.

### 6.3 Quality checklist (every asset passes it before it merges)

**Content and truth**
1. Every figure, tool name, path and date on screen is in the source transcript, capture or truths. The manifest lists it as a claim, and `media:check` is green.
2. The prompt names its period. The answer does not refuse the question.
3. Demo names are the renamed fictional ones, or "fictional demo app" is visible.
4. No token, host name, home path or real account id. Only `.invalid` e-mails.
5. No banned brand words or props (brand-voice §4.4, §6). No real-agency reference anywhere.

**Legibility**
6. ≥ 14 CSS px text at 838 px and on the phone variant at 324 px. Video captions ≥ 42 px at 1080p and UI text ≥ 26 px after punch-in.
7. Contrast ≥ 4.5:1 for text, both themes. Amber on paper only as amber-700 or inside ink tiles.
8. Tabular figures in every number column (brand-voice §5.2).

**Motion**
9. Frame 0 and the loop seam show the result. No blank first frame. The finding is on screen ≥ 40 % of the loop.
10. Ease-out 240–400 ms for UI moves, 0.4–0.6 s camera moves with motion blur. No bounce, no typewriter longer than 1 s, no glitch or scan-line effects.
11. Waits capped at 1.5 s with the real time printed. Time compression is labelled.
12. A cursor appears only in video, moves to recorded boxes, clicks once, and the next real state follows on the same frame.
13. 30 fps for UI and 60 fps only if the master has fast camera moves. GIF at 15 fps.

**Format**
14. A `<picture>` with reduced-motion and theme sources, phone source where text is involved, and a light `<img>` fallback.
15. SVG is self-contained: no script, `foreignObject`, external `href`, `@import` or `url(http`. `<title>`/`<desc>` present. SPDX comment. Generator header.
16. Within the byte budget. README fold ≤ 400 KB.
17. Video: H.264 High, yuv420p, `+faststart`, ≤ 10 MB for GitHub, checked with ffprobe for duration and dimensions.
18. Alt text from the manifest, one or two sentences, outcome first.

**Freshness**
19. A one-command regeneration exists and was run. The manifest input hashes match (§7).

---

## 7. One command to regenerate, one gate to stop drift

### 7.1 Commands

| Command | What it does | Needs |
|---|---|---|
| `python3 infra/scripts/media.py record <rec-id>` | Fresh demo instance (through `t3-resource`), pinned client/model/MCP config, stream-json capture → transcript (+ `rec-3.brief.txt`). Never commits the raw stream | Server, agent CLI and API key (dev box only) |
| `pnpm -C panel capture:readme` | A8 stills + click boxes + `fc-match` record | Two local instances (existing harness) |
| `python3 infra/scripts/media.py build` | Every generated SVG (hero, recordings, figures), stills post-processing, social PNG, manifest hashes | Python, Node/Playwright for the PNG |
| `python3 infra/scripts/media.py video` | HyperFrames check + render (pinned version, telemetry off) + ffmpeg variants into `build/media/` | Chromium, ffmpeg |
| `infra/scripts/gate media:check` | The freshness and quality gate (below) | Python only, no server, < 5 s |

"Regenerate everything" = `record` (only when the demo or the product changed) → `capture:readme` → `build` → `video`.

### 7.2 Manifest `docs/assets/media.json` (one entry per asset)

```json
{"id": "hero", "files": {"light": "docs/assets/readme/hero-light.svg", "dark": "…", "phone-light": "…",
  "phone-dark": "…", "static-light": "…", "static-dark": "…"},
 "generator": "infra/scripts/readme_hero.py render --all",
 "inputs": {"docs/assets/readme/hero.json": "sha256:…", "docs/assets/recordings/rec-1.json": "sha256:…",
            "panel/src/sources/marks/*.svg": "sha256:…"},
 "truths_version": 4, "demo_hash": "sha256 of backend/mia/demo/**",
 "claims": ["paywall: preselect the annual trial plan (#212)", "src/paywall/usePaywallPackages.ts", "…"],
 "budget_bytes": 65536, "min_font_px": {"desktop": 14, "phone": 14},
 "alt": "MIA pulls …", "readme": true}
```

Video entries add `release_url`, `sha256` of the delivered file, `tool: "hyperframes@0.10.46"`, `duration_s` and `size`.

### 7.3 `media:check` rules (K1 when `docs/assets/**`, `README.md`, `site/src/content/docs/index.mdx`, `infra/scripts/{session_recording,readme_hero,readme_figures,media}.py`, `panel/src/**` or `backend/mia/demo/**` change; always in K2)
1. **Coverage.** Every image the README or the site landing references is in the manifest, and every manifest file exists.
2. **Re-render equality.** Generated SVGs equal a fresh render of their inputs. This extends today's `session_recording.py --check`.
3. **Input drift.**
   - If any `inputs` hash differs from its file, the asset is stale and the gate fails with the command to run.
   - Screenshots hash the panel route folders and tokens they show (`panel/src/<area>/**`, `panel/src/index.css`, `docs/assets/brand/brand.css`, the spec). In K1 a mismatch is a warning, so a CSS fix does not block on a server run. In K2 and before release it is an error.
4. **Demo drift.** If `demo_hash` or `truths_version` changed, every recording and every claim-carrying asset fails until re-recorded. This is what prevents the "no data for October" class of failure.
5. **Claims.** Each `claims` string appears verbatim in its transcript (or truths), and in the hero/figure SVG text or the video `captions.json`.
6. **Budgets and geometry.**
   - bytes;
   - PNG width and height from IHDR;
   - SVG viewBox;
   - smallest `font-size` × (display width ÷ viewBox width) ≥ `min_font_px`;
   - (K2) ffprobe duration, size, codec and pix_fmt of the video files in `build/media/`, when present.
7. **Self-contained SVG.** Same regex as `session_recording.py:229`, extended to allow internal `href="#…"` only. Each animated SVG has a reduced-motion block and a static sibling.
8. **README markup.**
   - each animated asset sits in a `<picture>` with a `prefers-reduced-motion` source;
   - each themed asset has a dark source and a light `<img>`;
   - `alt` equals the manifest;
   - no `<video>` tag;
   - no external image hosts.
9. **Hygiene.**
   - no `mia_` tokens;
   - no absolute home-directory paths;
   - no non-demo project names (allow-list from `identity.py`);
   - the brand banned-word list (brand-voice §4.4) in visible SVG text and captions.
10. **Tool names.** Every tool in a transcript exists in the MCP tool reference (already checked today).

`docs/development/commands.md` gets a `media:check` row, and `verify.sh` routes the paths above to it (the same pattern as `site:check`, `verify.sh:205-207`).

---

## 8. Storyboard: demo video, 90 s (60 s cut marked ✂)

The arc is the main demo story (demo-story §1, §3, S2): open on the result, then show how it was found. No voice-over. Every caption is at most 2 lines, ≥ 42 px, inside the title-safe box. `{…}` = value taken from the named recording at build time, never typed by hand. Shots marked "needs" depend on the blockers in §10.

| # | Time | Shot | On screen (real source) | Caption (on-screen text) |
|---|---|---|---|---|
| 1 | 0:00–0:05 | Cold open on the result | REC-2's finding card at 2×: "{android trial starts before → after}" and the file `src/paywall/usePaywallPackages.ts` | **"Your agent found why Snap Recipes earns less. In your own data."** small: "Recorded on MIA's demo data: three fictional apps." |
| 2 | 0:05–0:12 | Where the data lives | A6 sources map animating in: marks → MIA on "your server" → one MCP line → agent marks (needs M08) | **"Ads, revenue, stores, analytics and your repo, on your own server."** |
| 3 ✂ | 0:12–0:22 | Setup by the agent (needs P16.14/P16.10/C-02) | REC-0: `docker run …` (real output), `claude mcp add …`, agent calls `project_create` → `connection_credential_link` → A8 still of `/connect/<id>` with "saved · never shown again". Header clock "00:00 → {00:5x}" | **"Install, then let your agent set it up."** · **"Keys go into MIA's page, never through the chat."** · small: "{58} s real time, shown at 6×" |
| 4 | 0:22–0:26 | Demo data | Terminal: the `mia demo` summary lines (demo-story §4 print) | **"No accounts yet? Try it on demo data."** |
| 5 | 0:26–0:31 | The question | Agent window (REC-2), prompt line appears at once (no typewriter) | **"Why is Snap Recipes earning less than my other apps?"** |
| 6 | 0:31–0:37 | Evidence 1: revenue | Punch-in on the `sql_query` line + provenance, then the answer's revenue-per-install sentence | **"MIA serves the raw rows, with where they came from. Your agent does the math."** |
| 7 | 0:37–0:42 | Evidence 2: what changed | `sql_query` on `hist.app_builds`: Play 4.12.0 · 20 % · {2026-08-18} → 100 % · {2026-08-21} | **"Google Play rolled out 4.12.0 the same week."** |
| 8 | 0:42–0:47 | Evidence 3: where it breaks | GA4 `events_daily` result: `purchase_start / paywall_cta_tap` {0.82} → {0.30} on Android 4.12.x; iOS unchanged | **"Users still tap "Start free trial". Nothing happens on Android."** |
| 9 | 0:47–0:54 | Evidence 4: the code | `repo_log path=src/paywall` → "paywall: preselect the annual trial plan (#212)" {2026-08-11}; `repo_read` highlights the `TRIAL_PRODUCT_ID` line and `if (!selected) return;` | **"It reads the commit that shipped in 4.12.0, and the line that breaks it."** |
| 10 | 0:54–0:60 | Answer and fix | Answer paragraph (first 4 lines) + the suggested change (`packageType` / `offering.annual`) as text in the chat | **"A cause with a file name, and a fix. MIA never writes to your repo."** |
| 11 | 1:00–1:10 | Memory | `memory_write` ×3 and `memory_log` lines → A8 Memory tab with `android-paywall-preselect` open → cut to REC-3: "On {Dec 22} you decided to hold Android spend…" | **"It remembers: notes, decisions and a log of each conversation, per app."** · small: "Export as an Obsidian vault." |
| 12 ✂ | 1:10–1:21 | Approval (needs G-10) | REC-4: `actions_propose` set_status paused → A8 Approvals proposal; cursor clicks **Approve** (recorded box) → "Applied · read back" | **"Ad changes need your approval, one action at a time."** · small: "Demo sandbox account." |
| 13 | 1:21–1:26 | Trust line | Four plain lines on ink, real agent marks (needs M08) | **"Self-hosted. Open source (AGPL-3.0). No telemetry. Any MCP client."** |
| 14 | 1:26–1:30 | End card | Lockup performed in (launch reference: centred, 15–30 % of the width), then the repo URL and the start command | **"github.com/BubiApps-LTD/mia"** |

**60 s cut:** drop shots 3 and 12, and shorten 11 to 6 s. The 15 s loop (A11) is shots 5 → 9 → 10, compressed: question 0–2 s, four evidence lines 2–9 s, finding 9–15 s, ending on the opening frame. The 25 s X cut (A12) is shots 1, 5–10 and 14.

**Values on screen** (`{…}`) are filled from REC-0, REC-2, REC-3 and REC-4 at build time. If a value is missing, the build fails instead of showing a placeholder. This is the same claims mechanism as §7.3.5.

**Regeneration of the video, end to end:**
1. `media.py record rec-0 rec-2 rec-3 rec-4`
2. `pnpm -C panel capture:readme`
3. `media.py build`
4. `media.py video` (→ `build/media/demo-90s.mp4`, `demo-60s.mp4`, `loop15.{mp4,webm,gif}`, `x25.mp4`, posters)
5. `gate media:check`
6. The owner uploads to a release or as a user-attachment, and `media.py publish --url …` writes the URL and sha256 into the manifest.

---

## 9. Who uses which asset (README skeleton from readme-teardown §6)

| README section | Asset |
|---|---|
| Header + hero | A1 (+ caption from REC-1) |
| Talk to your data | 2 prompt blocks + A2 (REC-1); use-case list with REC-6 still |
| Your agent's memory | A3 + A8 Memory still |
| Quickstart (agent-first) | A4 (or the updated install SVG until A4 is unblocked) |
| How it works | A7 |
| Sources | A6 |
| Safe by design | A5 stills |
| See it work (below the fold) | A10 as a user-attachment MP4 (bare URL line), poster from the A11 first frame |
| Repo settings | A9 social preview |

---

## 10. Order of work and dependencies

| Step | Work | Unblocked by |
|---|---|---|
| 1 | C-05 fix + tripwire test (§5) | nothing: start now |
| 2 | `media.json` + `media:check` (with today's two assets as the first entries) | nothing |
| 3 | Recorder R-01…R-06 (themes, window, phone card, fades) | nothing |
| 4 | `readme_hero.py` / `readme_figures.py` generators, run against a draft REC-1 fixture | logo and palette decision (brand-voice §5) for the final colours |
| 5 | Panel redesign (O-04), then A8 stills | design round; capture "before" images after step 1 |
| 6 | Demo generator G-01…G-12 | owner decisions: rename (demo-story §6.1), G-10 |
| 7 | Record REC-1…REC-6, render A1–A3, A5–A7 | step 6 |
| 8 | Agent-first setup → REC-0 → A4 | P16.14, P16.10, C-01, C-02 (owner decisions M31–M33) |
| 9 | Video A10–A12, site A13, social A9 | steps 5, 7, M08 (logo use), M02 (domain) for the site |

Owner decisions this plan needs:
1. Demo app rename (or the "fictional demo app" label).
2. M08, the use of provider and agent marks.
3. Music in the 90 s film: default **none**.
4. Where the MP4 lives: default a GitHub release asset plus a README user-attachment.
5. Whether a public scratch repo may be used to test `<themed-picture>` with reduced-motion sources before launch: default **no**; test on launch day instead.

---

## 11. Unknowns (not verified here)
- How GitHub's `<themed-picture>` script treats a `<source>` whose media query combines `prefers-reduced-motion` and `prefers-color-scheme`. The sanitizer keeps it, but the runtime switching was not tested on github.com, because the repo is private.
- Whether a real OS "reduce motion" setting (not Playwright emulation) reaches an SVG inside `<img>` in Safari or Firefox. Only Chromium emulation was tested.
- Whether raw.githubusercontent serves SVG gzip-compressed. The header probe of a README showed no `content-encoding`; SVG was not probed.
- BubiApps-LTD's GitHub plan, which decides whether video attachments may be 10 MB or 100 MB.
- Reddit's official video and GIF limits. The help centre was not reached; only third-party pages were seen.
- The HyperFrames render time and output size for this film. No render was run in this round, because a render starts a local Chromium render server and the round forbids servers.
- macOS and Windows font metrics for the system-stack SVG text. Only Linux (Noto) was rendered.

---

## Sources (fetched 2026-12-21)
- charmbracelet/vhs README, `vhs.go`, `ffmpeg.go` (raw.githubusercontent.com, copies in `raw/media-plan/sources/vhs-*`); charmbracelet/vhs-action README.
- asciinema/agg README and [agg usage docs](https://docs.asciinema.org/manual/agg/usage/).
- ImageOptim/gifski README (`raw/media-plan/sources/gifski-README.md`).
- remotion-dev/remotion `LICENSE.md`; [Remotion encoding docs](https://www.remotion.dev/docs/encoding).
- simonw/shot-scraper README; Playwright 1.64.1 type definitions (`panel/node_modules/.pnpm/node_modules/playwright-core/types/types.d.ts:11623,13652-13658`).
- [Screen Studio](https://screen.studio/); CapSoftware/Cap README.
- [X API media best practices](https://docs.x.com/x-api/media/quickstart/best-practices).
- GitHub Markdown API render of `raw/media-plan/probes/picture-probe.md` (authenticated `gh api markdown`, read-only) → `picture-probe.out.html`.
- [GitHub changelog 2022-05-19, animated images](https://github.blog/changelog/2022-05-19-option-to-prevent-animated-images-from-playing-automatically/).
- Repo metadata from api.github.com (`raw/media-plan/api/*.json`).
- HyperFrames skill docs: the HyperFrames skill `SKILL.md`, `references/types/launch.md`, `references/format.md`; the HyperFrames CLI skill `SKILL.md`, `references/preview-render.md`, `references/upgrade-info-misc.md`.

Raw material (git-ignored):
- `raw/media-plan/probes/`: reduced-motion probe page, SVGs, PNGs, script output
- `raw/media-plan/renders/`: current recording at 838 and 324 px, install SVG at 324 px
- `raw/media-plan/encode/`: GIF, MP4, WebM, AV1 and WebP probe files and frames; the 218 MB intermediate was deleted
- `raw/media-plan/sources/`, `raw/media-plan/api/`
