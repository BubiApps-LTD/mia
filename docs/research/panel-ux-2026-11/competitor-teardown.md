# Competitor and pattern teardown: self-hosted data/integration admin panels

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: public docs, changelogs, READMEs and public marketing pages of 15 products (URLs inline); open-source UI code of Airbyte, PostHog, n8n, Coolify and Supabase (fetched 2026-11-05); the MIA panel as of commit `1ff5e29` (persona tour screenshots and `metrics.txt`, raw material kept outside the repo).
> Paths under `raw/` name evidence files (fetched pages, logs, scripts, screenshots); they are raw material kept outside the repo.

Purpose: input for the panel UX round (owner items O-01..O-05). This is inspiration only. Nothing here should be copied as text, image or 1:1 flow. Every claim cites its source. Where a source does not say, the cell reads **unknown**.

Evidence paths in this file (`raw/competitor-teardown/…`, product folders such as `airbyte/…`) name fetched copies, screenshots and a visual index; they are raw material kept outside the repo. Each fetched file's URL was recorded with it.

## 1. Method and limits

- **Products (15):** Airbyte (self-managed UI), Fivetran, Segment, RudderStack, PostHog, Supabase, n8n, Coolify, Metabase, Vercel, Zapier, RevenueCat, Linear, Stripe Dashboard, and the recovery-kit set (1Password, GitHub 2FA, Bitwarden). Mobbin is covered by the separate designer delegate ([design-mobbin](design-mobbin.md)) and is not used here.
- **Evidence types, strongest first:**
  1. Open-source UI code at HEAD (Airbyte `airbyte-platform`, PostHog, n8n, Coolify, Supabase). This shows what the shipped UI does, including the disabled-button reasons. Cited as `file.txt:line`. The `.txt` files are verbatim copies.
  2. Screenshots inside official docs and READMEs (in-app UI). The capture date is usually unknown, so the UI may have changed since.
  3. Public marketing catalog pages that I rendered headless at 1440×1000 on 2026-11-05 (`*-public.png`). These are **not** the in-app catalog. Cookie banners cover parts of the Segment, Airbyte and Fivetran renders.
  4. Docs text (WebFetch summaries of official pages), for flows without screenshots: Stripe, GitHub, 1Password, Bitwarden, Metabase, Vercel install.
- **Limits:**
  - No logins and nothing behind auth, so in-app screens of Fivetran, Segment, Vercel, Stripe, Zapier and Metabase are known only from docs.
  - GitHub's code-search API hit its rate limit mid-run. Supabase Studio's API-keys and project-switcher code was **not** inspected.
  - Whether a "Continue" button is tied to the download is **unknown** for GitHub and 1Password. Their docs do not say.
  - A Segment docs screenshot I downloaded turned out to be an event-delivery metrics view. It is kept only as a counter-example (U-01).

## 2. Product table

| Product | Catalog layout | On click | Credential form and help | Setup wizard / Back / skip | Recovery and secret handling | Shell and project switcher | Empty state / theme | Evidence |
|---|---|---|---|---|---|---|---|---|
| **Airbyte** (self-managed) | Search on top, then tabs Certified / Marketplace / Custom, then a "Suggested" connector grid. Each item shows an icon, name and support-level badges. Grid and list views both exist. | Full page "Sources / New source". Cloud adds an Agent / Form toggle. | Form with docs. When editing, the docs panel sits "on the right side of your screen". Draft save is possible ("Save draft" marks the source **Draft**). | Not applicable. After "Set up source" the connection is tested, then the New Connection page opens. | — | Left sidebar: org switcher, workspace switcher, nav, Help, **Light mode** toggle, user. Breadcrumb top bar. | Has light and dark modes (toggle visible). Empty state unknown. | `raw/competitor-teardown/airbyte/SelectConnector.tsx.txt:48-50,166-171,635-665`; `ConnectorButton.tsx.txt:43-56`; `ConnectorList.tsx.txt:18`; `SuggestedConnectors.tsx.txt:75-82`; `airbyte/connector-setup-agent.png`; https://docs.airbyte.com/platform/using-airbyte/getting-started/add-a-source |
| **Fivetran** | Tiles with logos, searchable. In-app categories unknown. Public catalog: search plus a 3-column logo list with a type label. | Hover the tile, then **Set up**. Next step picks the destination. | Form with an **embedded setup guide on the right**. "Save for later" is possible. **Save & Test**. | Not applicable. | — | Left sidebar with an account switcher ("Switch Accounts"), Alerts with a badge, Account Settings. | Connections list: status pills (Active / Broken / Incomplete / Paused / Delayed), search, filter chips, grouping by source, logo per row. Theme unknown. | https://fivetran.com/docs/using-fivetran/fivetran-dashboard/connectors; `fivetran/connector-list-grouping.png`; `fivetran/account-overview.png`; `fivetran/connectors-public.png` |
| **Segment** | Public catalog: Types / Categories filters above logo cards. In-app catalog not verified (docs returned 403 to fetch). | unknown | Source settings use a left sub-nav (Basic, API Keys…). The write key shows with **Copy / Revoke / Generate New Key**. Write keys are client-side keys, not secrets. | unknown | — | Breadcrumb "Sources / Web ▾" with a switcher, tabs (Overview, Debugger, Schema, Settings). | Event-delivery view is chart-heavy, which MIA must not follow (U-01). | `segment/writekey-2.png`; `segment/catalog-public.png`; `segment/sources-page.png`; https://segment.com/docs/connections/find-writekey/ |
| **RudderStack** | unknown (in-app) | Source detail page. | Header has a logo, name, **Enabled** pill, copy chips (Resource ID, Write key) and a **Setup guide ↗** link. An overflow menu holds Rename / Disable / Delete. | — | — | Breadcrumb "← All Sources / JavaScript Source". Tabs: Setup, Overview, Events, Settings, Alerts, Audit Logs. | Theme unknown. | `rudderstack/source-information.png`; `rudderstack/source-overview-tab.png`; https://www.rudderstack.com/docs/dashboard-guides/sources/ |
| **PostHog** (data warehouse sources) | Responsive tile grid (`minmax(15rem,1fr)`), category filter that includes "Self-managed", search "Search sources...". Tiles carry tags: **Already connected**, **Coming soon** (with notify), **Self-managed**. With no match: "No sources match … in {category}. Search all categories" or request a source. | Opens a multi-step wizard (pre-selecting a source starts at step 2). | Stripe example: auth type (restricted key or OAuth), key, two optional fields. Each field has inline help ("Leave blank in most cases…"). The form is kept in `sessionStorage` per source kind. | **Back** is always visible. Where going back is impossible it is *disabled with a reason*: "You can't go back from here" (steps 4–5). **Next** is disabled with the reason "Finish this step to continue". Cancel closes the wizard. | — | unknown (in-app shell not captured) | Light and dark (docs ship both). | `posthog/SourceCatalog.tsx.txt:24,59-76,184-187,206-219`; `posthog/NewSourceScene.tsx.txt:191-199,302-326`; `posthog/sourceWizardLogic.tsx.txt:1298-1307,1744-1747`; https://posthog.com/docs/cdp/sources/stripe; https://github.com/PostHog/posthog/blob/master/products/data_warehouse/frontend/scenes/NewSourceScene/wizardFormStorage.ts |
| **Supabase** | — | — | **MCP config panel:** client dropdown (Claude Code, Codex, Cursor, VS Code, Claude.ai…), project scoping, **read-only** option, feature-group multi-select, "Skip confirmations for selected tools" (empty by default), then a generated snippet per client. Cursor gets a one-click install. Docs open with "Caution: Connecting an LLM to your Supabase projects carries security risks." | — | API keys live in Settings > API Keys and a separate secret key per backend component is recommended. Dashboard reveal mechanics are **unknown** (not in docs; code not checked). | 2025 nav change: org picker in the top header, separate sidebars for org and project, account menu top-right, dashboard reopens the last active org. | README screenshot: dark, icon rail, org / project breadcrumb (date unknown). | `supabase/McpConfigPanel.tsx.txt:21-23,127-133,146-196,223,259`; https://supabase.com/docs/guides/getting-started/mcp; https://supabase.com/changelog/33670-upcoming-breaking-change-to-dashboard-navigation; https://supabase.com/docs/guides/api/api-keys; `supabase/dashboard-readme.png` |
| **n8n** (self-hosted) | Credential picker is a **modal** (max 460px) with a single searchable select ("search for app") and a Continue button that stays disabled until a choice is made. Public catalog: categories, type toggle, large logo cards. | Second modal: credential editor with left tabs **Connection / Sharing / Details**. | Fields plus a link to the credential's docs page. **Save auto-tests the credential** ("When you save a credential, n8n tests it"). | First run: one "Set up owner account" form (email, names, password, agreement). | — | unknown | unknown | `n8n/CredentialsSelectModal.vue.txt:104-160`; `n8n/CredentialEdit.vue.txt:182,355-374,1018`; `n8n/SetupView.vue.txt:27-78`; https://docs.n8n.io/credentials/add-edit-credentials/ |
| **Coolify** (self-hosted) | Server choice as big option cards ("This machine" / "IP address or domain") plus provider cards that each open a **modal** (Hetzner, Vultr, DigitalOcean, Hostinger). | Modal per provider. | SSH key choice: use your own or create one. | Welcome page lists "What you will set up" (3 items with icon, title and one-line description), then Platform Overview → Server type → SSH → Server config → Validation (live checklist: test SSH, check OS, install Docker, configure network) → Project → **Setup complete** with a summary of what was created. **"Skip setup"** sits on Welcome. **Restart onboarding** sits on the final page. A progress indicator is on every step. Each step has an optional "Technical details" footer. | Docs tell users to back up `/data/coolify/source/.env` (holds `APP_KEY`). No in-UI kit. | unknown | unknown | `coolify/boarding-index.blade.php.txt:10-47,63-93,105-141,157-217,235,478-481,588-605,648`; https://github.com/coollabsio/coolify/blob/v4.x/resources/views/components/boarding-step.blade.php; https://coolify.io/docs/get-started/installation |
| **Metabase** | — | — | DB connection step (Next). | Welcome → admin account → "What will you use Metabase for?" → database info (**"I'll add my data later"** skip; sample DB offered) → connect DB → license (optional) → usage-data preferences (opt-out) → newsletter (optional) → AI provider. Back is **unknown**. | — | — | — | https://www.metabase.com/docs/latest/configuring-metabase/setting-up-metabase |
| **Vercel** | Marketplace with type and category dropdowns, search with a `/` shortcut, featured carousel, cards (logo, category tag, one-line description). | Integration **detail page** → Install → **dialog** listing products and billing → plan → name → Create, then lands on the product page. | Product page has a left sub-nav: Projects (connect + environments), Settings, Getting Started, Usage, Resources. | — | — | Dashboard "Integrations" in the sidebar has a **Browse Marketplace** button. Installed items show a **Manage** button. | — | https://vercel.com/docs/integrations/install-an-integration/product-integration; `vercel/marketplace-public.png` |
| **Zapier** | Big search, type tiles with counts, sort and categories on the left, 2-column list (logo, name, one-line description). | unknown (in-app) | — | — | — | — | — | `zapier/apps-directory-public.png` |
| **RevenueCat** | Project > Integrations: **grouped sections**, each a heading plus a one-line purpose ("Understand your customer purchase behavior"). 2-column cards with a logo tile, name and "Configure integration". | Opens the integration's config page, which has a real-time feed of recently sent events. Docs: "+ New" under Integrations. | Per-integration guide in docs. Integrations are configured per project. | — | — | Sidebar with a **project switcher at the top**. Breadcrumb "My Project / Integrations". | Logos are monochrome on grey tiles in this capture. | `revenuecat/setup-integrations.png`; https://www.revenuecat.com/docs/integrations/integrations |
| **Linear** | — | — | — | — | — | Workspace menu at the sidebar top-left: Preferences, Workspace settings, Invite, **Switch workspace (O then W)** submenu with initials avatars and a ✓ on the current one. | Preferences use grouped cards: label plus a one-line description, control on the right. Interface theme selector. | `linear/workspace-switcher.png`; `linear/account-preferences-1.png`; https://linear.app/docs/workspaces |
| **Stripe** | — | — | **Secret / restricted key shown once** after creation: "Save the key value. You can't retrieve it later." Next step: an **"Add a note" field for the location where you saved the key**. Creating a key needs an email or SMS verification code. | — | **Approvals:** rules (action + conditions + Require approval / Block + reviewers). Requests list under Settings > Approvals > Requests with a status filter. Click opens detail, then **Approve / Deny**. 14-day expiry. Events logged in Security history. **Agent-tagged keys** get default approval rules. Single-user accounts can only use agent-actor rules. | Sandbox / live toggle on the API keys page. | — | https://docs.stripe.com/keys; https://docs.stripe.com/account/approvals |
| **1Password / GitHub / Bitwarden** | — | — | — | — | **1Password:** "Emergency Kit" PDF holding sign-in address, email, Secret Key and a **blank field to write the password by hand**, plus a QR code. The user is "asked" to save it at signup and can re-download it from Manage Account. Gate unknown. **GitHub:** "Save your recovery codes" step, **Download** (setup flow) or Download / Print / Copy (settings), button "**I have saved my recovery codes**". Whether that button is tied to the download is unknown. Codes can be viewed again later in settings. **Bitwarden:** recovery code viewable again in Settings after re-entering the master password; "A printed copy kept in a safe place is a good option." | — | — | `1password/emergency-kit.png`; https://support.1password.com/emergency-kit/; https://docs.github.com/en/authentication/securing-your-account-with-two-factor-authentication-2fa/configuring-two-factor-authentication; https://docs.github.com/en/authentication/securing-your-account-with-two-factor-authentication-2fa/configuring-two-factor-authentication-recovery-methods; https://bitwarden.com/help/two-step-recovery-code/ |

## 3. Pattern analysis per job

### 3.1 Connector / integration catalog (owner item O-05)
MIA today puts all 17 providers in 7 groups on one page, with every form expanded: 82 inputs, about 4,400 words, scrollHeight about 16,000 px (persona tour `metrics.txt` and `22-project-sources-tab.png`, raw material kept outside the repo).

Patterns seen:
- **The catalog and the form are separate surfaces in every product inspected.** Airbyte: catalog, then a full-page form. Fivetran: tile → Set up → form. PostHog: catalog grid, then a wizard. n8n: picker modal, then an editor modal. Vercel: detail page, then an install dialog. RevenueCat: card, then a config page. None of these shows more than one provider's credential form at a time.
- **Search sits at the top of the catalog** in Airbyte (`SelectConnector.tsx.txt:635`), PostHog (`SourceCatalog.tsx.txt:206-208`), n8n (`CredentialsSelectModal.vue.txt:123-127`), Fivetran (docs) and Vercel / Zapier (public pages).
- **Grouping:** category headings with a one-line purpose (RevenueCat), a category filter (PostHog, n8n, Vercel, Zapier), or tabs by support level (Airbyte). At 17 providers, RevenueCat-style headed sections plus search is the smallest pattern that fits. PostHog's "Search all categories" escape for zero results covers the case where a filter hides a match (`SourceCatalog.tsx.txt:216-219`).
- **Tile anatomy:** logo (square tile) + name + one secondary line (category, type or "Configure integration") + state tag. PostHog tags: Already connected / Coming soon / Self-managed (`SourceCatalog.tsx.txt:59-76`). Airbyte badges: support level (`ConnectorButton.tsx.txt:45-56`).
- **Connected state lives in two places:** a tag on the catalog tile (PostHog) and a separate list of connections with status pills and last sync (Fivetran `connector-list-grouping.png`, RudderStack `source-information.png`).
- **Help next to the form, not inside it:** a setup guide panel on the right (Fivetran docs, Airbyte docs), a "Setup guide ↗" link in the header (RudderStack), or a docs link from the credential editor (n8n docs).
- **Test on save:** n8n saves and tests in one action (`CredentialEdit.vue.txt:1018`), Fivetran has "Save & Test", and Airbyte tests before moving on.

### 3.2 First-run setup wizard (O-02, O-03)
MIA today: 9 steps shown as a text list ("1. Welcome … 9. Done"). No Back control was visible on step 3 (`04-setup-master-key.png`). The owner reports "I couldn't go back" (brief, item 2).

Patterns:
- **Say up front what will happen:** Coolify's welcome page lists the 3 things it will set up, each with an icon and one line (`boarding-index.blade.php.txt:16-21`). Metabase reassures inline ("Don't worry about picking the wrong option").
- **Back is a visible control; where it can't work, the product says why.** PostHog keeps a Back button and disables it with a tooltip on irreversible steps (`NewSourceScene.tsx.txt:319-325`). It also shows why Next is disabled (`:306`). Coolify instead offers **Restart onboarding** at the end (`:648`).
- **Skip and defer:** Coolify "Skip setup" (`:44-47`), Metabase "I'll add my data later" plus a sample DB, optional license and newsletter steps.
- **Live validation as a checklist:** Coolify's server validation shows 4 named checks with icons (`:478-481`), not a log.
- **The end page shows what was created:** Coolify "Setup complete" with Server and Project checkpoint items (`:588-605`).
- **Progressive disclosure for experts:** Coolify's "Technical details" footer per step (boarding-step component, URL above).

### 3.3 Recovery / master-key handling (O-02)
MIA today: "MIA generated a master key (key id mk_…). It encrypts every credential you save. Back up this key; if you lose it, you will have to re-enter your credentials. The key can be downloaded once." Below that are a download button, an **independent** checkbox "I have stored the key file in a safe place", and Continue (`04-setup-master-key.png`).

Patterns:
- **A named artefact with a purpose-first name:** 1Password calls it an "Emergency Kit" and explains it as access "if you can't sign in". GitHub uses "recovery codes … can help you get back into your account if you lose access". Both lead with what the thing is *for* before how it works (sources in table).
- **The artefact explains itself:** the 1Password kit PDF names the product, the date ("Created for you on …"), each field, and where to get help (`1password/emergency-kit.png`). A file that explains itself is still useful months later.
- **Several ways to save:** GitHub offers Download / Print / Copy in settings. Bitwarden recommends a printed copy.
- **Pair the save step with a "where did you save it" record:** Stripe asks for a note with the location where you saved a show-once key (docs, Create a secret API key, steps 5–6).
- **Confirm gate:** GitHub's confirm label is "I have saved my recovery codes". Whether any of these products **technically ties** the confirm to the download is **unknown** from public sources. None of the docs claims a hard gate.
- **Re-access vs. show-once:** GitHub and Bitwarden let you view the codes again after re-auth. 1Password lets you re-download the kit. Stripe live keys are show-once. MIA's "downloaded once" matches Stripe's model and U-08. The consequence of losing it is gentler in MIA (re-enter credentials) than in 1Password, which the copy could say plainly.

### 3.4 Project / workspace switching and navigation shell (O-04)
- **The switcher sits at the top of a left sidebar** in Airbyte (org and workspace, two levels), RevenueCat (project), Fivetran (account) and Linear (workspace menu with a keyboard shortcut). Supabase moved its org picker to the top header and splits org and project sidebars (changelog 2025-02-18).
- **Breadcrumb in the top bar** (Airbyte "Sources / New source", RevenueCat "My Project / Integrations", RudderStack "All Sources / …", Segment "Sources / Web ▾").
- **Sidebar footer holds Help, theme toggle and user** (Airbyte `connector-setup-agent.png`, Fivetran `account-overview.png`).
- **Settings:** grouped cards, each row a label plus a one-line description with the control on the right (Linear `account-preferences-1.png`), or a left sub-nav inside settings (Segment `writekey-2.png`, Vercel product pages). MIA today has 12 settings sections on one 3,034 px page (`metrics.txt:3`).

### 3.5 Agent / API key / MCP connect page
- **Supabase is the closest analogue.** Pick a client from a dropdown, choose scope (project, read-only, feature groups), then a generated snippet per client, with a security caution at the top (`McpConfigPanel.tsx.txt`; docs URL). Confirmations are kept by default; skipping them is opt-in per tool (`:146-148`).
- **Show-once secret plus a note** (Stripe). **Copy chips** for IDs and keys in headers (RudderStack). **Copy / Revoke / Generate new** (Segment, for a non-secret key).
- Stripe's **agent-tagged keys** tie key creation to governance: they automatically get approval rules (docs, Keys > API keys for autonomous agents).

### 3.6 Approval inbox
- **Stripe Approvals is the only mature public reference found.**
  - Rules are set up in settings.
  - Requests list with a status filter; click opens the details, then **Approve / Deny**.
  - The requester can't approve their own request. Requests expire after 14 days.
  - Every rule and request event goes to Security history.
  - Agents can attach a justification (`reason`) through the API.
  - Mobile push for designated reviewers.
- Note: on single-user accounts Stripe treats the agent key as the independent actor (docs, "Accounts with a single team member"). This is the same framing as MIA's agent-proposes / human-approves model.

### 3.7 Light / dark theming
- Dark is shown as a first-class theme in Linear, Supabase (README) and Airbyte (toggle). The toggle sits in the sidebar footer (Airbyte) or in Preferences > Interface theme (Linear).
- MIA's theme control today is a native `<select>` "Theme: System" in the top-right corner (`04-setup-master-key.png`, `22-project-sources-tab.png`).

## 4. Common patterns of the best
1. **One provider at a time.** The catalog is for choosing. The form opens only for the chosen provider (dialog, side sheet or page).
2. **Logo + name + one line + state tag** per tile. Search first, groups second.
3. **Test on save**, with the result inline. A "Draft / Save for later" state for half-done setups (Airbyte, Fivetran).
4. **Help beside the form** (right panel or a header link), with short per-field help under inputs (PostHog).
5. **Wizard honesty:** a visible Back that explains when it is disabled, Next that says what is missing, skip/defer for optional steps, and an end page listing what was created.
6. **Recovery artefacts named by purpose**, self-explaining when opened later, with more than one way to save (download / print / copy). Show-once secrets are paired with "where did you save it".
7. **Left sidebar shell** with a context switcher at the top and Help / theme / user at the bottom. Breadcrumb in the content header.
8. **Agent access as a guided config builder:** client picker → scope → generated snippet, with a calm security note and confirmations kept on by default.
9. **Approvals as an inbox:** filterable list → detail → Approve / Deny, with expiry and an audit log.

## 5. Gaps nobody closes (openings for MIA)
- **No product found ties "I saved it" to an actual completed download** in a way documented publicly (1Password, GitHub: unknown). MIA could be the one that does it properly: enable the confirm only after the file was produced. Whether the panel can detect a completed browser download reliably is unknown. A "type the last 4 characters of the key id from the file" check is one candidate. This is input for judges, not a decision.
- **Self-hosted tools explain server-side secrets badly.** Coolify tells users to back up `.env` / `APP_KEY` only in the install docs (https://coolify.io/docs/get-started/installation), not in the UI. No self-hosted product inspected has a "recovery kit" moment in its first-run UI.
- **No catalog shows the read/write scope of a connection on the tile.** Stripe has agent-tagged keys and Supabase has a read-only toggle, but no data-integration catalog says "read-only" vs "can write ad changes" at the point of choice. That matters for MIA's U-02.
- **Approval inboxes for ad-account changes do not exist in the data-integration tools** inspected (Airbyte, Fivetran, Segment, RudderStack, PostHog). Only Stripe has a comparable pattern, and only for payments.
- **MCP connect pages are new.** Only Supabase's was verified. None shows "what the agent will be able to see" per project, which matters for MIA's U-09 (project isolation).

## 6. Implications for judges (input, not decisions)
- **O-05 Sources:** the evidence strongly favours a catalog (search + headed groups + logo tiles + connected tag) that opens one provider's form in a dialog or side sheet. That matches the owner's explicit expectation (brief item 5). Open questions for the judges:
  - dialog vs. side sheet vs. page for long forms (Adapty has 4 numbered steps and 4 guide links, `22-project-sources-tab.png`);
  - whether the setup guide goes in a right panel or a collapsible section;
  - Draft state yes or no.
- **Logos:** 17 provider logos must be bundled, with no CDN (U-05). Trademark use rules per provider are **unknown** and need a check. RevenueCat's monochrome-tile treatment (`revenuecat/setup-integrations.png`) is one way to keep logos visually consistent in light and dark.
- **O-02 master key:**
  - rename by purpose, and explain in one sentence what it protects and what happens if lost;
  - make the downloaded file self-explaining;
  - offer copy as well as download;
  - consider the Stripe "where did you save it" note;
  - give the step a real Back, or a disabled Back with a reason;
  - the confirm should depend on the download, which is the owner's explicit complaint;
  - U-08 (never shown again) limits re-access options, so Stripe's show-once model is the compatible reference, not GitHub's or Bitwarden's re-view.
- **Wizard:**
  - replace the 9-item text list with a progress indicator plus a "what we'll set up" intro;
  - skip/defer for Sources, GitHub and Agent;
  - a summary end page.
  - Whether 9 steps should shrink is a judge question. Metabase has 9, mostly skippable. Coolify has about 7 with a skip-all.
- **O-04 shell:** a left sidebar with a project switcher at the top (RevenueCat / Linear / Airbyte pattern), breadcrumb, Help / theme / user in the footer. Settings split into sub-nav or grouped cards. Keep in mind the JS budget (300 KB gzip, `panel/scripts/bundle-budget.mjs`): every pattern above is achievable with plain components, and nothing requires a heavy UI kit.
- **MCP page:** client picker → scope (project, read-only) → snippet, with a calm security note. Show-once token per U-08.
- **Approvals:** filterable inbox → detail with the proposed change → Approve / Deny, plus expiry and an audit trail (Stripe). MIA must keep "no approve tool in MCP" (U-02), which is consistent with Stripe's agent-cannot-self-approve stance.
- **Do not import:** the KPI/spend tiles (Fivetran overview "Spend this month", `fivetran/account-overview.png`) and event-volume charts (`segment/sources-page.png`). Both conflict with U-01. Status pills, last-sync time and row counts are fine.
