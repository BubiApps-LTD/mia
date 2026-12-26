> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: design round 2 built on `decisions.md` appendix A §1 and §5, the round-1 panel mockups (`raw/panel-mockups/d1`, `d2`), the three round-1 panel persona judges (kept outside the repo), the human-pages review (`followup/human-pages-persona-review.md`, H-01…H-17), `ux-audit.md` (X-ids) and the token set `brand-tokens.json`. Every PNG listed here was rendered and looked at in this round.

# MIA panel v2: one system, two themes

Round 2 builds one design system with two themes. **Light** is the D2 "Paper file" and **dark** is the D1 "Briefing room" palette. One `tokens.json` drives both through CSS variables. Each screen has one HTML file, and its theme is set by `data-theme`, which follows `prefers-color-scheme` or `#light` / `#dark` in the URL. Every number, age and status comes from one fixture with one "now": **Mon 21 Dec 2026 · 14:12 UTC**. A script fails the build if a screen shows a number that is not in the fixture.

Raw folder (kept outside the repo): `raw/panel-v2/`, called `<v2>` below. The HTML screens and their manifest are copied into this pack under [panel-mockups/](panel-mockups/README.md) (Apple marks replaced by text tiles, see that file); PNG renders, the fixture and the build scripts stay in the raw folder.

## 1. Deliverables

| What | Path |
|---|---|
| Overview: current capture vs v2 light vs v2 dark (Home, Project overview, Memory) | `<v2>/overview-v2.png` |
| Contact sheets (21 screens each) | `<v2>/contact-light.png`, `<v2>/contact-dark.png` |
| Screens, light (1440x900; the phone is 390x844) | `<v2>/png/light/<id>.png` |
| Screens, dark | `<v2>/png/dark/<id>.png` |
| Full-length shots | `<v2>/png/{light,dark}/09-phone-approval-full.png`, `09-phone-approval-3x.png` (DPR 3, rendered with the round's Playwright render script), `10-activity-full.png` |
| HTML, one per screen | `<v2>/html/<id>.html`, plus `<v2>/html/manifest.json`; in the repo: `panel-mockups/<id>.html`, `panel-mockups/manifest.json` |
| Single fixture (one "now") | `<v2>/work/fixture.json` |
| Derivations: every count, age and formatted time | `<v2>/work/derive.py` |
| Design system: tokens → CSS, components, status vocabulary | `<v2>/work/kit.py`, `<v2>/work/tokens.json`, `<v2>/work/mark.svg` (l3 mark; Superseded 2026-12-21: the owner chose the nameplate (decisions.md)) |
| Screen modules | `<v2>/work/s_home.py`, `s_first.py`, `s_project.py`, `s_data.py`, `s_conn.py`, `s_memory.py`, `s_actions.py`, `s_agents.py`, `s_activity.py`, `s_status.py` |
| Build, render, sheets | `<v2>/work/build.py`, `<v2>/work/render_all.mjs`, `<v2>/work/sheets.py` |
| Number and consistency check, with its proof that it fails | `<v2>/work/check.py`, `<v2>/work/make_red.py`, `<v2>/checks/check-green.txt`, `<v2>/checks/check-red.txt` |
| Contrast and colour-vision simulation | `<v2>/work/cvd.py`, `<v2>/checks/contrast.txt`, `<v2>/checks/cvd.txt`, `<v2>/checks/cvd-status-light.png`, `<v2>/checks/cvd-status-dark.png` |

Screen ids:

| Id | Screen |
|---|---|
| `01-home` | Home |
| `01e-home-empty` | Home, empty |
| `01l-home-loading` | Home, loading |
| `02a-first-run` | First run, agent-first: 3 human steps |
| `02b-first-run-demo` | First run with demo data |
| `03-project-overview` | Project overview |
| `04-data-explorer` | Data explorer, three panes |
| `05a-connections` | Connections: catalog |
| `05b-connection-failing` | One connection, failing, with its fix path |
| `06a-memory` | Memory: notes, brief, runlog, history |
| `06b-memory-held-edit` | Memory: held edit |
| `07a-approvals-pending` | Approval, pending |
| `07b-approval-blocked` | Approval, blocked (live value changed) |
| `07c-approval-expired` | Approval, expired |
| `07d-approval-applied` | Approval, applied with read-back |
| `07e-approval-rejected` | Approval, rejected |
| `07x-approvals-empty` | Approvals, empty |
| `07l-approvals-loading` | Approvals, loading |
| `08-agents-access` | Agents & access |
| `09-phone-approval` | Proposal approval page on a 390 px phone |
| `10-activity` | Activity |
| `zz-status-set` | Status chip strip, used only for the colour-vision simulation |

Reproduce:

```bash
cd <v2>/work
python3 build.py
TMPDIR=<scratch folder> node render_all.mjs
python3 check.py
python3 make_red.py && python3 check.py ../checks/red-html
python3 cvd.py
python3 sheets.py
```

## 2. The fixture and its three installations

`work/fixture.json` holds one `now` (`2026-12-21T14:12:00Z`). Every age ("12 min", "2 h 41 min", "in 23 h 48 min"), every count (pill, badges, "Five items need you", "34 calls", "3 of 50") and every formatted time is computed in `derive.py` from that `now`. No screen module writes a number by hand.

**One "now", three states.** One `now` cannot show a waiting first run, a completed demo and a busy studio at the same time, so the fixture describes three installations side by side:

- **The main install.** A studio with 3 projects, 11 connections, 5 tokens (one of them revoked), 38 calls and 5 proposals. It drives screens 01 and 03–10.
- **`first_run`.** Install A: the admin finished at 14:06 and no agent has called yet. It drives `02a`.
- **`demo_run`.** Install B: the agent loaded the demo data at 13:52–13:53. It drives `02b`.

**The `cleared` block** is the main install at the same `now` after the 5 open items were handled between 14:05:30 and 14:10:20. It drives the empty states `01e` and `07x`. Their pill reads 9 Fresh · 1 Quiet · 1 Off, and their agent sessions show Applied / Rejected / Done.

**Fixture corrections made in this round.** Each one was made so that a screen would agree with the code:

- P-3B9X moved from Apple Ads to Google Ads, because only Google Ads budget writes are switched on.
- P-4K1R is proposed by the Claude Code token, because the Cursor token has only `read` scope and could not have proposed it.
- Token scopes use the real scope names `read · memory · propose · sync` (`backend/mia/mcp/tools.py` `TOOL_SCOPES`, as described in `docs/mcp/server.md:45`).
- ECB was added to the freshness matrix columns so that the per-project counts match the glyphs.

**Connections that are never shown as syncing.** Meta Ads, TikTok Ads, Adapty and the BigQuery bridge (Firebase raw events) appear only as "Not syncing in this version" in the catalog. They never appear as connections, because `schedulable: bool = False` is set in each connector:

- `backend/mia/connectors/meta_ads/connector.py:151`
- `backend/mia/connectors/tiktok_ads/connector.py:211`
- `backend/mia/connectors/adapty/connector.py:145`
- `backend/mia/connectors/bigquery_bridge/connector.py:256`

**Reach.** The install has the public URL `https://mia.example.com`, so a phone approval and remote agents are plausible. This answers indie p3-9, growth p2/p3-6 and H-01. The local address is still shown.

**Cadences.** Stream cadences follow the connector declarations. The repo sync interval is 1 h (`backend/mia/repos/sync.py:45`).

## 3. What changed from round 1, and which defect each change answers

Defect ids:

- `I` = Jake, indie (`panel-persona-indie.md` §Defects)
- `G` = Elif, growth (`panel-persona-growth.md`)
- `O` = Tomasz, ops (`panel-persona-ops.md`)
- `H-xx` = human-pages review
- `X-xx` = `ux-audit.md`

`p1` is today's panel and `p2`/`p3` are round-1 d1/d2.

| # | Change in v2 | Answers |
|---|---|---|
| 1 | One fixture with one `now`; every age, count and time is derived (`derive.py`). `check.py` fails on a number that is not in the fixture, on a pill that disagrees with the counts, and on a wrong weekday. | I p3-1 (wrong weekday), I p3-2 / G p2p3-1 ("41 min" vs 11:31), I p3-4 / O p2-2 ("3 applied today"), O p2-3 (runlog lines), I p3-10 ("12 months") |
| 2 | Top-bar pill in both themes, counting Quiet separately: "8 Fresh · 1 Quiet · 1 Failing · 1 Off" (icon + number + word). "Nine are current" is gone. | I p3-3, I p2-2, G p2p3-2, O p2-1, O p3-1, I "change first" #2 |
| 3 | One status vocabulary, always icon + word. Freshness is Fresh / Quiet / Failing / Off; workflow states form a separate set (Pending, Blocked, Held for you, Applied, …). Legend: "Fresh = the last pull worked"; "data through" is its own column. | G p2p3-2, G p2p3-3, G "change first" #1 |
| 4 | All times UTC in one format: `14:12 UTC`, `21 Dec`, `20 Dec 16:05 UTC`. No AM/PM. Time columns carry "UTC" or sit under a header marked UTC (`check.py` rule 2). | O p1-2, O p2-7, O "change first" #1 |
| 5 | Sources that do not sync are never shown as connections; the catalog says "Not syncing in this version" in full (no truncation). | G p1-1, G p1-2, I p1-3, I p1-4, G p2p3-4 |
| 6 | Named human actors (Ana Ruiz, Admin; Tom Becker, Operator) in approvals, memory, revocations and Activity. The second person is marked PROPOSED, because multi-user is not built. | G p2p3-9, G p2p3-10, G "change first" #2 |
| 7 | Approval states designed: pending (Apply disabled until the code is entered, focus ring, "Enter never applies"), blocked (live value changed, "Keep 42.00 USD and close", read again), expired, applied with the read-back value and approver, rejected with person, reason and note. Undo is a new proposal (`docs/writes/approval-engine.md:35`). | G p2p3-7, G "change first" #3, H-11, O "change first" #2 (Reject with reason) |
| 8 | On the approval page, MIA's facts and the decision come first (change, guardrails checked at 14:11, decision box); the agent's account comes second, labelled "read it after the facts above". The phone page keeps the same order. | H-09, I p3-6 (the label is now "The agent's account", away from "ad account") |
| 9 | The money change is shown as `50.00 → 60.00 USD per day · +10.00 · +20 %`, not as a red "− 50.00". | I p3-5 |
| 10 | Agent-written text is set in sans inside a dashed "untrusted" frame that names the author ("Written by Claude Code · token "MacBook" · not checked by MIA"). Inline agent reasons use a dashed quote. The serif is used only for MIA's own headings. | O p3-4, S-08 |
| 11 | Long values no longer run past the margin: the campaign id moved to its own mono chip. Every render is checked for horizontal overflow and the final renders report none. | I p3-7, G p2p3-8, O p3-3 |
| 12 | Leaked design notes removed from UI copy; everything not built is marked with a magenta `PROPOSED · <task>` tag (`data-nocheck`), never written as product copy. | I p3-8 |
| 13 | First run is agent-first: 3 human steps (password + key → copy one line → wait for the first call), then the agent does the rest. Demo state shown. The `docker exec` authority is said in words. | I "change first" #3, I p1-2, H-13, I p1-11 / G p1-9 (Done vs waiting) |
| 14 | Empty and loading states for Home and Approvals. The loading states use skeletons and say what is being read; the Home loading state shows an error callout with Retry. | O p2-8, O "change first" #2 |
| 15 | A failing connection has its own page: HTTP status, the vendor's words framed as source text, recent pulls (Done/Failed), streams with their own state, a 4-step fix path, "Replace key", a prompt for the agent, and a danger zone with Disconnect… | O "change first" #2 |
| 16 | Streams count reconciles ("10 on · 1 off"; charts is the off one, with who turned it off). | G p2p3-5, O p2-4 |
| 17 | Agents & access: tokens show scope, projects, created/by, expiry, last call and errors over 7 days. Revoke opens an inline alert-dialog that names the consequence. The revoked row keeps who and when. A copy-prompt hand-off is included, and "the token is shown once, on its own page" (P17.21). | O p2-5, O p2-6, O "change first" #3, X-24 |
| 18 | Activity: one audit trail of agent sessions (expandable to calls), named people and MIA's own events, with filters (dates, people, agents, project, kind, errors only, search) and Export. | O "change first" #3, G "change first" #2, X-23 |
| 19 | Memory: no duplicate title; "Unconfirmed" / "Confirmed 16 Dec" without "verified"; a held edit shown as a two-line diff with the change visible, "Keep r3" / "Accept as r4"; history with each revision's reason. | I p1-5, I p1-6, G p1-6, G p1-7, G p1-8, O p1-5, O p1-6, I p1-7 |
| 20 | The Data explorer keeps three panes (tree, preview, column notes) with the app sidebar collapsed to a 56 px rail, so one table per URL fits 1440 px instead of a 46,781 px page. Provenance columns are tinted. A source-computed value is labelled "source-computed · raw" (U-01). | I p1-1, G p1-3, O p1-1 |
| 21 | Home shows freshness, approvals and agent activity; Project overview shows last pull → next pull and "data through" per source. | I p1-8, G p1-10, O p1-3 |
| 22 | Both themes for every screen, from one markup. | I p3-11, I p2-5 |
| 23 | Campaigns are named next to their id (`Puzzle Pals android us · 40417736205`). | G p1-4 |
| 24 | One verb per issue type on Home (Review, Replace key, Assign), each row with one fix. | G p1-5 |

**Where the personas disagreed, and the choice made**

| Disagreement | Choice | Why |
|---|---|---|
| Light (Elif, Tomasz pick p3) vs dark (Jake lives in dark editors) | Both themes, one markup | The CEO decision §5 asks for it, and it costs one `data-theme` attribute when every colour is a variable. |
| Serif headings (p3 "dossier" liked by Elif) vs serif-as-authority problem (Tomasz O p3-4) | Serif for MIA's own page titles only; agent text is always sans inside a dashed frame | The serif then signals "MIA says", never "the agent says". |
| p2 pill (Jake, Tomasz) vs p3 without health indicator | Pill on every page, in both themes | Two of the three personas named it as their first fix. |
| Quiet counted inside Fresh (p2) vs listed separately | Counted separately | Counting it inside Fresh was the most cited contradiction. |
| Jake wants fewer screens and agent-first setup; Elif wants a full audit trail with named people | Both: first run is 3 human steps; Activity is a full trail with named people | They serve different moments: day 1 versus a 12-person team. |

## 4. Navigation and route map, with R-MCP parity impact

Sidebar (ink in both themes):

- **Work:** Home `/` · Approvals `/actions` · Activity `/activity` · Projects `/projects`
- **Data:** Data `/data`
- **Setup:** Connections `/connections` · Agents & access `/agents`
- **System:** Settings `/settings`

Memory stays inside a project (`/projects/$id/memory`) and is linked from Home and the project tabs. The top bar on every page holds the freshness pill, `GEN n`, the UTC clock and ⌘K search.

Existing rows are in `docs/mcp/panel-parity.md`. "New" means a route this design adds or changes.

| Route | Screen | Read tool for agent parity | Status |
|---|---|---|---|
| `/` | Home | `sync_status`, `actions_list`, `mcp_calls_list`, `memory_history` / `memory_log`, `unassigned_list`. One aggregated **`activity_list`** is PROPOSED | Changed. Needs `activity_list` (X-23) or a documented composition of the existing tools |
| `/` (first run) | First-run Home | `setup_status`, `setup_step` | Changed. First-call detection needs `last_call_at` (X-24) |
| `/actions` | Approvals inbox (proposals + held memory writes) | `actions_list`; the held memory edits need a **held-writes list** (PROPOSED, P19.04 after M40) | Changed: one inbox for both |
| `/actions/$id` | Proposal (pending/blocked/expired/applied/rejected) | `actions_get` (P17.25). Reject → `actions_cancel`. Approve/execute stays a documented human-only exception (U-02; per-action review link P17.27) | Existing route, new layout |
| `/activity` | Activity | **`activity_list`** (PROPOSED): calls + decisions + memory changes + source events + access events, with `project_id` on call records (X-23). Export = the same tool with a format argument (PROPOSED) | **New route.** Must not merge without its tool or a documented exception |
| `/projects`, `/projects/$id/overview` | Project overview | `project_overview`, `sync_status`, `memory_index` | Existing |
| `/projects/$id/memory` | Memory | `memory_index`, `memory_read`, `memory_history`, `memory_log`, `memory_search`. Held edit decide: Accept/Keep are human decisions, so their panel route is a human-only exception like `PUT memory/settings/review` (P19.04 / M40) | Changed: held-edit view is PROPOSED |
| `/data` (tree, table, preview) | Data explorer | `catalog_list`, `catalog_describe`, `sql_query` / `sql_page`, `sync_status` | Existing, three-pane layout |
| `/connections`, `/connections/$id` | Connections, failing detail | `connections_list`, `connection_get`, `sources_catalog`, `connection_test`. Recent pulls list: a **connection run history** read is PROPOSED (`connection_get` returns errors, not a run list) | Changed |
| `/agents` | Agents & access | `tokens_list`, `mcp_calls_list`, `token_revoke`, `mcp_bundle_get`. Expiry and last call are PROPOSED fields of `tokens_list` (AS-5, X-24). Create token = `mcp_token_create` (planned, P17.21) | Changed |
| `/actions/$id` on a phone | Approval page (390 px) | Same as `/actions/$id`; the page itself is human-only (re-authentication) | Layout only |
| `/settings/*` | Not mocked in this round | `settings_get` | — |

## 5. Backend data that does not exist today (PROPOSED)

Each item is drawn on screen with a `PROPOSED · <task>` tag.

| Item | Where shown | Task / reference |
|---|---|---|
| `activity_list` (one stream of calls, decisions, memory changes, source and access events) and `project_id` on call records | Home agent activity, `/activity`, project activity | X-23 (`ux-audit.md:79`) |
| Activity export (CSV / JSON lines) | `/activity` | new task |
| `last_call_at` per token, and first-call detection on first run | Agents & access, first run step 3 | X-24 (`ux-audit.md:80`) |
| Token `expires_at` (migration) | Agents & access | AS-5 |
| Token reveal page (shown once) | Agents & access hand-off | P17.21 |
| Held memory writes: list and decide routes | Approvals inbox, Memory held edit, Home row 04 | P19.04 after M40 (`ux-audit.md:198`) |
| Cross-note "memory changes" list | Home "Memory changes" | X-10 (`ux-audit.md:51`) |
| Connection run history (recent pulls with result, rows, duration) | Connection detail | new task |
| Multi-user: a named second human with a role | Approvals (rejected), Activity, Agents (created by) | new task; MIA has one admin today (H-17) |
| Reject reason codes | Rejected proposal | Q10 |
| Per-action review link for phone approval | Phone page | P17.27, M31 |
| Helper line `mia agent-header` (no token to paste) | First run step 2 | AS-5, M33 |
| "Remove demo data" | First run with demo data | AS-8 |
| Loopback credential link (key page on a local-only install) | First run notes | C-02 |
| Requester named on human pages | Phone approval footer, connect pages | H-03 |
| Sign-in events in the audit trail | Activity row "Signed in with password and two-factor" | new task (panel sessions exist; no audit event is known) |
| `--info-wash` token (`#e4e9f1` / `#141f35`) | Memory "changed since your last visit", info chips | add to `tokens.json` (kit extension, not in the token set today) |

## 6. Component mapping to `panel/src` and shadcn

These kit parts are in `panel/src/components/ui/`: alert-dialog, alert, badge, breadcrumb, button, card, checkbox, collapsible, dialog, dropdown-menu, empty, field, input-group, input, item, kbd, label, native-select, popover, separator, sheet, sidebar, skeleton, sonner, spinner, switch, table, tabs, textarea, tooltip.

| v2 element (kit.py class) | shadcn / existing file | Note |
|---|---|---|
| Sidebar, rail (`.side`, `.side.rail`) | `sidebar.tsx`, `panel/src/shell/app-shell.tsx`, `nav.ts` | Rail = the collapsible "icon" mode; add an Activity item and the order Work/Data/Setup/System |
| Top bar pill (`.pill`) | `badge.tsx` + `tooltip.tsx` | New `FreshnessPill` from `sync_status`; each segment = icon + number + word |
| Status chip (`st()`, `VOCAB`) | `badge.tsx` variant, or `panel/src/actions/status-badge.tsx` generalised | One `StatusChip` for both vocabularies |
| Needs-you rows, inbox rows (`.ny`, `.it`) | `item.tsx` | One fix button per row |
| Tables (`table.t`, `.gr`, `.tk`) | `table.tsx` | Mono for ids and times |
| Untrusted frame (`untrusted()`, `uq()`) | new `UntrustedText` on `card.tsx`/`alert.tsx` styles | Renders plain text only (S-08), author line required |
| Banners (`.banner`) | `alert.tsx` | ok / warn / bad / info / brass (demo) |
| Tabs, segmented filter (`.tabs`, `.seg`) | `tabs.tsx`; segmented = `toggle-group` | **toggle-group is missing**: add it |
| Re-auth code boxes (`.code6`) | `input.tsx` ×6 or an `input-otp` | **input-otp is missing**: add the shadcn `input-otp` |
| Revoke confirm (`.cf`, `role=alertdialog`) | `alert-dialog.tsx` | Mocked inline for the screenshot; in code a modal AlertDialog |
| Reject… | `dialog.tsx` or `sheet.tsx` with `textarea.tsx` | Sheet not mocked (§8) |
| Filters (`.fb`) | `dropdown-menu.tsx`, `popover.tsx`, `checkbox.tsx` | Date range needs a calendar: **not in the kit** |
| Skeletons | `skeleton.tsx` (after 300 ms, as today) | |
| Empty states | `empty.tsx` | |
| Copy blocks (`.code` + Copy) | `input-group.tsx` + `button.tsx` + `sonner.tsx` toast | |
| Data explorer tree, grid | `collapsible.tsx` + `table.tsx`; long grids need **scroll-area** (missing) | |
| ⌘K search | **command** (missing) | Not mocked |
| Brief bar | **progress** (missing); a 4 px div is enough | |
| Provider marks | `panel/src/sources/marks/*.svg` | Adjust has no mark; a monogram is used |
| Logo | l3 mark, `raw/logo-c/mark.svg` | Inline SVG wordmark "M.I.A" in the mock. Superseded 2026-12-21: the owner chose the nameplate (decisions.md) |

Missing from the kit: radio-group, toggle-group, command, progress, scroll-area, input-otp, calendar.

## 7. Accessibility

**Contrast** (`<v2>/checks/contrast.txt`, computed from `tokens.json`, WCAG 2.x). All 53 pairs pass their need: 4.5:1 for text, 3:1 for non-text.

| Pair | Ratio |
|---|---|
| Lowest text pair: light warning `#b23c0a` on warning-wash `#f8e4d8` | 4.82:1 |
| Light muted on ground | 5.39:1 |
| Dark control `#7d889b` on raised (non-text) | 4.38:1 |
| Brass `#d2aa55` on ink (dark links, primary button text pair) | 8.58:1 |

The PROPOSED magenta is mockup-only and also passes (5.85:1 light, 8.06:1 dark).

**Focus.** A 2 px ring with a 2 px offset, in `signal-line` `#7f5c12` (5.59:1 on paper) in light and brass `#d2aa55` (8.58:1) in dark. It is drawn on the first code box (07a, 09) and on the selected Revoke button (08).

**Keyboard.**

- The decision bar is a form in which Enter never applies; Apply needs a click or Space, and stays disabled until the code is entered (`docs/research/panel-ux-2026-11/design-mobbin.md:512`).
- Revoke and Disconnect go through an alert-dialog: Cancel is the default focus, and the destructive button is second.
- Every row has exactly one primary action.
- The sidebar and tabs follow today's `aria-current` pattern (`docs/panel/panel.md:22`). Not run in this round, because the mockups are static HTML.

**Colour-blind safety** (`<v2>/checks/cvd.txt`, `cvd-status-{light,dark}.png`): Machado 2009 at severity 1.0, plus achromatopsia, with CIEDE2000 between the status colours. **RUN.** Colour alone does **not** separate the status set:

- Tritanopia makes Quiet and Failing nearly equal (ΔE00 4.1 light, 2.3 dark).
- Deuteranopia brings Fresh and Failing to 8.0.
- Achromatopsia collapses Quiet/Off (0.2 light) and Fresh/Pending (0.4 dark).

Each state is still distinct because every status carries its own icon shape and its word:

- check-circle = Fresh
- clock = Quiet
- **filled** x-circle = Failing (the only solid glyph)
- pause-circle = Off
- hourglass = Pending
- hand = Held

The simulated strips show the shapes and words intact in all five conditions. One fix was made from this run: Unconfirmed shared the clock icon with Quiet and now uses a note icon. `check.py` rule 7 fails any status chip without an icon or its word.

**Not run:**

- screen reader (static mocks);
- axe (the real panel runs it in `panel/e2e`; not applicable to these HTML files);
- macOS/Windows font metrics (rendered on Linux with Noto Sans / Noto Serif / DejaVu Sans Mono; overflow on SF / Segoe is unknown);
- 200 % zoom and reflow.

## 8. Checks run and their results

| Check | Result | Evidence |
|---|---|---|
| `check.py` on all 22 HTML screens | 22 of 22 PASS, exit 0 | `<v2>/checks/check-green.txt` |
| `check.py` on a copy with 6 planted faults | FAIL on all 6 kinds (number not in the fixture "57", 12-hour "3 PM", time without UTC, banned word "Stale", pill 9 vs derived 8, Meta Ads shown Fresh, unframed agent text), exit 1 | `<v2>/checks/check-red.txt`, `<v2>/work/make_red.py` |
| Horizontal overflow and external requests on every render, both themes | None in the final run | `render_all.mjs` output |
| Contrast | 53/53 PASS | `<v2>/checks/contrast.txt` |
| Colour-vision simulation | Run; colour alone fails, icon + word carries | `<v2>/checks/cvd.txt` |
| Self-critique | At least 3 rounds; every final PNG viewed in both themes, directly or on the contact sheets | see below |

`check.py` rules:

1. Every number token is in the fixture or in `derive`. Zero-padded list ordinals are allowed only up to the needs-you count.
2. Every HH:MM has "UTC", or sits in a range, or sits under a `data-utc` header. Agent words are exempt because they are shown verbatim.
3. No AM/PM.
4. The top-bar clock equals `derive.clock()`, which gives the weekday.
5. Pill attributes and the shown numbers equal the derived counts.
6. Home's headline word equals the needs-you count.
7. Status chips have an icon and a vocabulary word.
8. `.agent-text` sits in an untrusted frame with "Written by", or in an inline quote with an author.
9. Banned words.
10. A not-syncing source never carries Fresh, Quiet or Failing.
11. No approve/execute tool is named.

**Known limit of rule 1:** small integers that occur anywhere in the fixture (for example "3") are allowed everywhere. The rule catches invented values such as "57", not a wrong small count. The count rules (pill, headline, badges from `derive`) cover the counts that matter.

**Self-critique fixes in this round** (beyond round 1 and the work before this session):

- Memory: agent revision reasons moved into dashed quotes. The held diff moved inside the untrusted frame. "Changed since last visit" switched from green (state colour) to info blue.
- Approvals:
  - "expires in in" fixed;
  - the guardrail % now uses the proposal's own delta (12.5 %, not a rounded 12 %);
  - the blocked-page buttons had collapsed to 24 px and were fixed;
  - the trail times had wrapped and were fixed;
  - the loading state no longer claims "proposals are listed" under skeletons;
  - the empty state's Decided list now includes the two proposals handled at 14:05–14:06.
- Agents: the table ran about 240 px past the viewport; the PROPOSED tags moved to footnotes. The copy prompt no longer breaks mid-word.
- Activity: events are sorted by time (a session had been placed above a later event). Call times sit under a UTC header. An unsupported "kept for" retention claim was removed, because the retention of `mcp_calls` is unknown.
- Home empty: the agent sessions showed Pending/Blocked after those items were handled, and now show Applied/Rejected. The handled-row times had wrapped to three lines.
- Fixture: proposer scope and token scope names were made consistent.

## 9. What is still not mocked

- Settings (`/settings/*`), the `/projects` list page, ⌘K search, the guardrails page (`/actions/guardrails`).
- The Reject… sheet with a reason select, the Create-token flow and its reveal page, the Replace-key credential page and the other single-use human pages (connect, confirm, admin setup; these were drafted in follow-up 3, `followup/human-pages-mockups.md`).
- Memory Brief, Runlog and Changes tabs as full views (only their entry points and the Ads note are drawn), and the memory conflict view.
- Data explorer Columns / Freshness / Lineage tabs and the SQL result state.
- Error states other than Home loading: a failed live read on a proposal, a failed read-back, a revoked token's next call.
- Mid widths (1024–1280 px), the sidebar drawer below 1024 px, and any page other than the approval page on a phone.
- macOS/Windows rendering, a screen reader pass and 200 % zoom (see §7).

## 10. Open questions for the owner

1. **H-06:** what `http://127.0.0.1:8790` shows before any password exists in agent-first mode. `02a` assumes the admin step is already done.
2. **Multi-user:** is a second named human (Operator) in scope? The fixture's Tom Becker is PROPOSED.
3. **GEN wording:** keep "GEN 418" in the top bar, or say "Published 14:02 UTC"?
4. **AS-8:** is "Remove demo data" a one-click action or a confirm page?
5. **M31 / M32 / M33:**
   - the phone approval link (P17.27);
   - lookalike-link protection on human pages;
   - the `agent-header` helper that replaces a pasted token.
