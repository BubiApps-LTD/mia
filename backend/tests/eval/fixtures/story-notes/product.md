# Product

## Features

- Recipe import from links, step-by-step cooking mode, weekly meal plan.

## Releases

- Versions are named the same in app.json, the repository's "release: x.y.z" commits and both stores. MIA does not link builds to commits; the links below are by version name and date.
- 4.12.0: release commit on 2026-08-13. Google Play production at a fifth of users first seen 2026-08-18, at all users first seen 2026-08-21 (hist.app_builds). App Store ready for sale first seen 2026-08-17.
- 4.12.1: recipe import crash fix; Google Play production first seen 2026-09-10.

## Paywall and onboarding

- The paywall follows onboarding. The annual plan carries the 7-day free trial; the monthly plan has none.
- Since 4.12.0 the default plan is chosen by store product id, which fails on Google Play: see [[android-paywall-preselect]].

## Repo pointers

- Paywall: `src/paywall/usePaywallPackages.ts`, `src/paywall/PaywallScreen.tsx`.
- Analytics event names: `src/analytics/events.ts`.
