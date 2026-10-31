# C-06 Firebase / GA4 (standard mode)

> Last updated: 2026-10-31 — P5.01 · Source: blueprint §10.8 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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

## Implementation (P5.01)

`backend/mia/connectors/ga4/` (`connector.py`, `reports.py`, `fake.py`, `connector.yaml`); account-level connection (a pull's account = the GA4 property id), card category `analytics`, egress only `oauth2.googleapis.com`, `analyticsdata.googleapis.com` and `analyticsadmin.googleapis.com`, 2 requests/second. Versions: Data API `v1beta` (`API_VERSION`), Admin API `v1beta` ([deprecations](../deprecations.yaml)).

- **Credential:** the pasted service account JSON key (masked), added to each property as a Viewer. The Google service-account token of `google_play/token.py` signs the assertion with the `analytics.readonly` scope only. The OAuth alternative is not built yet. `mia dev record ga4` reads `MIA_GA4_SERVICE_ACCOUNT_FILE` and `MIA_GA4_PROPERTY` and records the events report.
- **Card:** `test_connection` lists the properties (Admin API `accountSummaries`; none visible is a missing "Viewer role") and runs one small report on the first one, reporting the daily tokens left. `discover` offers every property as a `ga4_property` binding (numeric id).
- **Reports** (`reports.py`): one stream per default definition, `events_daily`, `geo_daily`, `acquisition_daily`, `google_ads_daily` (country as `countryId`, the ISO code) and `cohort_daily` (one daily `firstSessionDate` cohort per window day, offsets 0..30, metric `cohortActiveUsers`, the Data API's active users of a cohort). Windows of at most 31 days (cohorts 7), paged by `offset`/`limit` up to `rowCount`, ordered by every dimension; one pull per window, written after its last page, `replace_scope` by property × day (an empty pull replaces its days). Restatement 14 days, cohorts 44 (30 cohort days + 14).
- **Raw rows:** one per report row and metric: `source_date` (the `date` dimension, or the cohort's day) in the property's time zone (`metadata.timeZone`), `cohort_nth_day`, `dimensions_json` (the other dimensions, canonical JSON), `metric`, `metric_type`, GA4's decimal string `value`, `currency` (`metadata.currencyCode`, currency metrics only) and the V-05 flags of the answer on every row: `thresholded` (`subjectToThresholding`), `sampled` with `samples_read_count`/`sampling_space_size` (`samplingMetadatas`), `other_row_loss` (`dataLossFromOtherRow`) and `other_row` (a dimension value `(other)`).
- **Quota protection:** every request sets `returnPropertyQuota`; the connector's `QuotaGuard` keeps the remaining budgets per property and refuses the next request with `RateLimited` (the scheduler's `RetryLater`, no attempt used) once one is at its reserve: 10 % of the daily (20,000) and hourly (4,000) tokens, of the hourly tokens per project (1,400) and of the potentially thresholded requests (12), or no concurrent request left. The wait runs to the next full hour, or to midnight Pacific time for the daily budget.
- **Models:** `core.ga4_report_rows` (one row per report row and metric, `value` DECIMAL(38,9), every value `vendor_computed`; project from the `ga4_property` binding) and `meta.ga4_report_defs` (the five definitions, written on every build).
