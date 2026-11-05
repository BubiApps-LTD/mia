# Panel UI stack and visual foundation

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: panel code in `panel/`; brand in `docs/assets/brand/`; shadcn registry `https://ui.shadcn.com/r/styles/new-york-v4/<name>.json` (fetched 2026-11-05); Simple Icons npm 16.36.0; vendor brand pages; measured builds and scripts (raw material kept outside the repo).
> Paths under `raw/` name evidence files (fetched pages, logs, scripts, screenshots); they are raw material kept outside the repo.

This doc decides the UI kit, icons, provider logos, theme tokens, type, spacing and test changes for the panel redesign (O-01, O-04, O-05). It stays inside U-01 (no metric UI), U-05 (nothing from third-party hosts), U-07 (English), U-08, WCAG 2.2 AA and the 300 KB JS budget.

## 1. Decisions in one table

| # | Decision | Why (evidence) |
|---|---|---|
| D1 | Use **shadcn/ui new-york-v4** components on the **`radix-ui`** umbrella package and keep the panel's current setup (`components.json` style `new-york`, `iconLibrary: lucide`). Copy each component into `panel/src/components/ui/` and **adapt it**: see §6. Do not run `shadcn add` as-is. | `panel/components.json` already declares shadcn and lucide. The v4 registry files import `radix-ui`, not `@radix-ui/react-*` (`raw/ui-stack/shadcn-registry/dialog.json`). Unchanged v4 files fail three panel gates (raw colours, focus ring, SPDX), listed in §6. |
| D2 | Add **20 primitives-based components plus about 10 plain ones** (inventory in §2). Defer `select` (Radix) and `command` (cmdk). | Measured total stays near **~250 KB of 300 KB**, including a 25 KB reserve for app code (§3). |
| D3 | Icons: **lucide-react** with named imports only. | 40 icons cost 4.4 KB gzip (measured). ISC licence. `components.json` already names lucide. |
| D4 | Provider marks: build one `ProviderMark` registry with **monochrome glyph or monogram tiles**. Use Simple Icons paths (CC0) for **10 providers**. Use monogram tiles for the **8 others**, Apple and ECB always included. Every glyph uses `fill="currentColor"`, and the files are vendored into the repo. Before the repo goes public, **widen TODO M08** so it covers the panel as well as the landing page. | Apple forbids its logo without a licence. Google requires approval for its brand features. Simple Icons is missing 7 of the providers (§5). |
| D5 | Map tokens from the brand (violet `#6d5efc` scale, slate neutrals) into the shadcn semantic tokens. **Primary is accent-600 `#4c3fe0`, not 500** in light mode, and **300 `#b4abff`** in dark mode. Add `success`, `warning`, `info`, `destructive-subtle` and the `sidebar-*` tokens. All 78 checked pairs pass AA (§4). | White on `#6d5efc` is only 4.51:1 and `#f8fafc` on it is 4.31:1, so 500 has no safety margin for text. The brand signal colours fail as text on white: green 2.28, amber 2.14, red 3.76 (§4.3). |
| D6 | Type: the brand **system stacks**, no web font. Base UI text is 14 px. Radius stays `0.625rem`. Light mode shows elevation with border plus a small shadow. Dark mode shows it with surface steps and no shadows (§7). | U-05; `docs/assets/brand/brand.css:27-29`. |
| D7 | Use the brand mark in the panel: put it in the sidebar header and the wizard card, and make it the panel favicon. Add the favicon to `BRAND_COPIES`. | `panel/index.html` has no favicon. The panel never uses the brand (`docs/product/launch.md:33-34`, `infra/scripts/site_check.py:38-43`). |

## 2. Component inventory

The baseline is `panel/src/components/ui/` = `button.tsx` and `input.tsx` only. Sizes come from two measurements:

- **Primitive** is the library code. It was bundled by esbuild, minified and gzip -9, with React external (`raw/ui-stack/measure-results.txt`). Each figure is the package bundled alone. Shared internals (Popper, DismissableLayer, FocusScope, Portal, Presence) are counted again in every row, so the **rows do not add up**. Use the combined figures in §3.
- **Wrapper** is the shadcn v4 TSX file, transpiled and minified, with every import external (`raw/ui-stack/wrappers-results.txt`).

| Component | MIA use (owner item) | Primitive | Primitive gzip alone | Wrapper gzip | Decision |
|---|---|---|---|---|---|
| button (replace) | everywhere; adds `secondary`, `destructive`, `link`, `icon` variants | Slot | already in bundle | 0.8 | **now** |
| input (replace) | forms | — | 0 | 0.4 | **now** |
| label | every form field | Label | 0.6 | 0.3 | **now** |
| field | label + hint + error grouping (provider dialogs, wizard) | — | 0 | 1.4 | **now** |
| textarea | aliases, notes | — | 0 | 0.4 | **now** |
| native-select | theme, app platform, store connection. A styled native `<select>` replaces Radix Select | — | 0 | 0.7 | **now** |
| checkbox | wizard master-key confirmation (O-02), stream lists | Checkbox | 5.2 | 0.5 | **now** |
| switch | stream on/off, writes master switch, "user-level tables" | Switch | 4.2 | 0.5 | **now** |
| dialog | **provider connect dialog (O-05)**, create project/app (O-03) | Dialog | 13.4 | 1.0 | **now** |
| alert-dialog | revoke token, remove binding, "continue without the key?" (O-02) | AlertDialog | 13.7 | 1.0 | **now** |
| sheet | mobile sidebar; optional side panel for a connection's details | Dialog (shared) | shared | 0.9 | **now** (sidebar needs it) |
| sidebar | **app shell: replaces the link row in the top bar (O-04)** | Slot, Sheet, Tooltip | shared | 3.6 | **now** |
| dropdown-menu | user menu (theme, sign out), row actions ("…") | DropdownMenu | 31.5 | 1.3 | **now** |
| tooltip | icon-only buttons, collapsed sidebar, status dots | Tooltip | 19.5 | 0.5 | **now** |
| popover | project switcher, "what is this?" help next to a field (O-02) | Popover | 24.1 | 0.6 | **now** |
| tabs | project tabs (Apps / Sources / Repos / SKAN), Data | Tabs | 8.9 | 0.9 | **now**. The panel already uses ARIA tab roles (`docs/panel/panel.md:229`) |
| collapsible | "Advanced" parts of a provider form, step help | Collapsible | 4.3 | 0.2 | **now** |
| separator | menus, cards | Separator | 0.7 | 0.3 | **now** |
| card | provider cards, project cards, wizard container | — | 0 | 0.5 | **now** |
| badge | connection status (Connected / Needs attention / Not connected), Account-level / Project-level, scopes | Slot | shared | 0.6 | **now** |
| alert | warnings such as "Save this key", errors, read-only notice for writes | — | 0 | 0.5 | **now** |
| skeleton | loading states of lists | — | 0 | 0.2 | **now** |
| spinner | busy buttons ("Testing…") | — | 0 | 0.2 | **now** |
| breadcrumb | Projects › Simple Kashbok › Sources | Slot | shared | 0.6 | **now** |
| empty | "No source yet" states with a single next action | — | 0 | 0.6 | **now** |
| item | rows: app list, token list, connection list | Slot | shared | 1.0 | **now** |
| kbd | `Esc` and `/` hints on search | — | 0 | 0.4 | **now** |
| table | recent calls, Data tables, actions list | — | 0 | 0.6 | **now** |
| input-group | search field with icon, "Copy" buttons on endpoint and token fields | — | 0 | 1.2 | **now** |
| sonner (toast) | "Connection saved", "Token copied" | sonner | 9.8 | 0.4 | **now**. The wrapper uses `next-themes`; replace that with the panel's `useThemePreference` (`panel/src/theme/theme.ts`) |
| select (Radix) | — | Select | 31.6 (≈6.2 extra on top of the overlays) | 1.4 | **later, only if** a native select cannot do a needed job |
| command (cmdk) | ⌘K "Go to project / Add source" palette | cmdk + Dialog | 17.2 (≈4.0 extra with Dialog shared) | 1.1 | **later (polish)**. Sources search is a plain filter input over the cards (O-05); 18 items do not need cmdk |
| scroll-area | — | ScrollArea | 7.0 | 0.5 | **no**. Native scrolling is enough |

Not taken: the `chart` component and `--chart-*` tokens (U-01: no business charts). Data-table libraries such as TanStack Table: the existing tables are small.

## 3. Budget estimate

The build was run with a temporary `TMPDIR` inside the research folder, Node 24, `corepack pnpm install --frozen-lockfile && pnpm build && pnpm budget`. Log: `raw/ui-stack/budget-baseline.txt`.

- **Current: 149.6 KB of 300 KB JS (gzip -9, budget script). PASS.** It is one chunk, `assets/index-*.js`, 526.5 KB minified. Vite reports 151.42 KB at its own gzip level. CSS is 4.24 KB gzip and is not counted against the budget.
- When the budget was set it was 135.7 KB (`docs/panel/panel.md:231`).

Combined measurements share Radix internals and use tree-shaken named imports from `radix-ui` (`raw/ui-stack/measure2-results.txt`):

| Bundle (React external) | gzip |
|---|---|
| Radix core used by the recommended set: Dialog, AlertDialog, DropdownMenu, Popover, Tooltip, Tabs, Checkbox, Switch, Separator, Label, Collapsible, Slot | 42.2 KB |
| Same + sonner + 40 lucide icons (**recommended libraries**) | **56.2 KB** |
| Same + Radix Select + cmdk | 66.4 KB |
| Minimal set (Dialog, DropdownMenu, Tooltip, Tabs, Checkbox, Switch, Separator, Label, Slot) + 40 icons | 44.4 KB |

| Line | KB gzip | Basis |
|---|---|---|
| Baseline | 149.6 | measured |
| Recommended libraries | +54.7 | measured 56.2, minus the 1.5 KB Slot that is already in the bundle |
| shadcn wrappers (all 33 fetched registry files together; the recommended subset is smaller) | +14.0 | measured upper bound |
| 10 Simple Icons glyph paths | +4.2 | measured (9.4 KB raw) |
| Reserve for new app code (shell, provider registry, dialogs) | +25 | **estimate**; not measured |
| **Total** | **≈ 247.5** | **≈ 52 KB headroom** |
| Optional later: Radix Select + cmdk | +10.2 | measured → ≈ 258 |

Notes:
- The panel builds with Vite/rolldown and these figures come from esbuild. Gzipping one bundle usually compresses a little better than separate pieces, so the rows are a mild upper bound.
- `scripts/bundle-budget.mjs:10-13` counts **all** chunks. Route-level code splitting would make the first load faster but does not help the budget.
- Hand-written UI in `projects/shared.ts` and other files gets deleted as it moves to shared components, which may shrink the app code. That has not been measured.

## 4. Theme tokens

### 4.1 Rules
- All tokens stay `oklch(L C H [/ A%])` in `panel/src/index.css`. The contrast helper accepts only that form (`panel/src/test/contrast.ts:9`). The hex values below are for documentation only.
- **Brand mapping:**
  - Neutrals are the brand slate: ink `#0f172a`, paper `#f8fafc`, mist `#e2e8f0`, muted `#64748b`/`#94a3b8`.
  - Accent: **600 → `primary` (light)**, **300 → `primary` (dark)**, **500 → `ring` (light) and `brand`** (mark fill, non-text only), 100/900/950 → `sidebar-accent` and `primary-foreground`.
  - Two values are new derivatives, not brand-scale steps: `#e6e3ff`-tinted surfaces stay on the scale, and the dark surfaces are slate steps tuned for separation.
- `accent` keeps the shadcn meaning (neutral hover). The violet tint is reserved for the **selected item in navigation** (`sidebar-accent`), so violet means "you are here / primary action".
- **Status colours never carry meaning alone.** Every state shows an icon plus a word, for example "Connected", "Needs attention", "Sync failed" (WCAG 1.4.1).
- The brand signal colours (`--mia-signal-*`) stay for the site only. In the panel they fail as text (§4.3).
- Contrast ratios below are computed from the **rounded oklch** values with the panel's own algorithm, and cross-checked by importing `panel/src/test/contrast.ts` (`raw/ui-stack/contrast-ts-crosscheck.txt`). Script: `raw/ui-stack/scripts/tokens.py`. Full output: `raw/ui-stack/tokens-results.txt`.

### 4.2 Token table

| Token | Light hex | Light oklch | Dark hex | Dark oklch |
|---|---|---|---|---|
| background | #f8fafc | 0.984 0.003 247.9 | #0b1220 | 0.183 0.031 263.4 |
| foreground | #0f172a | 0.208 0.04 265.8 | #f1f5f9 | 0.968 0.007 247.9 |
| card / card-foreground | #ffffff / #0f172a | 1 0 0 / 0.208 0.04 265.8 | #162036 / #f1f5f9 | 0.246 0.045 264.8 / 0.968 0.007 247.9 |
| popover / popover-foreground | #ffffff / #0f172a | 1 0 0 / 0.208 0.04 265.8 | #1b2740 / #f1f5f9 | 0.275 0.05 263.9 / 0.968 0.007 247.9 |
| primary | #4c3fe0 (accent-600) | 0.494 0.232 277.3 | #b4abff (accent-300) | 0.78 0.119 288.2 |
| primary-foreground | #ffffff | 1 0 0 | #1c1650 (accent-950) | 0.25 0.102 280.8 |
| secondary / muted / accent | #f1f5f9 | 0.968 0.007 247.9 | #1e293b | 0.279 0.037 260.0 |
| secondary-fg / accent-fg | #0f172a | 0.208 0.04 265.8 | #f1f5f9 | 0.968 0.007 247.9 |
| muted-foreground | #475569 | 0.446 0.037 257.3 | #a3b1c6 | 0.756 0.034 258.4 |
| border (decorative) | #e2e8f0 | 0.929 0.013 255.5 | #2f3d55 | 0.359 0.046 260.9 |
| input (control boundary) | #7d8aa0 | 0.631 0.036 261.0 | #6b7a93 | 0.576 0.043 260.6 |
| ring | #6d5efc (accent-500) | 0.588 0.226 281.2 | #b4abff | 0.78 0.119 288.2 |
| brand (mark fill, non-text) | #6d5efc | 0.588 0.226 281.2 | #6d5efc | 0.588 0.226 281.2 |
| destructive | #c81e1e | 0.535 0.203 27.6 | #fb8a8a | 0.756 0.137 20.8 |
| destructive-foreground | #ffffff | 1 0 0 | #2a0909 | 0.199 0.055 23.6 |
| destructive-subtle | #fdeceb | 0.956 0.019 21.6 | #2e1517 | 0.233 0.041 15.6 |
| **success** | #15803d | 0.527 0.137 150.1 | #4ade80 | 0.8 0.182 151.7 |
| success-subtle | #eefaf2 | 0.974 0.016 156.9 | #0f2a1d | 0.259 0.042 160.5 |
| **warning** | #a14f05 | 0.52 0.13 52.7 | #fbbf24 | 0.837 0.164 84.4 |
| warning-subtle | #fdf3e1 | 0.967 0.026 82.4 | #2b2110 | 0.255 0.032 79.8 |
| **info** | #1d5fd0 | 0.514 0.187 260.7 | #7cb4ff | 0.762 0.124 256.0 |
| info-subtle | #e8f0fd | 0.953 0.019 260.2 | #10233f | 0.257 0.059 258.0 |
| sidebar | #ffffff | 1 0 0 | #0f1729 | 0.207 0.038 265.1 |
| sidebar-foreground | #334155 | 0.372 0.039 257.3 | #cbd5e1 | 0.869 0.02 252.9 |
| sidebar-accent / -foreground (selected nav) | #e6e3ff / #4c3fe0 | 0.927 0.038 290.6 / 0.494 0.232 277.3 | #241a7a / #e6e3ff | 0.309 0.153 277.2 / 0.927 0.038 290.6 |
| sidebar-primary / -fg, sidebar-border, sidebar-ring | = primary / primary-fg, border, ring | | = primary / primary-fg, border, ring | |
| overlay (dialog backdrop; replaces `bg-black/50`) | ink at 50% alpha | 0.208 0.04 265.8 / 50% | ink at 70% alpha | 0.13 0.03 265 / 70% (**not computed; decorative**) |

Sync-state mapping for badges and status dots:

| State | Token |
|---|---|
| synced, OK | success |
| running, backfilling, scheduled | info |
| stale, token expiring, needs attention | warning |
| failed, expired, revoked | destructive |
| not connected, paused | muted-foreground on muted |

### 4.3 Contrast pairs (computed, WCAG 2.2: text 4.5:1 per 1.4.3, boundaries and focus 3:1 per 1.4.11)

| Pair | Min | Light | Dark |
|---|---|---|---|
| foreground on background / card / muted | 4.5 | 17.04 / 17.84 / 16.27 | 17.08 / 14.81 / 13.36 |
| popover-foreground on popover | 4.5 | 17.84 | 13.58 |
| muted-foreground on background / card / muted / popover / sidebar | 4.5 | 7.22 / 7.56 / 6.90 / 7.56 / 7.56 | 8.61 / 7.46 / 6.73 / 6.84 / 8.21 |
| primary-foreground on primary | 4.5 | 6.79 | 7.97 |
| primary (as link text) on background / card | 4.5 | 6.48 / 6.79 | 9.09 / 7.88 |
| secondary-/accent-foreground on secondary/accent | 4.5 | 16.27 | 13.36 |
| destructive on background / card / destructive-subtle | 4.5 | 5.48 / 5.74 / 5.01 | 8.11 / 7.03 / 7.35 |
| destructive-foreground on destructive | 4.5 | 5.74 | 7.96 |
| success on card / success-subtle | 4.5 | 5.02 / 4.69 | 9.30 / 8.80 |
| warning on card / warning-subtle | 4.5 | 5.78 / 5.25 | 9.73 / 9.47 |
| info on card / info-subtle | 4.5 | 5.84 / 5.09 | 7.60 / 7.36 |
| sidebar-foreground on sidebar | 4.5 | 10.34 | 12.04 |
| sidebar-accent-foreground on sidebar-accent | 4.5 | 5.43 | 11.17 |
| sidebar-primary-foreground on sidebar-primary | 4.5 | 6.79 | 7.97 |
| input on background / card / popover | 3 | 3.33 / 3.49 / 3.49 | 4.30 / 3.73 / 3.42 |
| ring on background / card; sidebar-ring on sidebar | 3 | 4.31 / 4.51; 4.51 | 9.09 / 7.88; 8.67 |
| brand (mark) on card | 3 | 4.51 | 3.60 |
| success / warning / info dots on background | 3 | 4.80 / 5.52 / 5.58 | 10.73 / 11.22 / 8.77 |

All 78 checked pairs pass (`raw/ui-stack/tokens-results.txt`, "failures: 0" in both themes).

Brand values that **must not** become panel text tokens:

| Value | Ratio | Result |
|---|---|---|
| White on `#6d5efc` | 4.51 | passes with no margin |
| `#f8fafc` on `#6d5efc` | 4.31 | fail |
| `#ef4444` on white | 3.76 | fail |
| `#22c55e` on white | 2.28 | fail, below 3:1 even for a dot |
| `#f59e0b` on white | 2.14 | fail |

**Why dark mode looked empty (O-01).** Current dark border on background is 1.25:1 and the muted surface is 1.31:1 (`raw/ui-stack/contrast-current-vs-proposed.txt`). Everything sits on one flat `oklch(0.145 0 0)`. The proposal adds surface steps:

| Surface pair | Contrast |
|---|---|
| background → card | 1.15 |
| background → popover | 1.26 |
| border on background | 1.71 (up from 1.25) |

Light mode separates surfaces with card `#fff` on `#f8fafc` plus a border and `shadow-xs`. These ratios are decorative, with no WCAG minimum. Do not judge the result from the numbers alone; check it on the screenshots in the build round.

**shadcn default focus ring fails.** v4 uses `focus-visible:ring-[3px] ring-ring/50`. At 50% alpha the ring is 2.00:1 on a light card, which is below 3:1. It is 3.07:1 in dark. Use a solid `focus-visible:ring-2 focus-visible:ring-ring` (with offset where it sits on a filled control).

## 5. Provider logos (O-03, O-05, O-08)

### 5.1 What exists
MIA has 18 connectors: the directories under `backend/mia/connectors/`, not counting `base`. Firebase reaches MIA through `bigquery_bridge`. Lookup in the `simple-icons` data, 16.36.0, 3,467 icons (`raw/ui-stack/simple-icons-16.36.0/simple-icons.json`):

| Provider (connector) | Simple Icons slug | SI guidelines link | Brand-owner evidence | Mark in panel |
|---|---|---|---|---|
| RevenueCat (`revenuecat`) | `revenuecat` | none | brand page `revenuecat.com/brand` returned 404; policy **unknown** | glyph |
| App Store Connect (`app_store_connect`) | `appstore` (Apple glyph) | none | Apple: "You may not use the Apple Logo or any other Apple-owned graphic symbol, logo, or icon … except pursuant to an express written trademark license" (`raw/ui-stack/pages/apple-trademark.txt`; https://www.apple.com/legal/intellectual-property/guidelinesfor3rdparties.html) | **monogram "AS"**; the word mark in a referential phrase is allowed by the same page |
| Apple Ads (`apple_ads`) | none (only the generic `apple`) | — | same Apple rule | **monogram "AA"** |
| Google Play (`google_play`) | `googleplay` | partnermarketinghub (404 when fetched) | Google brand features need an approved permission request (`raw/ui-stack/pages/google-brand-permissions.txt`) | glyph, gated by M08 |
| GA4 (`ga4`) | `googleanalytics` | none | same Google terms | glyph, gated by M08 |
| Firebase (via `bigquery_bridge`) | `firebase` | firebase.google.com/brand-guidelines | the page offers a monochrome logomark and only forbids using it "in conjunction with the overall name of your application" (`raw/ui-stack/pages/firebase-brand.txt`) | glyph, gated by M08 |
| BigQuery (`bigquery_bridge`) | `googlebigquery` | about.google/brand-resource-center | Google terms | glyph, gated by M08 |
| AdMob (`admob`) | `googleadmob` | none (source: Wikimedia) | Google terms | glyph, gated by M08 |
| Google Ads (`google_ads`) | `googleads` | none | Google terms | glyph, gated by M08 |
| Meta Ads (`meta_ads`) | `meta` | meta.com brand resources | lists formal partnerships, but also "Marketing or advertising that appears on TV or online" as uses (`raw/ui-stack/pages/meta-brand.txt`); in-product referential use is **unclear** | glyph, gated by M08 |
| TikTok Ads (`tiktok_ads`) | `tiktok` | none | brand page fetched but no readable text (JS-rendered); **unknown** | glyph, gated by M08 |
| GitHub (`github`) | `github` | github.com/logos → brand.github.com | rules on not altering the mark and keeping contrast (`raw/ui-stack/pages/github-logos.txt`) | glyph |
| AppLovin MAX (`applovin_max`) | **not in SI** | — | brand URL redirected to the home page; **unknown** | monogram "AL" |
| AppsFlyer (`appsflyer`) | **not in SI** | — | brand page 404; **unknown** | monogram "AF" |
| Adjust (`adjust`) | **not in SI** | — | press page 403; **unknown** | monogram "AD" |
| Tenjin (`tenjin`) | **not in SI** | — | not checked | monogram "TJ" |
| Adapty (`adapty`) | **not in SI** | — | not checked | monogram "AP" |
| Superwall (`superwall`) | **not in SI** | — | not checked | monogram "SW" |
| ECB FX (`ecb_fx`) | **not in SI** | — | the ECB warns that its "name and logos are increasingly being misused" (`raw/ui-stack/pages/ecb-logo.txt`) | **monogram "€"**, always |

### 5.2 Decision
- **One registry**, for example `panel/src/sources/provider-marks.ts`. It maps a source id to `{ name, kind: "glyph" | "monogram", path?, initials }`. A single field flips a provider from glyph to monogram, so M08's outcome is a data change, not a redesign.
- **Rendering.** A 40×40 tile, `rounded-lg`, `bg-muted`, with the glyph in `text-foreground` through `fill="currentColor"`. Contrast is 16.27 in light and 13.36 in dark. Monograms use the same tile with 2 letters in `font-semibold`.
  - No brand colours, which avoids:
    - the raw-colour test (hex in `.tsx` fails, `panel/src/theme/theme.test.tsx:57-61`);
    - colours that fail AA, for example `#F2545B` RevenueCat or `#0D96F6` App Store in their own colours;
    - implying endorsement.
  - Firebase explicitly offers monochrome, and GitHub asks for high contrast. Both fit this tile.
- **Sourcing.** Copy only the 10 path strings, about 9.4 KB raw and 4.2 KB gzip, into the registry. **Do not add `simple-icons` as a dependency**: the package is 26 MB on disk and only 10 paths are needed. Add `panel/src/sources/PROVIDER-MARKS.md` (or a `NOTICE` section) recording:
  - Simple Icons 16.36.0, CC0-1.0, and the slugs taken;
  - "trademarks belong to their owners; used only to identify the service a connection reads; no endorsement";
  - the review date.
- **Vendor press kits** for the 6 providers missing from SI: **not now**. Each kit has its own terms (unknown), and the monogram tile already makes the cards scannable. Revisit under M08.
- **Licensing for an AGPL repo.**
  - CC0 path data can be combined with AGPL code, and `CC0-1.0` is on the `deps:check` allowlist (`infra/scripts/deps_check.py`, ALLOWED).
  - Trademark rights are separate from copyright, and the Simple Icons disclaimer says so: "Simple Icons cannot be held responsible for any legal activity raised by a brand … users … seek the correct permissions" (`raw/ui-stack/simple-icons-16.36.0/DISCLAIMER.md`). This is not legal advice.
- **Relation to TODO M08.** M08 currently reads "Approve source logo usage guidelines for the landing page" and is tied to P12.08 (`TODO.md:333`). The repo is **PRIVATE** (`gh repo view` → `"visibility":"PRIVATE"`), so glyphs are fine for the internal pilot. **Before P12.10 (repo public), M08 must also cover the panel**, either by widening M08 or adding a sibling M item. Its owner decides glyph or monogram per provider in the registry. Apple and ECB stay monograms no matter what.
- **U-05:** every mark is inlined in the JS bundle. No `<img src="https://…">`, no logo CDN, no favicon service.

## 6. Tests and gates to update

| Gate or file | What breaks or needs change | Change |
|---|---|---|
| `panel/src/theme/theme.test.tsx:36-47` (PAIRS) | Covers only 10 pairs and 10 tokens | Replace with the pairs in §4.3, which include card, popover, secondary/accent, success/warning/info and their subtle variants, destructive-subtle, and sidebar. Keep the `:root,\n:root[data-theme="light"]` selector text exactly as written, because `tokens()` matches it literally (`:31`). |
| same, "defines the same tokens in light and dark" (`:102-108`) | New tokens must exist in both blocks | Define every new token in both blocks. Put fonts, radius steps and shadows in `@theme`, not in the theme blocks, or extend the `radius` exclusion. |
| same, raw-colour test (`:57-61`, `:120-131`) | Unedited v4 files use `bg-black/50` (dialog, sheet overlay) and `text-white` (badge, destructive button) (`raw/ui-stack/shadcn-registry/*.json` scan) | Use `bg-overlay` (new token) and `text-destructive-foreground`. Provider glyphs use `currentColor`, never hex. |
| same, focus-ring test (`:187-195`) | Requires the literal `focus-visible:ring-2`. v4 checkbox, switch, tabs, select, textarea, item and badge use `ring-[3px] ring-ring/50`, which also fails 3:1 (§4.3) | Rewrite each to `focus-visible:ring-2 focus-visible:ring-ring`. Add every interactive ui file to the list, or change the test to glob `components/ui/*.tsx`. |
| `panel/src/test/contrast.ts:9` | Parses only `oklch()` | Keep tokens in oklch, including `--overlay` with `/ A%`, which is supported. |
| `panel/src/test/axe.ts` and every `*.test.tsx` axe run | Radix renders into a portal on `document.body`, which the runs already cover. Radix Dialog needs `DialogTitle` and `DialogDescription` (or `aria-describedby={undefined}`) or axe and Radix warn | Give every dialog a title. Add jsdom polyfills to `src/test/setup.ts` for `ResizeObserver`, `hasPointerCapture`/`releasePointerCapture` and `scrollIntoView`. Radix menus and tooltips use them; this is **known Radix and jsdom friction, not verified here**. |
| `panel/e2e/wizard.spec.ts` | Copy-based selectors: `"MIA setup · Step N of 9"` (`:48`), button names such as "Download the master key" (`:71`), "Continue", "Finish setup", "Open the panel" (`:107`), and `getByLabel(...).check()` on the key checkbox (`:77`) | Update the selectors in the same task as the copy changes (persona finding 15 renames buttons). Playwright's `check()` works on a Radix `role="checkbox"` button labelled through `<Label htmlFor>`. The heading levels the spec asserts (`:47`, `:101`) must survive the shell redesign. |
| `panel/e2e/shell.spec.ts:7` | Expects `h1` "MIA" on `/` | Keep an `h1` per page and update this assertion when the home page heading changes. |
| `theme-select` and the theme test (`:139-167`) | The test drives a `<select>` labelled "Theme" | If the theme moves into the user dropdown menu, rewrite these tests around menu items, or keep the native select inside a settings popover. |
| `lang:check` (`infra/scripts/lang_check.py:10-11,35`) | Panel files may not contain accented letters | Vendor names are ASCII. Keep "€" only as a symbol (it is not a letter). Write no non-English comments in copied shadcn files. |
| `spdx:check` (`infra/scripts/spdx_check.py:20`) | Every new `.ts`, `.tsx` and `.css` file needs `SPDX-License-Identifier` | Add the AGPL header to each copied component. shadcn is MIT, so note in the provider-marks or NOTICE file that `components/ui/*` derives from shadcn/ui (MIT). |
| `deps:check` (`infra/scripts/deps_check.py`) | New npm packages must have AGPL-compatible licences | All of these are on the ALLOWED list. Measured from package.json: `radix-ui` MIT, `@radix-ui/*` MIT, `sonner` MIT, `lucide-react` ISC, `tw-animate-css` MIT (`pnpm view`), `cmdk` MIT if added later. Replace `@radix-ui/react-slot` with `radix-ui` so there is one Slot. |
| eslint `react-refresh/only-export-components` (`panel/eslint.config.js:23`, `allowConstantExport: true`) | v4 files export `badgeVariants`, `buttonVariants`, `useSidebar`, `tabsListVariants` next to components | `buttonVariants` already passes (`button.tsx`). Check `useSidebar` (a hook): move it to its own file or add an override like the one at `:28`. |
| `pnpm budget` | Estimate ≈ 247 KB | Run it in K1 for every UI task. Stop adding packages if the total passes 270 KB. |
| CSS | Overlay animation classes (`animate-in`, `fade-in-0`, `zoom-in-95`) come from `tw-animate-css` in 7 components (alert-dialog, popover, dropdown-menu, dialog, tooltip, sheet, select) | Add `tw-animate-css` (CSS only, so it does not count against the JS budget) and `@import "tw-animate-css";`. Add a global `prefers-reduced-motion` rule. |
| Brand copies (`infra/scripts/site_check.py:38-43`) | The panel favicon would be a new copy of `mia-mark.svg` | Add `panel/public/favicon.svg` to `BRAND_COPIES` and link it in `panel/index.html`. |
| Docs | `docs/panel/panel.md:226-231` lists the 10 tokens and the "forms use native elements" rule | Update the token list, the component rule and the budget figure after the round. |

## 7. Typography, spacing, radius, elevation, motion

**Fonts.** Font family comes from brand tokens (`docs/assets/brand/brand.css:27-29`), downloads nothing and satisfies U-05:
- Sans: `ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif`
- Mono: `ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace`

Map them in `@theme` as `--font-sans` and `--font-mono`. Today Tailwind's default stack applies; the screenshots render Noto Sans, the Linux `system-ui` (persona screenshot `41-dark-home.png`, raw material kept outside the repo).

**Type scale.** Use Tailwind steps and no custom sizes. Use weights 400, 500 and 600 only, and never set text below 12 px.

| Role | Class | Size/line |
|---|---|---|
| Page title (one `h1` per page) | `text-2xl font-semibold tracking-tight` | 24/32 |
| Section title | `text-lg font-semibold` | 18/28 |
| Card / dialog title | `text-base font-semibold` | 16/24 |
| Body, controls, table cells (default) | `text-sm` | 14/20 |
| Help text | `text-sm text-muted-foreground` | 14/20 |
| Caption, badge, meta | `text-xs font-medium` | 12/16 |
| Keys, tokens, endpoints, IDs, SQL | `font-mono text-xs`/`text-sm` | — |
| Counts, timestamps, row counts | add `tabular-nums` | — |

**Spacing** uses the 4 px Tailwind grid:
- Page padding: `p-6` on desktop, `p-4` under 768 px.
- Card padding: `p-5` for list cards, `p-6` for forms and dialogs.
- Stack gaps: 8, 12 and 16 inside a component, 24 between sections, 32 between page regions.

**Widths:**
- Content: `max-w-6xl` (1152 px) for lists and grids.
- Forms and wizard: `max-w-xl` (576–640 px) in a centered card.
- Sidebar: 16 rem expanded, collapsible to icons.
- Provider grid: `grid-cols-[repeat(auto-fill,minmax(220px,1fr))]`.

**Radius.** Keep `--radius: 0.625rem` (`panel/src/index.css:22`) and add the shadcn steps in `@theme`:

| Step | Formula | Value |
|---|---|---|
| sm | `--radius - 4px` | 6 |
| md | `- 2px` | 8, which exists today |
| lg | `= radius` | 10 |
| xl | `+ 4px` | 14 |

Provider and app tiles use `rounded-lg` on 40 px, close to the brand mark's 14/64 corner (`docs/assets/brand/mia-mark.svg`).

**Elevation:**

| Layer | Light | Dark |
|---|---|---|
| Card | `bg-card` + `border` + `shadow-xs` | `bg-card` + `border`, no shadow |
| Popover, dropdown | `bg-popover` + `shadow-md` | `bg-popover` + `border` |
| Dialog | `shadow-lg` + `bg-overlay` | `bg-overlay` |

There are no coloured shadows. Shadows are defined by Tailwind defaults in CSS, which the TS raw-colour test does not scan.

**Motion:**
- Overlays animate in 150–200 ms, ease-out (`tw-animate-css`).
- No motion on data.
- All motion is off under `prefers-reduced-motion`.

## 8. Unknowns and risks
- The 25 KB app-code reserve is an estimate. Confirm it with `pnpm budget` after the shell task.
- Logo policy is **unknown** for RevenueCat, TikTok, AppLovin, AppsFlyer, Adjust, Tenjin, Adapty and Superwall: the pages were not found, were blocked or were not checked. Google's position is "approval required" and Meta's is unclear. This is why glyphs stay gated by M08 before the repo goes public.
- The jsdom polyfill needs for Radix are expected, not verified in this repo.
- The dark-mode `--overlay` value is not contrast-checked (decorative).
- `sonner` injects its CSS at runtime. No panel CSP header was found in `backend/mia` (only `backend/mia/oauth/server.py:76` sets one for OAuth pages). If a CSP with `style-src 'self'` is added later, sonner's styles need a nonce or must be imported statically.

## 9. Raw material
- The panel build and budget log (149.6 KB), per-package standalone sizes, combined bundles, shadcn wrapper sizes and dependencies, token oklch values with every contrast pair (cross-checked with `panel/src/test/contrast.ts`), the dark-mode separation comparison, the measuring scripts, 33 shadcn registry items and vendor brand pages (all fetched or measured 2026-11-05) are raw material kept outside the repo.

