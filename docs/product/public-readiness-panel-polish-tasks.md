# P24 panel polish task specs: the fixes from the built-panel judge round

> Last updated: 2026-12-23 — registered from the judge round of 2026-12-23 (P24.22–P24.43) · Source: three persona judges on 216 screenshots of the built panel, each defect checked against the code
> Kept here so [TODO.md](../../TODO.md) stays within its budget. Each task names its design, the test that must be red before the code, and its acceptance. Panel, CLI and MCP changes follow R-MCP ([ADR-0046](../architecture/adr/0046-agent-first-setup-and-mcp-parity-rule.md), [panel-parity](../mcp/panel-parity.md)). Paths not yet in the repository are written as code, not links.

## Why this round

G-JUDGE (panel) is owned by [P24.08](public-readiness-panel-readme-tasks.md#p2408): the built panel is scored by three personas and must reach a mean of 8 with no dimension below 6. Round 1 on the built panel failed.

| Persona | task-clarity | exits-and-states | hierarchy | consistency | trust | gravitas | mean |
|---|---|---|---|---|---|---|---|
| Solo indie developer | 7 | 7 | 7 | 5 | 6 | 8 | 6.67 |
| Growth marketer | 7 | 8 | 6 | 5 | 7 | 7 | 6.67 |
| Self-hosting operator | 6 | 6 | 6 | 5 | 5 | 7.5 | 5.92 |

The judges agreed on what holds: the panel asks only for decisions, keys and fixes, marks agent text as unchecked, and covers every state of a change. They agreed on what fails: the same thing has different names, formats and counts on different screens, and some screens state a fact the screen beside it contradicts. Every defect below was checked against the code before it became a task; the ids (INDIE, GROWTH, OPS) are the judges' own.

- **Not built this round:** a panel session's sign-in address (OPS-22, the sign-out controls already exist; the address needs a migration and is minor).
- **Kept as designed:** the decision pair "Keep <current>" and "Apply <proposed>" (GROWTH-12, `docs/panel/panel.md`); the brass primary action on dark grounds beside an orange-red warning (OPS-16, [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md)).
- **Capture faults, fixed in the fixture by the task named:** "No runs yet" beside a recent sync and an open error (INDIE-07, OPS-01; P24.31 gives the capture real run rows); "No open requests" under a connection error (INDIE-09; only one route was cut off in the capture, the rule of P24.34 still applies to that section).
- **Migration numbers** in the designs are placeholders: a task takes the next free revision.
- **Order:** P24.22 (the time helper) first, because most later tasks touch a time on screen. After the last task the panel is captured again and scored by the same three personas and a judge of another model family; that score closes or reopens P24.08.


<a id="p2422"></a>
## P24.22 — Every time in the panel reads as UTC in one format from one helper, with local time on hover.

**Goal:** One time rule across the whole panel, so Approvals, Sessions, Freshness, connection pages, tokens and the human pages show the same instant the same way as Home, Activity and the MCP tools. No AM/PM, no zone-less clock, no second formatter. **Depends on:** —. **Judge defects:** INDIE-05, GROWTH-08, OPS-06.

- **Design:**
  - New panel/src/lib/time.ts exports `utcText(iso, {seconds?})`, `utcDay`, `utcRange`, `ageText` (moved from `lastSyncText`, connections/state.ts:533-547, whose over-7-days fallback becomes `utcDay`), `aheadText` (from `nextRunText`, state.ts:330-351, now 'YYYY-MM-DD HH:MM UTC (in about 48 min)'), `localTitle` (the only `Intl.DateTimeFormat`, `hourCycle:'h23'`, `timeZoneName:'shortOffset'`: 'Your time: 2026-12-21 17:11 GMT+3') and `zoneText` (moved from connections/feeds.ts:125-135, the documented source-zone exception, V-03). It parses with Date and formats with getUTC*; an unparsable input comes back unchanged.
  - New panel/src/components/utc-time.tsx `<UtcTime value relative?="age"|"ahead" seconds? />` renders `<time dateTime title>`. In relative-only mode the title carries `utcText` plus the local time.
  - Delete panel/src/components/local-time.tsx, `formatDateTime` (connections/shared.ts:29-39) and `formatWhen` (setup/key-step.tsx:70-75, used at :200). Route `formatUtc` (shared.ts:13-15), `expiryText` (:42-48), `publishedText`, `runTime` (connections/fix.ts:117) and `lastCallText` (mcp/clients.ts:278) through lib/time. Replace all ~28 `<LocalTime>` uses (actions-page.tsx:63, inbox-detail.tsx:87,244, proposal-page.tsx:142,556-557,601, review-page.tsx:129,165,183,296, connect-page.tsx:313, confirm-page.tsx:176, sessions-list.tsx:58,64, backups-section.tsx:88, system-page.tsx:137,215,311, about-section.tsx:39, update-check-section.tsx:47, write-settings.tsx:779, publish-banner.tsx:27,32, data-page.tsx:74-77, connection-page.tsx:1344,1382, mcp-page.tsx:41,79-136, oauth-section.tsx:164-226) with `<UtcTime>`. 'Last sync' and 'Last call' keep their relative age with the UTC title.
  - Guard: in panel/eslint.config.js, widen the existing X-42 `no-restricted-syntax` block to `src/**/*.{ts,tsx}` and append the time selectors to the same array; a second block for the same rule would replace the X-42 selectors in flat config. Selectors: `toLocaleDateString`/`toLocaleTimeString` calls, `toLocaleString` with an ObjectExpression argument or `undefined` locale, `new Intl.DateTimeFormat`/`Intl.RelativeTimeFormat`. Add src/lib/time.ts to its ignores.
  - Docs: one 'Times' rule in docs/panel/panel.md replacing the U-55 wording at :186-188, :326 and :398. Record that the P24 binding rule (docs/product/public-readiness-panel-readme-tasks.md:38) supersedes U-55 (a short ADR at the next free number, so the conflict is not settled silently). Rebuild the README panel stills that `media:check` flags as stale (e2e/readme.spec.ts runs at timezoneId UTC).
- **Test (red first):**
  - New panel/src/lib/time.test.ts: Z input, a +03:00 offset, seconds, the year boundary '2026-12-31T23:59:00-01:00' giving '2027-01-01 00:59 UTC', invalid input unchanged, `ageText` at 59 s, 59 min, 23 h, 6 days and 8 days, and `localTitle` under TZ=Asia/Tokyo containing 'GMT+9' and never 'PM'.
  - panel/src/copy.test.ts: route sweep under TZ=Asia/Tokyo. Every `<time dateTime=X>` shows `utcText(X)`, `utcDay(X)`, or a relative age whose title holds `utcText(X)`. No `\d{1,2}:\d{2} ?(AM|PM)` and no `\d{4}-\d{2}-\d{2}T\d{2}:\d{2}` in the rendered text. Red today on /settings/security, /actions, /data, /agents and /connections/conn-ads.
  - panel/src/test/copy.test.ts: the U-55 case and its exemption list are replaced by 'one time formatter'. It refuses LocalTime, formatDateTime, toLocale(Date|Time)String, toLocaleString with options or an undefined locale, and Intl.DateTimeFormat/RelativeTimeFormat outside src/lib/time.ts. Red today at connections/shared.ts:32, connections/state.ts:339, setup/key-step.tsx:74 and connections/feeds.ts:127.
  - Update the expectations in mcp/mcp.test.tsx:980, settings/settings.test.tsx (Sessions 'Signed in 2026-12-23 18:41 UTC'), lib/user-agent.test.ts, actions/actions.test.tsx, data/data.test.tsx and connections/*.test.tsx, because the requirement changed; give the reason in RUNLOG.
- **Accept:** infra/scripts/gate verify:task panel/src/lib/time.test.ts panel/src/copy.test.ts panel/src/test/copy.test.ts panel/src/settings/settings.test.tsx panel/src/actions/actions.test.tsx panel/src/data/data.test.tsx panel/src/mcp/mcp.test.tsx (panel lint, typecheck, test and budget, plus media:check and demo:names, which run because panel/src changed; mcp:parity runs because docs/panel/panel.md changed, with no parity row change: text and format only)

<a id="p2423"></a>
## P24.23 — Log lines, read-back and audit notes and provenance lines use the same time format.

**Goal:** No raw ISO 'T…Z' string or zone-less clock reaches the screen. The Logs viewer and engine-written text use the same UTC format as the rest of the panel, while agent and source text stays exactly as written. **Depends on:** ⛓P24.22. **Judge defects:** OPS-06, GROWTH-08, INDIE-05.

- **Design:**
  - Depends on the lib/time.ts module of the first task. Add `utcInText(text)`: string to string, replacing ISO-8601 instants (Z or ±hh:mm, optional seconds and fraction) with `utcText()` and leaving plain days ('2026-12-21') alone.
  - Apply it only to MIA-written text: action event details with actor `system` in actions/inbox-detail.tsx:313 and the partial-applied branch, actions/proposal-page.tsx:123 (`outcomeText`) and :604 (audit trail detail), and the backend U-03 provenance lines in data/data-page.tsx:138, :478 and :627. Never apply it to agent rationale, admin reject notes or source free text (S-08).
  - settings/logs-section.tsx:51: replace `record.time.slice(0, 19).replace('T', ' ')` with `<UtcTime value={record.time} seconds />`, so a line reads '2026-12-23 18:42:51 UTC INFO logger: message'.
  - setup/steps.ts:190-210 `demoWindowLabel` uses `utcDay`: 'Demo data: 2025-12-23 – 2026-12-22 (UTC)'. Update the quotes in docs/panel/panel.md and docs/product/public-readiness-setup-tasks.md.
  - The backend strings (backend/mia/actions/approval.py:562,614-633, manual.py:175-186, the provenance builder) stay unchanged: they are audit text that agents also read. panel/e2e/inbox-fixture.ts already matches the backend format and needs no change. Leave the 'warehouse generation N' wording in the provenance line to the J-18 microcopy owner.
- **Test (red first):**
  - panel/src/lib/time.test.ts `utcInText`: the mismatch note gives 'read-back at 2026-12-21 14:11 UTC: not applied (daily_budget)'; 'live state checked at 2026-12-21T14:11:00.5+03:00' gives '2026-12-21 11:11 UTC'; text with no instant is unchanged; Cyrillic and CJK neighbours survive; a bare day is untouched.
  - panel/src/settings/settings.test.tsx 'Logs show each record's time in UTC with seconds': '2026-12-23T18:42:51.123456Z' renders '2026-12-23 18:42:51 UTC INFO'. Red today: no 'UTC'.
  - panel/src/actions/actions.test.tsx: a failed action with the system mismatch note shows '2026-12-21 14:11 UTC' and no 'T14:11:00Z'; a rejected action whose admin note contains '2026-12-21T14:11:00Z' keeps that note verbatim.
  - panel/src/data/data.test.tsx: the freshness provenance line has no 'T..:..Z' instant, and the demo label is 'Demo data: 2025-12-23 – 2026-12-22 (UTC)'. Update the expectations in panel/src/setup/wizard.test.tsx and panel/src/home/home-page.test.tsx because the requirement changed.
- **Accept:** infra/scripts/gate verify:task panel/src/lib/time.test.ts panel/src/settings/settings.test.tsx panel/src/actions/actions.test.tsx panel/src/data/data.test.tsx panel/src/setup/wizard.test.tsx panel/src/home/home-page.test.tsx panel/src/copy.test.ts (panel lint, typecheck, test, budget and media:check; no backend change, so writes:guard is not triggered; parity: none, display only)

<a id="p2424"></a>
## P24.24 — Approvals: Pending lists only open changes and History only decided ones; counts match the banner; one state word; the off text is true.

**Goal:** A user opening /actions sees in Pending only what is still open (waiting, being sent, reconciling, apply-it-yourself) plus held memory edits. History shows only decided or ended ad changes. The chip counts agree with the 'Waiting for you' banner, a failed change reads 'Apply failed' in the list, the detail and the trail, and the master-switch callout neither contradicts the list nor sends the user to System & security. **Depends on:** —. **Judge defects:** INDIE-01, GROWTH-04, OPS-08, INDIE-03, OPS-09, GROWTH-11, INDIE-15, INDIE-04, GROWTH-05.

- **Design:**
  - panel/src/actions/inbox.ts:139: `inboxItems(proposals, held, view)` with `OPEN_STATUSES = {pending_approval, approved, dispatching, unknown, manual_required}`, mirroring backend/mia/actions/state_machine.py:17-27 (cite it in a comment). Open keeps ad actions in the set plus held edits; history keeps the other ad actions only.
  - panel/src/actions/actions-page.tsx:135-147: pass `view`. `decisionsText(ads, edits, inProgress)` (inbox.ts:178) adds "1 more change is being sent or checked." when listed approved, dispatching or unknown actions exist, so 'All N' equals the banner's total.
  - actions-page.tsx:81-104: the callout text depends on `pending_approval`. Count 0: "Your agent can't suggest changes and MIA sends nothing. Turn them on in Guardrails." Count above 0: "Your agent can't suggest new changes and MIA sends nothing. Changes suggested before you turned this off still wait here: you can reject them now and approve them after you turn changes on in Guardrails."
  - inbox-detail.tsx:278-283: "Ad account changes are off, so MIA sends nothing. Turn them on in Guardrails (Approvals > Guardrails) to approve this change." with the Guardrails link.
  - inbox.ts:78-82: failed/reconciled_failed always reads 'Apply failed'. inbox-detail.tsx:309-321 opens the read-back case with "MIA sent the change, but the value it read back differs."
  - docs/panel/panel.md:384: the tab rule (Pending = open, History = decided), the switch's real place, and 'Read-back mismatch' removed as a state word. No API change; R-MCP none. Re-render the stills (`pnpm -C panel readme-stills`), because media:check watches panel/src.
- **Test (red first):**
  - actions.test.tsx "Pending lists only open actions and History only decided ones; the chips match the banner": one proposal with pending, applied, rejected and unknown actions plus one held edit. Pending has 3 items, "All 3", and the banner "2 decisions wait for you: 1 ad change and 1 memory edit. 1 more change is being sent or checked." History has only the applied and rejected items and no 'Waiting for you'. An all-expired proposal appears only in History. Red first.
  - actions.test.tsx master-off cases: the count-0 and count>0 callout strings exactly. The pending detail has 'Approvals > Guardrails', a link to /actions/guardrails and no 'System & security'. Change the assertion at actions.test.tsx:1168 (it enshrined the wrong place) and record the reason in RUNLOG.
  - actions.test.tsx: a failed read-back item reads 'Apply failed' in the row, the detail badge and the trail, and its detail contains 'the value it read back differs'. Update the STATES entry for 'Read-back mismatch' and open open-state items under Pending in the 'renders each state' case, with the reason in RUNLOG.
- **Accept:** `infra/scripts/gate verify:task panel/src/actions/actions.test.tsx` PASS (includes the panel lint, typecheck, test and budget; media:check after `pnpm -C panel readme-stills`; mcp:parity, because docs/panel/panel.md changes).

<a id="p2425"></a>
## P24.25 — Approvals speaks one vocabulary: money with its currency, one set of state words, one name for the agent's text.

**Goal:** Every budget or bid value on /actions, /actions/<id> and /review/<link> reads like "40.00 USD", buttons included ("Keep 40.00 USD" / "Apply 45.00 USD"). A status has one word everywhere ('Waiting for you', not 'Waiting for approval'). The agent's text is always 'The agent's account'. A guardrail line reads "Max budget increase per change: 12.5% (limit 50%) · within the limit". The diff shows "Status: Active → Paused" instead of status ENABLE → DISABLE. Engine details read as sentences. **Depends on:** ⛓P24.24. **Judge defects:** INDIE-02, GROWTH-02, GROWTH-12, INDIE-13, GROWTH-16, GROWTH-13, INDIE-19.

- **Design:**
  - panel/src/actions/shared.ts: `actionCurrency(action)` (before.currency, else params.currency, else null; currency is in every budget plan's touched fields, connectors/*/writes.py). `MONEY_FIELDS` (verify against the connectors). `fieldValueText(field, value, currency)`. `fieldLabel(field)`. `statusValueText` (ENABLE/ENABLED/ACTIVE → Active, DISABLE/PAUSED → Paused). It appends source-reported codes only and computes nothing (U-01).
  - Apply them in ValuesTable, the DecisionBar labels and the dialog title (inbox-detail.tsx:210-256, 421-422, 459-472), DiffTable and the ApproveAll line (proposal-page.tsx:132-171, 522-525) and StackedDiff (review-page.tsx:124-149).
  - `statusLabel(s)` returns `adState(s).word`, and `StatusBadge` uses `adState` (status-badge.tsx, shared.ts:39-59). The reject submit is 'Reject this change' in the inbox sheet, on the review page (review-page.tsx:375) and in the proposal page RejectForm (proposal-page.tsx:111), with the aria-labels kept.
  - Use the heading 'The agent's account' and the subtitle "Written by <agent>; not checked by MIA. Check it against the change above." at inbox-detail.tsx:500 and 594, proposal-page.tsx:567 and review-page.tsx:321 (panel-design.md:118). Update the docs/assets/media.json:532 alt.
  - Move LIMIT_LABELS (write-settings.tsx:338-345) to shared.ts as RULE_LABELS, add the ceiling, account and hourly rules (guardrails.py:587-732), and map result 'pass' to 'within the limit' in `Guardrails` (proposal-page.tsx:173-191).
  - inbox.ts `engineDetailText(detail, platform)` maps approval.py's fixed prefixes ('sent, but the read-back failed (X)', 'outcome unknown, not retried: X', 'the platform refused it: X', 'read-back at <iso>: …' with LocalTime) to sentences. Unknown details are quoted after 'What MIA recorded:'. Use it in every StateExplanation branch (inbox-detail.tsx:258-367) and for the failed outcome on the review page.
  - Fix the fixtures to the real shapes: human-pages.spec.ts:90-98 (params {amount, currency}, a plain-decimal diff, before.currency, the rule budget_increase_per_action, the mismatch detail in the engine's format); inbox-fixture.ts before/params currency. R-MCP none. Re-render the stills.
- **Test (red first):**
  - actions.test.tsx: EUR money in the Values table, the buttons 'Keep 40.00 EUR'/'Apply 45.00 EUR' and the dialog 'Apply 45.00 EUR?'; no currency on a status diff; no 'undefined' without a currency. The proposal page DiffTable shows '45.00 EUR'. Red first.
  - actions.test.tsx: the proposal page badge reads 'Waiting for you' (no 'Waiting for approval'); a stale change reads 'Blocked' on both pages; all agent-text headings are 'The agent's account' (update :468, reason in RUNLOG).
  - actions.test.tsx: a budget_increase_per_action check renders 'Max budget increase per change: 12.5% (limit 50%) · within the limit'; an ENABLE→DISABLE row reads 'Status', 'Active', 'Paused'; an unknown detail 'sent, but the read-back failed (TimeoutError)' reads 'MIA sent it, but reading the result back from Google Ads failed (TimeoutError).'
  - review-page.test.tsx: 'Now 30.00 USD'/'After 45.00 USD' from before.currency with a plain diff; the meta line reads 'Waiting for you'; the reject submit is 'Reject this change'; the heading is 'The agent's account'. Update e2e/human-pages.spec.ts:384 accordingly.
- **Accept:** `infra/scripts/gate verify:task panel/src/actions/actions.test.tsx panel/src/review/review-page.test.tsx` PASS, plus the human-pages e2e spec green and media:check after `pnpm -C panel readme-stills`.

<a id="p2426"></a>
## P24.26 — Every ad change is named by its synced campaign; the suggestion page title and trail read in words.

**Goal:** The inbox list and detail, the proposal review, the review page and Home's Needs you show "Mossy Riddle android sea" (or "Ad set 1202… in Mossy Riddle android sea") with "campaign 40417736201" small beneath it. The proposal page is titled with the change ("Pause or resume a campaign on Mossy Riddle android sea"), the breadcrumb no longer shows the proposal id, and the audit trail reads "Action 1 · Waiting for you · Capture laptop", with ids and raw statuses inside a collapsed 'Technical details'. **Depends on:** ⛓P24.25. Kritik yol. **Judge defects:** GROWTH-03, INDIE-17, GROWTH-13.

- **Design:**
  - Backend: `ProposalService._summary` (backend/mia/actions/proposals.py:815-824) adds `connection_id` and `campaign_id` per action. `ActionBrief` (backend/mia/panel_api/actions.py:157-162) declares them. Regenerate panel/openapi.json (`cd backend && uv run python -m mia.panel_api.openapi ../panel/openapi.json`) and panel/src/api/schema.ts.
  - `actions_list` (backend/mia/mcp/action_tools.py:1140) returns the same summary. Regenerate docs/mcp/tool-schemas.md, note the fields in docs/mcp/tools.md and update the panel-parity row for GET /api/actions. U-09: still project-scoped.
  - Panel: move `entityName`/`ENTITY_WORDS` (write-settings.tsx:435-449) to shared.ts. Add a `useCampaignNames()` hook over `useWriteSettings()` (accounts[].campaigns per connection_id, manage/guardrails.py:98) and `entityLabel(entity, campaignId, connectionId, names)`, which falls back to 'Campaign <id>'. Names are untrusted source text: plain, wrapped, never cut (S-08, J-17).
  - Use it in actions-page.tsx:40-43, inbox-detail.tsx:445-447, proposal-page.tsx:409-424 and 522, review-page.tsx:295-302 and panel/src/home/needs-you.ts:108.
  - proposal-page.tsx:549-551: the h1 is `${actionLabel} on ${entityLabel}` for one action and 'N suggested changes for <project>' for several. nav.ts:162 crumb: 'Suggested change'. Card heading: 'Action N: <actionLabel>'. Audit trail (598-606): one line per event using adState(...).word, actorName and LocalTime, with the raw rows in `<details><summary>Technical details</summary>`.
  - inbox-detail.tsx:467 note: "You approve on the full review, where MIA checks the guardrails again and asks for your password when needed." Re-render the stills.
- **Test (red first):**
  - backend/tests/unit/test_panel_actions_api.py: listActions actions carry the stored connection_id and campaign_id. The actions_list tool test: same fields, still project-scoped. Red first.
  - actions.test.tsx: a synced name on conn-a shows in the list row and the detail h2 with a muted 'campaign c1'. Two connections sharing campaign id c1 each show their own name. With no sync: 'Campaign c1'. An ad-set entity shows 'Ad set … in <name>'.
  - actions.test.tsx: the proposal h1 is 'Pause or resume a campaign on Mossy Riddle android sea' with no 'prop_'. A two-action proposal reads '2 suggested changes for Alpha'. The audit trail shows 'Action 1 · Waiting for you · <agent>' and no 'pending_approval' or 'token:' outside Technical details.
  - Update the crumb expectations in panel/src/shell/shell.test.tsx:246, panel/src/router.test.tsx:105, panel/e2e/navigation.spec.ts:326 and actions.test.tsx:582 to 'Suggested change' (reason in RUNLOG). review-page.test.tsx: the campaign name shows on the phone page.
- **Accept:** `infra/scripts/gate verify:task backend/tests/unit/test_panel_actions_api.py backend/tests/unit/test_action_proposals.py panel/src/actions/actions.test.tsx panel/src/review/review-page.test.tsx panel/src/shell/shell.test.tsx panel/src/router.test.tsx` PASS, with writes:guard, writes:recovery, mcp:parity, mcp:conformance, mcp:budget, isolation:test and panel:security green, and media:check after `pnpm -C panel readme-stills`.

<a id="p2427"></a>
## P24.27 — The reject sheet and the review outcome pages restate the change they decide on.

**Goal:** The reject sheet opens with "Daily budget 40.00 USD → 45.00 USD on Mossy Riddle android sea (Google Ads)" (a memory edit: its title). The review page's outcome screen, after 'Approved and applied' or 'Rejected', restates the field, before and after values with currency, account and campaign, plus 'MIA read it back from <platform> and it matches' or the reason, instead of repeating 'Applied'/'Rejected'. **Depends on:** ⛓P24.25, ⛓P24.26. **Judge defects:** GROWTH-14, INDIE-21, GROWTH-15.

- **Design:**
  - inbox-detail.tsx:98-125: `RejectSheet` takes `summary: string`, rendered first in SheetDescription. Callers: inbox-detail.tsx:489-496 (ad summary from the diff via fieldValueText and entityLabel), 636-643 (`memoryTitle(held)`) and review-page.tsx:373-383.
  - review-page.tsx:100-121 passes `form.data.action` and `project_name` into `Decided`. review-page.tsx:388-425 drops the `statusLabel(outcome.status)` line and shows the change line. Applied adds 'MIA read it back from <platform> and it matches' (the engine reports applied only when every changed field holds, approval.py:617; nothing derived, U-01). Rejected adds the reason words. Failed adds `engineDetailText(outcome.detail)`.
  - If the read-back task has landed, show the read-back value and time on the applied screen. No API change; R-MCP none.
- **Test (red first):**
  - actions.test.tsx: Keep on a pending budget change opens a sheet whose description contains 'Daily budget 40.00 USD → 45.00 USD on' and the campaign label. The memory sheet contains 'Edit to the note Overview'. Red first.
  - review-page.test.tsx: approved_and_applied shows the heading, a line with '30.00 USD → 45.00 USD' and the account name, and 'it matches'. No paragraph is just 'Applied'. Rejected with not_now shows the change line and 'Not now'. Failed shows the engine sentence.
- **Accept:** `infra/scripts/gate verify:task panel/src/actions/actions.test.tsx panel/src/review/review-page.test.tsx` PASS, plus the human-pages e2e spec green and media:check.

<a id="p2428"></a>
## P24.28 — MIA keeps the value it read back for every field of a sent change; Approvals shows each field's live value and outcome.

**Goal:** After an applied, partially applied, failed or reconciled change, the detail shows a 'Read back <time>' row with the live value of every field MIA checked (currency included) and an 'Outcome' row ('Applied' / 'Not applied'). A moved dependency (for example budget_resource) gets its own column, so the user sees what is live now and everything that was or would be sent. The current row that prints the proposed value as if it had been read back is removed. **Depends on:** ⛓P24.24, ⛓P24.25. Kritik yol. **Judge defects:** GROWTH-05, GROWTH-06.

- **Design:**
  - Migration 0045 (backend/migrations/versions): add a nullable `read_back` TEXT JSON column to `action_events` (backend/mia/state/schema.py:528-540). The store's status move accepts read_back.
  - backend/mia/actions/approval.py:613-633: `_verdict` returns `(status, note, read_back)`, where read_back is `{read_at, fields:[{field, expected, live, held}]}` over every `after` field via `changed_held` (manual.py:58-67). Write it in `_settle` (:608), `reconcile` (:685) and `verify_manual` (:645). The detail text stays byte-equal.
  - proposals.py:874-884: events include read_back. `ActionEvent` in panel_api/actions.py declares it. Regenerate openapi.json and schema.ts. `actions_get` events carry it: regenerate tool-schemas.md and document it in docs/writes/approval-engine.md and docs/mcp/tools.md.
  - Invariants: the values are source-reported live values, so nothing is computed (U-01), and `held` is the engine's existing equality check. They are platform data, shown as plain text (S-08). Project-scoped as before (U-09). No write path changes (U-02, S-05 read-back before 'applied' stays).
  - panel/src/actions/inbox-detail.tsx:210-256: ValuesTable columns are the union of the diff fields and read_back.fields. It adds the rows 'Read back <LocalTime read_at>' (live values via fieldValueText) and 'Outcome'. It drops the fake `d.after` row. Events without read_back show "MIA did not keep the value it read back for this change."
  - panel/e2e/inbox-fixture.ts: replace the synthetic details (:25 stale, :78 'applied status') with real engine strings and read_back values consistent with each diff. Re-render the stills.
- **Test (red first):**
  - backend/tests/unit/test_approval_service.py: mismatch → read_back fields [{daily_budget, expected '45.00', live '42.00', held false}] plus read_at, with the detail unchanged. Applied → all held. A moved budget_resource case → budget_resource held false. The reconcile and verify_manual paths store read_back. Red first.
  - backend/tests/gates/test_migrations.py: 0045 upgrade and downgrade; old rows read NULL.
  - backend/tests/unit/test_panel_actions_api.py: getProposalReview events carry read_back. The actions_get tool output carries it (mcp conformance schema).
  - actions.test.tsx: a mismatch shows 'Read back' '42.00 USD' and 'Not applied'. A partial change shows both fields with their outcomes. Applied shows the live value, not after. An old event without read_back shows the fallback sentence.
- **Accept:** `infra/scripts/gate verify:task backend/tests/unit/test_approval_service.py backend/tests/gates/test_migrations.py backend/tests/unit/test_panel_actions_api.py panel/src/actions/actions.test.tsx` PASS, with writes:guard, writes:recovery, migrations:test, mcp:parity, mcp:conformance, mcp:budget, isolation:test, oauth:test (schema change) and panel:security green, and media:check after `pnpm -C panel readme-stills`.

<a id="p2429"></a>
## P24.29 — The approval trail names when each table the agent read was last pulled.

**Goal:** A reviewer deciding on an ad change sees in words how fresh the data behind it was ("last pulled Dec 22, 3:00 AM when proposed"), in the Approvals inbox and on the single-use review page, without reading a JSON dump. MIA computes nothing and flags no age threshold. **Depends on:** ⛓P24.26. Kritik yol. **Judge defects:** GROWTH-01.

- **Design:**
  - backend/mia/mcp/action_tools.py `_evidence_run.run` (:697-706): also store `table_pulls: [{table, last_pull (ISO UTC or null), state}]` from `result.detail.tables`.
  - backend/mia/panel_api/actions.py: new `TablePull` body and `ProposalReview.read_table_pulls` built next to `read_tables` (:347-355), keeping reading order and the newest last_pull per table; old snapshots give last_pull null. Same in backend/mia/panel_api/review_page.py (:96, :182).
  - Regenerate panel/openapi.json (`uv run python -m mia.panel_api.openapi ../panel/openapi.json`) and panel/src/api/schema.d.ts.
  - panel/src/actions/inbox-detail.tsx:380-386 and panel/src/review/review-page.tsx:168-172: "It read <table> (last pulled <LocalTime> when proposed), <table> (no pull yet)"; "(no source bound)" for state not_bound; names only for old proposals.
  - docs/mcp/panel-parity.md getProposalReview and review page rows; docs/mcp/tools.md `actions_get` evidence item `table_pulls`.
- **Test (red first):**
  - backend/tests/unit/test_panel_actions_api.py: read_table_pulls holds the table's last_pull 2026-12-22T03:00:00+00:00 for a proposal whose evidence read it; an old snapshot without table_pulls returns last_pull null (red today: field missing).
  - Action-tools unit test (backend/tests/unit/test_mcp_action_tools*.py): the stored evidence snapshot carries table_pulls and `actions_get` serves it.
  - panel/src/actions/actions.test.tsx and panel/src/review/review-page.test.tsx: the Trail contains "last pulled" with <time dateTime="2026-12-22T03:00:00Z">; an old proposal still reads "It read <names>".
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_panel_actions_api.py panel/src/actions/actions.test.tsx panel/src/review/review-page.test.tsx PASS; infra/scripts/gate mcp:parity, infra/scripts/gate mcp:conformance, infra/scripts/gate panel:security, infra/scripts/gate writes:guard, infra/scripts/gate metrics:guard PASS.

<a id="p2430"></a>
## P24.30 — A project-only connection binds the parts its key reaches after a passed test; its page never contradicts itself.

**Goal:** A RevenueCat (or any project-only, bound-selector) key connected from the panel or over MCP is pulled right after its test passes. If binding could not happen, the connection page says why and offers the one fix, so it never contradicts "Waits for a project to be assigned". **Depends on:** —. Kritik yol. **Judge defects:** INDIE-06, OPS-12.

- **Design:**
  - New `bind_owned_parts(engine, connector, connection, credential, now)` in backend/mia/manage/bindings.py: only for `connection.level == "project"` with `owner_project_id` and a connector `bound_selector`; runs `connector.discover` under CALL_TIMEOUT_SECONDS with REDACTOR on labels; `store.bind(owner, connection_id, selector, value, method="auto")` for each discovered part of that selector type that no project holds; returns the parts it bound; a discovery failure is swallowed (logged redacted) and leaves the P11.51 wait.
  - Call it after a passed test and before `plan_first_sync` in backend/mia/manage/connections.py:258 (run_connection_test: panel Test, MCP connection_test, credential page) and in backend/mia/panel_api/sources.py:423 (Test and save); outbound only through the connector (T-07, U-05).
  - Panel fallback, panel/src/connections/connection-page.tsx:379-394: show the project-only "Belongs to … nothing to assign" text only when `connection.sync.waiting_for !== "binding"`; otherwise show "Nothing syncs yet: the <source> project this key reads isn't marked for <owner> yet." and a primary "Find and add" button that runs discovery and lists parts with "Add to <owner>" (POST /api/projects/{owner}/bindings).
  - Capture walk (panel/e2e/capture.spec.ts walkSetup): mark the faked rc_project through Manage RevenueCat → Find apps and campaigns → "Add to Snap Notes", so captures show a reachable state.
  - Docs: docs/panel/panel.md connection detail, docs/connectors/revenuecat.md (a project-only key binds its projects on a passed test), docs/mcp/panel-parity.md notes of testAndSaveSourceConnection, testConnection and getConnection, docs/mcp/tools.md connection_test/connection_create, instructions guide.
- **Test (red first):**
  - backend/tests/unit/test_project_only_binding.py: Test and save of a RevenueCat key (fake discover → proj1a2b3c4d) creates an auto rc_project binding to the owner, and GET /api/connections/{id} has sync.waiting_for null (red today).
  - Same file: POST /api/connections/{id}/test binds too; discovery TransientError keeps the test ok and waiting_for "binding"; a part bound to another project stays there (U-09); an account-level GA4 connection gets no auto binding.
  - panel/src/connections/connections.test.tsx: project-level connection with waiting_for "binding" and no bindings never shows "so there is nothing to assign", shows "Find and add", and "Add to Snap Notes" posts the binding to the owner project.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_project_only_binding.py panel/src/connections/connections.test.tsx PASS; infra/scripts/gate mcp:parity, infra/scripts/gate panel:security, infra/scripts/gate isolation:test, infra/scripts/gate egress:test PASS.

<a id="p2431"></a>
## P24.31 — The connection page tells the last successful sync from the last attempt and shows open sync errors first.

**Goal:** Someone opening a red connection sees first whether it works now and since when it has been broken. The failing feed is named, its Last sync column is visible, and one click leads to the error log. The capture harness no longer produces an impossible "No runs yet" state. **Depends on:** ⛓P24.22, ⛓P24.30. **Judge defects:** OPS-01, INDIE-07, INDIE-10, OPS-18.

- **Design:**
  - StatusSummary (connection-page.tsx:262-306): term "Last sync" → "Last successful sync" (value unchanged, P11.54); new "Last attempt" from recent_runs[0] (finished_at ?? started_at) with runStatusText ("12 min ago · Failed"), "None yet" when empty; `sm:grid-cols-5`.
  - FixIt (:1233-1246): both times through `<LocalTime>`, plus "Open since <oldest open error failed_at>"; no formatUtc plain date in the red box.
  - feedStatus (panel/src/connections/feeds.ts:200-212) takes the stream's open errors and appends " · 1 open sync error (Missing-day refill)" / "N open sync errors"; never "Failed" when the feed's own pull succeeded.
  - Data feeds Status cell (:1007) gets `whitespace-normal break-words`, so Last sync and Schedule stay inside the table at 1440 px.
  - Move `<HistoryImport>` (:194) from the header to just before `<StreamsSection>`, so Sync errors sit right under the status strip.
  - Under the open errors: link "Server logs (errors)" to `/settings/logs?level=ERROR`; settingsLogsRoute (panel/src/router.tsx:432) gets a validated `level` search param that LogsSection uses as its initial level.
  - Capture fixture panel/e2e/readiness.ts `mirror()`: with readiness "available", recent_runs gets one done pull per enabled feed at clock-12 min, plus one failed run per open fake error (newest first, at most 10); syncOf clears waiting_for and waiting_part for available and running.
  - Rows per run stay with open P24.18; docs/panel/panel.md connection detail updated.
- **Test (red first):**
  - panel/src/connections/connections.test.tsx: terms "Last successful sync" and "Last attempt" ("30 min ago · Failed" from a failed run 30 min ago; "None yet" with no runs).
  - Same file: Fix it group holds two <time> elements (13:30Z failure, 13:48Z success) and "Open since", and no plain "UTC" date; the Customers feed status reads "Synced · 1 open sync error (Missing-day refill)", and a resolved one reads "Synced".
  - Same file: the "Sync errors" region precedes the "History import" section in document order; a 160-character not_scheduled reason cell has whitespace-normal; link "Server logs (errors)" has href /settings/logs?level=ERROR.
  - panel/src/settings/settings.test.tsx: /settings/logs?level=ERROR selects ERROR and requests level ERROR.
  - panel/src/test/capture-readiness.test.ts: mirror() with readiness available and fake errors gives non-empty recent_runs whose first entry is the newest failed run, and sync.waiting_for null (red today).
- **Accept:** infra/scripts/gate verify:task panel/src/connections/connections.test.tsx panel/src/settings/settings.test.tsx panel/src/test/capture-readiness.test.ts PASS; infra/scripts/gate lang:check PASS.

<a id="p2432"></a>
## P24.32 — Demo connections read "Sample data, never syncs", with sync, history and key controls off.

**Goal:** On a demo install, no screen claims that a demo feed synced or will sync, and no control suggests that a demo connection's sync can be changed. **Depends on:** ⛓P24.31. **Judge defects:** OPS-03, OPS-23.

- **Design:**
  - panel/src/data/data-page.tsx FreshnessPanel (:602-700): map groups to `connections.data` by connection_id; for `demo` show the "Demo data" badge and "Sample data, never syncs" under the heading; the Last complete sync cell reads "Sample data" (load time as title), Next sync reads "Never"; Covered through and Gaps unchanged.
  - panel/src/connections/connection-page.tsx: when `c.demo`, hide HistoryImportControls and SyncEveryControl and "Edit schedules", disable the "Sync <feed>" switches with aria-describedby on "Sample data never syncs, so these settings do nothing.", make Last successful sync read "Sample data", and have CredentialSection read "Demo connections run on sample data; no key can be saved." with no Add or Change credential (backend refuses it, mia/state/demo.py:82).
  - panel/src/connections/feeds.ts feedStatus: `demo` in its connection Pick; returns "Sample data, never syncs"; the per-feed Last sync cell reads "—".
  - docs/panel/panel.md: demo connection page and Freshness tab.
- **Test (red first):**
  - panel/src/data/data.test.tsx: a demo connection's freshness rows have no <time> in Last complete sync, show "Sample data" and Next sync "Never", and the group shows "Sample data, never syncs"; a real connection's row still shows its time (red today).
  - panel/src/connections/connections.test.tsx: a demo connection with history_depth_max 365 shows no "Pause history import", "Save depth", "Save interval", "Edit schedules" or "Add credential"; every "Sync <feed>" switch is disabled; every feed status reads "Sample data, never syncs"; expectAccessible passes (red today).
- **Accept:** infra/scripts/gate verify:task panel/src/data/data.test.tsx panel/src/connections/connections.test.tsx PASS; infra/scripts/gate metrics:guard PASS.

<a id="p2433"></a>
## P24.33 — Home's Freshness card names each source's data-through date and last good sync; the Connections badge counts what its row names.

**Goal:** The Home card called Freshness answers "how fresh" without a detour to Data. The sidebar badge, the Connections banner, the palette and Home show the same number with the same unit for unassigned items. **Depends on:** ⛓P24.22. **Judge defects:** INDIE-16, GROWTH-09, INDIE-20.

- **Design:**
  - panel/src/home/needs-you.ts projectFreshness (:276-302): cells carry `coveredThrough` (sync.covered_through) and `lastSuccess` (sync.incremental.last_success_at ?? last_sync_at) of the connection that decided the bucket.
  - panel/src/home/home-page.tsx (:264-291): each chip gets a muted line "Data through 2026-11-04 · last good sync 12 min ago" (UTC in title; "Data through —" when null; demo: "Sample data through <covered_through>"); footnote becomes "Fresh = the last sync worked. Stores report a day or more late."
  - panel/src/home/needs-you.ts:194-210: the unassigned row gets `count: items.length`, and its title comes from `unassignedText` (panel/src/projects/overview-state.ts:478) over the unassigned-only lists ("2 campaigns aren't in a project yet").
  - backend/mia/manage/activity.py:490: the memory event summary becomes verb-first with the note title ("confirmed Decisions (revision 1)", "edited …", "reverted …"); the Home row renders the admin actor as "You".
  - Docs: docs/panel/panel.md Home section (dates on the card; the unassigned row counts items); docs/mcp/tools.md activity_list example summary.
- **Test (red first):**
  - panel/src/home/needs-you.test.ts: projectFreshness yields coveredThrough "2026-11-04" and lastSuccess for a connection that has them; the worse of two same-source connections supplies the dates.
  - panel/src/home/needs-you.test.ts: two unassigned campaigns → title "2 campaigns aren't in a project yet", badges.connections 2, total 2; one campaign plus one store app → "1 campaign and 1 store app aren't in a project yet" and count 2 (red today: count 1, "items").
  - panel/src/home/home-page.test.tsx: the "<project> sources" list contains "Data through 2026-11-04"; the U-01 Home test still passes.
  - Backend activity test (backend/tests/unit/test_activity_api.py or the existing activity summary test): a memory approve event summary reads "confirmed decisions (revision 1)" and never "Memory approve of".
- **Accept:** infra/scripts/gate verify:task panel/src/home/needs-you.test.ts panel/src/home/home-page.test.tsx backend/tests/unit/test_activity_api.py PASS; infra/scripts/gate metrics:guard PASS; infra/scripts/gate mcp:parity PASS.

<a id="p2434"></a>
## P24.34 — A summary or empty line appears only after every read it summarises has loaded.

**Goal:** No page claims a healthy or empty state that MIA could not check: a calm line, status header or derived label is shown only when every input query has data, and a failed input is named. **Depends on:** —. **Judge defects:** INDIE-08, GROWTH-10, OPS-02.

- **Design:**
  - AttentionList (panel/src/projects/overview-parts.tsx:210-232) gains `unchecked: readonly string[]` and `pending: boolean`. While pending: no calm line. With unchecked and no items: a warning-icon line 'Not checked: approvals did not load.' (data-attention="unknown") replaces the green 'All good: nothing needs your attention.'. With items and unchecked: the same line under the list.
  - projects-list.tsx:104-112 passes unchecked from projects.isError ('projects'), actions.isError ('approvals') and unassigned.isError ('unassigned items'), and pending = actions.isPending || unassigned.isPending.
  - useHeldWrites (panel/src/api/queries.ts:296-329): when projects.isError, return unknown: true and push 'the project list' to failed. use-needs-you.ts:22-36 adds 'held memory edits (the project list did not load)', so Home never says 'Nothing needs you.' then.
  - Approvals (panel/src/actions/actions-page.tsx:166-172): no StatusHeader while memory.loading. When held reads failed or are unknown and nothing waits: tone 'attention', word 'Not checked', cause 'Held memory edits of <projects> did not load; no ad change waits.'. The existing warning Alert at :174-181 stays.
  - Data > Freshness (panel/src/data/data-page.tsx:583-585, :614): pass connections.data as possibly undefined and label groups 'connection not loaded' instead of 'no connection' while it is undefined.
  - Audit: grep panel/src for calm strings ('All good', 'Nothing waits', 'Nothing needs you', 'No .* yet') and for '.data ?? []' feeding a summary. Fix any other site that renders before its query has data or ignores isError; record each site in the commit body.
  - U-01: only loaded or not-loaded states; no number is derived.
- **Test (red first):**
  - panel/src/projects/projects.test.tsx: /api/projects 500 means no 'All good: nothing needs your attention.', and 'Not checked: projects did not load.' is shown.
  - panel/src/projects/projects.test.tsx: /api/actions 500 means no 'All good', and 'Not checked: approvals did not load.' is shown. /api/actions pending means no calm line at all.
  - panel/src/projects/projects.test.tsx: everything loaded and empty still shows 'All good' (keeps overview.test.tsx:718 green).
  - panel/src/actions/actions.test.tsx: one project's /api/projects/{id}/memory/proposals 500, or /api/projects 500, means the StatusHeader never says 'Nothing waits'; it says 'Not checked'.
  - panel/src/home/home-page.test.tsx: /api/projects 500 with all else empty means the headline is not 'Nothing needs you.' and the Not loaded line names held memory edits.
- **Accept:** infra/scripts/gate verify:task PASS (panel lint, typecheck, full vitest including the files above, budget, lang:check, media:check). verify:task targets are pytest-only, so panel tests run as the panel lane. If media:check flags panel-home or panel-approvals stills, rebuild them. mcp:parity: none needed (no route change).

<a id="p2435"></a>
## P24.35 — The shell says when the MIA server cannot be reached.

**Goal:** An offline or unreachable server is reported once, at shell level, in plain words, and the panel keeps retrying; a server-side error (HTTP 5xx) is not reported as offline. **Depends on:** ⛓P24.34. **Judge defects:** OPS-17.

- **Design:**
  - New panel/src/shell/reachability.ts: an external store { unreachableSince: string | null } with markUnreachable() (keeps the first time) and markReachable(), plus a useReachability() hook via useSyncExternalStore.
  - panel/src/app.tsx:13: give the QueryClient a QueryCache and a MutationCache. onError marks unreachable only for `error instanceof TypeError` (openapi-fetch's network rejection). onSuccess marks reachable.
  - panel/src/shell/app-shell.tsx (between </header> and <main>, ~:186-189): ServerUnreachableBanner, role="status", warning tone. Text: 'Can't reach the MIA server since <formatUtc> UTC. The panel tries again every 30 seconds; what you see may be out of date.' Button 'Try now' runs queryClient.refetchQueries({ type: 'active' }). A 30 s interval does the same while shown.
  - panel/src/components/states.tsx: queryErrorText(error) maps a TypeError to 'The MIA server did not answer.'. Use it in QueryFallback (:204-212) and in projects-list.tsx:86-99's own ErrorStates.
  - panel/src/shell/freshness-pill.tsx:56-58: on connections.isError without data, render a muted link to /connections with a TriangleAlert icon, 'Connections: not loaded', data-freshness="unknown". Never render null on error.
  - U-05: same-origin refetch only, no new outbound call. Document the banner in docs/panel/panel.md (shell section).
- **Test (red first):**
  - panel/src/shell/shell.test.tsx: every /api read rejects with TypeError('Failed to fetch'): the banner 'Can't reach the MIA server' is shown and the pill reads 'Connections: not loaded'.
  - panel/src/shell/shell.test.tsx: after the fetch recovers and 'Try now' is clicked, the banner is gone and the normal pill is back.
  - panel/src/shell/shell.test.tsx: one route answers 500 and the others succeed: no banner.
  - panel/src/components/states.test.tsx: QueryFallback with a TypeError shows 'The MIA server did not answer.' and not 'Failed to fetch'.
- **Accept:** infra/scripts/gate verify:task PASS (panel lint, typecheck, vitest, budget under the ADR-0063 limits, lang:check, docs:check for panel.md). mcp:parity: none needed (client-side only).

<a id="p2436"></a>
## P24.36 — The setup stepper numbers the agent path and the by-hand path separately.

**Goal:** The setup page's numbers follow the order the human sees, and status icons never wrap above their text. **Depends on:** —. **Judge defects:** INDIE-12, OPS-15.

- **Design:**
  - Keep the internal ?step= ids 1-9 (URLs, resumeStep, finish-later, tests). In panel/src/setup/steps.ts add AGENT_PATH = [1,2,3,4,8,9], HAND_PATH = [5,6,7] and stepLabel(step) → { number, of, path }.
  - StepperItem (panel/src/setup/wizard.tsx:121-160): the circle shows the agent-path position (Welcome 1 to Done 6). By-hand items show a dot and no digit, with sr-only '(instead of step 4)'. Completed ticks and dashes are unchanged.
  - Header (wizard.tsx:1447): 'MIA setup · Step n of 6' on the agent path, 'MIA setup · Set up by hand · n of 3' on steps 5-7.
  - The Projects resume label (panel/src/projects/overview-state.ts:311) uses stepLabel too ('Setup wizard: step 5 of 6, Connect your agent').
  - AgentStepRow (wizard.tsx:537-563): li 'flex items-start gap-2' with no flex-wrap. Icon 'mt-1 shrink-0', text span 'min-w-0 flex-1'. Apply the same change to SetupChecklist rows (panel/src/projects/overview-parts.tsx:171), with the FixLink inside the text flow.
  - Update docs/panel/panel.md#setup-wizard-first-launch and the panel/e2e/wizard.spec.ts:18 selector.
- **Test (red first):**
  - panel/src/setup/wizard.test.tsx: on ?step=4 the stepper circles read 1,2,3,4,5,6 in order Welcome to Done, and the by-hand items contain no digit.
  - panel/src/setup/wizard.test.tsx: ?step=8 header is 'MIA setup · Step 5 of 6'; ?step=5 header is 'MIA setup · Set up by hand · 1 of 3'.
  - panel/src/setup/wizard.test.tsx: each [data-agent-step] li lacks flex-wrap and its icon has shrink-0.
  - Changed expectations (requirement changed, say so in RUNLOG): wizard.test.tsx:1475 and overview.test.tsx:317 'Setup wizard: step 7 of 9, GitHub' become the new label.
- **Accept:** infra/scripts/gate verify:task PASS (panel lint, typecheck, vitest, budget, lang:check, docs:check, mcp:parity because docs/panel/panel.md changed, media:check). mcp:parity: no row change (no route or step id change).

<a id="p2437"></a>
## P24.37 — The expired reveal link, the Activity quote author and Home's theme at phone width.

**Goal:** Three small consistency faults are fixed. The reveal page uses the shared single-use-link pattern. Activity's untrusted text boxes say who wrote the text. The System theme follows the OS on shell pages below 1024 px too. **Depends on:** —. **Judge defects:** INDIE-18, OPS-20, GROWTH-17, OPS-21, INDIE-11, GROWTH-18.

- **Design:**
  - Reveal (panel/src/reveal/reveal-page.tsx:78-96): the queryFn throws linkFailure(response.status, errorMessage(error, GONE)) (panel/src/components/human-link.ts:99). Call useSessionEndedQuery(form.error). On LinkGoneError render <LinkGone kind={goneKind(linkId, null)} headingId="reveal-gone"/> (human-page.tsx:144). A POST 404 switches to the same page. markLinkUsed(linkId) on success, before ShownOnce. Optionally use HumanSignIn for the signed-out branch (:54-73). 409 stays an ErrorState. U-08 unchanged.
  - Activity (panel/src/activity/activity-page.tsx:126-128): add detailLabel(event). 'pull' → 'Error the source returned'. 'token' → 'Token name you typed'. actor_kind 'agent' → `Written by the agent ${event.actor}`. 'admin' → 'Written by you (Admin)'. 'mia' → 'Recorded by MIA; it may quote the source or ad platform'. The text stays in the dashed untrusted frame as plain text (S-08).
  - Theme (panel/src/theme/theme.ts:51-63): move the prefers-color-scheme listener into followSystemTheme(), called once from panel/src/main.tsx after applyTheme(). It applies readPreference() on a matchMedia change and on a 'storage' event for THEME_STORAGE_KEY. useThemePreference no longer registers its own listener.
  - Harness note (not repo): remove the .catch on the data-theme check in .ceo/walkthrough/.../scripts/extra.spec.ts:24 and recapture 015.
- **Test (red first):**
  - panel/src/reveal/reveal-page.test.tsx: a signed-in GET 404 gives heading 'This link has expired or was already used', with no 'Retry' and no 'Couldn't load the request'.
  - panel/src/reveal/reveal-page.test.tsx: after the token is created, the same link with a 404 shows 'This link was already used'. A POST 404 shows the gone heading.
  - panel/src/activity/activity-page.test.tsx: an agent memory event from 'Claude Code' gives 'Written by the agent Claude Code'. An admin reject gives 'Written by you (Admin)'. A failed pull gives 'Error the source returned'. An actor '<b>x</b>' renders literally. The old generic label is absent.
  - panel/src/theme/theme.test.tsx: with a mobile matchMedia, the sidebar closed and no stored preference, a dark-scheme change event sets html data-theme 'dark' and a light event sets 'light'. With a stored 'light', a dark event leaves 'light'.
- **Accept:** infra/scripts/gate verify:task PASS (panel lint, typecheck, vitest, budget, lang:check, media:check). mcp:parity: none needed (no route or tool change; activity_list already returns actor_kind).

<a id="p2438"></a>
## P24.38 — Settings uses one term for two-factor sign-in and one place for sessions; Home gets a System line.

**Goal:** No two settings tabs or cards show the same thing under different names. The key warning only warns while action is needed. Home says when a system item needs a look. **Depends on:** —. Kritik yol. **Judge defects:** INDIE-14, OPS-07, OPS-11, OPS-19.

- **Design:**
  - panel/src/shell/nav.ts:90: label 'Security' → 'Password & sign-in' (path /settings/security unchanged).
  - panel/src/settings/system-page.tsx:240-257: 'Two-step sign-in' → 'Two-factor sign-in'; links 'Set up two-factor sign-in' / 'Manage two-factor sign-in'; fix the comments at line 37 and router.tsx:403; panel/src/admin-setup/admin-setup-page.tsx:25 → 'Step 2 of 4: Two-factor sign-in'.
  - system-page.tsx:110-115: replace <SessionsList showAgent /> with a summary ('1 signed-in browser: Chrome on Windows (this browser)' / 'N signed-in browsers') and a 'Manage sessions' link to /settings/security; settings-page.tsx:74 renders <SessionsList showAgent /> as the only full list.
  - Export keyState (system-page.tsx:171) for reuse. backups-section.tsx:42-50: neutral note 'Backups don't include your encryption key. Your copy was confirmed <time>.' when downloaded_at is set; 'You supplied this key; keep your copy safe.' when generated is false; keep the warning Alert with KEY_LOSS_LINE otherwise.
  - home-page.tsx HomeConsole: a SystemLine from useSettings + useSetupState only (no doctor). Items: 'two-factor sign-in is off', 'the encryption key has no confirmed copy', 'no local backup yet', 'the newest local backup is older than 2 days' (BACKUP_LATE_HOURS = 48). Heading 'System: <n> to check' with the link 'Open System & security'. Not counted in Needs you or the badges; nothing renders when all items are fine or a read is pending or failed.
  - backend/mia/mcp/human_tools.py:107-108 and setup_tools.py:104: 'Settings > Security' → 'Settings > Password & sign-in'. Update the Screen column of docs/mcp/panel-parity.md:47-52 and the Settings and Home sections of docs/panel/panel.md.
- **Test (red first):**
  - panel/src/settings/system-page.test.tsx: no /two-step/i text; heading 'Two-factor sign-in'; Sessions summary '1 signed-in browser' with a 'Manage sessions' link to /settings/security; no data-user-agent element.
  - panel/src/settings/settings.test.tsx: a nav link 'Password & sign-in' and none named 'Security'; that page's session list has data-user-agent; Backups with downloaded_at set has no warning-variant alert and shows 'Your copy was confirmed'; downloaded_at null keeps the warning with KEY_LOSS_LINE; generated false says 'You supplied this key'.
  - panel/src/admin-setup/admin-setup-page.test.tsx: step 2 label 'Two-factor sign-in'.
  - panel/src/home/home-page.test.tsx: totp off and no backups give 'System: 2 to check' with both items and a link to /settings/system; all fine gives no row; a 3-day-old backup gives 'older than 2 days'; the Needs you headline count is unchanged; a failed settings read gives no row.
  - backend/tests/unit/test_mcp_human_step_link.py: step=security label contains 'Password & sign-in'.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_mcp_human_step_link.py (also runs the panel lint/typecheck/test steps, mcp:conformance, mcp:budget, mcp:parity, writes:guard, isolation:test and media:check, which the changed paths trigger)

<a id="p2439"></a>
## P24.39 — The Backups page tells the real schedule and the next backup time and has Back up now.

**Goal:** The backup copy matches the real schedule (daily_backup: at start, then once the newest is 24 h old, checked hourly), and a human can start a backup from the panel without asking the agent. **Depends on:** ⛓P24.38. Kritik yol. **Judge defects:** OPS-10.

- **Design:**
  - backend/mia/manage/settings.py:104-110 BackupSettings: add schedule: Literal['daily','off'] (off when create_app(scheduler=False)) and next_after: str | None (newest modified_at + 24 h in UTC from the daily_backup interval constant; null with no backup or schedule off).
  - backend/mia/app.py:698: put the BackupJobs instance on app.state and share it with the MCP OpsToolService. New route POST /api/settings/backups/run (operationId runBackup, require_session + CSRF) in backend/mia/panel_api/settings.py returns the BackupRequest from BackupJobs (once per generation, like backup_create).
  - panel/src/settings/backups-section.tsx:77-83: empty state 'MIA backs up once a day; the first backup runs when the service starts.' (remove 'Or save a schedule above…'). Add 'Next local backup: after <LocalTime next_after>', 'within the hour' when null with schedule daily, and 'Automatic backups are off on this server' when off. Add a 'Back up now' button that shows 'Backup queued', 'Done: <file>' or the error, then invalidates settings.
  - panel/src/settings/system-page.tsx:133: 'MIA takes a local backup once a day; the first runs when the service starts.'
  - Docs: a parity row for POST /api/settings/backups/run covered by backup_create (admin, all-projects); the getSettings and settings_get notes mention schedule and next_after; docs/mcp/tools.md, docs/operations/backup-restore.md and docs/panel/panel.md; regenerate panel/openapi.json.
- **Test (red first):**
  - backend/tests/unit/test_settings_api.py: a file with mtime T gives next_after T+24h ('Z' form) and schedule 'daily'; no file gives null; scheduler=False gives schedule 'off'; POST /api/settings/backups/run gets 401 without a session and 403 without CSRF, then queued true, then queued false for the same generation.
  - backend/tests/unit/test_mcp_settings_tools.py: settings_get.backups.next_after and schedule equal the panel body.
  - panel/src/settings/settings.test.tsx: no 'save a schedule' text; 'Next local backup: after' renders; the 'Back up now' click POSTs /api/settings/backups/run and shows 'Backup queued'; schedule off shows 'Automatic backups are off'.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_settings_api.py backend/tests/unit/test_mcp_settings_tools.py backend/tests/unit/test_backup.py (plus the mcp:parity, panel:security, mcp:conformance and panel steps the changed paths trigger)

<a id="p2440"></a>
## P24.40 — The installation report carries its check time; the ports row leads with the panel's address.

**Goal:** The user and the agent know when the report was made, and the ports row says first how the panel is reached, without claiming a host exposure the doctor cannot see. **Depends on:** ⛓P24.38. Kritik yol. **Judge defects:** OPS-14, OPS-13.

- **Design:**
  - backend/mia/doctor.py:448 run_doctor(now=…): read the clock once and set Report.checked_at (ISO UTC Z); Report.json() and text() (doctor.py:89-101) include it.
  - backend/mia/manage/ops.py:99-105 DoctorReport and backend/mia/mcp/admin_tools.py:1792-1796 SystemDoctorResult: add checked_at: str.
  - doctor.py:419-438 check_ports: detail 'panel address <local_origin> (MIA_LOCAL_URL: loopback only on the host); in the container the service listens on <binds>:8790, as expected; remote access only through the HTTPS public URL'. Other ports go in their own sentence 'other listening ports in this container: …' with status INFO; OK when 8790 is the only listener.
  - panel/src/settings/system-page.tsx:334-341: add 'Checked <LocalTime value={report.checked_at} />' after the version line.
  - Docs: docs/operations/upgrade-diagnostics.md (report fields, ports wording) and the docs/mcp/tools.md system_doctor line; regenerate panel/openapi.json. Note in the spec: the capture harness runs on the host (panel/scripts/e2e-server.sh), so its ports row shows host listeners; that is not a product state.
- **Test (red first):**
  - backend/tests/unit/test_doctor.py: run_doctor with a fixed now gives json checked_at equal and text containing it; fake /proc with only 0.0.0.0:8790 gives ok and a detail starting 'panel address 127.0.0.1:8790' with no 'other listening ports'; adding :22 gives info and 'other listening ports in this container: 22'; MIA_LOCAL_URL=http://127.0.0.1:9000 is named first.
  - backend/tests/unit/test_panel_system.py: GET /api/system/doctor has checked_at.
  - backend/tests/unit/test_mcp_ops_tools.py: system_doctor structuredContent has checked_at.
  - panel/src/settings/system-page.test.tsx: 'Checked' with the fixture time; a refetch with a later checked_at changes the shown time.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_doctor.py backend/tests/unit/test_panel_system.py backend/tests/unit/test_mcp_ops_tools.py (plus the mcp:parity, mcp:conformance, mcp:budget, panel:security and panel steps)

<a id="p2441"></a>
## P24.41 — System & security shows the outbound hosts per source; `settings_get` returns the same list.

**Goal:** The U-05 allowlist is visible to the human, and the 'Open System & security' fix for an egress error lands on the card that explains it. **Depends on:** ⛓P24.40. Kritik yol. **Judge defects:** OPS-04.

- **Design:**
  - backend/mia/manage/settings.py: new outbound_sources(engine) → list[OutboundSource] {source, display_name, hosts (sorted spec.egress_domains from the connector registry), connections, last_pull_finished_at (newest finished pull job, UTC or null), on, refused: [{connection_id, at}] (newest failed pull with error_kind 'egress' and no later done pull)}. One row per source with at least one connection, plus 'ECB exchange rates (built-in)' and 'Update check' (hosts = UPDATE_EGRESS from connectors/base/releases.py:26, on = update_check.enabled, last = update_check.checked_at).
  - Add outbound to SettingsState (manage/settings.py:167-173), so GET /api/settings and settings_get (admin, all-projects token, U-09) serve it unchanged.
  - panel/src/settings/system-page.tsx: Section 'Outbound calls' (id 'outbound'). Intro 'MIA calls only these hosts. Every call goes through the source's allowlist; a call to any other host is blocked.' Table Source | Allowed hosts (mono) | Last pull finished | Blocked calls ('None', or 'Blocked <time>' with a link to /connections/<id>, warn tone and the word 'Host not allowed').
  - panel/src/connections/fix.ts:55: href '/settings/system#outbound'.
  - No call log is added. The card says 'Last pull finished', not 'last call' (MIA records jobs, not requests); counts and timestamps only (U-01).
  - Docs: the getSettings parity row note, docs/mcp/tools.md settings_get, the docs/panel/panel.md System & security section; regenerate panel/openapi.json.
- **Test (red first):**
  - backend/tests/unit/test_settings_api.py: an active RevenueCat connection with a done pull at T gives a row with hosts equal to sorted(spec.egress_domains), last_pull_finished_at T and refused []; an egress-failed newest pull gives refused [{connection_id, at}], cleared by a later done pull; the update-check row has ['api.github.com'] and the on flag; a source without connections has no row.
  - backend/tests/unit/test_mcp_settings_tools.py: settings_get.outbound equals the GET /api/settings outbound list.
  - panel/src/settings/system-page.test.tsx: region 'Outbound calls' lists 'api.revenuecat.com' and the 'Update check' row with 'api.github.com'; a refused row shows 'Blocked' and links to /connections/<id>.
  - panel connections fix test: the egress action href is '/settings/system#outbound'.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_settings_api.py backend/tests/unit/test_mcp_settings_tools.py backend/tests/gates/test_egress.py (plus the mcp:parity, mcp:conformance, mcp:budget, panel:security and panel steps)

<a id="p2442"></a>
## P24.42 — An access token can be created with an expiry from every create path.

**Goal:** A human or agent can issue a short-lived token through every create path, using the ttl TokenStore.create already supports. **Depends on:** —. Kritik yol. **Judge defects:** OPS-05.

- **Design:**
  - backend/mia/panel_api/agents.py:62-68 McpTokenRequest: expires_in_days: Literal[7,30,90,365] | None = None. create_mcp_token (agents.py:110-121) passes ttl=timedelta(days=N) to TokenStore.create (backend/mia/mcp/tokens.py:349).
  - backend/mia/mcp/admin_tools.py:1439 mcp_token_create: same argument, stored on the reveal link. backend/mia/panel_api/reveal_page.py RevealForm (line 66) and submit: show the asked expiry; the human may keep or shorten it (never lengthen it, never turn a limited one into never), like scopes.
  - backend/mia/cli.py:789 `mia mcp-token create --expires-in-days N` with the same choices.
  - panel/src/mcp/token-flow.tsx (step 3, near line 122): select 'Expires' with Never / In 7 days / In 30 days / In 90 days / In 1 year, hint 'A token that expires stops working on that date; make a new one then.' Default Never (assumption: the owner keeps setup tokens from silently expiring; record it in the spec).
  - panel/src/mcp/mcp-page.tsx:129-133: 'Expires <LocalTime>' plus ' (in N days)' when within 30 days; 'Never' stays for null.
  - Docs: createMcpToken, reveal page and `mia mcp-token create` parity notes; docs/mcp/tools.md mcp_token_create; docs/mcp/server.md token lifetime; regenerate panel/openapi.json.
- **Test (red first):**
  - backend agents API test (new or in test_mcp_tokens.py): expires_in_days 30 with a fixed clock T gives expires_at T+30d and the verifier refuses at T+30d; 0 or 400 gives 422; omitted gives null.
  - backend/tests/unit/test_mcp_token_admin_tools.py: mcp_token_create(expires_in_days=7) puts 7 days on the reveal form; a reveal submit with 30 or null after 7 was asked gives 422; 7 or shorter is accepted.
  - CLI test: `mia mcp-token create --expires-in-days 90` stores expires_at.
  - panel/src/mcp/mcp.test.tsx: choosing 'In 30 days' sends expires_in_days 30; the default sends none or null; a token expiring in 5 days lists '(in 5 days)'.
  - reveal page panel test: the asked expiry shows, and only equal or shorter choices are offered.
- **As built (2026-12-24):** the create form's Expires select defaults to Never; this is a recorded assumption (the owner keeps setup tokens from silently expiring), not an owner decision. The reveal page offers Never only when the agent asked for it. The `mcp_token_create` cases live in `backend/tests/unit/test_reveal_replacement.py` (over the MCP wire, with the reveal page).
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_mcp_tokens.py backend/tests/unit/test_mcp_token_admin_tools.py backend/tests/unit/test_reveal_replacement.py (plus the mcp:parity, mcp:conformance, mcp:budget, isolation:test, panel:security and panel steps)

<a id="p2443"></a>
## P24.43 — Guardrails, the source catalog and the demo agree on which ad platforms this version writes to.

**Goal:** The catalog, Guardrails and Approvals tell one story: in this version, real Google Ads and Apple Ads can be connected and written to, Meta Ads and TikTok Ads cannot, and the demo's Meta and TikTok changes go to MIA's in-process sandbox. **Depends on:** —. Kritik yol. **Judge defects:** GROWTH-07.

- **Design:**
  - backend/mia/manage/guardrails.py:102-106 PlatformSettings: add connectable: bool (syncs_on_schedule of the platform's registry connector, connectors/base/card.py:37) and demo: bool (every account of the platform is a demo connection, the DemoSandbox.handles rule). Set them in write_settings (guardrails.py:331-336).
  - backend/mia/mcp/action_tools.py:401-405 GuardrailPlatform: the same two fields, so guardrails_get matches getWriteSettings.
  - panel/src/actions/write-settings.tsx:276-289: no accounts and !connectable gives '<Name>: not available in this version. MIA can't connect it yet, so its rules can't be set.' with no link; the 'Connect <Name> to set its rules' link only when connectable.
  - write-settings.tsx Platform fieldset: demo true adds 'Demo connection: approved changes go to MIA's demo sandbox, never to a real <Name> account.' under the heading.
  - No write-path change (U-02, S-05 untouched). Docs: the getWriteSettings and guardrails_get notes, docs/mcp/tools.md, docs/panel/panel.md Guardrails; regenerate panel/openapi.json. Fixtures 021 and 101 stay (they show demo or sandbox changes).
- **Test (red first):**
  - backend/tests/unit/test_panel_actions_api.py (or test_guardrails.py): non-demo with no connections gives meta_ads and tiktok_ads connectable false and google_ads and apple_ads true; a demo install gives meta_ads accounts non-empty and demo true.
  - MCP guardrails test (the existing guardrails_get suite): platforms carry the same connectable and demo values as the panel body.
  - panel/src/actions/actions.test.tsx (next to line 665): meta_ads connectable false and no accounts shows 'Meta Ads: not available in this version' and no 'Connect Meta Ads to set its rules' link; google_ads keeps its link; demo true shows the sandbox line.
- **As built (2026-12-24):** `connectable` reads `syncs_on_schedule` of the shipped registry connector (`mia.manage.guardrails.connectable`), so Guardrails and the source catalog's "Not syncing in this version" card follow one rule; `demo` is true only when the platform has accounts and every one is in `demo_connections`. The panel case lives in `panel/src/actions/actions.test.tsx` beside the Connections-link case.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_panel_actions_api.py backend/tests/unit/test_guardrails.py backend/tests/gates/test_writes_guard.py (plus the mcp:parity, mcp:conformance, isolation:test, panel:security and panel steps)

### Round acceptance

- Every task's red-first test was red before its code and is green; `mcp:parity`, `panel:security`, `writes:guard`, `writes:recovery`, `isolation:test`, `egress:test`, `media:check` and `docs:check` are green; the panel budget passes (first load under 300 KB).
- The capture set is rebuilt and the three personas and one judge of another model family score the built panel; G-JUDGE (panel) is recorded in RUNLOG with the scores.
