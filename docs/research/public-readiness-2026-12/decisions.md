# Public-readiness round decisions (2026-12-21)

> Last updated: 2026-12-21 — public-readiness plan · Source: the CEO decision draft, the CEO answers to the round-1 open questions and the round-2 design brief of 2026-12-21 (kept outside the repo), updated with the owner's approval and answers of 2026-12-21; research files in this folder; judge scores in [README.md](README.md).

The owner approved the CEO plan on 2026-12-21. This file is the binding summary for the implementers of phases P20–P25 in [TODO](../../../TODO.md). Where a research file in this folder says something else, this file wins; where this file and an ADR disagree, the ADR wins (source precedence in AGENTS.md).

## 0. Owner decisions of 2026-12-21 (binding)

| # | Question | Decision | Tasks |
|---|---|---|---|
| 1 | The plan | Approved. | P20–P25 |
| 2 | Source marks (S1, M08) | Real vendor logos, unmodified, in their official colours, static, in a "works with" context, with a trademark footnote. The Apple logo is never used: Apple sources (App Store Connect, Apple Ads) are a text tile in the same tile shape. One flag switches every surface (panel, hero, site, social card) to the permission-free variant. | P23.03, P25.03, P25.08 |
| 3 | Setup bundle (S2) | M31 option 1: a per-action review page with re-authentication every time; MCP keeps no approve tool. M32 option 1: a printed single-use link (15 minutes) when the client cannot open MIA's page itself; the key is still typed on MIA's page. M33 option 2: the setup token comes only from the `mia setup-token` command and is never printed to logs, plus the token-less header helper (`agent-header`). M33b: the setup principal may read demo data while the install holds only demo data. | P16.10, P16.14, P16.15, P17.27, P21.03, P21.04 |
| 3a | Memory writes (S4, M40) | The TODO recommendation: new knowledge is written directly; a write that changes owner-confirmed text is held for review and decided in Approvals. | P18.01, P24.04 |
| 3b | Figures in memory (S5, M41) | The TODO recommendation: a figure is stored only with a date and a source. | P18.02, P18.07 |
| 4 | Logo (S3) | The owner rejected the judges' pick (Insignia v2) and chose the **nameplate** concept (section 2.1). | P23.01 |

Questions S6–S13 of the plan were not contested and take the written defaults (sections 2 and 3).

**What the owner's approval does not cover.** Making the repository public, publishing an image (M19), a domain (M02), directory and registry listings, permission emails to vendors, any post or announcement, and anything paid each need the owner's explicit approval at the time.

## 1. Verdict

The repository does not go public in its present state. Four findings decide this:

1. Setup takes about 14 human steps, and the agent cannot get its first token without the panel wizard (`docs/panel/panel.md:47-56`). The page an agent sends for typing a source key is refused on the default loopback install (`backend/mia/mcp/connection_tools.py:1217-1222`).
2. The demo data holds no story: no trials, releases, GA4 events or repository, and it ends on 2026-09-30, so "last 30 days" returns nothing (`backend/mia/demo/generator.py:83-84`). The README has no true answer to show.
3. The panel reads as a settings app. It has no Home, does not show what agents did or whether data is fresh, and the Data page is one 46,781 px column.
4. The market moved. "All app data behind one MCP server" is no longer unique (three hosted products, plus PostHog Cloud). What can be verified as MIA's own is the combination: self-hosted, as-of history, repository reads, project memory, and ad changes approved outside the chat.

Current-state scores from blind judges (scale: 8 = shippable): logo 4.33, panel 4.17–4.83, README 5.29–5.57 (personas) and 6.00 (copy judge). Round-2 designs: logo 7.00 / 7.83, hero 7.33 / 8.67, panel 7.33–7.50 / 8.33, README 7.00–7.57 and 6.60 (copy). No judge preferred a current asset. The gate (mean ≥ 8 and every dimension ≥ 6 from two judges, one of another model family) is not met on the mockups; it is measured again on the built product. For the logo the gate is met by the owner's choice with its defects closed (G-JUDGE allows "the version the owner chose, defects closed").

Order of work: UX blockers, agent-first setup, then a demo story, then brand, panel, and last the README and media, so every README sentence and every frame comes from something that runs.

## 2. General language

| Item | Decision |
|---|---|
| Palette | Ink `#0b1220`, paper `#f6f5f0`, one brass `#d2aa55` (as text on light grounds `#7f5c12`), warning orange-red `#b23c0a` (light) / `#f2793a` (dark). Violet `#6d5efc` is retired. Tokens: [brand-tokens.json](brand-tokens.json). |
| Spelling | Prose: "MIA", first mention "MIA (Mobile Intelligence Agent)". Drawn lockups: `M.I.A` with two stops and no trailing stop. |
| Mark | The nameplate (section 2.1). |
| Forbidden elements | Eagle, shield, star, wreath, globe, eye, crosshair, keyhole, ring text, stamps, the word "Agency", and the name or initials of any real intelligence service anywhere in the repository. |
| Voice | Lines: "Talk to your app data." and "MIA collects. Your agent analyzes. You decide." Plain developer prose; no spy vocabulary; limits stated next to claims. |
| Status language | Fresh / Quiet / Failing / Off, each an icon plus a word; a benign state never uses the warning colour. |
| Motion | One 18 s hero loop that starts and rests on the complete frame; reduced motion and WebKit `<img>` show that frame. No music in video. |
| Type in assets | Outlined lettering in brand files; `<text>` allowed only in `docs/assets/readme/`, with a 15% width allowance test. |

### 2.1 The nameplate (owner's logo choice)

- **Concept.** The letters `M.I.A` in heavy condensed sans-serif capitals, with the line `MOBILE INTELLIGENCE AGENT` beneath in tracked capitals, inside a double-ruled rectangle (an outer rule, a gap, an inner rule).
- **Reference.** A round-1 concept image (`stamp-frame.png`, 1254×1254, paper-white letters and rules on an ink ground, square stops). It is raw material kept outside the repo; this description is the brief.
- **Constraints that stay.** Palette tokens above (ink, paper, brass; brass text on light `#7f5c12`), the spelling rule (two stops, no trailing stop), outlined paths with no `<text>` (`infra/scripts/test_brand.py`), the forbidden-element list, and the legal guardrails in [legal-brand.md](legal-brand.md) §1.4.
- **Files (P23.01).** Primary plate; a square reduction for favicon and avatar; one-colour; light and dark; social preview.
- **Defects re-read for the nameplate.** J-01 (legible at 16 px, survives a circular crop), J-02 (the rule edge holds on white), J-03 and J-38 (one type family on the social card, no trailing stop, stops that survive small sizes). See the defect table in [README.md](README.md).
- **Supersedes.** Every "Insignia v2", "octagon", "converging M" and "l3 mark" statement in this folder. Those places carry the line "Superseded 2026-12-21: the owner chose the nameplate (decisions.md)".

## 3. Area decisions

| Area | Decision | Reason | Item | Tasks |
|---|---|---|---|---|
| First run | One `docker run` line (two named volumes), one client line without a token (`agent-header` helper), then "Set up MIA with the demo data." Target: 3 human actions, first answer within 3 minutes, measured by a scenario test. | Setup research; 14 steps today | O-01 | P21.01–P21.07 |
| Demo try-out | The README runs the demo in a throwaway container; a real install starts clean. No "remove demo data" feature this round. | U-04; judge defect J-24 | O-01 | P21.07, P25.06 |
| Key entry | The credential page works on a loopback install. Keys are typed on MIA's page and never pass through the chat. | 3-line defect | C-02 | P20.02 |
| Trust boundary | Documented plainly: an agent whose shell can reach Docker on the MIA host is an administrator. Installs with ad writes on, or remote access, use a scoped token. | Judge defect J-27 | O-01 | P21.07, P25.05 |
| Demo story | An Android trial-start drop caused by a Play product identifier mismatch, findable from RevenueCat, store releases, GA4, the repository and memory. Demo apps get new names. Demo window ends yesterday; `--end` pins it. | Demo research | O-02, O-07 | P20.06, P22.01–P22.08 |
| Hero | Signal flow v2, one dark card, a portrait file for phones, numbers taken from the recorded session. Real marks except Apple; one flag for the permission-free variant. | Judges 7.33 / 8.67; owner decision 2 | O-07 | P25.03 |
| README | One draft: definition, hero, quick start and an honest status line on the first screen; questions, memory, install, trust, alternatives below; technical detail on linked pages. About 30% shorter than the round-2 draft. | Five judges | O-03, O-08 | P25.05, P25.06 |
| Panel | One system, two themes. Home at `/` with what needs the human, freshness, agent activity and memory changes; Activity; unified Approvals; three-pane Data explorer; Agents & access; System and security. One administrator. | Three personas, 42 audit findings | O-04 | P20.05, P24.01–P24.09 |
| Memory decisions | Held memory writes are decided in Approvals (owner decision 3a). | `backend/mia/memory/policy.py:29-66` | O-02 | P24.04 |
| Discoverability | Entity-first description (303 characters) and 20 topics, applied when the repository goes public; `llms.txt`; MCP registry file. | Discoverability research | O-08 | P25.08, P25.09 |
| Launch texts | A fact sheet only. The owner writes the posts. | Community rules | O-08 | P25.09 |

## 4. Special topics

**Invariants.** U-01: the demo generator plants known truths and MIA computes no rate; the agent does the arithmetic. U-02 and S-05: no approve tool in MCP; every apply re-authenticates and reads back. U-05: no telemetry is added; the opt-in update check is named in the README. U-08: a saved key is never shown again. R-MCP: every new panel page, wizard step, CLI command or MCP tool ships with its MCP tool, parity row, docs and instructions. V-07: the demo story joins only source-reported keys.

**Deferred.** Hosted read-only demo, demo removal, multi-user roles, paid directory listings, Product Hunt, an extra second factor for large budget decreases.

## 5. Judge reconciliation (round 2)

| Topic | Common ground | Difference | Decision |
|---|---|---|---|
| Logo | Both families picked Insignia v2; it alone read at 16 px | 7.00 vs 7.83 | Superseded 2026-12-21: the owner chose the nameplate (decisions.md). Defects J-01–J-03 and J-38 are re-read for it; name check J-04 stays (M09). |
| Hero | v2 beats round 1; first frame and labels need work | Real marks 7.33 = 7.33 (Claude), 8.67 vs 8.50 (Gemini) | Real marks except Apple (owner decision 2); fixes J-05–J-10, J-39 |
| Panel | Redesign wins by about 3 points; mockup annotations and unbuilt items must go | 7.33–7.50 vs 8.33 | Build or cut each annotated item (J-11); fixes J-12–J-22, J-40 |
| README | New draft wins with all five judges; top command must be true on launch day | Personas 7.00–7.57, copy judge 6.60 | README swap is the last task (P25.06); fixes J-23–J-37 |

Further judge positions and the CEO's answers:
- "Second brain": two judges found it a cliché. It is the owner's own phrase and people search for it; it stays once in the README and is not repeated.
- The DevOps persona wanted a scoped token instead of the `docker exec` helper even on a local install. Decision: the one-line local try-out keeps the helper (the 3-step target depends on it); installs with ad writes on or remote access are pointed to a scoped token.
- The growth persona wanted a second-factor threshold for large budget decreases. Deferred: every apply already re-authenticates (M31 option 1).
- A second human user appeared in a mockup as an example; MIA has one administrator. No multi-user this round; screens are drawn for one administrator.

The defect list J-01–J-40 with its TODO tasks is in [README.md](README.md).

## 6. Measurement

MIA sends no telemetry, so nothing is measured from users' installs. Release gates are measured locally: `scn_time_to_first_answer` (3 human actions, first demo answer within 3 minutes; P21.06), the token size of `tools/list` (P21.06), the story eval on demo data (P22.07), `media:check` (no asset older than its source; P25.01), and the README truth gate (no TARGET marker; every number from a test, a recording or a document; P25.06). After launch the owner reads public signals only: stars, clones and referrers in GitHub traffic, issues, and registry listings.

## 7. Implementation phases and gates

P20 UX blockers (7 tasks) → P21 agent-first setup (7 new tasks plus the released P16.01–P16.03, P16.10, P16.14, P16.15, P17.21, P17.27, P17.32, P17.33) → P22 demo story (8) → P23 brand system (4) → P24 panel console (9) → P25 README, media, docs, discoverability (9). The released memory tasks P18.01, P18.02, P18.07, P19.04 and P19.08 follow owner decisions 3a and 3b. Gates: G-UX, G-TEST, G-REVIEW, G-JUDGE, G-VISUAL, G-A11Y, G-SETUP, G-TRUTH, G-LEGAL, G-RELEASE (definitions in [README.md](README.md)).

### 7.1 Plan IDs to TODO IDs

The CEO plan used its own IDs; the research and judge files may still name owner items (O-xx), CEO findings (C-xx), setup items (AS-x) and generator items (G-xx). The TODO IDs below are the ones to use.

| Plan ID | TODO ID | Plan ID | TODO ID |
|---|---|---|---|
| C1.1 | P20.01 | P21.1 | P22.01 |
| C1.2 | P20.02 | P21.2 (G-01, G-06) | P22.02 |
| C1.3 | P20.03 | P21.2 (G-02, G-05) | P22.03 |
| C1.4 | P20.04 | P21.2 (G-03, G-04, G-07) | P22.04 |
| C1.5 | P20.05 | P21.3 (G-08, G-09) | P22.05 |
| C1.6 | P20.06 | P21.4 (G-10) | P22.06 |
| C1.7 | P20.07 | P21.5 (G-11, G-12) | P22.07 |
| P20.1 (AS-1) | P21.01 | P21.6 (G-14) | P22.08 |
| P20.2 (AS-2) | P21.02 | P22.1–P22.4 | P23.01–P23.04 |
| P20.3 | P16.14, P16.15 (existing) | P23.1–P23.9 | P24.01–P24.09 |
| P20.4 (AS-5) | P21.03 | P24.1 | P25.01 |
| P20.5 (AS-7) | P21.04 | P24.2 | P25.02 |
| P20.6 (AS-6) | P21.05 | P24.3 | P25.03 |
| P20.7 | P16.10, P17.27 (existing) | P24.4 | P25.04 |
| P20.8 | P17.21, P17.32, P17.33 (existing) | P24.5 (linked pages) | P25.05 |
| P20.9 | P21.06 | P24.5 (README swap) | P25.06 |
| P20.10 (AS-8, AS-9) | P21.07 | P24.6, P24.7, P24.8 | P25.07, P25.08, P25.09 |

Setup items AS-3 and AS-4 (`MIA_LOCAL_URL`, `container_name: mia`) are P20.03; AS-3b (`complete_setup` needs an admin password) is P20.07. Generator item G-13 (Apple Ads keyword streams) is a stretch and has no task.

### 7.2 Owner items and CEO findings

| Item | Summary | Tasks |
|---|---|---|
| O-01 | Agent-first setup: MCP comes up easily; projects and every connection are made by the agent | P20.02–P20.04, P20.07, P21.01–P21.07 |
| O-02 | Value #1: talk to your data plus agent memory, shown with simple questions and visuals | P22.01–P22.08, P25.02, P25.04, P25.06 |
| O-03 | README: visuals, use cases, who it is for, why it exists, alternatives; persona review | P25.04–P25.06 |
| O-04 | Panel UI/UX (Mobbin, UX over UI, personas) | P20.05, P24.01–P24.09 |
| O-05 | New logo with the gravity of "M.I.A", without any reference to a real institution | P23.01, P23.02, P23.04 |
| O-06 | High-quality animation, video and GIFs; study similar repos | P25.01, P25.02, P25.07 |
| O-07 | Animated hero: real source icons → MIA → MCP → agent → question → meaningful answer | P23.03, P25.03 |
| O-08 | Natural but searchable English repo | P25.05, P25.08, P25.09 |
| O-09 | The CEO owns the product | this round |
| C-01 | No published image, no one-line install | P21.01, P21.02, P21.07 (image publishing is the owner's M19) |
| C-02 | Credential link refused on a loopback install | P20.02 |
| C-03 | Demo data has no story | P20.06, P22.01–P22.08 |
| C-04 | Data page is one 46,781 px column; the project overview is only configuration | P20.05, P24.05 |
| C-05 | The capture pipeline calls the real RevenueCat API | P20.01 |
| C-06 | Sign-in hint names a container that compose does not create | P20.03 |
| C-07 | Legal guardrails for the brand; source marks (M08); name search (M09) | P23.03, P23.04, G-LEGAL |
| C-08 | Owner decisions M31/M32/M33 and M40/M41 blocked 15 tasks | section 0 |

## Appendix A: round-2 design brief (CEO decisions after research round 1)

These were binding for the round-2 designers. The research and design files in this folder cite them as "decisions.md appendix A §n".

**§1 One brand system.** Token set [brand-tokens.json](brand-tokens.json) (ink `#0b1220`, paper `#f6f5f0`, one brass signal `#d2aa55`; brass as text or line on light grounds is `#7f5c12`; warning is orange-red, never brass). Violet `#6d5efc` is retired everywhere. Name: "MIA" in prose and code; in drawn lockups the wordmark is `M.I.A` with two stops on the baseline and no trailing stop (the owner's spelling). First use in text: "MIA (Mobile Intelligence Agent)". Role line: "MIA collects. Your agent analyzes. You decide." Main line: "Talk to your app data." Tone: quiet authority. No eagle, shield, star, wreath, compass rose, eye, crosshair, keyhole, classification stamp, ID-card or badge-holder artwork, no "Agency/Bureau/Official" wording ([legal-brand.md](legal-brand.md) §1).

**§2 Logo: develop l3 "Insignia".** Superseded 2026-12-21: the owner chose the nameplate (decisions.md). The round-2 brief asked for one wordmark spelling, a letterhead lockup (name, brass hairline rule, spaced caption "MOBILE INTELLIGENCE AGENT" justified to the name's width) in constructed letters, an avatar that survives a circular crop, and a full-scale social preview with a value line; the round-1 judge's weakest score was meaning (4/10). The avatar, social-preview and caption requirements carry over to the nameplate (P23.01).

**§3 Hero: develop h1 "Signal flow".** Grafts from the round-1 hero judge, the cross-engine render findings and the permission-free build. The story is the planted demo story ([demo-story.md](demo-story.md) §1). Copy deck (numbers are seeded parameters; the final README quotes a recorded run):
- Question: `Why is Snap Recipes earning less than my other apps?` ("Snap Recipes" is a working name until P22.01 renames the demo apps.)
- Evidence chips (source · what · value): `RevenueCat · trial starts per install · Android 7% → 2%` — `Stores · Google Play release · 4.12.0, 100% on Aug 21` — `GA4 · paywall tap → purchase · 82% → 30%` — `GitHub · paywall code · commit #212, Aug 11` — `Memory · notes from last time` (judge defect J-06 later changed "commit #212" to "PR #212" and removed "per install")
- Agent beat: `Your agent compares the numbers…` (MIA computes nothing)
- Finding: `Android trial starts fell from 7% to 2% when 4.12.0 reached Google Play. Commit #212 picks the annual plan by an ID that Google Play writes differently, so "Start free trial" does nothing.`
- Close: `Fix suggested · saved to project memory`
Shorten wording to fit the type scale; never shrink type to fit wording. Do not change the facts.

**§4 README: one draft, r2 "Show first" as the base.** Grafts from the five README judges: r3's six-line "The brief" opening block and its honest Status section; the question table opens with the reader's own questions ("Am I making money this week after ad spend and refunds?"), not demo-app names; one plain status line near the top (pre-release, AGPL-3.0, sources checked on real accounts vs docs-verified, no real ad-account write sent yet); a short security-model box; an honest "why not dlt + DuckDB + vendor MCPs" answer with fair DIY cells; a "why not my CLAUDE.md" one-liner; a context-cost paragraph for agent developers; a laptop-or-server answer in the quick start; growth/UA leads addressed next to developers; MMP and BI rows in the comparison. No "CASE FILE", "Chain of custody" or "Fig. N" styling. At most three branded headings. No badge wall, no emoji, no hype words.

**§5 Panel: one system.** Light theme = D2 "Paper file"; dark theme = D1 "Briefing room" palette; both from the token set in §1. D1's top-bar freshness pill (Fresh / Quiet / Failing / Off) in both themes. Navigation: Home, Approvals, Activity, Projects · Data · Connections, Agents & access · Settings; Memory stays inside a project and is linked from Home. Every count, age and status in a mockup must reconcile (one timestamp, one vocabulary), all times UTC in one format. MIA shows states, times and operational counts only, never business metrics (U-01).

## Appendix B: CEO answers to the round-1 open questions

Class: mechanical = the CEO decides; taste = the CEO recommends, the owner may change; owner = asked in the plan. Owner questions are now answered in section 0.

**Setup (O-01).**
- S1 M31 / M32 / M33: owner question; answered (section 0, decision 3).
- S2 M33b, may the setup principal read demo-only data: answered yes (section 0).
- S3 Loopback credential link (C-02): fix now as a bug (`backend/mia/mcp/connection_tools.py:1217-1222,1269`, `elicit.py:260-264`). (mechanical; P20.02)
- S4 Hard-coded port 8790: add `MIA_LOCAL_URL` (AS-3). (mechanical; P20.03)
- S5 `complete_setup` without an admin password: add the precondition (AS-3b). (mechanical; P20.07)
- S6 Demo data beside real projects (AS-8): the README sends people to try the demo in a throwaway container (`--rm`, its own volumes) and the real install starts clean; no "remove demo data" feature this round (it would need an exception to U-04). (mechanical; P21.07; revisit after launch feedback)
- S7 Agent shell with Docker access on the MIA host: document plainly in the security model page; no code change. (mechanical; P21.07, P25.05)
- S8 Unverified client behaviour (Codex / VS Code / Cursor URL elicitation, ChatGPT plans): every README line naming a client keeps a TARGET marker until tested on that client in phase verification; untested clients are listed as "printed link" clients. (mechanical)

**Demo story (O-02, O-07, C-03).**
- D1 Rename the demo apps: yes, coined names cleared by a store and web name search before the generator work starts; "Snap Recipes" stays a working name until then. (mechanical; P22.01; names shown at approval point 2)
- D2 Fixed or rolling demo dates: rolling by default; `mia demo` ends the window yesterday (UTC) so "last 30 days" is never empty; story dates are offsets from the window end; `--end YYYY-MM-DD` pins the window for tests, the truths file and README recordings. (mechanical; P20.06)
- D3 G-10 demo sandbox ad writes: build it (critical path, `.claude/rules/writes.md`, area gate); the write master switch stays off by default. (mechanical; P22.06)
- D4 "MIA never writes to a repository" wording: small ADR; MIA never writes to a repository it syncs; the demo writes its own local copy. (mechanical; P22.05)
- D5 Hero question: "Why is Snap Recipes earning less than my other apps?" (all-projects token); the project-token variant is "Why did Snap Recipes' revenue drop since August?". (mechanical)
- D6 M40 / M41: answered (section 0, decisions 3a and 3b).

**Brand (O-05, C-07).**
- B1 Palette: ink / paper / one brass signal ([brand-tokens.json](brand-tokens.json)); violet retired; warning orange-red. A new ADR supersedes ADR-0036 and amends ADR-0035's colour clause. (taste; adopted)
- B2 Spelling: prose "MIA"; drawn lockups `M.I.A` with two stops and no trailing stop (the owner's spelling; the missing trailing stop keeps it apart from the musician's dotted stage name). (taste; adopted)
- B3 Role line spelling: US English ("analyzes"), as the repo. Pronunciation "em-eye-ay". (mechanical)
- B4 Light-theme sidebar: light (paper-raised) in the light theme; ink sidebar only in dark; final call after the round-2 panel mockups. (taste)
- B5 Fonts: system stack in product and SVG text; no bundled font this round; drawn letters for the wordmark. (mechanical)
- B6 M09 name: keep "MIA — Mobile Intelligence Agent", never file or claim bare "MIA"; the clearance search stays an owner manual item before going public. (owner manual)
- B7 Vendor marks in public git history: handled inside M07 (history scan) together with the M08 decision. (owner)

**Hero and media (O-06, O-07).**
- H1 M08 real vendor marks: answered (section 0, decision 2).
- H2 ECB FX: not a source tile; shown as "FX built in" text only. (mechanical; J-08)
- H3 `<text>` in the hero: allowed; hero and figures live in `docs/assets/readme/`, outside the brand-file rule (`docs/assets/brand/`); a width-headroom check guards fonts. (mechanical)
- H4 Hero theme: one dark card for both GitHub themes; mobile portrait file through `<picture media>`; static PNG fallback. (mechanical)
- H5 Music in the 90 s film: none. MP4 ≤ 10 MB (the organisation is on the GitHub Free plan: 10 MB attachment limit), hosted as a release asset; the site self-hosts it (no third-party embed, `site:check`). (mechanical; P25.07)
- H6 Safari / GitHub mobile app behaviour: checked on the Mac mini and a real phone in the private repo before going public; the static end frame is the designed fallback. (mechanical)

**README and discoverability (O-03, O-08).**
- R1 Repo description: Variant A (entity-first); topics as listed in [discoverability.md](discoverability.md) §3. Set when the repo goes public. (mechanical; P25.09)
- R2 Comparison table fifth column: project memory stays; approval is one sentence under the table. Hosted competitors named only in `docs/alternatives.md`. (mechanical; P25.05)
- R3 Tracking files in the repository root: move `RUNLOG.md`-class files under `docs/project/` only if the blueprint-system upgrade path supports it without editing vendored scripts; otherwise keep and accept the offset. Decided in the recording task after measuring the real offset in the private repo. (mechanical)
- R4 Quick-start line wrapping: backslash-wrapped `docker run` (no horizontal scroll at 838 px). (mechanical)
- R5 "Data reaches your agent's model provider" FAQ line: keep while M12 is open; it is the honest statement. (mechanical)
- R6 Paid directory listing: no. Registry publish by hand first (`io.github.BubiApps-LTD/mia`), moved to the domain name after M02. (mechanical)
- R7 Hosted read-only demo: not this round; the recorded session and the one-line demo container cover it. (mechanical)
- R8 Launch posts: the playbook gives fact skeletons only; every post is written by the owner by hand (HN and subreddit rules forbid generated text). (owner manual)

**Panel (O-04).**
- P1 Home at `/`, Projects at `/projects`, redirect for one release: yes. (P24.02)
- P2 Default theme: follow the OS. (P24.01)
- P3 Activity route: built with its read tool `activity_list` (R-MCP). (P24.03)
- P4 `/setup` shrinks to the human-only steps: yes, after P16.14 / P16.15.
- P5 Copy-only "Ask your agent" chips: yes; MIA copies text and never answers.
- P6 Navigation labels: plain: Home, Approvals, Activity, Projects, Data, Connections, Agents & access, Settings.
- P7 Home item "agent asked you for a key": build the open-credential-links list with MCP parity. (P24.02, P24.07)
- P8 Proposal, `/connect` and `/confirm` pages work at 390 px: required. (P24.07)
- P9 Structured reject reasons to the agent: yes (5 codes + free text, audited). (P24.04)
- P10 Command palette: yes, after the core screens. (P24.08)
- P11 Capture pipeline (C-05): fixed first, so every redesigned screen has a before image. (P20.01)
- P12 "Not syncing in this version" label on sources the demo fills (X-33): verify against each `connector.yaml` in the first panel task and make the label and the demo agree. (P24.01)
