# ADR-0060: Panel information architecture: Home at `/`, Activity, one Approvals inbox, a three-pane Data explorer, Agents & access, System and security

> Last updated: 2026-12-21 — public-readiness plan · Status: Accepted by the plan (CEO answers P1–P12 and owner default S10 of 2026-12-21, approved with the plan by the owner on 2026-12-21) · Source: the CEO plan of 2026-12-21, its UX audit, design research and panel judges ([research pack](../../research/public-readiness-2026-12/README.md)) · Amends the sitemap of [ADR-0035](0035-panel-visual-language-shell-and-provider-marks.md); keeps [ADR-0006](0006-single-user.md), [ADR-0044](0044-human-approval-over-mcp.md), [ADR-0046](0046-agent-first-setup-and-mcp-parity-rule.md), [ADR-0052](0052-agent-memory-writes-direct-revisioned-labelled.md) · Tasks: P20.05, P24.01–P24.12 in [TODO.md](../../../TODO.md) · Touches U-01, U-02, U-08, U-09, R-MCP

## Context
- **The panel reads as a settings app.** It does not show whether data is fresh, what agents did, or what waits for the human. `/` is the Projects list (`panel/src/routes/home.tsx`, `HomePage` renders `ProjectsList`); the sidebar groups are Work (Projects, Approvals, Data), Setup (Connections, Needs project assignment, Agents) and System (Settings) (`panel/src/shell/nav.ts:30-53`). Agents, the product's main actor, sit under Setup.
- **The Data page is one column** of about 46,781 px on the demo (`panel/src/data/data-page.tsx`).
- **Held memory writes have no place to be decided.** Agent writes that change owner-confirmed text are held as proposals (`backend/mia/memory/policy.py:29-66`); the review queue is the open task P19.04.
- **No page shows system safety**: backup target and last backup, key state, two-step sign-in, sessions, the write master switch and its history (judge defect J-22).
- **R-MCP** ([ADR-0046](0046-agent-first-setup-and-mcp-parity-rule.md)) requires every panel route to ship with its MCP tool or a documented human-only exception and a row in `docs/mcp/panel-parity.md`.
- Three persona judges and a cross-family judge scored the current panel 4.17–4.83 and the redesign 7.33–8.33; their defects J-11…J-22 and J-40 are acceptance items of the P24 tasks.

## Decision
- **Sitemap and labels.** Sidebar: **Home** `/` · **Approvals** `/actions` · **Activity** `/activity` · **Projects** `/projects` · **Data** `/data` · **Connections** `/connections` · **Agents & access** `/agents` · **Settings** `/settings/*` (System and security inside it). The paths agents already receive do not change: `/actions/$proposalId` (from `actions_propose`), `/agents`, `/actions/guardrails`, `/connect/$linkId`, `/confirm/$linkId`, and `/mcp` stays the MCP endpoint. The Projects list moves from `/` to `/projects`; `/projects/$projectId/*` stays. Memory stays a project tab, linked from Home. "Needs project assignment" leaves the sidebar and appears in Home's "needs you" list.
- **Shell.** One system, two themes from the ADR-0057 tokens; the default theme follows the OS. A freshness pill in the top bar on every page with four states, **Fresh / Quiet / Failing / Off**, each an icon plus a word; Quiet never uses the warning colour (J-21). Counts in the pill and on Home name what they count (connections, or project × source) (J-16).
- **Home `/`.** Answers "is MIA working, what did my agent do, does anything need me": a "needs you" list (proposals, held memory writes, failing keys, open credential links, unassigned entities), freshness per project and source, recent agent activity, memory changes. First-run and demo states replace the body (connect your agent; demo range and starter questions). **Operational facts only** (U-01): times, states and counts of calls, rows, notes and items; no spend, revenue, rate or query result.
- **Activity `/activity`.** One stream of agent calls (from the MCP call audit), human decisions, memory changes, source events and access events, with the token or client name and the project. Filters and an export (CSV or JSON lines). The one human actor is the administrator.
- **Approvals `/actions`: one inbox** for ad-change proposals and held memory writes, with every state: pending, live value changed, expired, applied with read-back, apply failed, read-back mismatch, rejected (five reason codes plus free text, audited, visible to the agent), and the trail on each (who, when, which tables were read) (J-12, J-15). Deciding stays human: approve or apply goes through MIA's own page with re-authentication every time (owner decision M31 option 1, ADR-0044); accepting or keeping a held memory write is a panel decision (owner decision M40 at the TODO recommendation, ADR-0052).
- **Data `/data`: a three-pane explorer** (P20.05): schema tree, table preview with provenance, column notes; freshness in its own tab; the project scope visible; the SQL shown equals the rows shown (J-19); the page fits in two screens.
- **Agents & access `/agents`:** tokens and OAuth clients with scopes, projects, expiry and last call; create (shown once on MIA's page, P17.21) and revoke; a copyable hand-over prompt.
- **System and security** (under Settings): backup target and last backup, master-key state, two-step sign-in, sessions, the write master switch and its history (J-22). Home's "Settings →" links here.
- **Human pages at 390 px** (P24.07): credential entry, approval review and admin setup render outside the shell, work at phone width with no overflow, have an exit and every state (wrong or expired code, apply failed, read-back mismatch, session expired); the drawn lockup on them is `M.I.A` (J-40); "or your password" appears only where a password field exists (J-14).
- **One administrator.** No second human, roles or named teammates on any screen this round (ADR-0006); mockup examples of a second user are cut (J-11).
- **Every mockup annotation is built or cut** (J-11); no "PROPOSED" tag ships. Internal words (generation numbers, tool names, internal IDs) do not appear in operator text (J-18). A command palette and empty states follow the core screens (P24.08).
- **MCP counterpart of each page (R-MCP).**

| Page | MCP counterpart | Human-only part (exception row) |
|---|---|---|
| Home `/` | `sync_status`, `actions_list`, `activity_list`, `memory_index`, `unassigned_list`, `setup_status` | none: Home only reads |
| Activity `/activity` | **`activity_list`** (new, scope `read`, project-scoped, same filters and export format; a `read` caller gets its own calls, its projects' events and other tokens' calls as tool name and time only; access events and other tokens' arguments only for `admin`, as the call audit `mcp_calls_list` is admin-only today) | none |
| Approvals `/actions`, `/actions/$proposalId` | `actions_list`, `actions_get`, `actions_cancel`, the per-action review link (P17.27); a read of held memory writes with their state (P19.04) | approve/apply (`panel-only: approval`, U-02); accept or keep a held memory write (`panel-only: approval`, ADR-0052) |
| Projects `/projects`, project tabs | `projects_list`, `project_overview`, memory read tools | memory confirm stays as ADR-0051 decided |
| Data `/data` | `catalog_list`, `catalog_describe`, `sql_query`, `sql_page`, `sync_status` | none |
| Connections | `connections_list`, `connection_get`, `sources_catalog`, `connection_test` | credential entry on MIA's page (ADR-0043) |
| Agents & access `/agents` | `tokens_list` (gains expiry and last call), `token_revoke`, `mcp_token_create` (P17.21), `oauth_clients_list` | the token is shown once on MIA's page, never in a tool result (U-08) |
| System and security | `settings_get`, `backups_list`, `system_doctor`, `guardrails_get` (with the switch history) | sign-in, TOTP, sessions and turning the write master switch on (`panel-only: session` or `approval`) |

## Alternatives
- **Keep Projects at `/` and add a dashboard tab:** the first screen would still not say whether MIA works or what needs the human.
- **A business dashboard on Home (spend, revenue, ROAS tiles):** forbidden by U-01 and ADR-0007; the agent answers business questions, the panel shows operations.
- **Separate inboxes for ad proposals and memory reviews:** two places to check for "what waits for me"; the judges asked for one.
- **Multi-user roles now:** the mockups' second human read well, but MIA is single-user by ADR-0006 and roles are a deferred decision with a demand trigger.
- **Activity inside Agents:** activity covers decisions, memory and sources too, not only agents; it needs its own page and tool.

## Consequences
- `nav.ts`, the router and the shell change; e2e selectors and copy tests are updated in the task that changes them (no test deleted, no threshold lowered).
- New backend reads: `activity_list`, token `expires_at` and `last_call_at`, `project_id` on call records, a held-writes read, reject reason codes, the switch history. Each ships with its tool, parity row, `docs/mcp/tools.md` section and instructions update in the same task.
- `docs/panel/panel.md` gets the new sitemap; ADR-0035's sitemap paragraph is superseded by this one, its components and rendered-contrast rules stay.
- The capture pipeline (P20.01) must be green before the redesign so every changed screen has a before and after image.

## Enforcement
Planned with P24.01–P24.12 and P20.05: `mcp:parity` (every new route and operation mapped; `activity_list` documented), `writes:guard` (no approve tool; the approval inbox reaches `ApprovalService` only from the panel), `isolation:test` (`activity_list`, the held-writes read and Home counts stay inside the caller's projects), `metrics:guard` and a Home test that no business number is rendered (U-01), `secrets:test` (no token on Agents & access after creation), the rendered-contrast e2e and theme pairs, axe on every page, a Playwright 390 px overflow test for the human pages, `lang:check`, `pnpm budget`.
