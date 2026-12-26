# Why did revenue drop? Two recorded investigations

> Last updated: 2026-12-25 — P25.39 (where the demo's known truths are); 2026-12-25 — P25.32 · Source: the recorded sessions REC-1 and REC-2 ([REC-1 transcript](../assets/recordings/REC-1.json), [REC-2 transcript](../assets/recordings/REC-2.json), [manifest](../assets/media.json))

One question, asked in Claude Code and answered from MIA's demo data: revenue, installs, trials, store releases, analytics and the app's code, joined by the agent. This page holds REC-1 and REC-2 in full. REC-1 is the short session the README picture comes from; REC-2 is the longer investigation of the same question. MIA served the rows with their provenance; every figure below was computed by the agent, not by MIA.

## The short session (REC-1)

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="../assets/recordings/REC-1-phone-dark-static.svg">
  <source media="(max-width: 600px)" srcset="../assets/recordings/REC-1-phone-light-static.svg">
  <source media="(prefers-color-scheme: dark)" srcset="../assets/recordings/REC-1-dark-static.svg">
  <img src="../assets/recordings/REC-1-light-static.svg" width="838" alt="Claude Code asks MIA why Saffron Ladder earns less than the other demo apps: tool calls over RevenueCat and store rows and the app's repository, each with its provenance line, then a six-line answer down to Google Play release 4.12.0 and PR #212.">
</picture>

<sub>The final frame of the recorded session. [Watch the session](../assets/recordings/REC-1-light.svg).</sub>

The question, as asked:

> Why is Saffron Ladder earning less than my other apps? Compare July with September 2026. Answer in at most six short lines, down to the release and the pull request behind it.

The answer, as recorded:

> Saffron Ladder's revenue fell 26%, from €3,290 in July to €2,446 in September. Cedar Ritual dropped 2% and Mossy Riddle 20%; nearly all of Saffron's loss is on Android.
>
> Google Play revenue fell 59% (€1,127 → €466) and trial starts fell 69% (141 → 44). iOS slipped only 8% and kept about 60 trials a week.
>
> The Android drop began the week of Aug 17. That matches Play release **4.12.0**: 20% of users got it Aug 18 and everyone by Aug 21. iOS 4.12.0, live Aug 17, saw no drop.
>
> The cause is **PR #212**, "paywall: preselect the annual trial plan" (commit 3c5d1e4). It looks for the product ID `saffron_premium_annual` (`src/paywall/usePaywallPackages.ts:6`). On Play that ID is `saffron_premium_annual:annual-p1y`, so no plan gets selected.
>
> With no plan selected, tapping "Start free trial" does nothing (`src/paywall/PaywallScreen.tsx:22`). Android users have to pick a plan by hand first. 4.12.1 (Sep 10) didn't fix it, and the current code still has the bug.
>
> Caveats: the data stops at the Oct 1 pull. Amounts use ECB rates, with weekends taking Friday's rate. Events in currencies the ECB doesn't publish are left out. The link to #212 is inferred from timing and the code; I haven't reproduced it on a device.

## The setup

- **Client (both sessions):** Claude Code 2.1.354, model `claude-opus-5-5`, connected with the header helper (`docker exec mia agent-header`); no token was copied.
- **Data:** MIA's demo data (three fictional apps), pinned to end on 2026-09-30, so September is the newest full month. A fresh demo ends the day before you load it, so its months and counts differ; to get this window, have your agent load the demo with `end` set to 2026-09-30 (`mia demo --end 2026-09-30`). Nothing in it is real.
- **Human steps:** none in either session.
- **Known truths:** the planted cause behind this question is written down in `/data/exports/demo-known-truths.json` inside the container, by the demo generator, never by MIA. Check an answer against it with `docker exec mia cat /data/exports/demo-known-truths.json` (the throwaway container: `mia-demo` in place of `mia`); after a demo load `setup_status` names the same file (`demo_known_truths`).

## The longer investigation (REC-2)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/recordings/REC-2-dark.svg">
  <img src="../assets/recordings/REC-2-light.svg" width="838" alt="The full Saffron Ladder investigation: revenue, installs, trials, store releases, analytics and the code through MIA, ending on release 4.12.0 breaking the Android trial button.">
</picture>

Every line below is the recorded step, unedited: the question, the agent's notes, each MIA tool call with its arguments and each result as the recording keeps it (its provenance line). Waits are not shown.

```text
you    Why is Saffron Ladder earning less than my other apps? Compare July with September 2026 and walk me through the evidence: revenue, installs, trials, the store release, analytics and the code.
agent  I'll start by pulling the evidence from MIA.
call   setup_status
       provenance: MIA's own setup state in state.sqlite, read by MIA at 2026-12-23T07:21:05Z; the encryption key and the admin password are never shown
call   project_resolve  text: "Saffron Ladder"
       provenance: MIA project model and sync state (state.sqlite), read 2026-12-23T07:21:06Z
agent  Demo mode (data window Oct 2025–Sep 2026). Let me get the overview and catalog.
call   project_overview  project: "prj-saffron-ladder"
       provenance: MIA project model and sync state (state.sqlite), read 2026-12-23T07:21:07Z; warehouse generation 1 published 2026-12-23T07:19:08Z
call   catalog_list  project: "portfolio"
       provenance: catalog of warehouse generation 1 published 2026-12-23T07:19:08Z (meta.datasets, meta.columns, meta.pulls)
agent  Now revenue by project and month across the portfolio.
call   sql_query  project: "portfolio", sql: "SELECT project_id, event_type, amount_semantics, currency, count(*) n, min(source_date) mn, max(source_date) mx FROM core.revenue_events GROUP BY ALL ORDER BY project_id, n DESC"
       provenance: core.revenue_events (pulled 2026-10-01T00:00Z), 11 caveats
call   sync_status  project: "prj-saffron-ladder", source: "revenuecat"
       provenance: MIA project model and sync state (state.sqlite), read 2026-12-23T07:21:12Z; warehouse generation 1 published 2026-12-23T07:19:08Z
agent  RevenueCat coverage is complete (5,185/5,185 customers read). Now monthly revenue, all three apps.
call   sql_query  project: "portfolio", sql: "SELECT project_id, strftime(source_date,'%Y-%m') m, round(sum(price_usd),0) net_usd, round(sum(price_usd) FILTER (WHERE event_type<>'refund'),0) gross_usd, count(*) FILTER (WHERE event_type='trial_start') trials, count(*) FILTER (WHERE event_type='trial_convert') conv, count(*) FILTER (WHERE event_type='initial_purchase') initial, count(*) FILTER (WHERE event_type='renewal') renewals, count(*) FILTER (WHERE event_type='refund') refunds FROM core.revenue_events WHERE source_date >= '2026-05-01' GROUP BY ALL ORDER BY 1,2"
       provenance: core.revenue_events (pulled 2026-10-01T00:00Z), 11 caveats
agent  `price_usd` is empty in the demo feed, so I'll convert purchase-currency prices to EUR using ECB rates (as-of join on the event date).
call   sql_query  project: "portfolio", sql: "WITH fx AS (SELECT source_date, quote, rate FROM core.fx_rates WHERE base='EUR' UNION ALL SELECT DISTINCT source_date, 'EUR', 1.0 FROM core.fx_rates), e AS (SELECT r.*, CASE WHEN r.currency='EUR' THEN r.price ELSE r.price / f.rate END eur FROM core.revenue_events r ASOF LEFT JOIN fx f ON f.quote=r.currency AND r.source_date >= f.source_date WHERE r.source_date BETWEEN '2026-05-01' AND '2026-09-30') SELECT project_id, strftime(source_date,'%Y-%m') m, round(sum(eur),0) net_eur, round(sum(eur) FILTER (WHERE event_type='refund'),0) refunds_eur, count(*) FILTER (WHERE eur IS NULL AND price IS NOT NULL AND price<>0) unconverted FROM e GROUP BY ALL ORDER BY 1,2"
       provenance: core.fx_rates (pulled 2026-10-01T00:00Z), core.revenue_events (pulled 2026-10-01T00:00Z), 14 caveats
agent  Saffron runs at ~€4.2k/month vs €10–12k for the other two, and fell 21% Jul→Sep. Breaking down Saffron by store, plus installs.
call   sql_query  project: "prj-saffron-ladder", sql: "SELECT strftime(source_date,'%Y-%m') m, store, count(*) FILTER (WHERE event_type='trial_start') trials, count(*) FILTER (WHERE event_type='trial_convert') conv, count(*) FILTER (WHERE event_type='initial_purchase') initial, count(*) FILTER (WHERE event_type='renewal') renew, count(*) FILTER (WHERE event_type='cancellation') cancels FROM core.revenue_events WHERE source_date BETWEEN '2026-06-01' AND '2026-09-30' GROUP BY ALL ORDER BY 2,1"
       provenance: core.revenue_events (pulled 2026-10-01T00:00Z), 11 caveats
call   sql_query  project: "portfolio", sql: "SELECT project_id, source, strftime(source_date,'%Y-%m') m, sum(first_time_installs) installs FROM core.store_installs_daily WHERE source_date BETWEEN '2026-06-01' AND '2026-09-30' GROUP BY ALL ORDER BY 1,2,3"
       provenance: core.store_installs_daily (pulled 2026-10-01T00:00Z), 10 caveats
agent  The break is Android-only: Play installs are flat (2,015 → 2,169) but Play trial starts fell 141 → 44. Finding the exact date and the store release.
call   sql_query  project: "prj-saffron-ladder", sql: "SELECT date_trunc('week', source_date)::DATE wk, count(*) FILTER (WHERE event_type='trial_start' AND store='play_store') play_trials, count(*) FILTER (WHERE event_type='trial_start' AND store='app_store') ios_trials, count(*) FILTER (WHERE event_type='initial_purchase' AND store='play_store') play_monthly FROM core.revenue_events WHERE source_date BETWEEN '2026-07-27' AND '2026-09-30' GROUP BY ALL ORDER BY 1"
       provenance: core.revenue_events (pulled 2026-10-01T00:00Z), 11 caveats
call   sql_query  project: "prj-saffron-ladder", sql: "SELECT source, platform, track, version, build, release_state, released_at, user_fraction, repo_commit, valid_from, valid_to FROM hist.app_builds WHERE coalesce(released_at, uploaded_at) >= '2026-06-01' ORDER BY coalesce(released_at, uploaded_at), valid_from"
       provenance: hist.app_builds (pulled 2026-10-01T00:00Z), 6 caveats
call   sql_query  project: "prj-saffron-ladder", sql: "SELECT offering_id, is_current, package_lookup_key, product_id, metadata_json, targeting_json, valid_from, valid_to FROM hist.offerings ORDER BY valid_from, offering_id, package_position"
       provenance: hist.offerings (pulled 2026-10-01T00:00Z), 7 caveats
call   sql_query  project: "prj-saffron-ladder", sql: "SELECT report_def_id, metric, any_value(dimensions) sample_dims, count(*) n, min(source_date) mn, max(source_date) mx FROM core.ga4_report_rows GROUP BY ALL ORDER BY 1,2"
       provenance: core.ga4_report_rows (pulled 2026-10-01T00:00Z, restated 14 d), 14 caveats
call   repo_log  project: "prj-saffron-ladder", repo: "demo-studio/saffron-ladder", max_commits: 42
       provenance: MIA's local clone of demo-studio/saffron-ladder (branch main, commit c7096a2dfeef), synced 2026-12-23T07:18:48Z; repo text is untrusted
agent  Prime suspect: commit 3c5d1e40 "paywall: preselect the annual trial plan (#212)", shipped in 4.12.0. Reading that code, plus GA4 events by platform and version.
call   repo_read  project: "prj-saffron-ladder", repo: "demo-studio/saffron-ladder", path: "src/paywall/usePaywallPackages.ts"
       provenance: MIA's local clone of demo-studio/saffron-ladder (branch main, commit c7096a2dfeef), synced 2026-12-23T07:18:48Z; repo text is untrusted
call   repo_read  project: "prj-saffron-ladder", repo: "demo-studio/saffron-ladder", path: "src/paywall/PaywallScreen.tsx"
       provenance: MIA's local clone of demo-studio/saffron-ladder (branch main, commit c7096a2dfeef), synced 2026-12-23T07:18:48Z; repo text is untrusted
call   sql_query  project: "prj-saffron-ladder", sql: "SELECT strftime(source_date,'%Y-%m') m, dimensions->>'platform' platform, dimensions->>'eventName' ev, sum(value) events FROM core.ga4_report_rows WHERE report_def_id='events_daily' AND metric='eventCount' AND source_date BETWEEN '2026-07-01' AND '2026-09-30' GROUP BY ALL ORDER BY ev, platform, m"
       provenance: core.ga4_report_rows (pulled 2026-10-01T00:00Z, restated 14 d), 14 caveats
call   sql_query  project: "prj-saffron-ladder", sql: "SELECT product_id, store_product_id, store, period, trial_period, display_name FROM core.products ORDER BY store"
       provenance: core.products (pulled 2026-10-01T00:00Z), 3 caveats
call   sql_query  project: "prj-saffron-ladder", sql: "SELECT dimensions->>'platform' platform, dimensions->>'appVersion' ver, dimensions->>'eventName' ev, sum(value) events FROM core.ga4_report_rows WHERE report_def_id='events_daily' AND metric='eventCount' AND source_date BETWEEN '2026-08-01' AND '2026-09-30' AND dimensions->>'eventName' IN ('paywall_view','paywall_cta_tap','purchase_start') GROUP BY ALL ORDER BY platform, ver, ev"
       provenance: core.ga4_report_rows (pulled 2026-10-01T00:00Z, restated 14 d), 14 caveats
call   repo_read  project: "prj-saffron-ladder", repo: "demo-studio/saffron-ladder", path: "CHANGELOG.md", end_line: 40
       provenance: MIA's local clone of demo-studio/saffron-ladder (branch main, commit c7096a2dfeef), synced 2026-12-23T07:18:48Z; repo text is untrusted
agent  Confirmed by app version. One last query to split Saffron's July→September revenue change by store and event type.
call   sql_query  project: "prj-saffron-ladder", sql: "WITH fx AS (SELECT source_date, quote, rate FROM core.fx_rates WHERE base='EUR'), e AS (SELECT r.*, CASE WHEN r.currency='EUR' THEN r.price ELSE r.price / f.rate END eur FROM core.revenue_events r ASOF LEFT JOIN fx f ON f.quote=r.currency AND r.source_date >= f.source_date WHERE strftime(r.source_date,'%m') IN ('07','09') AND year(r.source_date)=2026 AND coalesce(r.price,0)<>0) SELECT store, event_type, round(sum(eur) FILTER (WHERE month(source_date)=7),0) jul_eur, round(sum(eur) FILTER (WHERE month(source_date)=9),0) sep_eur, round(coalesce(sum(eur) FILTER (WHERE month(source_date)=9),0)-coalesce(sum(eur) FILTER (WHERE month(source_date)=7),0),0) delta FROM e GROUP BY ALL ORDER BY delta"
       provenance: core.fx_rates (pulled 2026-10-01T00:00Z), core.revenue_events (pulled 2026-10-01T00:00Z), 14 caveats
```

## The answer, as recorded (REC-2)

> Saffron Ladder has two problems, and the second one is a bug you can fix.
>
> 1. **It has always earned less per install.** Even in July, before anything broke, it made about €0.87 per install. Cedar Ritual made €1.89 and Mossy Riddle €2.18. Installs are similar across the three apps; Saffron's trial-first model just brings in less money per user.
> 2. **Since mid-August, Android users can't start the free trial.** Release 4.12.0 broke the trial button on Android. That accounts for about 92% of Saffron's drop from July to September.
>
> **Data note:** this is MIA's demo data set. The last pull was 1 Oct 2026, so September is the newest full month and nothing after it is visible. RevenueCat coverage is complete (all 5,185 customers read). Amounts are in EUR, converted from each purchase's currency at the ECB rate on the event day.
>
> ## Revenue (RevenueCat, net of refunds)
>
> | | Jul | Aug | Sep | Jul→Sep |
> |---|---|---|---|---|
> | Saffron Ladder | €4,210 | €4,204 | €3,331 | **−21%** |
> | Mossy Riddle | €11,964 | €11,846 | €9,583 | −20% |
> | Cedar Ritual | €10,582 | €10,640 | €10,144 | −4% |
>
> Mossy Riddle also fell in September, but for a different reason: its renewals dropped (757 → 554). That needs its own look. Saffron's drop breaks down like this:
>
> | Saffron, Jul → Sep | Change |
> |---|---|
> | Play Store trial conversions | **−€811** |
> | Everything else combined | −€68 |
>
> ## Installs: no change
> - **Google Play:** 2,015 → 2,169.
> - **App Store:** 2,813 → 2,633.
> - **GA4 Android `first_open`:** 2,155 → 2,320.
>
> People are still installing the app; they stop at the paywall.
>
> ## Trials: only Android collapsed
> - **Play trial starts per month:** 141 (Jul) → 108 (Aug) → 44 (Sep).
> - **Play trial starts per week:** 34 → 36 → 31 → 22 (week of 17 Aug) → about 10 every week after.
> - **iOS trial starts:** steady at 55–64 a week.
> - **Monthly plan on Android:** steady at about 5 a week. That plan has no trial and isn't preselected.
>
> ## Store releases
> - **4.12.0:** went live on iOS on 17 Aug, the week the Android trials broke. 4.12.1 followed on 11 Sep.
> - **Play releases:** MIA has no Google Play release rows, so I can't confirm the Android release date from the store. The GA4 app-version data below fills that gap.
> - **RevenueCat offering:** unchanged all year, so the plans on sale didn't change.
>
> ## Analytics (GA4, Aug–Sep, by app version)
>
> Share of paywall button taps that turned into a purchase attempt (`purchase_start` ÷ `paywall_cta_tap`):
>
> | | 4.11.2 | 4.12.0 | 4.12.1 |
> |---|---|---|---|
> | Android | 81% (164/202) | **12%** (56/479) | **12%** (59/492) |
> | iOS | 86% | 84% | 86% |
>
> On Android, button taps went up from 296 in July to 721 in September, while purchase attempts fell from 245 to 87. The pattern looks like users tapping repeatedly and nothing happening.
>
> ## The code
> The cause is commit `3c5d1e40` "paywall: preselect the annual trial plan (#212)" from 11 Aug, which shipped in 4.12.0.
>
> - **`src/paywall/usePaywallPackages.ts:6`** sets `TRIAL_PRODUCT_ID = 'saffron_premium_annual'`.
> - **`src/paywall/usePaywallPackages.ts:13`** looks for a package whose product ID exactly matches that name.
> - The App Store product is called `saffron_premium_annual`, so it matches on iOS.
> - The Play Store product is called **`saffron_premium_annual:annual-p1y`** (Google Play adds the plan name), so nothing matches on Android. No plan gets selected.
> - **`src/paywall/PaywallScreen.tsx:22`** then hits `if (!selected) return;`. The "Start free trial" button does nothing and shows no error.
> - 4.12.1 only fixed a crash in recipe import, so the bug is still on `main` today.
>
> **Fix:** select the annual package by package type instead of by product ID (`p.packageType === PACKAGE_TYPE.ANNUAL`, or `offering.annual`). Fall back to the first package if none is found. Don't let the button return silently when nothing is selected.
>
> At July's pace, fixing this should recover about €800 a month in Android trial conversions, minus whatever slack the other ~€68 of drift accounts for. That estimate is mine, not a figure from MIA. It won't close the per-install gap with your other two apps; that needs separate work on pricing and how many trials convert.

## Why the two sessions differ

Both sessions ran on the same demo data, yet their figures differ. Each reason below was checked by running the recorded SQL of both transcripts on a demo loaded with `--end 2026-09-30`.

- **Revenue.** REC-1's query divides each price by its currency's row in `core.fx_rates`. Those rates are quoted against the euro, so the table has no row for the euro itself, and every event paid in euros drops out of REC-1's sums. REC-2 adds the euro at rate `1.0`. That is why Saffron Ladder's July reads €3,290 in REC-1 and €4,210 in REC-2.
- **Play releases.** REC-2 selects `hist.app_builds` rows by `coalesce(released_at, uploaded_at)`. The demo's Google Play rows have neither date, so REC-2 saw no Play release and said so. REC-1 selected by `valid_from` and found the Play rollout of 4.12.0: 20% of users on Aug 18, everyone by Aug 21.

## What MIA did and did not do

- **Did:** served raw rows from each source through one SQL sandbox, the app's repository read-only, and a provenance line with every result.
- **Did not:** compute any of the figures above, pick the cause or estimate the recovery. The agent wrote the SQL and the reasoning in both sessions, so you can check them.

More questions with recorded answers: [what can I ask?](../questions.md)
