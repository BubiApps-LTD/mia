> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: readme-draft.md; readme-a.md + notes (base); readme-b.md + notes (grafts); `decisions.md` appendix A §4; the round-1 README persona judges and the copy judge (kept outside the repo); `discoverability.md`, `agent-setup.md`, `demo-story.md`, `alternatives.md`, `legal-brand.md`, `brand-voice.md`, `readme-teardown.md` in this folder; repo files cited inline; renders in `raw/readme-v2/`

# README v2: notes for the owner

The draft is `readme-draft.md`. It is 305 lines: 3 header lines plus 302 lines of README. It has 27 lines with TARGET and 11 lines with ASSET. Strip the three header lines when it becomes `README.md`.

## 1. Decision log

Notation: r2 is `readme-a.md` (the base) and r3 is `readme-b.md`. "Judge" names the file in the judge files (kept outside the repo; scores in [README](README.md)) and the line that raised the defect.

| # | What v2 does | From | Judge defect it answers |
|---|---|---|---|
| D1 | Keeps the r2 order and the brief: logo, name, "Talk to your app data.", descriptor, hero, quick start, then a status line. | r2 base (`decisions.md` appendix A §4) | copy-pool "Recommendation" |
| D2 | Adds a six-bullet "At a glance" block: what it is, who it is for, what it sees, what you get, what it never does, cost and license. | r3 "The brief" | `decisions.md` appendix A §4 graft 1 |
| D3 | Puts one plain status line under the quick start: pre-release, 8 of 17 connectors checked on a real account and 9 against docs, Meta, TikTok and AdMob named, no real ad write yet. There is also a full Status section near the end. | r3 Status, rewritten | skeptic:39,51; indie:29 |
| D4 | Uses one count everywhere: 17 connectors, which are 16 data sources plus ECB FX, with GitHub separate. 8 are checked on a real account and 9 on docs. The counts come from `backend/mia/connectors/*/connector.yaml` (`verification:` field), not from the stale prose in `docs/connectors/README.md`. | new | growth:74 ("16" vs "Seven … nine") |
| D5 | Drops every hero release number from the alt text. The hero and its caption follow the CEO copy deck (Play 4.12.0, GA4 paywall tap). | new | agentdev:61; growth:73 |
| D6 | Says the memory is kept per project, not per app. | new | indie:56 |
| D7 | Opens the question table with the reader's own questions, such as "Am I making money this week after ad spend and refunds?". No demo-app names appear in it. | r3 | `decisions.md` appendix A §4; skeptic:36 |
| D8 | Adds an attribution note: revenue per campaign needs an MMP or SDK attribution. It also adds a "which campaign to pause" row. | new | growth:59,84 |
| D9 | Adds a text trace of real tool calls (9 calls) with an "Answer:" paragraph. The answer is a TARGET because it depends on REC-1. | new | agentdev:95 |
| D10 | Adds "Is it heavy on my agent's context?". About 90 tools; Claude Code loads only the names. Answers are 8,000 tokens by default and 20,000 at most (`docs/mcp/sandbox.md:47`). The brief is under 8.5 KB (`docs/mcp/instructions.md:38`). | new | agentdev:16,81 |
| D11 | Adds a "Why not just CLAUDE.md?" bullet in the memory section and a CLAUDE.md / mem0 row in the comparison. | new | agentdev:97 |
| D12 | Answers "laptop or server" in Install. MIA catches up on missed days after downtime, but snapshots are recorded only while it runs. | new (`docs/connectors/framework.md:58`) | `decisions.md` appendix A §4 |
| D13 | Splits the quick-start lines so they fit 838 px, and uses `-s user`. At 324 px they still scroll. | new | indie:27; agentdev:66; growth:57 |
| D14 | Uses the real Codex `http_headers_helper` line in a TOML block, and gives Cursor its own bullet. | r3 | skeptic:37; indie:61 |
| D15 | Describes the setup token as a 60-minute setup step that ends with a long-lived token shown once. It is no longer offered as the everyday token. | new | skeptic:69 |
| D16 | Removes "about three minutes"; no timing claim remains. | new | agentdev:71; growth:68 |
| D17 | Removes the claim of project isolation per token. The README now says a new token reads every project unless you narrow it (`docs/mcp/server.md:26`). | new | skeptic:60 |
| D18 | Gives the CLA's purpose in the FAQ: dual licensing and the planned paid edition (ADR-0017). | new | skeptic:62,75,82 |
| D19 | Uses fair DIY cells ("add a git server", "add a memory tool", "you build it") and an honest "Why not dlt + DuckDB + the vendors' own MCP servers?" paragraph. | r2 table, reworked | skeptic:26; growth:38 |
| D20 | Adds an MMP row and a BI-on-a-warehouse row to the comparison. | new | growth:85 |
| D21 | Names growth and UA leads in studios next to developers in "Who is it for". | new | growth:84 |
| D22 | Adds a security-model box ("Where does my data go?", 7 bullets): egress allowlist, `mia mcp-calls` audit, read-only fine-grained PAT, the all-projects default, and the model-provider and exfiltration caveat. | r2 + new | skeptic:95,86 |
| D23 | Removes "CASE FILE", "Chain of custody" and "Fig. N", and uses no branded headings. | r2 | agentdev:31; `decisions.md` appendix A §4 |
| D24 | Shows the full install only once (the quick start; Install points back to it). The "never does" list also appears once, in At a glance; the ads section explains the rule. The sources appear twice, as a picture and as the two status lines, and there is no table. | new | indie:31,60; growth:76; skeptic:41 |
| D25 | Marks every link to a page that does not exist yet with TARGET. Memory links to a new `docs/memory.md`, whose spec is `docs/product/project-memory.md`. | new | agentdev:62 |
| D26 | Makes the hero its own ink card, so one file serves light and dark, with a square mobile source. This closes the gap where dark mode on mobile had no hero source. | new | agentdev:63; growth:75 |
| D27 | Puts every other visual in a light/dark `<picture>`, except the two animated terminals, which are their own ink cards. | new | growth:75 |
| D28 | Discloses the planted causes in the demo data, says the wording varies between runs, and drops "reproduce exactly". | new | skeptic:73 |
| D29 | Uses two badges in slate (#5a6578), which reads on both grounds. | new | `decisions.md` appendix A §4 (no badge wall) |
| D30 | Keeps "a small second brain in Markdown", the owner's phrase. Everything else follows brand-voice. | owner brief | — |

## 2. Assets

Sizes are the file's own pixels; each is shown at half size in the 838 px column. Nothing here may be made with an image generator: every asset is drawn in code or captured from MIA.

| id | file(s) | type | budget | shows | source of truth | regenerate |
|---|---|---|---|---|---|---|
| A01 | `docs/assets/brand/mia-logo.svg`, `mia-logo-dark.svg` (existing paths) | SVG paths | 240×80 shown, ≤10 KB | the M.I.A wordmark lockup and its caption | logo track (logo-v2) | re-export from the logo source; keep the paths so `test_brand.py:172` passes Superseded 2026-12-21: the owner chose the nameplate (decisions.md) |
| A02 | `docs/assets/readme/hero.svg`, `hero-mobile.svg`, `hero-static.png` | animated SVG ×2, PNG | 1676×838 ≤120 KB; 648×648 ≤90 KB (4:5 if the answer does not fit); PNG ≤300 KB | sources → MIA → MCP → your agent; the Snap Recipes question and answer from the copy deck | hero track (`followup/m08-hero/build_hero_compliant.py`) + REC-1 numbers | rebuild from the script; static = last frame |
| A03 | `docs/assets/readme/ask-week.svg` | animated SVG transcript | 1676×760, ≤200 KB | the Monday question on demo data: tool calls, row counts, answer | `infra/scripts/session_recording.py` (cap raised per R-01) on REC-1 | re-record the run |
| A04 | `docs/assets/readme/memory-brief{,-dark}.svg` | static SVG | 1676×900, ≤60 KB | the brief returned in a second conversation, and the first agent turn that uses it | demo memory notes (G-09) | template script, from the demo memory export |
| A05 | `docs/assets/readme/setup.svg` | animated SVG terminal | 1676×760, ≤150 KB | docker run → add-json → "Set up MIA with the demo data" → first answer | K4 clean-VM run of `scn_time_to_first_answer` (agent-setup.md §3.6), recorded with session_recording.py | re-record on each install change; replaces `docs/assets/readme-install.svg` |
| A06 | optional `docs/assets/readme/demo.mp4` | MP4 | ≤10 MB | narrated demo | media plan | not in the draft (GitHub never autoplays) |
| A07 | `docs/assets/readme/sources{,-dark}.svg` | static SVG | 1676×560, ≤40 KB | source names as text chips by kind, with a mark on the 8 real-account connectors | `backend/mia/connectors/*/connector.yaml` | generator script (new); vendor logos only after M08 |
| A08 | `docs/assets/readme/how-it-works{,-dark}.svg` | static SVG | 1676×700, ≤40 KB | the pipeline from sources through the store, MCP and your agent to proposal, approval and read-back | ARCHITECTURE.md | hand-made SVG with brand tokens |
| A09 | `docs/assets/readme/approval{,-dark}.png` | screenshot | 1676 wide, ≤250 KB each | one proposal card with its guardrails and Approve button | `panel/e2e/capture.spec.ts` on demo data (REC-4, C-05) | rerun capture |
| A10 | `docs/assets/readme/key-page{,-dark}.png` | screenshot | 1676 wide, ≤200 KB each | `/connect/<id>` after saving: "saved · never shown again" | `panel/e2e/capture.spec.ts` | rerun capture |
| A11 | `docs/assets/readme/why{,-dark}.svg` | static SVG | 1676×560, ≤30 KB | five neutral frames (store, subscriptions, ads, analytics, commits) → one question | brand tokens; no vendor UI (legal-brand §3.2) | hand-made SVG |
| A12 | social preview (repo Settings, not in the repo) | PNG | 1280×640, <1 MB, solid ground, text inside the central 1160×560 | the wordmark, MOBILE INTELLIGENCE AGENT, and the caption in §5 | logo track | export from the lockup source |

## 3. Docs pages to create (each is a TARGET link in the draft)

- **docs/getting-started.md**: the long form of Install. It covers every client (Claude Code, Codex, Cursor, Gemini CLI, VS Code, claude.ai and ChatGPT through HTTPS), a remote machine over an ssh tunnel, port conflicts, the three human-only steps, the single-use-link fallback, and a throwaway demo container (AS-8). Until the first release it also holds the build-from-source path. Each failure case gets a symptom and a fix.
- **docs/use-cases/README.md**: the catalogue of questions, one row per question. Each row gives the sources it reads, whether it needs an MMP, and a link to a worked example. It also serves as the "what can I ask" page, so a separate docs/questions.md is not needed.
- **docs/use-cases/why-revenue-dropped.md**: the hero story worked end to end on demo data. It shows the question, the tool calls, the SQL the agent wrote, the commit, the planted cause, and what a real account would show differently. The numbers come from REC-1.
- **docs/memory.md**: the user page for project memory. It covers what is saved (findings, not figures), the 8 hub notes, revisions and screening, the 8.5 KB brief, Obsidian export and import (`memory_export`, `memory_import`), turning memory off per project, and why this differs from CLAUDE.md. It is written from `docs/product/project-memory.md`.
- **docs/alternatives.md**: the dated comparison with sources, prices and a correction procedure. Every cell has a link. The draft is in `research/2026-12-21/alternatives.md` §10.
- **docs/security/privacy.md**: what leaves the machine, sorted by destination. It covers the connector allowlists, the model provider (everything the agent reads), GitHub, the absence of telemetry, how to check with `mia mcp-calls`, and the limits (other MCP tools in the same client can carry data out).
- **docs/demo-data.md**: the three fictional apps, what is synthetic, the planted causes listed openly, what the demo cannot show, and how to remove it.
- **docs/faq.md**: the README FAQ plus the long tail (ROAS, internal AGPL use, CLA, name clashes, laptop vs server, team roles).

## 4. GitHub About description (≤350 characters; the limit is unverified, discoverability.md:23)

- **A, entity first (314 characters):** MIA (Mobile Intelligence Agent) is an open-source, self-hosted MCP server for mobile apps. It keeps App Store Connect, Google Play, RevenueCat, Google, Meta, Apple and TikTok Ads, GA4, AdMob, MMPs and your code in one store on your server, with a memory per project, for the AI agent you already use. No telemetry.
- **B, main line first (288 characters):** Talk to your app data. MIA (Mobile Intelligence Agent) is a self-hosted MCP server that gives your AI agent your ads, subscriptions, store, analytics and code in one SQL store with dated history and a memory per project. Ad changes run only after you approve them. No telemetry. AGPL-3.0.

Default: A, because repo search reads only the name, the description and the topics (discoverability.md:18,30), and A names the sources.

## 5. Topics (20, in order; discoverability.md §3)

mcp-server, mcp, model-context-protocol, app-store-connect, revenuecat, google-play, mobile-analytics, self-hosted, duckdb, google-ads, apple-search-ads, meta-ads, ga4, admob, appsflyer, user-acquisition, mobile-marketing, agent-memory, ai-agents, parquet

Social-preview caption, at most 7 words of value line: **M.I.A** / MOBILE INTELLIGENCE AGENT / *Talk to your app data. On your server.*

## 6. TARGET map (marker → what makes it true)

| Draft line | Claim | Depends on |
|---|---|---|
| 25 | release badge | first tagged release P12.09 (M19) |
| 39 | hero, caption and alt text | G-01, G-02, G-05, G-08 and REC-1 (demo-story §1, §4, §5) |
| 48 | the three-line quick start | P12.09/M19 image; AS-1 key volume; AS-5 `mia agent-header` (M33 option 2); AS-6 setup prompt; AS-7 demo reads before admin password (M33b) |
| 78 | demo answers to the table questions | G-01…G-10 |
| 80 | tool trace and answer | REC-1; G-01…G-08; R-01 |
| 99 | use-cases link | new page (§3) |
| 114 | memory link | new page (§3) |
| 122 | Start MIA / install.sh picking a free port | P12.09, AS-1; AS-2, AS-3 |
| 126 | Claude Code holds no token | AS-5, M33 option 2 |
| 128 | Codex helper | AS-5 |
| 134 | setup-token for Cursor, Gemini CLI and VS Code | P16.14 (M33), P17.21 |
| 135 | remote machine helper | AS-5, AS-9 |
| 140 | agent-driven setup | AS-6, AS-7, C-02 loopback fix for `connection_credential_link`; end to end P17.32 |
| 142 | admin password and key backup page | P16.15 |
| 146 | single-use link fallback; throwaway demo | P16.10 (M32); AS-8 |
| 170 | getting-started link | new page |
| 202 | single-use review link from chat | P17.27 (M31) |
| 224 | privacy.md | new page |
| 239 | alternatives.md | new page |
| 261 | status list and every count | recheck on release day, P12.10 |
| 289 | demo data contents | G-01…G-12 |
| 294 | FAQ link | new page |

G-xx, REC-x, AS-x and R-01 are proposals in `research/2026-12-21/demo-story.md` and `agent-setup.md`. They are **not yet TODO tasks**, so opening them is a prerequisite. Today `mia agent-header` and `mia setup-token` do not exist in `backend/mia/cli.py`, and no image is published.

## 7. Repo tests the swap breaks (run in a scratch copy of the repo, worktree venv)

The baseline (today's README) passes all 6 tests. With v2 as README.md:

- **`infra/scripts/test_public_repo.py::test_readme` FAILS.**
  - First cause: `docs/assets/readme/ask-week.svg is missing` (the first Markdown image, :45).
  - With stub assets and stub pages in place it PASSES: it finds `## Install…`, steps 1–3, the needles at :57 (inside the build-from-source `<details>`), and "does not compute metrics".
  - `assert_links_resolve` (:65) then needs 9 Markdown-link targets to exist: docs/alternatives.md, docs/assets/readme/ask-week.svg, docs/assets/readme/setup.svg, docs/demo-data.md, docs/faq.md, docs/getting-started.md, docs/memory.md, docs/security/privacy.md, docs/use-cases/README.md.
- **Not checked by any test, but they would break on GitHub:** 15 HTML `src`/`srcset`/`href` targets. These are A02 (×2), A04, A07–A11 (light and dark), and docs/use-cases/why-revenue-dropped.md. Proposal: extend `assert_links_resolve` to HTML attributes.
- **PASS with v2:**
  - `test_brand.py:172` (logo picture before the heading; it still reads `docs/assets/readme-install.svg`);
  - `test_install_sh.py` (README mentions `deploy/install.sh`);
  - `backend/tests/unit/test_connector_verification.py:98` (the Docs-verified line lists exactly the 9 docs-level connectors);
  - `lang_check.py README.md`;
  - `docs_check.py`.
- **Need edits when the target install ships:**
  - P17.32 must move the :57 needles from the compose path to `docker run`, `-v mia-keys:/keys` and `headersHelper`.
  - `test_brand.py:178` must point its colour and mono check at `docs/assets/readme/setup.svg` once readme-install.svg is retired.
- `metrics_guard` checks warehouse files only, so it does not apply.

## 8. Render evidence (local approximation, not GitHub's stylesheet)

Rendered from `raw/readme-v2/work/build.py` (markdown-it, GFM-like, HTML on) and `shoot.mjs` (Playwright). Assets that do not exist yet are labelled placeholders at their planned aspect ratios. The hero stand-in is `followup/brand-board/hero-a-recoloured.svg`.

- **838 px:** the hero runs 323–742 px and **the quick start ends at 912 px**. The status line ends at 1040. The page is **11,705 px** long in both light and dark.
- **324 px (390 px phone):** the square mobile hero runs 459–783 and **the quick start ends at 1001 px**. The page is **16,517 px**. Every code block and the comparison table scroll sideways; at 838 only the build-from-source `claude mcp add` line scrolls.
- **On GitHub the README starts about 1,400 px down the repo page** (23 root entries), so only the logo and name are above the fold there. Nothing in the README can change that; fewer root files can.
- **The hero stand-in still shows round-1 copy** ("38% to 21%", "v2.4.0", "3f2c1a9", "trial-to-paid"). That contradicts the copy deck and the v2 alt text. It is the hero track's fix, not the README's.
- On the dark page the ink card almost merges with #0d1117. A 1 px #283450 border on hero, A03 and A05 is needed.
- Three critique rounds: r1/ and r2/ were inspected and fixed (see work/), and the final round was inspected (work/r3/ slices).
- **NOT RUN:** a real GitHub render (the GitHub markdown API was not used, to keep the draft private); the GitHub mobile app; Safari; `gate docs:check` and `verify` on the real repo.

## 9. Open questions for the owner (each with my default)

1. Vendor logos (M08). **Default:** text chips until permission is recorded.
2. Is M33 option 2 (header helper, no token in config) and AS-5 the target? **Default:** yes. The quick start is written for it.
3. Keep the demo app names (Puzzle Pals, Habit Harbor, Snap Recipes)? **Default:** keep.
4. Ship a throwaway demo container (AS-8)? **Default:** yes, documented in getting-started.
5. Which ChatGPT plans can add a remote MCP server? **Unknown.** **Default:** say "needs HTTPS" and link remote access; no plan names.
6. Cursor's tool cap. **Unknown** (agentdev:87: forum posts only). **Default:** do not mention it.
7. Keep "a small second brain in Markdown". **Default:** keep it, since it is your phrase. It appears once.
8. The MMP, BI and PostHog cells in the comparison are not checked against vendor docs. **Default:** verify them in docs/alternatives.md before launch; otherwise drop the rows.
9. Badges. **Default:** two (license, release); no CI badge while CI is dispatch-only.
10. Reduce the 23 root entries so the README rises on the repo page. **Default:** yes, as a separate task.
11. Platform terms (M12) for describing ad-write support. **Default:** keep "propose … approve" wording and no "official"/"partner".
12. Add a "built with agent assistance" line. **Default:** no line in the README; mention it in CONTRIBUTING if at all.
13. Hero stand-in copy mismatch (§8). **Default:** the hero track rebuilds it from the copy deck before the swap.
14. `docs/connectors/README.md` says App Store Connect and Google Ads "follow in the pilot", but their YAML says `account`. **Default:** fix the prose in the swap PR.
15. `docs/mcp/server.md` says both "the tool list is the same for every token" and "a token may see a different list" (P3.09). **Default:** the README makes no claim about it; fix the doc.
