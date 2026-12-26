# P24 panel polish task specs: the fixes from the two built-panel judge rounds

> Last updated: 2026-12-25 — P24.90 follow-up note under P24.33 (demo Freshness rows read the demo window end); 2026-12-24 — round 2 scored (7.00, 7.00, 7.17, 7.33) and its fixes registered (P24.48–P24.70); 2026-12-23 — registered from the judge round of 2026-12-23 (P24.22–P24.43) · Source: three persona judges on 216 screenshots of the built panel, each defect checked against the code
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
- **Follow-up (2026-12-25, P24.90):** a demo connection never pulls a window, so its `covered_through` is always null and the demo line read "Sample data through —". The demo line now reads the demo window end instead ("Sample data through 2026-12-23"), the day the demo band shows; real sources are unchanged. Spec: [launch polish P24.90](public-readiness-launch-polish-tasks.md#p2490).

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
- **As built (2026-12-24):** the create form's Expires select defaulted to Never, a recorded assumption; P24.60 replaced it with owner decision (a): the form starts on In 90 days (`DEFAULT_EXPIRY_DAYS`) and Never stays a choice. The reveal page offers Never only when the agent asked for it. The `mcp_token_create` cases live in `backend/tests/unit/test_reveal_replacement.py` (over the MCP wire, with the reveal page).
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


## Round 2 (2026-12-24): the last fix round

The 22 tasks above were built and the panel was scored a second time, by the same three personas and by one judge of another model family, on 200 fresh screenshots.

| Judge | task-clarity | exits-and-states | hierarchy | consistency | trust | gravitas | mean |
|---|---|---|---|---|---|---|---|
| Solo indie developer | 7 | 7 | 7 | 6 | 7 | 8 | 7.00 |
| Growth marketer | 7 | 7 | 7 | 6 | 7 | 8 | 7.00 |
| Self-hosting operator | 8 | 7 | 7 | 6 | 7 | 8 | 7.17 |
| Other model family | 7 | 7 | 8 | 6 | 9 | 7 | 7.33 |

No dimension is below 6; the mean is under 8. The limit of two scored rounds is used, so there is no third score: every verified defect of round 2 is a task below, and the gate is the owner's choice at approval point 2 (M43, [P25.10](public-readiness-panel-readme-tasks.md#p2510)).

- **Decisions taken for this round:** one verb pair everywhere, Reject and Approve (the "Keep / Apply" pair of round 1 is retired; it was read as unclear in both rounds); one label pair, Before and After; a new token defaults to 90 days on every form, "Never" stays a choice; in the dark theme solid brass fills only the primary action, the brand token does not change ([ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md)).
- **Not a product fault:** Data > Freshness and the memory index showed "did not answer" in the capture. The endpoints answer in under 200 ms on a demo instance; the browser cancelled in-flight requests when the shared host's network changed, and five reads had no retry. P24.48 gives those reads one retry and one error block.
- **Capture faults:** Google Ads campaign ids without names (the fixture had no synced names; P24.52 gives it some); a Meta budget change on a non-demo connection in the link-page fixture (P24.54 fixes the fixture).
- **Merged:** P24.45 (the Backups empty state) into P24.61.
- **Migration numbers** in the designs are placeholders: a task takes the next free revision.


<a id="p2448"></a>
## P24.48 — A read hit by a one-off network abort is retried; every failed read shows one error block with its time, Retry and a logs link.

**Goal:** Data > Freshness, a project page (including its Memory tab) and a connection page never show 'Couldn't load…' because the browser cancelled one request (net::ERR_NETWORK_CHANGED, reproduced on the demo instance: the endpoints answer in 5-41 ms). When a read really fails, every page shows the same block: 'Couldn't load <thing>', 'The MIA server did not answer.' (or the server's own detail for an HTTP error), 'Failed at <UTC time>', Retry and 'Server logs (errors)'. The raw 'Failed to fetch' never appears. **Depends on:** —. **Judge defects (round 2):** GROWTH-09, OPS-06, OPS-08, XF-04.

- **Design:**
  - Add `retryNetworkOnly(failureCount, error) => isNetworkError(error) && failureCount < 2`, exported next to isNetworkError in panel/src/shell/reachability.ts:52.
  - Replace `retry: false` with retryNetworkOnly in panel/src/api/queries.ts:169 (useProject), :401 (useConnection), :467 (useDataTable), :487 (useTablePreview) and :503 (useDataFreshness). An HTTP error (404, 500) still shows at once. Leave reveal/connect/confirm/review/admin-setup pages and memory-review.tsx:585 (P19.32) unchanged.
  - ErrorState (panel/src/components/states.tsx:94) takes `error?: Error | null` (message via queryErrorText, lib/query-error.ts:8) and `failedAt?: number` (query.errorUpdatedAt). It renders 'Failed at <UtcTime>' and a link 'Server logs (errors)' to /settings/logs?level=ERROR beside Retry. QueryFallback (:204) passes both.
  - Switch the raw `message={x.error.message}` call sites to error=/failedAt=: projects/project-page.tsx:90-96, connections/connection-page.tsx:107-113, routes/home.tsx:24-30, projects/memory/memory-review.tsx:85-89 and :732-738, projects/projects-list.tsx:86-99. home-page.tsx:100 and shell/page-states.tsx:19 keep their composed message and gain the time only (no logs link for a chunk error).
  - docs/panel/panel.md: the shared error block (wording, time, logs link) and the network-only retry.
  - U-05: same-origin re-reads only. U-08: details are server text without credentials, as today.
- **Test (red first):**
  - panel/src/data/data.test.tsx: /api/data/freshness rejects once with TypeError('Failed to fetch') and then answers 200. The feed table renders and 'Couldn't load freshness' never appears (red today). A 500 shows the error after exactly one request.
  - panel/src/projects/projects.test.tsx: /api/projects/{id} rejects once with TypeError and then answers, so the project heading renders (red today: 'Failed to fetch'). Rejecting on every try shows 'Couldn't load the project' and 'The MIA server did not answer.', never 'Failed to fetch' (red today). A 404 errors after one request.
  - panel/src/connections/connections.test.tsx: the TypeError-once case for /api/connections/{id} renders the page, and the always-failing case shows 'The MIA server did not answer.'.
  - panel/src/components/states.test.tsx: QueryFallback with a TypeError shows a <time> element and a link 'Server logs (errors)' with href /settings/logs?level=ERROR (red today).
- **Accept:** infra/scripts/gate verify:task panel/src/data/data.test.tsx panel/src/projects/projects.test.tsx panel/src/connections/connections.test.tsx panel/src/components/states.test.tsx panel/src/shell/shell.test.tsx PASS (panel lint, typecheck, vitest, budget, lang:check; docs:check for panel.md). mcp:parity: none needed (client-side only).

<a id="p2449"></a>
## P24.49 — A sent change says per field what is live now; 'Partially applied' only when a field reads back as applied; a guardrail refusal reads as blocked.

**Goal:** Someone opening a sent ad change in /actions or on /review/<link> reads, in one plain sentence per field, what the platform shows now and whether MIA could confirm it. The chip says the same thing in the list and the detail: Applied, Partially applied (at least one field applied), Not confirmed (nothing confirmed, e.g. a moved budget), Apply failed, or Blocked (a stale value or a guardrail). No resource path, raw field name or raw engine note is shown outside 'Technical details'. **Depends on:** ⛓P24.48. Kritik yol. **Judge defects (round 2):** INDIE-01, GROWTH-01, INDIE-14, GROWTH-06, GROWTH-02, INDIE-13, GROWTH-10.

- **Design:**
  - backend/mia/actions/manual.py: add `field_outcomes(action, read_back)` returning per field applied | not_applied | not_confirmed | unchanged (the changed_held + moved rule of approval.py:648-668). Refactor `_outcome` onto it; the note text stays byte-equal. Add `GUARDRAIL_PREFIX = 'guardrail: '` in approval.py, used where the note is written (_dynamic_refusal, _static_recheck) and where it is classified.
  - approval.py:489-492: the stale move keeps read_back {read_at, check:'staleness', fields:[{field, expected: before[f], live, held}]} for the changed fields. ReadBack (panel_api/actions.py:102) gains an optional check ('read_back' default).
  - proposals.py:887-898: every serialized read_back field gets `outcome`. `_summary` (proposals.py:816) and the action view add `outcome_kind` ('not_confirmed' | 'guardrail' | null) from the newest event. Declare them in ReadBackField, ActionBrief and ActionReview (panel_api/actions.py:92,121,189) and in actions_list/actions_get (mcp/action_tools.py). ReviewOutcome (panel_api/review_page.py:122) gains read_back and outcome_kind. Regenerate panel/openapi.json, schema.ts and tool-schemas.md.
  - panel/src/actions/inbox.ts:73 `adState(status, kind?)`: partially_applied with kind not_confirmed gives 'Not confirmed' (warning); failed with kind guardrail gives 'Blocked' (destructive). Pass the kind in actions-page.tsx:40-46, the detail badge and the trails.
  - panel/src/actions/shared.ts: `liveNowSentences(action, readBack, platform)` opens with 'What is live on <platform> now (read <UTC>):' followed by one sentence per field, e.g. 'Daily budget reads 45.00 USD, but through the moved campaign budget, so MIA can't confirm it holds on this campaign.' fieldLabel('budget_resource') = 'Campaign budget'; fieldValueText for budget_resource gives 'Budget 3'. engineDetailText maps field lists through fieldLabel and the 'guardrail: ' prefix to 'A guardrail stopped it before anything was sent: <message>.'
  - inbox-detail.tsx: ValuesTable renders the backend outcome (drop outcomeWord, line 289) and a 'Live now <time>' row for a staleness read_back. StateExplanation: the partial, failed-read-back, stale, guardrail and unknown cases use the sentences ('MIA sent this change and lost Google Ads' answer… never sends it again; this check runs even while ad account changes are off.'). Raw engine notes go under <details> 'Technical details'. masterOffCallout adds 'Changes already sent are still read back; nothing new is sent.' when inProgress > 0.
  - review-page.tsx: the Decided title for a non-applied outcome is adState(status, kind).word ('Apply failed', 'Partially applied', 'Not confirmed', 'Blocked'). The body uses liveNowSentences, or 'MIA changed nothing on <platform>.' for a refusal. Drop the 'either the send failed or…' paragraph and the OUTCOME_TITLES failed entry.
  - Fixtures: panel/e2e/inbox-fixture.ts adds act_guardrail (failed, 'guardrail: the budget increase of 60.0% exceeds the limit of 50% per action; nothing was sent') and gives act_stale a staleness read_back. capture.spec.ts names the captures approvals-blocked-stale and approvals-blocked-guardrail. human-pages.spec.ts:375 uses the engine's 'the platform refused it: the budget is below the minimum for this currency', and the mismatch scenario gets a read_back.
  - Docs: docs/panel/panel.md:391,394 (states, read-back sentences), docs/writes/approval-engine.md (field outcomes, outcome_kind, the staleness read_back), docs/mcp/tools.md and the panel-parity rows listActions, getProposalReview and submitReviewDecision. U-01: engine equality verdicts and source values only. S-08: live values plain text. U-09: unchanged project scoping. U-02/S-05: no write-path change.
- **Test (red first):**
  - backend/tests/unit/test_approval_service.py (red first): field_outcomes on the moved budget case gives daily_budget not_confirmed and budget_resource not_applied; a real partial gives applied and not_applied; the _outcome notes are byte-equal to today's for applied, partial, moved and failed; a platform-side change before execute leaves a stale event with read_back check 'staleness' and live '50.00'; a guardrail refusal at execute writes a detail starting with GUARDRAIL_PREFIX.
  - backend/tests/unit/test_action_proposals.py: outcome_kind is 'not_confirmed' for the moved case, null for a real partial and null without read_back, and 'guardrail' for the guardrail refusal.
  - backend/tests/unit/test_panel_actions_api.py: listActions and getProposalReview carry outcome_kind and read_back.fields[].outcome; submitReviewDecision on a fake-platform mismatch returns read_back with live '42.00'. The MCP actions_list/actions_get conformance schema carries the same fields.
  - panel/src/actions/actions.test.tsx: the act_partial shape reads 'Not confirmed' in the row and the detail and contains 'Daily budget reads 45.00 USD, but through the moved campaign budget', with no 'Partially applied', 'applied none' or 'budget_resource' outside Technical details. A real partial reads 'Partially applied' and 'Daily budget is now 45.00 USD.' Stale shows 'Live now' and '50.00 USD' with no 'daily_budget'. The guardrail item reads 'Blocked' and 'A guardrail stopped it before anything was sent: the budget increase of 60.0% exceeds the limit of 50% per action.' with no 'What MIA recorded'. Unknown contains 'never sends it again'.
  - panel/src/review/review-page.test.tsx: a refusal shows 'Apply failed' and 'MIA changed nothing on Meta Ads.' with no 'Approved, but not applied'; a mismatch shows 'Meta Ads now shows Daily budget 42.00 USD, not the 45.00 USD MIA sent.'; a partial with kind not_confirmed shows 'Not confirmed'.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_approval_service.py backend/tests/unit/test_action_proposals.py backend/tests/unit/test_panel_actions_api.py panel/src/actions/actions.test.tsx panel/src/review/review-page.test.tsx PASS, with writes:guard, writes:recovery, mcp:parity, mcp:conformance, mcp:budget, isolation:test, metrics:guard and panel:security green, the human-pages e2e spec green and media:check after `pnpm -C panel readme-stills`.

<a id="p2450"></a>
## P24.50 — While ad account changes are off no Approve button is live, and the engine leaves the change waiting instead of failing it.

**Goal:** With the master switch off, a user can still read and reject a waiting change. Every approve control is disabled with 'Turn on ad account changes in Guardrails to approve this change.' and a link to /actions/guardrails. An approval that reaches the server anyway is refused with the change still pending and a review link still usable, so the callout's promise 'approve them after you turn changes on' holds. **Depends on:** ⛓P24.49. Kritik yol. **Judge defects (round 2):** INDIE-02, GROWTH-04, XF-03.

- **Design:**
  - backend/mia/actions/approval.py:240 approve(): refuse with ApprovalError('ad account changes are off: nothing was approved; turn them on in Guardrails first') while GuardrailStore(...).settings().master_switch is false, before any approval row; the action stays pending_approval. The approve-all path (panel_api/actions.py:607) refuses the same way.
  - backend/mia/panel_api/review_page.py:236: check the switch before reauthenticate and `_use`, answering 409 with the same message, so the single-use link is not spent.
  - Panel: the inbox primary (inbox-detail.tsx AdDetail DecisionBar), the proposal page Approve and 'Approve these N changes' (proposal-page.tsx:210 Decision, :483 ApproveAll) and the review page Approve (review-page.tsx:206 ReviewDecision) are disabled while useWriteSettings().data.master_switch === false. Beside them: 'Turn on ad account changes in Guardrails to approve this change.' with a Link to /actions/guardrails. Reject stays enabled.
  - Execute's recheck (approval.py:436-466) stays as it is (U-02, S-05). Docs: docs/writes/approval-engine.md (approve refuses while off), docs/panel/panel.md:391 and the approveAction / submitReviewDecision Notes in docs/mcp/panel-parity.md (409 while off). No tool change.
- **Test (red first):**
  - backend/tests/unit/test_approval_service.py (red first): master off → approve() raises, the status stays pending_approval, there is no action_approvals row and platform.sent is empty; after the switch is turned on, the same action approves and applies.
  - backend/tests/unit/test_panel_actions_api.py: POST /api/actions/{id}/approve with the switch off gives 409 and the status stays pending_approval; approve-all gives 409; a review-link POST with the switch off gives 409 and a following GET /api/review/{link} still answers 200.
  - panel/src/actions/actions.test.tsx: master off → the inbox primary, the proposal page Approve and the review page Approve are disabled, 'Turn on ad account changes in Guardrails to approve this change.' links to /actions/guardrails, and Reject is enabled; master on → enabled.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_approval_service.py backend/tests/unit/test_panel_actions_api.py panel/src/actions/actions.test.tsx PASS, with writes:guard, writes:recovery, the scn_propose_approve_execute scenarios, mcp:parity and panel:security green.

<a id="p2451"></a>
## P24.51 — Re-authentication follows one rule and reads one way everywhere; with two-factor on, every confirm asks for the password and the code.

**Goal:** A user can predict when MIA asks again, because the same generated sentence names the changes that ask on every screen. They also see one field pattern: 'Password', plus 'Authenticator code' when two-factor sign-in is on. An irreversible job on /confirm, an ad approval on /review/<link> and a re-authenticated panel approval all need both factors when two-factor is on. **Depends on:** ⛓P24.50. Kritik yol. **Judge defects (round 2):** INDIE-06, GROWTH-12, INDIE-11, GROWTH-11, OPS-04.

- **Design:**
  - backend/mia/actions/guardrails.py: REAUTH_RULES = (('budget_increase','a budget increase'),('countries_added','adding countries'),('start_paused_campaign','starting a paused campaign')). `_per_action` (589-680) sets reauth only by naming one of these keys. `reauthentication_sentence()` builds: 'MIA asks for your password again, and your authenticator code when two-factor sign-in is on, before a budget increase, adding countries or starting a paused campaign, and before any change you approve from a link your agent sends.' catalog.py:107 and manage/guardrails.py:389 serve it as WriteSettings.reauthentication; guardrails_get (mcp/action_tools.py:460,979) serves the same.
  - backend/mia/panel_api/auth.py:214 `reauthenticate(..., both_factors=False)`: with both_factors and TOTP on, the password AND a current code are required (403 'enter your password and your authenticator code'); with TOTP off, the password; both count toward the rate limit. Pass both_factors=True at panel_api/actions.py:594, review_page.py:236 and confirm_page.py:146. setup.py:165 (key re-download) stays as it is; report it to the setup area.
  - Panel: `ReauthFields({totp, …})` in components/human-page.tsx replaces ReauthField (167-199) and the two inputs in proposal-page.tsx:210 Decision. It shows 'Password', and 'Authenticator code' (one input, inputMode numeric, autocomplete one-time-code) only when totp is on, and checks client-side that both are filled. components/human-link.ts reauthBody sends {password, totp_code}. The proposal page reads useAuthStatus().data.totp_enabled.
  - `ReauthSentence` in panel/src/actions/shared.ts renders settings.reauthentication verbatim on Guardrails (write-settings.tsx:129-131), in the inbox decision bar note, on the proposal page above the approve form and on the review page above its form. Delete 'asks for your password when needed' and 'High-risk change: confirm with your password or an authenticator code…'.
  - Fixture: panel/e2e/readme-fixture.ts ACTION reauthentication_required false (the engine sets false for a pause), then re-render the stills.
  - Docs: docs/panel/panel.md:220 (J-14: Password, plus Authenticator code with two-factor on), :248 (confirm needs both), approval-engine.md:18,87,108, docs/mcp/tools.md guardrails_get reauthentication, the panel-parity Notes of submitReviewDecision and submitConfirmForm, and an amendment note on ADR-0044 recording decision (d).
- **Test (red first):**
  - backend/tests/unit/test_guardrails.py (red first), parametrized: a budget increase, adding countries and starting a paused campaign each give reauth_required True with its REAUTH_RULES key; a pause, a budget decrease and a bid change give False; reauthentication_sentence() names exactly the REAUTH_RULES words.
  - backend/tests/unit/test_panel_actions_api.py: replace test_a_totp_code_also_re_authenticates (reason in RUNLOG: decision (d)). With TOTP on, approve with only totp_code gives 403, with only the password 403, with both 200 applied.
  - backend/tests/unit/test_mcp_confirm_page.py: TOTP on with the password alone gives 403, the job does not run and the link stays open; both give done. backend/tests/scenarios/test_scn_propose_approve_execute.py: a TOTP-on review approval with one factor is refused and the link stays usable.
  - panel/src/confirm/confirm-page.test.tsx and panel/src/review/review-page.test.tsx: totp true renders 'Password' and 'Authenticator code' and posts both; totp false renders only 'Password'. panel/src/actions/actions.test.tsx: with totp false the proposal page has no 'Authenticator code for action 1'; the settings.reauthentication string appears identically on Guardrails, the inbox detail and the proposal page, and review-page.test.tsx finds it on the review page.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_guardrails.py backend/tests/unit/test_panel_actions_api.py backend/tests/unit/test_mcp_confirm_page.py backend/tests/scenarios/test_scn_propose_approve_execute.py panel/src/confirm/confirm-page.test.tsx panel/src/review/review-page.test.tsx panel/src/actions/actions.test.tsx PASS, with writes:guard, writes:recovery, mcp:parity, mcp:conformance, panel:security and secrets:test green, and media:check after `pnpm -C panel readme-stills`.

<a id="p2452"></a>
## P24.52 — Approvals uses one verb pair (Reject, Approve), one label pair (Before, After) and titles that name the concrete action.

**Goal:** Every approval screen uses the same verbs, labels and titles: 'Reject' / 'Review and approve' (inbox) or 'Approve' (proposal and review pages), 'Before' / 'After', and 'Pause campaign Mossy Riddle android sea'. A reject always needs a reason the user picked. An applied change can be undone from the inbox. A dead review link says what did not happen. The capture and README fixtures show synced campaign names. **Depends on:** ⛓P24.49, ⛓P24.50, ⛓P24.51. **Judge defects (round 2):** INDIE-10, GROWTH-07, GROWTH-15, INDIE-09, INDIE-12, GROWTH-13, GROWTH-14, GROWTH-08, GROWTH-18, INDIE-20, GROWTH-05.

- **Design:**
  - inbox-detail.tsx AdDetail/DecisionBar: an outline 'Reject' with the muted secondary 'keeps 40.00 USD'; a primary Link 'Review and approve' with 'sets 45.00 USD' to /actions/$proposalId. Remove the AlertDialog and the Enter/Space handler; the note becomes ReauthSentence plus 'MIA checks the guardrails and the live value again on the full review.' Memory: 'Reject' ('keeps the note as it is') / 'Approve' ('writes the agent's edit as a new revision'), with the dialog 'Approve the agent's edit?' and its button 'Approve'.
  - proposal-page.tsx and review-page.tsx: 'Approve' (with 'sets <after>') and 'Reject'; 'Approve these N changes'. The reject submit stays 'Reject this change'.
  - shared.ts VALUE_LABELS {before:'Before', after:'After'} in ValuesTable rows, DiffTable columns ('Field','Before','After') and StackedDiff, with the caption 'Before: read from <platform> at <UTC>'.
  - shared.ts `actionTitle(action, names)`: set_status Paused gives 'Pause campaign <name>', Active gives 'Resume campaign <name>' (ad set: 'Pause ad set <id> in <campaign>'); set_daily_budget gives 'Set the daily budget of <entity> to 45.00 USD'; set_bid_target gives 'Set the bid target of <entity> to <after>'; else `${actionLabel} on ${entity}`. Use it in actions-page.tsx:46, the inbox h2, proposal-page.tsx:593 and the card heading, the review page meta line and home/needs-you.ts:112.
  - reject-choice.ts:9: the code starts null; submitting without one shows 'Pick a reason.'; the NativeSelect gets the disabled first option 'Choose a reason'.
  - inbox-detail.tsx: undo_available shows 'Undo this change' with UNDO_NOTICE; it POSTs /api/actions/{id}/undo and navigates to the new proposal (existing undoAction, covered by actions_undo_propose).
  - components/human-page.tsx LinkGone takes a per-page outcome line. Review: expired 'Nothing was sent to your ad account.'; used 'You already decided on it in this tab; the outcome is in Approvals.'; gone 'If it expired, nothing was sent to your ad account. If it was used, its outcome is in Approvals.', plus an 'Open Approvals' link. Confirm: 'Nothing ran.' / 'If it expired, nothing ran; if it was used, the outcome is in Activity.'
  - Fixtures: inboxFixture returns write settings with synthetic campaign names for conn-capture, which captureInboxStates (capture.spec.ts:182-221) routes on /api/actions/settings; update the selectors ('Reject', 'Review and approve'; no apply-dialog capture). human-pages.spec.ts routes /api/actions/settings with a conn-meta campaign name. Update .ceo walkthrough INDEX naming on re-capture.
  - Docs: docs/panel/panel.md:391-396 (retire Keep/Apply and the Enter rule; Before/After; titles; no preselected reason; Undo in the inbox; link-gone lines). R-MCP: none, text, layout and fixtures only.
- **Test (red first):**
  - panel/src/actions/actions.test.tsx (red first): the pending ad detail has a button /^Reject/ and a link /Review and approve/ to /actions/<id>, with no 'Keep', no 'Apply' and no 'Enter never applies'; the Values table and DiffTable read 'Before'/'After' with no 'When suggested' or 'Now on the platform'; ENABLE→DISABLE titles the proposal 'Pause campaign Mossy Riddle android sea' and DISABLE→ENABLE 'Resume campaign …'; the reject sheet opens with no radio checked and submitting shows 'Pick a reason.' and posts nothing; an applied item with undo_available shows 'Undo this change', posts /api/actions/act_applied/undo and routes to the returned proposal. Update the P24.25/P24.26 assertions ('Keep 40.00 EUR', 'Pause or resume a campaign on …', the default not_now) with the reasons in RUNLOG (decisions a and b).
  - panel/src/review/review-page.test.tsx: 'Approve' and 'Reject'; 'Before 30.00 USD' / 'After 45.00 USD'; the meta line starts with 'Set the daily budget of'; no preselected reason; a GET 404 shows 'If it expired, nothing was sent to your ad account.' and 'Open Approvals'.
  - panel/src/confirm/confirm-page.test.tsx: the gone page shows 'If it expired, nothing ran'.
  - panel/e2e/human-pages.spec.ts: the review form's 'Account and campaign' line contains the fixture campaign name; the capture walk shows a synthetic campaign name in the approvals detail h2.
- **Accept:** infra/scripts/gate verify:task panel/src/actions/actions.test.tsx panel/src/review/review-page.test.tsx panel/src/confirm/confirm-page.test.tsx PASS, plus the human-pages e2e spec green, mcp:parity (docs/panel/panel.md changes) and media:check after `pnpm -C panel readme-stills`.

<a id="p2453"></a>
## P24.53 — The approval trail and the evidence read in words: each table by its catalog title, the evidence as label, query and result.

**Goal:** A marketer deciding on a budget change reads 'It read Ad delivery by campaign and country (core.ad_perf_campaign_country_daily), last synced 2026-12-21 03:00 UTC when suggested'. The agent's evidence shows as a labelled query with its rows, on the inbox, the proposal page and the review page. **Depends on:** ⛓P24.52. Kritik yol. **Judge defects (round 2):** GROWTH-10.

- **Design:**
  - backend/mia/warehouse/catalog.py:86-99: an optional `title` in TABLE_KEYS and Dataset; fill a short plain-English title for every warehouse/catalog/core/*.yaml table.
  - backend/mia/panel_api/actions.py:155 TablePull gains `title: str | None` from the catalog (None when not catalogued). getProposalReview and getReviewForm (review_page.py) carry it, and so do the actions_get evidence table_pulls (mcp/action_tools.py). Regenerate panel/openapi.json, schema.ts and tool-schemas.md.
  - panel/src/actions/inbox-detail.tsx:90-127 TablePullText: '<title> (<table>)' before the sync time; the name alone without a title.
  - review-page.tsx and proposal-page.tsx evidence: per item its label (agent text, plain), the SQL in a mono <pre>, and the kept rows as a small table inside <details><summary>Rows the agent saw</summary>; a withheld snapshot says 'MIA keeps these rows only for the agent that read them.' No JSON.stringify.
  - S-08: labels, SQL and rows stay untrusted plain text. U-01: nothing derived. S-10: withheld snapshots stay withheld. Docs: docs/mcp/tools.md actions_get table_pulls.title, the panel-parity rows getProposalReview and getReviewForm, docs/panel/panel.md:391 trail wording.
- **Test (red first):**
  - backend/tests/unit/test_warehouse_catalog.py (red first): every core.* dataset has a non-empty title of at most 60 characters.
  - backend/tests/unit/test_panel_actions_api.py: read_table_pulls carries the title for core.ad_perf_campaign_country_daily and null for an uncatalogued table; the actions_get evidence table_pulls carry the same.
  - panel/src/actions/actions.test.tsx and panel/src/review/review-page.test.tsx: the trail contains 'Ad delivery by campaign and country (core.ad_perf_campaign_country_daily)'; the evidence section shows the label and the SQL and contains no '"sql":'.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_warehouse_catalog.py backend/tests/unit/test_panel_actions_api.py panel/src/actions/actions.test.tsx panel/src/review/review-page.test.tsx PASS, with mcp:parity, mcp:conformance, mcp:budget, isolation:test, panel:security and metrics:guard green, and media:check after `pnpm -C panel readme-stills`.

<a id="p2454"></a>
## P24.54 — Every proposal, dialog, review page and outcome of a demo ad connection says "Demo sandbox: nothing is sent to <platform>".

**Goal:** A demo user, and anyone reading the README stills or the capture set, can tell at a glance that a Meta Ads or TikTok Ads change (and any demo Google Ads or Apple Ads change) runs on MIA's demo sandbox and never reaches the platform. Real-account changes show nothing new. This closes the gap P24.43 left: it labelled Guardrails only. **Depends on:** ⛓P24.52. Kritik yol. **Judge defects (round 2):** INDIE-05, GROWTH-03.

- **Design:**
  - backend/mia/panel_api/actions.py: add `demo_sandbox: bool = False` to ActionBrief (:189-199) and ActionReview (:121-153), with the docstring 'The action's connection is a `mia demo` ad connection (demo_connections, the PlatformSettings.demo rule of P24.43): an approved change is applied on MIA's demo sandbox and nothing is sent to the platform.' Fill it in listActions (:464-505) and proposal_review (:515-570) from one `demo_connections(engine)` read per request. getReviewForm (review_page.py:175) inherits it through ActionReview.
  - backend/mia/mcp/action_tools.py: the same field with a Field description on ActionSummary (:220-230) and ActionDetail (:248-302). The service's list_actions, get and propose results (:828-853 and the propose path) set it with the same membership test. Never compute it in mia.actions: import-linter `writes-actions-no-demo`, and the engine must not know that a platform is a fake. No write-path change (U-02, S-05).
  - panel/src/actions/shared.ts: `demoSandboxText(source)` returns `Demo sandbox: nothing is sent to ${platformLabel(source)}.`; `<DemoSandboxNote source />` renders it as one muted line with the FlaskConical icon of the Demo data pill. `sourceWord(action)` returns 'the demo sandbox' when demo_sandbox is true, else platformLabel(source). Use it for readBackMatchText (:307-313), engineDetailText calls (proposal-page.tsx:131-137, inbox-detail.tsx:395) and the review decided page (review-page.tsx:425).
  - Render the note directly under the account line in these places: the Approvals list row (actions-page.tsx:66), the inbox detail header (inbox-detail.tsx:582-586), the proposal action card (proposal-page.tsx:446-454), the review form account line (review-page.tsx:314-322) and the decided page account line (review-page.tsx:443-449). The review intro (:305-308) reads 'one change to the demo <Platform> account' when the flag is set.
  - Apply dialog (inbox-detail.tsx:606-611), when demo_sandbox is true: '…asks you to confirm it is you when needed, then applies this one change in MIA's demo sandbox and reads it back.' followed by the note. Otherwise the text stays unchanged.
  - write-settings.tsx:305-310: replace the P24.43 sentence 'Demo connection: approved changes go to MIA's demo sandbox, never to a real <Name> account.' with `<DemoSandboxNote source={platform.platform} />`, so Guardrails uses the same words.
  - Fixtures: panel/e2e/human-pages.spec.ts ACTION (:80-107) becomes the demo Meta connection (connection_id 'conn-meta_ads', name read from backend/mia/demo/identity.py like readme-fixture.ts does, demo_sandbox true). panel/e2e/readme-fixture.ts PENDING (:204) and ACTION (:213-216) get demo_sandbox true and the demo identity's TikTok connection name instead of 'Demo sandbox'. The /api/actions/settings platform (:409-430) gets `connectable: false, demo: true`. Rebuild the README stills that media:check flags.
  - Docs: docs/panel/panel.md gets one 'Demo sandbox' rule paragraph (the surfaces and the sentence) and an updated P24.43 Guardrails sentence (:395). Also update docs/mcp/tools.md (actions_list, actions_get, actions_propose), the docs/mcp/panel-parity.md rows listActions, getProposalReview and getReviewForm (Note: P24.54 `demo_sandbox`), and regenerate panel/openapi.json and panel/src/api/schema.d.ts.
- **Test (red first):**
  - backend/tests/unit/test_panel_actions_api.py `test_actions_of_a_demo_connection_say_demo_sandbox`: with DEMO_CONNECTIONS_KEY ['conn-meta_ads'], listActions actions[0].demo_sandbox, getProposalReview actions[0].demo_sandbox and GET /api/review/{link} action.demo_sandbox are true; a google_ads proposal on a non-demo connection gives false. Red today: the key is absent.
  - backend/tests/unit/test_action_tools_checks.py (the actions_get / actions_list suite): actions_list, actions_get and actions_propose carry the same demo_sandbox values as the panel bodies.
  - panel/src/actions/actions.test.tsx: a pending tiktok_ads action with demo_sandbox true shows exactly 'Demo sandbox: nothing is sent to TikTok Ads.' in the list row, the inbox header, the apply dialog (which has no 'sends this one change to TikTok Ads') and the proposal card. An applied one reads 'MIA read it back from the demo sandbox'. demo_sandbox false shows none of these, and the dialog keeps 'sends this one change to Google Ads'. Update the P24.43 Guardrails case to the new sentence; the requirement changed, record it in RUNLOG.
  - panel/src/review/review-page.test.tsx: demo_sandbox true gives the note under the account line, the intro 'the demo Meta Ads account', and after approval 'MIA read it back from the demo sandbox and it matches.' plus the note; false gives none.
  - panel/e2e/human-pages.spec.ts (review-form, review-applied) and panel/e2e/readme.spec.ts (approval still) assert the sentence.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_panel_actions_api.py backend/tests/unit/test_action_tools_checks.py panel/src/actions/actions.test.tsx panel/src/review/review-page.test.tsx (plus mcp:parity, mcp:conformance, mcp:budget, isolation:test, writes:guard, panel:security, demo:names, media:check and the panel lint, typecheck, test and budget steps)

<a id="p2455"></a>
## P24.55 — Outbound calls, the ECB tile and the demo Meta and TikTok rows show their real state with its reason.

**Goal:** The ECB rates, and every demo source, give the same state and the same reason in the source catalog, the Connections list and Settings › System & security › Outbound calls. No demo row claims to call out. A Meta or TikTok demo connection says it cannot be connected for real in this version. **Depends on:** ⛓P24.54. Kritik yol. **Judge defects (round 2):** INDIE-16, OPS-02, INDIE-05.

- **Design:**
  - backend/mia/manage/settings.py OutboundSource (:195-210): add `off_reason: Literal['demo','not_added','no_active_connection','switched_off'] | None = None` (None when on). In outbound_sources (:361-427), read `get_setting(engine, MODE_KEY)` (the condition doctor.py:353 uses) and `demo_connections(engine)` once. ecb_fx without a connection gets on False, with 'demo' in demo mode and 'not_added' otherwise. A source whose every connection is a demo connection gets on False and 'demo' (demo connections never leave the process). A source without an active connection gets 'no_active_connection'. The update check when off gets 'switched_off'. Extend the settings_get outbound description at mcp/admin_tools.py:333-336.
  - panel/src/settings/system-page.tsx:262: render `· Off: <text>` from one map: demo + ecb_fx 'Off: the demo uses sample exchange rates; nothing is pulled'; demo 'Off: demo data; nothing is called'; not_added 'Off: MIA adds it when its scheduler starts'; no_active_connection 'Off: no active connection'; switched_off 'Off: turned off in Settings › General' (check the tab name against settings-page.tsx:55).
  - panel/src/sources/source-catalog.tsx EcbTile (:411-433): read the ecb_fx row of useSettings().outbound. On: builtinHealth of the built-in summary, as today. Off demo: 'Built in · off in the demo'. not_added: 'Built in · starts with MIA's scheduler'. Loading: 'Built in'. Delete the unconditional 'Built in · always on' and fix its comment.
  - backend/mia/manage/connection_view.py ConnectionSummary (:185-215): add `available_in_this_version: bool`, set at :520-530 from mia.manage.guardrails.connectable (syncs_on_schedule of the shipped connector; ECB and GitHub true). connections_list and connection_get inherit it.
  - panel/src/connections/state.ts:246 noSyncReason: a demo connection with available_in_this_version false returns `Demo data only: not available in this version`. Otherwise it stays 'Sample data, never syncs'. The catalog tile (source-catalog.tsx:399-404) shows the same string when the state is demo and !card.syncs, allowed two clamped lines, so the Meta and TikTok tiles under 'Coming in a later version' never read a bare 'Demo data'.
  - panel/src/connections/connections-list.tsx: a demo ad connection row (writes_available && demo) shows `<DemoSandboxNote source>` from P24.54 under its name.
  - Docs: docs/panel/panel.md, the SourceCatalog ECB sentence (:255, which now says 'always on until the app has added the connection') and the Outbound calls and Connections Sync wording. docs/mcp/tools.md for settings_get and connections_list. The panel-parity notes for getSettings and listConnections (P24.55). Regenerate panel/openapi.json and schema.d.ts.
- **Test (red first):**
  - backend/tests/unit/test_settings_api.py, beside the P24.41 cases: demo mode gives ecb_fx (on False, off_reason 'demo'); a non-demo install without the built-in gives 'not_added'; the built-in active gives (True, None); a demo meta_ads connection (DEMO_CONNECTIONS_KEY, status active) gives (False, 'demo'); a disconnected real connection gives 'no_active_connection'; the update check off gives 'switched_off'. Add the new key to the existing dict equalities, because the requirement changed. Red today: no off_reason, and the demo meta row reads on True.
  - backend/tests/unit/test_mcp_settings_tools.py: settings_get outbound carries the same off_reason values.
  - The listConnections API test and the MCP connections_list test: meta_ads and tiktok_ads give available_in_this_version false; google_ads, revenuecat, ecb_fx and github give true.
  - panel/src/settings/system-page.test.tsx: 'ECB exchange rates (built-in) · Off: the demo uses sample exchange rates; nothing is pulled' and 'Meta Ads · Off: demo data; nothing is called'.
  - panel/src/sources/source-catalog.test.tsx: a demo outbound row gives 'Built in · off in the demo' and never 'always on'; not_added gives 'Built in · starts with MIA's scheduler'; a Meta tile with a demo connection reads 'Demo data only: not available in this version'.
  - panel/src/connections/connections.test.tsx: a demo meta_ads row gives the Sync cell 'Demo data only: not available in this version' and the sub-line 'Demo sandbox: nothing is sent to Meta Ads.'; a demo google_ads row gives 'Sample data, never syncs' plus the sub-line; a demo revenuecat row has no sub-line.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_settings_api.py backend/tests/unit/test_mcp_settings_tools.py panel/src/settings/system-page.test.tsx panel/src/sources/source-catalog.test.tsx panel/src/connections/connections.test.tsx (plus the connections API and connections_list test files, mcp:parity, mcp:conformance, mcp:budget, isolation:test, egress:test, panel:security, demo:names, media:check and the panel lint, typecheck, test and budget steps)

<a id="p2456"></a>
## P24.56 — A connection with an open sync error says so in its header, and its failed run stays in Recent runs and in `connection_get`.

**Goal:** Someone who opens a connection because it is red sees '1 open sync error' beside 'Data available' in the header, and finds the failed run in Recent runs even after a later scheduled cycle of 10 or more feeds succeeded. The agent's connection_get returns the same run. **Depends on:** ⛓P24.48. Kritik yol. **Judge defects (round 2):** INDIE-04, OPS-10.

- **Design:**
  - backend/mia/state/connections.py:525 recent_runs(connection_id, limit=RECENT_RUNS, include=frozenset()) returns the newest `limit` started jobs plus every job_id in `include` not already among them, newest first by coalesce(finished_at, started_at), in one bounded read (the include set is capped by the existing 20 open errors).
  - backend/mia/manage/connection_view.py:696-710 passes the job_ids of the open errors (resolved_at None) it already builds. Update the ConnectionDetail.recent_runs docstring (:358) and the connection_get Field description (backend/mia/mcp/connection_tools.py:449).
  - Regenerate panel/openapi.json (`uv run python -m mia.panel_api.openapi ../panel/openapi.json`) and panel/src/api/schema.d.ts.
  - panel/src/connections/connection-page.tsx:148-152: when failures > 0 (computed at :254), add a destructive chip with CircleX, '1 open sync error' / 'N open sync errors', as a link to the Sync errors region (give it id 'sync-errors'). The Sync errors value in StatusSummary (:295-304) uses text-destructive. 'Data available' and the pill bucket stay (P11.54, ADR-0060).
  - panel/e2e/readiness.ts runsOf (:108-139): keep every failed run, then fill with done runs up to 10, mirroring the backend.
  - Docs: docs/mcp/tools.md:47 connection_get recent_runs wording plus the Last updated line; docs/panel/panel.md connection detail header and Recent runs. U-01: counts and states only. U-09: runs stay per connection_id.
- **Test (red first):**
  - backend/tests/unit/test_mcp_connection_read_tools.py: an open failed gap_fill job at 13:30 plus 11 done pulls at 13:48 gives 12 recent_runs, the failed one last (red today: 10, no failed run). After a covering success resolves it, the newest 10 only. Another connection's failed job never appears (U-09).
  - panel/src/connections/connections.test.tsx: a detail with one open error shows the header link '1 open sync error' to #sync-errors, and Recent runs holds a row with result 'Failed'. With no open error there is no chip.
  - panel/src/test/capture-readiness.test.ts: runsOf with 11 enabled feeds and one open error older than the done runs keeps the failed run (red today).
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_mcp_connection_read_tools.py panel/src/connections/connections.test.tsx panel/src/test/capture-readiness.test.ts PASS; infra/scripts/gate mcp:parity, infra/scripts/gate mcp:conformance, infra/scripts/gate isolation:test, infra/scripts/gate panel:security PASS.

<a id="p2457"></a>
## P24.57 — The data feed table never pairs "Not scheduled" with a schedule and states a feed's cap once.

**Goal:** On a RevenueCat connection, a feed that the Customers scan writes reads 'Not scheduled: comes with the nightly customers scan' with Schedule '—'. A floor-limited feed reads 'Daily / At most daily for this feed', with no 'Sync every is 3 hours' repeated in every row. The header reads 'Data through 2026-11-04 · last sync … · next sync 2026-11-05 14:48 UTC'. The capture fixture no longer invents syncs, runs or empty row counts for feeds MIA never schedules. **Depends on:** ⛓P24.56. **Judge defects (round 2):** INDIE-15, GROWTH-17, OPS-10, XF-10.

- **Design:**
  - panel/src/connections/connection-page.tsx:1129-1131: for s.not_scheduled != null the Schedule cell renders '—' instead of FeedInterval.
  - panel/src/connections/feeds.ts:144-152 intervalText: freshness_floor reads `At most ${scheduleText(min_every).toLowerCase()} for this feed`, and publication reads 'The source publishes it once a day'. 'Follows Sync every' and 'Set for this feed' stay. The help line under Sync every already states the rule once.
  - backend/mia/connectors/revenuecat/connector.py:1346: 'comes with the nightly customers scan'. Update docs/connectors/revenuecat.md:57 and :73 and the backend tests that pin the old string (the request changed; say so in the commit).
  - panel/src/connections/state.ts:421 uses utcDay (lib/time.ts:41); remove dayText (:346) if unused (P24.22 gap).
  - panel/e2e/readiness.ts: streamsOf (:93) gives not-scheduled feeds last_success_at null; runsOf skips them and gives done runs a plausible rows number.
  - docs/panel/panel.md: the Data feeds schedule reasons and the header date format.
- **Test (red first):**
  - panel/src/connections/connections.test.tsx: a not_scheduled stream with effective_every '1d' has Schedule cell '—' (red today: 'Daily…'). Floor and publication reasons read 'At most every 12 hours for this feed' and 'The source publishes it once a day', and no cell contains 'Sync every is' (red today; update the expectations at :922-951). The header sync line contains 'Data through 2026-11-04' and not 'Nov 4, 2026' (red today).
  - Backend RevenueCat plannable test (the file pinning 'written by the nightly customers scan', e.g. backend/tests/unit/test_pilot_connector_pulls.py): the scan sub-streams' reason is 'comes with the nightly customers scan'.
  - panel/src/test/capture-readiness.test.ts: mirror() leaves a not-scheduled feed with last_success_at null and no run, and every done run has non-null rows.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_pilot_connector_pulls.py panel/src/connections/connections.test.tsx panel/src/test/capture-readiness.test.ts PASS; infra/scripts/gate lang:check PASS; infra/scripts/gate connector:contract PASS (connector text change). mcp:parity: none needed (no route or field change).

<a id="p2458"></a>
## P24.58 — A source card that needs sign-in has a Sign in button; that state has one name and one colour in the card, the pill and on Home.

**Goal:** On a project's Sources tab the Google Ads card that reads 'Needs sign-in' has a visible primary 'Sign in with Google' button. The chip uses the same red as the pill's Failing segment. The pill's title says '1 failing: Google Ads (needs sign-in)'. Home's row reads 'Google Ads needs sign-in', not 'is failing'. The four pill states of ADR-0060 and the brand-primary sidebar count stay as designed. **Depends on:** ⛓P24.56. **Judge defects (round 2):** INDIE-03, INDIE-17, OPS-09.

- **Design:**
  - Move useSignIn (panel/src/connections/connection-page.tsx:733-753) to a new panel/src/connections/sign-in.ts; SignInBanner and SignInSection import it.
  - panel/src/projects/connected-sources.tsx:203-206: when c.needs_sign_in, render a primary Button (LogInIcon) 'Sign in with {signInProvider(c.source)}' in the slot of Sync now, with the hook's error as ErrorText.
  - panel/src/connections/parts.tsx:59: needs_sign_in variant 'warning' → 'destructive'.
  - panel/src/home/needs-you.ts:166-169: for needs_sign_in the title is '<name> needs sign-in' and the detail 'Nothing syncs until you sign in'.
  - panel/src/shell/freshness.ts summarizeFreshness: count needs_sign_in inside failing and add '(N needs sign-in)' to the label. panel/src/shell/freshness-pill.tsx: the failing segment's title names the connections and causes. The visible word stays 'Failing' (ADR-0060; mapping in docs/product/public-readiness-panel-readme-tasks.md:58).
  - docs/panel/panel.md: source card actions, pill title, Home row wording.
- **Test (red first):**
  - panel/src/projects/projects.test.tsx: a needs_sign_in connection on the Sources tab shows button 'Sign in with Google' (red today). Clicking it POSTs /api/connections/{id}/oauth/start with purpose 'read' and assigns the returned authorization_url. A normal connection has no such button. expectAccessible passes.
  - panel/src/shell/freshness.test.ts: kinds [data, needs_sign_in] give label '2 connections · 1 fresh · 1 failing (1 needs sign-in)' (red today).
  - panel/src/home/needs-you.test.ts: the needs_sign_in row title is 'Google Ads needs sign-in' with verb 'Sign in' and never contains 'is failing' (red today).
  - panel/src/connections/connections.test.tsx: the needs_sign_in HealthBadge renders the destructive variant.
- **Accept:** infra/scripts/gate verify:task panel/src/projects/projects.test.tsx panel/src/shell/freshness.test.ts panel/src/shell/shell.test.tsx panel/src/home/needs-you.test.ts panel/src/connections/connections.test.tsx PASS (panel lint, typecheck, vitest, budget, lang:check, media:check if the panel stills change). mcp:parity: none needed (no route change).

<a id="p2459"></a>
## P24.59 — Setup step 8 is "Agent access", and the local agent's access is always listed.

**Goal:** The owner sees one 'Connect your agent' (step 4). Step 8 says what keeps the agent connected after setup. Agents & access and Home never claim a token-less path that the server will refuse. **Depends on:** —. Kritik yol. **Judge defects (round 2):** INDIE-07, OPS-16.

- **Design:**
  - panel/src/setup/steps.ts:21: STEPS[7] 'Connect your agent' becomes 'Agent access'. STEP_HEADINGS[8] = 'Keep your agent connected'. resumeText then reads 'Setup wizard: step 5 of 6, Agent access'.
  - panel/src/setup/wizard.tsx AgentStep (:959-1027): part 'This machine (Claude Code, Codex)' shows the live grant ('Allowed: <permission names>') or the sentence 'After setup, agent-header makes a token only if you allow it here' plus <AllowAgent onNext={() => undefined}/> (panel/src/mcp/allow-agent.tsx). Part 'Other clients (optional)' holds today's <ConnectTab>.
  - AgentStep ready = live grant || an active kind 'token' token || signsIn. Helper tokens no longer count: they are setup principals and die at completion (backend/mia/mcp/tokens.py:39-42, 763-781). The hint becomes 'Allow the agent on this machine or create a token: after setup your agent can't reach MIA without one.'
  - panel/src/mcp/mcp-page.tsx:239-256: the 'Local agent' section always renders. With a grant: the grant row plus 'Used by whoever runs docker exec mia agent-header on this host.' With none: 'Not allowed: docker exec mia agent-header makes no token for this machine's agent.' and an 'Allow the agent on this machine' button that opens AllowAgent.
  - panel/src/home/home-page.tsx FirstRun (:328-358): 'Claude Code on this computer needs no token' only with a live grant. Otherwise 'Allow the agent on this machine first; then Claude Code needs no token.' with AllowAgent in a <details>.
  - Docs: docs/panel/panel.md setup steps 4 and 8, Agents & access and Home first run; docs/mcp/panel-parity.md setAgentGrant Screen column ('Admin setup page / wizard steps 4 and 8 / Agents & access > Access tokens') and the Wizard 8 label. No route or tool change.
- **Test (red first):**
  - panel/src/setup/wizard.test.tsx: ?step=8 heading 'Keep your agent connected'; the stepper has 'Agent access' and no 'Connect your agent'.
  - panel/src/setup/wizard.test.tsx: step 8 with only a helper token keeps Finish setup disabled and shows the AllowAgent form; with a live grant and no token Finish is enabled; the token part sits under the heading 'Other clients (optional)'.
  - panel/src/mcp/mcp.test.tsx: a completed install with no grant shows 'Local agent', 'Not allowed: docker exec mia agent-header makes no token' and the 'Allow the agent on this machine' button; with a grant, the row and 'Used by whoever runs docker exec mia agent-header on this host'.
  - panel/src/home/home-page.test.tsx: first run with no grant has no 'needs no token' text and offers 'Allow the agent on this machine'; with a grant the sentence stays.
  - Changed expectations (requirement changed, say so in RUNLOG): the step-8 label in wizard.test.tsx and the resume label in panel/src/projects/overview.test.tsx.
- **Accept:** infra/scripts/gate verify:task PASS: panel lint, typecheck, vitest (panel/src/setup/wizard.test.tsx, panel/src/mcp/mcp.test.tsx, panel/src/home/home-page.test.tsx), budget, lang:check, docs:check, mcp:parity (docs/panel/panel.md and docs/mcp/panel-parity.md change), media:check.

<a id="p2460"></a>
## P24.60 — New tokens default to 90 days, a never-expiring token says so, and Home's Needs you names unassigned items, failing sources and expiring tokens.

**Goal:** A token never silently lasts forever by default. The owner learns a week ahead when one will stop. Home shows whatever the sidebar badges count, even before the first agent call. **Depends on:** ⛓P24.59. **Judge defects (round 2):** OPS-03, INDIE-08.

- **Design:**
  - panel/src/mcp/clients.ts: export DEFAULT_EXPIRY_DAYS = 90. panel/src/mcp/token-flow.tsx:111-112 starts the Expires select at it, and Never stays a choice. This replaces the P24.42 'Never by default' assumption with owner decision (a); update the 'As built' line of P24.42 in docs/product/public-readiness-panel-polish-tasks.md.
  - panel/src/reveal/reveal-page.tsx:165: the initial expiry is min(askedExpiry ?? Infinity, 90). expiryChoices (:48-50) and the server's narrowed_expiry are unchanged, so Never is still offered only when the agent asked for it.
  - panel/src/mcp/mcp-page.tsx:126-138: an active kind 'token' row with expires_at null shows 'Never' and <Badge variant="warning" data-never-expires>Never expires</Badge>. Grant and helper rows get no chip.
  - panel/src/home/needs-you.ts: NeedsYouKind 'token', with BADGE_OF.token = 'agents'. The input tokens come from useMcpTab in use-needs-you.ts. An active kind 'token' with expires_at in (now, now+7 d] gives a row titled `Access token ${name} expires ${utcText(at)}${expiresSoonText(at)}`, verb 'Open', link { to: '/agents', section: 'tokens' }. answered.agents waits for the tab. The token name is rendered as escaped text.
  - panel/src/router.tsx:469-474 agentsRoute gets validateSearch { section?: 'connect' | 'tokens' }; mcp-page.tsx:168 starts from it. home-page RowLink, command-palette openNeedsYou and panel/src/shell/app-shell.tsx:393 BADGE_WORDS (agents: 'expire soon') follow.
  - panel/src/home/home-page.tsx:422-452: on first run, render <NeedsYouSection> above <FirstRun> when needs.rows is non-empty or a read failed. The headline is `${needsYouHeadline(total)} Connect your agent; it does the rest.` when total > 0.
  - Docs: docs/mcp/tools.md mcp_token_create ('omitted: the reveal page preselects 90 days; Never stays a choice'); docs/panel/panel.md Home (first run, token row, Agents badge) and Agents & access; the Home screen note in docs/mcp/panel-parity.md. U-01: date comparisons and counts only.
- **Test (red first):**
  - panel/src/mcp/mcp.test.tsx: Expires shows 'In 90 days' and Create sends expires_in_days 90; Never sends none (changed P24.42 expectation, owner decision, note in RUNLOG); an active token with expires_at null shows 'Never expires', and grant and helper rows do not.
  - panel/src/reveal/reveal-page.test.tsx: asked Never gives 'In 90 days' selected with Never offered; asked 30 gives 30; asked 365 gives 90 selected with 365 offered.
  - panel/src/home/needs-you.test.ts (fixed now): a token at now+5 d gives a 'token' row 'expires … (in 5 days)' and badges.agents 1; now+8 d, expired, revoked and a helper at now+1 h give none; the name '<b>x</b>' stays literal; total counts it.
  - panel/src/home/home-page.test.tsx: no agent sessions, two unassigned campaigns and a needs_sign_in Google Ads give the 'Needs you' rows '2 campaigns aren't in a project yet' (Assign → /connections/unassigned) and 'Google Ads is failing' (Sign in), with the headline starting 'Three items need you.' and the Connect your agent card still there; with nothing waiting there is no list; a failed unassigned read shows 'Part of Needs you did not load'.
  - panel/src/shell/shell.test.tsx: the Agents & access badge is 1 with sr text 'expire soon'. panel/src/shell/command-palette.test.tsx: the token row opens /agents?section=tokens on the Access tokens tab.
- **Accept:** infra/scripts/gate verify:task PASS: panel lint, typecheck, vitest (panel/src/mcp/mcp.test.tsx, panel/src/reveal/reveal-page.test.tsx, panel/src/home/needs-you.test.ts, panel/src/home/home-page.test.tsx, panel/src/shell/shell.test.tsx, panel/src/shell/command-palette.test.tsx), budget, lang:check, docs:check, mcp:parity (docs change), media:check.

<a id="p2461"></a>
## P24.61 — System & security opens with what needs a check, lists access tokens and says only what MIA knows about backups, the key copy and ports.

**Goal:** Home and System & security give one verdict from one list. The security overview names who holds access. Backups, the key and ports read exactly as MIA knows them. **Depends on:** ⛓P24.59, ⛓P24.60. **Judge defects (round 2):** OPS-01, OPS-05, OPS-07, OPS-11, OPS-12, XF-11.

- **Design:**
  - panel/src/settings/system-page.tsx:104-111: a top 'To check' summary from systemItems (panel/src/home/system-items.ts:13-25), shared with Home's SystemLine through one exported list component. Heading `To check: ${n}`, each item linked to its card anchor; 'Nothing to check' when empty.
  - system-page.tsx:409-416: the report verdict 'No failed check' becomes 'No server check failed', plus ` · ${k} warnings` when any check is warn.
  - AccessTokensSummary after Sessions (:118), from useMcpTab: `${n} access tokens`, `${m} never expire` (warn state when m > 0), the newest last_call_at or 'No calls yet', 'Local agent: allowed / not allowed', and a link 'Manage access tokens' → /agents?section=tokens. QueryFallback on loading or failure, never a zero.
  - Backups: one helper backupScheduleText(backups) in panel/src/settings/backups-section.tsx. When off: 'Automatic backups are off on this server. Press Back up now to take one.' When daily: 'The first local backup runs within the hour.' or 'Next local backup after <UtcTime next_after>'. It is used by the EmptyState (:72-80, P24.45) and by BackupsSummary (system-page.tsx:126-130). The intro (:45-48) becomes 'Local backups are kept in <dir>.'
  - panel/src/settings/key-state.ts:31 and :36: words 'No copy confirmed' and 'Copy confirmed by you' (the System card prints the time after it). The Backups card's 'Backed up' for a real backup stays.
  - backend/mia/doctor.py:449-451 check_ports: with listeners other than 8790, append '. MIA listens only on 8790 and opened none of these; if you did not start them, check what else runs in this container or whether it shares the host network' and return Status.WARN. Note in the spec that the capture harness runs on the host, so its row shows host ports.
  - Docs: docs/panel/panel.md System & security and Backups; docs/operations/upgrade-diagnostics.md ports wording; getMcpTab Screen column 'System & security' in docs/mcp/panel-parity.md; mark P24.45 [x] with a RUNLOG row.
- **Test (red first):**
  - panel/src/settings/system-page.test.tsx: totp off and no backup give 'To check: 2' with both items linked; all fine gives 'Nothing to check'; the verdict reads 'No server check failed' and 'No failed check' is absent; a warn check adds '1 warning'.
  - panel/src/settings/system-page.test.tsx: 'Access tokens' with two never-expiring tokens and no calls reads '2 access tokens', '2 never expire', 'No calls yet' and links to /agents?section=tokens; a grant reads 'Local agent: allowed'; a failed /api/mcp read shows the fallback and no '0 access tokens'.
  - panel/src/settings/system-page.test.tsx: Encryption key with downloaded_at reads 'Copy confirmed by you' and no 'Backed up'; null reads 'No copy confirmed'; the Backups card with a file still reads 'Backed up'; schedule off with no file reads 'Automatic backups are off on this server'.
  - panel/src/settings/settings.test.tsx (P24.45): schedule off and no file show no 'once a day' and no 'Daily local backups'; daily with next_after null shows 'The first local backup runs within the hour'.
  - backend/tests/unit/test_doctor.py: :8790 plus :22 gives warn and 'MIA listens only on 8790 and opened none of these'; only :8790 stays ok (changed P24.40 expectation info→warn, note in RUNLOG).
  - Changed expectation: the 'a rotated key reads Not backed up' case becomes 'No copy confirmed' (requirement changed).
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_doctor.py PASS (also ruff, mypy, import-linter, egress:test and the panel lint, typecheck, vitest with panel/src/settings/system-page.test.tsx, panel/src/settings/settings.test.tsx and panel/src/home/home-page.test.tsx, budget, lang:check, docs:check, mcp:parity for the docs change, media:check).

<a id="p2462"></a>
## P24.62 — Every wildcard host in Outbound calls carries its reason; `settings_get` returns the same reasons.

**Goal:** The claim 'MIA calls only these hosts' is backed by a stated reason for each '*.' host (U-05). The reason is declared once in the connector spec, checked when the spec loads, and served unchanged to the panel and the agent. **Depends on:** ⛓P24.61, ⛓P24.55. Kritik yol. **Judge defects (round 2):** OPS-15.

- **Design:**
  - backend/mia/connectors/base/spec.py: an optional top-level egress_reasons: mapping host → reason (non-empty English text). parse_spec (:652-690) fails when a '*.' egress domain has no reason or a reason names a host not in egress_domains. ConnectorSpec (:209) gains egress_reasons.
  - Move the YAML comments into egress_reasons in backend/mia/connectors/revenuecat/connector.yaml:84-87, app_store_connect/connector.yaml:62-63, adapty/connector.yaml:91-92 and adjust/connector.yaml:83-84. For example: '*.amazonaws.com': 'your own S3 export bucket, read only'; '*.blob.core.windows.net': 'your own Azure Blob export container, read only'; '*.apple.com': 'pre-signed Analytics Reports downloads; the API token is never sent there'.
  - backend/mia/manage/settings.py OutboundSource (:195-210): add host_reasons: dict[str, str], filled at :407 from spec.egress_reasons, and {} for the ECB built-in and the update check. GET /api/settings and settings_get serve it unchanged (U-09: admin, all-projects token as today).
  - panel/src/settings/system-page.tsx:266-270: a muted reason line under each host that has one. The intro becomes 'MIA calls only these hosts; a host starting with * is any address under that domain, for the reason shown.'
  - Regenerate panel/openapi.json and the tool-schema docs. Update the getSettings row note in docs/mcp/panel-parity.md, the docs/mcp/tools.md settings_get line and the docs/panel/panel.md System & security section. Optional: the site's connector pages (backend/mia/sitegen.py:415) print the reason too, so site:check stays in step.
- **Test (red first):**
  - backend/tests/unit/test_connector_base.py: '*.example.com' without egress_reasons raises SpecError naming egress_reasons; a reason for an unlisted host fails; an exact host needs none.
  - backend/tests/unit/test_settings_api.py: an active RevenueCat connection's outbound row has host_reasons keys exactly {'*.amazonaws.com', '*.blob.core.windows.net'}; the update-check row has {}.
  - backend/tests/unit/test_mcp_settings_tools.py: settings_get.outbound equals the GET /api/settings outbound list, host_reasons included.
  - panel/src/settings/system-page.test.tsx: the '*.amazonaws.com' cell shows its reason; 'api.revenuecat.com' shows none.
- **Accept:** infra/scripts/gate verify:task backend/tests/unit/test_connector_base.py backend/tests/unit/test_settings_api.py backend/tests/unit/test_mcp_settings_tools.py PASS, plus the connector:contract, egress:test, mcp:parity, mcp:budget, site:check and panel steps the changed paths trigger.

<a id="p2463"></a>
## P24.63 — Every token, command and config snippet sits in one copy box that wraps without clipping and never breaks inside a word or key.

**Goal:** A secret, a command or a config snippet is always fully visible at 390 px and at 1440 px. A token wraps with break-all in a multi-line box. A command or JSON or TOML snippet wraps at spaces and after separators, so `"url": "http://127.0.0.1:8790/mcp",` and `headersHelper` stay whole. Copy sits in a header row above the box. The same component is used on /setup step 4, Home's 'Connect your agent' card, Agents, the reveal and confirm pages, Settings and the sign-in page. **Depends on:** —. **Judge defects (round 2):** XF-01, XF-02, XF-05, XF-16.

- **Design:**
  - New panel/src/components/copy-snippet.tsx exporting `CopySnippet({ label, text, kind: "secret" | "command" | "config" })` and the pure helper `breakable(text)`. The header row (`flex flex-wrap items-center justify-between gap-2`) holds the label and an outline `Copy` button whose aria-label is `Copy ${label}`; it copies exactly `text`, and an sr-only status says '<label> copied' (never the token). Below it: `<pre role="region" aria-label={label} tabIndex={0} data-copy-snippet={kind}>` with `rounded-md bg-muted p-3 font-mono text-xs text-foreground whitespace-pre-wrap` and no `overflow-x-auto`. `secret` adds `break-all`; `command` and `config` add `break-words` and pass the text through `breakable()`, which puts a `<wbr/>` after each of `/ , : = & ? ; |` as plain React text nodes (no innerHTML: agent text, S-08). Move the placeholder guard from connect-tab.tsx:44-66 (`hasPlaceholder`: Copy disabled with 'Create a token above first.') into CopySnippet.
  - Replace, keeping each call site's label: `CopyCommand` (panel/src/components/copy-command.tsx:13-40; used by home-page.tsx:348/350, confirm-page.tsx:208, master-key-section.tsx:75/94) becomes a re-export or is deleted in favour of CopySnippet kind command. `CopyBlock` (panel/src/mcp/token-flow.tsx:52-81; used by reveal-page.tsx:347/349 and oauth-section.tsx:128/130): the token and the Client secret are kind secret, the client snippets kind command or config, and Client ID kind secret. `CodeBlock` (panel/src/mcp/connect-tab.tsx:42-79) becomes a thin wrapper over CopySnippet (connect-tab.tsx:184 'Your new token' is kind secret, Codex config is kind config, the rest kind command). `TERMINAL_CLASS` (connect-tab.tsx:35-36) loses `break-all`. `AskLine` (panel/src/setup/wizard.tsx:586-608) becomes `<CopySnippet kind="command" label="What to ask your agent" text={AGENT_SETUP_ASK}/>`.
  - Sign-in (panel/src/routes/login.tsx:49-52): keep the sentence 'Forgot your password? Reset it on the server:' and place `<CopySnippet kind="command" label="Reset command" text={RESET_PASSWORD_COMMAND}/>` left-aligned below it in the card. Confirm payload (panel/src/confirm/confirm-page.tsx:154): the dd uses `break-words whitespace-pre-wrap` and `breakable(JSON.stringify(value))`, with no `break-all`.
  - Docs: docs/panel/panel.md:338 'Terminal blocks' names CopySnippet, the secret, command and config kinds, Copy in the header row and 'never clipped, never broken inside a word'. Note the Home card and the sign-in recovery line where they are described. The bundle budget must stay under 300 KB first load, because login and Home are in the entry chunk and CopySnippet is small. U-08 unchanged.
- **Test (red first):**
  - panel/src/components/copy-snippet.test.tsx (new, red first because the file does not exist and the old components fail the same cases): (a) the command `claude mcp add-json mia '{"type": "http", "url": "http://127.0.0.1:8790/mcp", "headersHelper": "docker exec mia agent-header"}'` has region textContent equal to it, at least one `wbr`, class `whitespace-pre-wrap` and `break-words` without `break-all` or `overflow-x-auto`; the Copy button comes before the pre in document order, and a click writes the exact string. (b) A `mia_tok_` plus 43-character token as kind secret has `break-all`, no wbr and no overflow-x-auto. (c) `YOUR_MIA_TOKEN` text disables Copy, described by 'Create a token above first.'. (d) `<b>x</b>` renders literally.
  - panel/src/home (Home test): region 'Claude Code command' is `[data-copy-snippet=command]` and the 'Copy Claude Code command' button sits above it (red today: the button follows the pre on the same row).
  - panel/src/reveal/reveal-page.test.tsx:117: region 'Your new token' has `break-all`, and the 'Claude Code' snippet region has no break-all and no overflow-x-auto. The region name changes from 'Your new token configuration' (requirement change, record in RUNLOG); likewise panel/src/mcp/mcp.test.tsx:1163-1166.
  - panel/src/mcp/mcp.test.tsx:596-605: TERMINAL_CLASS does not contain 'break-all' (red today).
  - panel/src/shell/shell.test.tsx:700-702: the reset command is the text of region 'Reset command' (a PRE), not a break-all CODE (changed expectation, record in RUNLOG).
  - panel/src/confirm/confirm-page.test.tsx: the payload dd for `["core.fact_ad_spend_daily","core.dim_app"]` lacks 'break-all' and keeps the same textContent.
  - panel/e2e/human-pages.spec.ts: in every scenario and in setup-agent-first at 390x844 and 320x640, each `[data-copy-snippet] pre` has scrollWidth <= clientWidth.
- **Accept:** infra/scripts/gate verify:task panel/src/components/copy-snippet.test.tsx panel/src/mcp/mcp.test.tsx panel/src/reveal/reveal-page.test.tsx panel/src/shell/shell.test.tsx panel/src/confirm/confirm-page.test.tsx PASS (panel lint, typecheck, vitest, budget, lang:check, docs:check, media:check; mcp:parity runs because docs/panel/panel.md changed and needs no row change) and `pnpm --dir panel e2e e2e/human-pages.spec.ts` PASS

<a id="p2464"></a>
## P24.64 — On a phone the setup step opens with a one-row step indicator; the focused heading shows no box; link actions are underlined.

**Goal:** On a 390 px phone, /setup shows 'Step 4 of 6 · Your agent sets up' as one tappable row, then the step header and heading in the first screen, with the first command block above the 844 px fold. The heading that receives focus on a step change has no rectangle. 'Add repository', 'Open memory', 'Manage apps', 'Manage sources' and the setup Done links read as links. Catalog tiles never cut 'Not syncing in this version'. **Depends on:** ⛓P24.63, ⛓P24.59. **Judge defects (round 2):** XF-05, XF-16.

- **Design:**
  - panel/src/hooks/use-mobile.ts: add `useIsNarrow()` with the same useSyncExternalStore pattern on `(max-width: 767px)` (the md breakpoint of the wizard grid, wizard.tsx:1454) and server snapshot false.
  - panel/src/setup/wizard.tsx:1455-1463: wrap `<Stepper>` in `<details data-stepper-compact open={!narrow}>`. When narrow, a `<summary>` row (min-h-11, border-b, chevron) reads `Step 4 of 6 · Your agent sets up`; on a by-hand step it reads `Set up by hand · 2 of 3 · Sources`. Build it from `stepLabel(step)` and `STEPS[step - 1]` (panel/src/setup/steps.ts:59-71) and add a muted 'Show all steps'. When wide there is no summary and the details stays open (desktop unchanged). Only one 'Setup progress' nav stays in the DOM. FinishLater stays under the row as the phone exit.
  - wizard.tsx:1468-1475: add `focus:outline-none` to h1#setup-step-heading; the programmatic focus at :1343 stays.
  - Links: add `underline underline-offset-4 hover:decoration-2` to LINK_CLASS in panel/src/projects/overview-parts.tsx:38-39 (FixLink: Ready list, Finish setting up, Manage apps and sources) and in panel/src/setup/wizard.tsx:1081, and drop `hover:underline`.
  - Catalog: in panel/src/sources/source-catalog.tsx:385-397, when `!card.syncs`, the line is `flex items-start gap-1 text-xs text-muted-foreground` with no whitespace-nowrap, the icon `mt-px shrink-0`, and the text span `min-w-0` with no truncate. The NOT_SYNCING text is unchanged (panel/src/sources/provider-dialog.tsx:511, shared with Guardrails by P24.43).
  - docs/panel/panel.md:81: describe the phone stepper (one row that opens the full list below 768 px). R-MCP: none (no step id, URL or route change).
- **Test (red first):**
  - panel/src/setup/wizard.test.tsx (red first): with matchMedia mocked to match '(max-width: 767px)', ?step=4 renders `details[data-stepper-compact]` without `open`, its summary reads 'Step 4 of 6 · Your agent sets up', the nav 'Setup progress' is inside it, and clicking the summary opens it. ?step=6 reads 'Set up by hand · 2 of 3 · Sources'. Without the mock the details is open and has no summary.
  - panel/src/setup/wizard.test.tsx: after Continue moves to the next step, document.activeElement is h1#setup-step-heading and its class contains 'focus:outline-none'.
  - panel/src/setup/wizard.test.tsx: on the Done step the link to Agents has class 'underline'.
  - panel/src/projects/overview.test.tsx: with no repository and no memory, the links 'Add repository', 'Open memory' and 'Manage apps' have class 'underline'.
  - panel/src/sources/source-catalog.test.tsx: the Meta Ads tile's `[data-not-syncing]` span holds 'Not syncing in this version', its class lacks 'truncate' and its parent lacks 'whitespace-nowrap'.
  - panel/e2e/human-pages.spec.ts setup-agent-first at 390x844 and 320x640: the heading 'Let your agent set up MIA' has boundingBox().y < 320 and the 'Copy Claude Code command' button's bottom is <= the viewport height (today about 655 and 865 in the live capture).
- **Accept:** infra/scripts/gate verify:task panel/src/setup/wizard.test.tsx panel/src/projects/overview.test.tsx panel/src/sources/source-catalog.test.tsx PASS (panel lint, typecheck, vitest, budget, lang:check, docs:check, media:check; mcp:parity runs for docs/panel/panel.md with no row change) and `pnpm --dir panel e2e e2e/human-pages.spec.ts` PASS. Run after the shared copy box task, because both edit panel/src/setup/wizard.tsx.

<a id="p2465"></a>
## P24.65 — Every single-use link page opens with one nameplate and "Back to the panel"; the reject sheet fills a phone screen; one Cancel style.

**Goal:** /reveal/<link> uses the same frame as /connect, /confirm, /review and /admin-setup in every state (signed out, not set up, request form, token shown once, gone): the `M.I.A` nameplate, '← Back to the panel', and no second square logo above it. The sign-in page shows only its card plate. Below 640 px the 'Reject this change' sheet covers the full width. 'Cancel' in the reject sheet and the inline reject form, and 'Don't run it' on the confirm page, are the same outline button as every other Cancel. **Depends on:** ⛓P24.52. **Judge defects (round 2):** XF-09, XF-06.

- **Design:**
  - panel/src/reveal/reveal-page.tsx:76-104: setup_required becomes `<HumanNotSetUp headingId="reveal-not-set-up" text="Set the admin password first, then ask your agent for a new link."/>` and signed out becomes `<HumanSignIn headingId="reveal-sign-in" title="Sign in to create the token" totp={auth.data.totp_enabled}/>` (panel/src/components/human-page.tsx:80-120; brings the session-ended note). Drop the local BrandLogo and useResolvedTheme imports.
  - reveal-page.tsx:210-212 RevealChoice and :334-351 ShownOnce render inside `<HumanPage labelledBy="reveal-heading">` and `<HumanPage labelledBy="shown-heading">`, with the same headings and copy. ShownOnce uses the CopySnippet of the copy box task. U-08 unchanged: the token is still shown once, only here. Not built: an 'Asked by' line, because RevealForm has no requester field (that would be a panel_api and openapi change).
  - panel/src/shell/app-shell.tsx:106-121 OuterFrame: read the pathname with `useRouterState({ select: (s) => s.location.pathname })` and leave out `<BrandLogo variant="mark"/>` (:110) when the page draws the plate itself: `/login` and the prefixes in an exported `PLATE_PAGES = ["/connect/", "/confirm/", "/reveal/", "/review/", "/admin-setup/"]`. The header then right-aligns the theme switch and Sign out. /setup and the signed-out not-found page keep the mark.
  - panel/src/components/ui/sheet.tsx:52-55: for right and left sheets, change `w-3/4` to `w-full sm:w-3/4` (keep `sm:max-w-sm`; the sidebar drawer's own width at sidebar.tsx:191 still wins). RejectSheet (panel/src/actions/inbox-detail.tsx:170) passes `className="w-full sm:max-w-md"`.
  - Cancel: inbox-detail.tsx:205-214 and panel/src/actions/proposal-page.tsx:123 change to `variant="outline"`. panel/src/confirm/confirm-page.tsx:171-173 becomes `<Button asChild variant="outline"><Link to="/">Don&apos;t run it</Link></Button>` (still a link to '/').
  - Docs: docs/panel/panel.md:404 (the square mark is in the outer frame except on the sign-in and single-use pages, which show the plate). Add the reveal page to the single-use pages paragraph and the 390 px spec list. Capture note (harness, not repo): take viewport-only shots for modal states such as 92 and 28, because the full-page shot of a fixed sheet shows a fake dimmed band. R-MCP: none, layout only. U-02 untouched: no approve or apply path changes.
- **Test (red first):**
  - panel/src/reveal/reveal-page.test.tsx (red first): signed out shows heading 'Sign in to create the token', img 'M.I.A' and link 'Back to the panel'. The request form 'Create agent token' and, after 'Create and show the token', 'Copy this token now' each show img 'M.I.A' and 'Back to the panel'. setup_required shows 'MIA is not set up yet' in the same frame.
  - panel/src/shell/shell.test.tsx: OuterFrame at /reveal/x, /review/x and /login renders no img named 'MIA' (the square mark), and at /setup it renders one.
  - panel/src/actions/actions.test.tsx (next to :1541): the dialog 'Reject this change' has classes 'w-full' and 'sm:max-w-md', and its 'Cancel' button has data-variant='outline'. The inline reject form on the proposal page: Cancel has data-variant='outline'.
  - panel/src/confirm/confirm-page.test.tsx (next to :106): the link "Don't run it" keeps href '/' and has data-variant='outline'.
  - panel/e2e/human-pages.spec.ts: add the scenarios reveal-sign-in, reveal-form, reveal-shown-once (act: click 'Create and show the token') and reveal-expired, so the loop at :475-520 asserts img 'M.I.A', 'Back to the panel', no sideways scroll and axe at 390 and 320 px in both themes. Every non-modal scenario has exactly one `img[src*="/brand/"]`. In review-reject-dialog the dialog's boundingBox().width equals the viewport width.
- **Accept:** infra/scripts/gate verify:task panel/src/reveal/reveal-page.test.tsx panel/src/shell/shell.test.tsx panel/src/actions/actions.test.tsx panel/src/confirm/confirm-page.test.tsx PASS (panel lint, typecheck, vitest, budget, lang:check, docs:check, media:check; mcp:parity runs for docs/panel/panel.md with no row change) and `pnpm --dir panel e2e e2e/human-pages.spec.ts` PASS. Run after the shared copy box task, because both edit panel/src/reveal/reveal-page.tsx.

<a id="p2466"></a>
## P24.66 — Activity shows a repeated quote once, the palette finds project tabs and settings pages, and source cards say "to set up".

**Goal:** Four small consistency faults are closed: every link page has the lockup and 'Back to the panel', the demo Activity stream is readable at a glance, the palette finds what the project tabs are called, and source cards say what their minutes measure. **Depends on:** ⛓P24.65. **Judge defects (round 2):** OPS-13, OPS-14, INDIE-18, GROWTH-19, INDIE-19.

- **Design:**
  - panel/src/reveal/reveal-page.tsx: RevealChoice (:210) and ShownOnce (:335-352) render inside <HumanPage labelledBy=…> (panel/src/components/human-page.tsx:57). The signed-out branch (:86-104) becomes <HumanSignIn headingId="reveal-sign-in"> with the heading 'Sign in to create the token', and the not-set-up branch (:78-84) becomes <HumanNotSetUp>. U-08 is unchanged.
  - panel/src/activity/activity-page.tsx:116-141: consecutive events with equal actor, actor_kind, kind and detail form a run. The first row keeps <Untrusted> with ' · same text on the next N events' appended to detailLabel. Later rows render no box. The text stays plain in the untrusted frame (S-08).
  - panel/src/shell/command-palette.tsx Search group (:198): one entry per project per PROJECT_TABS tab (panel/src/shell/nav.ts:60-66), with text = tab label, detail `Project tab · <project name>`, keywords [label, name, ...aliases], navigating to /projects/$projectId/<tab>. Go-to entries for the settings pages of panel/src/settings/pages.ts with detail 'Settings'. Note titles are already indexed (:235-253). No entry approves or applies (U-02).
  - panel/src/sources/source-catalog.tsx:395 becomes `${level.name} · ~${n} min to set up`, and panel/src/sources/provider-dialog.tsx:336 becomes `About ${n} min to set up`. Check the tile still fits at 320 px, letting it wrap instead of truncating.
  - Docs: the docs/panel/panel.md command palette Groups bullet, the Activity bullet and the link-page bullet.
- **Test (red first):**
  - panel/src/reveal/reveal-page.test.tsx: the form, shown-once, signed-out and not-set-up views each sit in [data-human-page] with a 'Back to the panel' link to / and the M.I.A lockup; the token appears only in shown-once.
  - panel/src/activity/activity-page.test.tsx: three consecutive MIA memory events with 'demo seed' render one untrusted box labelled 'same text on the next 2 events'; a different detail, actor or kind between them breaks the run; two agents with equal text keep two boxes; '<b>x</b>' stays literal.
  - panel/src/shell/command-palette.test.tsx: 'mem' lists a Memory entry per project and Enter opens /projects/<id>/memory; 'sources mossy' narrows to that project's Sources; 'backups' finds /settings/backups; a Cyrillic or Japanese project name matches its tabs.
  - panel/src/sources/source-catalog.test.tsx: 'Shared · ~15 min to set up'. panel/src/sources/provider-dialog.test.tsx: 'About 2 min to set up'.
- **Accept:** infra/scripts/gate verify:task PASS: panel lint, typecheck, vitest (panel/src/reveal/reveal-page.test.tsx, panel/src/activity/activity-page.test.tsx, panel/src/shell/command-palette.test.tsx, panel/src/sources/source-catalog.test.tsx, panel/src/sources/provider-dialog.test.tsx), budget, lang:check, docs:check, mcp:parity (docs/panel/panel.md change), media:check.

<a id="p2467"></a>
## P24.67 — Every status chip is a wash with a border, and in the dark theme solid brass fills only the primary action.

**Goal:** 'Blocked', 'Apply failed', 'Sync failed', 'Needs attention' and Activity 'Failed' read as a light red wash with red text and a red border, the same chip as 'Applied' or 'Partially applied'. In the dark theme, brass fills only primary buttons ('Apply 45.00 USD', 'Approve and apply', 'Confirm', 'Download mia.mcpb'). Sidebar counts, completed setup steps, selected filter chips, selected inbox cards and checked option cards use neutral or status tokens. A rendered test fails when a non-action element takes the primary fill. Brand tokens and tokens.json stay unchanged (ADR-0057). **Depends on:** ⛓P24.52. **Judge defects (round 2):** XF-07, XF-08, GROWTH-16.

- **Design:**
  - panel/src/components/ui/badge.tsx:16-17: destructive becomes `border-destructive/40 bg-destructive-soft text-destructive`; muted (:21) gains `border-border`; delete the unused `default` primary variant (:14) and make `muted` the default. The filled destructive button keeps destructive-solid (theme/controls.ts:34).
  - theme/controls.ts: add one filter-chip pair (unpressed CONTROL_BOUNDARY_CLASS; pressed `border-2 border-foreground bg-secondary text-secondary-foreground`) or a `FilterChip` component, and use it for the Approvals kind chips (actions-page.tsx:232-245), the source-catalog Chip (source-catalog.tsx:304-332) and the Data layer chips (data-page.tsx:298-310).
  - app-shell.tsx:457: sidebar count badge `bg-sidebar-foreground text-sidebar` (bone count, ink text) in both themes, because the sidebar is ink in both.
  - wizard.tsx:150-153: completed marker `border-success bg-success-soft text-success` with the tick; current step `border-foreground ring-2 ring-foreground/30`.
  - actions-page.tsx:60 selected card `border-foreground ring-1 ring-foreground`; checked option cards field.tsx:112, mcp/token-flow.tsx:177, mcp/connect-tab.tsx:209, projects/apps-editor.tsx:375 use `border-foreground` (tints become bg-muted); repos-editor.tsx:216 `bg-muted`.
  - Allowed primary uses: the primary Button, the checked switch and checkbox, the skip link, `text-primary` links, and tab underlines (tabs.tsx after:bg-primary, segment inset shadow, the aria-current bottom border in project-page.tsx:125 and settings-page.tsx:35). Write this list into the docs/panel/panel.md:410 token bullet; destructive-solid there names the button only.
  - Add the pair sidebar on sidebar-foreground to theme.test.tsx PAIRS and contrast-rendered.spec.ts TEXT_PAIRS. Re-render the README stills (`pnpm -C panel readme-stills`), because media:check watches panel/src. RUNLOG row with the reason for the changed R-17 badge assertion. R-MCP: none.
- **Test (red first):**
  - theme.test.tsx (red first): 'solid primary marks only primary actions (ADR-0057)' scans panel/src for bg-primary, bg-primary/NN, bg-sidebar-primary, border-primary and ring-primary outside the allowlist; it fails today on app-shell, wizard, source-catalog, actions-page, field, token-flow, connect-tab, apps-editor, repos-editor and badge. The R-17 case keeps the button assertion and asserts badge.tsx has no destructive-solid.
  - New panel/e2e/primary-fill.ts `primaryMarksOutsideActions(page)`: visible elements whose computed background-color, or all four border colours, equal the resolved --primary and that are not an action without a pressed, current or selected state, and not a checked switch or checkbox. Red first in navigation.spec.ts (dark theme, every PAGES path plus /actions?item=<pending> on the PENDING_PROPOSAL fixture), sources.spec.ts (catalog with 'All' pressed) and human-pages.spec.ts (/setup step 4 with steps 1-3 done): each expects [].
  - actions.test.tsx 'renders each state': the 'Blocked' and 'Apply failed' badges have bg-destructive-soft and border-destructive/40, the same shape as 'Partially applied'; kit.test.tsx badge specimen likewise.
  - shell.test.tsx: the Approvals count badge has bg-sidebar-foreground; wizard.test.tsx: a completed step marker has bg-success-soft; source-catalog.test.tsx: the pressed 'All' chip has bg-secondary and no bg-primary.
- **Accept:** infra/scripts/gate verify:task panel/src/theme/theme.test.tsx panel/src/components/ui/kit.test.tsx panel/src/actions/actions.test.tsx panel/src/shell/shell.test.tsx panel/src/setup/wizard.test.tsx panel/src/sources/source-catalog.test.tsx PASS; pnpm -C panel e2e --project contrast --project navigation --project sources --project human-pages PASS; pnpm -C panel readme-stills, then media:check PASS. No critical-path area gate (panel/src only).

<a id="p2468"></a>
## P24.68 — The Data explorer's table tree reads "All" first, breaks names only at underscores and keeps each sync time on one line.

**Goal:** On /data (Tables tab), 'core.ad_perf_campaign_country_daily' wraps only after an underscore. 'Last sync 2026-12-24 00:00 UTC' sits on one line (it wrapped after P24.22's full UTC format). The first layer chip reads 'All' while schema chips stay 'core', 'link', 'hist', 'meta', 'raw'. Before a table is picked, one compact pane 'Preview and column notes' replaces two near-empty full-height panes. **Depends on:** —. **Judge defects (round 2):** XF-12.

- **Design:**
  - data-page.tsx: helper `breakAtUnderscores(name)` renders each '_' followed by `<wbr/>`; use it in the tree button (:383-391) and PaneHeader (:205) instead of break-all, with `[overflow-wrap:anywhere]` as fallback; the copied text stays the exact name.
  - Tree column :1009 becomes `minmax(0,18rem)`; the SyncFields last-sync dd (:250-254) gets `whitespace-nowrap`.
  - Chip :332 shows 'All' in the sans font (aria-label 'All layers' unchanged); schema chips stay mono and lowercase. Use the shared filter chip from the brass task.
  - With no table chosen (:1018-1022), render one ChooseTable pane with `lg:col-span-2` and auto height, titled 'Preview and column notes', text 'Choose a table on the left to see its first 50 rows and its column notes.'. No auto-selection, so no preview query runs on visit.
  - docs/panel/panel.md Data section: the hint pane and the 'All' chip. R-MCP: none (layout and text). Re-render README stills if media:check flags them.
- **Test (red first):**
  - data.test.tsx (red first): 'the layer filter starts with All': the button named 'All layers' has text 'All' without font-mono; 'Only core' reads 'core'.
  - data.test.tsx (red first): 'a table name breaks only after an underscore': for core.ad_perf_campaign_country_daily the tree button's textContent equals the name, its innerHTML has one <wbr> per '_', and it has no break-all class.
  - data.test.tsx (red first): 'the last sync stays on one line': [data-field=last-sync] has whitespace-nowrap.
  - data.test.tsx (red first): 'with no table chosen one hint pane spans preview and notes': two data-pane sections, one named 'Preview and column notes' with the hint, no 'Column notes, scrollable' region; after a table click, three panes.
  - data-explorer.spec.ts: the fixture gains core.ad_perf_campaign_country_daily with a last_pull; at 1440x900 every [data-field=last-sync] box is at most 20 px high, and the two-screens check stays green.
- **Accept:** infra/scripts/gate verify:task panel/src/data/data.test.tsx PASS; pnpm -C panel e2e --project data-explorer PASS; media:check PASS. No critical-path area gate.

<a id="p2469"></a>
## P24.69 — A held memory edit shows a coloured diff and names its source in words; the Memory footer and reader line agree with the list.

**Goal:** In Approvals > a held memory edit, the 'Change' block colours added lines green and removed lines red, like the memory review and history. The trail says 'It cites the conversation with the agent; MIA keeps no copy of it' instead of the bare 'It cites conversation' (the real default of memory_write_tools.py:96). On the project Memory tab: the footer says '4 of 30 notes, the runlog included'; the reader line separates 'facts checked <date>' from 'not confirmed by you'; a long Facts to check preview says it continues; Confirm comes first among the note actions. **Depends on:** ⛓P24.67. Kritik yol. **Judge defects (round 2):** XF-13, XF-14.

- **Design:**
  - Move memory-review.tsx:155-178 `Diff` to panel/src/projects/memory/diff-view.tsx (`UnifiedDiff`, one empty text 'No visible change.'); use it in memory-review.tsx and for the held edit 'Change' block in actions/inbox-detail.tsx:719-727.
  - New panel/src/projects/memory/sources.ts `sourceWords(source)`: 'conversation' becomes 'the conversation with the agent', any other source stays verbatim (S-08). Trail inbox-detail.tsx:790-799 reads 'It cites the conversation with the agent; MIA keeps no copy of it' when that is the only source, else 'It cites ' plus the joined words, with sql: and repo: sources linked through the exported memory-history.tsx `Source`; memory-review.tsx:268 and memory-history.tsx:96 use sourceWords.
  - memory-tab.tsx:464-492 `Usage` gets the active notes; when an active runlog note exists the line ends ', the runlog included'. These are counts of MIA's own items, not a metric (U-01).
  - memory-tab.tsx:602-611 provenance: 'facts checked <date>' replaces 'verified <date>', and the confirmation part goes last as 'not confirmed by you' or 'confirmed'; FactChanges label memory-review.tsx:190 'Verified' becomes 'Facts checked'.
  - memory-review.tsx:699-705 (and the diff view): `useOverflows(ref)` (scrollHeight > clientHeight with a ResizeObserver) shows 'The note continues. Scroll inside the box to read the rest.' under the box, referenced by the box's aria-describedby, plus a bottom fade.
  - memory-tab.tsx:716-768 NoteActions order: Confirm, Edit, History, Archive or Restore, then Delete.
  - docs/panel/panel.md Memory and Approvals text updated; RUNLOG notes the changed expectations (actions.test.tsx:1580, memory.test.tsx:276, :288, :357). R-MCP: none (panel text and layout; memory tools keep raw `sources` and `verified_at`).
- **Test (red first):**
  - actions.test.tsx (red first): the held memory trail with sources ['conversation'] reads 'It cites the conversation with the agent; MIA keeps no copy of it' and never 'It cites conversation'; with ['sql:q_1','conversation'] it reads 'It cites sql:q_1, the conversation with the agent' and sql:q_1 links to /data.
  - actions.test.tsx (red first): inside getByLabelText('Change'), '+- Launch in Tokyo first.' has text-success, '-- Launch in Osaka first.' has text-destructive, and the '--- r2' and '+++ held write' headers have neither.
  - memory.test.tsx (red first): the footer with a runlog note reads '38,400 of 80,000 bytes · 4 of 30 notes, the runlog included'; without one, '… · 3 of 30 notes'.
  - memory.test.tsx (red first): an unconfirmed note with verified_at reads 'Revision r3 · updated 2026-12-10 · by Claude Code · facts checked 2026-12-09 · not confirmed by you', and the line has no 'verified'; group 'Note actions' lists ['Confirm','Edit','History','Archive'] for an unconfirmed note and ['Edit','History','Archive'] for a confirmed one.
  - memory-review.test.tsx (red first): with scrollHeight 800 and clientHeight 320 stubbed, the 'Body at r1' box is described by 'The note continues. Scroll inside the box to read the rest.'; with equal heights, no such line. The fact-change row reads 'Facts checked: … → …'.
- **Accept:** infra/scripts/gate verify:task panel/src/actions/actions.test.tsx panel/src/projects/memory/memory.test.tsx panel/src/projects/memory/memory-review.test.tsx panel/src/projects/memory/memory-history.test.tsx PASS; media:check PASS (re-render README stills if flagged). No critical-path area gate (panel/src only, backend/mia/memory untouched).

<a id="p2470"></a>
## P24.70 — A tab clicked with the mouse shows only its underline; the Guardrails ceiling note sits on its own line.

**Goal:** Clicking 'Access tokens' on /agents (and any tab on Data or Approvals) no longer draws the 4-sided focus ring. Radix calls focus() on mousedown, and Chromium then matches :focus-visible. Keyboard focus keeps the ring. On /actions/guardrails, 'Campaigns appear here after Google Ads syncs.' reads as one line under the Ad account, Ceiling and Save row instead of squeezed between two controls. **Depends on:** —. **Judge defects (round 2):** XF-15.

- **Design:**
  - panel/src/components/ui/tabs.tsx TabsTrigger: onPointerDown sets data-pointer-focus on the trigger; onKeyDown and onBlur remove it (compose with props handlers). The ring classes become `not-data-[pointer-focus]:focus-visible:ring-2 not-data-[pointer-focus]:focus-visible:ring-ring`. The underline and segment styles are unchanged.
  - panel/src/actions/write-settings.tsx:624-627: move the waiting note to the end of the ceiling form as `<p id={waitingId} className="basis-full text-sm text-muted-foreground">`; drop mt-6 and max-w-xs; keep the aria-describedby links of the disabled inputs and 'Save ceiling'.
  - R-MCP: none (style and layout).
- **Test (red first):**
  - navigation.spec.ts (red first): on /agents, a mouse click on tab 'Access tokens' leaves its computed box-shadow 'none'; ArrowLeft then focuses 'Connect your agent' with a non-'none' box-shadow. Built as: a key press first (Chromium keeps the keyboard modality, which is when the ring showed), and 'none' read as every box-shadow layer transparent, because Tailwind composes the shadow from transparent layers.
  - kit.test.tsx: pointerdown on a TabsTrigger sets data-pointer-focus, and a keydown removes it.
  - actions.test.tsx near :1020 (red first): the note 'Campaigns appear here after Google Ads syncs.' follows the 'Save ceiling' button in document order and has class basis-full; the :1028 accessible-description assertion stays green.
- **Accept:** infra/scripts/gate verify:task panel/src/components/ui/kit.test.tsx panel/src/actions/actions.test.tsx PASS; pnpm -C panel e2e --project navigation PASS; media:check PASS. No critical-path area gate.

### Round acceptance

- Every task's red-first test was red before its code and is green; `mcp:parity`, `panel:security`, `writes:guard`, `writes:recovery`, `isolation:test`, `egress:test`, `media:check` and `docs:check` are green; the panel budget passes (first load under 300 KB).
- Both scored rounds are in RUNLOG with their scores; every verified defect is a checked task (P24.22–P24.70); the owner chooses at approval point 2 (M43).
