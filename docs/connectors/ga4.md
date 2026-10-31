# C-06 Firebase / GA4 (standard mode)

> Last updated: 2026-10-31 — P5.02 · Source: blueprint §10.8 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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

## source_query_ga4 (P5.02)

Agent-defined reports and funnels ([tool contract](../mcp/tools.md#source_query_ga4-as-built-p502)); code in `backend/mia/connectors/ga4/custom.py`, `connector.py` (`run_agent_report`, `pull_agent_report_to_lake`, `pull_saved_reports_to_lake`) and `backend/mia/mcp/ga4_tool.py`.

- **Requests:** a report is one Data API `v1beta` `runReport`; a funnel is one `runFunnelReport` on `v1alpha` (`FUNNEL_API_VERSION`, R-11), after the Admin API `properties/{id}` for the property's time zone and currency (a funnel answer carries neither). Both ask `returnPropertyQuota`.
- **Definition id:** `agent_` + the first 16 hex characters of the SHA-256 of the canonical definition (title excluded): the same definition is always the same `report_def_id`.
- **Stream `agent_reports`:** raw schema = the report schema plus `report_kind`, `range_start`, `range_end`. A pull's account is `<property>:<report_def_id>` and its window the answered range, so `replace_scope` over (account, range) makes the newest pull of one definition and range the answer (V-02), also when it has no row; another range is another answer. A row with the `date` dimension has that day as `source_date`; a row aggregated over the range (no `date`, every funnel row) has the range's last day. Funnel rows keep `funnelStepName` and the breakdown in `dimensions` and GA4's funnel metrics (`activeUsers`, `funnelStepCompletionRate`, `funnelStepAbandonments`, `funnelStepAbandonmentRate`), all `vendor_computed`.
- **Saved definitions and schedule:** `state.sqlite` → `ga4_saved_reports` per project and property (U-09); `schedule` sets `scheduled`, and the scheduled pull of `agent_reports` (`pull_saved_reports_to_lake`, daily) runs every scheduled definition of the property under the connector's own quota guard. Agent definitions are not in `meta.ga4_report_defs` (a portfolio table; the definitions stay in their project).
- **Quota protection (token budget per tool):** the tool's own share per property, provisional until SP-04 (P5.07): 10,000 GA4 quota tokens per Pacific day and 2,000 per hour (`ToolBudget`, 5 % of a standard property's budgets), summed from `propertyQuota.tokensPerDay.consumed` of every answer in `ga4_tool_usage` (kept across restarts). It also always leaves `TOOL_RESERVE` of the property's remaining budgets: 10,000 daily and 2,000 hourly tokens, 700 hourly tokens per project, 6 potentially thresholded requests (5 %; the scheduled pulls stop at 10 %). A refused request is never sent; the message names the wait (next hour, or midnight Pacific).
- **Not built yet:** the app has no writer loop that runs scheduled jobs; the scheduled entry point exists for it. Each tool run rebuilds and publishes the warehouse in the app process (`refresh_warehouse`).
