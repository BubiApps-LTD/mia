# Demo-data story: make the README's hero question true on `mia demo`

> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: owner brief of 2026-12-21, kept outside the repo (O-02, O-07), the CEO ledger (C-03), `diagnosis.md`; code read in this worktree (file:line below); generator probe and memory-write validation runs (raw material in `raw/demo-story/`); web sources linked where used (fetched 2026-12-21).

This is a design, not code. Nothing here is built yet. Every number is a **seeded parameter** that the generator writes as raw rows. MIA computes none of them (U-01). The agent computes the rates from what the tools return. The README must quote the numbers from a recorded run, not from this page.

---

## 0. What the demo has today, and what blocks the hero question

What I checked in the code (it matches the diagnosis):

| Fact | Evidence |
|---|---|
| 3 projects, 2 apps each, fixed names and currencies: Puzzle Pals USD, Habit Harbor EUR, Snap Recipes TRY | `backend/mia/demo/identity.py:211-215` |
| 12 months from 2025-10-01, so the data ends 2026-09-30 | `backend/mia/demo/generator.py:83-84` |
| Revenue is a flat 4 % chance of buying per install, then 35 % churn and 6 % late refunds. No trials, no product mix, no versions | `generator.py:437`, `:446`, `:453` |
| Spend per row is random (8–240 in account currency) and has nothing to do with installs. Today every campaign loses money, so "which campaign to pause" has no real answer | `generator.py:415` |
| The demo writes no GA4 rows, no store builds or releases, no RevenueCat offerings and no repository. Products have `trial_duration` None | `generator.py:361-370`, `:748` |
| The evaluator expects Q-06 (funnel) and Q-07 (paywall and code) to be `unsupported` | `backend/tests/eval/evaluator.py:44-45` |
| Only Puzzle Pals has seeded memory | `backend/mia/demo/memory.py:22`, `:82-91` |
| Size and speed today: `build_world()` writes 233 pulls and 111,991 raw rows in 1.8 s on this machine. Snap Recipes gets about 66 Android and 84 iOS first-time installs a day | probe run on 2026-12-21 (generator in memory, nothing written) |

The tables and tools the story needs all exist already. Most of the work is in the generator, plus three small changes to the product (§4: G-08, G-09, G-10):

- `core.revenue_events` passes the demo's `event_type` straight through, and the enum has `trial_start` and `trial_convert` (`warehouse/sql/core/revenue_events.sql:24-35`; `warehouse/catalog/core/revenue_events.yaml`, `event_type` column).
- `core.ga4_report_rows` with `report_def_id = 'events_daily'` holds **day × eventName × platform × appVersion** with `eventCount`, `activeUsers` and `totalUsers` (`backend/mia/connectors/ga4/reports.py:74-79`). A funnel step split by app version can be read **without** `source_query_ga4`. That matters because on a demo install `source_query_ga4` would call the live GA4 API.
- `hist.app_builds` comes from the `app_store_connect/builds` and `google_play/releases` raw schemas (`backend/mia/connectors/app_store_connect/config.py:74-84`, `backend/mia/connectors/google_play/config.py:70-79`). It keeps Play's `user_fraction` (staged rollout). It sets `repo_commit` NULL unless the source names it, and "MIA never guesses it from versions or dates (V-07)" (`warehouse/catalog/hist/app_builds.yaml:21`).
- `core.products.store_product_id` keeps the store's identifier ("SKU, Play product:base plan") and `trial_period` (`warehouse/catalog/core/products.yaml:24,29`). `hist.offerings` holds the package lookup keys (`$rc_annual` …).
- The repo tools read a clone at `<data>/repos/<owner>/<name>`. That clone needs a `project_repos` binding and a `repo_syncs` record with `head_commit` (`backend/mia/repos/read.py:256-271`). `repo_log` runs offline (`read.py:24-26`). So a **local git repository that the demo writes works with no network**. The one problem: the hourly planner would try to fetch it from GitHub (§4, G-09).

---

## 1. The main story: "Why is Snap Recipes earning less than my other apps?"

### 1.1 The plot in one paragraph

Snap Recipes is one React Native code base for iOS and Android. On 2026-08-11 a developer changed the paywall so it preselects the annual plan, the one with the 7-day free trial. The new code finds that plan by `product.identifier === 'snap_premium_annual'`. On Google Play, RevenueCat product identifiers carry the base plan (`snap_premium_annual:annual-p1y`), so on Android nothing is preselected. The "Start free trial" button then returns early and shows nothing. Release 4.12.0 reached Google Play production at 20 % on 2026-08-18 and at 100 % on 2026-08-21. Since then, Android trial starts per install have dropped by about 70 %. iOS did not change, and neither did trial-to-paid on either platform. The other two apps did not change. So Snap Recipes now earns about a quarter less per install than the other two, and it used to earn about the same.

Why this bug: it is a real, documented pitfall, so mobile developers will recognize it. They should not suspect a made-up toy.
- RevenueCat docs: "Newly set up products in RevenueCat follow the identifier format `<subscription_id>:<base-plan-id>`" ([android-products](https://www.revenuecat.com/docs/getting-started/entitlements/android-products)). The webhook `product_id` uses the same format ([event types and fields](https://www.revenuecat.com/docs/integrations/webhooks/event-types-and-fields)).
- A developer in the RevenueCat community, 2025-03-25: "On the App Store, the identifier is correct. On Google Play, a base plan ID is automatically appended to the identifier." ([thread 6133](https://community.revenuecat.com/sdks-51/issue-with-product-identifiers-in-revenuecat-across-different-platforms-6133)).
- Where the loss shows up is realistic too. RevenueCat's 2026-03-25 analysis found Android trial-to-paid (32.5 %) is about the same as iOS (32.6 %), and that the Android gap is "in the first stage, getting users to start a trial" ([android-paywall-gap](https://www.revenuecat.com/blog/engineering/android-paywall-gap)). So the demo gives Android a lower trial-start rate than iOS even **before** the bug. The agent has to tell that normal platform gap apart from the drop the release caused.

The task brief's example said "trial→paid falls". I changed that on purpose: a button that does nothing removes **trial starts**, and trial→paid stays flat. The data cannot fake both, and the flat trial→paid is itself a clue in the chain.

### 1.2 Exact seeded parameters (Snap Recipes only)

**Products** (RevenueCat scan `products`; `store_identifier` is what `core.products.store_product_id` shows):

| Plan | App Store `store_identifier` | Google Play `store_identifier` | Trial | US | DE | TR | BR | JP |
|---|---|---|---|---|---|---|---|---|
| Annual | `snap_premium_annual` | `snap_premium_annual:annual-p1y` | `P7D` | 29.99 USD | 29.99 EUR | 799.99 TRY | 119.90 BRL | 4,500 JPY |
| Monthly | `snap_premium_monthly` | `snap_premium_monthly:monthly-p1m` | none | 4.99 USD | 4.99 EUR | 129.99 TRY | 19.90 BRL | 700 JPY |

**Offerings** (new `revenuecat/offerings` snapshot, connector schema; `hist.offerings`): one current offering `default` with the packages `$rc_annual` (position 0) and `$rc_monthly` (position 1). It does not change during the year. That is a clue too: the code is wrong and the configuration is not.

**Installs:** unchanged from today's generator (~84 iOS and ~66 Android first-time installs a day; countries US, DE, TR, BR, JP).

**Which version each install gets** (by install day, in the app's reporting zone; new installs always get what the store serves):

| Install day | iOS | Android |
|---|---|---|
| … to 2026-05-10 | older | older |
| 2026-05-11 … | 4.10.0 | 4.10.0 from 2026-05-12 |
| 2026-07-06 … | 4.11.2 | 4.11.2 from 2026-07-07 |
| 2026-08-17 … | 4.12.0 | 2026-08-18…20: 4.12.0 with p = 0.20, else 4.11.2; 2026-08-21 …: 4.12.0 |
| 2026-09-11 … | 4.12.1 | 4.12.1 from 2026-09-10 |

**RevenueCat lifecycle events** (existing `revenuecat/events` demo feed; the schema does not change):

| Parameter | iOS (all versions) | Android ≤ 4.11.2 | Android 4.12.0 / 4.12.1 |
|---|---|---|---|
| P(`trial_start` on the annual plan \| install) | 10.0 % | 7.0 % | **2.0 %** (only users who tap the annual card first) |
| P(direct monthly `initial_purchase` \| install) | 1.2 % | 0.9 % | 0.9 % (choosing a card sets `selected`, so this still works) |
| P(`trial_convert` \| trial_start), at trial_start + 7 days, annual price | 38 % | 36 % | 36 % |
| Trial that does not convert | `cancellation` at +1…6 days, `expiration` at +7 days | same | same |
| Monthly renewal | every 30 days, 30 % churn | same | same |
| Refund | annual 4 % at +3…60 days; monthly 3 % at +30…120 days | same | same |

- `trial_start` has price 0. The first moment is install time plus a uniform 2 minutes to 3 hours. `app_user_id` is missing for 3 % of users, as today.
- Rough expectation from the parameters, Android: about 4.6 trials a day before, about 1.3 a day after. The 41 days from 2026-08-21 to 2026-09-30 give about 54 trials, against about 190 at the old rate. The difference is far larger than the noise.

**GA4 `events_daily`** (new; connector raw schema `REPORT_SCHEMA`, stream `ga4/events_daily`, one property bound to Snap Recipes with `ga4_property`; `source_tz` Europe/Istanbul; one pull per month with a window of at most 31 days, `replace_scope` by property × day):

| Event (user counts are `totalUsers`) | Seeded per-user ratio |
|---|---|
| `first_open` | 0.93 × the store's first-time installs (GA4 misses some: consent, opt-out) |
| `paywall_view` | 0.82 × `first_open`, plus 12 % extra from returning users on older versions (they move to new versions over about 3/7/14 days: 40/70/90 %) |
| `paywall_cta_tap` | 0.20 × `paywall_view` on iOS, 0.15 on Android, every version |
| `purchase_start` | 0.85 × `paywall_cta_tap` on iOS; Android ≤ 4.11.2: 0.82; **Android 4.12.x: 0.30** |
| `eventCount / totalUsers` | 1.15 for every event, except `paywall_cta_tap` on Android 4.12.x: **2.6** (users tap again and again) |
| `activeUsers` | = `totalUsers` for these engaged events |

Check that the two sources agree. Purchases per install on Android before the bug: 0.93 × 0.82 × 0.15 × 0.82 × 0.84 (checkout completion) ≈ 7.9 % = 7.0 % trials + 0.9 % monthly ✓. After: … × 0.30 × 0.84 ≈ 2.9 % = 2.0 + 0.9 ✓. iOS: 0.93 × 0.82 × 0.20 × 0.85 × 0.86 ≈ 11.1 % ≈ 10.0 + 1.2 ✓. GA4 and RevenueCat are drawn from separate random streams with the same seeded rates. They agree in aggregate and are never joined per user (standard mode has no user ID; J-06).

**Store builds and releases** (new snapshots in the connector schemas; one pull per observed change, `pulled_at` 06:00 UTC = the "first seen" time):

| Version | Repo "release:" commit | App Store `builds` (build, uploaded, READY_FOR_SALE first seen) | Google Play `releases`, production (version code, status, user_fraction, first seen) |
|---|---|---|---|
| 4.10.0 | 2026-05-08 | 52, 05-08, 05-11 | 41000, completed, –, 05-12 |
| 4.11.2 | 2026-07-02 | 55, 07-02, 07-06 | 41102, completed, –, 07-07 |
| 4.12.0 | 2026-08-13 | 58, 08-13, 08-17 | 41200, inProgress, 0.2, 08-18 → completed, –, 08-21 |
| 4.12.1 | 2026-09-09 | 59, 09-09, 09-11 | 41201, completed, –, 09-10 |

Two traps are built in. First, Play also lists the `internal` track (each version the day of its release commit), so the agent has to filter `track = 'production'`. Second, `repo_commit` is NULL on both stores. The app is built with Expo/EAS, not Xcode Cloud, so no source names the commit. The agent links a version to a commit only through version names and dates (V-07).

**Countries and currencies**, unchanged: revenue in USD/EUR/TRY/BRL/JPY; spend on Apple Ads (USD, Los Angeles), Google Ads `eu` (EUR, Berlin) and Meta `main` (USD, Los Angeles). The agent converts with `core.fx_rates`.

### 1.3 The demo repository `demo-studio/snap-recipes`

**Shape:** an Expo / React Native TypeScript app, about 25 small files, about 45 commits from 2025-09-02 to 2026-09-24. Author `Demo Studio <dev@demo-studio.invalid>`. The `.invalid` domain can never be routed or receive mail. Files that matter:

```
app.json                          # expo.version, ios.buildNumber, android.versionCode
package.json
CHANGELOG.md
src/paywall/PaywallScreen.tsx     # the silent early return
src/paywall/usePaywallPackages.ts # the bug
src/paywall/PlanCard.tsx
src/paywall/copy.ts
src/analytics/events.ts           # 'paywall_view', 'paywall_cta_tap', 'purchase_start', ...
src/purchases/configure.ts        # Purchases.configure with EXPO_PUBLIC_* keys from env, no key in the repo
src/recipes/importFromLink.ts
.env.example                      # placeholders only; shows the read deny list working on `.env*`
```

**Commits around the story** (subject, author date with +03:00, changed paths):

| Date | Subject | Paths |
|---|---|---|
| 2026-07-02 | `release: 4.11.2` | app.json, package.json, CHANGELOG.md |
| 2026-07-28 | `recipes: faster link import for Instagram posts` | src/recipes/importFromLink.ts |
| **2026-08-11 10:42** | **`paywall: preselect the annual trial plan (#212)`** | **src/paywall/usePaywallPackages.ts, src/paywall/PaywallScreen.tsx** |
| 2026-08-12 | `copy: new paywall headline for the trial` | src/paywall/copy.ts (decoy: harmless copy change) |
| 2026-08-13 | `release: 4.12.0` | app.json, package.json, CHANGELOG.md |
| 2026-09-08 | `fix: crash when importing a recipe from a link` | src/recipes/importFromLink.ts (decoy) |
| 2026-09-09 | `release: 4.12.1` | app.json, package.json, CHANGELOG.md |
| 2026-09-24 | `chore: update dependencies` | package.json |

**The bug: the ~10-line diff of commit #212** (`repo_log` shows only subject and paths; the agent reads the file at HEAD with `repo_read`, and the bug is still there):

```diff
--- a/src/paywall/usePaywallPackages.ts
+++ b/src/paywall/usePaywallPackages.ts
@@
+// The annual plan carries the 7-day free trial; preselect it so "Start free trial" is one tap.
+const TRIAL_PRODUCT_ID = 'snap_premium_annual';
+
 export function usePaywallPackages(offering: PurchasesOffering | null) {
   const [selected, setSelected] = useState<PurchasesPackage | undefined>();
   useEffect(() => {
     if (!offering) return;
-    setSelected(offering.annual ?? offering.availablePackages[0]);
+    setSelected(
+      offering.availablePackages.find((p) => p.product.identifier === TRIAL_PRODUCT_ID),
+    );
   }, [offering]);
```

`PaywallScreen.tsx` (the commit only touches the comment; the guard is older and was harmless while something was always selected):

```tsx
const onStartTrial = async () => {
  track('paywall_cta_tap', { placement });
  if (!selected) return; // plans are still loading
  track('purchase_start', { product: selected.product.identifier });
  await Purchases.purchasePackage(selected);
};
```

**Fix the agent should propose:** select by `p.packageType === PACKAGE_TYPE.ANNUAL` (or `offering.annual`), and replace the silent return with a loading state or an error. MIA never writes to the repository. The agent suggests the patch to the user.

### 1.4 The evidence chain, tool by tool (each step uses tools that exist today)

| # | What the agent asks | Tool | Tables / data | What it sees | Invariant |
|---|---|---|---|---|---|
| 1 | Which project and what is bound to it | `project_resolve`, `project_overview` | state, `core.project_repos` | 2 apps, RevenueCat, both stores, 3 ad networks, GA4, repo `demo-studio/snap-recipes`, memory brief (overview only) | U-09 |
| 2 | Revenue per install by project, platform and month, in USD | `sql_query` (all-projects token, `scope: portfolio`) | `core.revenue_events`, `core.store_installs_daily`, `core.apps`, `core.fx_rates` | The three projects were about the same until July. From 2026-08-18 Snap Android falls about 65 %. Snap iOS and the other apps are flat | U-01: the agent divides |
| 3 | Where in the funnel | `sql_query` | `core.revenue_events` (`trial_start`, `trial_convert` by `store`, week) | Android trial starts per install go from about 7 % to about 2 %. Trial→paid stays about 36 % on Android and 38 % on iOS | — |
| 4 | What changed on that date | `sql_query` | `hist.app_builds` (`track = 'production'`) | Play 4.12.0 at `user_fraction` 0.2 first seen 2026-08-18, completed 2026-08-21; 4.12.1 on 2026-09-10; `repo_commit` NULL | V-07: MIA links nothing |
| 5 | Which step breaks, by version | `sql_query` | `core.ga4_report_rows` (`events_daily`; `dimensions` → platform, appVersion; metric `totalUsers`) | `purchase_start / paywall_cta_tap`: Android 4.11.2 ≈ 0.82, Android 4.12.x ≈ 0.30, iOS 4.12.x ≈ 0.85. Taps per user on Android 4.12.x ≈ 2.6 | values `vendor_computed` |
| 6 | What changed in the paywall code before 2026-08-13 | `repo_log` (`path: src/paywall`) | local clone | `paywall: preselect the annual trial plan (#212)`, 2026-08-11, two files | the agent correlates dates |
| 7 | Read the code | `repo_read` ×2 (or `repo_search` for `if (!selected) return`) | local clone | The identifier comparison and the silent return | S-08: repo text is untrusted |
| 8 | Confirm the identifier form | `sql_query` | `core.products` (`store`, `store_product_id`, `trial_period`), optional `hist.offerings` | Play: `snap_premium_annual:annual-p1y`; App Store: `snap_premium_annual`; packages `$rc_annual`, `$rc_monthly` | — |
| 9 | Remember it | `memory_write` ×3, `memory_log` | project memory | §3 | rules.md |

**The answer the evaluator expects** (one paragraph; the numbers come from the recorded run):

> Snap Recipes earned about as much per install as your other two apps until mid-August. Since then it earns about a quarter less, and all of the drop is on Android. On Android, new free trials per install fell from about 7 % to about 2 % in the week Google Play rolled out 4.12.0 (20 % on Aug 18, 100 % on Aug 21). iOS and trial-to-paid conversion did not change. GA4 shows Android users on 4.12.x still tapping "Start free trial", more often than before (about 2.6 taps each), but only about 30 % of them reach `purchase_start`, against about 82 % on 4.11.2 and on iOS. The commit "paywall: preselect the annual trial plan (#212)" (Aug 11, two days before the 4.12.0 release commit) picks the default plan by `product.identifier === 'snap_premium_annual'`. On Google Play, RevenueCat's identifier is `snap_premium_annual:annual-p1y` (your own `core.products` shows it), so nothing is selected and `onStartTrial` returns silently (`src/paywall/PaywallScreen.tsx`). Fix: select the annual package by `packageType`, and stop returning silently. I matched the release to the commit by version name and date; MIA does not link builds to commits.

**Hero question wording.** "Why is Snap Recipes earning less than my other apps?" is true only with an all-projects token, because a project token cannot see the other apps (U-09). For a project token, the README uses "Why did Snap Recipes' revenue drop since August?" The owner's "below the median" sounds odd with three apps, so I recommend "my other apps". Calibration rule for G-04: before 2026-08-18, the USD 30-day cohort revenue per install of the three projects must be within ±10 % of each other. After 2026-08-21, Snap Recipes must be at least 20 % below the mean of the other two. The evaluator checks both from the known truths.

---

## 2. Secondary stories (README "use cases")

**Phrasing sources.** Reddit returned HTTP 403 to read-only requests, so I verified no Reddit phrasing (recorded as unknown). The wording below follows real developer posts I could read: RevenueCat community threads on refunds ([7685](https://community.revenuecat.com/general-questions-7/high-refund-rate-it-looks-like-customers-cannot-cancel-trials-correctly-7685), 2026-05-22: "We have a great initial conversion rate, but a very high refund rate"), Android-only attribution loss ([7254](https://community.revenuecat.com/third-party-integrations-53/android-conversions-suddenly-stopped-appearing-in-meta-ads-facebook-ios-is-fine-7254), 2025-12-15), and Android trial conversions failing ([7830](https://community.revenuecat.com/general-questions-7/google-play-13-of-13-free-trial-conversions-failing-with-billing-error-since-late-august-flutter-7830)). On the ad side: vendor guides on ROAS by country (Adapty: "A country CPA divided by install-to-paid rate", [cheapest countries for Apple Ads](https://adapty.io/blog/cheapest-and-most-expensive-countries-for-apple-ads/)) and on why Meta reports more installs than other sources ([Segwise](https://segwise.ai/blog/meta-vs-mmp-install-discrepancy.md), [Linkrunner](https://docs.linkrunner.io/ad-networks/meta-ads-discrepancies)). These are inspiration for the questions only; no text is copied.

**One change under all of them, G-03: a spend model v2.** Today spend is random (`generator.py:415`), so every campaign loses money and no ROAS answer means anything. v2 sets spend per campaign-country-day = paid installs × CPI × noise U(0.85, 1.15), using its own random stream. CPI comes from a seeded **target 90-day ROAS** table: CPI = expected 90-day revenue per install (computed by hand from the seeded rates) ÷ target ROAS. MIA computes nothing here. The targets are part of the known truths, and the evaluator checks that the realized values fall within ±15 %.

### S1. tROAS by country and platform (Puzzle Pals)

- **Question:** "What's my ROAS by country and platform for Puzzle Pals over the last 90 days? Where am I losing money?"
- **Tools:** `project_resolve` → `catalog_describe` (`core.ad_perf_campaign_country_daily`, `link.campaign_app`) → `sql_query` ×3 (spend by app × country in USD; revenue of the cohort installed in the window by store × country; first-time installs by country).
- **Generator must emit:** spend model v2 with targets for 2026-07-02…09-30: US iOS 1.0; DE iOS 0.9; JP iOS **0.35** (worst); TR iOS 1.2; BR iOS 1.1; BR Android **1.6** (best); TR Android 1.2; DE Android 0.8; JP Android 0.5. US Android has no spend (see S3). Per-country purchase rates and prices are set so that these targets come out.
- **Expected answer:** "Over Jul 2–Sep 30 Puzzle Pals spent about $X and its cohorts brought about $Y (blended about 1.0). Android in Brazil pays back best (about 1.6), and so does Turkey on both platforms. Japan on iOS loses money (about 0.35): Apple Ads, Google Ads and Meta all spend there and its installs convert poorly. Revenue is all purchase revenue of the cohort installed in that country and platform, not revenue per campaign: Meta and TikTok iOS claims are not user-level (`meta.capabilities`)."

### S2. A campaign to pause, with the approval flow (Puzzle Pals)

- **Question:** "Which Puzzle Pals campaign should I pause?"
- **Tools:** `sql_query` (spend, network install claims and Play first-time installs per campaign-country; revenue from users with `$mediaSource = 'TikTok Ads'` in `core.customer_attributes` / `link.attribution_claims`) → `actions_capabilities` → `live_entity_get` (`tiktok_ads`, `campaign/1675261267476625535`) → `actions_propose` (`set_status`, `status: paused`, rationale and evidence queries) → **the human approves in MIA's Approvals page** → `actions_get` (applied, read back).
- **Generator must emit:** TikTok "Puzzle Pals android sea" (DE, JP, TR) gets target ROAS **0.15** from 2026-08-01. Its install claims are 3× the Play first-time-install rise in those countries. Under 2 % of paying users carry `$mediaSource = TikTok Ads`. Every other Android campaign stays at 0.8 or above.
- **Blocker:** `actions_propose` needs an active connection with "Enable writes" done and a live read of the entity (`backend/mia/actions/proposals.py:12-13,22-23`). The demo has neither. Today the story stops at a refusal. G-10 (owner decision) adds **demo sandbox ad accounts**: in demo mode only, the demo's ad connections run on the connectors' own fake transports. These are in-process, reach no network, and support writes (e.g. TikTok `campaign/status/update/`, `backend/mia/connectors/tiktok_ads/fake.py`). The master switch stays off by default (S-05), and approval stays panel-only (U-02). Until G-10 ships, the README shows this story only up to the proposal, with a "needs a real account" label.
- **Expected answer:** "Pause 'Puzzle Pals android sea' on TikTok. Since Aug 1 it spent about $X for a cohort ROAS of about 0.15. TikTok claims about 3× more installs than Google Play counted as new in DE, JP and TR, and almost no paying users carry a TikTok attribution. I proposed `set_status: paused` (proposal P-…). Approve it on MIA's Approvals page; I will check the read-back."

### S3. Country opportunity (Puzzle Pals Android)

- **Question:** "Which country should I start advertising Puzzle Pals on Android in?"
- **Tools:** `sql_query` (first-time installs by country, with and without spend; revenue per install by country in USD; which campaigns target which countries); optional `actions_propose` `targeting_countries` (add US to Google Ads "Puzzle Pals android us", which targets BR, DE and TR today).
- **Generator must emit:** this is already true by seed, since no Puzzle Pals Android campaign targets the US (probe of 2026-12-21). The generator raises US Android organic revenue per install to the highest of the five countries (×1.4 of the US iOS rate).
- **Expected answer:** "The United States. You spend nothing there on Android, yet it brings about N organic installs a day, and they earn the most per install of your five countries (about $R vs $S in BR). Your US iOS cost per install is a fair upper bound for a start. I can propose adding US to 'Puzzle Pals android us'." *Keywords:* the demo has no Apple Ads keyword streams, so Q-05 stays unsupported (`evaluator.py:52`). A keyword variant needs the `asa_*` streams; that is the stretch task G-13.

### S4. Refund spike (Habit Harbor iOS)

- **Question:** "Why did Habit Harbor's refunds jump in September?"
- **Tools:** `sql_query` (refunds by week, store and product from `core.revenue_events`; days from purchase to refund by `user_key` + `product_id`) → `sql_query` on `hist.offerings` (`valid_from` of the change).
- **Generator must emit:** an annual product for Habit Harbor (39.99 USD / 39.99 EUR / 1,199.99 TRY / 179.90 BRL / 5,800 JPY). From **2026-09-01** the current offering changes from `default` to `annual_first` (`$rc_annual` at position 0, `$rc_monthly` dropped), seen in a new offerings snapshot that day. Annual share of new purchases rises from 10 % to 45 % on iOS. Annual purchases are refunded within 1–10 days at **18 %** (baseline 3 %), mostly US and DE.
- **Expected answer:** "Refunds rose from about N a week to about M from the week of Sep 1, nearly all annual iOS purchases refunded within 10 days. That week your RevenueCat current offering changed to `annual_first`, which puts the annual plan first and drops the monthly plan. Quick refunds on a plan that just became the default usually mean buyers did not expect a yearly charge. Habit Harbor has no repository bound, so I cannot check the paywall copy."

### S5. Spend against revenue on one network: an attribution gap (Habit Harbor, Meta TRY account)

- **Question:** "Meta says Habit Harbor got far more installs last month than my stores show. Who is right, and is Meta worth it?"
- **Tools:** `sql_query` on `core.ad_conversions_daily` (`measurement_product` skan vs aem), `core.ad_perf_campaign_country_daily` (`installs_reported`, spend in TRY → USD), `core.store_installs_daily` (DE, JP, US iOS), `link.attribution_claims` / `core.customer_attributes` (`$mediaSource = 'Facebook Ads'`), `core.revenue_events`.
- **Generator must emit:** for September, the Meta "Habit Harbor ios tr" claims = 2.4 × its paid installs (view-through and modelled). The wider product (`aem`) runs +15 % over `skan`. Only 8 % of new iOS payers in DE/JP/US carry `Facebook Ads`. Spend stays in TRY in the Istanbul time zone, which tests currency and day handling.
- **Expected answer:** "Both are 'right' by their own rules. Meta counts its own claims (self-attributed, view-through and modelled, about 2.4× the installs the App Store counted as new in your Meta countries), and MIA does not de-duplicate claims across networks. On first-party data, about 8 % of new paying users name Facebook Ads, so Meta's cost per paying user is about X USD, the worst of your networks. Cut Meta iOS, or test a click-only attribution setting."

### S6. "What changed last week?" with `as_of` (Habit Harbor)

- **Question:** "What changed in Habit Harbor last week?" (the last full week of the demo: 2026-09-21…27).
- **Tools:** `sync_status` (what landed), `sql_query` with `as_of: "2026-09-21T00:00:00"` against the same query now (`core.ad_perf_campaign_country_daily`), `hist.ad_perf_campaign_country_daily_versions`, `hist.app_builds`, `hist.offerings`, weekly `core.revenue_events`.
- **Generator must emit (G-07):** **weekly pulls in the final month** for every ad account, both stores and RevenueCat (2026-09-08, 15, 22, 29, then 10-01), each a month-to-date window. The Meta TRY account's 2026-09-29 pull restates 09-14…20: spend +5.0 %, claims −12 %. Habit Harbor iOS 3.8.0 is first seen READY_FOR_SALE on 2026-09-24. TikTok "Habit Harbor android sea" daily spend doubles from 2026-09-22. Today's demo has monthly pulls only, so `as_of` inside a month changes nothing; this is why the weekly pulls are needed.
- **Expected answer:** "Four things changed. (1) Meta restated Sep 14–20: spend up about 5 %, install claims down about 12 % (compare `as_of` Sep 21 with now). (2) iOS 3.8.0 went live (first seen Sep 24). (3) TikTok Android spend doubled from Sep 22 while installs rose about 10 %. (4) Refunds stayed high after the Sep 1 offering change (see S4)."

**Not in the demo:** ad revenue (Q-01 stays partial), ad sets and creatives (Q-03), store page views (`core.store_engagement_daily`). The README must not use these on demo data.

---

## 3. The memory beat (two conversations)

The note text below went through the real `MemoryService` on a scratch state: every kind, budget, link and screening check passed (`raw/demo-story/memcheck.py`, notes in `raw/demo-story/memory-notes-draft/`). Budgets: summary 20–100 B, overview ≤ 2,000 B, note ≤ 4,000 B, runlog entry ≤ 300 B (`backend/mia/memory/budget.py:65-89`). The notes hold no figures, so they work however owner decision M41 (figures in memory) goes. The rules say "Current figures come from `sql_query`, not from a note" (`backend/mia/memory/rules.md:4-5`), and a figure needs its date and source (`rules.md:35`).

**Seed before conversation 1 (G-11).** `mia demo` also gives Snap Recipes an `overview` hub as a system write (487 B): what the app is for, the audience (TR, US, DE, then BR; JP small), the plans, and "one React Native code base (repository demo-studio/snap-recipes)". The brief is therefore not empty, but it holds no finding. Today only Puzzle Pals is seeded (`memory.py:22`).

**What the agent writes at the end of conversation 1** (hero story plus the owner's decision "hold Android spend until it's fixed"):

| Call | Slug / kind | Summary (bytes) | Body (bytes) |
|---|---|---|---|
| `memory_write` | `android-paywall-preselect` / topic | "Why Android trial starts fell after 4.12.0: no plan is preselected on Google Play" (81) | 1,324: Facts (file, comparison, `:annual-p1y` form, silent return, commit #212 2026-08-11, shipped in 4.12.0/4.12.1, GA4 CTA level / purchase_start down, trial→paid unchanged, status open as of the conversation day) + Sources (repo, `core.products`, `hist.app_builds`, `core.ga4_report_rows`, `core.revenue_events`, the RevenueCat docs URL) |
| `memory_write` | `product` / product | "Features, releases by version and date, the paywall setup and where its code lives" (82) | 980: Releases (4.12.0 dates "first seen" per store, 4.12.1, "MIA does not link builds to commits; links by version name and date"), Paywall and onboarding (links `[[android-paywall-preselect]]`), Repo pointers |
| `memory_write` | `decisions` / decisions | "Owner decisions on Snap Recipes with their dates and reasons" (60) | 341: `## 2026-12-22: hold Android paid spend until the paywall fix is live`: pause Meta "Snap Recipes android main" and Google Ads "Snap Recipes android eu"; keep iOS; why: `[[android-paywall-preselect]]` |
| `memory_log` | runlog | — | 159 + refs: "found why Android trial starts fell after 4.12.0: paywall preselect bug (no plan selected on Google Play); owner holds Android paid spend until the fix is live", refs `android-paywall-preselect`, `decisions`, `product` (the tool adds the `[[links]]`; do not write them in the text, or they appear twice) |

The full note texts are in `raw/demo-story/memory-notes-draft/{overview,product,topic,decisions}.md`. The dates are the conversation day (2026-12-22 in the dry run). The notes avoid every screening pattern: no tool name followed by `(`, no "you must call", no e-mail outside `.invalid` (`backend/mia/memory/screen.py`).

**How conversation 2 opens.** `project_overview` returns the brief (1,690 B rendered, under the 8.5 KB cap; `raw/demo-story/conversation-2-brief.txt`): the overview, one index line per note (marked "unconfirmed" until the owner confirms) and the runlog line. User: *"What should I change in Snap Recipes' ads this week?"* The agent opens differently because of the memory: "On Dec 22 you decided to hold Android spend until the paywall fix is live. Checking whether a fix shipped…" → `sql_query` `hist.app_builds` (Play still 4.12.1) → `repo_read` (the early return is still at HEAD) → "No fix yet, and both Android campaigns are still active and spent about $X last week" → `actions_propose` `set_status: paused` for both (S2 flow, needs G-10) → "iOS: no change; Apple Ads BR is your best iOS cell". In conversation 1 the same question would have started from zero. That contrast is the README "second brain" visual: the brief on the left, the first agent turn on the right.

---

## 4. Generator changes (tasks with acceptance tests)

Rules for all of them: everything stays a pure function of `(seed, start, months)`. Every new feature gets its own random stream (`random.Random(f"mia-demo-<feature>:{seed}")`), the way the FX and RevenueCat scans do (`generator.py:693`, `:724`), so adding one does not shift the others. Every new pull uses the **connector's own raw schema and stream**, so no new `demo/` stream is needed. The known truths go to **version 4** with a `stories` section of seeded parameters (rates, dates, versions, product IDs, the commit subject, path and line text). The evaluator reads that section. MIA never computes it (U-01).

| ID | Task | Acceptance test (red first) |
|---|---|---|
| G-01 | **Snap Recipes trial model** (§1.2): products with `P7D`, Play `:base-plan` identifiers, the lifecycle events, version per install day. Replaces the flat model for Snap Recipes only | `test_demo_story_snap.py`: from the **truths** (not from MIA), Android trial starts per install 2026-07-06…08-16 vs 08-21…09-27 drop ≥ 60 % relative; iOS changes ≤ 10 %; trial→paid within ±4 pp on each platform |
| G-02 | **GA4 events_daily** for Snap Recipes (§1.2), GA4 demo connection + `ga4_property` binding + `record_lake_account` | the published generation has `core.ga4_report_rows` rows with `project_id = 'prj-snap-recipes'` for 365 days; per-version ratios as in §1.2 within ±0.05 |
| G-03 | **Spend model v2** (target-ROAS table, CPI per network × platform × country) for every project | evaluator computes cohort ROAS per cell from the truths; every cell in §2 S1/S2 within ±15 % of its target |
| G-04 | **Portfolio calibration** of Puzzle Pals and Habit Harbor purchase rates and prices | pre-08-18 30-day USD revenue per install of the three projects within ±10 %; post-08-21 Snap ≥ 20 % below the others' mean |
| G-05 | **Store builds and releases** snapshots for all six apps (Snap Recipes per §1.2; others get 4 versions a year, Habit Harbor iOS 3.8.0 on 09-24) | `hist.app_builds`: Play `user_fraction` 0.2 row `valid_from` 2026-08-18 06:00Z; `repo_commit` NULL everywhere; an unchanged snapshot writes no file (V-08) |
| G-06 | **RevenueCat offerings** snapshots (Snap Recipes `default`; Habit Harbor `default` → `annual_first` on 09-01) + Habit Harbor annual product and S4 refunds + S5 claims | `hist.offerings` has 2 versions for Habit Harbor; refund rate of annual iOS within 10 days ≥ 15 % in September vs ≤ 4 % before (truths) |
| G-07 | **Weekly pulls in the final month** + S6 restatement, version and spend change | `sql_query` with `as_of` 2026-09-21 and without it differ on Meta TRY Sep 14–20 by +5.0 % spend; nothing before September changes |
| G-08 | **Demo repository**: fixture under `backend/mia/demo/repo/snap-recipes/` (plain files + `history.yaml` listing each commit's date, subject and file snapshots). Written into `<data>/repos/demo-studio/snap-recipes` by a stdlib loose-object writer (zlib + sha1, ~80 lines, no `git` subprocess, no hooks), plus the binding, a `repo_syncs` record and a "Demo Studio · GitHub" connection | two runs give **identical commit hashes**; `repo_log path=src/paywall` lists #212 dated 2026-08-11; `repo_read` returns the `TRIAL_PRODUCT_ID` line; `repo_read .env.example` works and a planted `.env` is refused (deny list); SPDX headers on the fixture `.ts/.tsx` files (`infra/scripts/spdx_check.py:20` covers them) |
| G-09 | **Planner skips the demo repository**. `RepoSync.plan` queues an hourly fetch for every bound repo (`backend/mia/repos/sync.py:225-238`); with no token it fails with `GitAuthError` every hour and `sync_status` turns red | `sync_status` on a fresh demo shows the repo as `demo (local, no sync)` and no failed job after a planner run; `sync_request` on it answers with a clear "demo repository" note |
| G-10 | **Demo sandbox ad accounts** (owner decision; critical path `backend/mia/actions/**`, read `.claude/rules/writes.md`): the demo's ad connections run on the in-process fakes seeded from the demo campaigns; writes enabled; master switch off by default | `writes:guard` and `writes:recovery` pass. Scenario: propose a pause → refused while the switch is off → human turns it on and approves in the panel → fake applied → `actions_get` shows read-back `applied`; `egress:test` shows zero outbound calls |
| G-11 | **Snap Recipes overview seed** (`memory.py`) | `project_overview(prj-snap-recipes).memory.brief` holds the overview; a second `mia demo` writes nothing |
| G-12 | **Story eval harness** `backend/tests/eval/stories.py`: a scripted MCP client (same pattern as `tests/eval/agent.py`; never imports `mia`) for S0 and S1–S6 on a published demo generation over a real socket. Assertions use **only tool outputs**, compared with the truths' `stories` section | S0 checks: (a) revenue per install drop, (b) trial-start drop and flat trial→paid, (c) Play 4.12.0 rows and dates, (d) GA4 `purchase_start/paywall_cta_tap` by version, (e) `repo_log` subject, date and paths, (f) `repo_read` line, (g) `core.products` Play identifier. One assertion per README claim (claim ID ↔ test ID table in the test file). Update `EXPECTED_STATUS`: Q-06 `partial` for Snap Recipes (GA4 aggregate, no `core.firebase_events`), Q-07 `partial` for Snap Recipes (repo + builds + offerings; no `hist.product_prices`/`hist.paywall_config`); `DEMO_FILLED` += `core.ga4_report_rows`, `hist.app_builds`, `core.project_repos`, `hist.offerings` |
| G-13 | *(stretch)* Apple Ads keyword streams for a keyword-opportunity story | Q-05 `partial` on demo |
| G-14 | Docs: `docs/connectors/testing.md` (demo world), `docs/mcp/tools.md` (demo notes), known-truths format v4, R-MCP: `setup_status` after a demo load returns the same starter questions as the panel's "demo ready" screen | `docs:check`, `mcp:parity` |

**Budgets** (K1 tests): `build_world()` ≤ 5 s and ≤ 450 pulls / ≤ 250,000 raw rows (today 1.8 s, 233, 111,991; the 5 s wall-clock bound runs in K2's `pytest perf` step, P24.77); `mia demo` + `mia rebuild-warehouse` ≤ 60 s on the dev box; the demo repo writer ≤ 1 s and ≤ 300 KB on disk; the story eval ≤ 60 s (in K2 `verify:batch`, not K1). A determinism test hashes every pull's rows and the repo's HEAD across two runs.

**Side effects to accept:** the new spend model and calibration change **every** demo figure, so the truths go to v4. Tests that compare against the truths are fine. Any test that pins a literal demo number must be re-derived from the truths, never from output. The seeded Puzzle Pals note `campaign-naming` describes names like `meta-us-installs-2025-10` (`memory.py:37-39`), but the demo campaigns are named "Puzzle Pals android main" (`identity.py:322`). Rename the campaigns to the convention in G-03, or the memory story contradicts the data on camera.

**What `mia demo` should print** (`backend/mia/cli.py:150-154` today prints four lines):

```
MIA demo: synthetic data for 3 apps (iOS + Android), 2025-10-01 to 2026-09-30, seed 20260101
  Puzzle Pals    USD  Apple Ads, Google Ads, Meta, TikTok, RevenueCat, App Store, Google Play
  Habit Harbor   EUR  Apple Ads, Google Ads, Meta (TRY), TikTok, RevenueCat, App Store, Google Play
  Snap Recipes   TRY  Apple Ads, Google Ads (EUR), Meta, RevenueCat, App Store, Google Play, GA4,
                      repository demo-studio/snap-recipes (local copy)
pulls written: <n>, already in the lake: 0
project memory: Puzzle Pals 3 notes, Snap Recipes 1 note
known truths (seeded, never computed by MIA): /data/exports/demo-known-truths.json

next: mia rebuild-warehouse, then ask your agent:
  Why is Snap Recipes earning less than my other apps?
  What's my ROAS by country and platform for Puzzle Pals?
  Which Puzzle Pals campaign should I pause?
  Why did Habit Harbor's refunds jump in September?
  What changed in Habit Harbor last week?
```

---

## 5. Recorded-session plan (`infra/scripts/session_recording.py`)

Today the recorder has one fixed transcript and SVG (`site/recordings/demo-session.json`, `site/public/recordings/demo-session.svg`; `session_recording.py:30-31`) and a 48 KB cap (`:35`). It needs: R-01, a `--name` so it can keep several transcripts and SVGs, with `--check` covering every one; R-02, a capture script that runs the same steps every time (a fresh data folder → `mia demo` → `mia rebuild-warehouse` → the server through `t3-resource` → a token → `claude -p "<prompt>" --output-format stream-json --verbose` with a fixed model and MCP config → `capture`). The raw streams go to a gitignored folder; only the transcripts are committed. Nothing is recorded in this research round.

| Rec | Story | Token | Prompt (exact) | Used for | Length goal |
|---|---|---|---|---|---|
| REC-1 | S0 hero, short cut | all projects | "Why is Snap Recipes earning less than my other apps?" | README hero (the O-07 banner's text must match this run's answer), site landing | ≤ 48 KB SVG, ~9 tool lines, 6 answer lines |
| REC-2 | S0 full | all projects | same | `docs/use-cases/why-revenue-dropped.md`, site | full run; the SVG may be over the cap, so the cap is set per recording |
| REC-3 | Memory beat, conversation 2 | project (Snap Recipes) | "What should I change in Snap Recipes' ads this week?" (after REC-2 wrote the notes) | README "second brain" section, paired with a panel screenshot of the memory page | ≤ 48 KB |
| REC-4 | S2 pause + approval | project (Puzzle Pals) | "Which Puzzle Pals campaign should I pause?" | README "changes only with your approval" + panel Approvals screenshot from `panel/e2e/capture.spec.ts` | needs G-10; until then record up to the proposal |
| REC-5 | S6 as_of | project (Habit Harbor) | "What changed in Habit Harbor last week?" | README "history" section: a capability most dashboards do not offer | ≤ 48 KB |
| REC-6 | S1 table | project (Puzzle Pals) | "What's my ROAS by country and platform for Puzzle Pals over the last 90 days?" | README use-case list (one static frame) | static PNG from the SVG's last frame |

S3, S4 and S5 go into the README as text with one answer excerpt each. A recording of each would make the README too long.

---

## 6. Decisions and open questions for the owner

1. **Rename "Snap Recipes" before anything is recorded.** Real apps named "SnapRecipes" exist on Google Play (`app.snaprecipe`, with in-app purchases) and on the App Store (id585560487), found in a web search on 2026-12-21. A viral README that shows "a bug in Snap Recipes" could read as being about them. Close names also exist for "Habit Harbour" (App Store id6474546527) and "Puzzle Pal" (id1539420311). Proposal: coined names cleared in a store name search, a manual item like M09. Default if no answer: keep the names until P12 and add "fictional demo app" under every visual. The product IDs above follow the name (`snap_premium_*`), so renaming changes them too.
2. **G-10 demo sandbox writes** touch the write engine (a critical path). Default: build it, because the approval flow is one of the four promises. Until then, the README shows only the proposal.
3. **Demo repository wording.** "MIA never writes to a repository" (`backend/mia/repos/sync.py:20`, `read.py:29`, `git.py:22`) should become "never writes to a repository it syncs from GitHub"; the demo creates its own local copy. Small ADR.
4. **M41 (figures in memory):** the notes above hold no figures, so nothing blocks. If M41 allows dated figures, add one line to the topic note ("Android trial starts per install, 2026-07-06…08-16 vs 08-21…09-27, from `core.revenue_events`, query of <day>").
5. **Fixed vs rolling demo dates:** I recommend fixed (2025-10-01…2026-09-30) so the numbers and truths stay reproducible. Unknown: whether provenance and freshness warnings call the demo "stale" in December 2026. Check this during REC-1 before choosing.
6. **Unknown:** whether `hist.ad_entity_changes` builds from the demo's `campaigns` snapshots. The demo schema has only `campaign_id`, `campaign_name`, `status` and `promoted_app_ref` (`generator.py:149-156`), while the model reads budget columns (`warehouse/sql/hist/ad_entity_changes.sql:164-177`). That is why S6 does not depend on it.
