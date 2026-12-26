> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: owner brief of 2026-12-21, kept outside the repo (O-05, O-02, O-07, O-08), `diagnosis.md`, current copy in `README.md`, `site/src/content/docs/index.mdx` and `panel/src/**` (file:line below), web sources [S1]–[S20] at the end, raw material in `raw/brand-voice/`.

# MIA brand platform and voice (O-05)

Scope: the brand idea, name, taglines, voice, colour, type, motifs and README headings for the new MIA identity. The owner wants the gravity of a national intelligence service applied to mobile app data. The brand never names or imitates any real agency.

Read this first: the metaphor already exists inside the product. The memory feature makes a **brief** (`backend/mia/memory/index.py:3,19`; `docs/mcp/tools.md:12,86`). Every answer carries **provenance** and **caveats** (`backend/mia/mcp/provenance.py:3-17`). The **runlog** records each conversation (`docs/mcp/tools.md:95`). Writes wait for a human **approval** (U-02). So the brand does not have to invent spy vocabulary. It can take words the product already uses literally and treat them with institutional care.

Note on the research files: the agency sources in [S5]–[S7] are research citations only. They must never be named, linked or quoted in the README, site, panel, MCP text or launch posts.

---

## 1. Brand idea and three principles

**Brand idea (one sentence):** MIA is the collection service for your app business: it keeps a complete, sourced record of what every ad network, store, revenue tool, analytics feed and repository reports, so your agent can analyse it and you can decide.

The roles map to the classic intelligence cycle of collection, analysis and decision. MIA **collects** (connectors, lake, catalog). Your agent **analyses**, because MIA computes nothing (U-01). You **decide**, because nothing is written without your approval (U-02). This gives the "Agent" in the name an honest meaning: in the intelligence sense, an agent is the one who gathers information. Your AI is the analyst. See §2.4.

The single strongest outside reference is the analytic tradecraft standard that analysis must "properly distinguish between underlying intelligence information and analysts' assumptions and judgments" (ICD 203, standard 3, [S5], raw text `raw/brand-voice/icd-203.txt:175`). That standard is U-01 and the provenance footer stated as an ethic. MIA's version: **source information here, judgement in your agent.**

**Three principles**

| # | Principle | What it means in practice | Product proof |
|---|---|---|---|
| P1 | **On the record** | Every fact says where it came from and when. No unsourced claim in the product, README or site. Every number in a README visual is reproducible on demo data or a real install. | Provenance on every answer (U-03, `backend/mia/mcp/provenance.py:3-9`); write-once raw pulls (V-01) |
| P2 | **Collect, don't conclude** | MIA states what the sources said, with caveats. It never makes a verdict, score or forecast. Copy describes MIA as the collector, and the agent and the human as the ones who judge. | U-01 (`metrics:guard`); caveat footer (ADR-0042) |
| P3 | **Quiet authority** | Gravity comes from precision and restraint, not from props. Short declaratives, exact nouns, UTC timestamps, no hype, no costume, no emoji. | GOV.UK plain-English rules [S8]; developer slop signals [S11]–[S13] |

What "serious brands without parody" do, and what MIA takes from each:
- **Stable, monochrome, kept for years.** Secondary sources describe Palantir's identity as black on white and almost unchanged for close to twenty years [S1]. Take the restraint and the colour discipline. Do not take the political baggage (see §8, R5).
- **Defence-tech warning.** One industry commentator calls the shared beige/cream/ivory/black look and language of Anduril and Helsing "Defence Dun": "you could swap either brand around with little effort" [S2]. Lesson: institutional gravity done the default way already looks like a cliché. MIA needs one distinctive signal of its own (§5).
- **Linear.** The method page is made of short imperative headings ("Scope projects down", "Launch and keep launching") [S3], and the brand page has strict, short naming rules ("Linear" with a capital L, never "Linear app") [S4]. Take the short headings and the naming discipline.
- **Stripe Press.** It describes itself in one plain sentence ("highlights ideas that we think can be broadly useful") and uses bracketed uppercase section labels such as "[ NEW & FEATURED RELEASES ]", with no hype or exclamation marks [S9]. This is the archive/press register: catalogue labels, not slogans. It is the closest model for MIA's document header strip (§6).
- **Government writing.** GOV.UK makes plain English "mandatory", says to check any sentence over 25 words, and says to avoid metaphors because they "do not say what you actually mean" [S8]. This is the reason the metaphor stays out of body copy (§4).
- **How services describe themselves.** National services open their sites with short declaratives about who they are and what their mission is, and then turn to self-praise ("world-leading", "brilliant people", "cutting-edge") [S6]. Take the short declaratives as the model and drop the adjectives. Developer audiences punish exactly those adjectives (§4.3).
- **Museums and archives.** The Cooper Hewitt museum released its own identity typeface under the OFL [S10]. Institutional identity and open licences are compatible, which matters for the "no web fonts, logos as paths" constraint (§5.3).

---

## 2. Name treatment

### 2.1 Where each form is used

| Form | Use | Never |
|---|---|---|
| **MIA** (caps, no dots) | All prose: README, site, docs, panel, MCP server instructions, launch posts. Title case in headings. | "Mia", "mia" in prose, "M.I.A." in prose |
| **MIA (Mobile Intelligence Agent)** | First mention on each public surface: README H1 (as today, `README.md:8`), site `<title>`, GitHub "About", MCP registry listing. After that, plain "MIA". | Expanding it again further down the page |
| **`mia`** (lowercase, code font) | CLI (`mia doctor`, `mia mcp-token create`), Python package, container/service name, MCP server id (`claude mcp add … mia …`, `README.md:63`), URLs, file names. Already the case in the code. | Inventing a second CLI name |
| **M·I·A** (spaced capitals with interpuncts U+00B7, or letterspaced "M I A") | Logo lockup, seal ring, banner headline, social card. Only where it is drawn as artwork (paths), never typed in running text. | Full stops in the logo (see 2.2) |

### 2.2 Why not "M.I.A." with full stops

The British musician is known professionally as **M.I.A.**: dotted, with a trailing full stop, short for "Missing in action" / "Missing in Acton". She has a Grammy Record of the Year nomination and an Academy Award nomination [S14]. The dotted form is therefore already a famous proper noun. Using it would:
- send search traffic and image search to the musician, which hurts GitHub and LLM SEO (O-08);
- raise the name-conflict question that M09 has to answer anyway.

The owner wrote "M.I.A" (no trailing stop). That form is one character away from hers. **Recommendation:** get the gravity of initials from spacing and interpuncts in the drawn lockup (M·I·A), and never use full stops. Owner choice to confirm (listed in §8).

Decided 2026-12-21: the owner kept "M.I.A" for drawn lockups (two stops, no trailing stop); prose stays "MIA" (decisions.md).

### 2.3 Pronunciation

Say it as an initialism: **"em-eye-ay"**, like an agency acronym, not "MEE-ah", the given name. Reasons:
- the initialism carries the institutional register;
- it avoids a human persona (MIA is not an assistant character; the agent belongs to the user);
- it avoids the crowded "Mia" product space: Mia Labs (dealership voice AI, $20M Series A reported January 2026), several "mia" launches on Product Hunt, a `mia-agent` PyPI package [S15].

Grammar check: with the initialism it is "an MIA install", which reads correctly.

### 2.4 The disambiguating descriptor

The name has two built-in misreadings, and the descriptor has to fix both:
1. **"Agent" suggests MIA is an AI agent.** It is not; it serves the user's agent. ADR-0007 already rejects built-in chat.
2. **"Intelligence" in mobile means market intelligence on competitors.** Appfigures' page title is "App Intelligence, ASO Tools & Analytics" [S16], and Sensor Tower sells download and ad estimates [S16]. MIA works on *your own* data.

**Descriptor (fixed wording, used under the name everywhere):**
> **Self-hosted data layer and MCP server for your app's own data: ads, revenue, stores, analytics and code, for any AI agent.**

The **role line** carries the brand meaning of "Agent": *MIA collects. Your agent analyses. You decide.* (tagline #3 below).

GitHub search noise: `gh search repos "mia mcp"` returns mostly unrelated "miao…" repos (run on 2026-12-21). The repo description and topics must carry "mobile app analytics", "MCP server", "self-hosted" next to "MIA". The bare name will not be found.

### 2.5 The "missing in action" reading

Some readers will hear "MIA = missing in action". How to handle it:
- **No puns in product, README or site** ("no longer MIA", "your data is MIA"). Puns break P3 and age badly. Developers will make the joke themselves; let them.
- **Do not use the military meaning.** No dog tags, no war imagery. It refers to real casualties.
- **One sanctioned answer**, for the FAQ or for a reply when someone asks: "MIA stands for Mobile Intelligence Agent. The rest of the acronym's history we leave to others." That is dry, one line, and closes the topic. Never pre-empt it in the README.

---

## 3. Taglines: ten candidates, ranked

The system has two layers. A **motto** (3–7 words) sits in the logo and banner. A **descriptor** (one sentence, searchable) sits under the README H1 and in GitHub About.

| Rank | Candidate | Layer | Why / risk |
|---|---|---|---|
| 1 | **Talk to your app data.** | README subtitle, site hero, social card | Owner's value #1 (O-02) in the words people search for ("talk to your data"). Short declarative, true today (demo data + any MCP client). Pair with the descriptor. |
| 2 | **A deep look into your app data.** | Motto: logo lockup, banner, site `<title>` suffix | The owner's own phrase (O-05). Carries the gravity. "app" keeps it from sounding like surveillance of people. |
| 3 | **MIA collects. Your agent analyses. You decide.** | "How it works" section line, hero last frame | Explains the name, U-01 and U-02 in nine words. The strongest brand-idea line. Spelling: pick US "analyzes" or UK "analyses" once (the repo text today is mostly US; use "analyzes"). |
| 4 | **Every source on record. One MCP. Your server.** | Supporting line (site meta, MCP directory listing) | Keeps the current line's three-beat rhythm and adds the provenance idea. |
| 5 | **Your app's numbers, sourced and on record, for any AI agent.** | Directory listings, LLM-SEO description | Precise, but has less rhythm. |
| 6 | **Ask why. Your agent gets the evidence.** | Launch-post headline | Punchy, and it puts the reasoning with the agent. "Evidence" could overpromise when sources are thin. |
| 7 | **Intelligence on your own apps, kept on your own server.** | FAQ / "why it exists" | Clears up the market-intelligence confusion. Long, and "intelligence" is repeated. |
| 8 | **Sources, not opinions.** | Principle heading in docs/README (U-01 section) | Good as a section motto. Too abstract to be the main tagline. |
| 9 | **The whole picture of your app, in your agent's hands.** | Alternative hero line | Warm, but "whole" overclaims (see the verdict below). |
| 10 | **Your apps, fully briefed.** | Memory section only | Uses the real product term "brief". It reads as a pun, so keep it to one place at most. |

**Verdict on the current line, "All your app growth data. One MCP. Your server."** (`README.md:10`, `site/src/content/docs/index.mdx:3`): **replace it as the primary tagline, and keep "One MCP. Your server." as a supporting fragment (#4).**
- What works: it is factual, short, has no hype, and its rhythm is good.
- "All" is not literally true. MIA has 17 sources plus FX and GitHub (`README.md:16-21`). There is no Unity/LevelPlay connector (no hit in `docs/connectors/README.md`). P1 forbids the overclaim.
- "Growth data" is marketer jargon for an audience of developers.
- It names the plumbing (MCP, server), not the value (asking, memory). O-02 says value #1 is "talk to your data" plus agent memory, and the line has neither.

---

## 4. Voice

**Rule:** docs and UI copy stay plain (GOV.UK style: active voice, sentences under 25 words where possible, no metaphor in instructions [S8]). The metaphor lives in naming, visuals and at most three README headings. MCP tool names and descriptions never use the metaphor, because agents parse them literally (R-MCP, `docs/mcp/tools.md`).

### 4.1 Do / don't

| Do | Don't |
|---|---|
| Short declaratives. Subject, verb, object. | Adjective stacks ("powerful, seamless, AI-powered") |
| Exact nouns: table, pull, source, approval, UTC time | Spy cosplay: "operative", "classified", "intel", "mission accomplished" |
| Say what MIA does not do (no metrics, no telemetry) | Hype words: revolutionary, supercharge, unleash, magic, blazing fast, game-changer |
| One idea per sentence; numbers you can reproduce | Emoji, exclamation marks, ALL CAPS in prose, "🚀", "made with ❤️" [S12] |
| Name the next step on every empty or finished state | Dead ends ("Done.") and blame ("Invalid input") |
| Use the product terms literally: brief, sources, provenance, caveats, approval | Inventing synonyms the code does not use (dossier in the UI, "clearance" for approval) |
| Lead with what it does, then how it is built | Stack-first pitches ("written in X for speed") [S12] |
| Speak about the user's business data | Surveillance phrasing about people: "watching", "tracking your users", "eyes on" |

### 4.2 Twelve rewrites from current copy

| # | Where | Current | Rewrite | Why |
|---|---|---|---|---|
| 1 | `README.md:10` | "All your app growth data. One MCP. Your server." | "Talk to your app data." + descriptor (§2.4) | Value first, no overclaim (§3) |
| 2 | `README.md:14` | "MIA is a self-hosted, open-source data layer for mobile app developers. It pulls data from these sources into a local, versioned DuckDB + Parquet store on your own server:" | "Ask your agent why revenue fell last week. MIA has already collected what it needs: ads, subscriptions, store numbers, analytics and your code, in one store on your server." (DuckDB + Parquet goes to "How it works".) | Question first, stack later [S12]; under 25 words per sentence |
| 3 | `README.md:23` | "Docs-verified (checked against the official API documentation, not yet on a real account; report a difference): AdMob, Meta Ads, …" (one 45-word sentence) | A source table with a column **Verified on**: `real account` / `API docs`. One line under it: "API docs means checked against the official documentation, not yet on a live account. Found a difference? Report it." | Honest (P1) and scannable; replaces a long sentence |
| 4 | `README.md:25` | "Any AI agent (Claude, ChatGPT, Cursor, Codex…) reaches all of this through a single MCP server." | "Works with any MCP client: Claude, Codex, Cursor, Gemini CLI. ChatGPT and claude.ai need an HTTPS address." | True on the default install (`README.md:66`); no trailing ellipsis |
| 5 | `README.md:27` | "**MIA does not compute metrics.** Your agent does the analysis. MIA delivers complete, historical, provenance-tagged data." | Keep the first two sentences. Third: "MIA keeps every source's numbers as reported, with where and when they came from." Optional branded heading: "Sources, not opinions." | Already the voice; "provenance-tagged" is jargon in a README |
| 6 | `README.md:29` | "Ask about "my Twitter video downloader app" and the agent only sees that project's data." | "Ask about Puzzle Pals and the agent sees only Puzzle Pals." | Uses a demo project anyone can reproduce (P1); drops a third-party brand name |
| 7 | `README.md:32` | "Status: pre-release. The repository becomes public after the launch preparation (P12) is accepted. Until the first release image is published, step 2 builds the image from this checkout." | "Pre-release. No image is published yet, so step 2 builds from source." | Internal phase codes mean nothing to visitors |
| 8 | `README.md:60` | "The setup wizard asks for an admin password, an encryption key backup and your first project, then offers **Try with demo data** (3 synthetic projects, 12 months) or **Connect a source**." | "The setup asks for three things: an admin password, a backup of the encryption key, your first project. Then choose demo data (three sample apps, twelve months) or a real source." | Splits a long sentence; becomes "connect your agent first" once P17.32 lands |
| 9 | `panel/src/mcp/mcp-page.tsx:263-264` | "No token yet; MIA refuses every agent request. Create one under Connect your agent." | "No token yet. MIA answers no agent until you create one." + a **Create token** button | Empty state with an action (diagnosis §3, empty-state inconsistency) |
| 10 | `panel/src/routes/login.tsx:13,15` | "Forgot your password? Reset it on the server:" `docker exec -it mia mia reset-password` | "Forgot it? On the server, in the MIA folder, run:" `docker compose exec mia mia reset-password` | The current command names a container that compose does not create (C-06; `deploy/compose.yaml` has `name: mia`, service `mia`, no `container_name`). Accuracy is part of the voice. |
| 11 | `panel/src/confirm/confirm-page.tsx:186-188` | "Done" / "The job failed" + "You can close this page and go back to your agent." | "Confirmed. Your agent can continue." / "Not completed: {reason}. Your agent has the details." | Says what happened and who acts next. No dead end. |
| 12 | `panel/src/data/data-page.tsx:342` | "No data feed has synced here yet." | "Nothing collected yet. The first pull runs after a source is connected. [Open connections]" | Uses "collected" (brand verb, literal), links the next step |

Lines that are already right and should be kept as tone references:
- `site/src/content/docs/index.mdx:85`: "MIA sends nothing home."
- `site/src/content/docs/index.mdx:33`: "Your growth data lives in ten dashboards… Your AI agent sees none of them…" (one fix: "growth data" → "app data").
- `panel/src/actions/actions-page.tsx:138`: "No pending changes. When your agent suggests a budget or status change, it shows up here for your approval."
- `panel/src/mcp/mcp-page.tsx:119`: "What your agents asked MIA, newest first."

None of these should be "branded". A version like "No orders awaiting clearance" would be worse.

### 4.3 What developer audiences punish (evidence)

- **Emoji as an AI tell.** In a study of 1,154 developer posts on Reddit and Hacker News about AI-assisted development, practitioners name emoji in code comments as a giveaway ("if the comment has an emoji it's a guarantee"), along with verbose style [S11].
- **Markers of pretend projects.** One essay lists emoji overuse, "way too much bold text per bullet point", vague claims like "lightweight" and "one-click install", more badges and scaffolding than technical detail, stack-first pitches ("blazingly fast speeds 🚀"), and "made with ❤️" taglines [S12].
- **Hacker News rules.** The guidelines ask for no uppercase, no exclamation points and no "saying how great" something is in titles [S13]. Show HN asks to "make it easy for users to try your thing out, ideally without barriers such as signups" [S13b]. The second rule is a brand rule too: the demo data path is the brand.
- **Same adjectives, same problem.** The agency self-praise in [S6] ("world-leading", "cutting-edge") is exactly the language [S12] flags. Gravity comes from restraint, not from the agency register as a whole.

### 4.4 Vocabulary map

| Term | Product UI & MCP | Docs | README / site body | README / site headings, visuals | Meaning in MIA |
|---|---|---|---|---|---|
| **source(s)** | yes | yes | yes | yes | A connected data provider (already the term) |
| **provenance** | yes (literal) | yes | yes, explain once | yes | Tables, pull time and caveats on every answer (U-03) |
| **caveat** | yes | yes | yes | yes | Catalog pitfall or source note in the footer |
| **brief / briefing** | "brief" yes (memory brief exists) | yes | yes | "briefing" in headings | Memory brief at conversation start (`docs/mcp/tools.md:12`) |
| **runlog** | yes | yes | yes | yes | One line per conversation in memory |
| **on record / the record** | no (UI uses "history") | sparingly | yes | yes | Versioned, write-once history (U-04, V-01) |
| **collect / collection** | "collected" in empty states only | yes | yes | yes | What connectors do |
| **approval / approve** | yes | yes | yes | yes | Per-action human approval (U-02). The only word for it. |
| **chain of custody** | no | one explainer section | no | yes, as one heading | Raw pull → warehouse → answer, write-once |
| **dossier** | no | no | no | at most one heading (memory) | Project memory as a case file |
| **field report** | no | no | no | caption of a recorded demo session, once | A real recorded session |
| **standing orders** | no | no | no | memory section, about the conventions/decisions notes, once | Hub notes the agent reads every time |
| **mission** | no | no | "why it exists" only | yes, once | Purpose statement |
| **clearance** | **banned** | banned | banned | banned | Confusable with auth scopes; implies classification |
| classified, top secret, confidential (decorative), eyes only, need to know, redacted (as a joke), covert, operative, handler, asset, spy, intel, surveillance, "watching you", "the Agency/Bureau/Department", codenames, real agency names or acronyms | **banned** | banned | banned | banned | Cosplay or impersonation |
| revolutionary, seamless, supercharge, unleash, magic, game-changer, blazing, AI-powered, world-leading, cutting-edge | **banned** | banned | banned | banned | Hype [S12], [S13] |

---

## 5. Colour and type direction

### 5.1 Palette options

All ratios are WCAG 2 contrast ratios computed for this report (script in the scratchpad, values reproduced in `raw/brand-voice/palette-options.png`). ΔE is CIE76.

**A — Ink, paper, amber (recommended)**

| Token | Hex | Role |
|---|---|---|
| ink | `#0b1526` | dark ground, text on light |
| raised | `#1c2a40` | dark surfaces (1.27:1 vs ink, surface step only) |
| paper | `#f7f7f4` | light ground; near-neutral, deliberately *not* cream (avoids "Defence Dun" [S2]) |
| rule | `#d9dde3` | hairlines, header strip rule |
| muted | `#5b6779` | secondary text on paper |
| muted-light | `#9aa6b8` | secondary text on ink |
| **signal** | `#f0a531` | the single brand signal: the mark's lens/dot, hero data pulses, focus ring on dark |
| signal-text | `#8f5a00` | signal used as text on paper |

Contrast pairs: paper/ink 17.02 · amber on ink 8.81 · amber-700 text on paper 5.39 · muted on paper 5.34 · muted-light on ink 7.41 · rule on ink 13.40. **Constraint:** amber on paper is only 1.93:1, so on light grounds the signal appears only inside an ink tile or as amber-700.

Why amber: it reads as a "signal lamp" or an instrument indicator, not as danger. It is distinct from the violet mass of AI products and works on dark READMEs. Cost: the panel's warning state is also amber today (`--mia-signal-amber #f59e0b`, `docs/assets/brand/brand.css`). Either warnings move to orange `#ea580c`, or the rule becomes "amber means look here" for both. Decide this in the ADR.

**B — Graphite, bone, cobalt**

graphite `#141518`, raised `#24262b`, bone `#eeece6`, rule `#d6d3ca`, muted `#5f5d57`, cobalt (text on bone) `#2a4fc0`, cobalt-300 (on graphite) `#9db1ff`. Pairs: bone/graphite 15.45 · cobalt on bone 5.97 · cobalt-300 on graphite 8.84 · muted on bone 5.57. Cobalt-500 on graphite is only 2.59:1, so use cobalt-300 on dark.

Character: archival, "editor's blue pencil". Risk: bone is close to the defence-tech beige [S2], and blue is the most common SaaS colour.

**C — Continuity (keep the violet, demoted)**

The current tokens (`docs/assets/brand/brand.css`): ink `#0f172a`, paper `#f8fafc`, violet `#6d5efc` only in the mark's dot, `#4c3fe0` for links. Pairs: violet-600 on paper 6.49 · violet-300 on ink 8.68 · violet-500 on ink 3.96 (graphics only). This is the cheapest option and has no ADR-0036 churn, but it keeps the problem below.

**Verdict on violet `#6d5efc`: retire it as the brand colour.**
- It is ΔE76 **3.9** from `#635BFF`, the colour several secondary sources list as Stripe's "blurple" [S17]. That is barely distinguishable to the eye.
- ADR-0036 itself notes MIA "already sits next to a crowded set of violet marks" (`docs/architecture/adr/0036-logo-precise-monogram.md:18`).
- Violet reads as playful/AI-startup, not institutional.
- The current ink `#0f172a` is Tailwind slate-900. It is generic but harmless, and A's ink `#0b1526` is a deeper navy.
- Caution: Stripe also pairs its blurple with navy `#0A2540` [S17], so navy alone is not distinctive either. The amber signal is what makes A MIA's own.

Implementation note: this changes `brand.css`, the panel `oklch` tokens (`panel/src/index.css:24,58,77`), `test_brand.py` rules and the `site:check` copies. It needs an ADR that supersedes ADR-0036's colour clause.

### 5.2 Product typography

Keep the system UI stack in the panel, site and docs (`--mia-font-sans`, `--mia-font-mono` in `brand.css`). Nothing is downloaded (U-05). Tabular figures (`font-variant-numeric: tabular-nums`) go on every number column, which is cheap and makes data look serious.

### 5.3 Wordmark and banner headings (OFL fonts → paths)

Licence basis: the OFL FAQ says using an OFL font in a logo needs "no additional license or permission". Artwork made with an OFL font "does not make the resulting artwork subject to the OFL", and attribution is optional (Q1.1, Q1.1.1, Q1.13 [S18]). Work from the font sources; the FAQ discourages extracting outlines from documents (Q1.14).

Licences were verified in `google/fonts` (`ofl/` folder, `METADATA.pb` saved in `raw/brand-voice/meta-*.pb`). Specimen: `raw/brand-voice/type-specimen.png` (source `type-specimen.html`, fonts in `raw/brand-voice/fonts/`).

| Font | Licence | Verdict | Why |
|---|---|---|---|
| **IBM Plex Sans** (SemiBold, caps, +0.18em tracking) + **IBM Plex Mono** | OFL (Bold Monday / Mike Abbink) | **Recommended for the wordmark and header strips** | Corporate-institutional heritage without government association. Mono and Sans share proportions, so the reference strip and the wordmark feel like one system. Has a width axis for tight lockups. |
| **Source Serif 4** (SemiBold, display optical size) | OFL (Frank Grießhammer) | **Recommended for banner headlines** (archive/press register) | Optical sizes make display headings feel printed, not "web serif". Pairs with Plex. This is the Stripe Press-like register [S9]. |
| Newsreader | OFL (Production Type) | Alternative to Source Serif | More editorial and newspaper-like. Fine, slightly softer. |
| Schibsted Grotesk | OFL (Bakken & Bæck) | Alternative wordmark | Strong caps. Born as a news-publisher face, so it fits "reports". |
| Public Sans | OFL (USWDS) | Avoid | Reads as a US government system [S19], a step towards impersonation. The repo also says it is no longer actively developed or maintained [S19]. |
| Archivo Expanded | OFL | Avoid | The expanded-grotesk caps look is the defence-tech default [S2]. |
| Space Grotesk, Instrument Serif | OFL | Avoid | Overused in 2023–2026 AI/startup sites (observation, not measured). Reads as trend, not institution. |
| Mona Sans / Hubot Sans | OFL (GitHub) | Avoid | GitHub's own brand face. On a GitHub README it looks like GitHub, not MIA. |
| Courier Prime, Special Elite (typewriter) | OFL / Apache | Banned | Spy cosplay (§6) |

Rule: converted outlines live only in brand SVGs (`docs/assets/brand/`, README banners), with no `<text>` (`infra/scripts/test_brand.py` already requires this). A README illustration may use `<text>` with the system mono stack, as `docs/assets/readme-install.svg` does.

Superseded 2026-12-21: the owner chose the nameplate (decisions.md). The nameplate letters are heavy condensed sans capitals, so the wordmark recommendation above no longer applies to the logo.

---

## 6. Motif system

| Motif | Verdict | Where | Rules |
|---|---|---|---|
| **Document header strip**: one monospace line, e.g. `MIA · PROJECT puzzle-pals · AS OF 2026-12-21 08:00 UTC · SOURCES 6` | **Tasteful: the signature motif** | README figures, hero frames, site section openers; in the panel only on the project overview header, as real data | Every value must be real (project slug, pull time, source count). It is the provenance footer made visible, so it is honest (P1). Uppercase labels, normal-case values. |
| **Reference numbers** | Tasteful, if real | Approval proposals, pulls, generations, memory note revisions | Use existing IDs (proposal id, generation number, revision). Never fake "REF 007". |
| **Figure / exhibit numbering** ("Fig. 1", "Exhibit A") | Tasteful | README and site illustrations | Caption = what it shows + how to reproduce it ("demo data, `sql_query`") |
| **Hairline rules, margin labels, UTC timestamps** | Tasteful | Site, README banners | V-03 already stores UTC. Showing it is true. |
| **Redaction bar** | Tasteful **once**: the credential | Panel credential fields, connect page, one README security figure | Meaningful because U-08 says a saved credential is never shown again: `████████ saved · never shown again`. Not decoration anywhere else. |
| **Seal / circular emblem** | Risky; allowed only abstract | Footer of site and README, social card; not the primary logo | Ring text "MOBILE INTELLIGENCE AGENT" + motto, centre = the MIA mark. **No** eagle, shield, compass rose, star, laurel, crossed keys, globe-with-meridians, Latin motto, "Est. 2026", "Department/Agency/Bureau/Service". Legal check under C-07. |
| **Aperture / lens** (concentric rings, a scan line) | Tasteful for "deep look" | Logo mark candidate, hero animation where MIA "receives" | Represents focus on *data*, never an eye. Slow pulse, no radar sweep. |
| **Stamp** ("APPROVED") | Gimmick in product; one illustration only | README approvals figure, at most | In the panel, approval is a flat status chip ("Approved by you · 14:02 UTC"). No rotated rubber-stamp texture. |
| Eye, binoculars, crosshair, fingerprint, magnifier over a person | **Banned** | — | Surveillance of people contradicts "your data stays with you" and frightens privacy-minded developers |
| Classification banners (coloured "UNCLASSIFIED"/"SECRET" bars), "TOP SECRET" stamps | **Banned** | — | Imitates real government marking systems |
| Typewriter fonts, manila folders, coffee stains, paper clips, trench coats, Matrix rain, glitch, green-on-black terminals | **Banned** | — | Cosplay and clichés |
| Military "missing in action" imagery (dog tags, flags) | **Banned** | — | §2.5 |

Visual check: `raw/brand-voice/palette-options.png` shows the header strip on dark and light grounds for each palette. The table names and numbers in it are illustrative, not product output.

Superseded 2026-12-21: the owner chose the nameplate (decisions.md). The seal and aperture rows above are no longer logo candidates; the other motif rules stand.

---

## 7. README section names (plain / branded)

Writers choose per section. **Rule: at most three branded headings in the README.** Plain wins whenever a heading is a navigation target (Install, License).

| Section | Plain | Branded | Recommended |
|---|---|---|---|
| Hero subtitle | Talk to your app data | A deep look into your app data | both: the motto in the banner, plain under H1 |
| What it does | What MIA does | The briefing | plain |
| Example questions | Ask your agent | Questions on record | plain |
| How it works | How it works | MIA collects. Your agent analyses. You decide. | **branded** (it explains the name) |
| Provenance | Where every number comes from | Chain of custody | **branded** (accurate and memorable) |
| Agent memory | Memory your agent keeps | The project dossier | plain (memory is value #1; clarity wins) |
| Sources | Sources | Sources | same word, both levels |
| Setup | Get started | Stand it up | plain |
| Writes / approvals | Changes need your approval | Nothing moves without your approval | **branded** |
| Security | Your data stays on your server | What never leaves your server | either |
| Who it is for | Who it's for | Who it's for | plain |
| Alternatives | Compared with | Compared with | plain |
| Why it exists | Why MIA exists | Mission | plain |
| FAQ | FAQ | Questions | plain |
| Status / roadmap | Status | Current status | plain |
| Contributing, License | Contributing, License | — | plain |

---

## 8. Risks

| # | Risk | Likelihood / impact | Mitigation |
|---|---|---|---|
| R1 | **Musician collision.** "M.I.A." is a famous stage name [S14]. Dotted forms hurt search and trademark clarity. | High / medium | No full stops anywhere. Interpuncts only in drawn lockups. **Owner decision: M·I·A vs the owner's "M.I.A".** M09 search must include music classes. |
| R2 | **"Agent" misread**: visitors think MIA is an AI agent with built-in chat. | High / high (wrong expectations at launch) | Descriptor (§2.4) + role line (tagline #3) + "works with your agent" in the first screen |
| R3 | **"Intelligence" misread** as competitor/market intelligence (Appfigures, Sensor Tower [S16]) | Medium / medium | "your app's own data" in the descriptor; the alternatives section names market-intel tools as a different category |
| R4 | **Surveillance connotation.** An "intelligence service" holding end-user-linked revenue events can read as creepy, especially with "MIA watching them" in the hero (O-07) | Medium / high for privacy-minded developers | Gaze on sources, never on people. The hero shows *sources syncing* into MIA (aperture pulse), not an eye. Copy says "collects from your sources", never "watches". |
| R5 | **Defence-tech association.** The Palantir/Anduril look carries political baggage for part of the developer audience (e.g. the press headline in [S20]) and is already a cliché [S2] | Medium / medium | Borrow restraint, not their palette or language. The amber signal and the archive/press register set MIA apart. |
| R6 | **Impersonation / seal law.** Seal-like emblems and agency words can imitate government insignia (C-07) | Low if the rules hold / high if broken | §6 seal rules; no agency words; legal check before launch (C-07). Not verified here: specific national seal statutes. |
| R7 | **Cosplay creep.** Writers add "intel", "mission accomplished" and stamps over time | High over time / medium | §4.4 banned list → add to `lang:check` or a copy lint as a word list (proposal) |
| R8 | **Name crowding.** "Mia" is a common product name (Mia Labs, Product Hunt launches, PyPI `mia-agent` [S15]); GitHub search for "mia mcp" is flooded by "miao" repos | High / medium for discovery | Always pair the name with the descriptor in repo description and topics; consider `mia-mcp` as a directory listing name |
| R9 | **Rebrand cost and churn.** ADR-0036 logo C was chosen by the owner in 2026-11; colour tokens are spread across `brand.css`, panel `oklch` tokens, site copies and tests | Certain / low–medium | One ADR superseding ADR-0036 (deviation = ADR, AGENTS.md) and one task that changes every copy at once (`site:check` and `test_brand.py` prove it) |
| R10 | **Metaphor hurting clarity.** Branded headings that hide what a section is (e.g. "The dossier") cost skimmers and LLM SEO | Medium / medium | Three-heading cap (§7); plain section anchors; body copy always plain [S8] |
| R11 | **Public Sans** looks like a US government system and is unmaintained [S19] | — | Not recommended (§5.3) |

Owner decisions this platform needs: (1) M·I·A (recommended) vs M.I.A in the lockup; (2) palette A (recommended) / B / C; (3) wordmark face: IBM Plex Sans (recommended) vs Schibsted Grotesk; (4) pronunciation "em-eye-ay" as the official one.

Superseded 2026-12-21: the owner chose the nameplate (decisions.md). Decided the same day: "M.I.A" in drawn lockups, palette ink / paper / one brass, violet retired.

---

## Sources

Web (fetched 2026-12-21, read-only):
- [S1] Palantir identity, secondary sources only (no primary brand guide found): https://www.designrush.com/best-designs/logo/palantir, https://logoheritage.com/?p=3370
- [S2] "Anduril vs Helsing: Marketing Head to Head" ("Defence Dun"): https://summaryjudgement.substack.com/p/anduril-vs-helsing-marketing-head-to-head
- [S3] Linear Method: https://linear.app/method
- [S4] Linear brand guidelines: https://linear.app/brand
- [S5] ICD 203 Analytic Standards (signed 2 January 2015, as amended 21 January 2022), standard (3), published as a PDF by the issuing national office (URL left out under the no-agency-names rule); text extract `raw/brand-voice/icd-203.txt:124-245` *(research citation only)*
- [S6] A national signals intelligence service's public mission overview (URL left out under the no-agency-names rule) *(research citation only)*
- [S7] A national security service's public "What we do" page returned HTTP 403, so it was **not used** (URL left out under the no-agency-names rule) *(research citation only)*
- [S8] GOV.UK A to Z style guide: https://guidance.publishing.service.gov.uk/writing-to-gov-uk-standards/style-guides/a-to-z-style-guide/
- [S9] Stripe Press: https://stripe.press/
- [S10] Cooper Hewitt typeface (OFL): https://www.cooperhewitt.org/open-source-at-cooper-hewitt/cooper-hewitt-the-typeface-by-chester-jenkins/
- [S11] Baltes, Cheong, Treude, "An Endless Stream of AI Slop" (arXiv 2603.27249, 28 March 2026): https://arxiv.org/html/2603.27249v1
- [S12] "why FOSS needs gardeners, not influencers" (2025-11-15): https://ficd.sh/blog/your-project-sucks
- [S13] Hacker News guidelines: https://news.ycombinator.com/newsguidelines.html · [S13b] Show HN rules: https://news.ycombinator.com/showhn.html
- [S14] M.I.A. (rapper), Wikipedia: https://en.wikipedia.org/wiki/M.I.A._(rapper)
- [S15] "Mia" name crowding, from search results (not individually verified): https://www.cbinsights.com/company/mia-labs/alternatives-competitors, https://www.producthunt.com/posts/mia-12, https://pypi.org/project/mia-agent/
- [S16] Appfigures page title "App Intelligence, ASO Tools & Analytics" (curl https://appfigures.com/); Sensor Tower meta description (curl https://sensortower.com/)
- [S17] Stripe colours `#635BFF` / `#0A2540`, secondary sources only: https://www.designpieces.com/palette/stripe-color-palette-hex-and-rgb/, https://mobbin.com/colors/brand/stripe (one source reports a newer `#533afd`; unverified)
- [S18] OFL FAQ: https://openfontlicense.org/ofl-faq/
- [S19] Public Sans repository (OFL-1.1, derived from Libre Franklin, "no longer actively developed or maintained"): https://github.com/uswds/public-sans
- [S20] Press headline on Palantir apparel (from the URL slug; article not read): https://gizmodo.com/palantir-debuts-chic-chore-coat-so-the-world-knows-youre-one-of-the-baddies-2000750606

Raw material (git-excluded): `raw/brand-voice/type-specimen.html` + `.png`, `raw/brand-voice/palette-options.html` + `.png`, `raw/brand-voice/fonts/*.ttf` (OFL, from google/fonts), `raw/brand-voice/meta-*.pb`, `raw/brand-voice/icd-203.pdf` + `.txt`.

Not verified here: the HN comment "if I see emoji in headings… I assume it's shit" (search snippet only, not used as evidence); Anduril's typeface (no source names it); Space Grotesk and Instrument Serif overuse (an observation, not measured).
