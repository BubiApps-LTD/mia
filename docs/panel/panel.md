# Panel

> Last updated: 2026-11-05 — P13.01 · Source: blueprint §14.1, §14.2, §14.3 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Principles

- The panel is a **setup and control** surface; it is not an analysis surface. It has no business metric charts (U-01). It has only operational visuals: freshness, row counts, storage, quota.
- Single user. The session cookie is `HttpOnly`, `Secure` (on HTTPS), `SameSite=Strict`. Optional TOTP.
- Accessible (WCAG 2.2 AA), usable with the keyboard, light/dark theme; see [Theme, accessibility and budget](#theme-accessibility-and-budget).

## Panel API and client

- **Endpoints** live in `backend/mia/panel_api/` under `/api` (P2.01: `GET /api/system` → product name and version; P2.02: `/api/auth/*`, see [Authentication](#authentication); P2.03: `/api/setup/*`; P2.04: `/api/projects/*`, see [Projects](#projects); P2.05: `/api/connections/*`, see [Connections](#connections); P2.06: `/api/sources/*` and the connection test and discovery, see [Source cards](#source-cards); P2.07: `/api/unassigned/*`, see [Unassigned](#unassigned); P2.08: `/api/data/*`, see [Data](#data); P2.09: `/api/settings/*`, see [Settings](#settings); P9.04: `/api/actions/*`, see [Actions](#actions)). A rejected request body is a 422 that names the field and the problem but never echoes the input (U-08). Unknown `/api/*` paths are JSON 404s, never the SPA.
- **No runtime API docs:** the app serves no `/openapi.json`, `/docs` or `/redoc`. The OpenAPI 3.1 document of the panel routes is written into the repo as `panel/openapi.json` (`cd backend && uv run python -m mia.panel_api.openapi ../panel/openapi.json`; `--check` fails on drift).
- **Generated client:** `openapi-typescript` turns `openapi.json` into `panel/src/api/schema.d.ts` (`pnpm api:generate`); `src/api/client.ts` wraps it with `openapi-fetch` (same origin, `credentials: "same-origin"`). Two tests keep the chain in step: the backend test compares `openapi.json` with the code, the panel test compares `schema.d.ts` with `openapi.json`.
- **SPA serving:** with `MIA_PANEL_DIR` (the image sets `/app/panel`) or `create_app(panel_dir=...)`, a GET of an existing build file returns it (`assets/*` cached as immutable, everything else `no-cache`), a client route (last segment without a dot) returns `index.html`, and a missing file is 404. `/api*`, `/mcp/*` and `/healthz` are never shadowed, `/mcp` stays exact (ADR-0027) and paths cannot leave the build folder; a path with a NUL byte is 404, not 500. A configured folder without `index.html` stops startup.

## App shell and sitemap (target, P13)

Target of the P13 panel UX round ([ADR-0035](../architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md), [research](../research/panel-ux-2026-11/README.md)); not built yet. Until P13.04 ships, navigation is the link row on the Projects page described in the sections below.

- **Sidebar (P13.04)** on every signed-in page, about 240 px, a drawer below 1024 px: the MIA logo, a project switcher ("All projects", each project, "New project"), groups **Work** (Projects, Approvals with a pending badge, Data), **Setup** (Connections with a "Needs project assignment" count, Agents) and **System** (Settings); an account menu at the bottom (theme Light/Dark/System, Sign out, version). A breadcrumb above the page title. The setup wizard and login render outside the shell.
- **Routes:** project tabs in the URL, `/projects/$id/{overview,sources,apps,repos,skan,settings}`; `/projects/$id` redirects to `overview`; `/unassigned` redirects to `/connections/unassigned`. Navigation labels change from MCP to **Agents** and from Actions to **Approvals** with the sidebar (P13.04; the pages behind them are rebuilt in P13.11 and P13.12), but the paths `/agents`, `/actions` and `/actions/$proposalId` (the `panel_url` agents receive) stay, and `/mcp` stays the MCP endpoint. The write master switch moves to `/actions/guardrails` (confirm dialog); Settings splits into `/settings/{general,security,backups,repos,logs,about}`.
- **Home and Overview (P13.08):** project cards (app monograms with platform badges, connected source logos, status as icon + text), a "Finish setting up" checklist computed from real state and a "Needs your attention" list with one fix action per row; no business number (U-01).
- **Apps (P13.09):** add or edit an app in a dialog (platform cards, bundle ID or package name, paste a store link to fill the IDs); each app shows a monogram. `GET /api/projects/{id}/apps/{app_id}/icon` answers 404 until a connector supplies an icon; the panel then shows the monogram.

## Authentication

S-06, P2.02; code in `backend/mia/panel_api/auth.py` (routes, guard) and `security.py` (services); gate `panel:security`.

- **Password:** one admin, argon2id hash in `state.sqlite` → `panel_admin`, 12 to 1,024 characters. `POST /api/auth/setup` sets it on first launch only (409 afterwards) and logs in.
- **Sessions:** server-side rows in `panel_sessions`; the cookie `mia_session` holds 256 random bits and only their SHA-256 is stored. A session ends after 12 h without a request or 7 days after login. `POST /api/auth/logout`, `GET /api/auth/sessions` and `DELETE /api/auth/sessions/{id}` revoke on the server; a password change (`POST /api/auth/password`, current password required) revokes every session and issues a fresh one.
- **Cookie:** `HttpOnly`, `SameSite=Strict`, `Path=/`, `Secure` when the request is HTTPS or arrives at the configured public URL (TLS at a reverse proxy).
- **Rate limit:** 5 failed password checks per client in 15 minutes, 50 in total, then 429 with `Retry-After`; password re-authentication counts too. In memory (single process, U-06).
- **Sign out (P2.16):** a signed-in browser sees a Sign out button in the panel header (`panel/src/components/sign-out-button.tsx`). It calls `POST /api/auth/logout`, then forgets the CSRF token and every cached query and goes to `/login`; a 401 (the session already ended) counts as signed out, any other failure, including a network error where the panel cannot be reached (P2.18), keeps the session, shows the error and enables the button again. The Sessions list in Settings signs out other browsers only.
- **Behind the reverse proxy (P2.15, S-09):** the client is the direct peer unless it is listed in `MIA_TRUSTED_PROXIES` (comma-separated IPs or CIDRs, empty by default, `backend/mia/panel_api/proxy.py`); then `X-Forwarded-For` (and `X-Forwarded-Proto`) from that peer set the client address, so each visitor gets its own bucket. A forwarded header from any other peer is ignored; `*` or a malformed entry stops startup, and a CIDR with host bits (`172.17.0.1/16`) is normalized to its network (`172.17.0.0/16`, P2.17). Set it to the proxy's address as the container sees it ([deployment](../operations/deployment.md)).
- **CSRF:** state-changing requests need `X-CSRF-Token` = HMAC of the session cookie (returned by setup, login and `GET /api/auth/status`; the generated client adds it, `setCsrfToken`), and a same-origin `Origin`/`Sec-Fetch-Site`; login and setup also refuse cross-origin requests.
- **TOTP (optional):** `POST /api/auth/totp/setup` (password) shows the secret and `otpauth://` URI once, `/totp/enable` confirms a code, `/totp/disable` needs password and code. RFC 6238, SHA-1, 6 digits, 30 s, one step of skew; the secret is sealed in the vault (`panel.totp`), a time step is never accepted twice.
- **Guard:** only `GET /api/system`, `GET /api/auth/status`, `POST /api/auth/setup` and `POST /api/auth/login` (`auth.PUBLIC_ROUTES`) answer without a session; every new panel router declares `dependencies=[Depends(require_session)]`.

## Setup wizard (first launch)

1. **Welcome:** What MIA does and does not do, in 3 points.
2. **Admin password** (+ optional TOTP).
3. **Master key:** Generated on first launch if `/run/secrets/mia_master_key` does not exist. A "Back up this key; if you lose it, you will have to re-enter your credentials" warning and a one-time download (target: the encryption-key backup of contract B below).
4. **Mode selection:** "Try with demo data" or "Connect a source".
5. **First project:** Name and aliases → apps (iOS/Android).
6. **The project's sources:** In category order: revenue → store → ads → analytics → ad revenue → MMP. For a project-level source, a key is entered; for an account-level source, a connection is created (or an existing connection is selected) and the part that belongs to this project is marked. Each card: a step-by-step guide to the official console (credential setup only; not an attribution recipe), form, test, discovery.
7. **GitHub:** Connect the project's repo (can be skipped).
   Later projects are added from the Projects page with the same flow; account-level connections are not asked for again.
8. **Connect your agent:** Create a token; copyable commands for Claude Code, Cursor, Codex and Gemini CLI. Public URL and OAuth guide for claude.ai and ChatGPT.
9. **Done:** "Ask your agent: *What's connected in MIA and how fresh is the data?*"

**Implementation (P2.03).** SPA route `/setup` (`panel/src/setup/`); the home route sends the browser there until the setup is complete, and to `/login` without a session. Steps 1-2 use `/api/auth/*` (setup, then the optional TOTP enrollment); steps 3-9 use `backend/mia/panel_api/setup.py`, every route behind `require_session`. Progress lives in `state.sqlite` → `settings` (`mia.state.setup`: `setup.master_key_backup`, `setup.mode`, `setup.project_id`, `setup.demo`, `setup.completed_at`), so a reload resumes at the right step.

| Endpoint | Step | Behaviour |
|---|---|---|
| `GET /api/setup` | all | Master key (`generated`, `downloadable`; target P13.05: also `served_at`), mode, demo load status, first project, completion |
| `POST /api/setup/master-key` | 3 | The generated key file (`mia_master_key`, 32 raw bytes), once; 410 afterwards or for a key the owner supplied ([secrets](../security/secrets.md)). Target (P13.05, ADR-0034): served until confirmed; a download after the first needs re-authentication (403 without); 410 after confirm or setup completion |
| `POST /api/setup/master-key/confirm` | 3 | Target (P13.05, ADR-0034): closes the download (compare-and-set on `downloaded_at`); 410 for a supplied or rotated key and after setup completion |
| `POST /api/setup/mode` | 4 | `demo` loads the demo set on a background thread of the writer process (`mia demo` + `mia rebuild-warehouse` + publish, T-01; idempotent, a failure is shown and can be retried); `connect` goes to step 5. The other mode is refused once demo data or a project exists |
| `POST /api/setup/project` | 5 | Connect mode: the first project's name and aliases; its apps then go through `POST /api/projects/{id}/apps` ([Projects](#projects)) |
| `POST /api/mcp/tokens` | 8 | The [MCP tab](#mcp-tab)'s token form (default name "setup wizard", `read`, all projects): the token and client snippets shown once (`no-store`) |
| `POST /api/setup/complete` | 9 | Needs the demo data loaded or the first project; afterwards the mode and project routes answer 409 (tokens are made on the MCP tab) |

**Wizard E2E (P2.11).** `panel/e2e/wizard.spec.ts` drives the wizard in demo mode with Playwright against a real MIA: welcome → password (TOTP skipped) → master key (a generated key is downloaded once and is 32 bytes; a supplied key has nothing to download) → demo load → steps 5-7 marked skipped → agent token and snippets → finish → done → "Open the panel" lands on the three demo projects, and a reload of `/setup` resumes at step 9. axe runs on every step in a real browser (colour contrast included); a critical or serious finding fails the run. Locally `pnpm e2e` starts the backend on a fresh data folder (`panel/scripts/e2e-server.sh`); `verify:smoke` runs it against the smoke container (`MIA_E2E_BASE_URL`, `--project wizard`). Finishing the wizard refreshes the cached auth status and setup state, so "Open the panel" does not send the owner back to step 1.

**Target (P13.06, [ADR-0034](../architecture/adr/0034-master-key-backup-confirm-to-close.md), [ADR-0035](../architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md)); not built yet:**
- **Navigation:** Back on every step (disabled with a reason on step 1); the step lives in the URL, so a reload or browser Back stays in the wizard; a grouped vertical stepper whose completed steps are clickable; "Save and exit". The step says "Going back doesn't delete what you saved", and it does not.
- **Encryption-key step (contract B):** "Download key file" first; the checkbox "I saved the key file somewhere other than this server" stays disabled until a download answered 200 in this browser session; Continue is enabled only when both hold, and sends `POST /api/setup/master-key/confirm`. A failed or dropped download shows an error with Retry; "Download again" asks for the password or TOTP code; the copy says "Your browser should have saved `mia_master_key`" and never claims the save worked. "Continue without a backup?" is an alert dialog with Cancel.
- **Order and finish:** the demo-or-source choice comes after the project step; the Sources step shows the [SourceCatalog](#source-cards); "Finish setup" is enabled only after an agent token exists; Done lists what was created and a setup checklist. The cached auth state is refreshed after the password step, so Sign out shows from then on.

In demo mode steps 5-7 are skipped (marked in the progress list): the demo world brings its projects, connections and bindings. Step 5 creates the name and aliases, then shows the same apps editor as the project's Apps tab (P2.04; a reload resumes at step 6, apps stay editable on the Apps tab); step 6 shows the [source cards](#source-cards) of the first project in category order (a category without a shipped connector says so) and step 7 shows the same repos editor as the project's [Repos tab](#repos-tab) (P8.01): connect a GitHub token, add the project's repositories, or skip (the button says "Skip for now" until a repository is added, then "Continue"); step 8 uses the MCP tab's token form and route (P2.12; `POST /api/setup/agent-token` is gone).

## Projects

P2.04, J-03; code in `backend/mia/panel_api/projects.py` and `panel/src/projects/`; every route behind `require_session`. The home page (`/`) lists the projects once the setup is complete; `/projects/{id}` is the project page.

| Endpoint | Behaviour |
|---|---|
| `GET /api/projects` | Every project with its apps (the cards) |
| `POST /api/projects` | New project: name, aliases, optional description and reporting currency hint |
| `GET /api/projects/{id}` | The project, its apps, its bindings and the connections it may use: account-level ones and its own project-level ones, never a credential (U-08) |
| `PATCH /api/projects/{id}` | Edit name, aliases, description, currency hint (only the sent fields; `null` clears the optional ones) |
| `POST /api/projects/{id}/apps` | An iOS app by bundle ID (optional numeric App Store ID) or an Android app by package name. Picked through a connection, it also binds that connection's `store_app` part (App Store ID for iOS, which is then required; package name for Android) |
| `DELETE /api/projects/{id}/apps/{app_id}` | Removes the app and the `store_app` binding it created |
| `GET /api/projects/{id}/cv-schemas`, `POST …/cv-schemas`, `DELETE …/cv-schemas/{schema_id}` | P6.11: the SKAN conversion value schemas entered for the project's iOS apps. A version names the app, a start day (00:00 UTC), an optional note and 1-192 entries (postback window 1-3, fine value 0-63 only in window 1 and/or coarse value low/medium/high, a meaning of 1-200 characters); the list gives each version's `valid_to` (the app's next version). 422 for an Android app, an invalid entry or a duplicate value in a window, 409 for a second version on the same start, 404 for another project's app (U-09). Removing an app removes its schemas |
| `POST /api/projects/{id}/bindings`, `DELETE …/bindings?connection_id&selector_type&selector_value` | Mark or unmark the part of a connection that belongs to the project (`method = manual`). 409 when the part is already bound, a campaign is bound elsewhere, or a `store_app` is registered as another project's app (U-09) |

- **Isolation (U-09):** a store key (bundle ID, package name, App Store ID) belongs to one project (409 for a second registration); another project's project-level connection cannot be bound (422); a campaign stays bound to one project per connection (409; moving it is the Unassigned flow, P2.07).
- **Errors:** 404 unknown project, app, connection or binding; 409 conflict; 422 invalid input (bundle ID `com.example.app` form, package name Java-identifier segments, App Store ID digits).
- **Warehouse:** the rows live in `state.sqlite` (`apps`, revision `0009`); the next warehouse run copies them into `core.apps` and `core.project_bindings` ([core tables](../data/core-tables.md)). The demo world registers its apps the same way.
- **Project page tabs (P2.04):** **Apps** (list, remove, add form: platform, optional store connection, name, bundle ID/package name, App Store ID), **Sources** (bindings table with unbind; bind form: connection, part type, part ID), **Repos** (P8.01, [below](#repos-tab)), **SKAN schemas** (P6.11: the entered versions per iOS app with their range and entries, Remove, and a form with app, start day, note and one `window, fine value, coarse value, meaning` line per value, checked in the browser before it is sent). The rows live in `state.sqlite` `cv_schemas` (revision `0019`) and reach `core.user_cv_schemas` and `hist.conversion_value_schemas` on the next warehouse run. Campaigns, Actions and Data tabs arrive with P2.07/P7.01, P9 and P2.08. Tabs follow the WAI-ARIA tabs pattern (arrow keys, Home/End). Name, aliases and description are edited above the tabs.
- Account connections are created on the source cards (P2.06; the Sources tab shows them below the bindings) and managed on the [Connections](#connections) page (P2.05); campaigns are assigned automatically through the app registry (P7.01) and by hand on Unassigned; the user checks a project's campaigns in the Data page's project-scoped preview of `core.ad_campaigns`. The full J-03 path is covered by `scn_app_registry_mapping` (P7.10).

### Repos tab

P8.01, [GitHub](../integrations/github.md); code in `backend/mia/panel_api/github.py`, `mia.connectors.github` and `panel/src/projects/repos-editor.tsx`; every route behind `require_session`. Wizard step 7 shows the same editor.

| Endpoint | Behaviour |
|---|---|
| `GET /api/github/connections` | The GitHub connections (fine-grained PATs) with `expires_at` (NULL when the token has no expiry) and whether a token is saved; never the token (U-08) |
| `POST /api/github/connections` | `token` (`github_pat_…`; a classic `ghp_` token is refused before any call) and an optional name (default `GitHub (<user>)`). The token is tested with `GET /user` first and saved only when GitHub accepts it, as an account-level `github` connection with the expiry GitHub reports; a refusal is 422 with a readable, redacted reason. One token reaches one owner or organization: several organizations take several connections |
| `PUT /api/github/connections/{id}/token` | Replace an expiring token: tested first, then the expiry and status follow the new token |
| `GET /api/github/connections/{id}/repos` | The repositories the token reads (`GET /user/repos`, every page), each with the projects it is bound to |
| `GET /api/projects/{id}/repos` | The project's repositories: `repo`, `role` (app/backend/shared), `paths`, `default_branch`, the connection |
| `POST /api/projects/{id}/repos` | `connection_id`, `repo` (`owner/name`), `role`, `paths`. GitHub is asked for the repository through the connection (`GET /repos/{owner}/{repo}`): its canonical name and default branch are stored; a repository the token cannot see is 422. Monorepo `paths` are normalized to repo-relative POSIX paths (`./apps/ios/` → `apps/ios`); an absolute path, `..`, a backslash or a control character is 422 (S-04). The same repository twice in one project is 409; a shared package may be bound to several projects. The connection's `repo` part is bound to the project too |
| `PATCH /api/projects/{id}/repos/{owner}/{name}`, `DELETE …` | Change the role or paths; unbind (with its `repo` binding). 404 when not bound |

- **UI:** the repositories table (role, paths or "whole repository", default branch, token, Remove), the "Add a repository" form (token with its expiry, "List the token's repositories" fills the repository suggestions, role, comma-separated paths) and the GitHub tokens list (name, expiry, "Replace the token") with the "Connect a GitHub token" form linking GitHub's fine-grained token guide (Contents and Metadata read-only). The token field is emptied as soon as it is sent.
- **Warehouse:** `state.sqlite` `project_repos` (revision `0012`); the next warehouse run copies it into `core.project_repos` ([core tables](../data/core-tables.md)). Syncing the clones is P8.02, the repo tools P8.03.

## Connections

P2.05; code in `backend/mia/panel_api/connections.py`, `backend/mia/state/connections.py` and `panel/src/connections/`; every route behind `require_session`. The Projects page links to `/connections`; `/connections/{id}` is one connection.

| Endpoint | Behaviour |
|---|---|
| `GET /api/connections` | Every connection (account-level first): source, level, owner project, status, token expiry (`expires_at`), `credential_set`, the projects bound to it (with their part count), streams on of total |
| `GET /api/connections/{id}` | Plus its bindings, the credential form's fields (from the connector's `credential_schema`), its streams and the 10 most recent failed jobs |
| `PUT /api/connections/{id}/credential` | Replace the saved credential: the fields are sealed in the vault as record `connection.<id>` (JSON); 422 for an unknown or an empty required field, 409 while the source's connector has not shipped; the status becomes `untested`, which ends the hold of a connection whose credential was rejected (`auth_error`, J-09) |
| `PUT /api/connections/{id}/writes` | **Enable writes** (P9.05, D-13): an ad network of the action catalog only (409 otherwise, and for an OAuth source, which signs in instead). The fields of the credential form, filled with a token or key that has the write role, are validated, tested with the connector's `test_connection` (a refusal is 422 with a redacted reason and nothing is saved) and sealed as the separate vault record `connection_write.<id>`; the read credential and the status stay as they were |
| `DELETE /api/connections/{id}/writes` | **Disable writes:** delete the write credential; approved actions not sent yet fail at execution with nothing sent |
| `PATCH /api/connections/{id}/streams/{stream}` | `enabled` on/off; `every` (`30m`, `12h`, `1d`, at most `30d`) overrides the declared `schedule.every`, `null` restores it; 404 for a stream the connector does not declare |

- **Writes (P9.05, D-13):** `GET` answers `writes_available` (the source has write actions) and `writes_enabled` (a write credential is saved), never the credential. The connection page's **Writes** section says the connection is read-only until writes are enabled; "Enable writes" opens the write form ("Test and enable writes"), or for an OAuth source (Google Ads, TikTok Ads) "Sign in with <provider> for writing", which posts `oauth/start` with `purpose: "write"`: the sign-in's token becomes the write record (the OAuth client fields copied from the read credential) and the read credential is untouched. "Disable writes" deletes it.
- **Credentials (U-08):** replace-only. No response carries a credential or any part of it; the page says only whether one is saved and offers "Change the credential" (password inputs, cleared after saving). `secrets:test` saves a canary through this route and scans every response and log.
- **Streams:** listed from the connector's `connector.yaml` ([framework](../connectors/framework.md)): on/off, effective and declared schedule, restatement window, history depth and source retention. A setting lives in `state.sqlite` → `connection_streams`; `ConnectionStreamStore.plans` drops a switched-off stream from the scheduler's plans and applies the override. An override is never shorter than the declared interval (the connector's quota plan stays the ceiling). A source whose connector has not shipped shows no streams and no credential form.
- **Backfill progress, last success, errors:** read from the scheduler's `jobs` table, whose `source_id` is the connection ID (an account-level connection is pulled once): backfill windows done/failed/pending of total per stream, the newest finished pull, and failed jobs with their redacted error (S-01).
- **Token expiry:** `connections.expires_at`, shown as a UTC date or "Expired on …".

## Source cards

P2.06, J-02; code in `backend/mia/panel_api/sources.py`, `forms.py`, `backend/mia/connectors/base/card.py` and `panel/src/sources/`; every route behind `require_session`. Wizard step 6 and the project's Sources tab show the same cards.

**Target (P13.07, [ADR-0035](../architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md)); not built yet:** one `SourceCatalog` replaces the open card list in the wizard's Sources step, the project's Sources tab and Connections. It shows search ("/" focuses it, an example placeholder), category chips with counts, a Shared / Project-only legend ("Shared: connect once, assign to the projects you choose"), tiles with each provider's mark from P13.03 (the real logo by the ADR-0035 source rule, a monogram only where no tier yields one; bundled locally, U-05) and state (Connected, expires in N days, ~2 min), the built-in ECB tile, Close and Esc. A tile opens one provider dialog: Connect (required fields only, a collapsible "How to get the key", optional fields under "More options", a test on save) → Choose/Assign → Done; a connected source opens in Manage mode, never a second Connect. The page fits one screen (≤ 1.2 viewport heights without the dialog). A field label shows "(optional)" once. The endpoints below and project isolation (U-09) do not change.

| Endpoint | Behaviour |
|---|---|
| `GET /api/sources?project_id` | One card per shipped connector, grouped revenue → store → ads → analytics → ad revenue → MMP (`reference` sources and `auth.type: none` get none): level, auth type, `notice`, the guide steps (`auth.steps`, each with an optional official console link), the official guides, the credential form and the existing connections (account-level ones, plus the project-level ones of `project_id`, U-09) |
| `POST /api/sources/{source}/connections` | A new connection (status `untested`) with its credential sealed as `connection.<id>`; a project-level source needs `project_id` (its owner, 404 unknown), an account-level one refuses it (its parts are marked after discovery). 404 for a source without a card |
| `POST /api/connections/{id}/test` | The connector's `test_connection`: `ok` + what it reached, or a readable `error` (`kind`, `reason`, `fix_url`); a pass sets the status `active`, a rejected credential or missing permission `auth_error` (the card turns red, J-09) |
| `POST /api/connections/{id}/discover` | The connector's `discover`: the parts the credential sees (binding type, ID, label) with the project each is bound to; "Mark for this project" posts `POST /api/projects/{id}/bindings` |

- **Form from the schema:** every `credential_schema` property is a text field (`title`, `description` as hint, `required`); `enum` → a choice, `format: textarea`/`multiline` → a pasted key file, `writeOnly`/`format: password` → masked. The server applies `required`, `enum`, `pattern`, `minLength`/`maxLength` (the same check guards the Connections page's replace) and names the field, never the value.
- **Readable errors:** missing permission (named), rejected credential and refused request link the connector's first official guide; rate limit, timeout (60 s) and unreadable answers say when to try again. The connector's own message follows as detail after redaction: every credential field is registered with the redactor before the call (S-01); `secrets:test` runs a source that echoes the credential.
- 404 unknown connection or a source whose connector has not shipped; 409 no credential saved. Test and discovery never write the warehouse (T-01).
- **Sign in with the user's OAuth client** (P4.08, `backend/mia/panel_api/user_oauth.py`, `panel/src/oauth/`): an `oauth2_user` source (Google Ads) saves the client ID and secret first; the connection page (`ConnectionDetail.user_oauth`) then offers "Sign in with Google". `POST /api/connections/{id}/oauth/start` with `redirect_uri` = `<origin>/oauth/callback` (http only on a loopback host with a port, https only under the public URL, else 422) answers the consent URL with a PKCE S256 challenge and a one-time `state` kept in memory for 10 minutes. The provider redirects the browser to the SPA's `/oauth/callback` (the `SameSite=Strict` cookie is not needed there); the page posts `state` and `code` to `POST /api/oauth/complete`, which uses the state once (400 unknown, used or expired), trades the code through the connector and seals the refresh token into the credential (U-08); the status becomes `untested`. A refused code is a readable card error without the code. TikTok Ads (P6.04) uses the same routes: the button reads "Sign in with TikTok", and the callback page takes TikTok's `auth_code` when `code` is absent.

## Unassigned

P2.07, J-03; code in `backend/mia/panel_api/unassigned.py`, `ProjectStore.assign_part` and `panel/src/unassigned/`; every route behind `require_session`. The Projects page links to `/unassigned`.

| Endpoint | Behaviour |
|---|---|
| `GET /api/unassigned` | The campaigns, store apps and ad units of the current published generation with `project_id` NULL in `core`, each with `reason` (`unbound`: no project has it; `conflict`: several projects do, so it mixes into none; for campaigns the automatic assignment's reason from `link.campaign_app`, P7.01: `no_app`, `unmatched`, `unsupported`; for store apps the reason from `link.store_app`, P7.02: `candidate`, `unmatched`, `ambiguous`; a candidate also carries `suggested_project_id` and `suggested_app_id`, the registered app whose store key it reports, and the page preselects that project with a **Confirm** button; a store app lists the name the App Store Connect app list reports, as plain text) and, for campaigns, `promoted_app_ref` (the app key the network reported, shown as plain text), the connections of its source it can be assigned through (narrowed to those whose `ad_account` binding is the item's account), and `assigned_project_id` when `state.sqlite` already gives it one project. Before the first warehouse run `generation` is `null` and the lists are empty |
| `POST /api/unassigned/assign` | `kind` (`campaign` / `store_app` / `ad_unit`), `connection_id`, `value`, `project_id`: one manual binding replaces every binding of the same part on the connections of the same source (resolves a conflict). 404 unknown project or connection; 409 a store app registered as another project's app (remove the app first, U-09); 422 another project's project-level connection or another kind |

- **Reading the warehouse:** fixed SQL through the query worker on the published generation (T-01); no user text reaches it. Campaigns come from `core.ad_campaigns`; store apps and ad units from every `core` table with `source`, `account_id`, `project_id` and `store_app_ref` / `ad_unit_id` (today `core.store_installs_daily`; ad units appear with the ad revenue models), at most 5,000 rows per list (`truncated`).
- **When it applies:** the binding is stored at once; the next warehouse run moves the part and its whole history to the project (`project_id` is derived in `core`, never written to raw data). Until then the row says "Assigned to …". Campaign names are source text and shown as plain text (S-08).
- Automatic campaign → app assignment (P7.01, [link layer](../data/link-layer.md)): a campaign whose reported app key matches a registered app goes to that app's project without a click; one that promotes no app, an unregistered app or an unsupported promotion type lands here with that reason. A manual assignment here overrides the automatic one and persists across runs.

## Data

P2.08; code in `backend/mia/panel_api/data.py` and `panel/src/data/`; every route behind `require_session`. The Projects page links to `/data`. A scope selector (portfolio, or one project) applies to the preview, freshness and console.

| Endpoint | Behaviour |
|---|---|
| `GET /api/data/catalog` | The tables of the published generation (`catalog_list`): layer, description, grain, sources, last pull, restatement window, `in_generation`; with the projects to scope to. `generation` is `null` before the first warehouse run |
| `GET /api/data/tables/{table}` | Column dictionary (type, description, unit, `vendor_computed`, `pii_class`, `mcp_exposure`), keys, joins, caveats and freshness (`catalog_describe`); 404 unknown table |
| `GET /api/data/tables/{table}/preview?project=&limit=` | The first rows (50 by default, at most 1,000) of a table in the scope |
| `GET /api/data/freshness?project=` | Per stream the pulls, last complete pull, coverage, next pull, jobs, last error and open/permanent gap counts (`sync_status`), and the `meta.gaps` records of the scope (`state.sqlite` `gaps`) |
| `POST /api/data/sql` | `project`, `sql`, `max_rows` (1-1,000, default 200), `timeout` (at most 120 s): one read-only query; 400 with the reason when the sandbox refuses it |

- **Same sandbox as MCP:** every read goes through `mia.mcp.reader.ReadService` (`query` is `sql_query` without the token budget and paging): the pre-check, the permission-aware compiler, the exposure policy (S-10) and the query worker on the published generation opened READ_ONLY (S-02, T-01). The panel reads like a token for every project; a project scope filters exactly as it does for an agent (U-09), and every result starts with its provenance line (U-03).
- Cells are JSON-safe (exact decimals as strings, long values cut at 1,000 characters) and render as plain text (S-08). A result longer than `max_rows` says so (`truncated`).
- No chart, metric or computed value (U-01): the page shows what the warehouse holds.

## Settings

P2.09; code in `backend/mia/panel_api/settings.py`, `logs.py` and `panel/src/settings/`; every route behind `require_session`. `/settings` is linked from the Projects page.

| Endpoint | Behaviour |
|---|---|
| `GET /api/settings` | The public URL and the MCP endpoint it gives, backups (count kept, the `<data dir>/backups` folder and its files, newest first), retention, security (TOTP on/off, the master key's id, source, path and rotation state with the rotate command), the update check with its last answer (newest version, newer or not, release page, checked at, or the error; P10.06) and "about" (version, license, data folder, state schema revision, published generation, lake format, last upgrade) |
| `PUT /api/settings/public-url` | `https://host[:port]` only (S-09; http, user info, path, query and fragment are a 422), or `null` to clear; stored as `server.public_url` and the MCP Host/Origin allowlist follows at once (`apply_public_url`) |
| `PUT /api/settings/backups` | `keep` 1-90 (default 7): `backup.keep`, read by the daily backup of P10.05 ([backup](../operations/backup-restore.md)) |
| `PUT /api/settings/retention` | `deep_mode_months` 1-120 (default 25) and `compaction` (default on): `retention.deep_mode_months`, `lake.compaction` ([storage](../data/storage.md)) |
| `PUT /api/settings/update-check` | `enabled` (default off): `updates.check`. With it off MIA makes no request for it (U-05); when on, the service asks api.github.com once a day ([upgrade](../operations/upgrade-diagnostics.md)) |
| `GET /api/settings/logs` | `level` (default `INFO`) and `limit` (1-1,000, default 200): the newest records of the process, newest first |
| `GET`/`PUT /api/github/read-deny` | The repo read deny list (P8.03, S-04): `built_in` (fixed) and `extra`, the owner's patterns (at most 100, 200 characters each; a name glob, or a path glob with `/`; no `..`, control character or backslash): `repos.read_deny`. The Settings page's "Repo read deny list" section edits `extra` one pattern per line; code in `backend/mia/panel_api/github.py` |

- **Security:** the password, TOTP and sessions use the [auth](#authentication) routes (a password change signs every other session out). The master key is rotated with `mia rotate-key` on the server ([secrets](../security/secrets.md)), because the service holds the key in memory and must restart; the page shows the command (`--new-key-file <data dir>/mia_master_key.new` when the key folder is read-only, as with a Docker secret), and the state from the vault's key fence: `ready`, `rotating` (an interrupted run), `restart_required` (rotated, this service still has the old key) or `environment` (a key from `MIA_MASTER_KEY` is not rotated in place). Key material is never returned (U-08). Target (P13.12, ADR-0034): the Security sub-page also shows the key file path and how to copy it off the server, never the key.
- **Logs:** `LogBuffer` is a handler on the root logger for the app's lifetime that keeps the newest 1,000 records in memory (no log file, no extra service, U-06). Records are already scrubbed by the process-wide redaction and the buffer redacts once more (S-01); a message is cut at 4,000 characters; the page renders it as plain text (S-08).
- All values are JSON in `state.sqlite` → `settings`; the body fields are strict (no `"7"` for a number, no `1` for a boolean).

## MCP tab

**Target:** the navigation label is **Agents** from P13.04 (path `/agents` unchanged); from P13.11 the page has tabs Connect a client · Access tokens · Recent calls. Client tabs for Claude Desktop, Claude Code, ChatGPT, Cursor and Other give numbered steps with a Copy button each (copied text has no `$` prompt), the real endpoint and the new token where the client accepts it, and a check step (Claude Code: `/mcp` shows `mia` connected); "Waiting for first call…" turns into "Last call N min ago" from the existing call log; try-asking prompts follow under "MIA stores the data; your agent does the math" (U-01). A token is shown once ("Copy this token now. You can't view it again.", U-08).

P2.12; code in `backend/mia/panel_api/agents.py` and `panel/src/mcp/`; every route behind `require_session`. The SPA route is `/agents` (`/mcp` is the MCP endpoint itself, ADR-0027), linked from the Projects page as "MCP". The services are `mia.mcp.tokens.TokenStore` and `mia.mcp.audit.AuditLog` ([server](../mcp/server.md#authentication)).

| Endpoint | Behaviour |
|---|---|
| `GET /api/mcp` | The MCP endpoint (`<public URL>/mcp` or the loopback URL), every token (ID, name, scopes, projects or all, table allowlist, user-level tables switch, created/revoked, active) and the projects a token can be limited to; never a token or its hash (U-08) |
| `POST /api/mcp/tokens` | `name` (1-80), `scopes` (non-empty subset of `read`/`propose`, default `read`), `projects` (`null` = all, else a non-empty list of existing projects), optional `tables` and `user_level_tables`; 201 with the token, the endpoint and the client snippets **once** (`no-store`); a refused request is a 422 that names the problem |
| `POST /api/mcp/tokens/{token_id}/revoke` | Revokes (idempotent, 404 unknown) and answers the tab; the next `/mcp` request with the token gets 401 |
| `GET /api/mcp/calls` | `limit` (1-500, default 50) and optional `token_id`: the audited tool calls newest first with the token's name, arguments summary, duration, rows and error |
| `GET /api/mcp/oauth` | P10.02 (`backend/mia/panel_api/oauth_clients.py`): OAuth on/off (a public HTTPS URL) and the issuer, the DCR switch, the stored clients (ID, kind registered/dynamic, name, redirect URIs, public or confidential, created/revoked, active; never a secret or its hash) and the live grants (client ID or CIMD URL, scopes, created) |
| `POST /api/mcp/oauth/clients` | Pre-register: `name` (1-100), `redirect_uris` (1-10; https, or http on a loopback host; no fragment, else 422), `confidential`; 201 with the client and, for a confidential client, its `client_secret` **once** (`no-store`) |
| `POST /api/mcp/oauth/clients/{client_id}/revoke` | Revokes a stored client (idempotent, 404 unknown) and every grant it holds; answers the section |
| `POST /api/mcp/oauth/grants/{grant_id}/revoke` | Revokes one live grant (404 unknown or already revoked); its tokens stop on the next request |
| `PUT /api/mcp/oauth/dcr` | `enabled`: the `oauth.dcr` setting (default off) that opens `POST /oauth/register` |

- **One flow:** the create form (name, scopes, all or selected projects) and the shown-once view (token, endpoint, Claude Code, Cursor, Codex and Gemini CLI snippets with copy buttons) are shared by the tab and wizard step 8 (`panel/src/mcp/token-flow.tsx`). "Done, hide the token" drops it from the page; it cannot be shown again.
- **Remote clients (OAuth, P10.02):** `panel/src/mcp/oauth-section.tsx` says whether OAuth is on, registers a client (name, redirect URIs one per line, confidential checkbox) and shows its ID and secret once with copy buttons, lists the registered clients (names as plain text) and the connected clients with Revoke, and holds the DCR switch with its warning.
- **Recent calls:** a table filtered by token, with refresh. Arguments and errors are what the agent sent and saw; they are rendered as plain text, never markup (S-08).
- Acceptance: `backend/tests/unit/test_mcp_tab_api.py` (session and CSRF, shown-once token and `no-store`, list without token or hash, selected projects and all projects, refused bodies, revoke → `/mcp` 401, recent calls order, filter and bounds) and `panel/src/mcp/mcp.test.tsx` (list, create with validation, revoke, calls filter, axe).

## Actions

P9.04; code in `backend/mia/panel_api/actions.py` and `panel/src/actions/`; every route behind `require_session`, every change with the CSRF token. SPA routes `/actions` (linked from the Projects page; labelled **Approvals** in the navigation from P13.04; from P13.12 the page is restyled and the write master switch moves to `/actions/guardrails` behind a confirm dialog) and `/actions/<proposal_id>` (the `panel_url` an `actions_propose` answer carries). The panel is the only place a write is approved (U-02); the engine is [approval engine](../writes/approval-engine.md).

| Endpoint | Behaviour |
|---|---|
| `GET /api/actions` | `view` `open` (default: an action pending, approved, dispatching, unknown or manual) or `history`, optional `project`, `limit` 1-100: proposals of every project newest first with the project name and each action's status, plus the pending count |
| `GET /api/actions/proposals/{id}` | The review: per action the before/after diff read from the platform (with the read time), guardrail results, platform warnings, the budget semantics of the platform for a budget change, `reauthentication_required`, `approve_all_eligible`, `undo_available`, `manual_link` (P9.10: a `manual_required` action's page in the platform UI); then the agent's rationale and evidence, the undo notice and the audit trail |
| `POST /api/actions/{action_id}/approve` | One approval (`ApprovalService.approve`, bound to the payload digest, the session as actor), then `execute` at once; answers the outcome. A `reauthentication_required` action needs `password` or `totp_code` (TOTP on) in the body; wrong or missing is a 403 and nothing is approved; both count toward the login rate limit. A refusal before the approval was used (another action on the entity has an unknown outcome) leaves it `approved` |
| `POST /api/actions/proposals/{id}/approve-all` | `action_ids` + `seen: true`: must be exactly the proposal's pending actions that need no re-authentication and passed every guardrail, at most 10 (else 409/422, nothing approved); one approval record per action, then each is executed |
| `POST /api/actions/{action_id}/reject` · `/execute` | Reject a pending action (optional `reason`); run an `approved` action again |
| `POST /api/actions/{action_id}/verify-manual` · `/dismiss-manual` | P9.10, a `manual_required` action only (else 409): verify reads the change back from the platform (`applied` when every changed field holds, else it stays `manual_required` and the read-back is audited); dismiss (optional `reason`) closes it as `cancelled`. Nothing is sent to the platform |
| `POST /api/actions/{action_id}/undo` | An applied action's stored inverse (for a partially applied bulk keyword add, narrowed to the keywords that were created) becomes a **new proposal** (proposer `panel`, actor `panel:<session>`) that meets the same checks, guardrails and approval; a still-pending undo is returned again (`replayed`) |
| `GET /api/actions/settings` | Master switch, per platform the action types (supported in this version, enabled), fixed platform rules and each account's daily increase limit, the numeric limits with default and range, entity budget ceilings, the newest 50 setting changes |
| `PUT /api/actions/settings/master-switch` · `/enablement` · `/limits` · `/budget-ceiling` · `/account-limit` | Change one guardrail ([guardrails](../writes/guardrails.md)); a bad value is a 422 naming the rule; every change is a `write_setting_events` row with actor `panel:<session>`. Amounts are decimal strings, never floats |

- **Review page (S-08):** each action shows the platform diff table first, then budget rules, warnings, guardrails and the decision buttons; the agent's rationale and evidence come below every action as plain text (never markup), with a note that the agent wrote them. High-risk actions show password and TOTP fields.
- **Manual step (P9.10):** a `manual_required` action says the platform does not allow the change over its API and nothing was sent, shows "Open in <platform>" (an `https` link, new tab, `noopener noreferrer`) and the buttons "Verify the change" and "Close without applying".
- **Approve all:** shown when at least two actions qualify; the list must be expanded ("Show the N actions it covers") before the button appears, and it sends exactly that list.
- Acceptance: `backend/tests/unit/test_panel_actions_api.py` (real app, fake platform: session and CSRF, review content, approve and execute, re-authentication by password and TOTP, stale and partial outcomes, approve-all rules, reject, run again after a refused execution, undo as a new proposal, settings with audit) and `panel/src/actions/actions.test.tsx` (list, review order and plain-text rationale, approve, re-authentication, approve all after expanding, reject, undo, settings, axe).

## Theme, accessibility and budget

P2.10, P13.01; code in `panel/src/theme/` and `panel/src/index.css`.

**Target (P13.02–P13.03, [ADR-0035](../architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md)); not built yet:** shadcn new-york components on `radix-ui` (their switch with a 2 px boundary) and `lucide-react` icons; system font stacks. Provider marks (P13.03) follow the ADR-0035 source rule; monochrome marks fill with `--mark-ink` (exactly black in light, white in dark), and the raw-colour test exempts only the marks folder.

- **Tokens only (P13.01, ADR-0035 "Instrument"):** `index.css` holds the only colour values: a light and a dark block of semantic tokens mapped from the brand per [ui-stack](../research/panel-ux-2026-11/ui-stack.md) §4.2 with the [rendered-contrast](../research/panel-ux-2026-11/followup/rendered-contrast.md) §4 changes: `background` (page #f1f5f9 light), `card`, `popover` (real dark surface steps), `foreground`, `muted`, `secondary`, `accent` (the dark hover step #2a3955, split from `muted`), `primary` (accent-600 #4c3fe0 light, accent-300 #b4abff dark), `ring` and `brand`, `border` (#bcc6d3 / #3a4964, decorative edges), `input` (#64748b / #94a3b8, control boundaries), `success`, `warning`, `info` and `destructive` each with a `-soft` surface, `overlay` (dialog backdrop) and the `sidebar-*` tokens (an ink sidebar in both themes). Every token is a Tailwind colour utility. Components use the token utilities; a test fails on any raw palette class, hex, `rgb()`/`oklch()` value or arbitrary colour in `panel/src`. Status never relies on colour alone (icon + word).
- **2 px control boundaries:** the shared class strings in `panel/src/theme/controls.ts` (input, select, outline button) draw `border-2 border-input` on the `card` fill; native checkboxes and radios get the same 2 px boundary and a primary fill when checked from a base rule in `index.css`. A 1 px border renders below 3:1 at fractional display scales; a test fails on any `border border-input` left in `panel/src`.
- **Contrast:** the theme test converts every token to sRGB and holds both themes to WCAG 2.2 AA (the ui-stack §4.3 pairs): text pairs on background, card, muted, popover, the soft status surfaces and the sidebar at 4.5:1; `input` on every surface, the focus ring, `primary` and `brand` at 3:1; decorative floors keep card edges (`border` ≥ 1.5:1 on background and card) and the hover step visible.
- **Rendered contrast (O-01):** `panel/e2e/contrast-rendered.spec.ts` (Playwright project `contrast`) loads the built panel CSS, draws a specimen with the shared control classes at four sub-pixel offsets on the page, card and popover surfaces, and screenshots it at DPR 1, 1.25 and 2 in both themes. In the decoded pixels every control boundary and the focus ring must reach 3:1 against the surface outside and the fill inside, and every text pair 4.5:1 (as rendered swatches). A control test proves the probe catches the old 1 px border at DPR 1.25. `verify:smoke` runs it against the smoke container; locally `pnpm e2e --project contrast`.
- **Theme choice:** a Theme selector (System, Light, Dark) sits in the panel header. System follows `prefers-color-scheme` live; a pick is stored in this browser only (`localStorage` key `mia.theme`, nothing goes to the server) and applied to `<html data-theme>` before the first paint. Tailwind's `dark:` variant follows the chosen theme.
- **Keyboard:** the first tab stop is a "Skip to main content" link to `<main id="main">`; every shared control (button, input, select, textarea) shows a `focus-visible` ring, checkboxes and radios a 2 px `ring` outline; forms use native elements and the project tabs use the ARIA tab roles.
- **axe audit:** `axe-core` runs in the panel unit tests (WCAG 2.0/2.1/2.2 A and AA plus best practices) on the shell, every setup wizard step of the demo run, Projects (list and each project tab), Connections (list and a connection), source cards, Unassigned, Data (with a table open), Settings and MCP (with a token shown). A critical or serious finding fails the test. jsdom cannot paint, so `color-contrast` is covered by the token contrast test instead.
- **Budget:** `pnpm budget` builds the panel and gzips every JavaScript file of `dist/`; together they stay under 300 KB (first measurement 135.7 KB). It runs in `verify:task` and `verify:batch` with the other panel steps.

## Information architecture

The table is the blueprint's original model; the P13 target shell and routes are in [App shell and sitemap](#app-shell-and-sitemap-target-p13).

| Section | Content |
|---|---|
| **Projects** (home page) | Project cards: apps, source statuses (green/yellow/red), pending approvals. Project page tabs: **Sources** (the project's sources and bindings), **Apps**, **Campaigns** (bound campaigns), **Repos**, **Actions** (the project's proposals), **Data** (project-scoped catalog and SQL console) |
| **Connections** | Account-level connections and the projects they are bound to; credentials (hidden, "change" only); streams (on/off, schedule, restatement window information); backfill progress; recent errors; token expiry dates |
| **Unassigned** | Campaigns, store apps and ad units that could not be bound to any project; one-click binding to a project |
| **Data** | Catalog browser, table preview, column dictionary, freshness, `meta.gaps`; read-only SQL console (the same sandbox as MCP) |
| **Actions** (all projects) | Pending proposals with project labels (rationale, evidence, before/after diff, guardrail results, approve/reject), history, undo, guardrail settings, write master switch |
| **MCP** | Endpoint, tokens (create, revoke, scope), client configuration snippets, OAuth settings, recent calls |
| **Settings** | Public URL, backups, retention, security (password, TOTP, key rotation), update check (off by default), repo read deny list, logs, "about" |
