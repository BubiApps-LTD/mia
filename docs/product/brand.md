# Brand guidelines

> Last updated: 2026-12-25 — P25.10 (the sidebar keeps the nameplate, M43); 2026-12-23 — P23.04 · Decision: [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md) · Sources: [brand voice](../research/public-readiness-2026-12/brand-voice.md), [legal research](../research/public-readiness-2026-12/legal-brand.md), [P23 tasks](public-readiness-demo-brand-tasks.md)

One page for every contributor and agent that writes copy, draws a visual or adds a file: how to use the name, the nameplate, the colours, the type, the voice and the source marks. The decisions behind it are in [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md); the files are in [`docs/assets/brand/`](../assets/brand/) and how they are built and used is in [launch](launch.md#brand).

## Name

- Prose writes **MIA**. The first use on a page is "MIA (Mobile Intelligence Agent)"; after that, "MIA".
- Prose never writes "M.I.A" or "M.I.A.". The dotted form `M.I.A` (two stops, no trailing stop) exists only inside the drawn nameplate.
- The main line is "Talk to your app data." The role line is "MIA collects. Your agent analyzes. You decide." (US spelling, "analyzes").
- The bare name "MIA" is never filed or used alone as a mark: it always travels with "Mobile Intelligence Agent" (the clearance search is manual item M09).

## Nameplate

- **The mark** is the nameplate: the letters `M.I.A` in heavy condensed capitals with two stops on the baseline, the caption `MOBILE INTELLIGENCE AGENT` beneath at the width of the letters, inside a double-ruled rectangle. All bone: paper on an ink plate, or ink on a light ground. The logo holds no brass.
- **Files** (all built by `infra/scripts/brand_build.py`, never edited by hand):

| Use | File |
|---|---|
| Plate on any ground (ink plate) | `mia-logo-dark.svg` |
| Plate on a light ground (transparent) | `mia-logo.svg` |
| One colour, ink or paper | `mia-logo-ink.svg`, `mia-logo-paper.svg` |
| Plate in the panel sidebar, 40 px high (paper on the ink sidebar) | `mia-logo-paper.svg` |
| Square mark, 32 to 64 px (the drawing behind the favicon and the avatar) | `mia-mark.svg` |
| Favicon | `mia-favicon.svg` (pixel-exact at 16 and 32 px) and `mia-favicon.ico` (16, 24 and 32 px frames; the 24 px frame is drawn on its own 24-unit grid) |
| Touch icon 180 px | `apple-touch-icon.png` |
| Avatar (circular crop safe) | `mia-avatar.svg`, `mia-avatar.png` |
| Social preview 1280x640 | `mia-social.svg`, `mia-social.png` |

- **Clear space:** keep a margin equal to the gap between the two rules (the inner-rule gap) free on every side of the outer rule. Nothing (text, another logo, an image edge) enters it.
- **Minimum sizes:** favicon 16 px, square mark 32 px, plate 100 px high (its caption is about 7.5 px there; 120 px, as in the README, reads comfortably). Below 100 px use the square mark, never a smaller plate, except in the panel sidebar: the owner kept the nameplate there at 40 px high (approval point 2, M43, [owner decisions](owner-decisions.md)), where the letters carry the name and the caption is not meant to be read.
- **Grounds:** the square mark is an ink tile for ink or paper grounds; on white, use the avatar or keep a 4-unit ink margin around the mark.
- **Never:** rotate, skew, distress, outline, recolour (outside the token set), add a shadow or glow, separate the caption from the letters, or set the wordmark in live text. The plate is level and clean.

## Colour

The one token set is [`docs/assets/brand/tokens.json`](../assets/brand/tokens.json); `brand.css`, the panel theme and the site follow it, and every listed foreground/background pair holds its contrast minimum (4.5:1 text, 3:1 non-text). The tables below are generated from that file (`python3 infra/scripts/brand_build.py tokens-table`; `test_forbidden_names.py` fails when they differ).

<!-- tokens:start -->
| Primitive | Hex |
|---|---|
| `ink` | `#0b1220` |
| `ink-raised` | `#18233a` |
| `ink-deep` | `#070c16` |
| `ink-rule` | `#283450` |
| `slate` | `#5a6578` |
| `slate-light` | `#97a2b4` |
| `paper` | `#f6f5f0` |
| `paper-raised` | `#fffefb` |
| `bone` | `#dcd9cf` |
| `brass` | `#d2aa55` |
| `brass-deep` | `#7f5c12` |
| `brass-text` | `#7f5c12` |
| `brass-wash-light` | `#f3ebd8` |
| `brass-wash-dark` | `#241e12` |
| `brass-pulse` | `#ecd9a8` |

| Role | Light | Dark |
|---|---|---|
| `ground` | `#f6f5f0` | `#0b1220` |
| `raised` | `#fffefb` | `#18233a` |
| `sidebar` | `#0b1220` | `#070c16` |
| `text` | `#0b1220` | `#f6f5f0` |
| `muted` | `#5a6578` | `#97a2b4` |
| `rule` | `#dcd9cf` | `#283450` |
| `control` | `#5a6578` | `#7d889b` |
| `signal` | `#d2aa55` | `#d2aa55` |
| `signal-line` | `#7f5c12` | `#d2aa55` |
| `signal-text` | `#7f5c12` | `#d2aa55` |
| `signal-wash` | `#f3ebd8` | `#241e12` |
| `action` | `#0b1220` | `#d2aa55` |
| `on-action` | `#f6f5f0` | `#0b1220` |
| `success` | `#2f6b3e` | `#5bc58f` |
| `warning` | `#b23c0a` | `#f2793a` |
| `danger` | `#a3262a` | `#f47171` |
| `info` | `#2d4670` | `#9db4dc` |
| `success-wash` | `#e6efe3` | `#10241a` |
| `warning-wash` | `#f8e4d8` | `#2a160c` |
| `danger-wash` | `#f5e0dc` | `#2c1416` |
| `text-soft` | — | `#dcd9cf` |
<!-- tokens:end -->

- Brass (`signal`) is a fill or line colour on ink grounds; on light grounds brass text and lines use `brass-text`.
- The primary action is ink on light grounds and brass on dark grounds. Brass never marks a state; warning is orange-red, never brass.
- Violet is retired. Do not bring back any violet accent.

## Type

- The product, the panel and the site use the system font stacks `--mia-font-sans` and `--mia-font-mono` from `brand.css`. No web font is downloaded or bundled (U-05).
- Letters in brand files are outlines (from Archivo, SIL Open Font License 1.1, recorded in `NOTICE`); no brand SVG holds `<text>` or loads a font.
- One type family per visual. No typewriter or stencil faces.

## Forbidden elements and words

From [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md), for the brand files, the panel, the site, media, alt texts and file names:

- **Shapes:** an eagle or any bird of prey, a shield, a star, a wreath, crossed keys, a crown, a globe, a compass rose, an eye, a crosshair or reticle, a keyhole, ring or seal text, a blue disc with a gold edge, badge or ID-card shapes.
- **Effects:** classification markings and rubber-stamp effects (rotated, distressed or inked texture).
- **Words in visuals and names:** "Agency", "Bureau", "Department", "Official", "Seal".
- **Real services:** the name or initials of any real intelligence or security service, anywhere in the repository. When a reference is needed, write "a national intelligence service". `infra/scripts/forbidden_names.py` (run by `lang:check`) scans every tracked file and path against a hashed list, so the list itself names nothing.

## Voice and vocabulary

From [brand voice](../research/public-readiness-2026-12/brand-voice.md) section 4:

- Plain declaratives: subject, verb, object. Sentences under 25 words where possible. No metaphor in instructions.
- Use the product's own terms literally: source, pull, table, provenance, caveat, brief, approval, collected, UTC time. "Approval" is the only word for a human approving a write.
- Say what MIA does not do (no metrics, no telemetry). Name the next step on every empty or finished state.
- No emoji, no exclamation marks, no ALL CAPS in prose.
- **Banned cosplay words** (README, site content, MCP instructions and prompts, panel copy, brand asset titles and alt texts): classified, top secret, eyes only, covert, spy, surveillance, clearance, agency, bureau. Also avoid operative, handler, asset, intel, codenames and "mission accomplished".
- **Banned hype words** (README, site content, MCP text): revolutionary, seamless, supercharge, unleash, magic, game-changer, blazing, AI-powered, world-leading, cutting-edge.
- The banned words are refused by the vocabulary lint in `lang:check` (whole words, any case). This page is exempt because it lists them; the generated site reference and source pages are exempt because they repeat vendor field names.

## Source marks

The policy is ADR-0057 (owner decision S1) as built by [P23.03](public-readiness-demo-brand-tasks.md#p2303):

- A source shows the vendor's own published file, unmodified, in its official colours, static, in a "works with" context only, or a **text tile** in the same tile shape and size.
- App Store Connect and Apple Ads are always text tiles. No Apple logo, icon, badge or artwork is used.
- A source with no vendor file is a text tile; no mark is traced or drawn from memory.
- Marks are never animated, rotated, tinted, outlined, cropped, combined with other words or shown larger than MIA's own mark.
- **One flag:** [`docs/assets/brand/source-marks.json`](../assets/brand/source-marks.json), `{"mode": "logos"}` or `{"mode": "text"}`. The panel build, the site build and the media generators read it; `text` switches every surface to text tiles at once. No surface decides on its own.
- Agent clients (Claude Code, Codex, Cursor, ChatGPT) appear as names in text only.

## Trademark text

The canonical footnote is [`docs/assets/brand/trademarks.md`](../assets/brand/trademarks.md). It appears verbatim at the end of the README, in the site footer and in the root `NOTICE`; edit it there first, then the three copies. No ™ or ® follows a product name, and "official", "certified", "partner" or "powered by" never stand next to a vendor name.
