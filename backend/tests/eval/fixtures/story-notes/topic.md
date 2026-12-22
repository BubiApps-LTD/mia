# Android paywall preselect bug in 4.12.0

## Facts

- `src/paywall/usePaywallPackages.ts` picks the default plan where `product.identifier` equals `saffron_premium_annual`. On Google Play the RevenueCat product identifier carries the base plan (`saffron_premium_annual:annual-p1y` in core.products), so no plan is preselected on Android.
- `src/paywall/PaywallScreen.tsx` returns from the "Start free trial" handler when no plan is selected and shows nothing. Android users who tap a plan card first can still buy.
- Came in with pull request #212, the paywall commit of 2026-08-11 that preselects the annual plan; shipped in 4.12.0 and 4.12.1. iOS is not affected.
- GA4 events_daily (2026-07-06 to 2026-09-27): on Android 4.12.x `paywall_cta_tap` held level while `purchase_start` fell; repeated taps per user rose. iOS unchanged.
- RevenueCat events: trial-to-paid conversion did not change on either platform; the loss is in trial starts.
- Status (as of 2026-12-22): open, no fixed release on Google Play.

## Sources

- Repository demo-studio/saffron-ladder (commit above, files above).
- core.products, hist.app_builds, core.ga4_report_rows (events_daily), core.revenue_events; queries of 2026-12-22.
- RevenueCat docs on Google Play product identifiers: https://www.revenuecat.com/docs/getting-started/entitlements/android-products
