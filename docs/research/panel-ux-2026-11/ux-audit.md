# Panel heuristic UX audit

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: panel code at `panel/src/**` (commit `1ff5e29`), `backend/mia/panel_api/setup.py`, `backend/mia/state/setup.py`, `backend/mia/panel_api/forms.py`, `backend/mia/connectors/*/connector.yaml`, `docs/panel/panel.md`; persona tour screenshots 01–43 and `metrics.txt` (raw material kept outside the repo).
> Paths under `raw/` name evidence files (fetched pages, logs, scripts, screenshots); they are raw material kept outside the repo.

Scope: every route in `panel/src/router.tsx` (`/`, `/setup`, `/login`, `/projects/$projectId`, `/connections`, `/connections/$connectionId`, `/unassigned`, `/data`, `/settings`, `/agents`, `/actions`, `/actions/$proposalId`, `/oauth/callback`, plus not-found) and the setup wizard (`panel/src/setup/wizard.tsx`, `panel/src/setup/steps.ts`). Method: I read the code, checked the screenshots, ran a contrast calculation on the `index.css` tokens, and traced the master-key flow to the backend. The app was not run in a browser for this audit. Where a claim depends on browser behaviour, it says "not verified in a browser".

Severity: **blocker** = stops the owner from finishing a core job or risks losing data for good. **major** = a core job is confusing, slow or error-prone. **minor** = friction or polish.

Owner items covered: O-02 (wizard and key), O-03 (project and app creation), O-04 (shell and navigation), O-05 (Sources). O-01 (visual language) is covered only where it affects usability: contrast, affordance and states.

---

## 1. Summary

1. **The panel has no app shell.** `RootLayout` (`panel/src/routes/root.tsx:18-21`) renders only the theme select and Sign out. The only section navigation is a row of six underlined links inside the Projects page (`panel/src/projects/projects-list.tsx:27-46`). Every other page has a single "All projects" breadcrumb, so moving between sections always means going back home first. There is no "Projects" item, no active state, no logo and no project switcher.
2. **The wizard is one-way.** None of the 9 steps has a Back, Cancel or Exit control. The step list is plain text (`wizard.tsx:36-62`). Continue on the master-key step is gated only by the checkbox, not by the download (`wizard.tsx:302-316`). After the wizard, no UI offers the download again, even though the server still allows it while the key has not been downloaded (`setup.py:236-249`, `state/setup.py:79-92`).
3. **Sources is a 16,000 px wall.** Every provider's guide and full credential form renders inline on the project Sources tab and on wizard step 6. Measured: 16,054 px, 82 inputs, 4,381 words, 17 providers (metrics.txt). The tab offers two unrelated ways to bind the same thing: a free-text "Part ID" form (`sources-editor.tsx:129-190`) and discovery's "Mark for this project" (`source-cards.tsx:449-462`).
4. **The tokens hide the structure.** `--border` is 1.26:1 against the background in light mode and 1.25:1 in dark. `--muted` is 1.09:1 in light and 1.31:1 in dark. So cards, table rules, notices and the boundary of every **outline button** are close to invisible. The theme test does not check `border` (`theme.test.tsx:36-47`).
5. **15 doubled "(optional) (optional)" labels across 9 connectors.** The YAML titles already contain "(optional)" and the panel appends it again (`source-cards.tsx:289`, `connection-page.tsx:182, 387`).

---

## 2. Findings by screen

### 2.1 Setup wizard (`/setup`, `panel/src/setup/wizard.tsx`, screenshots 01–15)

| # | Where | Finding | Sev | Recommended pattern |
|---|---|---|---|---|
| W-01 | `wizard.tsx:624-746` (whole wizard); every step's only button is forward (`:83`, `:154`, `:257`, `:314`, `:396-403`, `:477`, `:493`, `:516`, `:539`, `:601`, `:615`) | **Dead end: no Back, Cancel or Exit on any step.** `setStep` is only called with forward values (`:664`, `:676`, `:687`, `:697`, `:705`, `:715`, `:723`). The progress list (`:36-62`) is non-interactive `<li>` text. | blocker | A wizard frame with "Back" (secondary, left) and the primary action (right) on steps 2–8. Completed steps in the stepper become links. Steps that cannot be redone (password created, key downloaded, mode chosen) say so on the step instead of silently locking. Add a "Save and exit" that leaves the wizard resumable (`resumeStep`, `steps.ts:24-30`, already supports this). |
| W-02 | `wizard.tsx:302-316` | **The master-key gate checks the checkbox, not the download.** `disabled={!stored}`; `downloaded` (`:250`) is never part of the gate. The owner ticked the box and continued with no file (brief item 2). | blocker | Gate Continue on `downloaded \|\| !key.downloadable`. Keep the checkbox disabled until the download finishes ("Download the key first"). If he tries to skip, show a blocking confirm with "Download key" / "Continue without key". |
| W-03 | `setup.py:236-249` (no `_require_open`), `state/setup.py:71-92`, `settings-page.tsx:299-334` | **The key can be downloaded again server-side, but no UI offers it.** If the owner skipped the download, `downloadable` stays `true` and `POST /api/setup/master-key` still works after the wizard. But Settings → Security shows only the key ID, source, path and rotation (`settings-page.tsx:307-333`). It has no download button and no text explaining where the key lives. | blocker (data-loss risk) | Settings → Security → Master key: when `setup.master_key.downloadable` is true, show an amber callout "Your master key has not been backed up" with a "Download key" button. Same one-time rule, and no change to U-08 because the key is not a saved credential. Also show "The key file is on the server at `<path>`; copy it from there if needed" (the path is already in `state.security.master_key.path`). |
| W-04 | `wizard.tsx:235-244` with `setup.py:243-249` | **The one-time download is spent before the browser has the file.** The server claims the download (compare-and-set) and then streams the bytes. The client calls `URL.revokeObjectURL` synchronously right after `anchor.click()`. If a browser cancels the save, the claim is already spent and the UI cannot offer the key again. Not verified in a browser. | major | Revoke in a `setTimeout` (or on `focus` return), keep the Blob in memory, and offer "Save again" from that in-memory Blob while the step is open. Also offer "Copy key" (base64) for password managers. |
| W-05 | `wizard.tsx:280-318`, screenshot 04 | The key step doesn't explain *what the key is for* or *when you'd need it*. The only warning is a neutral grey box (`:286-288`, `border-border`, 1.26:1). The persona (review-batch1 #3) could not judge how careful to be. | major | Lead with a one-line purpose: "You need it to restore MIA on a new server." Use a warning callout (icon + amber tint + bold first sentence). Move the key ID to Settings. Give the file an extension and say where it was saved (`KEY_FILE_NAME = "mia_master_key"`, `:33`). |
| W-06 | `wizard.tsx:161-231`, screenshot 03 | The TOTP sub-step keeps the h1 "Admin password". "Skip" is the filled primary button and "Set up two-factor sign-in" is outline (`:196`, `:257`), which nudges him away from 2FA. The h3 at `:190` skips h2. No QR code, only the `otpauth://` URI as text (`:206`). | major | Make it its own step titled "Secure your account" with 2FA as primary and "Skip for now" as a text link. Render a QR code as inline SVG (bundled encoder, no third-party host, U-05). |
| W-07 | `wizard.tsx:388-406`, `panel.md:51` | The "Demo or source" fork is one sentence and two buttons. It is irreversible: "The other mode is refused once demo data or a project exists" (`panel.md:51`). The demo-done text promises "You can remove it later" (`:373-376`), but no removal path exists: no route in `panel/src`, no endpoint in `panel_api`, and only the writer subcommand at `cli.py:464`. Whether removal is planned is not known. | major | Two choice cards, "Explore with demo data" and "Connect my apps", each with what happens and whether it can be undone. Either build "Remove demo data" (Settings) or delete the promise. |
| W-08 | `wizard.tsx:483-495`, screenshot 08 | The apps sub-step: Continue is enabled with zero apps (`:493`). The add-app form and Continue are both filled primaries. The step heading stays "First project". | major | Primary "Add app" inside the form. Make Continue secondary until at least one app exists, or confirm "Continue without an app?". Show each added app as a row with a platform icon. |
| W-09 | `wizard.tsx:500-519` → `SourceCards` | Step 6 renders the full catalog inline: 15,964 px, 79 inputs, 69 links, 4,414 words (metrics.txt). Continue and the "add later" note sit only at the very bottom (`:513-516`). | blocker | The catalog pattern from §4: logo grid with search, a dialog per provider, and "Skip for now" in the step footer, which stays visible. |
| W-10 | `wizard.tsx:546-603` | "Finish setup" is enabled before any token exists (`:601`). The claude.ai/ChatGPT block refers to "the endpoint above" when there is none yet (`:588-599`). "Settings" is named but cannot be reached from inside the wizard. | major | Show the remote-client block only after a token is issued. Use tabs for the client snippets. Make Finish secondary, "Skip — connect my agent later", until a token exists. |
| W-11 | `wizard.tsx:608-620`, screenshot 15 | **The Done screen claims "MIA is ready" even with zero sources and no agent.** There is no summary of what was set up and no next step. | major | A setup checklist with real state: admin ✓, key backed up ✓/✗, project + N apps, sources connected (0 → "Connect RevenueCat"), agent token ✓, first MCP call seen (from the MCP calls API). The headline stays "Almost there" until a source exists. |
| W-12 | `root.tsx:18-21` + `sign-out-button.tsx:24` + `wizard.tsx:561-564` | There is no Sign out during steps 3–8. The cached auth status still says signed out until `finish()` invalidates it, so the button appears only on step 9 (screenshots 04–15). | minor | Invalidate `AUTH_QUERY_KEY` after the password step. Better, give the wizard its own chrome (logo + account menu) outside the app shell. |
| W-13 | `wizard.tsx:733-745`, screenshot 04 | The progress UI is 9 grey text items that wrap, with the current step in bold. There is no logo and no card. The theme `<select>` is native. | minor | A centered wizard card (max ≈ 640 px) with logo, a compact stepper ("Step 3 of 9" + bar), and the theme switch moved to the footer. |

### 2.2 Shell and navigation (`routes/root.tsx`, `projects/projects-list.tsx`, all pages)

| # | Where | Finding | Sev | Recommended pattern |
|---|---|---|---|---|
| N-01 | `root.tsx:18-21` | **There is no global navigation.** The header holds only Theme and Sign out. No logo or product name appears anywhere signed in, and no favicon exists (`index.html:1-13`). | blocker | An app shell (§3.2): sidebar with logo, project switcher, sections with active state, and an account menu. |
| N-02 | `projects-list.tsx:27-46`, screenshot 20 | The six section links (Connections, Unassigned, Data, Actions, MCP, Settings) exist **only on the home page**, as underlined inline text. "Projects" is not in the list, there is no active state, and the order mixes global setup (Connections, MCP, Settings) with data/approval work (Data, Actions) and an exception queue (Unassigned). | blocker | Group the items: **Work** (Projects, Approvals, Data), **Setup** (Connections, Agents), **System** (Settings). Unassigned becomes a badge-counted inbox under Connections (§3). |
| N-03 | Breadcrumbs: `connections-list.tsx:23-27`, `data-page.tsx:474-477`, `unassigned-page.tsx:202-205`, `actions-page.tsx:55-58`, `mcp-page.tsx:188-191`, `project-page.tsx:61-65`, `settings-page.tsx:65-68` | Every non-home page has a single "All projects" link (Settings says "Projects", `settings-page.tsx:66`), even when the page is not under Projects (Data, MCP, Settings). Going from Data to Actions takes two clicks via home. | major | Sidebar navigation removes this. Keep breadcrumbs only for true hierarchy (Project › Sources, Connections › Google Play, Approvals › Proposal 12). |
| N-04 | `actions-page.tsx:91-94` | The pending-approval count, the panel's most time-sensitive signal (U-02), shows only inside the Actions page. Nothing in the shell or on project cards shows it, although the spec asks for it (`panel.md:240`: project cards with "pending approvals"). | major | A count badge on "Approvals" in the sidebar and on project cards. A title prefix "(2) MIA" is fine (no notifications, per D-20). |
| N-05 | `projects-list.tsx:53-70`, `panel.md:240` | Project cards show only name, aliases and an apps line. The spec's "source statuses (green/yellow/red), pending approvals" are not implemented. The cards have no icon. | major | A card with a generated monogram tile (or the app icon once store discovery has it), per-platform badges, a sources health row (connected / failing / stale counts, status only, U-01-safe) and a pending-approvals badge. |
| N-06 | `project-page.tsx:20`, `panel.md:240` | The project tabs are Apps / Sources / Repos / SKAN schemas. The spec lists Sources, Apps, **Campaigns**, Repos, **Actions**, **Data**. Project-scoped Data and Actions exist only as global pages with their own scope select (`data-page.tsx:75-100`). | major | The IA in §3: global pages read the project switcher as their scope. Inside a project, "Proposals" and "Data" are filtered views of the same components. |
| N-07 | `project-page.tsx:41` | The tab state is `useState`, not the URL. Reload or Back loses the tab. The wizard text sends people to "the project's Sources tab" (`wizard.tsx:514`), but no URL points there. | major | Nested routes `/projects/$id/{apps,sources,repos,skan,settings}`. |
| N-08 | `index.html:7`, no `document.title` in `panel/src` | Every page is titled "MIA", which fails WCAG 2.4.2 and makes browser history and tabs useless. | minor | A per-route title: "Sources · Simple Kashbok · MIA". |
| N-09 | `projects-list.tsx:79-144`, `project-page.tsx:120-197`, screenshots 20–21 | The "New project" form and "Edit name and aliases" `<details>` are always on the page and take more space than the content. "Aliases" is jargon (persona #14). | minor | A "New project" button that opens a dialog with the name only, aliases under "More options". Project name and aliases move to a project "Settings" tab. |

### 2.3 Project › Sources (`projects/sources-editor.tsx`, `sources/source-cards.tsx`, screenshots 22, 23, 42)

| # | Where | Finding | Sev | Recommended pattern |
|---|---|---|---|---|
| S-01 | `project-page.tsx:103-111` → `source-cards.tsx:27-51`, `:61-119` | **Every provider renders inline with its guide, link list and full credential form.** There is no search, no filter, no collapse and no logos. Measured: 16,054 px, 82 inputs, 4,381 words, 17 providers (metrics.txt). Finding one provider means scrolling past all the others (brief item 5). | blocker | Catalog grid → dialog (§4). Each tile shows only the logo, name, category, a "Shared account"/"Per project" badge and status. |
| S-02 | `sources-editor.tsx:129-190` vs `source-cards.tsx:377-462` | **Two competing bind flows on one tab.** The top form asks the user to pick a connection, then a "Part" from all 11 selector types (not filtered by source, `:164-168`), then to *type* the ID ("act_1234", `:172-175`). Further down, the discovery table offers "Mark for this project" with the real IDs. | major | One flow: discovery checklist in the provider dialog. Manual ID entry becomes a fallback link ("Can't find it? Enter the ID") whose selector types are filtered by the connection's source. |
| S-03 | `source-cards.tsx:73-77` | "Account-level: connected once, then the part that belongs to this project is marked." / "Project-level: this project's own key." is internal vocabulary, repeated on every card. | major | Badges with a tooltip: "Shared account — connect once, pick this project's apps/ad accounts" vs "Per project — each project has its own key". |
| S-04 | `source-cards.tsx:121-154` | The guide shows every step expanded, an "Open the console" link on every step and "Official setup guide 1..4" (`:148`) as link text, so the links have no meaningful names. | major | Collapse the guide under "How to get the key (~N min)". One "Open {Provider} console ↗" button. Name each guide link after its page title. |
| S-05 | `source-cards.tsx:274-306` | "How the panel and your agent refer to this connection." and "The credential is stored encrypted and never shown again…" repeat on every card. The connection name sits first, above the actual key fields. | minor | Say it once in the dialog footer with a lock icon. Prefill the name and move it under "Advanced". |
| S-06 | `source-cards.tsx:79-83` | The "Before you start" notice uses `bg-muted` (1.09:1 against white): it reads as plain text, not a callout. | minor | An info callout component with an icon and visible tint. |
| S-07 | `source-cards.tsx:401-408` | "Test the connection" and "Discover accounts and apps" are two separate outline buttons the user must know to click, in that order, after saving. Neither runs automatically on save. | major | Save runs the test automatically, then discovery. The dialog moves to a "Pick what belongs to this project" step. |
| S-08 | `sources-editor.tsx:70-72` + `:123-127`, screenshot 22 | Two empty-state lines stacked ("No source is bound…" / "No connection is available…") with no call to action. | minor | One empty state: "No sources yet" + primary "Add source" (opens the catalog) + 3 suggested providers. |
| S-09 | `sources-editor.tsx:107-114` | "Unbind" removes the binding immediately: no confirm, no undo, no word on what happens to data already pulled. | major | A confirm dialog that says what changes ("New pulls for act_123 stop counting toward Simple Kashbok; history moves with the next warehouse run"), or an undo toast. |

### 2.4 Project › Apps, Repos, SKAN (`projects/apps-editor.tsx`, `repos-editor.tsx`, `cv-schemas-editor.tsx`, screenshot 21)

| # | Where | Finding | Sev | Recommended pattern |
|---|---|---|---|---|
| A-01 | `apps-editor.tsx:156-180` | The "Store connection" select lists **every** connection the project can use, of any source (RevenueCat, Meta…), at `:174-178`. Choosing one does not list that store's apps: the user still types the bundle ID. The hint "Pick the app through a connected store account" (`:158`) promises a picker that does not exist. | major | With a store connection: show a searchable list of discovered store apps (icon, name, bundle ID). Without one: a manual form, and a line saying that connecting App Store Connect or Google Play fills these in. |
| A-02 | `apps-editor.tsx:61` | The app row shows `through ${app.connection_id}`, a raw ID, instead of the connection name. | minor | Show the connection display name with a link. |
| A-03 | `apps-editor.tsx:33-45`, `:64-70`; `repos-editor.tsx:80-94`; `cv-schemas-editor.tsx:119` | Remove app, Remove repo and Remove schema act on one click, with no confirm and no undo. Removing an app changes project mapping (U-09). | major | A confirm dialog for removals that change data mapping. Lighter removals can use an undo toast. |
| A-04 | `apps-editor.tsx:131-228`, screenshot 21 | The add form is always expanded under the list and is taller than the list. Platform is a bare radio pair. | minor | An "Add app" button opens a dialog with segmented iOS/Android buttons with platform icons. |

### 2.5 Connections (`connections/connections-list.tsx`, `connection-page.tsx`, screenshot 30)

| # | Where | Finding | Sev | Recommended pattern |
|---|---|---|---|---|
| C-01 | `connections-list.tsx:34-37` | **Dead end.** With no connections, the page says "Sources are connected from a project's source cards" but offers no button or link. A shared account (App Store Connect, Google Play, ad networks) cannot be connected from the global Connections page at all. | major | The same catalog dialog, opened from Connections in "no project" mode: connect a shared account, then "Assign to projects" (or leave it for later). |
| C-02 | `connections-list.tsx:56-64`, `connection-page.tsx:42-46` | Rows show the raw source ID (`(app_store_connect)`), the level as "Account"/"Project", and a raw `status` string. There are no logos. | major | Provider logo + display name, a status pill (Healthy / Needs attention / Untested / Expiring), and "Used by" project chips. |
| C-03 | `connection-page.tsx` (no `/test` or `/discover` call) vs `source-cards.tsx:346-375` | The connection detail page has no Test and no Discover. Those exist only on a project's source card. | major | Header actions on the detail page: Test, Discover, Assign to project. |
| C-04 | `connection-page.tsx:309-322`, `:356-357` | "Disable writes" deletes the write credential immediately ("The write credential was deleted"), with no confirm. | major | A confirm dialog that names the consequence ("You'll need to paste the write key again to re-enable"). |
| C-05 | `connection-page.tsx:182`, `:387` | The doubled "(optional) (optional)" also appears in the replace-credential and write-credential forms (see BUG-01). | minor | See BUG-01. |

### 2.6 Unassigned, Data, Actions, MCP, Settings, Login, Not found

| # | Where | Finding | Sev | Recommended pattern |
|---|---|---|---|---|
| G-01 | `unassigned-page.tsx:207-218`, screenshot 31 | A top-level item that is empty on a fresh instance, with a dense explanation and no next step. "Add one on a project's source cards first" (`:133`) is another dead end. | minor | Move it under Connections as "Unassigned (N)". Hide it or show it muted when N = 0. Add a CTA to the catalog. |
| G-02 | `data-page.tsx:479-490`, screenshot 32 | The empty state says "Tables appear after the first warehouse run" but gives no way to start one, check sync status or connect a source. | minor | An empty state with "Connect a source" and a link to the sync status. The status, freshness and row counts already shown are U-01-safe. |
| G-03 | `data-page.tsx:75-100` | The scope `<select>` (Portfolio / project) duplicates what a global project switcher would do. | minor | Read the scope from the shell's project switcher. |
| G-04 | `actions/write-settings.tsx:29-55` | The **write master switch** (S-05) is a bare native checkbox that sends `PUT` on change, with no confirm. It sits on the Actions page under the proposal list (`actions-page.tsx:109`). | major | A switch component with a confirm when turning **on** ("Allow approved changes to reach ad accounts?"). Move guardrails to "Approvals › Guardrails" or "Settings › Ad writes". |
| G-05 | `mcp-page.tsx:36-49`, `:62-69`; `oauth-section.tsx:170`, `:224` | Revoke token, Revoke client and Revoke access act on one click, with no confirm. Revoking takes effect on the next request and cannot be undone. | major | A confirm dialog that names the token and the clients that use it. |
| G-06 | `mcp/token-flow.tsx:30-57` | `navigator.clipboard.writeText(...)` has no guard and no `.catch`. On a non-secure origin (plain HTTP on a LAN IP) `navigator.clipboard` is `undefined`, so the click throws and shows nothing. "Copied" never resets. The token's button reads "Copy the Token configuration" (`:39`). Not verified in a browser. | minor | Guard it, fall back to selecting the text, add a toast, and reset after 2 s. Fix the label. |
| G-07 | `mcp/mcp-page.tsx`, screenshot 34; `router.tsx:93-98` | The route is `/agents` (because `/mcp` is the endpoint), but the label is "MCP". The page stacks endpoint, new-token form, token list, OAuth and recent calls in one column. | minor | Label it "Agents" (subtitle "MCP access") with sub-tabs Tokens / OAuth apps / Recent calls / Connect a client. "New token" becomes a button that opens a dialog. |
| G-08 | `settings-page.tsx`, metrics.txt (3,034 px, 12 sections), screenshot 35 | One long page: Public URL, Backups, Retention, Security (password, TOTP, sessions, master key), Update check, Repo read deny list, Logs, About. | minor | A settings sub-nav (left column or tabs): General, Security, Backups & retention, Repos, Logs, About. |
| G-09 | `routes/connections.tsx:21`, `routes/project.tsx:12`, and 22 `data === undefined ? null` sites (e.g. `projects-list.tsx:49`, `actions-page.tsx:90`, `settings-page.tsx:72`, `connections-list.tsx:34`) | **Loading renders blank.** Only 8 places show any "Loading…" text, and none uses a skeleton. On a slow server, pages look empty or broken. | major | A shared `<PageSkeleton>` and `<Empty>` / `<ErrorState retry>` component set, used everywhere. |
| G-10 | `routes/not-found.tsx:7-15` | Fine: a heading and "Back to start". | — | Keep it; render it inside the shell. |
| G-11 | `routes/login.tsx:18-30` | A bare form with no logo or card. Fine functionally. | minor | A centered card with the logo, same as the wizard frame. |

### 2.7 Cross-cutting: forms, help text, consistency, focus, motion

| # | Where | Finding | Sev | Recommended pattern |
|---|---|---|---|---|
| X-01 | `components/form.tsx:22-39`; whole panel | **Help text density.** Every field carries a hint paragraph, and most pages open with a 2–3 line explanation in internal vocabulary (e.g. `connections-list.tsx:29-32`, `unassigned-page.tsx:208-213`, `actions-page.tsx:61-64`). Wording is covered in `copy-audit.md` (sibling file). | major | A one-line page subtitle with "Learn more" to the docs. Hints only where the format is not obvious. Mark optional fields, not required ones. |
| X-02 | Only `Button` and `Input` exist (`components/ui/`) | Native `<select>`, checkbox, radio and textarea are styled ad hoc (`SELECT_CLASS`, `projects/shared.ts:8-9`). There are no Dialog, Sheet, Tabs, Badge, Card, Callout, Switch, Toast, Skeleton, Tooltip, Combobox or Empty components, so every pattern recommended here needs a primitive first. | major | Build a small kit (Radix primitives are already a dependency style, `@radix-ui/react-slot`). Budget: the current JS is 149,962 B gzip (`panel/dist/assets/index-B_aOdt4W.js`, built 2026-11-05 00:22) of the 300 KB budget, so ≈150 KB headroom. |
| X-03 | Button labels across the panel | Verb + article ("Create the project", "Add the app", "Save the connection", "Download the master key") and mixed capitalization ("Create a token", "Test the connection"). | minor | Verb + noun ("Create project"). See `copy-audit.md`. |
| X-04 | Focus | Good: skip link (`root.tsx:10-15`), focus moves to the step heading on step change (`wizard.tsx:638-645`), ARIA tabs with arrow keys (`project-page.tsx:46-57`), `focus-visible:ring-2` on Button/Input/select. Gaps: native checkbox and radio use browser rings, inline text links have no custom focus style, and future dialogs need a focus trap and return focus. | minor | Radix Dialog / Popover give the focus trap. Add a `focus-visible` ring to the link style. |
| X-05 | Motion | Only `transition-colors` on Button (`button.tsx:10`). Nothing to fix now. New dialogs, sheets and toasts must respect `prefers-reduced-motion`. | minor | Short fades/slides (150–200 ms) with a reduced-motion fallback. |
| X-06 | Headings | h1 → h3 skips (`wizard.tsx:190`, `:589`). In the Sources tab, "Connect a source" is a `<p className="font-medium">` (`project-page.tsx:107`) sitting above h2 category headings. | minor | A consistent page h1 → section h2 → card h3. |

---

## 3. Contrast in both themes (`panel/src/index.css:7-35`)

Computed from the OKLCH tokens (achromatic, so Y = L³; the dark border is 10% white composited in sRGB):

| Pair | Light | Dark | Needed | Used for |
|---|---|---|---|---|
| `border` vs `background` | **1.26:1** | **1.25:1** | 3:1 for a control boundary (1.4.11); none for pure decoration | Card outlines, table rules, notice boxes, **outline button borders** (`button.tsx:15`), the TOTP/key callouts |
| `muted` vs `background` | **1.09:1** | **1.31:1** | — (surface separation) | "Before you start" box (`source-cards.tsx:80`), code blocks, hover |
| `input` vs `background` | 3.36:1 | 3.30:1 | 3:1 | Input/select borders ✓ |
| `muted-foreground` vs `background` | ≈6.0:1 | ≈7.6:1 | 4.5:1 | ✓ |

- **Bug: outline buttons fail 1.4.11.** The spec says "`border` is for decorative separators, `input` for the boundary of form controls" (`panel.md:228`), but the outline variant uses `border-border` (`button.tsx:15`). Sign out, Remove, Revoke, Unbind, Copy, Test and Discover all have a 1.26:1 boundary. The theme test pairs (`theme.test.tsx:36-47`) never include `border`, so the gap is untested.
- **The structure is invisible in both themes.** All cards and sections rely on `border` alone (no surface step, no shadow). Light `muted` at 1.09:1 cannot carry a surface either. This explains much of "very hard to see anything" (brief item 1). Fix: a surface ladder (background → card → raised) with ≥ 1.1–1.2:1 steps *plus* a visible border, adopt the brand accent `#6d5efc`/`#4c3fe0` for primary and active state (`docs/assets/brand/brand.css`), and add `border`/`card` pairs to the contrast test.

---

## 4. Target information architecture

### 4.1 The model in plain words (Sources / Connections)

- **Provider**: a tool MIA can read, e.g. Google Play, Meta Ads, RevenueCat. The catalog lists 17 (metrics.txt). 16 have connector YAMLs with a card category (`backend/mia/connectors/*/connector.yaml`); `ecb_fx` is reference data with no card.
- **Connection**: one saved login or key for a provider. There are two kinds, and the UI should name them by behaviour, not by "level":
  - **Shared account** (code: `connection_level: account`): App Store Connect, Google Play, Apple Ads, Google Ads, Meta Ads, TikTok Ads, AdMob, AppLovin MAX, GA4, BigQuery bridge. One login sees many apps or ad accounts. You connect it **once** for the whole MIA, and every project reuses it.
  - **Per-project key** (code: `connection_level: project`): RevenueCat, Adapty, Superwall, AppsFlyer, Adjust, Tenjin. The key belongs to one project's app. It is created inside that project and nobody else can use it (U-09, `panel.md:75`).
- **Assignment** (code: binding / "part" / selector): which slice of a shared account belongs to a project, e.g. "ad account act_123 and campaign X → Simple Kashbok", "com.foo.kashbok in Google Play → Simple Kashbok". MIA discovers the slices; the owner ticks them. Anything not assigned shows up under **Unassigned**.

### 4.2 How the UI should express it

**Project › Sources** (default view):
1. A list of the project's **connected sources**: logo, provider, kind badge, what is assigned ("2 ad accounts, 1 app"), status pill, last pull. Clicking a row opens the same dialog in "manage" mode.
2. A primary **"Add source"** button opens the **catalog dialog**: a search field, category chips (Revenue, Store, Ads, Analytics, Ad revenue, MMP), and a logo grid. Each tile shows the logo, name, kind badge and either "Connected" (the shared account already exists) or an effort hint ("~2 min · paste a key" / "~20 min · cloud bucket"). Logos: SVG, bundled, no third-party host (U-05, O-08).
3. Clicking a tile opens the **provider dialog** (or right sheet), a 2–3 step flow with only that provider's content:
   - **Shared account, already connected:** Step 1 "Choose account" (preselected) → Step 2 "Pick what belongs to {project}" (discovery checklist; already-assigned items greyed with their project name; "Enter an ID manually" fallback) → Done.
   - **Shared account, not connected:** Step 1 "Connect" (guide collapsed under "How to get the key", only required fields visible, optional fields under "More options"; saving runs Test automatically) → Step 2 the discovery checklist → Done.
   - **Per-project key:** Step 1 "Connect" (form + auto Test) → Done (assignment is implicit).
4. **Connections** (global) is the same catalog plus the list of all connections, opened **without** a project. For a shared account it ends at "Assign to projects" (multi-select) or "Later". This fixes the C-01 dead end.

### 4.3 App shell

- **Left sidebar** (240 px, collapsible to icons; below 1024 px a top bar + drawer). It suits this product better than a top bar: there are 8+ destinations, two scopes, and badge counts.
  - Top: MIA mark + wordmark (`docs/assets/brand/mia-mark.svg`), then the **project switcher** (combobox: "All projects", each project with a monogram, "+ New project").
  - Groups: **Work**: Projects (Overview when a project is selected), Approvals (badge), Data. **Setup**: Connections (with an "Unassigned N" sub-item when N > 0), Agents. **System**: Settings.
  - Footer: an account menu (theme Light/Dark/System, Sign out, version).
- **Scope rule:** global pages (Approvals, Data) filter by the switcher selection. "All projects" is the portfolio. Project-only pages (Apps, Sources, Repos, SKAN, project settings) appear as a second-level nav under the selected project.
- **Wizard and login** render **outside** the shell in a centered card frame.

### 4.4 Sitemap: current route → new place

| Current | New | Note |
|---|---|---|
| `/` (Projects list + inline nav + New project form) | `/` Projects: card grid with status and badges; "New project" opens a dialog | nav moves to the sidebar |
| `/projects/$id` with local tabs Apps/Sources/Repos/SKAN (`project-page.tsx:20,41`) | `/projects/$id` → redirects to `/projects/$id/sources`; `/apps`, `/repos`, `/skan`, `/settings` (name, aliases, description) | tabs live in the URL (N-07) |
| — (spec `panel.md:240`: project Actions and Data tabs) | `/projects/$id/approvals`, `/projects/$id/data` = the global pages filtered | no new backend needed for the views; whether the APIs filter per project is not verified |
| `/connections` | `/connections`: tab "Connected" (list) + "Add connection" (catalog dialog, no project) | |
| `/connections/$id` | same path; header with logo, status, Test / Discover / Assign; sections Assignments · Streams · Credential · Writes · Errors | |
| `/unassigned` | `/connections/unassigned` (keep `/unassigned` as a redirect) | sidebar sub-item with a count |
| `/data` | `/data` (scope from the switcher) | |
| `/actions` | label **Approvals**; path stays `/actions` | |
| `/actions/$proposalId` | **unchanged path**: agents receive this URL from `actions_propose` (`router.tsx:106`) | label only |
| write master switch + guardrails (in `/actions`, `write-settings.tsx`) | `/actions/guardrails` (or Settings › Ad writes) | with confirm (G-04) |
| `/agents` (label "MCP") | `/agents`, label **Agents**, sub-tabs Tokens / OAuth apps / Recent calls / Connect a client | `/mcp` stays the endpoint (ADR-0027) |
| `/settings` (one long page) | `/settings/{general,security,backups,repos,logs,about}` | master-key download lives in Security (W-03) |
| `/setup` | `/setup` in its own frame, with Back and Save & exit | |
| `/login`, `/oauth/callback`, not-found | same paths; login in the card frame, not-found inside the shell | |

---

## 5. Engineering bugs found

| ID | Bug | Evidence | Sev | Fix (+ regression test, per the "fix with a test" rule) |
|---|---|---|---|---|
| BUG-01 | **"(optional) (optional)" on 15 fields in 9 connectors:** adapty `secret_key`, `export_prefix`; adjust `export_provider`, `export_prefix`; admob `publisher_id`, `refresh_token`; applovin_max `account_name`; bigquery_bridge `extract_bucket`, `property_time_zone`; google_ads `login_customer_id`, `refresh_token`; revenuecat `export_provider`, `export_prefix`, `webhook_authorization`; tiktok_ads `access_token` | YAML titles, e.g. `backend/mia/connectors/adapty/connector.yaml:25`; required flag `forms.py:48,58`; panel suffix `source-cards.tsx:289`, `connection-page.tsx:182,387` | minor | Remove "(optional)" from the YAML titles (the panel owns the suffix). Add a `connector:contract` check that no credential `title` contains "optional", plus a panel test that a label never ends in a doubled suffix. |
| BUG-02 | Master-key Continue gated on the checkbox only | `wizard.tsx:302-316` | blocker | Gate on `downloaded \|\| !downloadable`. Test: Continue stays disabled after ticking until the download resolves. |
| BUG-03 | No UI path to download a still-downloadable key after the wizard | `setup.py:236-249`; `settings-page.tsx:307-333` | blocker | A Settings → Security button while `downloadable`. Test: the button shows when `downloadable=true` and hides after the download. |
| BUG-04 | The object URL is revoked synchronously after `click()`, while the server-side claim is already spent | `wizard.tsx:235-244`; `setup.py:243-249` | major (not verified in a browser) | Deferred revoke plus in-memory "Save again". Playwright e2e in Chromium and Firefox. |
| BUG-05 | "You can remove it later" (demo data) with no removal path | `wizard.tsx:373-376`; no match in `panel/src`, `panel_api`; `cli.py:464` only writes the demo | major | Build the removal or drop the sentence. A copy test if it is dropped. |
| BUG-06 | The outline button boundary uses `border` (1.26:1) | `button.tsx:15`; `panel.md:228`; `theme.test.tsx:36-47` | major | `border-input`, plus a test that `outline` uses `border-input`. |
| BUG-07 | The clipboard copy throws on a non-secure origin; no catch; "Copied" never resets | `token-flow.tsx:40-43` | minor | Guard + catch + fallback. Unit test with `navigator.clipboard` undefined. |
| BUG-08 | Project tab not reflected in the URL | `project-page.tsx:41` | major | Nested routes. Router test that `/projects/x/sources` opens Sources. |
| BUG-09 | Store-connection select lists non-store connections; choosing one does not pick an app | `apps-editor.tsx:156-180` | major | Filter to `app_store_connect` / `google_play` and list discovered apps. Test the filter. |
| BUG-10 | Manual bind "Part" lists all 11 selector types for any connection | `sources-editor.tsx:12-13,164-168` | minor | Filter by the source's declared selectors. |
| BUG-11 | Raw `connection_id` shown in the app row | `apps-editor.tsx:61` | minor | Show the display name. |
| BUG-12 | No Sign out during wizard steps 3–8 (stale auth cache) | `wizard.tsx:561-564`; `sign-out-button.tsx:24`; screenshots 04–14 | minor | Invalidate auth after the password step. |
| BUG-13 | Blank render while loading on route guards and 22 query sites | `routes/connections.tsx:21`, `routes/project.tsx:12`, grep `=== undefined ? null` | major | A shared skeleton/loading component. |
| BUG-14 | Static document title | `index.html:7` | minor | A per-route title. |
| BUG-15 | Heading level skips | `wizard.tsx:190,589` | minor | Fix levels. axe `heading-order` is a best-practice rule and is already in the suite (`panel.md:230`); check why it passed. |
| BUG-16 | Breadcrumb label mismatch ("Projects" vs "All projects") | `settings-page.tsx:66` vs the others | minor | Goes away with the shell. |

---

## 6. Recommended order (UX > UI > polish)

1. **Blockers:** the wizard frame with Back and Save & exit (W-01), the key gate plus Settings re-download (W-02/W-03/BUG-04), the app shell with sidebar and project switcher (N-01/N-02), and the Sources catalog → dialog → assignment flow (S-01/S-02/S-07, W-09, C-01).
2. **Kit primitives needed by step 1:** Dialog/Sheet, Tabs (routed), Badge, Card, Callout, Switch, Toast, Skeleton, Empty, Combobox, and provider logo SVGs. Then the token ladder and brand accent (§3).
3. **Majors:** confirms for destructive actions (S-09, A-03, C-04, G-04, G-05), loading/empty/error states (G-09), the Done checklist (W-11), cards with status and approvals (N-04/N-05), the apps picker (A-01).
4. **Minors and copy:** BUG-01 and the minor rows. Wording goes through `copy-audit.md`.

## 7. Unknown / not verified

- The browser behaviour of BUG-04 and G-07 (clipboard on HTTP) was not run.
- Whether demo-data removal is planned anywhere in `TODO.md`: no match for "remove … demo" in `TODO.md` or `docs/`.
- Whether the Actions/Data APIs already accept a project filter for the per-project views (§4.4) was not checked.
- Provider logo licensing (trademark use of vendor marks in an open-source repo) has not been checked and needs a decision before shipping logos.
