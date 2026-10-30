# C-06 Firebase / GA4 (standard mode)

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.8 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Credential:** The service account is added to the property as a user; or OAuth.
- **API:** Data API `v1beta` (runReport, runRealtimeReport); `runFunnelReport` is still **`v1alpha`**.
  - runReport returns at most 250,000 rows per request.
  - Cohort: `cohortSpec`, `firstSessionDate` only.
- **Quota (standard property):** 200,000 tokens per day per property, 40,000 per hour. 14,000 per hour per project × property. 10 concurrent requests. 120 "potentially thresholded" requests per hour. MIA tracks the remaining quota with `returnPropertyQuota` on every response and adjusts the bucket policy accordingly.
- **Default report definitions** (`meta.ga4_report_defs`; kept low-dimensional so that thresholding and "(other)" rows are reduced):
  1. Day × event name × platform × app version → `eventCount`, `activeUsers`
  2. Day × country × platform → `activeUsers`, `newUsers`, `totalRevenue`, `totalAdRevenue`
  3. Day × `firstUserSource`/`firstUserMedium`/`firstUserCampaignName` × platform → `newUsers`, `activeUsers`
  4. Day × `firstUserGoogleAdsCampaignName` × country → `newUsers`
  5. Cohort (`firstSessionDate`, daily, 30 days) × `firstUserCampaignName` → `activeUsers`
- **Optional reports:** The agent can run its own report or funnel definition with the `source_query_ga4` tool ([§11.5](../mcp/tools.md)). The result is written to `core.ga4_report_rows` (with a new `report_def_id`), and the saved definition can optionally be added to the schedule. Quota protection: a token budget per tool.
- **Freshness and restatement:** Daily data arrives in ~12 hours. Processing can take 24-48 hours, and some data arrives 7 days late. Key event attribution changes for up to 12 days. That is why the restatement window is 14 days. Thresholding, sampling and "(other)" flags are stored on every row (V-05).
- **Retention:** Event-level data is retained for 2 or 14 months, and this affects only funnels and explorations. Aggregate runReport can also return older data.
