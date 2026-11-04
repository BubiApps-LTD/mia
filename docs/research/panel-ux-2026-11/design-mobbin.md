# MIA panel redesign: Mobbin-based design spec

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: Mobbin (web, SaaS): 16 searches (15 screen searches, 1 flow search), 104 screens reviewed, 60 kept as references; `AGENTS.md`, `docs/panel/panel.md`, `panel/src/**` and the persona tour screenshots. Reference screens, moodboard and screenshots are raw material kept outside the repo (no Mobbin images in git); links point to Mobbin itself.

---

## 0. Diagnosis in one paragraph

The panel is a set of correct forms with no frame around them. The shell has no navigation: the only "menu" is a row of underlined links on the Projects page (`Connections Unassigned Data Actions MCP Settings`), and it is gone on every other page. The theme select is the most prominent control on screen. There are no icons, logos, surfaces, status colours or elevation. The tokens have zero chroma and only 10 roles (no success, warning, card or sidebar), so light and dark both become flat grey-on-grey. The two flows the owner tried hide the right action:
- The master key step puts the **download** button and an **unrelated checkbox** side by side. The checkbox alone unlocks Continue, so the owner ticked it and moved on without downloading anything. There is no Back.
- The Sources step/tab renders **every provider's guide and form at once**: 16,000 px tall, ~80 inputs, ~4,400 words, 17 providers in 7 groups (`metrics.txt`).

The redesign below fixes the frame first (shell, tokens, components), then those two flows, then everything else.

**Constraints carried through every screen:** no KPI tiles or business charts (U-01: status, freshness, row counts, backfill progress and sync health only) · nothing reaches the network from the browser except MIA itself (U-05: logos/icons are bundled or proxied by the server) · a saved credential is never shown again (U-08) · approval only in the panel, per action (U-02) · agent-written text is plain, labelled, untrusted (S-08) · WCAG 2.2 AA in both themes (token contrast test) · JS ≤ 300 KB gzip (today 135.7 KB).

---

## 1. Overall design language

### 1.1 Three visual directions

| | Direction | One-line philosophy | Feel | Risk |
|---|---|---|---|---|
| **A** ★ | **Calm control room** | Linear/Vercel-calm neutrals with a faint cool tint, **one iris accent** used only for "the next thing to do", status carried by green/amber/red + icon. | Credible modern dev-tool; reads like Supabase/Linear/OpenAI Platform; zero learning curve for a US founder. | Familiar; identity has to come from the logo and the provider logo grid. |
| B | **Warm data studio** | Warm stone paper, plum accent, a little more air and roundness; a self-hosted tool that feels personal, not corporate. | Friendly, editorial (Monarch/Claude-ish warmth). | Warm greys make status amber look muddy. Less "serious infra". |
| C | **Terminal-precise** | Pure zinc neutrals, cyan accent, 13 px dense type, mono for every identifier, 4 px radius; the panel as an instrument. | Devs love it (Railway/PlanetScale dark). | Cold for a founder persona with "aesthetic concerns". Dense tables at 13 px hurt the light theme. |

**Recommendation: A, with two borrowings from C:** mono for identifiers (bundle IDs, key IDs, tokens, table/column names) and compact tables in Data. Why A:
- the persona is a 32-year-old US founder who "believes UX matters more than UI", so conventions he already knows from Vercel, Linear and Stripe beat novelty;
- an iris/indigo accent is the only hue family that collides with none of the three status colours (green healthy, amber stale or expiring, red error), and status is the main visual language of this panel;
- it gives the 20 provider logos a quiet stage, so the catalog itself becomes the colour.

### 1.2 Tokens (direction A, recommended), oklch

Replaces the 10-token block in `panel/src/index.css`. The names follow shadcn conventions plus the roles MIA is missing. **Every pair below was computed to WCAG 2.2 AA** (text 4.5:1, controls/ring 3:1) with an oklch→sRGB→luminance check; the existing theme test must be extended to the new pairs.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--background` | `oklch(0.99 0.002 270)` | `oklch(0.17 0.006 270)` | content canvas |
| `--surface` (card, popover, dialog) | `oklch(1 0 0)` | `oklch(0.205 0.007 270)` | cards, dialogs, menus |
| `--sidebar` | `oklch(0.975 0.004 270)` | `oklch(0.15 0.006 270)` | app shell rail |
| `--muted` | `oklch(0.965 0.005 270)` | `oklch(0.25 0.008 270)` | hover rows, code blocks, chips |
| `--foreground` | `oklch(0.21 0.015 270)` | `oklch(0.96 0.004 270)` | body text (17:1 / 16:1) |
| `--muted-foreground` | `oklch(0.50 0.015 270)` | `oklch(0.72 0.012 270)` | secondary text (≥5.4:1 on every surface) |
| `--border` | `oklch(0.905 0.006 270)` | `oklch(0.30 0.009 270)` | decorative separators (opaque in dark: the current `10% white` is why dark "disappears") |
| `--input` | `oklch(0.66 0.012 270)` | `oklch(0.52 0.012 270)` | form control boundary (≥3.0:1 / ≥3.2:1) |
| `--primary` (accent, "iris") | `oklch(0.52 0.20 272)` | `oklch(0.72 0.15 275)` | primary buttons, links, selected nav, focus |
| `--primary-foreground` | `oklch(0.99 0 0)` | `oklch(0.18 0.03 275)` | text on primary (5.7:1 / 7.4:1) |
| `--primary-soft` | `oklch(0.955 0.03 272)` | `oklch(0.27 0.06 275)` | selected nav item bg, info callout |
| `--ring` | `oklch(0.56 0.19 272)` | `oklch(0.72 0.15 275)` | focus ring (4.8:1 / 7.5:1) |
| `--success` / `--success-soft` | `oklch(0.50 0.13 155)` / `oklch(0.96 0.035 155)` | `oklch(0.75 0.14 155)` / `oklch(0.26 0.05 155)` | Connected, Synced, Applied |
| `--warning` / `--warning-soft` | `oklch(0.52 0.12 65)` / `oklch(0.965 0.04 85)` | `oklch(0.80 0.13 80)` / `oklch(0.27 0.05 75)` | Stale, Token expires, Needs attention |
| `--destructive` / `--destructive-soft` | `oklch(0.53 0.21 27)` / `oklch(0.965 0.02 27)` | `oklch(0.71 0.18 25)` / `oklch(0.26 0.06 25)` | Auth error, Failed, Reject, Revoke |

`--radius: 0.5rem` (controls 6 px, cards 10 px, dialogs 12 px, badges/pills full).

**B (warm studio):** neutrals hue 60–75, chroma 0.006–0.02 (bg `0.985 0.006 75` / dark `0.19 0.01 60`), fg `0.24 0.02 50`, input `0.64 0.02 60`, accent plum `oklch(0.48 0.14 340)` / dark `oklch(0.74 0.12 340)`. **C (terminal):** neutrals chroma 0 (bg `0.985 0 0` / dark `0.145 0 0`), input `0.64 0 0` / dark `0.50 0 0`, accent cyan `oklch(0.50 0.11 220)` / dark `oklch(0.80 0.12 210)`. Both verified AA with the same status tokens. Swatches: moodboard §Palettes.

**Elevation:** borders over shadows. Cards: `surface` + 1 px `border` + light-only `shadow-xs`. Dialogs/menus: `surface` + border + `shadow-lg` (light) / lighter surface (dark). An overlay scrim `oklch(0.15 0.01 270 / 0.5)`.

### 1.3 Typography

- **Inter Variable**, self-hosted from the panel build (latin subset, `font-display: swap`; ~70–100 KB woff2, not JS so not in the budget; **no Google Fonts CDN**, U-05). Mono: system stack `ui-monospace, SFMono-Regular, Menlo, Consolas` (no second font).
- Scale (px / line-height): 12/16 caption · **14/20 body (UI base)** · 16/24 lead · 18/26 h3 · 20/28 h2 · 24/32 page title · 30/36 wizard hero. Weights 400/500/600 only; titles `-0.01em` tracking; `font-variant-numeric: tabular-nums` in tables and timestamps.
- Mono is for identifiers only (bundle ID, key ID, token, table/column, SQL, file paths), never for prose.

### 1.4 Spacing, layout and density

- 4 px base. Rhythm: 4 · 8 · 12 · 16 · 24 · 32 · 48.
- Shell: sidebar 248 px (collapsible to a 56 px icon rail; becomes a sheet below 1024 px); content max-width 1200 px; forms and dialogs 560–640 px; the wizard is one column of 560 px next to a 280 px stepper rail.
- Controls are 36 px high (32 px "sm" in tables). Hit targets are ≥ 24 px (WCAG 2.2 2.5.8); icon buttons are 32 px.
- Page header pattern: title (24) + one-line description (muted) + primary action on the right + optional tabs underneath.

### 1.5 Iconography

- **lucide-react**, imported per icon (`import { Plug } from "lucide-react"`), tree-shaken: ~0.3–0.5 KB gz each, ~40 icons ≈ 15–20 KB. 16 px in UI and 20 px in nav, `stroke-width 1.75`, `currentColor`, `aria-hidden` unless the icon is the only label.
- One fixed meaning per icon: `CircleCheck` healthy · `Clock` stale · `TriangleAlert` needs attention · `CircleX` error · `KeyRound` credential · `ShieldCheck` approval · `Bot` agent · `Database` data · `Plug` sources · `Boxes` projects · `Smartphone`/Apple/Android platform badges (Apple and Android glyphs come from the logo sprite, not lucide).

### 1.6 Provider logos and app icons

**Provider logos (20 sources):**
1. Bundle them as **one SVG sprite** (`panel/public/logos.svg`, `<symbol id="revenuecat">…`) referenced through `<svg><use href="/logos.svg#revenuecat"/></svg>`. It is a static asset, not JS, about 12 KB gz for 20 marks. Never hotlink (U-05, CSP).
2. Source each mark from the vendor's official brand or press kit first, then from **Simple Icons** (CC0 paths; it covers GitHub, Google Play, App Store/Apple, Google Analytics, Google Ads, Meta, TikTok, BigQuery and others). The integration catalogs on Mobbin (Customer.io, Amplitude, Langdock) use vendor marks the same way, as nominative use. Keep each vendor's clear-space rules and never recolour a multi-colour mark.
3. **Tile them for both themes:** a 40 px rounded-10 tile, `surface` fill plus 1 px `border`, with the mark at 24 px. Monochrome-black marks (GitHub, TikTok, Apple, AppLovin, ECB) use `fill="currentColor"` so they invert in dark mode. Multi-colour marks stay as they are on a white tile in both themes; the tile keeps a light backing in dark.
4. **Fallback** (no clean mark yet, e.g. Tenjin, Superwall, Adapty if the licence is unclear): a monogram tile we draw as SVG (initials on a neutral tile). Never a broken image.
5. `connector.yaml` / the card API gains a `logo` key (the sprite symbol id) and a `display_category`. The token test that forbids hex in `panel/src` must exempt `public/logos.svg` (brand colours live there only).

**App icons:** the owner expects App Store / Play icons. The browser must not call Apple or Google (that would leak the owner's app list and break CSP). Three ways to get them:
- **iOS:** fetch on the server through the App Store connector, either from the iTunes Lookup API (`itunes.apple.com/lookup?bundleId=…` → `artworkUrl512`, public, no key) or by listing the ASC apps. Cache the icon in the data folder and serve it as `GET /api/projects/{id}/apps/{app_id}/icon`. This needs `itunes.apple.com` + `*.mzstatic.com` on the egress allowlist, which is an ADR.
- **Android:** fetch through the Google Play connection (`edits.images.list`, imageType `icon`) when the service account can read the listing.
- **Fallback:** a monogram tile with a platform badge.

→ Open question Q2.

### 1.7 Components to add (shadcn-style, Radix primitives) and budget

| Add | Why | Est. gz |
|---|---|---|
| Dialog + Sheet (`@radix-ui/react-dialog`) | provider dialog, create project, shown-once token, re-auth | ~10 KB |
| DropdownMenu + Popover | project switcher, row menus, user menu | ~12 KB (shared popper) |
| Tabs, Tooltip, Switch, Checkbox, RadioGroup, Select | tabs with roving focus, stream toggles, scopes | ~20 KB |
| `cmdk` | project switcher search + ⌘K | ~8 KB |
| `sonner` (toasts) | non-blocking success/failure | ~9 KB |
| lucide-react (~40 icons) | iconography | ~18 KB |
| **Total** | | **~75–80 KB → ~215 KB of 300 KB** (estimate; verify with `pnpm budget`) |

Not in scope for the budget: CodeMirror or any code editor (~70–150 KB). The SQL console stays a mono `<textarea>` with Ctrl/⌘+Enter. All charting libraries are out (U-01).

Component set to build: Button (primary / secondary / outline / ghost / destructive / link; sm/md; loading), Input, Textarea, Select, Combobox, Checkbox, Switch, RadioCard, Badge (neutral / success / warning / destructive / primary; dot variant), StatusDot, Card, ProviderTile, AppIcon (+ platform badge), Avatar stack, Callout (info / success / warning / danger), CodeBlock (copy, tabs), CopyField (mono, copy, reveal-once), Stepper (vertical), EmptyState, Skeleton, Table (sticky header, compact), Tabs, Dialog, Sheet, Toast, KeyValue list, PageHeader, Sidebar.

### 1.8 Motion

- Hover/press: 120 ms `ease-out` on colour and background. Press: `scale(0.98)` on primary buttons only.
- Dialog: fade the overlay 150 ms; content opacity 0→1 and `scale(0.98)→1` over 180 ms `cubic-bezier(0.16,1,0.3,1)`; reverse 120 ms on exit.
- Sheet: translateX 100%→0 over 240 ms with the same curve.
- Stepper: the check mark draws in (stroke-dashoffset, 200 ms). The step content cross-fades 150 ms with an 8 px slide in the direction of travel (Back slides the other way), which helps orientation.
- Status change (Testing → Connected): the badge cross-fades and the tile border pulses once at 600 ms. No looping animation except the "waiting" spinner.
- Loading: show a skeleton only after 300 ms (no flash) and never a full-page spinner. Long tasks (demo load, test connection) use an inline determinate or indeterminate bar plus text.
- `prefers-reduced-motion: reduce`: drop every transform, keep 100 ms opacity only.

### 1.9 Voice and microcopy

Sentence case. Verbs on buttons ("Connect RevenueCat", "Download key file", "Approve and apply"). One idea per sentence. Explain consequences before asking for a commitment. Never "Official setup guide 1, 2, 3": name the destination ("Open App Store Connect → Users and Access → Integrations").

---

## 2. Per-screen spec

Each screen lists: **Problem · Mobbin references · Recommended pattern · Layout · States & actions · Motion · Accessibility.**

### 2.1 App shell and navigation (O-04)

**Problem.**
- The top "menu" is a row of underlined text links that appears only on `/` (screenshot 20); project pages show only "All projects" (21–25).
- There is no current-location cue, no global/project distinction and no icons.
- The theme select and Sign out are the most prominent controls on every page.
- `max-w-5xl` centres everything, so the panel looks like a document, not an app.

**Mobbin.**
- [Vercel – team/project switcher in the sidebar header](https://mobbin.com/screens/27a86801-1069-48d3-88d0-64ac3fffd167)
- [OpenAI Platform – Organization vs Project sections in one sidebar + breadcrumb switcher](https://mobbin.com/screens/8d6c73ea-8db9-4bfd-9e6e-df9c45572c04)
- [Linear – calm sidebar, inset content panel](https://mobbin.com/screens/bbbfd972-0581-4b69-a920-38cc771ec428)
- [Railway – dark shell, project breadcrumb, settings sub-nav](https://mobbin.com/screens/a1ee572f-24ca-494c-b1f4-a3d49cbeabd1)
- [Customer.io – grouped sidebar sections ("Configure data")](https://mobbin.com/screens/0c34718d-0d46-4f88-8165-9319b77e1e5e)

**Recommended pattern.** Use a persistent **left sidebar with a project switcher at the top and two labelled sections**, in the OpenAI Platform model: *Project* (scoped to the selected project) and *Workspace* (global). Drop the top menu entirely.

**Layout.**
```
┌ Sidebar 248 ──────────────┐┌ Content ───────────────────────────────────────┐
│ [MIA logo]  MIA            ││ Breadcrumb: Simple Kashbok / Sources            │
│ [▣ Simple Kashbok   ⌄]     ││ ─────────────────────────────────────────────── │
│  PROJECT                   ││ Page title                    [Primary action]  │
│  ◻ Overview                ││ One-line description                            │
│  ◻ Sources          ● 1    ││ [Tabs if any]                                   │
│  ◻ Apps                    ││                                                 │
│  ◻ Repos                   ││  … page body …                                  │
│  ◻ SKAN schemas (iOS only) ││                                                 │
│  ◻ Approvals        3      ││                                                 │
│  ◻ Data                    ││                                                 │
│  WORKSPACE                 ││                                                 │
│  ◻ All projects            ││                                                 │
│  ◻ Connections      ⚠ 1    ││                                                 │
│  ◻ Unassigned       12     ││                                                 │
│  ◻ Approvals (all)  3      ││                                                 │
│  ◻ Agents & MCP            ││                                                 │
│ ─────────────────────────  ││                                                 │
│  ⚙ Settings                ││                                                 │
│  [◐] theme  [MT ⌄] account ││                                                 │
│  v0.9 · self-hosted        ││                                                 │
└────────────────────────────┘└─────────────────────────────────────────────────┘
```
- The **project switcher** (Popover + cmdk) shows each project with an app-icon stack, a search box, "All projects" and "New project…". Choosing a project changes only the *Project* section; the URL becomes `/p/:projectId/<page>`.
- With no project selected (the workspace pages), the Project section collapses to the line "Choose a project".
- **Badges** are counts of things to act on: pending approvals, connections in `auth_error` or expiring soon, unassigned items. They are not metrics.
- **Theme** becomes an icon button in the sidebar footer (menu: System / Light / Dark). **Sign out** moves into the account menu.
- The **data map**: the global Data page and the project "Data" item are the same page with the scope preset.

**States & actions.** The current page has `aria-current="page"`, a `primary-soft` background and `primary` text with a 2 px left indicator. Hover uses `muted`. Badges: warning or destructive dot for problems, neutral pill for counts. The collapsed rail shows icons only with tooltips. Below 1024 px a hamburger opens the sidebar as a sheet.

**Motion.** Collapse/expand animates width over 200 ms; labels fade at 100 ms. The switcher popover fades and scales from its anchor.

**Accessibility.**
- `<nav aria-label="Main">` with two `<h2>`-labelled groups. Keep the skip link.
- The switcher is a combobox (cmdk) with ⌘K as a second entry point.
- Badge numbers carry `aria-label` text ("3 approvals pending").
- Focus order: skip link → switcher → nav → main.

### 2.2 First-run setup wizard (O-02)

**Problem** (screenshots 01–15).
- The nine steps are a horizontal text list that wraps, with no grouping and no indication that they can be revisited.
- **There is no Back on any step.**
- *Master key* (04–05):
  - jargon (key id `mk_…`, "re-enter your credentials") and no explanation of what the key protects, when it is needed, or how it differs from the password;
  - the **Download button and the "I have stored the key" checkbox are independent**, so ticking the box unlocks Continue without any download (this is exactly what the owner did);
  - the key is downloadable **once**, so a blocked browser download loses it for good.
- *Sources* (09–11): 16k px of every provider's guide and form.
- *Agent* (13–14): five raw code blocks stacked vertically; you scroll past clients you don't use.

**Mobbin.**
- Recovery keys:
  - [Zapier – stepper + Next disabled with an explanatory tooltip until copy/download](https://mobbin.com/screens/7f5d9d17-9c86-42b7-b228-d6d26e50710c)
  - [GitLab – "Proceed" disabled until copy, download or print](https://mobbin.com/screens/f7a5614b-2e13-468f-90ce-2e3c218c7ec2)
  - [Monarch – recommends a password manager](https://mobbin.com/screens/e21d6d4a-bc90-49c6-9b5a-1de7e086105e)
  - [Expensify – "Step 1 of 3" with a back chevron and the consequence first](https://mobbin.com/screens/015711cf-865b-4159-8fbd-ff3945876578)
  - [Coinbase – "created **and downloaded**", then "I've saved my key"](https://mobbin.com/screens/73007b47-cdb2-452d-a4b4-d725d333e6c8)
- Steppers:
  - [Figma – numbered rail, Back + "Next: Theme"](https://mobbin.com/screens/68c2e030-6eac-46f0-9b0d-9aead62e27c1)
  - [Mixpanel – vertical stepper with check states, Go back / Verify](https://mobbin.com/screens/cb0e6ab2-7942-4517-ad9a-2963ac25c104)
  - [Clerk – vertical timeline with a live "Waiting for you…" state](https://mobbin.com/screens/15f6fc1f-bf15-42fe-9791-68a3f379bd30)
  - [Grok – steps left, brand panel right, "Go back"](https://mobbin.com/screens/e8e9c33e-6331-4d83-a846-598d19e8a42b)
- [Basedash flow – "What data would you like to connect?" logo tiles + "Start with demo data"](https://mobbin.com/flows/64ef259f-0f5e-4a3b-9e14-5bdef2f9ff1f)
- [Customer.io flow – setup checklist → "Congrats! You completed setup"](https://mobbin.com/flows/22e87ca1-31ff-4e26-8a20-e3a0b610343a)

**Recommended pattern.** A focused full-screen wizard without the app sidebar. A **vertical stepper rail grouped into three phases** sits on the left, one task per screen on the right, and a **sticky footer has Back · (Skip) · Continue to <next step>**.

**Layout.**
```
┌ 280 rail ───────────────┐┌ 560 content ───────────────────────────────┐
│ [MIA logo]              ││ Step 4 of 10 · Secure your server           │
│ SECURE YOUR SERVER      ││ Back up your encryption key        (h1 30)  │
│ ✓ Welcome               ││ lead paragraph (16, muted)                  │
│ ✓ Admin password        ││ [explainer rows] [key card] [actions]       │
│ ✓ Two-factor (optional) ││                                             │
│ ● Encryption key        ││                                             │
│ ADD YOUR FIRST PROJECT  ││                                             │
│ ○ Demo or your data     ││                                             │
│ ○ Project & apps        ││                                             │
│ ○ Sources               ││                                             │
│ ○ GitHub (optional)     ││                                             │
│ CONNECT YOUR AGENT      ││─────────────────────────────────────────────│
│ ○ Agent                 ││ [← Back]        [Skip]  [Continue to Demo →]│
│ ○ Done                  ││                                             │
└─────────────────────────┘└─────────────────────────────────────────────┘
```
Completed steps in the rail are links. Future steps are inert. Below 900 px the rail becomes a compact "Step 4 of 10 · Encryption key ⌄" disclosure.

**Back semantics** (the server commits most steps):
- *Welcome* and *Two-factor* are freely revisitable.
- *Admin password* revisited shows "Password set ✓ · change it later in Settings" (read-only).
- *Encryption key* revisited shows its final state.
- *Mode* revisited after demo data loaded shows a locked card ("Demo data is loaded; to use your own data, delete the demo projects later in Settings"), because the API refuses a switch (409).
- *Project & apps*, *Sources* and *GitHub* stay fully editable (PATCH and apps editor).
- Back never discards server state. It only navigates.

**Step-by-step.**
1. **Welcome.** Hero: logo + "Your data, your server, your agent." Three icon rows (what MIA does / does not compute / approves every ad change) and a "~10 minutes" estimate. One CTA: "Get started".
2. **Admin password.** Strength meter (length-based, 12+ chars, no metric), show/hide toggle, "Use a password manager" hint.
3. **Two-factor (optional).** QR + secret in a CopyField and a 6-digit code input. "Skip for now" is a ghost button.
4. **Encryption key** (rename from "Master key": the word "master" suggests a login).
   - **Lead:** "MIA encrypts every API key you connect with one key file that lives on this server. Download a copy now and keep it somewhere other than this server."
   - **Three explainer rows** (icon + bold label + one sentence):
     - **What it protects:** your saved source credentials (RevenueCat, Google Ads…), not your data.
     - **When you need it:** restoring a backup on a new server, or moving MIA.
     - **If you lose it:** your data stays, but every credential must be entered again. Nobody, including us, can recover it.
   - **Key card:** `KeyRound` icon, file name `mia_master_key`, mono key ID, "32 bytes", and a status badge "Not downloaded yet" (warning).
   - **Primary button:** "Download key file". After success the card turns success ("Downloaded · 12:04 · look in your Downloads folder") and a secondary "Download again" appears while it is still allowed (see Q1).
   - **Gate:** the confirmation checkbox **appears only after a successful download** ("I've moved the file to my password manager or another safe place"). Before the download, Continue is disabled and the helper text under it says "Download the key file to continue" (Zapier pattern). Continue is never enabled by the checkbox alone.
   - **Tip callout:** "Store it as a file attachment in 1Password or Bitwarden" (Monarch).
   - **Supplied-key branch:** info callout "You supplied your own key (`/run/secrets/mia_master_key`). Keep your copy backed up." Continue enabled.
   - **Error:** "The download didn't start. Your browser may have blocked it." + Retry (requires Q1).
5. **Demo or your data.** Two large RadioCards (Basedash):
   - "Explore with demo data": three sample projects, ready in about a minute.
   - "Connect my apps": a provider-logo mosaic as the card art.
   Demo loading shows an inline progress line with live steps ("Loading demo set → Building warehouse → Publishing"), retry on failure, and the CTA "Continue" once done.
6. **Project & apps.**
   - Project name and an aliases chip input ("Other names your agent may use").
   - "Add your apps": a single search field accepting an **App Store or Play URL, bundle ID or package name**. The result row shows the app icon, name, platform badge and ID (see §2.3 and Q2).
   - The added apps list as icon cards with a Remove action.
7. **Sources.** The same catalog as §2.4, pre-filtered to "Recommended for your apps" (Revenue + Store first). The footer says "2 connected · You can add more later", with Skip and Continue.
8. **GitHub (optional).** One provider card with a "Connect GitHub" dialog, then a repo picker. "Skip" is visible.
9. **Agent.** The client picker + shown-once token from §2.6. After the snippet is copied, a live block shows "Waiting for your agent's first call…" (Clerk), polling `GET /api/mcp/calls` every 3 s. It turns success: "Claude Code connected · first call 12:31". "Skip, I'll do it later" is available.
10. **Done.** Success check animation, the suggested first prompt in a CodeBlock with Copy ("What's connected in MIA and how fresh is the data?"), and the CTA "Open Simple Kashbok".

**States.** Each step has loading (a skeleton of its own layout), a server error (Callout danger + Retry; the step stays) and a resume after reload (the existing `resumeStep`).

**Motion.** Step content slides 8 px plus fade in the travel direction. Rail check marks draw in.

**Accessibility.**
- `<nav aria-label="Setup progress">` with `<ol>`; the current step has `aria-current="step"`; completed steps read "completed".
- Focus moves to the step `<h1>` on change (already implemented; keep).
- A disabled Continue is linked to its helper text through `aria-describedby`, so screen-reader users hear why.
- The download success is announced via `role="status"`.

### 2.3 Projects list, create project, add apps (O-03)

**Problem** (screenshots 07, 08, 20, 21). Projects are a text link inside a box. "New project" is an always-open form on the home page. Apps are text rows ("Simple Kashbok · iOS com.example.kashbok"). Add-app is a long form (platform radio, store connection select, name, bundle ID, App Store ID). There are no icons anywhere.

**Mobbin.**
- [Vercel – project cards with repo, status icon, last activity](https://mobbin.com/screens/27a86801-1069-48d3-88d0-64ac3fffd167)
- [Unity Cloud – projects list with icon tiles, search, list/grid toggle](https://mobbin.com/screens/1ca6414d-04db-4869-bbfd-0cdfe87cff55)
- [Tailscale – "Add an app" modal with a searchable target picker showing logos](https://mobbin.com/screens/bd7aaa68-75ed-41c6-b8d5-8ba7507f9a21)
- [ClickUp – create modal with option cards and Back](https://mobbin.com/screens/eefd3afd-0980-4f55-9e2e-cabc1eed4732)
- [Linear – projects empty state](https://mobbin.com/screens/5273571d-4f58-410a-97a0-f6018dc8b80f)

**Recommended pattern.** Project **cards grid** (or a list toggle). **"New project" opens a Dialog**. **Add app uses one smart field with icon resolution.**

**Layout: projects page** (`/projects`, Workspace → All projects):
- PageHeader "Projects" + "New project" (primary) + search.
- Grid of 3 columns at ≥1200 px, 2 at ≥768 px. Each **ProjectCard** contains:
  - an app-icon stack (up to 3, 32 px rounded-8, with platform badges),
  - the project name (16/600) and aliases (muted, truncated),
  - a **source strip**: up to 6 provider tiles of 20 px with a status dot each, then "+4";
  - one status line: "6 sources · 1 needs attention" (warning icon) or "All sources synced 14 min ago" (success);
  - a pending-approvals pill when there are any.
  The whole card is a link; a "…" menu offers Rename and Open data.
- No revenue, installs or any number derived from business data (U-01).

**Create project dialog** (560 px): Name, Aliases (chip input), optional Description and "Reporting currency hint" (Select of ISO codes). Primary "Create project" → navigates to `/p/:id/apps` with the add-app field focused.

**Add app** (Apps page and wizard step 6):
- One field: *"App Store or Google Play link, bundle ID or package name"*. Pasting `apps.apple.com/…/id123` or `play.google.com/…?id=com.x` fills the platform and IDs automatically.
- If a store connection exists, a second tab says "Pick from App Store Connect / Google Play" and lists the account's apps with icons (discovery).
- Result preview row: icon 40 px, name, platform badge, ID mono, then "Add app".
- Only when resolution fails does a manual form expand (platform, name, bundle ID, App Store ID), behind a link "Enter details manually".

**Apps page:** AppCards (icon 48, name, platform, ID with copy, linked store connection "via App Store Connect ✓", Remove in an overflow menu with a confirm dialog that explains the binding removal).

**States.**
- Empty projects: icon tile `Boxes`, "Create your first project", "A project groups the apps whose data your agent should see together.", CTA + "Load demo data" link.
- Loading: 3 card skeletons.
- Conflict (409, the store key belongs to another project): an inline danger callout naming the project with "Open <project>".

**Motion.** A new card fades and scales in. A removed card collapses its height over 200 ms.

**Accessibility.** Each card is one link with the name as its accessible name and an `aria-describedby` status line. The icon stack is `aria-hidden`; the app names are listed in visually hidden text.

### 2.4 Sources / integrations catalog (O-05, owner-fixed)

**Problem** (screenshots 09–11, 22–23; `metrics.txt`). A project's Sources tab is a binding table, then **every** provider rendered at once:
- guide steps, "Official setup guide 1 2 3 4" links and every input;
- 16,054 px tall, 82 inputs, 17 providers;
- no logos, search or filters;
- connected vs available is not distinguishable.

**Mobbin.**
- [Langdock – All / Connected / Needs configuration chips, inline "Connected" + Connect per card](https://mobbin.com/screens/1220a80f-e373-46cb-91b8-c03e048f275b)
- [Perplexity – Discover / All / Connected / Available + category menu, checkmarks](https://mobbin.com/screens/d55ae036-f712-40c1-b4c5-9650aa9dd6e4)
- [Customer.io – type and category filter rail + search + data-direction tag](https://mobbin.com/screens/0c34718d-0d46-4f88-8165-9319b77e1e5e)
- [Amplitude – Sources/Destinations tabs, category rail, Popular row](https://mobbin.com/screens/c25fb359-5a1e-46c0-8620-bb046b00bd90)
- [Remote – category pills, logo cards with "+ Add"](https://mobbin.com/screens/7fedb321-6217-4230-a1f1-7f2e33fb0467)
- [Vercel Marketplace – category list with icons](https://mobbin.com/screens/7919ab35-9297-4062-ad5e-d8100878ee66)
- Dialog form:
  - [n8n – credential modal: left tabs, "Connection tested successfully" + Retry, docs hint](https://mobbin.com/screens/d692ee23-3644-494e-9f0b-b09d8e04d073)
  - [ElevenLabs – provider dialog with Configure/About tabs, Back + Connect](https://mobbin.com/screens/717b6615-d4dd-4de8-8e2a-6ebad8093fd2)
  - [Base44 – console path as field hint, read-only reassurance, error callout](https://mobbin.com/screens/4cba91aa-e4e5-429d-814e-5136f73d3605)
  - [Twingate – compact dialog with inline auth error](https://mobbin.com/screens/e15687ca-e18a-4e48-bb16-9f25e709c757)
  - [Bolt – "Where can I find my API key?" helper](https://mobbin.com/screens/7538011a-4f52-4c28-826a-3c044cab8203)
- [Replit – side sheet with "How to find your credentials" numbered steps + Open provider docs + redirect URL to copy](https://mobbin.com/screens/17f5b35c-aa12-4a78-853d-5ed10ec33044)

**Recommended pattern.** A **catalog of provider cards** (logo, name, one-liner, status) with **search + status segmented filter + category chips**. **Clicking a card opens a Dialog that contains only that provider**: an internal 3-step mini-flow, *Get credentials → Enter & test → Choose what belongs to this project*.

**Layout** (`/p/:id/sources`; the wizard step embeds the same body):
```
Sources                                            [Search sources…  /]
Connect where Simple Kashbok's data lives. MIA only reads.
[All 18] [Connected 3] [Needs attention 1] [Available 14]
Revenue · Store · Ads · Analytics · Ad revenue · Attribution · Code · Warehouse · FX
── Connected to this project ───────────────────────────────────────────
[RevenueCat ✓ Synced 12 min ago] [App Store Connect ⚠ Token expires in 5 d] [AdMob ✓]
── Revenue ─────────────────────────────────────────────────────────────
[RevenueCat] [Adapty] [Superwall]
── Store ───────────────────────────────────────────────────────────────
[App Store Connect] [Google Play]
…
```
- **SourceCard** (min 260 px, auto-fill grid):
  - ProviderTile 40 → name (15/600) → one line (category · "Account connection" or "Project key") → footer status;
  - status is one of: `Not connected` (no badge, "Connect" ghost button) · `Connected · Synced 12 min ago` (success dot) · `Needs attention` (warning) · `Can't connect` (destructive, `auth_error`) · `Coming soon` (muted, disabled card; unshipped connectors).
  - Account-level connections already made in another project show "Connected in your workspace · Use for this project".
- **Filters:** search matches name, category and aliases ("MMP" → AppsFlyer, Adjust, Tenjin). Category chips are toggle buttons with counts. The URL keeps `?q=&status=&category=` so state survives reload. "/" focuses search.
- **Category labels in plain words:** "Attribution (MMP)", "Ad revenue (mediation)", "Code (GitHub)", "Warehouse (BigQuery export)", "Exchange rates (ECB)". ECB FX is `reference`/`auth: none`, so it shows as "Built in · always on", not as a card to connect.

**Provider dialog** (640 px, max-h 85 vh, body scrolls, footer sticky):
- **Header:** ProviderTile 40 + "Connect RevenueCat" + a level badge ("Account connection: connect once, reuse in every project" or "Project key: one per project") + close.
- **Mini-stepper** (3 dots, labelled) — this is where the old wall of text gets split up:
  1. **Get your credentials.** Numbered guide steps from `auth.steps`. Each step can carry "Open App Store Connect ↗" with the real destination name (not "Open the console"). Official guides are shown as named links ("RevenueCat: API v2 keys ↗"). A notice callout is used where the connector has one (e.g. Adapty export prerequisites). Button: "I have my credentials →".
  2. **Enter & test.** Fields generated from `credential_schema`:
     - label, hint, `password` fields masked with show/hide, `textarea` for key files with a drop zone ("Drop the .p8 / JSON file or paste it");
     - "Connection name" prefilled and folded under "Advanced";
     - primary "Save and test" shows an inline progress "Testing with RevenueCat…" and then a **result callout**:
       - success: "Connected. MIA can read 3 apps and 12 products.";
       - failure: "RevenueCat refused the key: missing permission `charts_metrics:read`", with "How to fix ↗" (`fix_url`) and "Edit fields".
     - The secret field is cleared after save (U-08).
  3. **Choose what belongs to this project** (account-level only). Discovery list with checkboxes, preselected when a part matches a registered app ("Matches Simple Kashbok (iOS)"). Parts already bound elsewhere are disabled with "In project X". Primary "Use 2 for Simple Kashbok".
- **Footer:** Back (steps 2–3) · Cancel · primary.
- **After finishing,** the dialog closes, the card animates into "Connected" and a toast says "RevenueCat connected · first sync starts now".
- Opening a **connected** card opens the same dialog on a "Manage" view: status, last sync, "Test again", "Change credential", "Open connection page →" (full detail, §2.5), "Remove from this project".
- **OAuth sources** (Google Ads, TikTok Ads): step 2 is "Sign in with Google" plus a client ID/secret explainer; the dialog returns from `/oauth/callback` to the same step.

**States.**
- Search with no match: "No source matches 'xyz'. MIA ships 18 connectors. Request one on GitHub ↗".
- Loading: a grid of 9 card skeletons.
- Catalog fetch error: a page callout + Retry.
- Dialog server errors (422 names the field) are shown inline under that field, never echoing the value.

**Motion.** The dialog uses §1.8 timings. Steps inside the dialog cross-fade with a 6 px slide. The success badge cross-fades.

**Accessibility.**
- Cards are `<button>`s (open dialog) with an accessible name ("RevenueCat, Revenue, not connected") and keep a visible focus ring.
- The dialog is a Radix Dialog with `aria-labelledby` on the title and `aria-describedby` on the level text. Focus goes to the first actionable element of the step, and closing returns focus to the card.
- Status is never colour-only (icon + text).
- The mini-stepper is an `<ol>` with `aria-current="step"`.

### 2.5 Connection detail, sync health, errors

**Problem.** `connection-page.tsx` (612 lines) is one long page: credential form, streams, backfill, errors, writes, with no hierarchy and no status header. Errors appear as text far down the page.

**Mobbin.**
- [Databricks – run status header + event log with level filter](https://mobbin.com/screens/2a53f9eb-b8e1-4958-afb7-f441acbdf414)
- [Sentry – request log table with status pills + "Errors only"](https://mobbin.com/screens/de9d35ab-8456-4255-8fa7-49000ea9b7a2)
- [GitBook – integration detail header + "Installed on" list](https://mobbin.com/screens/1d243cb8-92c1-43f1-bd59-c05c040578ad)
- [PlanetScale – workflow progress + log](https://mobbin.com/screens/5f5eaa57-6092-4ff4-af1f-278a3b160f31)
- [n8n – "Account connected" + Reconnect](https://mobbin.com/screens/9bf67092-1aeb-4a28-b881-8fbf2a57eb06)
- [Perk – insufficient-permission explainer](https://mobbin.com/screens/4039b979-fcf0-421d-a05f-184b00c12065)
- [Dropbox Dash – "Couldn't connect" + Try again](https://mobbin.com/screens/f10e8de9-fc45-47d7-8ada-238f1ea8d062)

**Recommended pattern.** A detail page with a **status header and tabs**. Problems surface as a **banner at the top with one fix action**.

**Layout** (`/connections/:id`):
- **Header:**
  - ProviderTile 48, connection name, status badge (Healthy / Syncing / Stale / Can't connect / Paused);
  - meta line: "Account connection · Used by Simple Kashbok, Zen Habits · Created 3 Nov";
  - actions: "Test connection", a "…" menu (Rename, Pause syncing, Remove).
- **Problem banner** (only when needed):
  - destructive "MIA can't read Google Ads: the refresh token was revoked on 4 Nov. [Reconnect]";
  - warning "App Store Connect key expires in 5 days. [Replace key]".
- **Tabs:**
  1. **Overview.** Streams table: stream name (+ description tooltip) · Switch on/off · schedule ("Every 12 h", Select override) · last success (relative + exact time in a tooltip) · next pull · backfill progress (thin determinate bar "214 / 730 days", operational and allowed) · status dot.
  2. **Activity.** Job log (Sentry/Databricks): time · stream · result pill (`OK` / `Failed` / `Rate limited`) · rows · duration · redacted error, with "Errors only" toggle and pagination.
  3. **Credential.** KeyValue rows "API key · saved · never shown again" with "Replace credential" opening the dialog's step 2. U-08 copy: "MIA never shows a saved key again. Replace it if you are not sure it's right."
  4. **Projects.** Bound parts per project with Unbind and "Add to a project".
  5. **Writes** (ad networks only). Read-only by default; "Enable writes" explains the separate write key and links to Approvals settings.

**States.** Syncing shows an indeterminate thin bar in the header. A stale stream gets a warning dot and the tooltip "No successful pull in 2 days (expected every 12 h)". An empty activity log says "No pulls yet. The first one starts within a minute."

**Accessibility.** Tabs use Radix (roving tabindex). Stream switches are labelled "Sync <stream>". The banner is `role="alert"` only when it appears after load, otherwise a static region.

### 2.6 Agents & MCP ("Connect your agent")

**Problem** (screenshots 13–14, `mcp-page.tsx`). The token is shown as a raw block followed by five stacked snippets (Claude Code, Cursor, Codex, Gemini…). The endpoint is an unstyled `127.0.0.1` URL. Nothing confirms the agent actually connected. The OAuth section (claude.ai, ChatGPT) is mixed into the same long page.

**Mobbin.**
- [Subframe – "Connect to code": one accordion row per client (Claude Code, Cursor, Codex…) + CLI copy](https://mobbin.com/screens/3dae53ee-1c60-40dd-a25d-f18a491ffd69)
- [Vercel – "Install coding agent plugin" one-liner with client logos](https://mobbin.com/screens/24cd6b8c-c46b-4fe9-a492-ec559f00bd48)
- [Resend – inline steps with language tabs on one code block](https://mobbin.com/screens/c8a4ce98-bb3d-49a5-9141-881956d5a15b)
- [Claude – connectors list with Connected/Configure states](https://mobbin.com/screens/e6ade293-ed67-4901-8d3c-4196c31b842e)
- [Claude – per-tool permissions, read-only vs interactive](https://mobbin.com/screens/2eb6c9a1-64f2-46a8-9cf8-ba9b1897ba86)
- [Gamma – "Close and hide forever"](https://mobbin.com/screens/3762fc5a-915b-4783-a48b-01f01c95c49a)
- [Grok – first API key shown once + "provisioned correctly"](https://mobbin.com/screens/1a0646dd-7755-425a-ac0b-65bd598b219f)

**Recommended pattern.** **Pick your client → get one tailored snippet → see the first call arrive.** Tokens and OAuth are management sections below.

**Layout** (`/agents`):
- **Endpoint card:**
  - CopyField with the MCP URL;
  - reachability badge: "Local only (127.0.0.1)" in neutral, with "Set a public HTTPS URL to use claude.ai or ChatGPT → Settings", or "Public · https://mia.example.com/mcp" in success;
  - "OAuth: on/off".
- **"Connect a client"** tile row with logos: Claude Code · Claude (web/desktop) · ChatGPT · Cursor · Codex · Gemini CLI.
  - A **local client** (token-based) opens a Dialog. Step 1 is the token: name prefilled ("Claude Code on MacBook"), scope RadioCards ("Read data" default / "Read + propose ad changes" with a note that approval still happens here), projects (All / selected). Step 2 is **shown once**: one CodeBlock for *that* client only, with a Copy button, a warning callout "This token is shown once. MIA keeps only its hash.", and a live "Waiting for the first call…" line that turns into "Connected · `list_sources` at 12:31". The button says "Done, hide the token" (Gamma).
  - A **remote client** (claude.ai, ChatGPT) shows a guide (public URL required, then add a custom connector, then the OAuth consent) with the issuer URL to copy. It is disabled with an explanation until a public HTTPS URL is set.
- **Tokens table:** name · scopes (badges Read / Propose) · projects · created · last call (relative) · Revoke (confirm dialog naming the consequence).
- **Recent calls:** compact table (time · token · tool · rows · duration · error pill) with a token filter, read from the audit log.
- **OAuth clients and grants:** a collapsible section for advanced users.

**States.** No tokens: an empty state with the client tiles as the CTA. A revoked token's row is muted with a "Revoked" badge. The waiting state times out after 10 minutes with "No call yet. Check the URL and token" + troubleshooting links.

**Accessibility.** The code block has a labelled Copy button ("Copy Claude Code command") and copy success is announced via `role="status"` "Copied". The token is never put into `aria-live`.

### 2.7 Approvals inbox (agent-proposed ad changes)

**Problem.** The list and proposal pages are text-heavy. The decision buttons don't stand out from the evidence. Master switch and guardrail settings sit on the same route as the review.

**Mobbin.**
- [StackAI – Pending / Approved / Rejected tabs with counts, inline approve/reject](https://mobbin.com/screens/3ee3b3f3-ee96-480d-bb21-17369bed1b03)
- [7shifts – request detail: Pending badge, row-by-row change list with status dots, Approve/Decline](https://mobbin.com/screens/4a0cc094-3cb5-4a29-ac2e-4d545790cd8b)
- [PlanetScale – diff cards with change-type summary (created/altered/dropped)](https://mobbin.com/screens/266ac9d3-7e99-4344-8d7a-08ed53dc9fcb)
- [Hex – review side panel Comment / Approve / Request changes](https://mobbin.com/screens/b6d30984-785d-4ae1-a740-986428e63945)
- [Devin – side-by-side diff with an info rail](https://mobbin.com/screens/e48cb198-fd26-4a92-b17a-a988aa5cbef8)

**Recommended pattern.** An **inbox list** (Pending | History) leads to a **review page** whose content runs top to bottom: *what changes* (diff) → *is it safe* (guardrails) → *why the agent wants it* (untrusted rationale), with a **sticky decision bar**.

**Layout.**
- **List** (`/approvals`, plus a project-scoped variant):
  - SegmentedControl "Pending 3 · History", a project filter and a platform filter;
  - rows: platform logo · one-line summary in plain words ("Raise daily budget of *US – Broad* from 50.00 → 70.00 USD") · project chip · proposed by (token name + `Bot` icon) · age · guardrail state icon (all passed / 1 blocked) · chevron.
  - Approval happens only on the review page; there are no inline approve buttons, so every approval is a reviewed one (U-02).
- **Review** (`/approvals/:proposalId`):
  - per action, a Card:
    - header: platform logo, entity name, action type badge, status;
    - **diff table:** Field · Current (read from Google Ads at 12:03) · Proposed, with removed/added emphasis via `destructive-soft` / `success-soft` backgrounds and +/− glyphs;
    - **platform budget rule** callout (info);
    - **guardrails** checklist (`CircleCheck` pass / `CircleX` blocked + rule text);
    - **warnings** (warning callouts).
  - Below each action, a quoted panel **"Agent's rationale · written by your agent, not by MIA"** in a muted block, rendered as plain text (S-08), with an evidence list.
  - **Sticky bottom bar:** "Reject…" (secondary, opens a reason field) · "Approve and apply" (primary).
    - High-risk actions expand an inline re-auth field (password or 6-digit code) inside the bar before the button enables.
    - "Approve all N": the existing rule (expand the list first) becomes a disclosure "Review the 4 actions this covers", after which the button appears.
  - **Outcome:** a success callout "Applied · read back from Google Ads at 12:05" plus "Undo (creates a new proposal)", or an unknown-outcome warning with "Check again".
  - **Manual step:** the "Open in Google Ads ↗" button + "Verify the change" / "Close without applying".
- **Settings** move to a separate tab, **"Write safety"**:
  - the master switch as a large Switch card (off by default; danger styling when on: "Agents can propose; you still approve each change");
  - per-platform action toggles; limits as inputs with unit suffixes; the audit list of setting changes.

**States.** Empty pending: `ShieldCheck` tile, "Nothing to approve", "When your agent proposes an ad change, it appears here. Nothing changes in your ad accounts without your approval here." A stale proposal (the platform value changed since it was proposed): a warning banner, and Approve is disabled until refreshed.

**Accessibility.**
- The diff table has proper `<th scope>`; colour is backed by +/− text.
- The decision bar is a `<form>`, so Enter does **not** submit approve. The primary button needs an explicit click or Space on focus. Approve gets a confirm step whenever re-auth is not required, worded with the amount.
- The rationale region is labelled.

### 2.8 Data browser

**Problem.** Catalog, preview, column dictionary, freshness and the SQL console share one 513-line page with a scope select and no table navigation.

**Mobbin.**
- [Supabase – table editor: schema select, table search, grid, Data/Definition toggle](https://mobbin.com/screens/86b8bccb-26bd-4502-b395-83c6dfc03c62)
- [Neon – tables sidebar + row detail with column types](https://mobbin.com/screens/0e379f78-1bf7-4dd3-aeb4-87d2a285a71d)
- [Snowflake – SQL editor + query history](https://mobbin.com/screens/50ababfc-d551-49be-9ee4-4851282605cc)
- [Vercel storage – pagination footer "Showing 1–1 (983 ms)"](https://mobbin.com/screens/56b0b27a-adaa-4e06-836d-d3a7a4504112)

**Recommended pattern.** A **three-pane table explorer** (Supabase/Neon): table tree on the left, the table on the right with Preview / Columns / Freshness tabs, and SQL as its own tab.

**Layout** (`/data`, project scope from the switcher or a "Scope: All projects / <project>" select):
- **Left 260 px:** search tables; tree grouped by layer (`core`, `link`, `meta`, `raw`), each with a table count; each table row shows its name in mono, a freshness dot and the row count (muted, operational).
- **Main:** table title (mono) + description + grain + sources (provider tiles 16 px) + "Last pull 14 min ago".
  - **Tabs:** Preview (grid) · Columns (dictionary: name, type, unit, `vendor_computed` badge, `pii_class`, `mcp_exposure` badge) · Freshness (per stream: last complete pull, next pull, gaps) · SQL.
  - **Grid:** sticky header with type under the name (Supabase), mono for IDs, right-aligned exact decimals with currency, row-number column, horizontal scroll with a shadow edge. The footer shows "50 rows · 312 ms · truncated" plus a limit select.
  - The **provenance line** (U-03) sits above every result as a muted KeyValue line ("Generation 41 · published 12:10 · sources: RevenueCat, App Store Connect").
- **SQL tab:** mono textarea (14/22), "Run ⌘↵", max rows / timeout controls, a sandbox note "Read-only · same sandbox as your agent", result grid, and a local history (session only).

**States.**
- Before the first warehouse run: "No data yet. Your first sync is running; tables appear after the first warehouse build (usually a few minutes)." with a link to Connections.
- A query refused by the sandbox: a danger callout with the reason.
- An empty result: "Query returned 0 rows."

**Accessibility.** The grid is a real `<table>` with `<caption>` (table name + scope). The tree is a `role="tree"` or, simpler, a nested list of links. ⌘↵ also has a visible button.

### 2.9 Settings

**Problem.** One 3,034 px page with 12 sections (`metrics.txt`).

**Mobbin.**
- [Graphite – dark settings sections, label + description left, control right](https://mobbin.com/screens/d72b17de-7e8c-4a18-86a8-b4cd8bfa13d3)
- [Railway – access radios + Revoke danger zone (dark)](https://mobbin.com/screens/24ca365a-1b3e-430a-bce5-4d05a3717ca6)
- [GitLab – appearance picker](https://mobbin.com/screens/12a2d9c2-83b0-43e8-b55b-46ad0af3cb4f)

**Recommended pattern.** A settings sub-nav (left, inside content) with one section per route. Rows have the label and description on the left and the control on the right, with Save per section.

**Sections:**
- **General** (public URL with an HTTPS validation hint; update check, off by default, with a U-05 explainer)
- **Security** (password; 2FA; sessions list with "Sign out other sessions"; encryption key: key ID, source, state badge `ready / rotating / restart required`, and the rotate command in a CodeBlock with Copy)
- **Backups & retention** (keep N, folder path mono, files list; deep-mode months; compaction)
- **Repo access** (read deny list; built-in rules shown read-only)
- **Appearance** (System / Light / Dark as preview cards; stored in this browser only)
- **Logs** (level filter, compact mono list, copy)
- **About** (version, licence AGPL-3.0, data folder, schema revision, generation; "Report an issue ↗")

The danger zone (rotate key) gets a destructive-outlined card.

**States.** Unsaved changes show a sticky "Unsaved changes · Discard / Save" bar per section. A 422 shows the field error inline.

### 2.10 Unassigned (secondary screen)

**Problem.** A raw list of campaigns, store apps and ad units with reason codes (`unbound`, `no_app`, `unmatched`).

**Mobbin pattern.** The approvals and access-request inboxes: [Miro](https://mobbin.com/screens/05e59db8-5f5a-4f08-ae23-292fd64fe663), [Melio](https://mobbin.com/screens/bf5a95bf-1d81-4017-ac17-0e35ad2c2885).

**Recommendation.** A triage table:
- type tabs (Campaigns · Store apps · Ad units) with counts;
- rows: provider logo, name (plain text, S-08), reason translated into a sentence ("Promotes an app that isn't registered in any project"), a suggested project preselected in a Select, and "Assign";
- bulk select plus "Assign 12 to Simple Kashbok";
- after assigning, the row says "Moves on the next warehouse run".

### 2.11 Empty, loading and error states (global)

**Mobbin.**
- [Linear – line icon, two-sentence explanation, primary + Documentation](https://mobbin.com/screens/5273571d-4f58-410a-97a0-f6018dc8b80f)
- [Snowflake – small diagram illustration + learn more + CTA](https://mobbin.com/screens/8dc1c325-79fe-4a37-9319-acdf1102e6c2)

**Rules:**
- **EmptyState** = 48 px icon tile (`muted` bg, lucide icon) + title (16/600) + one or two sentences (muted) + one primary action + an optional docs link. There are no raster illustrations; SVG spot art (if any) is drawn by us later (O-08).
- **Loading** = layout-shaped skeletons after 300 ms. Buttons show an inline spinner plus a verb in progress ("Testing…", "Saving…") and keep their width.
- **Inline error** = a danger Callout with **what happened + why + how to fix** + Retry, and the connector's redacted detail behind "Details".
- **Page error boundary:** "Something went wrong on this page" + Reload + "Copy error details" (redacted).
- **Offline/server unreachable:** a top banner "Can't reach your MIA server. Retrying…" with the last-seen time. Existing behaviour on sign-out (P2.18) is kept.
- **Toasts** (sonner, bottom-right, 4 s, pause on hover) only for confirmations of something the user just did. Never for errors that need action.

### 2.12 Light and dark themes (O-01)

**Problem.** Both themes are pure grey (chroma 0). Dark borders are `white / 10%` and disappear on `0.145` black. There is no surface layering, so cards, inputs and the page have the same value.

**Fix.**
- Three surface steps per theme (`sidebar` < `background` < `surface` in light by brightness; in dark the order is `sidebar` darkest, `surface` lightest), with opaque borders.
- A faint 270° tint (chroma 0.002–0.015) so neutrals don't look dead.
- An accent and three status hues with soft backgrounds.
- Every text pair ≥ 4.5:1 and controls ≥ 3:1 (§1.2).

Design both themes from the start: each component spec lists its light and dark tokens, and the moodboard shows both. Default remains **System**.

---

## 3. Implementation order (for the CEO plan)

1. Tokens + Inter + lucide + primitives (Dialog, Sheet, Tabs, Popover, Tooltip, Switch, Toast), then extend the theme contrast test to the new pairs.
2. App shell (sidebar, switcher, routes `/p/:id/*`), keeping old routes as redirects.
3. Sources catalog + provider dialog (owner-fixed), plus the logo sprite.
4. Wizard: rail, Back, encryption-key step, mode cards, add-app field, agent step with live first-call check.
5. Projects grid, create dialog, Apps cards with icons (after Q2).
6. Connection detail tabs + problem banners; Agents page; Approvals; Data explorer; Settings sub-nav.
7. Persona re-review (O-09) on the new build, light and dark.

---

## 4. Open questions for the CEO (each with a recommendation)

1. **Encryption key "download once".** Today the server releases the key file exactly once (`410` afterwards). If the browser blocks or loses the download, the owner can never back it up. → **Recommend:** keep it downloadable until the owner confirms "I've stored it" (a new `POST /api/setup/master-key/confirm`), then close it. Also offer "Copy as text" (base64), which `mia restore` would accept. This needs a small backend change plus a docs/secrets update.
2. **App icons need an egress decision.** iOS icons via the iTunes Lookup API (`itunes.apple.com`, `*.mzstatic.com`) and Android icons via the existing Google Play connection, fetched server-side, cached in the data folder and served by the panel API. → **Recommend:** yes, as an ADR that adds those two hosts to the App Store connector's allowlist (U-05 stays true: still through the connector allowlist, nothing from the browser). Use the monogram fallback until it ships.
3. **Provider logos.** Bundle official or Simple Icons vendor marks as a local SVG sprite (nominative use, as every integration catalog does), with self-drawn monograms where the licence is unclear. → **Recommend:** yes. Before the public open-source launch, add a NOTICE line listing trademark ownership. Is the owner comfortable shipping vendor marks in an AGPL repo?
4. **Dialog vs side sheet for a provider.** The owner said "dialog". → **Recommend:** a centred Dialog with the 3-step mini-flow for *connecting*, and the full connection page for *managing*. Use a side sheet only if the persona review finds people need to see the catalog while filling the form.
5. **Wizard order: sources before apps?** Picking apps with icons from a connected App Store Connect or Play account is the best add-app UX, but the wizard asks for apps before sources. → **Recommend:** keep *Project & apps* first, with the paste-a-store-link field and iTunes lookup (Q2), so it works without any connection. Offer "Pick from App Store Connect" later, on the Apps page.
6. **Direction choice.** → **Recommend A "Calm control room"** (iris accent, Inter, lucide), with mono identifiers from C. Should the owner see A/B/C side by side in the moodboard before we lock it? It costs nothing: the moodboard already has all three palettes in both themes.
7. **Accent and the upcoming logo (O-10).** → **Recommend** drawing the logo in the iris accent family (single-colour mark that works on both themes) so the brand and the UI accent are the same colour. If the owner prefers another hue for the logo, the accent follows it as long as it stays clear of green, amber and red.
8. **Font.** Inter self-hosted (~80 KB woff2, outside the JS budget) vs the system UI stack (0 KB, looks different on every OS). → **Recommend Inter**: consistent screenshots for the open-source launch, and a predictable persona review.
9. **"Approvals" vs "Actions" naming.** The code and docs say *Actions*; the user's job is *approving*. → **Recommend** labelling the nav "Approvals" (with "Write safety" as its settings tab) and keeping `/actions` URLs as aliases.
10. **Project switcher scope for Data/Approvals.** → **Recommend:** Workspace pages default to "All projects", and entering from a project keeps that project's filter (chip "Simple Kashbok ✕"), so isolation (U-09) stays visible in the UI.
