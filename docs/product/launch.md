# getmia.dev and launch

> Last updated: 2026-12-22 — P23.02 (one token set, violet retired); 2026-12-21 — public-readiness plan; 2026-11-05 — P13.03 · Source: blueprint §21.1, §21.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Site

- **2026-12-21 (public-readiness plan):** the README, site landing, media, brand and launch preparation below are being reworked in TODO phases P23 (brand: the nameplate logo and real vendor source marks replace logo C and the violet tokens, [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md)) and P25 (README truth gate, media pipeline, site, `llms.txt`, MCP registry file, launch kit, [ADR-0061](../architecture/adr/0061-readme-truth-gate-and-media-pipeline.md)); specs in [public-readiness-demo-brand-tasks.md](public-readiness-demo-brand-tasks.md) and [public-readiness-panel-readme-tasks.md](public-readiness-panel-readme-tasks.md). This page describes the state as built until those tasks land.
- **Technology:** Astro Starlight; `site/` in the repo; static build. Hosting: Cloudflare Pages or GitHub Pages (M-02).
- **Landing structure:**
  1. Hero section: one sentence + "self-hosted · open source · MCP" badges + install command
  2. Problem: the data is in 10 different dashboards, and the agent cannot see any of them together
  3. How it works: a simplified version of the [§7.1](../architecture/overview.md) diagram
  4. Talk to your agent: a short recording of a real Claude Code session (demo data)
  5. Source logos (17 sources). Brand usage guidelines are followed (M-08).
  6. Security: your data stays with you, approved writes, no telemetry
  7. Installation (3 steps)
  8. GitHub star button
- **Documentation:**
  - Installation (Docker, VPS, macOS, Windows)
  - Remote access (Caddy, Cloudflare Tunnel, Tailscale)
  - Credential guide for each source (an expanded version of the panel guide)
  - Connecting agents (each client)
  - Data dictionary (generated automatically from the catalog)
  - MCP tool reference (generated automatically from the schemas)
  - Write actions and guardrails
  - Backup and upgrade
  - Connector development
  - FAQ: "Why doesn't it compute metrics?"
- **As built (P12.05):** `site/` is Astro 7 + Starlight (exact pins, pnpm via `packageManager`, `pnpm-lock.yaml` committed; `pnpm build` runs with Astro's own build telemetry off). The landing is `site/src/content/docs/index.mdx` (splash template) with the eight blocks above in order; block 4 is a recording of a real Claude Code session against the demo data (P12.13): `infra/scripts/session_recording.py capture` keeps the prompt, each MIA tool call with its provenance line and the answer, with the recorded timing, from a `claude -p --output-format stream-json` capture in `site/recordings/demo-session.json`, and `render` turns it into one self-contained animated SVG (`site/public/recordings/demo-session.svg`, CSS only, no script or third-party player, static under reduced motion, under 48 KB) and block 5 lists source names as text until the logo guidelines are approved (M-08, P12.08); the star button is a plain link (no third-party widget). Hand-written pages: install (Docker, VPS, macOS, Windows), remote access, write actions and guardrails, backup and upgrade, connector development, FAQ. **Generated pages** come from `mia dev site-reference` (`backend/mia/sitegen.py`): the data dictionary per layer from `warehouse/catalog`, the MCP tool reference from the `tools/list` schemas (plus prompts and resources), a credential guide per shipped source from its `connector.yaml` (fields, console steps, official guides, streams, egress hosts) and the client snippets the panel prints (`client_snippets`, placeholder token); each page says it is generated, and `--check` fails on drift or a stale page, and also when the tool reference misses a tool of the `TOOLS` registry or of the `/mcp` server the production-built app (`create_app`) serves (P16.24, P16.25). The build copies `deploy/install.sh` to `/install.sh` and validates every internal link and anchor (`starlight-links-validator`). Gate: `site:check` ([commands](../development/commands.md)); tests `infra/scripts/test_site.py`, `backend/tests/unit/test_sitegen.py`. Hosting and the deploy are P12.08 (M-02).
- **Analytics:** The site may use a cookieless, privacy-friendly counter (e.g. Plausible or Cloudflare Web Analytics). This decision is made in M-02. **It is not product telemetry** (U-05).

## Brand

- **As built (P12.06):** one set of brand assets in [`docs/assets/brand/`](../assets/brand/), shared by `site/` and the README. **Logo (logo C since P13.03, [ADR-0036](../architecture/adr/0036-logo-precise-monogram.md)):** `mia-mark.svg` (a paper monoline lowercase m with a dot on an ink tile framed by a keyline, one treatment that holds 3:1 on light and dark grounds; the favicon), `mia-logo.svg` (the same mark + a lowercase "mia" wordmark in ink with a brass-text i-dot, for light backgrounds) and `mia-logo-dark.svg` (wordmark in paper with a brass i-dot, for dark backgrounds). The wordmark is drawn as strokes, not `<text>`, so it renders the same without any font; the SVGs load nothing. **Color and typography (P23.02, [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md)):** one token set, [`tokens.json`](../assets/brand/tokens.json): primitives (ink `#0b1220`, ink-raised, ink-deep, ink-rule, slate, slate-light, paper `#f6f5f0`, paper-raised, bone, brass `#d2aa55`, brass-text `#7f5c12` for brass as text or line on light grounds, the brass washes), light and dark semantic roles (ground, raised, sidebar, text, muted, rule, control, signal, signal-line, signal-text, signal-wash, action, on-action, and success, warning (orange-red), danger and info with their washes) and a `pairs` list of every foreground/background pair with its minimum (4.5:1 text, 3:1 non-text). `brand.css` defines each as `--mia-<name>` (primitives on `:root`, the roles per theme) plus the system font stacks `--mia-font-sans`/`--mia-font-mono` (no web font is downloaded, so the site loads nothing from another host, U-05). The panel's brand-bound theme tokens are the oklch forms of the same hexes, the site maps Starlight's accent to brass and brass-text, and the README figures use token hexes only. Violet is retired: the former `--mia-accent-*` scale and the amber signal are gone, and `test_no_violet_remains` fails on a retired violet hex in any tracked file outside the history paths (ADRs, research, run logs, archived TODO, the frozen blueprint, the P23 spec) and on a violet oklch value in panel or site CSS. Brass never marks a state. Until the nameplate (P23.01) the mark keeps its drawing with a brass-text keyline and brass dots.
- **Where they are used:** the README shows `mia-logo.svg` / `mia-logo-dark.svg` through `<picture>` by color scheme, and its install animation (`docs/assets/readme-install.svg`) uses only palette colors and the token monospace stack. The site uses byte-identical copies (`site/src/assets/mia-logo*.svg` as the Starlight logo, `site/public/favicon.svg` = the mark, `site/src/styles/brand.css` loaded before `custom.css`), and so does the panel (`panel/public/favicon.svg`, `panel/public/brand/mia-logo*.svg`, P13.03); `custom.css` maps Starlight's accent and font variables to the tokens and has no raw color. To change the brand, edit `docs/assets/brand/` and copy the files over; `site:check` fails on a differing copy (`BRAND_COPIES` in `infra/scripts/site_check.py`). Test: `infra/scripts/test_brand.py`. A trademark search for the name and logo is M-09; source logos on the landing wait for M-08.

## Launch sequence (undated)

1. Pilot acceptance (P11) → repo public (P12)
2. Show HN, r/iOSProgramming, r/androiddev, r/FlutterDev, r/SideProject, Indie Hackers
3. MCP directories: the official MCP registry, Glama, PulseMCP, mcp.so, Smithery (listing only)
4. RevenueCat community, indie developer newsletters
5. A post about BubiApps's own experience: "With MIA, we opened the growth data of 12 apps to a single agent"
