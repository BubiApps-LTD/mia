# Public-readiness research (December 2026)

> Last updated: 2026-12-21 — public-readiness plan · Source: the CEO research round of 2026-12-21 (two workflow runs, judge files and the CEO plan, kept outside the repo); owner approval and answers of 2026-12-21 · Output: phases P20–P25 in [TODO](../../../TODO.md), [decisions.md](decisions.md)

**Question.** What must change before the MIA repository goes public, so that a developer who lands on it understands it on the first screen, starts it with one command, lets their own agent set it up, gets a true answer on demo data within minutes, and trusts what they see? The owner's items were O-01 (agent-first setup), O-02 (value #1: talk to your data plus agent memory), O-03 (README), O-04 (panel UX), O-05 (logo), O-06 (animation, video, GIFs), O-07 (animated hero), O-08 (natural, searchable repo) and O-09 (the CEO owns the product). The CEO added C-01…C-08 ([decisions.md](decisions.md) §7.2).

**Verdict.** Not public in the present state: setup is about 14 human steps, the demo data holds no story, the panel reads as a settings app, and "all app data behind one MCP server" is no longer unique ([decisions.md](decisions.md) §1).

## Method

Two rounds, each run as a workflow of fresh agents: round 1 in one run, round 2 as a design run followed by a judge run. The CEO wrote [diagnosis.md](diagnosis.md) first from three code explorations, and every agent built on it.

- **Round 1: research and first designs (35 agents).** Eleven research tracks (the research files below), three logo directions, three hero directions, two panel directions, two README drafts, then ten blind judges: a logo judge, a hero judge, three panel personas (solo developer, growth lead, self-host/DevOps), four README personas (solo developer, growth lead, a skeptical HN reader who checked claims against the code, an agent developer who tried the client syntax) and one README copy judge from another model family (Codex pool). A critic pass listed gaps and unsupported claims; four follow-ups added a permission-free hero, one token set and brand board, the human pages at 390 px, and a WebKit/Firefox render check.
- **Round 2: one improved design per topic, judged again.** Four designers built logo v2, hero v2, panel v2 and README v2 on the CEO's round-2 brief ([decisions.md](decisions.md) appendix A). The same ten judges scored each new version blind, next to the current asset and the round-1 candidates.
- **Cross-family judges.** The README copy judge ran on another model family (Codex pool, gpt-6.2-sol). One cross-family visual judge (Antigravity, gemini-4-neon) scored the logo, hero and panel image sets independently.
- **Gate.** Mean ≥ 8 and every dimension ≥ 6, from two judges, one of them of another family. No design passed both families, so no third round ran (the rule allows two): every defect became an acceptance item (table below) and the gate (G-JUDGE) is measured again on the built product.
- **Evidence.** Code claims cite `path:line` in this worktree; web sources were fetched on 2026-12-21 and are listed in each file.

Raw material (fetched pages, captures, renders, PNGs, judge files, workflow output, vendor logo files) stays outside the repo for copyright and size reasons. A cited `raw/…` or `followup/…` path, or a bare evidence file name such as `contact.png`, is raw material, missing on purpose, not a broken link. Line numbers refer to the worktree of 2026-12-21. The files are research input: where they disagree with [decisions.md](decisions.md) or an ADR, those win (table below).

## Files

| File | What it holds | Main finding | Feeds |
|---|---|---|---|
| [diagnosis.md](diagnosis.md) | The verified product state on 2026-12-21, from three code explorations | No published image; first token needs the panel wizard; demo data ends 2026-09-30; panel has no Home; capture pipeline broken | every phase |
| [agent-setup.md](agent-setup.md) | Agent-first setup design: AS-1…AS-9, client matrix, M31/M32/M33 options, README quick start | Claude Code and Codex can run a local command that prints the auth header, so 3 human steps without copying a token are possible; the loopback key-page refusal is a 3-line bug; port 8790 is hard-coded | P20.02–P20.04, P20.07, P21.01–P21.07 |
| [demo-story.md](demo-story.md) | The planted demo story, known truths, generator items G-01…G-14, story eval S0–S6 | A real, documented RevenueCat pitfall: a Google Play product ID carries `:base-plan`, the paywall code looks up the short ID, so "Start free trial" silently fails on Android; trial starts fall from 7 % to 2 %; every step is readable with today's tools and tables | P20.06, P22.01–P22.08 |
| [demo-names.md](demo-names.md) | The coined demo app names and their store and web search (2026-12-22) | Mossy Riddle, Cedar Ritual and Saffron Ladder clear the App Store (five countries), Google Play and the web; seven other candidates fail or stay alternates | P22.01 |
| [alternatives.md](alternatives.md) | Competitor map and honest positioning, December 2026 | `docs/product/market.md` is out of date in six places; Meta, TikTok, AppsFlyer, Adjust and Tenjin ship MCP servers; hosted "one MCP" services appeared; the strongest single alternative is PostHog Cloud; MIA's verifiable difference is the combination | P25.05, P25.06 |
| [discoverability.md](discoverability.md) | GitHub search, Google and LLM answers; description, topics, directories, `llms.txt` | People search "<source> mcp"; nobody types "mobile intelligence agent"; GitHub search reads only name, description and topics; always "MIA (Mobile Intelligence Agent)" on first use | P25.08, P25.09 |
| [readme-teardown.md](readme-teardown.md) | 20 public READMEs measured on github.com | The README starts 1,198–5,544 px down the repo page; the column is 838 px (324 px on a phone); an animated SVG works inside `<img>`; video does not autoplay; first screen ≤ 400 KB | P25.03–P25.06 |
| [launch-playbook.md](launch-playbook.md) | How comparable tools got their first 1–5k stars (2025–2026) | The first 72 hours set the first month; a result seen in 25 seconds beats an explanation; privacy claims are audited from the code within hours; HN and most subreddits forbid generated text, so the owner writes every post | P25.09 |
| [brand-voice.md](brand-voice.md) | Brand idea, name treatment, lines, voice, colour, type, motifs | "MIA collects. Your agent analyzes. You decide."; main line "Talk to your app data."; violet retired; eye, crosshair, seal template and stamps banned | P23.02, P23.04, P24.08 |
| [legal-brand.md](legal-brand.md) | Agency-style branding law, name clearance, vendor-mark terms | A serious tone and three letters are legal; the risk is stacking cues; bare "MIA" as a trademark is high risk; without written permission only RevenueCat, AppLovin and GitHub logos are defensible; the Apple logo is forbidden | P23.03, P23.04, M08, M09 |
| [ux-audit.md](ux-audit.md) | Heuristic audit of every panel route and the wizard (X-01…X-42) | 42 findings (4 blockers, 19 major, 17 minor); the November round fixed configuration flows, but the panel does not show that the product works | P20.04–P20.06, P24.01–P24.09 |
| [design-mobbin.md](design-mobbin.md) | Screen-by-screen panel spec from Mobbin (133 screens reviewed, 60 kept) | The panel is the human console of an agent-first product: is data fresh, what did the agent do, approvals, keys, access | P24.01–P24.09 |
| [media-plan.md](media-plan.md) | Every launch visual: 14 assets, recordings REC-0…REC-6, video storyboard, `media.json` and `media:check` | Every asset comes from one source with one command; the gate fails when an asset is older than its source | P25.01–P25.04, P25.07 |
| [readme-draft.md](readme-draft.md) | README v2 draft (TARGET and ASSET markers) | "Show first" base plus "The brief" and an honest status section; judged 7.00–7.57 (personas) and 6.60 (copy) | P25.06 |
| [readme-draft-notes.md](readme-draft-notes.md) | Decision log, asset list and open items behind the draft | Each draft choice traced to a judge line or a repo fact | P25.04–P25.06 |
| [panel-design.md](panel-design.md) | Panel v2: one system, two themes, 21 screens, one fixture with one "now" | Home `/`, Activity, unified Approvals, three-pane Data explorer, Agents & access; every number derived from the fixture | P20.05, P24.01–P24.09 |
| [panel-mockups/](panel-mockups/README.md) | The 21 panel v2 screens and the status strip as static HTML | The look-and-layout reference (Apple marks replaced by text tiles) | P24.01–P24.09 |
| [hero-design.md](hero-design.md) | Hero v2 "Signal flow": beats, layout, marks status, checks, self-critique rounds | One frame tells the whole story; an 18 s loop that starts and rests on the complete frame; desktop and phone files | P25.03 |
| [hero-builder/](hero-builder/README.md) | `build_hero_v2.py` and `check_hero.py` | The prototype generator and its rule checker | P25.03 |
| [logo-v3/](logo-v3/README.md) | The owner-approved nameplate draft as outlined SVGs, with the two comparison sheets | The geometry and colour reference of the logo (all bone; the `M` in the double rule as square mark) | P23.01 |
| [brand-tokens.json](brand-tokens.json) | One token set for panel and site (primitive, light, dark) | Ink `#0b1220`, paper `#f6f5f0`, one brass `#d2aa55` (`#7f5c12` as text on light); 85 contrast pairs pass | P23.02 |
| [decisions.md](decisions.md) | The binding decisions, the owner's answers of 2026-12-21, the plan-to-TODO ID map, the round-2 brief and the CEO answers | — | P20–P25 |

## Owner decisions of 2026-12-21

Full text in [decisions.md](decisions.md) §0.

1. The plan is approved.
2. **Source marks:** real vendor logos, unmodified, in official colours, static, in a "works with" context, with a trademark footnote. The Apple logo is never used; Apple sources are a text tile in the same tile shape. One flag switches every surface to the permission-free variant (P23.03).
3. **Setup bundle:** M31 option 1 (per-action review page, re-authentication every time), M32 option 1 (printed single-use link), M33 option 2 (setup token only from `mia setup-token`, never printed to logs) plus the token-less header helper `agent-header`, and the setup principal may read demo data while the install holds only demo data. M40 and M41 at the TODO recommendations: new knowledge is written directly, owner-confirmed text changes go to review; figures only with a date and a source.
4. **Logo:** the owner rejected the judges' pick (Insignia v2) and chose the **nameplate**: `M.I.A` in heavy condensed sans capitals with `MOBILE INTELLIGENCE AGENT` beneath, inside a double-ruled rectangle ([decisions.md](decisions.md) §2.1). Palette tokens and the spelling rule (prose "MIA", drawn lockups `M.I.A` with two stops and no trailing stop) stay; violet is retired.

## Where a decision overrides the research

| Research said | Decision |
|---|---|
| brand-voice §2.2: interpuncts (`M·I·A`) in drawn lockups | The owner's spelling: `M.I.A`, two stops, no trailing stop |
| brand-voice §5.3, §6 and media-plan §3.3: IBM Plex Sans wordmark, aperture or seal as mark candidates; hero-design and the round-2 brief: Insignia v2 | The nameplate (decisions.md §2.1); each such place carries a "Superseded 2026-12-21" line |
| legal-brand §3: launch with text chips only (option A) | Real marks except Apple, with a one-flag permission-free variant (decisions.md §0) |
| hero-design §12 Q1: ship `hero-free.svg` by default | `hero.svg` with real marks, Apple as text tiles; the free variant stays one flag away |
| agent-setup §5: M31/M32/M33 not decided | M31 option 1, M32 option 1, M33 option 2 + helper + M33b yes |
| hero-design, demo-story, the round-2 brief: "Snap Recipes", "Commit #212", "per install", "ECB FX rates" tile | Demo apps are renamed (P22.01); "PR #212", no "per install", no ECB tile (J-06, J-08) |
| panel-design and panel-mockups: a second human user | One administrator this round |

## Round-2 judge scores

Scale: 8 = shippable as is. Gate: mean ≥ 8 and every dimension ≥ 6, from two judges (one of another family).

| Topic | Judge | Current asset | New version | Gate |
|---|---|---|---|---|
| Logo | identity design judge | 4.33 | **7.00** (Insignia v2; letterhead 5.33, first Insignia 5.67) | not met |
| Hero | motion and README judge | round-1 version 6.17 | **7.33** (real marks) = **7.33** (permission-free) | not met |
| Panel | solo developer | 4.83 | **7.50** | not met |
| Panel | growth lead | 4.17 | **7.33** | not met |
| Panel | self-host / DevOps | 4.67 | **7.33** | not met |
| README | solo developer | 5.57 | **7.29** | not met |
| README | growth lead | 5.29 | **7.57** | not met |
| README | skeptical HN reader (checked claims against the code) | 5.29 | **7.00** | not met |
| README | agent developer (tried the client syntax) | 5.43 | **7.43** | not met |
| README copy | other family (Codex pool, gpt-6.2-sol) | 6.00 | **6.60** | not met |
| Logo | other family, visual (Antigravity, gemini-4-neon) | 4.33 | **7.83** (Insignia v2; first Insignia 6.83, letterhead 6.00, seal 5.33) | not met (mean) |
| Hero | other family, visual | round-1 version 5.33 | **8.67** (real marks), **8.50** (permission-free) | met |
| Panel | other family, visual | 4.33 | **8.33** | met |

Both families picked the same versions; the visual judge of the other family scored 0.8–1.3 points higher. Because the gate needs both judges, hero and panel also count as "not met". Every new version beat its predecessor with every judge (1.2–3.2 points with the Claude judges, 0.6 with the Codex copy judge); no judge preferred a current asset. The logo result is superseded by the owner's choice of the nameplate.

**Common ground of the judges.** (1) The biggest flaw of the README and the panel is not design but showing unbuilt things as built: the top install command, "PROPOSED" panel parts, a demo answer written by hand instead of recorded. (2) The README should be about a third shorter, with the install higher. (3) Numbers must be single-sourced (the connector count differed in three places). (4) A helper that creates tokens through `docker exec` makes any agent that can reach Docker an administrator; this must be stated plainly.

## Defects carried into implementation (acceptance items)

Plan IDs are mapped to TODO IDs ([decisions.md](decisions.md) §7.1). J-01, J-02 and J-38 were raised against Insignia v2 and are re-read for the nameplate.

| # | Defect | Raised by | Task |
|---|---|---|---|
| J-01 | Avatar: the plate sat at 0.74 scale, so the M was about 7 px in a 20 px circle (raise to 0.84). For the nameplate: the square reduction for favicon and avatar is legible at 16 px and survives a circular crop | logo | P23.01 |
| J-02 | The brass edge on white was 2.2:1. For the nameplate: the double-rule edge holds on white (deep brass `#7f5c12` or an ink-ruled light variant) | logo | P23.01 |
| J-03 | The social card used two type families and its caption was unreadable at a 400 px card width. For the nameplate: one type family on the social card, caption legible at 400 px | logo | P23.01 |
| J-04 | The dotted "M.I.A" spelling equals a musician's stage name; name search | logo | M09 (owner) |
| J-05 | The hero shows an empty panel for the first 1.8 s; the loop starts on the finished frame, holds it about 3 s, then replays the reads | hero | P25.03 |
| J-06 | Copy errors: "Commit #212" → "PR #212"; drop "per install" from the RevenueCat row (RevenueCat has no install data) | hero | P22.02–P22.04, P25.03 |
| J-07 | Labels are 9–10 px at 838 px; every label ≥ 11 px | hero | P25.03 |
| J-08 | "ECB FX rates" leaves the hero; source groups match the README (Attribution, Ad revenue) | hero, README | P25.03 |
| J-09 | 18 unnamed icons in the phone hero; source names under the icons | hero, README | P25.03 |
| J-10 | The Apple logo is not used; every source tile follows one treatment rule | hero | P23.03 |
| J-11 | Every "PROPOSED" label and designer note in the panel is a mockup marker; each is built or removed: token expiry and last call (built), activity export (built), decision on held memory writes (built, M40), second human user (removed) | three panel personas | P24.03, P24.04, P24.06 |
| J-12 | Missing approval states: wrong or expired code, apply failed, read-back mismatch, session expired, reject window | solo, DevOps | P24.04, P24.07 |
| J-13 | The disabled "Apply" button looks clickable in the dark theme | three personas | P24.01 |
| J-14 | The page says "or your password" but shows only a 6-digit code field | DevOps | P24.07 |
| J-15 | A trail (who, when, which tables were read) on every approval state and on the phone page | growth | P24.04, P24.07 |
| J-16 | The freshness counts measure two different things (connections vs project × source) and are unlabelled | growth, DevOps | P24.01, P24.02 |
| J-17 | Truncated text: "proposal assumed …", "by Claude …" | three personas | P24.02, P24.04 |
| J-18 | Internal language in operator text: "GEN 418", `actions_get`, `connection_credential_link`, `sql_page` | solo | P24.08 |
| J-19 | Data explorer: the SQL line contradicts the rows shown, columns are cut, the sidebar narrows only here, the project scope is not visible | three personas | P20.05 |
| J-20 | Home and Activity do not tell the same events; the empty state says "3 agents · 34 calls" but lists 2 agents and 29 calls; badges show while loading | solo, DevOps | P24.02, P24.03 |
| J-21 | "Quiet" (harmless) uses the same orange as "Blocked" | DevOps | P24.01 |
| J-22 | No System and security page: backup target, last backup, key status, two-step sign-in, sessions, ad-write master switch and its history | DevOps | P24.09 |
| J-23 | The README's top command must work on launch day; until then a visible "today: build from source" line; "Status" does not contradict the quick start; no version badge before the first tag | five README judges | P25.06, G-TRUTH |
| J-24 | The demo does not pollute a real install: the README runs the try-out in a separate, throwaway container (CEO answer S6 was not yet in the draft) | agent developer | P21.02, P21.07, P25.05, P25.06 |
| J-25 | One connector count: "16 data sources + an exchange-rate reference; 7 of the 16 tried on a real account" (the number is re-checked from the code at implementation) | four judges | P25.06 |
| J-26 | "It combines these five" names the same five things as the table columns; competitor rows are sourced or cut to 4 rows | four judges | P25.05, P25.06 |
| J-27 | The trust boundary is written plainly: an agent that can reach Docker is an administrator; the helper command requires that access | agent developer, skeptic | P21.07, P25.06 |
| J-28 | Context cost: the size of `tools/list` is measured in tokens and stated; an answer for clients other than Claude Code too | agent developer, solo | P21.06, P25.06 |
| J-29 | The "Where does data go?" section is exactly right: two destinations, the opt-in update check (`api.github.com`), "MIA only reads, never pushes" for the GitHub token, the memory-history pruning rule | skeptic | P25.05, P25.06 |
| J-30 | The README gets about 30 % shorter: install right after "What can I ask?"; "Who is it for" in one place, "Not for you if" higher up; each fact once | four judges | P25.06 |
| J-31 | Over-certain sentences: history ("the days MIA recorded"), the profit example, provenance on "every result", the AGPL answer (link to the licence), "Who is right?" → "Why do they differ?" | Codex pool, growth | P25.05, P25.06 |
| J-32 | A four-line path for the growth lead: asking without a terminal (claude.ai / ChatGPT, HTTPS set up once, a scoped token); one line on MMP and SKAN depth | growth | P25.05, P25.06 |
| J-33 | `docker exec mia mia agent-header` reads like a typo → a short command in the image: `docker exec mia agent-header`; the value type of the Codex key is verified in the real client | solo, agent developer | P21.03 |
| J-34 | The one-line `docker run` carries a version tag; the hardened path (read-only root, unprivileged) is shown as compose | skeptic | P21.07 |
| J-35 | At 324 px the quick-start code block hides the image name; lines are split short | three judges | P25.06 |
| J-36 | The use-case page the hero links to does not exist | skeptic | P25.05 |
| J-37 | The first proof is the developer's weekly question ("what is left this week after ads and refunds?"); the second recording ends with an ad decision and the approval card | solo, growth | P25.02 |
| J-38 | Social card: cramped tagline letter-spacing, an extra small trailing stop; the stops vanish in the 20 px horizontal lockup; the mark's inner hairline drops at ≤ 48 px. For the nameplate: no trailing stop, both stops survive small sizes, the inner rule may drop at ≤ 48 px while the plate still reads | other family | P23.01 |
| J-39 | One hero source tile (Adjust) is dark while the others are white; the "Memory" row has an empty value column; in the permission-free version BigQuery and the revenue sources share one glyph | other family | P25.03 |
| J-40 | The phone approval page header says "MIA" (the drawn lockup is `M.I.A`) and has no back link; Home says "five items" while the sidebar badges count 4 | other family | P24.02, P24.07 |

## Gates of this round

| Gate | Passes when |
|---|---|
| G-UX | P20 tasks closed; every human page has an exit; no blank screen; the four ux-audit blockers closed (X-14, X-18, X-25 in P20; X-08 in P24.04) |
| G-TEST | K1 per task, K2 + smoke at phase end; the area gate on critical paths (`writes:guard`, `mcp:parity`, `sandbox:test`, `secrets:test`) |
| G-REVIEW | No open in-scope blocker or major finding in the pool review |
| G-JUDGE | Logo, hero, panel, README: mean ≥ 8 and every dimension ≥ 6 from two judges (one of another family) with the defect list closed, or the version the owner chose with its defects closed |
| G-VISUAL | The CEO's clean-install walkthrough; every changed screen shown to the owner (approval point 2) |
| G-A11Y | Contrast pairs in tests; states are icon plus word; reduced motion shows a still frame |
| G-SETUP | Measured on a clean machine: 3 human actions, first demo answer within 3 minutes; M20 (a new person follows the README) is the owner's manual check |
| G-TRUTH | Every README sentence and number comes from a test, a recording or a document; no `TARGET` marker; `media:check` passes |
| G-LEGAL | No real intelligence-agency name in the repository (grep test); the mark policy follows owner decision 2; the trademark footnote exists |
| G-RELEASE | PRs merged, local gates pass |
