> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: live READMEs of 20 public repos (raw.githubusercontent.com, fetched 2026-12-21), api.github.com repo metadata (unauthenticated), headless-Chromium captures of github.com (logged out), a GitHub Markdown API sanitizer probe, GitHub Docs and changelog, W3C SVG Integration. Raw material: `raw/readme-teardown/` (git-ignored). Owner items O-03, O-06, O-08 (also feeds O-07).

# README teardown: setting the bar for MIA's README

## 0. Summary (read this if nothing else)

1. **Visitors do not see the README first.** On a logged-out desktop repo page (1280×900), the README starts **1,198 to 5,544 px down**, below the file list. Each root entry adds about **41 px** (linear fit over the 20 repos). The first viewport shows only the repo name, the **About description, website link and topics**, and the file list (`raw/readme-teardown/firstscreen/firecrawl-repo-viewport-1280x900.png`). On a 390 px phone, About and topics fill the whole first screen (`…/firecrawl-repo-viewport-390x844.png`). MIA has 23 root entries today, so its README would start at about 1,400 px (an estimate from the fit, not a measurement). The About line and topics are part of the README's first impression.
2. **The README column is 838 CSS px wide** at desktop widths of 1280, 1440 and 1920 px (logged out). It is 570 px at a 1012 px viewport and **324 px on a 390 px phone** (`raw/readme-teardown/firstscreen/*.json`). Design visuals at 1676 px for 2× screens. Any text inside a hero must still read at 324 px, so the hero needs a mobile variant.
3. The strongest READMEs follow one pattern: a **single sentence** (category + who + why different), then **the product itself** (a UI, a result or a diagram, never a logo wall), then **one command** within about one screen of the README top. Everything else goes to the docs. n8n does it in 74 lines; uv puts its install 846 px from the README top.
4. **An animated SVG works on GitHub.** It must be an SVG in an `<img>`, animated with CSS `@keyframes` or SMIL. It cannot run script, load anything external (fonts, images) or use `style`/`class` on the Markdown side. Two live examples prove the technique: browser-use's "FIG 0.0" diagram (23 KB, CSS keyframes plus `prefers-reduced-motion`) and Scalar's responsive `foreignObject` heroes (44 KB). For MIA's hero (O-07) this is the right tool, ahead of GIF or MP4.
5. **Video never autoplays on GitHub.** A bare `user-attachments` URL becomes `<video controls muted>` inside a collapsible `<details open>`, with no autoplay and no loop. A raw `<video>` tag is stripped. So video belongs below the fold as an optional walkthrough, never as the hero.

---

## 1. Method and limits

**Method**
- I picked 20 repos in three groups. (a) Self-hosted data, analytics and devtools: Supabase, PostHog, Plausible, n8n, Immich, Dify, Twenty, Langfuse. (b) MCP servers and agent tools: GitHub MCP server, Playwright MCP, Context7, Serena, Firecrawl, browser-use, mem0, basic-memory, OpenClaw. (c) Designed or animated READMEs: Scalar, VHS, uv.
  - OpenClaw counts as the 2025–2026 breakout. It was created 2025-11-24 and had 396,532 stars on 2026-12-21.
  - Scalar was chosen for its animated, responsive README, which the team describes in a blog post ([blog.scalar.com, 2025-05-28](https://blog.scalar.com/p/how-we-created-an-animated-responsive)).
  - Dropped for budget: Coolify, Metabase, Airbyte, dlt, task-master.
- **Raw READMEs** were saved to `raw/readme-teardown/readmes/<owner>_<repo>.md`. All line numbers below refer to these copies.
- **Metadata** (stars, creation date, root entries) came from api.github.com, saved in `raw/readme-teardown/api/*.json` and `api/root/*.json`.
- **Hero assets** were saved to `raw/readme-teardown/heroes/<slug>/`, with the first frame of each GIF as `*-frame1.png`. Dimensions and bytes come from Pillow.
- **First-screen captures** were taken with Playwright Chromium on github.com, logged out. Each clip starts at the top of the README `article.markdown-body` and is 900 px tall, at a 1280 px viewport in light (all 20) and dark (6 repos). Mobile captures (4 repos) are at 390 px. Saved in `raw/readme-teardown/firstscreen/` with JSON metrics: article width, y offset, image positions, and pixel offsets of the first install block and first H2 (`offsets-1280*.json`).
- **Sanitizer probe:** I sent a test document to the GitHub Markdown API (`POST /markdown`) and saved the output in `raw/readme-teardown/sources/sanitizer-probe.*`. A second probe rendered a bare `user-attachments` video URL (`sources/video-embed-probe.out.html`).
- **SVG animation probe:** `raw/readme-teardown/probes/smil-css-probe.svg`, rendered through the `<img>` helper at t=0 and t=3 s.
- **Contact sheet:** `raw/readme-teardown/contact-sheet.html` (relative paths, grouped by repo).

**Limits**
- Star counts are as of 2026-12-21. "Spread fast" was judged from creation date and stars, not from star-history curves.
- Captures are logged out. A logged-in layout may differ (not measured).
- **The GitHub iOS and Android apps were not tested** (no device or emulator in this round). Statements about the app are marked unverified.
- **Safari and Firefox were not rendered.** Only Chromium was.
- Badge counts come from a heuristic: image URLs matching shields.io, badge, trendshift, pepy, Discord or workflow badges. Language-switch badges count as badges.
- Words are whitespace tokens after stripping HTML tags. Image counts include contributor avatars; this is why OpenClaw shows 669 and Scalar 310.
- The production allowlist of GitHub's sanitizer is not public. I verified behaviour empirically with the Markdown API and compared it with the public open-source reference (html-pipeline v2).

---

## 2. Repo table

The install block offset is measured in px from the README top at an 838 px column, to the first code block that contains an install command. A dash means the README has none.

| Repo | Stars | Created | Hero technique (first screen of README) | Hero asset (px, bytes) | Lines / words | Badges | Install at | Root entries / README starts at (y px) |
|---|---|---|---|---|---|---|---|---|
| [supabase/supabase](https://github.com/supabase/supabase) | 116,241 | 2019-10-12 | Static PNG wordmark+tagline via `#gh-light/dark-mode-only`, then checklist of features, then dashboard PNG | logo 1440×565, 22 KB; dashboard 1440×1007, 55 KB | 289 / 780 | 4 | — (no install; points to docs) | 36 / 1,937 |
| [PostHog/posthog](https://github.com/PostHog/posthog) | 41,673 | 2020-01-23 | `<picture>` SVG logo + 5 badges + YouTube demo thumbnail (JPG) | thumb 1280×720, 147 KB | 186 / 1,190 | 5 | 2,222 | 124 / 5,544 |
| [plausible/analytics](https://github.com/plausible/analytics) | 30,181 | 2018-12-04 | Icon + 5 emoji bullets + full dashboard screenshot (WebP) | dashboard 2000×1568, 57 KB | 144 / 1,601 | 0 | — (links to self-host guide) | 30 / 1,690 |
| [n8n-io/n8n](https://github.com/n8n-io/n8n) | 214,790 | 2019-06-22 | Banner JPG, H1, one paragraph, canvas screenshot PNG | banner 2376×594, 296 KB; screenshot 3025×1818, 363 KB | 74 / 503 | 0 | 771 | 58 / 2,838 |
| [immich-app/immich](https://github.com/immich-app/immich) | 122,947 | 2022-02-03 | 2 badges, SVG logo, H3 tagline, collage PNG of web+mobile screens, 18-language link wall | collage 1802×1118, **1.88 MB** | 133 / 428 | 2 | — (docs) | 42 / 2,182 |
| [langgenius/dify](https://github.com/langgenius/dify) | 163,409 | 2023-04-12 | H1 sentence, 3 CTAs, promo PNG, 18-language wall; use cases each with `<picture>` light/dark screenshot | promo 2700×1424, 73 KB; screenshots 1328×896, 49–63 KB | 170 / 608 | 6 | 3,146 | 45 / 2,305 |
| [twentyhq/twenty](https://github.com/twentyhq/twenty) | 62,483 | 2022-12-01 | Logo, H2 "#1 Open-Source CRM", icon link row, `<picture>` WebP cover light/dark | cover 1600×598, 115–131 KB | 177 / 427 | 2 | 1,119 | 25 / 1,485 |
| [langfuse/langfuse](https://github.com/langfuse/langfuse) | 38,858 | 2023-05-18 | Banner PNG with UI crop, link rows, 11 badges + language chips, YouTube thumbnail | banner 2400×600, 696 KB; features 2400×1040, 925 KB | 417 / 2,803 | 18 | 2,800 | 52 / 2,592 |
| [github/github-mcp-server](https://github.com/github/github-mcp-server) | 35,432 | 2025-03-04 | None: text only (H1, paragraph, "Use Cases" bullets) | — | 1,918 / 15,316 | 6 | 4,732 | 31 / 1,731 |
| [microsoft/playwright-mcp](https://github.com/microsoft/playwright-mcp) | 41,275 | 2025-03-21 | None: text only; JSON config + one-click "Install in X" buttons | — | 1,749 / 8,839 | 4 | 918 | 27 / 1,567 |
| [upstash/context7](https://github.com/upstash/context7) | 66,739 | 2025-03-26 | Cover PNG (text-only gradient), "Add to Claude/ChatGPT/Cursor/VS Code" buttons, ~20 badges | cover 3000×1000, 528 KB | 161 / 1,055 | 22 | 1,255 | 29 / 1,649 |
| [oraios/serena](https://github.com/oraios/serena) | 32,406 | 2025-03-23 | SVG logo via `#gh-*-mode-only`, H3 tagline, bullets, video thumbnail PNG → YouTube | logo SVG 218 KB; thumb 722×407, 18 KB | 282 / 1,866 | 2 | 4,112 | 34 / 1,854 |
| [firecrawl/firecrawl](https://github.com/firecrawl/firecrawl) | 222,344 | 2024-04-15 | PNG flame logo, 7 badges incl. 3 "follow us", H1, one-liner `npx` | logo 512×512, 9 KB | 619 / 2,398 | 8 | 774 | 18 / 1,198 |
| [browser-use/browser-use](https://github.com/browser-use/browser-use) | 123,998 | 2024-10-31 | `<picture>` logo + tagline (user-attachments), custom SVG nav badges, ASCII flow in a code block; later animated SVG diagram with mobile variants; 8.1 MB demo GIF | GIF 960×540, **8.1 MB**, 204 frames/20.4 s; diagram SVG 23 KB | 337 / 2,854 | 11 | 2,503 | 26 / 1,526 |
| [mem0ai/mem0](https://github.com/mem0ai/mem0) | 70,761 | 2023-06-20 | Banner PNG, Trendshift badge, links, 6 badges, benchmark table | banner 2576×631, 142 KB | 271 / 1,282 | 7 | 1,964 | 32 / 1,772 |
| [basicmachines-co/basic-memory](https://github.com/basicmachines-co/basic-memory) | 5,041 | 2024-12-02 | No image: 8 badges then a paid-cloud pitch ("Plans start at $19/mo") before the H1 | — | 808 / 3,757 | 8 | 1,215 | 43 / 2,223 |
| [openclaw/openclaw](https://github.com/openclaw/openclaw) | 396,532 | 2025-11-24 | H1 sentence, `<picture>` banner PNG light/dark (mascot + wordmark), 5 badges, 3 plain paragraphs incl. telemetry disclosure | banner 1280×358, 116–127 KB | 334 / 891 | 5 | 955 | 105 / 4,765 |
| [scalar/scalar](https://github.com/scalar/scalar) | 16,578 | 2023-08-16 | 5 badges, then two-column hero of **SVG+foreignObject** cards (ASCII art, responsive), then **animated SVG** product mock (CSS keyframes, 10 s loop) light/dark | title SVG 1360×765, 42–44 KB | 2,310 / 1,028 | 5 | 2,466 | 47 / 2,387 |
| [charmbracelet/vhs](https://github.com/charmbracelet/vhs) | 21,647 | 2022-07-19 | PNG logo via `#gh-*-mode-only`, one sentence, terminal **GIF** made by the tool itself | GIF 1300×650, 137 KB, 432 frames/8.6 s; logo 1085×638, 227 KB | 893 / 2,504 | 2 | 2,267 | 62 / 3,002 |
| [astral-sh/uv](https://github.com/astral-sh/uv) | 93,552 | 2023-10-02 | H1, 3 badges, one sentence, `<picture>` **benchmark bar chart SVG** light/dark + italic caption | SVG 469×107 viewBox, 9.5 KB | 327 / 1,015 | 3 | 846 | 40 / 2,100 |

**Distribution across the 20:**
- Median length is 308 lines and 1,236 words. The middle half runs from 170–620 lines and 780–2,800 words.
- The shortest READMEs belong to repos with huge star counts: n8n (74 lines, 214,790★), Immich (133 lines, 122,947★), Dify (170 lines, 163,409★).
- The longest are reference dumps from large orgs: github-mcp-server (15,316 words), playwright-mcp (8,839 words). Their stars come from the brand, not the README.

### Per-repo notes (first screen, structure, use cases, comparisons, docs offload)

Line numbers refer to `raw/readme-teardown/readmes/<owner>_<repo>.md`.

- **Supabase:** "Postgres development platform… building the features of Firebase" (l.8). The feature checklist links each item to its docs (l.10–21), then a dashboard screenshot (l.23), then an architecture SVG with text labels (l.51, 19 KB). It leaves everything else to the docs: there is no install in the README. Its comparison is a single analogy (Firebase).
- **PostHog:** an "is your product's context layer… so you and your agents can query and act on it" paragraph (l.25–27). The feature list is grouped into Analytics, Session replay, Observability and more, one link each. Cloud comes first, self-host is marked "(Advanced)" (l.110–126). "Open-source vs. paid" is a short section (l.167).
- **Plausible:** a one-line category plus an explicit "alternative to Google Analytics" (l.14). The dashboard screenshot is the hero (l.24). "Why Plausible?" is a bolded benefit list (l.26). It has zero badges. Self-hosting is relegated to its own repo (l.94).
- **n8n:** banner, H1, one paragraph, screenshot, 6 capability bullets, then a `curl | sh` install (l.22) and a `docker run`. Everything else is links. The whole README is 74 lines.
- **Immich:** a logo and a one-line H3, then a collage of real screens (desktop + phone) that makes the product obvious in one glance. An 18-language link wall sits above the fold (l.27–44). Features are a two-column table. A demo login is given in the README (l.71–79).
- **Dify:** "What you can build" holds 6 task-named headings ("Automate tasks with workflows", "Connect agents to tools", "Answer questions from your documents"), each with one sentence, a guide link and a light/dark screenshot (l.42–104). This is the best **use-case pattern** in the set. Self-host has its own section (l.106).
- **Twenty:** short "Why Twenty" (l.23), then installation with 3 paths (Cloud / Build an app / Self-host), "Everything you need" with 4 light/dark WebP feature images, then Stack and Thanks. Tiny 12–14 px inline icons in headings give it a designed feel without badges.
- **Langfuse:** banner, link rows, 11 badges, language chips, a "We're hiring" callout and a YouTube thumbnail, all before the feature list. "🤖 Agentic installation (recommended)" is a prompt the user pastes into their coding agent (l.184–194). It has a "Telemetry" section (l.402). The README depends heavily on emoji headings.
- **GitHub MCP server:** text only. "Use Cases" bullets (l.6), then every install path and **the complete tool reference inline** (l.666–1733). It has 27 `<details>` blocks and is the reference-dump extreme.
- **Playwright MCP:** a standard JSON config, then **one-click install buttons per client** (VS Code, Cursor, Goose, Kiro, LM Studio) and 33 collapsed per-client blocks. "Playwright MCP vs Playwright CLI" (l.5) tells readers honestly when *not* to use it.
- **Context7:** "❌ Without Context7 / ✅ With Context7" (l.11–19), the clearest **before/after** in the set, followed by 3 **example prompts as code blocks** (l.23–35). It has about 20 badges, 16 of them language badges.
- **Serena:** "What Our 'End Users' Say" quotes **AI agents** evaluating the tool (l.36–66). A block diagram SVG (l.78, 128 KB, embeds a base64 raster) and a video thumbnail link to YouTube.
- **Firecrawl:** "Knowledge infrastructure to make your agents smarter." (l.42), then the 3 ways to use it (Local / Cloud / Self-host), and an `npx` one-liner at 774 px. "What runs where" is a feature × deployment table (l.567). Three "Follow on X/LinkedIn/Discord" badges sit above the H1.
- **browser-use:** a stealth-benchmark claim in the first sentence, and an ASCII "task → model writes a cell → REPL → finish" flow in a code block (l.46). "Which Browser Use do I need?" is an **animated SVG technical diagram** ("FIG 0.0", CSS keyframes, `prefers-reduced-motion`, separate `(max-width: 600px)` mobile SVGs, l.72–80; render at `raw/readme-teardown/renders/browser-use-which-product-t5000.png`). It ends with a benchmark image and an FAQ.
- **mem0:** a benchmark table is the first content (l.46). "Sign up as an agent" lets the agent mint its own API key with 4 CLI commands (l.90–118). A Library / Self-hosted / Cloud table helps the reader choose a path (l.112).
- **basic-memory:** opens with a paid-cloud pitch and a coupon before the product name (l.12–26). It has a strong "Why Basic Memory" that names *categories* of alternatives (chat history, RAG, vector DBs, knowledge graphs) without naming competitors (l.529–546). A user-attachments **MP4** (l.311) renders as a click-to-play player. Per-client install sections run for Claude Desktop, Claude Code, Codex, Cursor, VS Code, ChatGPT and Obsidian.
- **OpenClaw:** the H1 *is* the value sentence ("Your assistant, on your devices, in your chats"). Three plain paragraphs follow: what it is, "Yours, with no catch", and "Update checks and telemetry" with a plain opt-out (l.18–22). The install sits at 955 px. "How it fits together" is 4 bullets (l.70). The banner text becomes unreadable on a phone (`firstscreen/openclaw-firstscreen-light-390.png`).
- **Scalar:** the hero is two cards rendered as SVG + `foreignObject` + HTML/CSS. Inside them, ASCII art, a title and a link reflow with `@media` inside the SVG (`heroes/scalar/hero-left-light.svg`), so they stay legible on mobile (`firstscreen/scalar-firstscreen-light-390.png`). It is followed by a 1360×765 **animated** browser mock (`@keyframes scrollupdown/fadein/popupcontent`, 10 s, 17 breakpoints; `heroes/scalar/title-light.svg`). The feature lists use a `└` tree style. The 2,310 lines are mostly a contributor grid.
- **VHS:** one sentence, then a GIF **made by the product itself**, with "view source" for the tape file (l.14–16). The rest is a full command reference, each with its own GIF. The GIF's first frame is an empty prompt (`heroes/vhs/neofetch-frame1.png`, 5.8 KB).
- **uv:** one sentence, then a light/dark **benchmark chart SVG** with a one-line caption (l.9–17), then Highlights, Installation (l.44, at 846 px) and per-feature examples. The chart is 9.5 KB and its labels are `<text>`.

---

## 3. The patterns the best share (9)

1. **One sentence before anything else, naming the category, the user and the difference.** Examples: uv "An extremely fast Python package and project manager, written in Rust." (l.6), Plausible "privacy-first… alternative to Google Analytics" (l.14), OpenClaw's H1, Firecrawl l.42. Badges, if any, come after or are few. Plausible and n8n use zero.
2. **The product is visible in the first README screen**, and it is the product, not a logo wall. Forms that work: a real UI screenshot (n8n, Plausible, Immich, Supabase, Dify, Twenty), a result chart (uv), a live-looking mock (Scalar), or the tool's own output (VHS).
3. **Theme-aware visuals.** `<picture>` with `prefers-color-scheme` sources (Twenty, Dify, uv, browser-use, OpenClaw, PostHog) or `#gh-dark-mode-only` fragments (Supabase, Scalar, Serena, VHS). Dark captures in `firstscreen/*-dark-1280.png` show that the good ones re-theme.
4. **One install command within about one screen of the README top.** n8n 771 px, Firecrawl 774, uv 846, Playwright MCP 918, OpenClaw 955, Twenty 1,119 (`offsets-1280.json`). READMEs that push install below 2,000 px either have no self-serve install (Supabase, Immich) or are reference dumps.
5. **Agent-first onboarding is now a first-class install path in agent tools.**
   - Langfuse ships a prompt to paste into your coding agent, labelled "(recommended)" (l.184).
   - mem0's "Sign up as an agent" (l.90).
   - Context7's and Playwright MCP's one-click "Add to Claude / Cursor / VS Code" buttons.
   - basic-memory's per-client sections.
   
   This directly supports O-01.
6. **Use cases named as tasks, each with one visual and one link**, not as a feature list. Dify's "What you can build" (6 task headings + screenshot each) and Context7's example prompts in code blocks are the best two.
7. **Before/after or "why" framing that names alternatives as categories, not rivals.** Context7 "Without/With", basic-memory "Why" (chat history / RAG / vector DBs / knowledge graphs), Plausible "Why Plausible?". Choice tables do the same job: Firecrawl "What runs where", mem0 Library/Self-hosted/Cloud, browser-use "Which Browser Use do I need?".
8. **One "how it fits" diagram.** Supabase's architecture SVG, Serena's block diagram, browser-use's animated FIG diagram, and OpenClaw's 4-bullet text version. Each appears once, mid-README, not as the hero (except Scalar).
9. **Plain-language trust statements**: OpenClaw's telemetry paragraph in the intro (l.22) and Langfuse's Telemetry section (l.402). This matters for MIA, whose "no telemetry" (U-05) is a differentiator. **The README stays short because the docs are deep.** n8n, Immich, Dify and Twenty are all under 180 lines and link out to docs for everything past the first run.

## 4. Anti-patterns (spam, AI slop, badge soup)

- **Badge soup before the value sentence.** Context7 shows about 20 badge images before the first paragraph, 16 of them language badges. Langfuse shows 11 badges plus language chips, a hiring callout and a demo thumbnail, and its first sentence starts 440 px into the README (`firstscreen/langfuse-firstscreen-light-1280.png`). Firecrawl puts 3 "follow us" badges above its H1. Vanity badges (commit activity, closed issues, docker pulls, "PRs welcome") add no information for a first visit.
- **Selling before explaining.** basic-memory puts "Plans start at $19/mo" and a coupon code above the product name (l.12–16).
- **Reference dumps.** The GitHub MCP server inlines every tool (15,316 words, 27 `<details>`), Playwright MCP has 33 per-client collapsibles, and VHS has its full command reference. This works only with a giant brand behind it. For a new project it buries the value.
- **Language walls above the fold** (Dify, Immich: 18 links each). For an English-first launch this is noise.
- **Text-heavy banners** that turn to unreadable micro-text at 324 px (OpenClaw banner; Langfuse banner with a tiny UI crop). A banner that repeats the H1 wastes the first screen.
- **GIFs with empty or meaningless first frames.** The VHS hero's frame 1 is a blank prompt, and browser-use's demo GIF opens on an empty app (`heroes/*/…-frame1.png`). GitHub pauses GIFs for users with reduced motion or autoplay off ([changelog 2022-05-19](https://github.blog/changelog/2022-05-19-option-to-prevent-animated-images-from-playing-automatically/)), so those users see only frame 1. Heavy GIFs also cost bytes: browser-use's is 8.1 MB.
- **AI-slop tells** seen in this sample:
  - emoji on every heading (Langfuse "✨📦🔌🚀💭🤝🥇", mem0 "🚀🔗📚⚖️")
  - check-mark bullet lists
  - unverifiable superlatives ("The #1 Open-Source CRM", Twenty H2)
  
  Generic triads ("fast, secure, scalable") were not counted. To keep MIA's tone serious (O-05), avoid all of these.
- **Video as the hero.** GitHub will not autoplay it (section 5, constraint 9), so a video hero is a grey box with a play button. PostHog, Langfuse and Serena all fall back to a YouTube thumbnail image instead.

## 5. GitHub rendering constraints (verified, each with a source)

| # | Constraint | Evidence |
|---|---|---|
| 1 | README column is **838 CSS px** wide on desktop viewports 1280/1440/1920 (logged out), **570 px** at 1012, **324 px** at 390. The CSS `max-width` of `article.markdown-body` is 1012 px. | Measured: `raw/readme-teardown/firstscreen/light-1280.json`, `width-1012/1440/1920.json`, `light-390.json` |
| 2 | The README begins **below the file list**: y = 1,198–5,544 px at 1280×900, about 41 px per root entry. The first viewport is the header, the About (description, website, topics) and the files. On mobile, About and topics come first. | `firstscreen/light-1280.json` + `api/root/*.json`; screenshots `firstscreen/firecrawl-repo-viewport-*.png` |
| 3 | **Sanitizer.** `style` and `class` are stripped and `id` gets a `user-content-` prefix. `align`, `width`, `height`, `alt` and `title` survive. GitHub adds `style="max-width:100%"`, and `max-height:<height>px` when a height is given. Every `<img>` is wrapped in a link to itself (`target=_blank`). `<details>/<summary>`, `<kbd>`, `<sub>/<sup>`, `<mark>`, `<table>` with `width`/`valign`, and `<h3 align>` survive. Inline `<svg>`, `<iframe>`, `<style>`, `<input>`, `<object>`/`<embed>`, raw `<video>` and `<figure>/<figcaption>` tags are removed or escaped. | Markdown API probe: `sources/sanitizer-probe.md` → `sources/sanitizer-probe.out.html`. Public reference allowlist: [html-pipeline v2 sanitization_filter.rb](https://github.com/gjtorikian/html-pipeline/blob/v2.14.3/lib/html/pipeline/sanitization_filter.rb) (`sources/html-pipeline-v2-sanitization_filter.rb`). [github/markup README](https://github.com/github/markup#readme): "sanitized, aggressively removing… script tags, inline-styles, and class or id attributes" |
| 4 | `<picture>` with `<source media=…>` is preserved, including **`(prefers-color-scheme: dark)` and `(max-width: 600px)`**. GitHub wraps it in `<themed-picture>`. `#gh-dark-mode-only` / `#gh-light-mode-only` fragments still work. | Probe output (above); [Docs: "The `<picture>` HTML element is supported"](https://docs.github.com/en/get-started/writing-on-github/getting-started-with-writing-and-formatting-on-github/basic-writing-and-formatting-syntax#the-picture-element); [GitHub blog 2025-04-18](https://github.blog/developer-skills/github/how-to-make-your-images-in-markdown-on-github-adjust-for-dark-mode-and-light-mode/); [changelog 2021-11-24](https://github.blog/changelog/2021-11-24-specify-theme-context-for-images-in-markdown/); live use in browser-use l.75–78 (mobile + dark sources) |
| 5 | **External images go through Camo** (`camo.githubusercontent.com`). In-repo relative images are served from `github.com/<o>/<r>/raw/…` → `raw.githubusercontent.com`, not through Camo. `raw.githubusercontent.com` serves SVG as `image/svg+xml` with CSP `default-src 'none'; style-src 'unsafe-inline'; sandbox`. Camo's open-source default size cap is 5 MB (`CAMO_LENGTH_LIMIT`). **GitHub's production cap is unknown.** | Probe output; `curl -I` headers captured during this round (raw SVG of browser-use); [Docs: About anonymized URLs](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-anonymized-urls); [atmos/camo server.coffee l.18](https://github.com/atmos/camo/blob/master/server.coffee) (`sources/atmos-camo-server.coffee`) |
| 6 | **SVG in `<img>` runs in "secure animated mode".** Declarative animation runs, while script, external resources and interactivity do not. In Chromium both **CSS `@keyframes` and SMIL `<animate>`** advance in an `<img>`: in the probe both rectangles moved from x≈10 to x≈234 at 3 s. Live examples on GitHub: browser-use (CSS keyframes + `prefers-reduced-motion`) and Scalar (CSS keyframes + `foreignObject` + `@media` inside the SVG). **Safari/Firefox not tested.** A 2024 report says the `foreignObject` trick failed in Safari 18.0.1. | [W3C SVG Integration, secure animated mode](https://www.w3.org/TR/svg-integration/); `probes/smil-css-probe.svg` → `probes/smil-css-t0.png`, `probes/smil-css-t3000.png`; `renders/browser-use-which-product-t500/t5000.png`, `renders/scalar-title-t500/t5000.png` (pixel diff non-empty); Safari report: [gist comment 2024-10-18](https://gist.github.com/privatenumber/0b3db759ca8c90103360603ff3d49893) |
| 7 | **Fonts and images inside an SVG.** External web fonts and `<image href="https://…">` will not load (secure mode plus CSP). Good READMEs use system font stacks (Scalar: `-apple-system, … "Noto Sans", Helvetica, Arial`; `ui-monospace` stack) or outlines. Base64-embedded rasters appear in the wild (Serena block diagram l.78), but I did not test them separately. | W3C spec (row 6); `heroes/scalar/hero-left-light.svg`; `heroes/serena/block-diagram.svg` |
| 8 | **Animated GIFs respect reduced motion.** GitHub follows the system reduced-motion setting by default and lets users disable autoplay; paused GIFs get play/pause controls. The changelog names "animated images, like GIFs" and does not mention SVG, so **an SVG must carry its own `@media (prefers-reduced-motion: reduce)`** (browser-use does this nine times). | [changelog 2022-05-19](https://github.blog/changelog/2022-05-19-option-to-prevent-animated-images-from-playing-automatically/); `heroes/browser-use/which-product-dark.svg` |
| 9 | **Video.** A bare `https://github.com/user-attachments/assets/<uuid>` line becomes `<details open><summary>file.mp4</summary><video controls muted style="max-height:640px; min-height:200px">`, with **no autoplay and no loop**. The `src` is a signed URL that expires (`X-Amz-Expires=300`) and is re-signed on each render. A raw `<video>` tag is stripped (row 3). Upload limits: images/GIFs 10 MB; video **10 MB on free plans, 100 MB on paid**; `.mp4/.mov/.webm`, H.264 recommended. Uploads happen in issue/PR/comment boxes, and the docs do not mention README editing. **BubiApps-LTD's plan is unknown.** | `sources/video-embed-probe.out.html` (basic-memory l.311); [Docs: Attaching files](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/attaching-files) (`sources/gh-docs-attaching-files.md`) |
| 10 | **Relative paths** are recommended and are rewritten per branch. In a **private** repo, relative images show only to viewers with read access. MIA is private until launch, so visuals will look broken to anyone without access until then. | [Docs: basic formatting, Images](https://docs.github.com/en/get-started/writing-on-github/getting-started-with-writing-and-formatting-on-github/basic-writing-and-formatting-syntax#images); [Docs: About READMEs, relative links](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-readmes) |
| 11 | README content beyond **500 KiB is truncated**. GitHub auto-generates an Outline (TOC) from headings, so a hand-written TOC is optional. | [Docs: About READMEs](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-readmes) (`sources/gh-docs-about-readmes.md` l.35, l.37–40) |
| 12 | **Social preview** (link cards on X, Slack, Discord): PNG/JPG/GIF under 1 MB, at least 640×320, 1280×640 best. Transparency is supported. | [Docs: social media preview](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/customizing-your-repositorys-social-media-preview) (`sources/gh-docs-social-preview.md` l.23, l.35) |
| 13 | **Topics:** at most 20, lowercase letters, numbers and hyphens, at most 50 characters each. They appear in the first viewport (row 2). | [Docs: topics](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/classifying-your-repository-with-topics) (`sources/gh-docs-topics.md` l.35–37) |
| 14 | **GitHub mobile app:** **not verified.** One unverified user report says `prefers-color-scheme` always resolves to light in the iOS/Android apps. Design the light variant as the safe default and make the `<img>` fallback the light asset. | Search result only ([RodrigoTomeES/prefers-color-scheme-hack](https://github.com/RodrigoTomeES/prefers-color-scheme-hack)); no device test this round |

## 6. Recommended README skeleton for MIA

**Target:** 250–350 lines and 1,300–1,800 words, around the median of the sample. Use at most 3 badges (license AGPL-3.0, latest release, CI status, only once a public release exists). No language wall, no emoji headings. Everything technical links into `docs/`. Every claim must be reproducible on demo data or a real install (diagnosis §4, C-03).

| # | Section (H2 text is a suggestion) | One-line purpose | Visual | Length |
|---|---|---|---|---|
| 0 | Header (no H2) | Wordmark (O-05 logo) in a `<picture>` dark/light; **H1 = the value sentence**; one line under it naming sources, MCP, self-hosted and "no telemetry"; 3 links: Quickstart · Docs · Try the demo data | Wordmark SVG, ≤ 10 KB | 8–12 lines |
| 1 | Hero (directly under the header) | O-07 in one loop: real source icons → MIA (watching) → one MCP channel → agent (Claude/Codex marks) → question "Why does my app earn below the median?" → agent reads revenue + analytics + repo → answer naming a cause. Caption in italics, uv-style, saying what is shown. | Animated SVG in a `<picture>` with dark, light and `(max-width: 600px)` sources (section 8) | 1 block + 1 caption |
| 2 | "Talk to your data" (O-02) | 4–6 everyday report questions as **prompt code blocks** (Context7 style), each followed by "combines: RevenueCat + App Store Connect + repo". Then one recorded agent session | Animated SVG transcript from `infra/scripts/session_recording.py` (≤ 200 KB), or 1 screenshot | 30–40 lines |
| 3 | "Your agent's memory for each app" (O-02) | Notes, decisions, run logs, Obsidian-compatible export: what the agent remembers between conversations | 1 light/dark screenshot of the project memory page (needs C-04 fixes) | 12–18 lines |
| 4 | Quickstart: agent-first (O-01) | One command to start (`docker run …` once an image is published, C-01), then "connect your agent", then a paste-this prompt ("Set up my project and connect RevenueCat"), Langfuse/mem0 style. Manual path in one `<details>`. **Must be true on launch day: depends on P16.14/P16.10 and the C-02 loopback fix.** | Optional terminal SVG (the existing `docs/assets/readme-install.svg` updated) | 20–30 lines; first command ≤ about 1 screen below the hero |
| 5 | "How it works" | Sources → versioned DuckDB + Parquet on your server → one MCP server → any agent. Three rules in one line each: MIA does not compute metrics (your agent does); every answer carries provenance; ad changes need your approval | One static diagram SVG (browser-use FIG style; a still frame of the hero is fine) | 10–15 lines |
| 6 | "Sources" | Grid of real provider marks (local SVGs from `panel/src/sources/marks/`, **M08 approval**), each linking to its guide, with an honest status column: verified on a real account vs. documented | Table with 16–18 px inline icons (Twenty style) | 25–30 lines |
| 7 | "Safe by design" | Ad-account writes only after per-action human approval; credentials never shown again; no telemetry; one container, one data folder. One plain sentence each (OpenClaw style) | 1 screenshot of an approval card (optional) | 8–12 lines |
| 8 | "Who it is for / not for" | Indie and studio mobile devs with 1–20 apps spending hours in vendor dashboards. Not for: teams that want MIA to compute dashboards or KPIs (U-01) | none | 6–10 lines |
| 9 | "How MIA compares" | Category table, no named-competitor bashing: vendor dashboards, spreadsheets/BI, analytics/MMP suites, one-MCP-per-vendor setups, warehouse + ETL. Rows: self-hosted, cross-source, agent-ready, versioned history, approval-gated writes, cost. Long form in `docs/product/market.md` | Table | 12–18 lines |
| 10 | Docs · Community · Contributing · Security · License | Links only | none | 8–12 lines |

**What stays in the docs:** the per-connector setup, the full MCP tool list (about 90 tools, `docs/mcp/tools.md`), configuration, architecture/ADRs, the warehouse schema and the panel tour. GitHub MCP server and Playwright MCP show what happens when these live in the README.

## 7. First-screen spec: what a visitor sees in the first 5 seconds

**A. Repo page fold (1280×900 desktop, and the whole first screen on a phone):**
1. **About description** must hold the value sentence. Suggested shape (wording is the copy team's job): "Self-hosted data layer for mobile apps: ads, revenue, store and analytics data in one place, served to your AI agent over MCP."
2. **Website:** getmia.dev once M02 is done. Until then, leave it empty rather than a placeholder.
3. **Topics** (≤ 20, all visible on mobile): for example `mcp`, `mcp-server`, `mobile-analytics`, `app-analytics`, `revenuecat`, `app-store-connect`, `google-play`, `firebase`, `ga4`, `duckdb`, `parquet`, `self-hosted`, `ai-agents`, `claude`, `mobile-growth`, `ad-network`, `mmp`, `data-warehouse`. Final list to be validated by the SEO track (O-08).
4. **Root file list:** each root entry pushes the README down about 41 px (23 entries ≈ 1,400 px). Moving tracking files out of the root would bring the README up, but this is a project-structure decision; record it and do not act on it here.
5. **Social preview:** 1280×640 PNG < 1 MB, a still of the hero (shown wherever the link is shared).

**B. README fold (first 900 px of the 838 px column on desktop; first about 700 px at 324 px on a phone):**
1. 0–90 px: the wordmark (light/dark), no badges above it.
2. 90–170 px: **H1 = value sentence** (≤ 12 words), plus one line naming sources, MCP, self-hosted and no telemetry.
3. 170–200 px: three text links, Quickstart · Docs · Demo data. At most 3 small badges, on the same line or none.
4. 200–680 px: **the hero animation** at 838×~470 (16:9). It must make sense at frame 0 and at the last frame, because GIF-style pausing does not apply to SVG but reduced-motion users get the static state. The question appears in the first 1.5 s and the answer text by about 8 s. Loop length 10–14 s.
5. 690–720 px: italic caption, e.g. "The agent answers from your own data; MIA stores and serves it, the agent does the math."
6. 740–900 px: the first lines of "Talk to your data" (2 prompt blocks visible). The install command arrives within the next screen.
7. **Mobile (324 px):** a dedicated hero variant via `(max-width: 600px)` in portrait or square layout. Fewer icons (the 6 most common sources). Question and answer text set at ≥ 14 px *rendered* size, i.e. ≥ 14 × (viewBox width ÷ 324) in SVG units.

## 8. Technique recommendation per asset type

| Asset | Technique | Byte budget | Why (evidence) |
|---|---|---|---|
| **Hero (O-07)** | **Animated SVG**, CSS `@keyframes` (SMIL also works), system font stack or outlined text, no external refs, no script. Wrap it in a `<picture>` with 3 sources: `(max-width: 600px)` mobile, `(prefers-color-scheme: dark)`, and a light `<img>` fallback. Include an `@media (prefers-reduced-motion: reduce)` final-state style. Plain SVG shapes are preferred over `foreignObject` (Safari behaviour unverified). | ≤ 120 KB per variant (browser-use 23 KB, Scalar 44 KB) | Rows 4, 6, 7, 8 in section 5; crisp at any DPR; text stays searchable/accessible via `<title>`/`<desc>` |
| Provider and agent marks inside the hero | Inline `<path>` copies of the local marks (an SVG `<image>` with a remote href is blocked). Owner approval M08 and the agent brand rules (Claude, Codex) still apply. | in hero budget | Row 7 |
| Product screenshots (panel) | PNG or WebP at **1676 px wide** (2× of 838), light + dark via `<picture>`, cropped to one task each (Dify style), from `panel/e2e/capture.spec.ts` (broken: C-05) | ≤ 250 KB each; ≤ 6 in README | Row 1; Dify/Twenty 49–131 KB; avoid Immich-size 1.9 MB collages |
| Agent conversation demo | Animated SVG transcript (existing `infra/scripts/session_recording.py`), monospace system stack | ≤ 200 KB | No autoplay limits for SVG; GIF text blurs and is heavy |
| Short real-UI motion (e.g. approval click) | GIF only if ≤ 6 s, ≤ 1200 px wide, **meaningful first frame**, ≤ 3 MB; otherwise MP4 | ≤ 3 MB | Row 8 (paused for reduced-motion users); browser-use 8.1 MB and VHS blank frame 1 are the cautionary cases |
| Walkthrough video (1–3 min) | MP4 H.264 uploaded as a `user-attachments` asset, bare URL on its own line, below the fold (after Quickstart). Never the hero. | ≤ 10 MB (free-plan limit; org plan unknown) | Row 9: click-to-play, muted, in `<details open>`, max-height 640 px |
| Architecture diagram | Static SVG (can be a still frame of the hero) | ≤ 40 KB | Supabase 19 KB, uv 9.5 KB |
| Social preview | PNG 1280×640 | < 1 MB | Row 12 |
| Wordmark | `<picture>` dark/light SVG (already the pattern in today's README) | ≤ 10 KB | Row 4 |

**Total budget for the README fold** (wordmark + hero + first screenshot): ≤ 400 KB. The whole README: ≤ 2.5 MB excluding the optional video.

---

## Open points for the CEO and owner
- **M08:** use of real provider and agent logos in the hero and sources grid. **M02:** domain for the About website field.
- **Agent-first Quickstart:** the skeleton's Quickstart (§6 row 4) is only honest once C-01 (published image), C-02 (credential link on loopback) and P16.14 (setup token) are done. Until then the README must show the current compose path.
- **Hero question:** the hero's question/answer story needs the planted demo story (C-03). Otherwise the README shows something the demo data cannot reproduce.
- **Root entries:** whether to move tracking files (RUNLOG.md, TODO.md…) out of the root to bring the README up. This touches the blueprint system and is not decided here.
- **Unverified:** GitHub mobile app rendering (dark mode, SVG animation) and Safari rendering of the hero. Check on a real device before launch.
