> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: the setup-path panel captures of 2026-12-21 (raw material; setup wizard, 15 states, light and dark) and the demo-path panel captures of 2026-12-21 (raw material; demo path, 15 states, light and dark), opened and read for this audit; panel code `panel/src/**` and the backend it calls (`backend/mia/panel_api/**`, `backend/mia/manage/**`, `backend/mia/memory/policy.py`, `backend/mia/demo/generator.py`); `docs/panel/panel.md`; `docs/mcp/tools.md`; last round's research `docs/research/panel-ux-2026-11/{ux-audit,verify-round2,persona-consolidated,polish-round3}.md`; diagnosis `diagnosis.md`; Mobbin web references (links inline). Crops and contact sheets: `raw/ux-audit/`.

# Panel UX audit: why it still feels weak (owner item O-04; CEO findings C-04, C-06)

Method. I opened every capture in light mode and spot-checked dark mode (`07-demo-project-overview-dark.png`). The 46,781 px Data page was cropped into readable slices (`raw/ux-audit/data-top.png`, `data-bottom.png`, `data-overview-sheet.png`). Screens with no capture were audited from code and are marked **code only**. I did not run the panel. Step counts are counted from the captures and the code, not timed with users. Severity: **blocker** = a core human job cannot be finished, or the panel says something false. **major** = a core job is slow, hidden or error-prone. **minor** = friction or polish.

Frame used throughout: MIA is agent-first. The agent sets things up and does the analysis over MCP. The panel is the human's console for six jobs: approve changes, type secrets, see that data flows and is fresh, see what the agent did, see what it remembered, and control access. Business metrics stay out (U-01). Operational facts are allowed: freshness, row counts, call counts, storage (`docs/panel/panel.md:7`).

---

## 1. Executive summary: the five reasons it still feels weak

The November round (P13) fixed what it set out to fix. The app shell, the wizard's Back and Finish later, the source catalog, the connection page, the approvals vocabulary and the provider marks are all in place and work in the captures. But every one of its top findings was about **configuring** MIA (`docs/research/panel-ux-2026-11/ux-audit.md:16-20`). The result is a tidy settings app. The owner's complaint is about something else: the panel never shows the product working.

1. **Nothing the agent did reaches the screens a human looks at.** Home (`06-demo-projects-light.png`) is three cards of logos and "Demo data · 7 sources connected". The project Overview (`07-demo-project-overview-light.png`) is a list of two bundle IDs and seven source names. No screen in the main path shows a question the agent answered, a table it read, a note it wrote or when it last called. That data exists: the MCP call log (`GET /api/mcp/calls`, `backend/mia/panel_api/agents.py:150-157`), memory revisions, sync state. It sits behind the third tab of Agents, as a raw table (`panel/src/mcp/mcp-page.tsx:160-215`), or a tab deep in each project.
2. **The panel still assumes the human does the setup.** The wizard has 9 steps and the agent comes in at step 8 (`panel/src/setup/steps.ts:33-36`, `08-setup-demo-or-your-apps-light.png`). The token form starts with **Read data** only (`panel/src/mcp/token-flow.tsx:86`), so the agent the owner just connected cannot create a project or connect a source over MCP, which is the setup flow O-01 asks for. "On this server" is the default place (`panel/src/mcp/connect-tab.tsx:338`) even when Claude Desktop is the chosen client, so the step opens with an orange warning (`03-demo-connect-your-agent-light.png`).
3. **"Is my data fresh and complete?" has no answer at a glance.** No date appears on Home, Overview, the project Sources tab or the cards. The only per-feed freshness table sits at the very bottom of a 46,781 px Data page, under every catalog table (`raw/ux-audit/data-overview-sheet.png`). In it the three RevenueCat connections show as identical `revenuecat/...` rows with no connection name (`raw/ux-audit/data-bottom.png`). The demo's data ends on 2026-09-30, yet the first question the panel suggests asks for "the last 30 days" (`05-demo-done-light.png`; `backend/mia/demo/generator.py:83`; `panel/src/setup/steps.ts:46`).
4. **Memory, the #1 value (O-02), is a buried tab with a dead end.** It is tab 6 of 7 in each project (`panel/src/shell/nav.ts:56-64`). The default policy holds some agent writes for the owner: deletes, decisions, conventions, and edits to confirmed notes (`backend/mia/memory/policy.py:29-66`). The settings copy says they "wait in the Memory tab until you decide" (`panel/src/projects/memory/memory-settings.tsx:161-164`), but no panel control decides them; P19.04 is open behind M40. Every demo note says "Unconfirmed", but no Confirm button exists (`10-demo-project-memory-note-light.png`). No view answers "what did my agent learn this week?".
5. **Machine output is shown where human words should be, and every page has the same flat weight.** Recent calls are tool names plus JSON arguments. Catalog entries print restatement prose ("restated AppsFlyer 40 days, Meta 28 days, Google 3 days plus a 90-day reconciliation…", `raw/ux-audit/data-top.png`). Project Sources shows 18-19-digit campaign IDs (`08-demo-project-sources-light.png`). Pages open with lists, not status. One state gets three names: "Demo data" (cards), "Sample data, never syncs" (`panel/src/connections/state.ts:246`, `14-demo-connections-light.png`) and "Last sync Oct 1" (Data catalog). With nothing at the top that says "all is well, here is what happened", the panel reads as generic admin UI. That makes the owner's separate brand complaint (O-05) feel worse than it is.

---

## 2. Findings

IDs are new for this round (`X-nn`). "Cap" = a capture in the panel captures of 2026-12-21 (raw material); light file named, dark twin checked where noted.

### 2.1 Home and Projects (`/`, cap `06-demo-projects-light.png`; `panel/src/routes/home.tsx`, `panel/src/projects/projects-list.tsx`)

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-01 | `routes/home.tsx:14-31`, cap 06 | **Home is the Projects list.** It shows a project's identity and setup (apps, provider logos, "N sources connected") and nothing about operation: no last sync, no agent activity, no memory changes. Below the cards, 60% of a 1440×900 screen is empty. A returning owner learns nothing new. | major | A **Console Home** (§4): Needs you · Agent activity · Freshness · Memory changes. Projects moves to `/projects`. |
| X-02 | cap 06 vs `14-demo-connections-light.png` | One unassigned item gets two different calls to action: "Assign" on Home (row link, right) and "Review" on Connections (inline underlined). The panel.md rule says the words match (`docs/panel/panel.md:24`, P13.32). The sentence matches; the verb does not. | minor | One verb for one action ("Assign"), in one place: the Needs-you list. |
| X-03 | cap 06 | Project cards show provider logos with "+1" overflow but no state per logo unless hovered (P13.28 tooltips). The status line "Demo data · 7 sources connected" says nothing about time. | minor | Under the logo row, one line: "Data through Sep 30 · last sync 2 h ago", or the worst state ("RevenueCat failing since 09:12"). |

### 2.2 Project Overview and tabs (`/projects/$id/*`, caps `07`, `08`; `panel/src/projects/project-page.tsx:124-237`)

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-04 | `project-page.tsx:124-237`, cap 07 (and 07 dark) | **The Overview is two configuration lists.** It has Apps (bundle IDs) and Sources (names + "Demo data"). There is no freshness (the `/api/connections` summary already carries `last_sync_at`, `covered_through` and `next_run_at`, `docs/panel/panel.md:175`), no repositories, no memory brief, no recent agent activity and no pending memory writes. "All good: nothing needs your attention." is the only sentence of status. | major | Overview = status header ("Data through …, next sync …, agent last called …"), a freshness row per source, the memory brief (first lines of `overview` and the last runlog lines), the latest 5 agent calls for this project, pending items. Apps and Sources stay as compact links. |
| X-05 | `shell/nav.ts:56-64`, cap 07 | **Seven tabs, ordered by build history, not by value.** Overview · Sources · Apps · Repositories · SKAN · Memory · Settings. Memory, the headline feature, is 6th. SKAN (conversion-value schemas, a niche iOS ads setting) gets a top-level tab. | major | Overview · Memory · Sources · Apps & code (Apps, Repositories, SKAN as sections) · Settings. |
| X-06 | cap 08, `projects/connected-sources.tsx` | Sources rows put raw account and campaign IDs first ("Campaigns in 1760703389580489646 · Campaign 4574489052860493625 · Campaign 9007774443806971333"). The row shows no sync time or health. "Shared" and "Demo data" pills repeat on every row. | major | Row = mark · name · state (words + icon) · "last sync 2 h ago · data through Dec 20". Assigned parts collapse to "3 campaigns" with the IDs in a disclosure. |
| X-07 | cap 08 | "Add more sources" (11 tiles) sits on the same page right under the connected list, at equal visual weight. In an agent-first install this is the agent's job. | minor | Collapse it into one "Add a source" button that opens the catalog dialog. Add an "Ask your agent to connect it" hint with the `connection_credential_link` flow. |

### 2.3 Memory (`/projects/$id/memory`, caps `09`-`13`; `panel/src/projects/memory/*`)

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-08 | `backend/mia/memory/policy.py:29-66`, `panel_api/memory.py:402,453` (`pending_review`), `memory-settings.tsx:161-164`, `memory-tab.tsx:58` | **Held agent writes have no place to be decided.** With the default policy (`confirmed_only`), an agent's delete, a write to a `decisions` or `conventions` note and any edit to a note the owner confirmed are stored as proposals. The panel shows only a "Pending review" badge. No route or control approves or rejects a held write (no approve/reject in `panel/src/projects/memory/`; P19.04 open, blocked on M40). The copy promises "waits in the Memory tab until you decide". This is a live dead end, not just a missing feature. (Diagnosis §2 lists the queue as open; this adds that the hold path already runs by default.) | blocker | A **review queue** inside a unified Approvals inbox (§3): each held write as a diff card with Accept / Reject / Edit then accept, plus a count badge. Until it ships, stop promising it in the copy. |
| X-09 | cap 10, `memory-tab.tsx:54,412-460` | Every demo note carries an "Unconfirmed" badge, but the note's actions are Edit · History · Archive. Confirming means opening Edit and ticking "Verified today" at the bottom of a long form (cap 12, bottom). The badge leads nowhere. | major | A **Confirm** button next to the badge (one click, writes a revision). Keep "Verified today" in the editor. |
| X-10 | caps 09, 10 | The memory screen answers "what notes exist", not "what changed". Each note shows "Updated 2026-12-20 · by MIA demo". There is no list of recent revisions across notes, no "since your last visit", no runlog view as a timeline. | major | A **Changes** view per project and on Home: "Claude Desktop updated *Ads* · +1 line · 14:02 · View diff". It is built from the existing per-note revisions (`GET …/memory/notes/{slug}/revisions`) plus one new list route. |
| X-11 | cap 13 | History shows the diff as two raw Markdown columns with one green line. Readable for one line; for a real rewrite the reader has to compare `##` headings by eye. Revision rows say "by you" / "by MIA demo" but not which agent client. | minor | Inline (unified) rendered diff by default, side-by-side as an option. Author = client name ("Claude Desktop") from `client_name`. |
| X-12 | cap 12 | The conflict editor (good: it keeps the text and offers Keep mine / Take theirs) shows "Yours", "Current" and "Changes from current to yours" all at once: three blocks of the same text, about 1,000 px before the editor. | minor | Show only the changed lines with context. Put "Yours/Current" side by side in a disclosure. |
| X-13 | cap 09 | The byte budget ("1,155 of 80,000 bytes · 4 of 30 notes") is the first thing on the tab, ahead of any content. It is an operational limit, useful only near the cap. | minor | Move it to the tab footer; show a warning only above 80%. |

### 2.4 Data (`/data`, cap `15-demo-data-light.png`, 46,781 px; `panel/src/data/data-page.tsx`)

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-14 | `data-page.tsx:131-221,575-586`, cap 15, `raw/ux-audit/data-overview-sheet.png` | **The whole catalog renders unpaginated before anything else.** Every table of five layers (`core, link, hist, meta, raw`, `:32`) is listed with two lines of description and a sync line. About 320 entries are in the capture (estimated by counting row dividers, not exact). The table detail is not sticky: picking a table near the bottom renders its detail at the top of the page, 40,000 px away. Freshness and the SQL console follow only after the full list (`:585-586`). | blocker | Split Data into URL tabs: **Freshness** (default) · **Tables** (search + layer chips, `core` by default, virtualised or paged list, sticky detail pane) · **SQL**. |
| X-15 | `data-page.tsx:363-366`, `raw/ux-audit/data-bottom.png` | The freshness table names rows `source/stream` only, although each row carries `connection_id`. Three RevenueCat connections give three identical blocks of 9 rows. A human cannot tell which app is stale. | major | Group rows by connection (mark + display name), with feeds nested; show the project. |
| X-16 | `raw/ux-audit/data-top.png`, `data-page.tsx:211-214` | Catalog sync lines print the restatement window as free prose ("restated AppsFlyer 40 days, Meta 28 days, Google 3 days plus a 90-day reconciliation every 30 days; the newest pull of an account day replaces it in full…"). "Last sync never" shows for tables of sources that are not connected. | major | One short line ("Last sync Oct 1 · restated 28 days"); prose in the detail pane; hide or dim tables with no source ("No source connected"). |
| X-17 | cap 15 top, `data-page.tsx:97-129` vs the sidebar switcher | Two project scopes: the sidebar says "Project: All projects" and the page has its own native `<select>` "All projects (and data without a project)". | minor | The sidebar switcher drives the scope everywhere; drop the page select. |
| X-18 | `raw/ux-audit/data-bottom.png`, `backend/mia/demo/generator.py:83`, `setup/steps.ts:46` | **The demo's data ends 2026-09-30 ("Covered through"), captured on 2026-12-21.** The Done step suggests "…per campaign for the last 30 days", which can only return empty results on demo data loaded today (inferred from code and capture; not run against an agent). The panel never tells the human the demo's date range. | blocker (first run) | Say the range where demo data is shown ("Demo data: Oct 2025 – Sep 2026"). Suggest questions that name that range. Better: generate the demo up to yesterday (C-03). |

### 2.5 Connections (`/connections`, cap `14`; detail `/connections/$id` **code only**; `/connections/unassigned` **code only**)

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-19 | cap 14, `connections/state.ts:246` | The Status and Sync columns say the same thing twice ("Demo data" + "Sample data, never syncs"), on ten rows. In a real install the columns differ, but the demo is the first impression. | minor | One state column; for demo: "Demo data · Oct 2025 – Sep 2026". |
| X-20 | `connection-page.tsx:150-215` (code only) | The detail header is strong: status badges, sync line, Sync now / Test / Find / Assign, and a status summary. Errors come first (`:216`). But the section order below puts Assignments and Credential before Data feeds (`:380`, `:555`, `:955`). The page also has 1,422 lines of special cases (see the P15 notes in `docs/panel/panel.md:170`). It works but feels heavy. | minor | Keep the header. Order: Errors · Data feeds · Assignments · Credential · Ad changes · Danger zone. |
| X-21 | `unassigned/unassigned-page.tsx` (code only), nav `shell/nav.ts:43-48` | "Needs assignment (2)" is a permanent sidebar sub-item while items wait. It is an exception queue living in navigation. | minor | Move it into the Needs-you list on Home and into Approvals; keep the route. |

### 2.6 Agents (`/agents`, **code only**; `panel/src/mcp/*`)

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-22 | `mcp-page.tsx:113-215` | **Recent calls is a raw audit table:** Time · Token · Tool (`code`) · Arguments (JSON, `break-all`) · Duration · Rows · Error. There is no project and no grouping into a conversation, and `sql_query` arguments print whole. It is the only place that shows what the agent did, and it is the third tab of a Setup page. | major | An **Activity** feed (§4): calls grouped into sessions (same token, gap < 15 min), each line in words ("read `core.ad_perf_campaign_country_daily` · 412 rows", "wrote memory note *Ads*", "proposed 2 ad changes"), raw JSON on expand. |
| X-23 | `manage/audit.py:89-99` | The call record has no `project_id`, so the panel cannot filter activity per project without parsing untrusted arguments (S-08). | major (enabler) | Record the resolved project (or `portfolio`) on each call, server side. |
| X-24 | `mcp-page.tsx:43-61,72-81`, `manage/tokens.py:57-70` | **Revoke is one click with no confirm and no undo**, and the token row shows no "last used". The owner cannot tell which token is safe to revoke. Revoked tokens stay in the list at the same weight. | major | Confirm dialog naming the token and "agents using it stop at once". Show "Last call 14:02 (Claude Desktop)" from the call log. Collapse revoked tokens under "Revoked (n)". |
| X-25 | `token-flow.tsx:86`, cap `03-demo-connect-your-agent-light.png` | **The token defaults to Read data only.** Seven unlabelled-by-intent checkboxes follow ("Change setup…", "Send you a MIA page to type a source key…"). An owner who accepts the defaults gets an agent that cannot do the MCP setup MIA was built for (O-01). | blocker (O-01) | Presets as radio cards: **Analyst** (read, sync, memory) · **Set up MIA with my agent** (adds setup, credential link) · **Custom**. Pick the default from the wizard path. |
| X-26 | `connect-tab.tsx:338-346`, cap 03 | "Where does your agent run?" defaults to "On this server" while the default client tab is Claude Desktop, which "usually runs on your own computer" (the warning in the capture). The first screen of the step is a contradiction plus an orange box. | major | Ask the client first, then infer the place. Show the remote (HTTPS) requirement only when it applies. |
| X-27 | cap 04 | The token is shown twice (step 3 and 4b), which is good for copying. But the page is 1,610 px of numbered sub-steps (1, 2, 3, 4a, 4b, 4c) inside a wizard step. | minor | Keep 4a-4c as a checklist with live ticks: token created ✓ · extension installed · first call received ✓ (already polled). |

### 2.7 Approvals and proposal (`/actions`, `/actions/$id`, `/actions/guardrails`, **code only**)

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-28 | `actions/actions-page.tsx`, `actions/proposal-page.tsx:38-500` | The proposal page is the strongest screen in the panel: per-action diff (before → after), guardrail checks, rationale, evidence, audit trail, undo, password step for high-risk changes, "Approve several". Keep it. | — | Reuse its card pattern for held memory writes (X-08). |
| X-29 | `actions-page.tsx:120-150`, `diagnosis.md` §3 | Approvals handles ad changes only. Memory holds and "human steps" handed off by the agent (`human_step_link`, `/confirm/$id`) live elsewhere or nowhere. The tab state (Pending/History) is not in the URL (diagnosis §3). | major | **Approvals = one inbox** of everything that waits for the human: ad changes · memory writes · confirm pages · unassigned items. Filters by kind and project; tab in the URL. |
| X-30 | `actions-page.tsx:136-139` | The empty state is a plain dashed paragraph, not the shared `Empty` component (diagnosis §3 lists it). With writes off it is the normal state for most users. | minor | Shared empty state that also says what the agent can propose and links Guardrails. |

### 2.8 Setup wizard (`/setup`, caps `2026-12-21/01`-`15`, `2026-12-21-demo/01`-`05`; `panel/src/setup/wizard.tsx`)

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-31 | `setup/steps.ts:33-36`, cap `01-setup-welcome-light.png` | **Human-first order.** Server (1-3) → data (4-7) → agent (8-9). The Welcome lists three facts and "Start setup", with no "Let your agent do the rest". After the server steps, steps 5-7 are the jobs MCP can already do (`project_create`, `app_add`, `connection_create`, `project_repo_add`, `docs/mcp/tools.md:39-81`). | major (O-01) | Agent-first wizard: Password → Key backup → **Connect your agent** → "Ask your agent: *Set up MIA for my apps*" (with live progress from the call log) · or "Explore demo" · or "Set up by hand" (today's steps 5-7, collapsed). Depends on P16.14/M33 for a token-less first call. |
| X-32 | cap 05 | "Done" says "You're set up." while the checklist still shows "Token created · waiting for your agent's first call" unticked (`wizard.tsx:860-883`). The two exits are "Go to projects" (configuration cards) and "Open Agents". | major | Stay on the step until the first call lands, then show the call in words ("Claude Desktop just listed your 3 projects ✓") and go to Home. |
| X-33 | cap `13-setup-sources-light.png`, `sources/provider-dialog.tsx:502`, `source-catalog.tsx:351` | Four of 17 tiles say "Not syncing in this version" (Adapty, Meta Ads, TikTok Ads, Firebase raw events), on the first data screen a new user sees. Meta and TikTok are in the demo with data (cap 14). Why the build marks them not syncing was not checked. | major | Hide sources that cannot sync from the setup catalog (keep them in a "Coming" filter), or say what does work ("Ad changes only"). |
| X-34 | cap `08-setup-demo-or-your-apps-light.png` | The fork is good (two cards). Neither card says that the choice cannot be undone (`docs/panel/panel.md:51`, open since November W-07). | minor | One line per card: what happens, and whether it can be undone. |
| X-35 | caps `02`-`07` (wizard), sheet `raw/ux-audit/setup-sheet-a.png` | Server steps are clear and safe (key backup gate, skip confirm, Back everywhere). They are fixed from November. | — | Keep. |

### 2.9 Pages outside the shell (**code only**)

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-36 | `connect/connect-page.tsx:201-219` | The single-use credential page ends with "Saved, but the test failed" + reason + "You can close this page and go back to your agent". It has no "Try again" and no field to fix the key. The link is single-use, so the human must ask the agent for a new link. | major | On failure keep the form open with the reason and a Retry while the link is valid. On success, close with a clear check and the next step the agent will take. |
| X-37 | `confirm/confirm-page.tsx:182-190` | Same pattern after a failed job: no retry, no link to the panel page where it can be fixed. | minor | Link the relevant panel page; offer "Ask your agent to try again" text to copy. |
| X-38 | `routes/login.tsx:15`, `deploy/compose.yaml:11-12` | The sign-in help says `docker exec -it mia mia reset-password`, but compose sets no `container_name`. The command fails on a default install (C-06, confirmed). | major | `docker compose exec mia mia reset-password` (works whatever the container is named). |
| X-39 | `settings/settings-page.tsx` (code only, sections at `:130-987`) | Settings is a sensible set of pages (General, Security, Backups, Repositories, Logs, About). `system_doctor` (the `mia doctor` report) is reachable over MCP (`docs/mcp/tools.md:30`) but not in the panel. There is no "System health" page. | minor | Settings → **Health**: the doctor report (versions, disk, last backup, last publish, scheduler state). Operational only. |

### 2.10 Cross-cutting

| ID | Where | Finding | Sev | Proposed pattern |
|---|---|---|---|---|
| X-40 | all caps | **No page starts with status.** Every page opens with a title and a list. Nothing on the page is visually heavier than anything else except the violet primary button. The dark theme is consistent with light (checked: 07 dark) but just as flat. | major | Each page gets a one-line status header (icon + sentence + time) before its content, the way Mailchimp's integrations list puts "Needs attention · Review and fix" and "last synced at" on each row ([Mobbin](https://mobbin.com/screens/6e07ad69-6b86-4ca1-aa87-b7a08bf3ec2f?utm_source=claude&utm_medium=ai-assistant&utm_source_platform=mcp)), for inspiration only. |
| X-41 | caps 06, 14, 15; `connections/state.ts:246`; `projects/overview-state.ts:149` | Vocabulary drift for one state: "Demo data", "Sample data, never syncs", "Last sync Oct 1", "Covered through 2026-09-30". | minor | One glossary entry ("Demo data") plus its date range. |
| X-42 | diagnosis §3 (empty states at 9 sites; raw `<table>` vs kit `Table`) | Still open from November: mixed empty-state styles and table kits (`mcp-page.tsx:162` raw `<table>`). | minor | One `Empty`, one `Table`, enforced by a lint rule. |

Counts: 4 blocker (X-08, X-14, X-18, X-25), 19 major, 17 minor, 2 strengths noted (X-28, X-35).

---

## 3. Top-task walk-throughs (counted, not timed)

| # | Task | Path today | Steps (clicks/screens) | What breaks | Target |
|---|---|---|---|---|---|
| T1 | Connect an agent (after setup) | Sidebar **Agents** (Setup group) → Connect tab → change place from "On this server" → pick client tab → name token → tick 2-3 extra permissions for agent setup → Create token → Copy → Download `mia.mcpb` → install in the client (outside) → paste URL + token (2 copies) → wait for "first call" | **≈12 panel actions** + client install | Wrong default place (X-26), read-only default (X-25), "Agents" filed under Setup | 5: Agents → pick client → preset "Set up MIA with my agent" → Create & copy → first call ticks live |
| T2 | See whether data is fresh and complete | Home (no dates) → Data → scroll ≈44,000 px to Freshness → find the right `revenuecat/…` block without names; or Connections → each connection's detail for coverage | **3 screens + 44k px scroll**, or **1 + N** detail pages | X-14, X-15, X-04, X-06 | 0: Freshness strip on Home; 1: Data → Freshness tab |
| T3 | Approve a proposal | Agent gives `/actions/<id>` link, or sidebar **Approvals** (badge) → proposal → read diff + guardrails → **Approve and apply** (+ password if high risk) | **2-3** | Works well (X-28) | Keep; add to unified inbox |
| T4 | Review what the agent wrote to memory | Projects → project card → **Memory** (tab 6) → open each note → History → pick revision; repeat per note and per project | **5 per note**, no cross-note view; held writes: **cannot be done** | X-08 (dead end), X-10, X-05 | 1-2: Home "Memory changes" → diff; Approvals → held write → Accept |
| T5 | Add a source by hand | Projects → project → Sources → scroll to "Add more sources" → tile → expand "How to get the key" → paste → Test and save (shared source: + Assign) | **6-7** | Fine after November; "Not syncing" tiles mislead (X-33) | Same, plus "Ask your agent" alternative |
| T6 | Revoke a token | Agents → Access tokens tab → **Revoke** (instant) | **3** | No confirm, no last-used (X-24) | 4 with a confirm, but informed |

---

## 4. Target information architecture and the Home concept

### 4.1 Navigation

Today: **Work** (Projects, Approvals, Data) · **Setup** (Connections, Needs assignment, Agents) · **System** (Settings) (`panel/src/shell/nav.ts:30-53`). The grouping is right in spirit, but agents are the product's main actor and they live under Setup. Projects doubles as Home.

Proposed (paths for existing pages stay; `/actions/$id` must not change, `nav.ts:4-5`):

```
WORK
  Home                    /                  (new console)
  Approvals  (n)          /actions           ad changes · memory writes · confirm steps · unassigned
  Activity                /activity          agent sessions from the MCP call log (moved out of Agents)
  Projects                /projects          cards; project tabs: Overview · Memory · Sources · Apps & code · Settings
DATA
  Data                    /data              tabs in URL: Freshness (default) · Tables · SQL
SETUP
  Connections             /connections
  Agents & access         /agents            connect a client · tokens (last used) · OAuth clients
SYSTEM
  Settings                /settings/*        + Health (doctor report)
```

"Needs assignment" leaves the sidebar and goes into Home's Needs-you list and the Approvals inbox (X-21). The project switcher stays and scopes Data and Activity (X-17).

### 4.2 Home ("Console") concept

Purpose: in five seconds, answer *Is MIA working? What did my agent do? Does anything need me?* Only operational facts (U-01): times, counts of calls, rows and notes, states. No spend, revenue or any business number, and no query results on Home.

```
┌ MIA is watching 17 feeds in 3 projects · last publish 12 min ago · next sync 14:05 ─────────┐
│ Claude Desktop last called 3 min ago                                                         │
├ NEEDS YOU (only when non-empty) ─────────────────────────────────────────────────────────────┤
│ ! 2 ad changes wait for approval · Puzzle Pals                                  [Review]     │
│ ! 1 memory change waits · "decisions" in Habit Harbor                           [Review]     │
│ ! RevenueCat · Snap Recipes: key rejected since 09:12                           [Replace key]│
│ · 2 campaigns aren't in a project yet                                           [Assign]     │
├ AGENT ACTIVITY ───────────────────────────────────────┬ FRESHNESS ───────────────────────────┤
│ Claude Desktop · 14:02–14:09 · Puzzle Pals             │ Puzzle Pals                          │
│   read 4 tables · 1,240 rows · wrote note "Ads"        │  RC  ● through Dec 20 · 2 h ago      │
│   proposed 2 ad changes                       [Open]   │  ASC ● through Dec 19 · 6 h ago      │
│ Cursor · yesterday 18:30 · all projects                │  GA4 ▲ 2 days late (daily feed)      │
│   read 2 tables · 1 error (timeout)           [Open]   │ Habit Harbor …                       │
├ MEMORY CHANGES ───────────────────────────────────────┴──────────────────────────────────────┤
│ Claude Desktop updated "Ads" · Puzzle Pals · +1 line · 14:06                  [Diff]         │
│ You confirmed "Overview" · Habit Harbor · yesterday                                            │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

First-run states replace the body: no agent call yet → a "Connect your agent" hero with the one copy-paste and a live "waiting for first call"; demo mode → "Demo data: Oct 2025 – Sep 2026" and three questions that fit that range.

Pattern inspiration (not to copy): fal's "Recent History" shows each API request as a readable card with its prompt and status ([Mobbin](https://mobbin.com/screens/4291ed3d-a9ea-46e1-92ac-d47c42fcda36?utm_source=claude&utm_medium=ai-assistant&utm_source_platform=mcp)). Plane's "Recent activity" writes events as sentences ([Mobbin](https://mobbin.com/screens/66f35733-2957-45ee-b424-b991b2ce4d4f?utm_source=claude&utm_medium=ai-assistant&utm_source_platform=mcp)). Mintlify puts the status, "last updated … by" and the failed update with its log on the first screen ([Mobbin](https://mobbin.com/screens/9511b9c8-f3ab-4556-a398-6eb0bef0a2e4?utm_source=claude&utm_medium=ai-assistant&utm_source_platform=mcp)).

### 4.3 Data that exists but is not surfaced (§1 item 4 of the brief)

| Data | Where it exists | Surfaced in panel today | Gap to close |
|---|---|---|---|
| MCP call log (tool, args, rows, duration, error, token) | `GET /api/mcp/calls`, `manage/audit.py:89-138`; MCP `mcp_calls_list` | Agents → Recent calls, raw table | Humanised feed; **add `project_id`** to the record (X-23) |
| Token last use | derivable from the call log | no | add `last_call_at` to `McpTokenInfo` (`manage/tokens.py:57-70`) |
| Per-connection freshness (`last_sync_at`, `covered_through`, `next_run_at`, failed/attention feeds) | `GET /api/connections` summary (`docs/panel/panel.md:175`) | connection detail; partly the Connections list | Overview, Home, project Sources rows |
| Per-stream freshness, gaps, jobs | `GET /api/data/freshness`; MCP `sync_status` (`jobs_recent`) | bottom of Data, no connection names | Freshness tab grouped by connection (X-15) |
| Held memory writes | `MemoryStore.pending_proposals`, `pending_review` count | badge only | list + decide routes (P19.04, after M40) |
| Memory revisions across notes | per note `listMemoryRevisions` | per note History | a project-level (and global) "changes" list route |
| Memory brief | `project_overview.memory.brief`, `GET …/memory` | not on Overview | Overview card |
| Installation report | MCP `system_doctor` | no | Settings → Health (X-39) |

Every new panel route here needs its MCP counterpart, `docs/mcp/panel-parity.md` row and tools doc (R-MCP). Most already have the MCP side (`mcp_calls_list`, `sync_status`, `memory_history`, `system_doctor`).

---

## 5. Quick wins vs structural changes

### Quick wins (each small, no owner decision needed)
1. Token presets with an agent-setup preset; default by wizard path (X-25).
2. Ask the client first, infer the place (X-26).
3. Data: Freshness first; catalog filtered to `core` by default and paged or virtualised; sticky detail pane (X-14 interim).
4. Freshness rows grouped by connection display name (X-15).
5. Overview and project Sources rows: "last sync · data through" from fields already in `/api/connections` (X-04 part, X-06).
6. Revoke confirm + "last call" per token (X-24).
7. Memory: Confirm button; move the Memory tab to second; stop promising a review place that doesn't exist (X-09, X-05, X-08 copy).
8. Demo: show the date range; suggested questions that fit it (X-18).
9. Fix the reset-password command (X-38); Retry on the connect page failure (X-36).
10. One word per state ("Demo data"), one verb for assign (X-41, X-02).

### Structural changes
1. **Console Home** (§4.2) and the IA move (§4.1).
2. **Unified Approvals inbox** including held memory writes (X-08, X-29). Needs owner decision M40 (P18.01) and then P19.04.
3. **Activity** feed with sessions and project attribution (X-22, X-23); backend change to the call record.
4. **Agent-first wizard** (X-31, X-32). Depends on P16.14 (setup token, M33) and P17.32.
5. **Project tabs regrouped** (Apps & code) and Overview rebuilt as a status page (X-04, X-05).
6. **Visual hierarchy pass:** status headers, one empty-state and table kit, after the O-05 brand decision so it is done once (X-40, X-42).

---

## 6. What to verify with users

Run with 3 to 5 developers who match the persona set (an indie developer with 1-3 apps on Claude Desktop; a small-studio growth lead who reads ads and revenue daily; a privacy-minded self-hoster). Do not recruit through public posts without the owner's approval.

1. **Five-second test on a Home mock** (static HTML on demo data): "What is MIA doing right now? Does anything need you?" Pass if 4 of 5 can name the pending item and the data date.
2. **Would they open the panel daily, or only when something calls them?** If "only when called", Home should be shorter and the Needs-you list is the product; MIA has no notifications (D-20), so ask how they would want to learn about a pending item.
3. **Activity detail level:** do they want each SQL statement, or the session summary only? Does seeing the agent's SQL build trust or add noise?
4. **Memory review appetite:** with the default policy, how many held writes per week before they turn review off? Do they expect to edit a held write before accepting it? (Input for M40.)
5. **What "fresh" means to them** per source (hourly for ads? daily for store data?). It decides when the Freshness strip turns amber; the rule must come from the source's own schedule, not a metric.
6. **Agent-first setup trust:** will they let their agent create projects and connect sources with the preset token, or do they want to approve each setup step? (Input for M31-M33.)
7. **Tab order inside a project:** card sort of Overview, Memory, Sources, Apps, Repositories, SKAN, Settings.

Not verified here: browser behaviour of any proposal, the cause of "Not syncing in this version" on Meta and TikTok (X-33), the exact catalog entry count (X-14 is an estimate), and the agent's real answer to the suggested question on demo data (X-18 is inferred from code and the capture).
