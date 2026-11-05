# P13 task specs (P13.01–P13.17)

> Last updated: 2026-11-05 — P13.16 verification round 1
> Source: the P13 registration (ADR-0034, ADR-0035, ADR-0036) and the P13 phase review; tasks in [TODO](../../../TODO.md).

The full acceptance text of each P13 task as registered; TODO keeps one line per task. Polish tasks P13.18–P13.24: [polish-round1.md](polish-round1.md).

## P13.01 — Theme tokens and rendered contrast.

New semantic token set in `panel/src/index.css` for light and dark per ADR-0035 (primary accent-600/300, slate neutrals, success/warning/info/destructive + soft variants, sidebar tokens, real dark surface steps incl. dialogs/popovers); 2 px borders on inputs, selects, outline buttons, checkbox, radio, switch; `theme.test` pairs extended; new Playwright e2e renders a token specimen at DPR 1, 1.25 and 2 and asserts every control boundary ≥ 3:1 and text pair ≥ 4.5:1 as rendered (regression for O-01).

## P13.02 — Component kit and icons.

The ui-stack §2 "now" components in `panel/src/components/ui` adapted to the panel gates (SPDX, no raw colours, focus ring, tokens); sonner without next-themes; lucide-react named imports; no /dev gallery route (prod stays clean), a vitest render test per component instead; `pnpm budget` ≤ 300 KB (target ≤ 260 KB) recorded.

## P13.03 — Brand logo C and provider marks.

Replace `docs/assets/brand` mark/logo/logo-dark with logo C (one tile treatment that reads on light and dark, ADR-0036), copy to the site per `BRAND_COPIES`, panel favicon and a logo component the sidebar uses in P13.04; `test_brand.py`, `site:check` pass. `panel/src/sources/provider-marks.ts` registry + bundled SVGs for all 18 providers by the ADR-0035 source rule (official vendor file → Simple Icons 16.36.0 path → the SVG the vendor serves on its own site → monogram fallback with a `reason`; never trace a raster, redraw or invent a mark), real logos wherever a tier yields one (owner decision); multi-colour marks unchanged on a light tile in both themes; monochrome marks fill with a new `--mark-ink` token, exactly black in light and white in dark (never `currentColor`: AppLovin forbids recolouring, AppsFlyer allows black or white only); NOTICE section with each mark's tier, URL and fetch date and "trademarks belong to their owners; used only to identify the service; no endorsement"; a registry test that every provider has a `source` or a monogram `reason`; the raw-colour test exempts only the marks folder.

## P13.04 — App shell and routes.

Left sidebar (logo C from P13.03 in the header, project switcher, Work/Setup/System groups, Approvals and Needs-assignment badges, account menu with theme + sign out + version) on every signed-in page; breadcrumb; URL-backed project tabs `/projects/$id/{overview,sources,apps,repos,skan,settings}`; redirects (`/projects/$id` → overview, `/unassigned` → `/connections/unassigned`); navigation labels Agents and Approvals with unchanged `/actions/*` and `/agents` paths (the pages behind them are rebuilt in P13.11 and P13.12); wizard and login outside the shell; keyboard/focus order; axe passes; e2e covers navigation from every page.

## P13.05 — Master-key backup contract B (backend).

ADR-0034: `POST /api/setup/master-key/confirm`; re-authentication for a re-download after the first serve; download closed with 410 when the wizard completes; `GET /api/setup` reports `served_at`/`downloadable`; regression tests: re-download before confirm, refused second download without re-auth, 410 after completion, an interrupted first response leaves the key downloadable; `docs/security/secrets.md` + `panel.md` updated. Kritik yol.

## P13.06 — Setup wizard.

Back on every step (disabled with a reason on step 1) with the line "Going back doesn't delete what you saved", step in the URL, grouped vertical stepper, completed steps clickable, "Save and exit"; key step with the contract-B gate, Retry on error, "Download again", a "Continue without a backup?" alert dialog with Cancel; demo-or-source after the project step; "Finish setup" enabled only after a token exists; Done shows what was created + a setup checklist; auth state refreshed after the password step so Sign out shows; a test per bug (checkbox-only gate, no Back, Finish without token, missing Sign out).

## P13.07 — SourceCatalog and provider dialog.

One component for the wizard Sources step, the project Sources tab and Connections: search ("/" shortcut, example placeholder), category chips with counts, Shared / Project-only legend ("Shared: connect once, assign to the projects you choose"), tiles with the P13.03 provider marks and states (Connected, expires in N days, ~2 min), built-in ECB tile, Close + Esc; provider dialog Connect → Choose/Assign → Done with only required fields visible, a "How to get the key" collapsible, optional fields under "More options", test on save; a connected source opens in Manage mode, never a second Connect; U-09 and Shared/Project-only semantics unchanged; e2e asserts Sources fits one screen (≤ 1.2 viewport heights without the dialog) and the dialog shows exactly one provider form; "(optional) (optional)" fixed at the root with a test.

## P13.08 — Home and project overview.

Projects page with project cards (app monograms + platform badges, connected source marks, status with icon + text), a "Finish setting up" checklist computed from real state (no contradictions) and a "Needs your attention" list with one fix action per row; project Overview tab; empty states; `metrics:guard` passes, no business numbers (U-01).

## P13.09 — Apps.

Add/edit app in a dialog (platform cards, bundle/package ID, paste a store link to fill IDs), app rows with a monogram icon; `GET /api/projects/{id}/apps/{app_id}/icon` returns 404 until a connector supplies an icon and the panel falls back to the monogram; tests.

## P13.10 — Connections.

List (logo, kind badge, status, last sync, assigned projects), connection detail header with Test / Discover / Assign and sections Assignments · Data feeds · Credential · Writes · Errors, "Needs project assignment" page at `/connections/unassigned`; empty states with an action.

## P13.11 — Agents page.

Tabs Connect a client · Access tokens · Recent calls; client tabs Claude Desktop, Claude Code, ChatGPT, Cursor, Other with per-step Copy (copied text has no `$` prompt), the real endpoint and the new token where the client accepts it, and a check step per client (Claude Code: run `/mcp` and see `mia` connected); "Waiting for first call…" → "Last call N min ago" from the existing call log; try-asking prompts under the line "MIA stores the data; your agent does the math" (U-01); token shown once (U-08 copy); terminal blocks meet AA.

## P13.12 — Approvals, Data and Settings in the new shell.

Approvals list/detail restyled (U-02 and S-05 behaviour unchanged, `writes:guard` passes); write master switch on its own `/actions/guardrails` page with a confirm dialog; Settings split into sub-pages (general, security incl. the key file path, backups, repos, logs, about); compact Data tables with mono identifiers.

## P13.13 — States and motion.

Shared empty/loading (skeleton after 300 ms)/error patterns and toasts on every page; motion per the design spec (dialogs, sheet, stepper, status change) with a prefers-reduced-motion fallback test.

## P13.14 — Copy pass.

Apply the glossary, the [copy audit](../../research/panel-ux-2026-11/copy-audit.md) and the persona general rules to every panel string; sentence case; verb-first buttons without "the"; shorten the `connector.yaml` setup guides shown in the panel (named destinations instead of "Official setup guide 1–4"); `lang:check` passes.

## P13.15 — Screen capture harness.

A Playwright script (e2e project, not in the default run) starts a fresh fixture instance, walks setup → project → app → source (fake API) → agent token and captures every page and dialog at 1440×900 in light and dark into a git-ignored folder; used for the persona verification tour and the G-JUDGE gate.

## P13.16 — End-to-end persona flow and round gates.

A Playwright + MCP client e2e on a fresh instance: setup with the key backup (download, tick, Continue), project, app, RevenueCat dialog (fake API), Google Ads assignment (fake API), agent token, then a real MCP client call to `/mcp` with that token and a first question (a read tool answer with provenance, U-03); then, on P13.15 captures, the persona verification tour (same persona, changed screens only) and G-JUDGE (two judges, one from another model family: mean ≥ 8, lowest dimension ≥ 6, empty defect list; or the owner's chosen version with its defects closed), results added to [judging](../../research/panel-ux-2026-11/judging.md); the light and dark captures go to the owner for G-VISUAL (M25).

## P13.17 — App-edit test picks apps by id.

`test_projects_api.py:332` read `apps[1]` of a list sorted by random `app_id`, so K2 failed at random; fixed in 4f194d8 (both id orders pinned). Kaynak: P13 faz review.

## P13.29 — Scope ceiling campaign names to the ceiling's connection.

`campaignNames` in `panel/src/actions/write-settings.tsx:467` keys only by `campaign_id`, so with Google Ads and Meta Ads campaigns that share an ID (123) the later account overwrites the earlier name and an existing ceiling (and its Remove button) shows the other platform's campaign name; resolve names by the ceiling's `connection_id` and campaign ID, with a test of two connections sharing a campaign ID. Kaynak: P13 faz review.

## P13.30 — Ceiling campaign picker survives a truncated campaign list.

`backend/mia/panel_api/actions.py:656` ignores `truncated`: with 5,000 Apple Ads campaigns and one Google Ads campaign the platform-ordered query returns only Apple rows, so the Google account gets an empty picker, a disabled Save ceiling and a "wait for sync" note although it has synced data, and manual entity entry was removed; page the lookup or scope it per connection, with a test at the cap. Kaynak: P13 faz review.

## P13.33 — Host-side key location in the copy-key command.

`copyKeyCommand(key.path)` in `panel/src/settings/settings-page.tsx:435` builds the `scp` line from the in-container path: with the supplied Docker Compose deployment `key.path` is `/run/secrets/mia_master_key`, while the host file is `./mia_master_key` beside `deploy/compose.yaml` (or `MIA_MASTER_KEY_FILE`), so the `scp` line fails on the host; resolve the host location or give container-aware steps (`docker cp`), with a test for the Compose secret path. Kaynak: P13 faz review.

## P13.34 — Log redaction keeps formatter arguments.

`scrub_record` (`backend/mia/vault/redact.py:84`) sets `record.args = None` once any secret is registered, so uvicorn's access formatter (`recordcopy.args` unpacked into five fields) raises `TypeError` and prints "--- Logging error ---" for every request after the first saved credential (seen in the P13 capture runs); keep the record's argument tuple with each string argument redacted (and the template redacted) when a formatter needs it, never let a secret through; regression test: with a registered secret, a `uvicorn.access` record formats without error and contains no secret, plus the existing redaction tests. Kritik yol. Kaynak: P13.16 CEO check.
