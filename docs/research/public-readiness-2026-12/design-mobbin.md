> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: Mobbin MCP (20 screen searches: 19 web + 1 iOS, 133 screens reviewed, 60 kept; task intent "Redesign a self-hosted data platform admin panel for mobile app developers."), the current setup-path and demo-path panel captures of 2026-12-21 (raw material; manifest `created_at` 2026-12-20T23:55Z), `diagnosis.md`, the previous round `docs/research/panel-ux-2026-11/design-mobbin.md` and ADR-0035, `docs/mcp/panel-parity.md`, `panel/src/**`. Reference images, the reference table (`references.tsv`), the contrast script and the moodboard are raw material outside git in `raw/design-mobbin/`. Competitor screens are inspiration only: patterns, never pixels, text or flows, are borrowed.

# MIA panel redesign round 2: agent-first human console (Mobbin spec)

Owner item: **O-04** (panel UI/UX, UX > UI), inside the brand frame of **O-05** (a serious "intelligence service" tone; no reference to any real agency; no seal imitation, C-07) and the agent-first frame of **O-01**.

---

## 0. In one paragraph

The panel was designed in November as the place where a human sets MIA up. MIA is now an agent-first product: the agent creates projects and connects sources over MCP; the human only does what an agent must never do. So the panel becomes the **human console** with five jobs: (1) see that data is flowing and fresh, (2) see what the agent did and what it remembered, (3) approve or reject agent proposals, (4) type secrets on single-use pages, (5) control which agents have access. Every screen below is re-specified around those jobs. A new **Home** (needs-you list, a live sources → MIA → MCP → agents wire, an activity feed) replaces the projects grid at `/`. The visual language moves from the generic violet "Instrument" to one of two directions for the mockup round: **D1 "Briefing room"** (dark-first, institutional, dense but calm, one brass accent) or **D2 "Paper file"** (light-first, document-like, serif headings, ink-blue accent). Both use system fonts; every colour pair below was contrast-checked.

---

## 1. What the last round got wrong, given the result

The November round (60 references, direction C "Instrument", ADR-0035) fixed the frame: the panel now has a sidebar, URL tabs, a source catalog with real logos, 2 px control boundaries and rendered-contrast tests. Those stay. What it got wrong, with evidence from the current captures:

1. **It designed a setup tool, not a console.** Its biggest sections were the wizard, the catalog and forms (§2.2–§2.4). Today the first-run wizard still has 9 human steps and connecting the agent is step 8 of 9 (`2026-12-21/01-setup-welcome-dark.png`, `2026-12-21-demo/03-demo-connect-your-agent-dark.png`). In an agent-first product the agent should arrive by step 3 and do the project, app and source steps itself (O-01).
2. **No home, no activity, no "what did my agent do".** `/` is a projects grid (`06-demo-projects-dark.png`); Project Overview is a configuration list of apps and sources with "Demo data" after every row and nothing about freshness, agent calls, memory or approvals (`07-demo-project-overview-dark.png`, ledger C-04). The previous spec had no screen for activity; recent calls are buried in Agents (`panel/src/mcp/mcp-page.tsx:107`).
3. **The structural specs did not ship; the skin did.** §2.8 specified a three-pane table explorer, but `/data` is still one column that renders the whole catalog: the capture is 46,781 px tall (`15-demo-data-dark.png`; top crop `raw/design-mobbin/current-data-top-crop.png`), with each table's restatement prose dumped into the list. Lesson: fewer, prioritised screens; structure before tokens; every screen names its data source and route.
4. **"Instrument" has no identity.** Violet primary (`panel/src/index.css:24`, `:77`), ink sidebar and shadcn defaults read like most AI dev tools of the last two years. The owner is unhappy with it and with logo C (diagnosis §3). Gravitas cannot come from a logo alone; it has to come from typography, rules, labels and restraint across the panel.
5. **The loudest things on screen are the least important.** In dark mode the white provider tiles (ADR-0035 amendment: one white `--mark-tile` in both themes) form a row of bright squares on every project card (`06-demo-projects-dark.png`); the "Demo data" pill repeats 10 times on Connections and "Sample data, never syncs" 10 times in the Sync column (`14-demo-connections-light.png`); Memory's headline is a byte counter ("1,155 of 80,000 bytes", `09-demo-project-memory-dark.png`) and every note wears the same "Unconfirmed" chip.
6. **The human does the agent's job on "Connect your agent".** One page asks where the agent runs (radio), which client (tabs), a token name, 7 permission checkboxes and projects, then shows 4a/4b/4c instructions: 1,830 px tall (`03-demo-connect-your-agent-dark.png`). There is no "copy this prompt to your agent" hand-off, which current tools now offer ([Supabase: Connect to your project sheet (R25)](https://mobbin.com/screens/2c39a77f-3e18-453a-ac4e-42b993ea2552)).
7. **Memory was out of scope, and it shows.** The page is a list + reader with backlinks at the bottom ("Linked from", `10-demo-project-memory-note-dark.png`) and a raw monospace side-by-side history with no collapsing of unchanged lines (`13-demo-project-memory-history-light.png`). The second-brain value the owner leads with (O-02) is invisible in the panel.
8. **Human single-use pages are dead ends.** After `/connect` and `/confirm` the page says "You can close this page and go back to your agent" and nothing else (`panel/src/connect/connect-page.tsx:202-219`, `panel/src/confirm/confirm-page.tsx:182-190`): no next step, no link to the connection, no "what happens now".

Not repeated from last round, still valid (ADR-0035): the shell, the semantic-token method, the provider-mark sourcing rules, the rendered-contrast gate, Shared / Project-only semantics.

---

## 2. Principles for this round

1. **The agent does setup; the panel verifies and holds the human-only keys.** Every setup screen offers "Let your agent do it" first (a copyable prompt) and "Do it here" second. Human-only: admin password and 2FA, key backup, typing a secret, approving a write, revoking access (diagnosis §1; ADR-0043, ADR-0044, ADR-0046).
2. **Three questions on every screen:** Is data flowing and fresh? What did the agent do? What needs me?
3. **Status is words, not numbers.** Fresh / Quiet / Stale / Failing / Needs re-auth; operational counts only (calls, rows, pulls). No KPI tiles, no business charts (U-01).
4. **One story with the README.** Home draws the same sources → MIA → MCP → agent path as the README hero (O-07), from live state.
5. **Untrusted text is always framed.** Anything an agent or a source wrote is labelled with its author and rendered as plain text (S-08).
6. **Gravitas through restraint.** Hairline rules, mono labels, tabular numbers, UTC timestamps, one accent. No seals, crests, eagles, stars, "classified" stamps or agency words (C-07, O-05).

---

## 3. Information architecture (new)

| Nav (sidebar) | Route | Change |
|---|---|---|
| **Home** | `/` | New: needs-you list, wire, activity feed, agents, memory. The projects grid moves out. |
| Projects | `/projects` (old `/` content; redirect for one release) | Table instead of cards. |
| Project → Overview · Sources · Apps · Repos · SKAN · Memory · Settings | `/projects/$id/*` | Overview rebuilt as a project "dossier"; Memory rebuilt. |
| **Sources** (label; route stays `/connections`) | `/connections`, `/connections/$id` | Label matches the catalog and the README; Needs-assignment stays a sub-item. |
| Data | `/data`, `/data/$table` | Three panes, one table per URL. |
| Memory (all projects) | `/memory` | New thin index across projects (recent changes, runlog) linking into each project's Memory. |
| Agents | `/agents` | Client grid + copy prompt + access table + recent calls (filtered Activity). |
| Approvals | `/actions`, `/actions/$proposalId`, `/actions/guardrails` | Inbox + two-pane proposal. |
| Activity | `/activity` | Full, filterable log (Home shows the latest 20). |
| Settings | `/settings/*` | Explain-left / control-right rows. |
| Outside the shell | `/setup`, `/login`, `/connect/$linkId`, `/confirm/$linkId` | Human-only pages; setup shrinks to the human steps. |

**R-MCP parity (AGENTS.md).** Home, `/activity` and `/memory` are new panel routes. They read existing services (`mcp_calls_list`, `jobs_recent`, `sync_status`, `actions_list`, `memory_history`; all listed in `docs/mcp/tools.md` / `docs/mcp/panel-parity.md`), but a composed `GET /api/activity` is a new route: it needs a `docs/mcp/panel-parity.md` row and either a new read tool (`activity_list`, recommended) or a documented exception (Q3).

**Top bar (all signed-in pages).** Breadcrumb · global status pill ("12 sources fresh" / "1 needs you", [Neon: Project dashboard (R09)](https://mobbin.com/screens/aa9dd755-c391-46a3-a8bc-72a6db831fde)) · generation chip `GEN 41` (mono) · UTC clock · ⌘K · theme. The demo state is one banner under the top bar ("Demo data. Nothing syncs and no account is touched." + "Remove demo data"), replacing the per-row pills.

---

## 4. Screen-by-screen spec

Each screen: **Problem today → References → Proposed pattern → Layout → States and actions → Motion → Accessibility.**

### 4.1 Home / activity (`/`, `/activity`) — new

**Problem today.** There is no home. `/` lists project cards (`06-demo-projects-dark.png`); the only "attention" signal is "2 campaigns aren't in a project yet". The user cannot see whether data is fresh, which agent called MIA, what it read, what it wrote to memory or what waits for approval without visiting four pages.

**References.** [Amplitude: Connections Overview (R14)](https://mobbin.com/screens/2a682fa7-cf42-41ab-9fca-c7e1bd96150a) · [PlanetScale: Audit log (R04)](https://mobbin.com/screens/350460dd-4eba-4197-9f8e-f18d0e96cfef) · [Vercel: Team activity feed grouped by actor with bursts collapsed (R05)](https://mobbin.com/screens/a111dca7-48a2-4456-bba7-acec68ff70f0) · [Railway: Audit log event detail sheet (R06)](https://mobbin.com/screens/c165ebe4-a30a-4c75-a52b-da6d20d8cd43) · [Sentry: Integration request log with status chips and "Errors only" (R07)](https://mobbin.com/screens/de9d35ab-8456-4255-8fa7-49000ea9b7a2) · [Stripe (Workbench): Developer overview (R08)](https://mobbin.com/screens/a5d970b4-6274-47f5-b89e-99bcb7cd7c5d) · [Neon: Project dashboard (R09)](https://mobbin.com/screens/aa9dd755-c391-46a3-a8bc-72a6db831fde) · [Grok (xAI console): First-run dashboard (R54)](https://mobbin.com/screens/8d063d6f-c0ef-4a38-931a-f6fd0c353397) · [Vercel: Project overview with "Production checklist 4/6" card and rollback… (R11)](https://mobbin.com/screens/d8e63884-5d43-4337-bf31-5667bc4ba5db) · [Supabase: Connect to your project sheet (R25)](https://mobbin.com/screens/2c39a77f-3e18-453a-ac4e-42b993ea2552)

**Proposed pattern.** An **ops briefing**: one column of "needs you" (empty = a positive checked state), a live **wire** of the data path, and an **activity feed written as sentences** grouped by agent session. No charts.

**Layout** (1440 px; content 1200 px; 12-column grid):
- **Row 1, full width — Status line** (one sentence, mono numerals): "12 sources · 11 fresh · 1 quiet since 09:12 UTC · last publish GEN 41 at 14:02 UTC · writes OFF". Each fragment links to its page.
- **Row 2, left 8 cols — Needs you.** One row per item, sorted by consequence: pending approvals ("Claude Code proposes +20.00 USD/day on *US – Broad* · Puzzle Pals · 12 min ago" → Review), credentials failing or expiring ("RevenueCat · Habit Harbor · 401 since 03:00" → Fix), stale sources, unassigned campaigns, a revoked token still being tried. Each row: severity icon + word, sentence, one button. Empty: `CircleCheck` + "Nothing needs you. MIA checked 12 sources at 14:02 UTC." ([Stripe (Workbench): Developer overview (R08)](https://mobbin.com/screens/a5d970b4-6274-47f5-b89e-99bcb7cd7c5d)).
- **Row 2, right 4 cols — Facts** key/value ([Neon: Project dashboard (R09)](https://mobbin.com/screens/aa9dd755-c391-46a3-a8bc-72a6db831fde)): version, data folder size, last backup, public URL (or "Local only"), writes master switch, memory on/off.
- **Row 3, full width — The wire** ([Amplitude: Connections Overview (R14)](https://mobbin.com/screens/2a682fa7-cf42-41ab-9fca-c7e1bd96150a)): provider tiles left (grouped Revenue · Stores · Ads · Analytics · Code), MIA in the centre (logo + `GEN 41` + "published 14:02"), one MCP line, connected agents right (client logo + token name + last call). Edge colour = freshness of that source (fresh / quiet / stale / failing), with a text label on hover/focus. Clicking a tile opens its connection; clicking an agent filters Activity by its token. Static SVG; animates only when state changes (see Motion).
- **Row 4, left 8 cols — Activity** ([PlanetScale: Audit log (R04)](https://mobbin.com/screens/350460dd-4eba-4197-9f8e-f18d0e96cfef), [Vercel: Team activity feed grouped by actor with bursts collapsed (R05)](https://mobbin.com/screens/a111dca7-48a2-4456-bba7-acec68ff70f0)): day dividers; a **session group** = consecutive calls by one token within 15 min: "**Claude Code on MacBook** read 6 tables, ran 4 queries, updated 1 memory note in Puzzle Pals · 14 calls · 13:58–14:06" → expand to rows. Each row: human sentence first, mono tool name second (`sql_query`), status chip, relative time; errors in danger. Also system events: "RevenueCat pull finished · 1,204 rows · 42 s", "GEN 41 published". Row → side sheet with When (UTC + local) / Who (token, client) / What (tool + arguments, framed as untrusted) / Where (project, tables, generation) ([Railway: Audit log event detail sheet (R06)](https://mobbin.com/screens/c165ebe4-a30a-4c75-a52b-da6d20d8cd43)). "Errors only" switch and a token / project / kind filter ([Sentry: Integration request log with status chips and "Errors only" (R07)](https://mobbin.com/screens/de9d35ab-8456-4255-8fa7-49000ea9b7a2)).
- **Row 4, right 4 cols — Agents** (last call per token, "Waiting for first call" state) and **Memory** (last 3 notes changed, with author: "Claude Code updated *Ads* in Puzzle Pals").
- **Until setup is complete**, a **"Ready for your agent 3/6"** card sits above Row 2 ([Vercel: Project overview with "Production checklist 4/6" card and rollback… (R11)](https://mobbin.com/screens/d8e63884-5d43-4337-bf31-5667bc4ba5db)) with the hand-off block ([Supabase: Connect to your project sheet (R25)](https://mobbin.com/screens/2c39a77f-3e18-453a-ac4e-42b993ea2552)): one "Copy prompt for your agent" button (the prompt tells the agent to call `setup_status` and continue over MCP) + the 3 client commands. Before the first agent call the Activity column shows the live "Waiting for your agent's first call…" state ([Grok (xAI console): First-run dashboard (R54)](https://mobbin.com/screens/8d063d6f-c0ef-4a38-931a-f6fd0c353397)).

**States and actions.** Loading: skeleton rows after 300 ms. First run (no agent yet): hand-off card + waiting state; no empty wire, show the ghost wire with dashed edges and the label "Nothing connected yet". Demo: banner + wire built from the demo connections. Error loading activity: inline danger callout with Retry; the rest of Home still renders. Actions: Review, Fix, Assign, Open connection, Filter activity, Copy prompt.

**Motion.** New activity rows slide in 8 px + fade 160 ms, max one batch per 2 s (no feed jitter). On the wire, when a pull finishes, a single 1.2 s highlight travels along that source's edge to MIA; when an agent call happens, the MCP edge highlights once. Never looping. `prefers-reduced-motion`: no travel, the edge colour changes with a 100 ms fade.

**Accessibility.** The wire is decorative-plus: it has an `aria-describedby` text equivalent (a visually-hidden list "RevenueCat: fresh, last pull 13:58 UTC…") and every tile is a real link. The feed is a `<section aria-label="Activity">` with `<h3>` day headers and `<ul>`; new rows are announced politely only when the user opted in ("Announce new activity" toggle) to avoid screen-reader noise. Status always icon + word.

### 4.2 Projects (`/projects`)

**Problem today.** Cards with two app rows and a strip of 6–7 white logo tiles; the tiles dominate in dark mode; no freshness, memory or approval state per project (`06-demo-projects-dark.png`).

**References.** [Linear: Projects list with Health column and a right-side health breakdown… (R62)](https://mobbin.com/screens/fb06f720-0dcd-423f-bba9-83b54701bc4c) · [Render: You haven't created any services yet as a grid of next-step cards… (R55)](https://mobbin.com/screens/63958e19-2913-4d0e-85d9-39c9654e106b) · [Supabase: Project home (R10)](https://mobbin.com/screens/782baf2b-1d87-4a1c-a461-a87acc585ba9)

**Proposed pattern.** A **table with health words** and a small summary column, like Linear's projects list ([Linear: Projects list with Health column and a right-side health breakdown… (R62)](https://mobbin.com/screens/fb06f720-0dcd-423f-bba9-83b54701bc4c)).

**Layout.** Columns: Project (monogram + name) · Apps (platform glyphs iOS / Android, count) · Sources (up to 4 marks at 20 px + "+3") · Data (health word: Fresh / Stale 2 / Needs re-auth) · Memory ("12 notes · updated 2 h ago") · Approvals (count, only if > 0) · Repos (count). Right summary rail: "3 projects · 2 fresh · 1 stale". "New project" button + "Ask your agent to create one" copy prompt.

**States and actions.** Empty ([Render: You haven't created any services yet as a grid of next-step cards… (R55)](https://mobbin.com/screens/63958e19-2913-4d0e-85d9-39c9654e106b)): two cards, "Ask your agent to create your first project" (copy prompt, `project_create` + `app_add`) and "Create it here"; plus "Load demo data". Row click → Project overview. Row menu: Open memory, Open sources, Settings.

**Motion.** Hover row background 120 ms. Health word cross-fades on change.

**Accessibility.** Real `<table>` with `<caption>`; marks have `alt` = provider name; the "+3" is a button that lists the rest.

### 4.3 Project overview (`/projects/$id/overview`) — the project "dossier"

**Problem today.** A list of apps and sources with "Demo data" after each and one green line "All good: nothing needs your attention" (`07-demo-project-overview-dark.png`). It answers "what is configured", not "is it working, what did the agent do, what does it know".

**References.** [Supabase: Project home (R10)](https://mobbin.com/screens/782baf2b-1d87-4a1c-a461-a87acc585ba9) · [Vercel: Project overview with "Production checklist 4/6" card and rollback… (R11)](https://mobbin.com/screens/d8e63884-5d43-4337-bf31-5667bc4ba5db) · [Neon: Project dashboard (R09)](https://mobbin.com/screens/aa9dd755-c391-46a3-a8bc-72a6db831fde) · [Braintrust: Project overview with suggested question chips for the built-in… (R12)](https://mobbin.com/screens/444cc680-3525-4126-b887-7ec14236c50d) · [PlanetScale: Audit log (R04)](https://mobbin.com/screens/350460dd-4eba-4197-9f8e-f18d0e96cfef)

**Proposed pattern.** A **dossier header** of four state tiles (words, not numbers) + checklist until ready + facts rail + this project's activity and memory brief.

**Layout.**
- Title row: project name (h1) · app chips (platform glyph + bundle ID in mono) · currency and time zone chips.
- **Dossier tiles** ([Supabase: Project home (R10)](https://mobbin.com/screens/782baf2b-1d87-4a1c-a461-a87acc585ba9)), 4 across, each icon square + mono uppercase label + one state line: `SOURCES` "7 fresh · last pull 13:58 UTC" · `CODE` "2 repos linked" or "No repository linked" · `MEMORY` "12 notes · brief 3.1 / 8.5 KB · updated 2 h ago" · `APPROVALS` "None pending" / "1 pending".
- **Ready for your agent 4/6** card ([Vercel: Project overview with "Production checklist 4/6" card and rollback… (R11)](https://mobbin.com/screens/d8e63884-5d43-4337-bf31-5667bc4ba5db)) until done: app added · source connected · first pull · repo linked · agent connected · first question asked (= first `sql_query` on this project).
- Left 8 cols: **Activity in this project** (Home's feed filtered) and **Sources** as compact rows (mark, name, health word, last pull, next pull).
- Right 4 cols: **Facts** ([Neon: Project dashboard (R09)](https://mobbin.com/screens/aa9dd755-c391-46a3-a8bc-72a6db831fde)): project ID (mono), currency, reporting time zone, retention, generation; **Memory brief** preview (first 8 lines of what the agent receives, framed "What your agent reads first"); **Ask your agent** ([Braintrust: Project overview with suggested question chips for the built-in… (R12)](https://mobbin.com/screens/444cc680-3525-4126-b887-7ec14236c50d)): 3 copy-only questions taken from `docs/product/core-questions.md` Q-01…Q-08 for this project ("Why did Habit Harbor's revenue change last week? Use MIA."). Copy only: MIA never answers (no chat, U-01).

**States and actions.** No sources: the SOURCES tile says "No source yet" and links to Sources with the agent prompt. Stale source: tile turns warning with "1 stale". Actions: Manage sources, Open memory, Copy question, Request sync (calls the same path as `sync_request`).

**Motion.** Checklist items tick with a 200 ms stroke draw; the card collapses (height + fade 220 ms) when 6/6 and never returns.

**Accessibility.** Tiles are `<dl>` pairs; "Copy question" buttons announce "Copied" via `role="status"`.

### 4.4 Sources catalog + connect dialog (`/connections`, project Sources tab, wizard)

**Problem today.** The catalog is decent (search, category chips with counts, tiles with Shared / Project-only and time estimates, `2026-12-21/13-setup-sources-light.png`), but it is a pure "add" screen: connected and failing sources look the same as unconnected ones; the Connections table repeats "Demo data" and "Sample data, never syncs" in every row (`14-demo-connections-light.png`); the connect dialog is a long form and offers no "let your agent do it".

**References.** [Amplitude: Data catalog (R01)](https://mobbin.com/screens/c25fb359-5a1e-46c0-8620-bb046b00bd90) · [LangChain (Fleet): Integrations grouped by vendor with inline status pills (R02)](https://mobbin.com/screens/c3ee2df7-4268-4daa-a45d-194770781ec6) · [Perplexity: Connectors (R03)](https://mobbin.com/screens/d55ae036-f712-40c1-b4c5-9650aa9dd6e4) · [Customer.io: Integrations table (R16)](https://mobbin.com/screens/e95bd92b-7d41-4dff-aa5d-3eef55514906) · [Tines: Connector dialog (R18)](https://mobbin.com/screens/21391d60-5c38-473f-974e-455f13e625c2) · [Base44: Credential modal (R19)](https://mobbin.com/screens/de41b560-d9e4-4633-890a-c21d25c84f29) · [Gumloop: Setup guide with a Copy / Open button on each numbered step (R20)](https://mobbin.com/screens/10c24383-85bd-4e45-a71e-67b1995570b9) · [Linktree: Connect dialog (R21)](https://mobbin.com/screens/c68251e9-7657-4de7-bda0-7dee06e601c6) · [Tines: Connection details (R15)](https://mobbin.com/screens/d093368c-c643-41ab-b309-5ec2968a0896)

**Proposed pattern.** **One catalog that is also a status board**, with a state filter and a category rail; the connect dialog leads with the agent hand-off and keeps a guided manual path.

**Layout.**
- Header: "Sources" · state segmented control **All · Connected · Needs attention · Available** ([Perplexity: Connectors (R03)](https://mobbin.com/screens/d55ae036-f712-40c1-b4c5-9650aa9dd6e4)) · search ("RevenueCat, ads, GA4…") · "Connect a source".
- Left rail ([Amplitude: Data catalog (R01)](https://mobbin.com/screens/c25fb359-5a1e-46c0-8620-bb046b00bd90)): categories with counts (Revenue 3 · Stores 2 · Ads 4 · Ad monetization 2 · Analytics 2 · Attribution 3 · Code 1 · Built in 1).
- Grid: "Most studios start here" row first (RevenueCat, App Store Connect, Google Play); then by vendor family ([LangChain (Fleet): Integrations grouped by vendor with inline status pills (R02)](https://mobbin.com/screens/c3ee2df7-4268-4daa-a45d-194770781ec6): Apple · Google · ad networks · MMPs). **Tile** = mark · name · one-line what it brings · Shared/Project-only glyph · **state word on the tile** ([LangChain (Fleet): Integrations grouped by vendor with inline status pills (R02)](https://mobbin.com/screens/c3ee2df7-4268-4daa-a45d-194770781ec6), [Customer.io: Integrations table (R16)](https://mobbin.com/screens/e95bd92b-7d41-4dff-aa5d-3eef55514906)): Connected · Quiet since 09:12 · Failing (401) · Needs re-auth · Not syncing in this version · Available (~5 min).
- Connected list view (toggle): the current table, minus repeated pills: Connection · Kind · Health word · Last pull · Next pull · Projects.
- **Connect dialog** (560 px, two tabs):
  1. **"Let your agent do it"** (default when an agent token exists): a prompt to copy ("Connect RevenueCat to Habit Harbor in MIA. Use connection_create, then send me the credential link."), and a sentence: "You will type the key on a single-use MIA page. Your agent never sees it." (ADR-0043).
  2. **"Do it here"**: Guide switch remembered per user ([Tines: Connector dialog (R18)](https://mobbin.com/screens/21391d60-5c38-473f-974e-455f13e625c2)); step cards (1 Open RevenueCat → Project settings → API keys `[Open ↗]` ([Gumloop: Setup guide with a Copy / Open button on each numbered step (R20)](https://mobbin.com/screens/10c24383-85bd-4e45-a71e-67b1995570b9)); 2 Create a v2 secret key with read access; 3 Paste it here) with a path hint under each field ([Base44: Credential modal (R19)](https://mobbin.com/screens/de41b560-d9e4-4633-890a-c21d25c84f29)); **"What MIA will read"** (streams from `connector.yaml`) and **"What MIA never does"** ([Linktree: Connect dialog (R21)](https://mobbin.com/screens/c68251e9-7657-4de7-bda0-7dee06e601c6)); footer state chip **Untested → Testing… → Verified** ([Tines: Connector dialog (R18)](https://mobbin.com/screens/21391d60-5c38-473f-974e-455f13e625c2)); on test, show the call made: host, HTTP status, duration, allowlist entry matched (secrets redacted) ([Tines: Connection details (R15)](https://mobbin.com/screens/d093368c-c643-41ab-b309-5ec2968a0896)).

**States and actions.** Not syncing in this version: tile muted with the reason, no Connect. Failing: tile danger word + "Fix" opens the credential replacement. Shared source already connected: dialog opens in Manage/Assign mode (ADR-0035). Agent hand-off without public HTTPS on a default install: say so plainly and fall back to "Do it here" (diagnosis §1 C-02, until fixed).

**Motion.** Filter changes reflow the grid with a 150 ms opacity cross-fade (no layout animation of 18 tiles). The test chip morphs Untested → Testing (spinner) → Verified (check draw 200 ms).

**Accessibility.** State filter is a `radiogroup`; category rail is a list of links with `aria-current`; tile state is in the accessible name ("RevenueCat, connected, last pull 13:58 UTC"). The test log is a `<details>` region.

### 4.5 Connection detail (`/connections/$id`)

**Problem today.** `panel/src/connections/connection-page.tsx` is 1,422 lines (diagnosis §3; this route is not in the 2026-12-21 capture sets); health, streams, errors and settings compete; "Error" and "no new data" are not separated.

**References.** [Databricks: Pipeline run (R17)](https://mobbin.com/screens/2a53f9eb-b8e1-4958-afb7-f441acbdf414) · [Customer.io: Integrations table (R16)](https://mobbin.com/screens/e95bd92b-7d41-4dff-aa5d-3eef55514906) · [Sentry: Integration request log with status chips and "Errors only" (R07)](https://mobbin.com/screens/de9d35ab-8456-4255-8fa7-49000ea9b7a2) · [Tines: Connection details (R15)](https://mobbin.com/screens/d093368c-c643-41ab-b309-5ec2968a0896) · [Obvious: Settings rows with "Data Retention (R63)](https://mobbin.com/screens/20c453fc-7c66-4931-b154-d6efdb1a2094)

**Proposed pattern.** **Run-centric detail**: a header with one health word, a run picker, per-stream status, an event log with level filters, and a settings rail ([Databricks: Pipeline run (R17)](https://mobbin.com/screens/2a53f9eb-b8e1-4958-afb7-f441acbdf414)).

**Layout.**
- Header: mark (40 px) · account name · Kind · **health word** ([Customer.io: Integrations table (R16)](https://mobbin.com/screens/e95bd92b-7d41-4dff-aa5d-3eef55514906): Fresh / Quiet / Stale / Failing / Needs re-auth) · "Sync now" · menu.
- Left 8 cols: **Run picker** ("Pull of 13:58 UTC · Completed · 42 s"); **Streams** table (stream · last complete pull · rows in last pull · restatement window · state); **Event log** with Info / Warning / Error chips and "Errors only" ([Sentry: Integration request log with status chips and "Errors only" (R07)](https://mobbin.com/screens/de9d35ab-8456-4255-8fa7-49000ea9b7a2)); a failed run shows `error_kind`, the vendor's message (untrusted, framed) and the fix link.
- Right 4 cols: **Facts** (connection ID mono, created, credential "Saved · never shown again" (U-08), allowlisted hosts (U-05), sync every, history depth); **Projects** using it; **Last test** with the call summary ([Tines: Connection details (R15)](https://mobbin.com/screens/d093368c-c643-41ab-b309-5ec2968a0896)); **Danger zone** (Disconnect: confirm names affected projects; data stays, U-04).

**States and actions.** Needs re-auth: a top banner with "Replace credential" (opens the single-use page). Backfill running: determinate bar per stream with "day 112 of 365". Demo connection: banner only, no Sync now.

**Motion.** New log rows fade in; the run picker swaps content with a 150 ms cross-fade.

**Accessibility.** Log is a `<table>` with level as text; the run picker is a labelled `<select>`/combobox.

### 4.6 Data (`/data`, `/data/$table`)

**Problem today.** One column; the catalog list renders every table with long restatement prose; a native select for scope; the page is 46,781 px tall (`15-demo-data-dark.png`, crop `raw/design-mobbin/current-data-top-crop.png`; C-04).

**References.** [Snowflake: Database Explorer (R47)](https://mobbin.com/screens/66931473-96dc-4af4-888d-28e573455b58) · [Cofounder: Database table list (R49)](https://mobbin.com/screens/e3b93879-3051-43f6-9016-2b68d4041a20) · [Neon: Tables (R50)](https://mobbin.com/screens/47110541-5ac2-4ef9-9b42-35befaceec88) · [Hex: Data browser (R48)](https://mobbin.com/screens/645fe50a-c4e4-4f1c-b172-33f22a7327be) · [Stripe (Workbench): Developer overview (R08)](https://mobbin.com/screens/a5d970b4-6274-47f5-b89e-99bcb7cd7c5d)

**Proposed pattern.** A **three-pane explorer**, one table per URL, prose moved into the table's Details tab ([Snowflake: Database Explorer (R47)](https://mobbin.com/screens/66931473-96dc-4af4-888d-28e573455b58)).

**Layout.**
- Left 280 px: scope (project switcher), search, layer groups (`core` · `link` · `meta` · `raw`) with counts; each row = mono table name, layer under it, freshness dot, row count right ([Cofounder: Database table list (R49)](https://mobbin.com/screens/e3b93879-3051-43f6-9016-2b68d4041a20)); summary "41 tables across 4 layers". Virtualised list.
- Main: breadcrumb `core / ad_spend_daily`; **fact strip** ([Snowflake: Database Explorer (R47)](https://mobbin.com/screens/66931473-96dc-4af4-888d-28e573455b58)): grain · sources (marks 16 px) · last pull · rows · generation; tabs **Preview · Columns · Freshness · Lineage**. Preview grid: type and unit under each header (`DECIMAL(38,9) · USD`) ([Neon: Tables (R50)](https://mobbin.com/screens/47110541-5ac2-4ef9-9b42-35befaceec88)), mono IDs, right-aligned exact decimals, footer "50 of 12,480 rows · 312 ms · GEN 41". Columns: name, type, unit, `vendor_computed` badge, PII class, **"Agent sees"** badge (exposed / hashed / hidden, from `mcp_exposure`, [Hex: Data browser (R48)](https://mobbin.com/screens/645fe50a-c4e4-4f1c-b172-33f22a7327be)). Freshness: per stream from `sync_status`. Lineage: raw files → core table (text list, no graph lib).
- **Docked SQL line** at the bottom ([Stripe (Workbench): Developer overview (R08)](https://mobbin.com/screens/a5d970b4-6274-47f5-b89e-99bcb7cd7c5d)): "Read-only · same sandbox as your agent" + ⌘↵; expands to a 40 % pane with results.

**States and actions.** No table selected: the main pane teaches the layers in four lines and lists the 5 most-used tables. No published generation yet: "First warehouse build is running (usually a few minutes)" + link to Activity. Sandbox refusal: danger callout with the reason.

**Motion.** Pane switch: content cross-fade 120 ms; the SQL dock slides up 200 ms.

**Accessibility.** Tree is a nav list with `aria-current`; grid is a `<table>` with `<caption>` (table + scope); ⌘↵ has a visible button.

### 4.7 Agents (`/agents`)

**Problem today.** Tokens, client snippets, OAuth and recent calls on one long page; the wizard's version asks 7 permission checkboxes and has no copy-prompt hand-off (`03-demo-connect-your-agent-dark.png`, `04-demo-agent-token-dark.png`).

**References.** [Dovetail: MCP client grid (R26)](https://mobbin.com/screens/f5359ff2-e291-4fda-be91-94a6f655c9df) · [Supabase: Connect to your project sheet (R25)](https://mobbin.com/screens/2c39a77f-3e18-453a-ac4e-42b993ea2552) · [Grok (xAI console): First-run dashboard (R54)](https://mobbin.com/screens/8d063d6f-c0ef-4a38-931a-f6fd0c353397) · [Resend: API keys table (R29)](https://mobbin.com/screens/babeaba9-a955-4e22-b1d3-c386d5ab37f6) · [Airwallex: API keys (R31)](https://mobbin.com/screens/a55f96a4-38f8-4863-8768-a134fd577deb) · [Cohere: API keys grouped by kind with mono uppercase headers (Production… (R30)](https://mobbin.com/screens/57fe2433-aebd-4d9d-bcbd-fe4063272b8d) · [Bonsai: MCP tab (R27)](https://mobbin.com/screens/82d80d5d-de4d-477e-9889-be8c929a0dc8) · [Slack (Cursor app install): Allow Cursor to access Slack (R60)](https://mobbin.com/screens/2c3edc0e-5acd-4330-b8bb-e3b13ef1dfaa) · [Mintlify: MCP admin (R28)](https://mobbin.com/screens/7b23e95a-7215-4db8-8d84-58ac039ab68d)

**Proposed pattern.** **Pick a client → get a tailored sheet with one copy prompt → watch the first call arrive**; access is a table you scan for reach and last use.

**Layout.**
- **Endpoint row** ([Mintlify: MCP admin (R28)](https://mobbin.com/screens/7b23e95a-7215-4db8-8d84-58ac039ab68d) explain-left/control-right): MCP URL (copy) · reach ("Local only · 127.0.0.1" or "Public · https://…") · OAuth on/off.
- **Client grid** ([Dovetail: MCP client grid (R26)](https://mobbin.com/screens/f5359ff2-e291-4fda-be91-94a6f655c9df)): Claude Code · Claude Desktop · claude.ai · ChatGPT · Cursor · Codex · VS Code · Other. Remote clients disabled with the reason until a public HTTPS URL exists.
- **Client sheet** (right, 520 px): Step 1 access preset as three radio cards instead of 7 checkboxes: **Read** (read data, request syncs) · **Read + memory + setup** (recommended for agent-first setup) · **Custom…** (the full list, grouped "What this agent can read" / "What it can ask you to approve", [Slack (Cursor app install): Allow Cursor to access Slack (R60)](https://mobbin.com/screens/2c3edc0e-5acd-4330-b8bb-e3b13ef1dfaa)); projects All / selected. Step 2 shown-once token + the client's command block + **"Copy prompt for your agent"** ([Supabase: Connect to your project sheet (R25)](https://mobbin.com/screens/2c39a77f-3e18-453a-ac4e-42b993ea2552)). Step 3 live "Waiting for first call…" → "Connected · `setup_status` at 14:06 UTC" ([Grok (xAI console): First-run dashboard (R54)](https://mobbin.com/screens/8d063d6f-c0ef-4a38-931a-f6fd0c353397)).
- **Access table** ([Resend: API keys table (R29)](https://mobbin.com/screens/babeaba9-a955-4e22-b1d3-c386d5ab37f6), [Airwallex: API keys (R31)](https://mobbin.com/screens/a55f96a4-38f8-4863-8768-a134fd577deb)), grouped ([Cohere: API keys grouped by kind with mono uppercase headers (Production… (R30)](https://mobbin.com/screens/57fe2433-aebd-4d9d-bcbd-fe4063272b8d)) Agent tokens · Remote agents (OAuth grants) · Setup token: name · client · token prefix chip (`mia_…a1b2`) · permissions in words · **Reach** (All projects / chips) · last call (links to Activity filtered) · created · Revoke. Under it: "Revoke any agent you don't recognise." ([Bonsai: MCP tab (R27)](https://mobbin.com/screens/82d80d5d-de4d-477e-9889-be8c929a0dc8)).
- **Recent calls**: Home's Activity filtered to calls.

**States and actions.** No tokens: client grid is the empty state. Revoked: muted row + "Revoked 14:10 UTC". Token used after revoke: Needs-you item on Home.

**Motion.** Sheet slides in 220 ms; waiting dot breathes (opacity 0.4↔1, 1.6 s) only while waiting, stops on connect (check draw).

**Accessibility.** Token never placed in `aria-live`; copy buttons named per client ("Copy Claude Code command").

### 4.8 Approvals + proposal (`/actions`, `/actions/$proposalId`)

**Problem today.** Text-heavy list and review; decision buttons do not stand out from evidence; the agent's words and the platform's facts are interleaved (diagnosis §3; no current capture of this route exists in the 2026-12-21 sets: **not captured**).

**References.** [Replit: Agent summary on the left, "Review changes" diff on the right,… (R32)](https://mobbin.com/screens/e92dd0ec-6660-4610-930a-38900c351734) · [ElevenLabs: Review changes modal (R33)](https://mobbin.com/screens/ff16450b-9de9-4c60-8738-770be8df0a5c) · [Semrush: Original vs New side by side with "Keep original version" /… (R34)](https://mobbin.com/screens/ed82aafc-c4dc-442d-87fc-359f7347f940) · [Devin: PR review (R35)](https://mobbin.com/screens/e48cb198-fd26-4a92-b17a-a988aa5cbef8) · [Airwallex (iOS): Reject request sheet (R37)](https://mobbin.com/screens/d2b7cfb5-a4d0-4721-8174-f162a101ee93) · [Revolut Business (iOS): Reject card request? with the subject and amount in the title,… (R38)](https://mobbin.com/screens/ffa3d50b-dfd2-4f06-b091-90e455c2f339) · [Turo (iOS): Report sheet (R39)](https://mobbin.com/screens/c4f2fbe4-4afe-48fd-8a23-60bb102af16a)

**Proposed pattern.** Inbox → **two-pane proposal**: left the agent's account (untrusted), right what changes (facts read from the platform) with a guardrail rail and a decision bar whose buttons name the outcome.

**Layout.**
- **Inbox**: Pending · History; row = platform mark · one-line change in plain words ("Raise *US – Broad* daily budget 50.00 → 70.00 USD") · project · proposed by (token) · age · guardrails icon. No inline approve (U-02).
- **Proposal** (1200 px): left 5 cols **"Agent's account"** ([Replit: Agent summary on the left, "Review changes" diff on the right,… (R32)](https://mobbin.com/screens/e92dd0ec-6660-4610-930a-38900c351734)): rationale and evidence list, rendered plain, labelled "Written by Claude Code, not by MIA". Right 7 cols **"What changes"**: per action a diff table with columns labelled by source ([ElevenLabs: Review changes modal (R33)](https://mobbin.com/screens/ff16450b-9de9-4c60-8738-770be8df0a5c)) "Live in Google Ads (read 14:03 UTC)" vs "Proposed"; +/− glyphs and soft backgrounds; **Guardrails rail** ([Devin: PR review (R35)](https://mobbin.com/screens/e48cb198-fd26-4a92-b17a-a988aa5cbef8)): "5 of 5 passed", staleness "Live value unchanged since proposal", "Re-authentication required".
- **Decision bar** (sticky bottom of the right pane): **"Keep 50.00 USD/day"** (reject) and **"Apply 70.00 USD/day"** (approve) ([Semrush: Original vs New side by side with "Keep original version" /… (R34)](https://mobbin.com/screens/ed82aafc-c4dc-442d-87fc-359f7347f940)); re-auth field expands inline when required.
- **Reject sheet** ([Turo (iOS): Report sheet (R39)](https://mobbin.com/screens/c4f2fbe4-4afe-48fd-8a23-60bb102af16a), [Airwallex (iOS): Reject request sheet (R37)](https://mobbin.com/screens/d2b7cfb5-a4d0-4721-8174-f162a101ee93), [Revolut Business (iOS): Reject card request? with the subject and amount in the title,… (R38)](https://mobbin.com/screens/ffa3d50b-dfd2-4f06-b091-90e455c2f339)): title restates the change ("Reject +20.00 USD/day on US – Broad?"); reasons as radio (Too large a change · Wrong campaign or account · Data looks stale · Not now · Other, write why); counter on the text; line "Your agent sees this reason and can propose again."
- **After decision**: a dated outcome line ("Applied · read back from Google Ads at 14:05 UTC") + "Undo (creates a new proposal)"; in D2 drawn as an outlined decision stamp in the outcome colour.

**States and actions.** Stale (platform value changed): warning banner, Apply disabled with the reason, "Refresh live value". Unknown outcome: warning + "Check again". Manual step: "Open in Google Ads ↗" + "Verify the change". Writes master switch off: proposals still listed, Apply disabled with "Writes are off · Guardrails".

**Motion.** Decision bar never animates its buttons' positions. Outcome line fades in 200 ms. Reject sheet slides up 220 ms.

**Accessibility.** Enter never submits Apply; Apply needs click or Space on focus; diff table with `<th scope>`; the rationale region is labelled; the page works at 390 px wide (the approval link is often opened on a phone): panes stack, decision bar stays at the bottom.

### 4.9 Memory (`/projects/$id/memory`, `/memory`)

**Problem today.** A list + reader; the headline is a byte counter; every note shows "Unconfirmed"; backlinks at the bottom; history is a raw monospace two-column table without collapsing (`09-…`, `10-…`, `13-demo-project-memory-history-light.png`). The second-brain value (O-02) is invisible.

**References.** [Base44: Agent Memory (R44)](https://mobbin.com/screens/9128eb56-60e7-42e2-a406-fc289c4781a1) · [hilos: Workspace Memory (R45)](https://mobbin.com/screens/20238342-99a7-443d-a266-11487fe6f32d) · [GitBook: Rendered page with inline word diff + version history rail… (R40)](https://mobbin.com/screens/3ca28996-7b99-4add-af2f-c3ee8a8ceac4) · [Plane: Version history rail + "Compare versions" / "Restore this version"… (R41)](https://mobbin.com/screens/afc55a5a-4236-4f12-859d-9d38a55bd06d) · [Superhuman Docs: Version history grouped by day with actor avatars and collapsed "3… (R42)](https://mobbin.com/screens/19d4df67-659e-40ec-be27-16e113e97988) · [Mintlify: Split diff of a doc with "10 unmodified lines" collapsed and line… (R36)](https://mobbin.com/screens/75a194a1-ad5f-44e0-b8eb-6f78bd5598ee)

**Proposed pattern.** Three views of one memory ([Base44: Agent Memory (R44)](https://mobbin.com/screens/9128eb56-60e7-42e2-a406-fc289c4781a1)): **Notes** (the vault), **Brief** (exactly what the agent reads first), **Runlog** (one line per conversation, by day); history as a rendered diff with a sentence rail.

**Layout.**
- Header sentence ([Base44: Agent Memory (R44)](https://mobbin.com/screens/9128eb56-60e7-42e2-a406-fc289c4781a1)): "What your agent remembers about Puzzle Pals, and where each note came from." Actions: New note · Import · Export as Obsidian vault.
- **Brief card** ([hilos: Workspace Memory (R45)](https://mobbin.com/screens/20238342-99a7-443d-a266-11487fe6f32d)) at the top of Notes: size against budget as a thin bar (3.1 / 8.5 KB), "Agents read this first", "Preview".
- **Notes view**: left 300 px vault tree: Hubs (8) · Topics · Archived, search over titles and bodies; note rows show author kind (agent / you), updated, flags (stale, unconfirmed) as small text, not chips on every row. Reader (document column 720 px): title, one-line summary, **"Linked from" chips under the summary** (moved to the top), body, outgoing links, footer "Revision r3 · Claude Code · 2 h ago · History".
- **History** (side sheet, 760 px): rail grouped by day; consecutive agent revisions in one conversation collapse ("Claude Code · 3 revisions") ([Superhuman Docs: Version history grouped by day with actor avatars and collapsed "3… (R42)](https://mobbin.com/screens/19d4df67-659e-40ec-be27-16e113e97988)); each entry is a sentence with reason ([GitBook: Rendered page with inline word diff + version history rail… (R40)](https://mobbin.com/screens/3ca28996-7b99-4add-af2f-c3ee8a8ceac4)). Main: rendered-Markdown diff with margin change bars, unchanged runs collapsed ("12 unchanged lines") ([Mintlify: Split diff of a doc with "10 unmodified lines" collapsed and line… (R36)](https://mobbin.com/screens/75a194a1-ad5f-44e0-b8eb-6f78bd5598ee)), toggle Rendered / Source; old revision is read-only with **"Restore as new revision"** ([Plane: Version history rail + "Compare versions" / "Restore this version"… (R41)](https://mobbin.com/screens/afc55a5a-4236-4f12-859d-9d38a55bd06d)).
- **Runlog view**: days with lines "14:06 · Claude Code · Checked why trial conversions dropped; updated Revenue hub" with refs as links.
- `/memory` (all projects): recent changes across projects + runlog of the last 7 days.

**States and actions.** Memory off: one explanatory card + "Turn on" (settings). Empty project memory: three cards ([Render: You haven't created any services yet as a grid of next-step cards… (R55)](https://mobbin.com/screens/63958e19-2913-4d0e-85d9-39c9654e106b)): "Ask your agent to write the overview", "Import a CLAUDE.md or Obsidian vault", "Write the first note". Conflict on edit: the current two-way merge view stays, restyled as the history diff.

**Motion.** Switching notes cross-fades the reader 120 ms; history sheet 220 ms slide.

**Accessibility.** Diff uses `<ins>/<del>` plus +/− text; the tree is a nav list; note body is plain Markdown rendering with agent text treated as untrusted (no raw HTML).

### 4.10 Settings (`/settings/*`)

**Problem today.** Long mixed page with plain muted empty lines (`settings/settings-page.tsx:315,961`, diagnosis §3).

**References.** [Mintlify: MCP admin (R28)](https://mobbin.com/screens/7b23e95a-7215-4db8-8d84-58ac039ab68d) · [Obvious: Settings rows with "Data Retention (R63)](https://mobbin.com/screens/20c453fc-7c66-4931-b154-d6efdb1a2094) · [Supabase: Database Backups (R64)](https://mobbin.com/screens/f235ce4f-8194-4369-851e-093a4c8d1e2c)

**Proposed pattern.** Sub-pages (General · Security · Access URL · Backups · Retention · Updates) with **explain-left / control-right rows** ([Mintlify: MCP admin (R28)](https://mobbin.com/screens/7b23e95a-7215-4db8-8d84-58ac039ab68d)); each automated job states its schedule in a sentence and its last run as a state ([Obvious: Settings rows with "Data Retention (R63)](https://mobbin.com/screens/20c453fc-7c66-4931-b154-d6efdb1a2094), [Supabase: Database Backups (R64)](https://mobbin.com/screens/f235ce4f-8194-4369-851e-093a4c8d1e2c)).

**Layout.** Row = title + consequence sentence (left 5 cols) · control (right 7 cols) · inline save state. Backups: "MIA backs up the data folder every day at 03:00 UTC." then list (date · size · Download); restore documented as a host command. Retention: period input with the allowed range beside it; purges go through `/confirm`. Security: password, 2FA, sessions (revoke), all human-only.

**States and actions.** Never run → "Never run" chip; failing backup → Home Needs-you item.

**Motion / Accessibility.** Save state text changes with `role="status"`; no motion beyond 120 ms hovers.

### 4.11 Human pages: `/connect/$linkId`, `/confirm/$linkId`, `/setup`

**Problem today.** `/connect` and `/confirm` end in "You can close this page and go back to your agent" (`connect-page.tsx:202-219`, `confirm-page.tsx:182-190`). `/setup` is 9 steps; the agent arrives at step 8.

**References.** [Zoho CRM: Standalone "Verify your identity" page (R58)](https://mobbin.com/screens/fb781108-b5be-4801-80b3-35bbff77f474) · [Slack (Cursor app install): Allow Cursor to access Slack (R60)](https://mobbin.com/screens/2c3edc0e-5acd-4330-b8bb-e3b13ef1dfaa) · [Base44: Credential modal (R19)](https://mobbin.com/screens/de41b560-d9e4-4633-890a-c21d25c84f29) · [Pipedrive: Setup guide (R23)](https://mobbin.com/screens/c1795eb0-a714-4c8c-8108-b3f18c8faee1) · [WorkOS: Let's get started (R56)](https://mobbin.com/screens/c749cd26-3c7c-4c16-a9c8-10a81fc60747) · [HoneyBook: Step-by-step list with time estimates + "Set up your account 0/7"… (R22)](https://mobbin.com/screens/92570251-40d6-464c-9433-ad24a60f68fe) · [Slite: Get-started card with done ticks and one live action; sidebar "Set up (R24)](https://mobbin.com/screens/2cf47d17-840a-4914-aeb1-1a931dd49227) · [Grok (xAI console): First-run dashboard (R54)](https://mobbin.com/screens/8d063d6f-c0ef-4a38-931a-f6fd0c353397)

**Proposed pattern.** **Single-purpose pages outside the shell** that state who asked, why, what will happen, and what happens next. Setup keeps only the human steps and hands off to the agent.

**Layout.**
- **`/connect`** (480 px column, centred): MIA mark small · "Claude Code asked you to connect **RevenueCat** to **Habit Harbor**" (requester from the link record, framed as the token name) · who is signed in + "Not you?" ([Zoho CRM: Standalone "Verify your identity" page (R58)](https://mobbin.com/screens/fb781108-b5be-4801-80b3-35bbff77f474)) · "What MIA will read" / "What it never does" ([Slack (Cursor app install): Allow Cursor to access Slack (R60)](https://mobbin.com/screens/2c3edc0e-5acd-4330-b8bb-e3b13ef1dfaa)) · fields with path hints ([Base44: Credential modal (R19)](https://mobbin.com/screens/de41b560-d9e4-4633-890a-c21d25c84f29)) · "Save and test" · expiry ("Link expires in 13 min, single use"). **Outcome**: "Saved and tested · first pull starts now (~2 min)" + "Your agent will see *saved and tested* on its next call" + links "Open connection" and "Back to MIA Home". Failure: reason, fix link, "Try again" (new link must come from the agent: say so).
- **`/confirm`**: operation summary in MIA's words first; the agent's summary below it, framed as untrusted; re-auth (password or 6-digit code) ([Zoho CRM: Standalone "Verify your identity" page (R58)](https://mobbin.com/screens/fb781108-b5be-4801-80b3-35bbff77f474)); outcome + "Open Activity".
- **`/setup`** shrinks to 3 human steps ([Pipedrive: Setup guide (R23)](https://mobbin.com/screens/c1795eb0-a714-4c8c-8108-b3f18c8faee1) two groups): **Only you can do these** — 1 Admin password + 2FA · 2 Save the encryption key (download required, not a checkbox) · 3 Connect your agent (client grid + copy prompt, [WorkOS: Let's get started (R56)](https://mobbin.com/screens/c749cd26-3c7c-4c16-a9c8-10a81fc60747) strip). Then **Your agent can do these** listed with times ([HoneyBook: Step-by-step list with time estimates + "Set up your account 0/7"… (R22)](https://mobbin.com/screens/92570251-40d6-464c-9433-ad24a60f68fe)): create a project · add apps · connect sources · link a repo — each with "or do it here". The done screen is Home's waiting state ([Grok (xAI console): First-run dashboard (R54)](https://mobbin.com/screens/8d063d6f-c0ef-4a38-931a-f6fd0c353397)). Demo stays a choice on step 3 ("Explore with demo data first"). Depends on the setup token (P16.14, M33) and `setup_admin_link` (P16.15).

**States and actions.** Expired or used link: "This link was used at 14:02 UTC" / "expired"; next step: "Ask your agent for a new link". Not signed in: sign-in first, then return to the link.

**Motion.** None beyond button states; these pages are about trust.

**Accessibility.** Autofocus first field; error summary at the top with links to fields; works at 390 px; `role="status"` on outcome.

### 4.12 Global patterns

**Command palette (⌘K)** — [Graphite: Command menu (R51)](https://mobbin.com/screens/c51b44f5-056e-40b3-91b0-bfa98c755693) · [incident.io: Command palette (R52)](https://mobbin.com/screens/907900ee-1dca-4726-ae50-9e043eecfbe4) · [Better Stack: Dark ops console (R53)](https://mobbin.com/screens/5a17a91b-e40a-46bc-b93f-57e720abd6dc). Groups: **Needs you** (pending approvals, failing credentials by name) first ([incident.io: Command palette (R52)](https://mobbin.com/screens/907900ee-1dca-4726-ae50-9e043eecfbe4)); **Actions** (Connect a source, Create agent token, Turn writes off, Copy MCP URL); **Go to** with two-key sequences shown inline (G H Home, G A Approvals, G D Data, G M Memory, G S Sources) ([Graphite: Command menu (R51)](https://mobbin.com/screens/c51b44f5-056e-40b3-91b0-bfa98c755693)); **Search** projects, tables, notes. Scope label (All projects / Puzzle Pals) in the input ([Better Stack: Dark ops console (R53)](https://mobbin.com/screens/5a17a91b-e40a-46bc-b93f-57e720abd6dc)). `cmdk` ≈ 8 KB gzip (previous estimate, ADR-0035 deferred list) — verify with `pnpm budget`.

**Empty states that teach** — [Render: You haven't created any services yet as a grid of next-step cards… (R55)](https://mobbin.com/screens/63958e19-2913-4d0e-85d9-39c9654e106b) · [Basedash: Dark empty state with a dot-matrix illustration, one line, one button (R57)](https://mobbin.com/screens/e8be089a-4841-4693-852b-427c96690749) · [Grok (xAI console): First-run dashboard (R54)](https://mobbin.com/screens/8d063d6f-c0ef-4a38-931a-f6fd0c353397) · [Stripe (Workbench): Developer overview (R08)](https://mobbin.com/screens/a5d970b4-6274-47f5-b89e-99bcb7cd7c5d). Rule: an empty list shows 2–4 real next steps, each one line, the agent path first; reassurance states are positive ("Nothing needs you") not blank. D1 illustrations: monochrome dot-matrix/scan-line SVG glyphs of the subject (table, key, document, wire), < 2 KB each, drawn in-house ([Basedash: Dark empty state with a dot-matrix illustration, one line, one button (R57)](https://mobbin.com/screens/e8be089a-4841-4693-852b-427c96690749)); D2: no illustrations, a typographic "nil" line with a rule.

**Untrusted text frame.** Everywhere agent or source text appears: a muted block with an author line ("Written by Claude Code · not checked by MIA"), plain-text rendering, no links auto-activated (S-08).

---

## 5. Design language: two directions for the mockup round

Both directions keep the ADR-0035 mechanics (semantic tokens, 2 px control boundaries measured as rendered, status = icon + word, system fonts, no web font download, U-05) and change the identity. Contrast ratios below were computed with the WCAG 2.x relative-luminance formula (script: `raw/design-mobbin/contrast.py`; values to two decimals). Targets: text ≥ 4.5:1, control boundary and focus ring ≥ 3:1.

### 5.1 D1 "Briefing room" — dark-first, institutional, dense but calm

**Idea.** A quiet night-shift operations room: near-black blue-ink surfaces, hairline rules instead of cards, mono uppercase labels, UTC everywhere, one **brass** accent used only for the primary action, focus and the "watching" mark. Status hues are clear and saturated; everything else is grey. Seriousness comes from restraint and order, not from symbols. References: [Supabase: Project home (R10)](https://mobbin.com/screens/782baf2b-1d87-4a1c-a461-a87acc585ba9) · [Mintlify: MCP admin (R28)](https://mobbin.com/screens/7b23e95a-7215-4db8-8d84-58ac039ab68d) · [Railway: Audit log event detail sheet (R06)](https://mobbin.com/screens/c165ebe4-a30a-4c75-a52b-da6d20d8cd43) · [Better Stack: Dark ops console (R53)](https://mobbin.com/screens/5a17a91b-e40a-46bc-b93f-57e720abd6dc) · [Basedash: Dark empty state with a dot-matrix illustration, one line, one button (R57)](https://mobbin.com/screens/e8be089a-4841-4693-852b-427c96690749).

**Colour tokens (dark = default; light variant for users who prefer it).**

| Token | Dark | Light | Use |
|---|---|---|---|
| `--bg` | `#0B0E13` | `#F3F4F6` | page |
| `--surface` | `#12161D` | `#FFFFFF` | panels, tables, dialogs |
| `--raised` | `#1A2029` | `#FFFFFF` | hover row, popover |
| `--sidebar` | `#07090C` | `#0B0E13` (ink in both) | shell rail |
| `--sidebar-fg` / `--sidebar-muted` | `#E7EAEE` / `#A3ACB9` | `#C9CFD8` / `#8B95A3` | rail text |
| `--border` (hairline, decorative) | `#252D38` | `#D5DAE1` | rules, table lines |
| `--control` (2 px input boundary) | `#5B6676` | `#7A8494` | inputs, outline buttons |
| `--text` | `#E7EAEE` | `#12161D` | body |
| `--muted` | `#A3ACB9` | `#4E5866` | secondary text |
| `--accent` (brass) | `#D2B77E` | `#7A5C1E` | primary button, selection, focus |
| `--on-accent` | `#15120B` | `#FFFFFF` | text on accent |
| `--accent-soft` | `#231E13` | `#F4ECDC` | selected nav, info callout |
| `--success` / soft | `#5BC58F` / `#10241A` | `#1F7A4A` / `#E3F2E9` | Fresh, Applied |
| `--warning` / soft | `#F28C38` / `#2A1B0E` | `#A84A00` / `#FBEBDD` | Quiet, Stale, Expiring |
| `--danger` / soft | `#F26D6D` / `#2C1416` | `#B42323` / `#FBE4E4` | Failing, Reject, Revoke |
| `--info` | `#8FB3F0` | `#2457A6` | links in prose, neutral notices |
| `--mark-tile` | `#FFFFFF` (kept, ADR-0035) | `#FFFFFF` | provider marks |

**Contrast pairs (computed).** Dark: text/bg 16.02, text/surface 15.02, text/raised 13.57; muted/bg 8.43, muted/raised 7.14; accent/bg 9.95; on-accent/accent 9.63; success/bg 9.05, success/soft 7.62; warning/bg 7.90, warning/soft 6.80; danger/bg 6.61, danger/raised 5.60, danger/soft 5.89; info/bg 9.09; control/surface 3.11, control/bg 3.32; ring (accent)/bg 9.95; sidebar-fg/sidebar 16.52, muted/sidebar 8.69. Light: text/surface 18.13; muted/surface 7.21; accent/surface 6.22; on-accent/accent 6.22; success/surface 5.33, success/soft 4.60; warning/surface 5.76, warning/soft 4.95; danger/surface 6.55, danger/soft 5.40; info/surface 7.03; control/surface 3.78, control/bg 3.43; sidebar-fg/sidebar 12.33, sidebar-muted/sidebar 6.37, brass selection on the ink rail 9.95. Hairline `--border` is decorative (1.30 / 1.41) and never the only boundary of a control.

**Accent vs warning.** Brass (hue ≈ 40°, low chroma) and warning orange (≈ 28°, high chroma) are both warm. Mitigation: warning never appears without its icon and word; brass never carries status. Check both with deuteranopia/protanopia simulation in the mockup round (Q6).

**Shape and rhythm.** Radius 4 px controls · 6 px panels · 8 px dialogs · full for status dots only. Panels are separated by 1 px rules and 24 px space, not by shadows; dialogs get a 1 px border + `0 16px 48px rgb(0 0 0 / .5)`. Spacing 4 px base: 4 · 8 · 12 · 16 · 24 · 32 · 48. Rows 32 px (tables), controls 36 px, content max 1200 px, sidebar 232 px.

**Type (system only).** Sans `system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif`; mono `ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace`.

| Role | Size / line | Weight | Notes |
|---|---|---|---|
| Label (section, tile) | 11 / 16 mono | 500 | uppercase, +0.08em, `--muted` |
| Caption | 12 / 16 | 400 | timestamps, hints |
| Body | 14 / 20 | 400 | UI base |
| Body strong | 14 / 20 | 600 | row titles |
| H3 | 16 / 24 | 600 | panel titles |
| H2 | 20 / 28 | 600 | section |
| H1 | 24 / 32 | 600 | page title, −0.01em |
| Display | 32 / 40 | 600 | Home status sentence only |
| Data | 13 / 20 mono | 400 | IDs, table names, `GEN 41`, UTC clock; `tabular-nums` |

**Signature details.** Section labels as `— SOURCES · 12 ——————` (mono label + hairline rule); the top-bar `GEN 41` chip and UTC clock; a 2 px brass left rule on the selected nav item; dot-matrix empty-state glyphs; the wire on Home. No gradients, no glow, no glass.

**Motion.** 120 ms colour transitions; 160–220 ms content and sheets on `cubic-bezier(0.16,1,0.3,1)`; one-shot "pulse" (1.2 s) on data arrival along a wire edge; nothing loops except an active spinner. Reduced motion: opacity only, 100 ms.

**Risk.** Dark-first can feel cold to the founder persona and is harder in daylight screenshots; dense tables need the light variant to stay readable.

### 5.2 D2 "Paper file" — light-first, document-like, typographic

**Idea.** A case file on a desk: warm paper, ink text, **serif headings** from the system, ruled sections, wide margins on reading surfaces (Memory, Proposal, Connect), and an ink-blue accent. Seriousness comes from editorial typography and records (dates, revision numbers, filed decisions). References: [Cofounder: Your projects sheet with mono uppercase manifest labels and… (R13)](https://mobbin.com/screens/f48f81f0-d399-4b29-a733-b3b942b6c7e9) · [Cohere: API keys grouped by kind with mono uppercase headers (Production… (R30)](https://mobbin.com/screens/57fe2433-aebd-4d9d-bcbd-fe4063272b8d) · [GitBook: Rendered page with inline word diff + version history rail… (R40)](https://mobbin.com/screens/3ca28996-7b99-4add-af2f-c3ee8a8ceac4) · [Plane: Version history rail + "Compare versions" / "Restore this version"… (R41)](https://mobbin.com/screens/afc55a5a-4236-4f12-859d-9d38a55bd06d).

**Colour tokens (light = default; dark variant "night reading").**

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` (paper) | `#F5F1E8` | `#17150F` | page |
| `--surface` | `#FFFDF7` | `#1F1C15` | document column, tables |
| `--raised` | `#FFFFFF` | `#27231B` | popover, hover |
| `--sidebar` | `#ECE6D8` | `#121009` | shell rail |
| `--border` (rule) | `#DCD3C1` | `#39342A` | rules |
| `--control` | `#857C6B` | `#7D7564` | 2 px input boundary |
| `--text` (ink) | `#1C1B18` | `#EEE8DA` | body |
| `--muted` | `#5B564D` | `#B3AB99` | secondary |
| `--accent` (ink blue) | `#1E3A66` | `#A9C1EA` | primary, links, focus |
| `--on-accent` | `#FFFFFF` | `#0F1A2E` | text on accent |
| `--accent-soft` | `#E1E7F1` | `#1C2433` | selected nav, info |
| `--success` / soft | `#2F6B3E` / `#E6EFE3` | `#8CCB98` / `#1D2A1E` | Fresh, Applied stamp |
| `--warning` / soft | `#8A5300` / `#F5E8CF` | `#E9B062` / `#2E2414` | Stale, Expiring |
| `--danger` / soft | `#A3262A` / `#F5E0DC` | `#F08A80` / `#311C19` | Failing, Rejected stamp |
| `--mark-tile` | `#FFFFFF` + 1 px `--border` | `#FFFFFF` | provider marks (tile vs paper is only 1.13:1, so the 1 px rule is required) |

**Contrast pairs (computed).** Light: text/bg 15.28, text/surface 16.93; muted/bg 6.46, muted/surface 7.16; accent/surface 11.15; on-accent/accent 11.34; accent/soft 9.12; success/surface 6.27, success/soft 5.41; warning/surface 6.22, warning/soft 5.22; danger/surface 7.20, danger/soft 5.78; control/surface 4.05, control/bg 3.66; ring/bg 10.06; text/sidebar 13.84, muted/sidebar 5.85. Dark: text/bg 14.94, text/raised 12.80; muted/raised 6.85; accent/bg 10.00; on-accent/accent 9.53; success/soft 7.92; warning/soft 7.87; danger/raised 6.44, danger/soft 6.60; control/surface 3.72, control/bg 4.00; text/sidebar 15.57, muted/sidebar 8.34.

**Shape and rhythm.** Radius 2 px everywhere (paper corners), 0 on tables. Sections are separated by full-width 1 px rules and generous space (32 / 48 px), no card boxes; dialogs are "sheets" with a 1 px rule and `0 12px 32px rgb(40 30 10 / .16)`. Spacing 4 px base: 4 · 8 · 12 · 16 · 24 · 32 · 48 · 64. Rows 36 px; reading column max 720 px; content max 1120 px.

**Type (system only).** Headings serif `ui-serif, "New York", "Iowan Old Style", Georgia, Cambria, "Times New Roman", serif`; UI sans as in D1; mono as in D1.

| Role | Size / line | Family / weight | Notes |
|---|---|---|---|
| Label | 11 / 16 | sans 600 | uppercase, +0.12em ("FILED", "REVISION", "SOURCE") |
| Caption | 12 / 18 | sans 400 | |
| UI body | 14 / 20 | sans 400 | tables, forms |
| Reading body | 16 / 26 | sans 400 | Memory, Proposal rationale, Connect page |
| H3 | 18 / 26 | serif 600 | |
| H2 | 24 / 32 | serif 600 | |
| H1 | 32 / 40 | serif 600 | page title, −0.01em |
| Record numerals | 13 / 20 | mono 400 | revision `r3`, `GEN 41`, dates `2026-12-21 14:02 UTC` |

**Signature details.** A "file header" line on every page (`PROJECT · PUZZLE PALS · OPENED 2025-10-01 · GEN 41`, [Cofounder: Your projects sheet with mono uppercase manifest labels and… (R13)](https://mobbin.com/screens/f48f81f0-d399-4b29-a733-b3b942b6c7e9)); margin change bars in Memory history; decisions recorded as an outlined **stamp** in the outcome colour ("APPLIED 2026-12-21 14:05 UTC") — a document convention, not an agency one; footnote-style provenance under results ("¹ GEN 41 · RevenueCat, App Store Connect"). No illustrations.

**Motion.** Even calmer than D1: 120 ms fades; sheets 200 ms; no travel animations on the wire (state change = colour fade). Reduced motion: none.

**Risk.** Serif headings render differently per OS (New York on macOS, Georgia on Windows, DejaVu/Liberation Serif on most Linux desktops), so screenshots vary; light-first looks less "night ops" in the README's dark mode.

### 5.3 What both directions share

- Provider marks keep the ADR-0035 rules (white tile, no recolouring); in lists they drop to 20 px and at most 4 + "+n" to stop the "logo confetti" (`06-demo-projects-dark.png`).
- The demo banner replaces per-row "Demo data" pills.
- `tabular-nums` and UTC timestamps (local time on hover) everywhere.
- Brand guardrails (C-07, O-05): no seals, crests, shields-with-stars, eagles, globes-with-meridians, "classified / top secret / eyes only" wording, redaction-bar decoration, or any agency name, in the panel, README captures or the site. "Intelligence" is expressed as watching, recording and briefing.

### 5.4 Recommendation for the mockup round

Mock Home, Project overview, Proposal and Memory history in both directions (4 screens × 2 directions × 2 themes = 16 frames) on the demo data. My lean is **D1 for the shell and the dashboards, with D2's reading typography (serif H1–H3, 16/26 body, 720 px column) inside Memory, Proposal and the human pages**, but the round should judge the pure directions first so the owner sees a real choice.

---

## 6. Open questions for the CEO (each with my recommendation)

1. **Home at `/`, projects at `/projects`?** Recommendation: yes; keep a redirect for one release and add a "Projects" nav item.
2. **Default theme.** Recommendation: follow the OS setting, but design, review and capture dark first if D1 wins (light first if D2 wins); README uses `<picture>` with both captures.
3. **Activity route parity (R-MCP).** A composed `GET /api/activity` needs a parity row. Recommendation: add a read tool `activity_list` (project, token, kind, since) backed by the same service, so an agent can recall what other agents did; it complements the runlog and costs one task.
4. **Shrink `/setup` to the three human steps** and hand the rest to the agent. Recommendation: yes, but only after P16.14 (setup token, blocked by M33) and P16.15 (`setup_admin_link`); until then keep "Do it here" for every agent step.
5. **"Ask your agent" copy-only question chips** on Project overview. Recommendation: allowed (no chat, no answer, static text from `core-questions.md`); confirm it is not read as a step toward "chat" (D-07).
6. **Brass accent in D1** next to orange warning. Recommendation: keep brass (it is the identity) and require icon + word for every status; reject the direction if the colour-blind simulation in the mockup round confuses them.
7. **Serif headings in D2 via system fonts** vary on Linux. Recommendation: accept the variance (U-05 and ADR-0035 chose system fonts); do not bundle a font in this round.
8. **Provider marks in dark mode** stay on white tiles (ADR-0035 amendment). Recommendation: keep the tile for legal reasons, shrink to 20 px in lists and cap at 4 + "+n"; full size only in the catalog and connection header. M08 (permission per mark) still blocks going public.
9. **Approval on the phone.** Recommendation: make `/actions/$proposalId`, `/connect` and `/confirm` work at 390 px as a requirement (the links arrive in chat clients, often on a phone).
10. **Reject reasons as structured codes** returned to the agent through `actions_get`. Recommendation: yes (5 codes + text), audit-logged; needs a small backend field.
11. **Command palette (`cmdk`)** was deferred in ADR-0035. Recommendation: include it now; it doubles as the "needs you" jump list.
12. **Nav naming.** Recommendation: plain labels (Home, Projects, Sources, Data, Memory, Agents, Approvals, Activity, Settings); no themed words like "Dossier" or "Briefing" in the UI; the tone lives in typography and microcopy.
13. **Captures for this spec.** Approvals, Agents page, Connection detail and Settings were not in the 2026-12-21 capture sets (the RevenueCat step breaks the pipeline, C-05). Recommendation: fix C-05 before the mockup round so every redesigned screen has a "before" image.

---

## 7. Reference index (60 kept)

Images: `raw/design-mobbin/refs/<id>-<app>.jpg` (downscaled, outside git; Mobbin image links expire after 30 days, the Mobbin screen links do not). Moodboard: `raw/design-mobbin/moodboard.html`.


### Home / activity

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R04 | [PlanetScale · Audit log: plain sentence + event code chip + actor + time](https://mobbin.com/screens/350460dd-4eba-4197-9f8e-f18d0e96cfef) | Each row reads as a sentence ("Approved deploy request #6") with the machine event name as a small mono chip under it. | Activity rows = human sentence first, mono tool/event name second (e.g. "Ran a query on core.ad_spend_daily" · `sql_query`); add-filter popover (actor, kind). |
| R05 | [Vercel · Team activity feed grouped by actor with bursts collapsed](https://mobbin.com/screens/a111dca7-48a2-4456-bba7-acec68ff70f0) | Groups a burst of events from one actor under one header with relative times; month dividers. | Group agent calls by conversation/token burst ("Claude Code on MacBook · 14 calls") with an expandable list; day dividers; relative time on the right. |
| R06 | [Railway · Audit log event detail sheet: When / Who / What / Where](https://mobbin.com/screens/c165ebe4-a30a-4c75-a52b-da6d20d8cd43) | Dark-first detail sheet that answers four questions with UTC + local + ISO time. | Activity row opens a side sheet: When (UTC + local), Who (token, client), What (tool + args, untrusted text labelled), Where (project, tables touched, generation). |
| R07 | [Sentry · Integration request log with status chips and "Errors only"](https://mobbin.com/screens/de9d35ab-8456-4255-8fa7-49000ea9b7a2) | Minimal log table: time, status code chip, event, target; one toggle for errors only. | An "Errors only" toggle on activity and on the per-connection sync log; status as small chip (ok / timeout / 401). |
| R08 | [Stripe (Workbench) · Developer overview: keys, requests, recent errors with "running smoothly" empty state](https://mobbin.com/screens/a5d970b4-6274-47f5-b89e-99bcb7cd7c5d) | Three quiet columns of operational facts; the error column's empty state is a reassurance ("Your integration is running smoothly"), not a blank box; a read-only shell docked at the bottom. | Nothing needs you as a positive, checked state in the attention column; a docked read-only SQL line at the bottom of Data (the same sandbox as the agent). |
| R09 | [Neon · Project dashboard: monitoring + settings key/value column + "All OK" header pill](https://mobbin.com/screens/aa9dd755-c391-46a3-a8bc-72a6db831fde) | A global health pill in the top bar ("All OK") and a right column of facts (region, retention, version) with one Manage link. | Global status pill in the top bar of the console (All sources fresh · 1 needs you); a right-hand "Facts" key/value column on Project overview (currency, time zone, retention, generation). |
| R10 | [Supabase · Project home: STATUS / GITHUB / LAST MIGRATION / LAST BACKUP tiles with mono labels](https://mobbin.com/screens/782baf2b-1d87-4a1c-a461-a87acc585ba9) | Dark, institutional: each tile is an icon square + uppercase mono label + one state word ("Healthy", "No repository connected"). Status, not metrics. | A "dossier header" of four state tiles on Project overview: Sources (7 fresh), Code (linked / none), Memory (last note 2 h ago), Approvals. Words, not KPI numbers (U-01). |
| R11 | [Vercel · Project overview with "Production checklist 4/6" card and rollback banner](https://mobbin.com/screens/d8e63884-5d43-4337-bf31-5667bc4ba5db) | A checklist card lives inside the overview (not a separate onboarding page) and shrinks as items get done; strike-through for done items. | Project overview carries a "Ready for your agent 4/6" card (app added, source connected, first sync, repo linked, agent connected, first question) until complete, then disappears. |
| R12 | [Braintrust · Project overview with suggested question chips for the built-in assistant](https://mobbin.com/screens/444cc680-3525-4126-b887-7ec14236c50d) | Suggested prompt chips placed next to the data they are about. | Ask your agent chips that COPY a ready question ("Why did revenue drop last week in Habit Harbor?") for the user's own agent; MIA itself never answers (no chat, U-01). |
| R14 | [Amplitude · Connections Overview: sources → hub → destinations diagram with live dots](https://mobbin.com/screens/2a682fa7-cf42-41ab-9fca-c7e1bd96150a) | The only reference that draws the data path itself: sources on the left, the product as a hub, destinations on the right, with a live dot per source. | The Home "wire": provider tiles (left) → MIA (centre, generation number) → MCP → connected agents (right), each edge coloured by freshness. Mirrors the README hero, so the panel and the README tell one story. |

### Onboarding and hand-off

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R22 | [HoneyBook · Step-by-step list with time estimates + "Set up your account 0/7" in the sidebar](https://mobbin.com/screens/92570251-40d6-464c-9433-ad24a60f68fe) | Each step names its cost ("2 mins") and the sidebar keeps a tiny progress card everywhere. | Time per step ("~2 min") on the hand-off checklist; a sidebar progress card "Ready for your agent 3/6" until done. |
| R23 | [Pipedrive · Setup guide: "Most teams start here" group, strike-through done, "Setup complete! Remove this page"](https://mobbin.com/screens/c1795eb0-a714-4c8c-8108-b3f18c8faee1) | Groups steps by importance, celebrates completion once, and lets the user retire the guide. | Two groups: "Your agent can do these" (project, apps, sources over MCP) and "Only you can do these" (password, key backup, first token, approvals); a completion state that removes the checklist. |
| R24 | [Slite · Get-started card with done ticks and one live action; sidebar "Set up: 71% completed"](https://mobbin.com/screens/2cf47d17-840a-4914-aeb1-1a931dd49227) | Only the next unchecked step shows its button; done steps collapse to one line. | Only the next step is expanded with its primary action; the rest are one-liners. |
| R56 | [WorkOS · Let's get started: product cards + Quick start 1-2-3 with env var copy fields](https://mobbin.com/screens/c749cd26-3c7c-4c16-a9c8-10a81fc60747) | Numbered quick start in one horizontal strip with the values to copy inline. | The setup "Connect your agent" step: a three-step strip (1 Copy MCP URL · 2 Copy token · 3 Paste the prompt) with inline copy fields. |

### Projects

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R62 | [Linear · Projects list with Health column and a right-side health breakdown (On track / Update missing / No update expected)](https://mobbin.com/screens/fb06f720-0dcd-423f-bba9-83b54701bc4c) | A list, not cards, with a health word per row and a summary panel that counts rows by health: status as language, not KPIs. | Projects as a table: project · apps · sources (marks) · data health word · memory (last note) · pending approvals; right summary "3 fresh · 1 stale". |

### Sources catalog and connect dialog

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R01 | [Amplitude · Data catalog: Sources/Destinations tabs, category rail, Popular row](https://mobbin.com/screens/c25fb359-5a1e-46c0-8620-bb046b00bd90) | A data platform's own source catalog: category rail on the left, "Popular" first, tiles show platform/language tags. | Left category rail with counts instead of chip rows; a "Most studios start here" row on top; subtitle line per tile for what the connector brings (not marketing copy). |
| R02 | [LangChain (Fleet) · Integrations grouped by vendor with inline status pills](https://mobbin.com/screens/c3ee2df7-4268-4daa-a45d-194770781ec6) | Agent product: status lives in the catalog tile itself ("Connected", "Missing scopes") next to Connect buttons. | Put the health word on the tile (Connected · Stale 2 d · Needs re-auth) so the catalog doubles as a status board; group by vendor family (Google, Apple, ad networks). |
| R03 | [Perplexity · Connectors: Discover / All / Connected / Available filter, custom connector](https://mobbin.com/screens/d55ae036-f712-40c1-b4c5-9650aa9dd6e4) | Agent connectors page with a state filter (Connected vs Available) and a check mark for installed ones. | State segmented filter (All · Connected · Needs attention · Available) above category filtering. |
| R18 | [Tines · Connector dialog: numbered step cards, Guide toggle, "Untested" chip, Secure badge](https://mobbin.com/screens/21391d60-5c38-473f-974e-455f13e625c2) | Each step is its own card (get key → paste → choose scope); a Guide on/off switch lets experts hide the instructions; the footer shows "Untested" until the test passes. | Connect dialog with a Guide switch (remembered per user), step cards, and a footer state chip Untested → Testing → Verified. |
| R19 | [Base44 · Credential modal: path hint under each label + "nothing will be modified" reassurance](https://mobbin.com/screens/de41b560-d9e4-4633-890a-c21d25c84f29) | Tells you where to find the value right under the field label ("Dev Dashboard → Apps → your app → Settings") and states the read-only promise above the Connect button. | A breadcrumb hint under each credential field (App Store Connect → Users and Access → Integrations); a fixed read-only line: "MIA only reads. Nothing in your account changes without your approval." |
| R20 | [Gumloop · Setup guide with a Copy / Open button on each numbered step](https://mobbin.com/screens/10c24383-85bd-4e45-a71e-67b1995570b9) | Puts the action on the step it belongs to (Copy manifest, Open console) instead of in the prose. | Every guide step that needs the vendor console carries an "Open App Store Connect ↗" button; steps that need a value carry Copy. |
| R21 | [Linktree · Connect dialog: what will be shared + "You're in safe hands" callout](https://mobbin.com/screens/c68251e9-7657-4de7-bda0-7dee06e601c6) | Lists exactly what the connection reads before the user commits. | What MIA will read list per provider (streams, from `connector.yaml`), and "What MIA never does" (writes, unless an approved proposal). |

### Connection detail

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R15 | [Tines · Connection details: "200 Connection test passed" + the exact request/response log](https://mobbin.com/screens/d093368c-c643-41ab-b309-5ec2968a0896) | Shows exactly which call the test made (method, URL, status, duration, headers): trust through transparency. | Connection test result shows the host called, HTTP status and duration, and the egress allowlist entry it matched (U-05 made visible). Secrets redacted (U-08). |
| R16 | [Customer.io · Integrations table: Status (Error / No recent data) + Last activity + data-in flow icons](https://mobbin.com/screens/e95bd92b-7d41-4dff-aa5d-3eef55514906) | Distinguishes "Error" from "No recent data" (silence): the exact distinction MIA needs between auth failure and staleness. | Two separate health words: "Failing" (it errored) vs "Quiet" (no new rows since X); "Last activity" column with relative time. |
| R17 | [Databricks · Pipeline run: run picker + graph + Info/Warning/Error event log + update details rail](https://mobbin.com/screens/2a53f9eb-b8e1-4958-afb7-f441acbdf414) | Separates "this run" (selector, Completed) from the event log below with level filters and a details rail. | Connection detail: run picker ("Pull of 12:04 · Completed") + per-stream status + event log with level chips; a right rail with run facts (duration, rows, generation published). |

### Data

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R47 | [Snowflake · Database Explorer: DB / SCHEMA / TABLE breadcrumb, meta strip, tabs Details · Columns · Preview · Copy history · Lineage](https://mobbin.com/screens/66931473-96dc-4af4-888d-28e573455b58) | Every table has a header strip of facts (kind, owner, updated 4 days ago, rows, size) and the same tab set; preview says "40 rows · updated just now". | Table page header strip: layer · grain · sources (marks) · last pull · rows · generation; tabs Preview · Columns · Freshness · Lineage, one table at a time, paginated tree (fixes the 46,781 px page). |
| R48 | [Hex · Data browser: schema tree + "Included for Magic" + per-schema status and AI-usage column](https://mobbin.com/screens/645fe50a-c4e4-4f1c-b172-33f22a7327be) | Shows, per schema, whether the AI may use it: a direct analogue of MIA's per-column `mcp_exposure`. | An "Agent sees" badge per table and per column (exposed · hashed · hidden), so the human checks exposure (S-10) in the same place they browse. |
| R49 | [Cofounder · Database table list: name + schema + row count, "33 tables across 4 schemas", "Select a table" empty pane](https://mobbin.com/screens/e3b93879-3051-43f6-9016-2b68d4041a20) | Dense mono list with the schema under the name and the count right-aligned; calm instructive empty pane. | Table list rows: `ad_spend_daily` with `core` under it and a freshness dot + row count right; summary line "41 tables across 4 layers"; empty pane teaches what a layer is. |
| R50 | [Neon · Tables: branch + schema selectors, table list with counts, grid with type under the column name, "340ms · 1–6 of 6"](https://mobbin.com/screens/47110541-5ac2-4ef9-9b42-35befaceec88) | Type under each column header and a timing+range footer keep the grid honest. | Grid headers show type and unit (`DECIMAL(38,9) · USD`); footer "50 of 12,480 rows · 312 ms · GEN 41". |

### Agents and access

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R25 | [Supabase · Connect to your project sheet: "Give your agent everything it needs · Copy prompt" + numbered CLI steps](https://mobbin.com/screens/2c39a77f-3e18-453a-ac4e-42b993ea2552) | The strongest agent-first hand-off on Mobbin: one "Copy prompt" that hands the whole setup to the agent, then 1-2-3 commands (add server, authenticate with /mcp, optional skills). | Hand it to your agent block on Home and on the first-run page: one Copy prompt that tells the agent to call setup_status and continue setup over MCP (O-01), followed by the 3 commands for the chosen client. |
| R26 | [Dovetail · MCP client grid: Claude, ChatGPT, Copilot, Cursor, VS Code, Windsurf… one card each](https://mobbin.com/screens/f5359ff2-e291-4fda-be91-94a6f655c9df) | Picks the client first, by logo, before any form. | A client grid on Agents (Claude Code, Claude Desktop, claude.ai, ChatGPT, Cursor, Codex, VS Code, Other); each card opens a tailored sheet. Logos bundled, M08 applies. |
| R27 | [Bonsai · MCP tab: three client cards + "Connected apps … Revoke any app you don't recognize"](https://mobbin.com/screens/82d80d5d-de4d-477e-9889-be8c929a0dc8) | The security line under the connected list tells the human what to do with something unknown. | Under the token/grant list: "Revoke any agent you don't recognise." with last-call time per row: the human's control duty in one sentence. |
| R28 | [Mintlify · MCP admin: description-left / control-right rows, "secrets shown only once", "Complete your setup" pill](https://mobbin.com/screens/7b23e95a-7215-4db8-8d84-58ac039ab68d) | Dark, calm two-column settings rows; each row explains the consequence on the left, the control on the right; a persistent setup pill in the top bar. | Settings and Agents use the explain-left/control-right row; a top-bar "Complete setup 4/6" pill until the checklist is done. |
| R29 | [Resend · API keys table: Name · Token prefix chip · Permission · Last used · Created + permission filter](https://mobbin.com/screens/babeaba9-a955-4e22-b1d3-c386d5ab37f6) | The minimum honest token table: prefix only, permission in words, "Last used" as the column that matters. | Agent tokens table with the prefix chip (`mia_…a1b2`), permission in words (Read · Sync · Propose · Memory · Setup), Last call (relative, links to Activity filtered by that token). |
| R30 | [Cohere · API keys grouped by kind with mono uppercase headers (Production keys / Trial keys)](https://mobbin.com/screens/57fe2433-aebd-4d9d-bcbd-fe4063272b8d) | Grouping by key kind with a one-line rule under each group; typographic, document-like headers. | Group access on Agents: "Agent tokens", "Remote agents (OAuth)", "Setup token (expires 60 min)"; one rule line under each. |
| R31 | [Airwallex · API keys: Type badge + Access column with org/account icon](https://mobbin.com/screens/a55f96a4-38f8-4863-8768-a134fd577deb) | Makes the reach of a key (whole org vs one account) a column you can scan. | A "Reach" column: All projects (globe icon) vs named projects (chips): U-09 isolation visible at a glance. |

### Approvals and proposal

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R32 | [Replit · Agent summary on the left, "Review changes" diff on the right, "Ready for review" card with Cancel / Apply](https://mobbin.com/screens/e92dd0ec-6660-4610-930a-38900c351734) | Separates what the agent SAYS (left, its own words) from what WILL CHANGE (right, the diff). | Proposal page in two panes: left "Agent's account" (rationale, untrusted, labelled), right "What changes" (field diff read from the platform). The decision lives under the diff, not under the rationale. |
| R33 | [ElevenLabs · Review changes modal: Published version vs Current changes + optional version description](https://mobbin.com/screens/ff16450b-9de9-4c60-8738-770be8df0a5c) | Labels each side by its source of truth ("Published version · Main") and asks for a note before publishing. | Diff columns labelled by source: "Live in Google Ads (read 12:03)" vs "Proposed by Claude Code"; a reason field that is optional on approve and required on reject. |
| R34 | [Semrush · Original vs New side by side with "Keep original version" / "Continue with new version"](https://mobbin.com/screens/ed82aafc-c4dc-442d-87fc-359f7347f940) | Buttons name the outcome, not the verb ("Keep original" vs "Continue with new"). | Decision buttons that state the result: "Keep 50.00 USD/day" (reject) and "Apply 70.00 USD/day" (approve). |
| R35 | [Devin · PR review: file tree + split diff + info rail (Checks 0/0, Reviewers, Auto-fix)](https://mobbin.com/screens/e48cb198-fd26-4a92-b17a-a988aa5cbef8) | A right rail of checks next to the diff (cited last round too; kept because the rail is the guardrail pattern). | Right rail "Guardrails 5/5 passed" + "Staleness: live value unchanged since proposal" + "Re-auth required": all checks before the button enables. |
| R37 | [Airwallex (iOS) · Reject request sheet: amount + "Awaiting approval" header, consequence line, comment, Reject](https://mobbin.com/screens/d2b7cfb5-a4d0-4721-8174-f162a101ee93) | Tells the approver what happens after rejecting ("Submitter will be able to resubmit"). | Reject sheet line: "Your agent sees this reason and can propose again." (the reason goes back through `actions_get`, audit-logged). |
| R38 | [Revolut Business (iOS) · Reject card request? with the subject and amount in the title, optional reason with 8/500 counter](https://mobbin.com/screens/ffa3d50b-dfd2-4f06-b091-90e455c2f339) | Dark, serious; the subject of the decision is restated in the question title. | Confirm title restates the change ("Reject +20.00 USD/day on US – Broad?"); reason field with a counter. |
| R39 | [Turo (iOS) · Report sheet: reason radio list + "Other" with required text](https://mobbin.com/screens/c4f2fbe4-4afe-48fd-8a23-60bb102af16a) | Structured reasons are faster than free text and give the agent machine-readable feedback. | Reject reasons as radio: "Too large a change", "Wrong campaign or account", "Data looks stale", "Not now", "Other (write why)". Stored as a code + text. |

### Memory

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R36 | [Mintlify · Split diff of a doc with "10 unmodified lines" collapsed and line numbers](https://mobbin.com/screens/75a194a1-ad5f-44e0-b8eb-6f78bd5598ee) | Long Markdown diffs stay readable because unchanged runs collapse. | Memory revision diff: collapse unchanged runs ("12 unchanged lines"), word-level highlights, line numbers; rendered/source toggle. |
| R40 | [GitBook · Rendered page with inline word diff + version history rail ("merged 7 changes…") + "Show only changed pages"](https://mobbin.com/screens/3ca28996-7b99-4add-af2f-c3ee8a8ceac4) | Diff shown in the rendered document (not raw text), with change bars in the margin; history entries are sentences with the actor; row menu "Revert to this revision". | Memory history: rendered-Markdown diff with margin change bars; rail entries as sentences ("Claude Code updated Ads · 2 lines"); a "Show only notes changed this week" toggle in the vault list. |
| R41 | [Plane · Version history rail + "Compare versions" / "Restore this version" + "Highlight changes"](https://mobbin.com/screens/afc55a5a-4236-4f12-859d-9d38a55bd06d) | Restore is a primary button only when an old version is selected; the page is view-only meanwhile. | A read-only mode while browsing an old revision, with "Restore as new revision" (MIA keeps history: restore writes r+1). |
| R42 | [Superhuman Docs · Version history grouped by day with actor avatars and collapsed "3 updates" bursts](https://mobbin.com/screens/19d4df67-659e-40ec-be27-16e113e97988) | Bursts of edits from one actor collapse; day headers. | Revision rail grouped by day; consecutive agent edits in one conversation collapse into "Claude Code · 3 revisions". |
| R44 | [Base44 · Agent Memory: Knowledge / Working context / Memory log tabs, day picker, "logs are history, not saved memories"](https://mobbin.com/screens/9128eb56-60e7-42e2-a406-fc289c4781a1) | The only agent-memory page found that separates durable knowledge from the conversation log and says where each memory came from. | Memory gets three views: Notes (hubs + topics), Brief (exactly what the agent receives at conversation start, ≤8.5 KB, read-only preview), Runlog (one line per conversation, by day). |
| R45 | [hilos · Workspace Memory: "The durable context agents read before they act" + brief + "Learned memory (0) Manage"](https://mobbin.com/screens/20238342-99a7-443d-a266-11487fe6f32d) | Names the brief as the thing agents read first and separates it from learned memory. | A "Brief" card at the top of Memory showing size against budget (3.1 / 8.5 KB) and "Agents read this first". |

### Settings

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R63 | [Obvious · Settings rows with "Data Retention: Never run · No purge has been run yet", toggle, period with "30–365 days" range hint](https://mobbin.com/screens/20c453fc-7c66-4931-b154-d6efdb1a2094) | A retention setting that also reports its last run as a state chip, and shows the allowed range next to the input. | Retention and backup rows carry their last-run state ("Last backup 03:00 · 412 MB" / "Never run") and the allowed range beside the input; destructive purges go through /confirm. |
| R64 | [Supabase · Database Backups: Scheduled / Point in time / Restore tabs + schedule sentence](https://mobbin.com/screens/f235ce4f-8194-4369-851e-093a4c8d1e2c) | States the schedule in a sentence before any list ("backed up daily around midnight"). | Backups page leads with the sentence of what happens automatically, then the list with Download; restore documented as a host command. |

### Human single-use pages

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R58 | [Zoho CRM · Standalone "Verify your identity" page: masked account + "Not you?", reason sentence, OTP alternative](https://mobbin.com/screens/fb781108-b5be-4801-80b3-35bbff77f474) | A single-purpose page outside the app shell that says why it is asking, who is signed in, and offers the other factor. | /confirm and /connect as single-purpose pages outside the shell: who is signed in, why the page exists (one sentence naming the requesting agent), password or 6-digit code. |
| R60 | [Slack (Cursor app install) · Allow Cursor to access Slack: who + workspace left; "Information it can view" / "Actions it can take" right](https://mobbin.com/screens/2c3edc0e-5acd-4330-b8bb-e3b13ef1dfaa) | Splits reading from acting in the permission list: the exact split MIA has between read scopes and propose/setup scopes. | MIA OAuth consent, token create and /connect: two lists, "What this agent can read" and "What it can ask you to approve"; project picker on the left. |

### Command palette

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R51 | [Graphite · Command menu: Page / Navigation groups with "G then I" sequence shortcuts](https://mobbin.com/screens/c51b44f5-056e-40b3-91b0-bfa98c755693) | Shows two-key sequences next to each destination, so the palette also teaches the shortcuts. | ⌘K with groups Go to (G H Home, G A Approvals, G D Data, G M Memory), Projects, Tables, Notes, Actions; shortcuts shown inline. |
| R52 | [incident.io · Command palette: Actions first (Declare an incident…), then Navigation](https://mobbin.com/screens/907900ee-1dca-4726-ae50-9e043eecfbe4) | The serious action of the product is the first item. | First group "Needs you": pending approvals and failing credentials by name; then actions (Connect a source, Create agent token, Turn writes off); then navigation. |

### Empty states

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R54 | [Grok (xAI console) · First-run dashboard: "Waiting for your first request…" live pill + copyable cURL + starting-point chips](https://mobbin.com/screens/8d063d6f-c0ef-4a38-931a-f6fd0c353397) | The empty Home IS the instructions, and it watches for the first call live. | Home before the first agent call: a live "Waiting for your agent's first call…" pill, the copy-prompt block for the chosen client; it flips to the activity feed when `setup_status` is called. |
| R55 | [Render · You haven't created any services yet as a grid of next-step cards with one-line descriptions](https://mobbin.com/screens/63958e19-2913-4d0e-85d9-39c9654e106b) | An empty list becomes a short menu of the real first actions, each explained in one line. | Empty Projects / Sources / Memory render 2–4 cards of real next steps ("Ask your agent to create a project", "Create it here", "Load demo data"). |
| R57 | [Basedash · Dark empty state with a dot-matrix illustration, one line, one button](https://mobbin.com/screens/e8be089a-4841-4693-852b-427c96690749) | A restrained, technical illustration (dot matrix) that fits a serious dark console without cartoons. | For D1, empty-state art drawn as a dot-matrix glyph of the screen's subject (a table, a key, a document) in SVG, monochrome, under 2 KB each. |

### Visual language

| ID | App · screen | Why it is relevant | What to borrow (pattern, not pixels) |
|---|---|---|---|
| R13 | [Cofounder · Your projects sheet with mono uppercase manifest labels and roadmap strip](https://mobbin.com/screens/f48f81f0-d399-4b29-a733-b3b942b6c7e9) | Typographic, document-like: small caps tracking labels, roman numerals, a "provisioning manifest" tone. Gravitas from type, not from decoration. | For D2 "Paper file": uppercase tracked labels as file headers (PROJECT · FILE 03 · OPENED 2026-12-21), a horizontal setup roadmap strip with locked/next/done steps. |
| R53 | [Better Stack · Dark ops console: palette over an incidents home with "Get started 4 out of 6 steps left"](https://mobbin.com/screens/5a17a91b-e40a-46bc-b93f-57e720abd6dc) | A dark, calm ops console where the checklist and the incident table share the Home. | Dark-first density for D1: list + checklist on one Home; "Close Esc" footer; palette scope label → MIA scope label (All projects / Puzzle Pals). |
