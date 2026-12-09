# C-12 AdMob

> Last updated: 2026-12-07 — P14.08 · Source: blueprint §10.14 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Credential:** OAuth2 only. Service accounts are not supported (officially: SP-13). Scopes `admob.readonly` and `admob.report`. If the OAuth client is in "Testing" mode, the refresh token can expire in 7 days; the guide recommends the "In production" publishing status.
- **Reports:**
  - `networkReport:generate`: dimensions DATE, APP, AD_UNIT, AD_TYPE, COUNTRY, FORMAT, PLATFORM, APP_VERSION_NAME…; metrics ESTIMATED_EARNINGS (micros), IMPRESSIONS, IMPRESSION_RPM, CLICKS, AD_REQUESTS, MATCHED_REQUESTS.
  - `mediationReport:generate`: additional dimensions AD_SOURCE, AD_SOURCE_INSTANCE, MEDIATION_GROUP.
  - 100,000 rows per request, streamed response. Time zone America/Los_Angeles.
- **Restatement:** Estimated earnings are finalized later → 30-day window. Quota and backfill depth: SP-13.
- **Capability limit:** AdMob reports have no user, campaign or install cohort dimension; ad revenue by campaign **does not come from this source** (`meta.capabilities`). In deep mode, Firebase `ad_impression` events (impression-level revenue) or MAX user-level data and MMP ad revenue streams can fill this gap.

## Implementation (P5.04)

- **Code:** `backend/mia/connectors/admob/` (`connector.yaml`, `connector.py`, `reports.py`, `oauth.py`, fake API `fake.py`). API version pin `API_VERSION = "v1"` (T-08, `docs/deprecations.yaml`).
- **Sign-in:** the user's own OAuth client (`auth.type: oauth2_user`, the panel's "Sign in with Google" with PKCE, as Google Ads); scopes `admob.readonly` and `admob.report` only. `invalid_grant` names the "Testing" consent screen first. An optional `publisher_id` picks the account when the user reaches several; otherwise the only reachable account is read.
- **Streams:** `network_daily` (`networkReport:generate`: DATE, APP, AD_UNIT, COUNTRY, FORMAT, PLATFORM) and `mediation_daily` (`mediationReport:generate`: the same plus AD_SOURCE); metrics ESTIMATED_EARNINGS (micros → amount in the reporting currency, V-04), IMPRESSIONS, CLICKS, AD_REQUESTS, MATCHED_REQUESTS. Rates (IMPRESSION_RPM, MATCH_RATE, OBSERVED_ECPM) are not read (U-01). Days are the account's `reportingTimeZone` days. The footer's warning types (e.g. `DATA_DELAYED`) are kept on every row.
- **Windows and truncation:** at most 31 days a request; an answer whose `matchingRowCount` exceeds the returned rows (100,000-row cap) is never written: the window is split in halves until each part fits, and a single day that still does not fit fails the job (V-02).
- **Restatement:** 30 days re-read on every pull; `replace_scope` by account day. Backfill depth 1,095 days; rate limit 1 request/s, 300/hour (conservative; AdMob does not publish a per-user quota).
- **Model:** `core.ad_revenue_daily` (column `report` = `network` / `mediation`; the two overlap and are never added). `project_id` comes from the `ad_unit` bindings (manual over automatic; a conflict has none); discovery offers every ad unit as an `ad_unit` part labelled with its app.
- **App scheduler (P14.08, like the connectors of P11.14 and P11.22):** `pull_stream_to_lake(client, writer, stream, start, end)` dispatches `network_daily` and `mediation_daily` to `pull_report_to_lake` over the job's window (any other stream is `UnknownStream`, which stops the job), so a "Sync now" or scheduled pull reaches "Data available" and the rows reach `core.ad_revenue_daily`. A newly verified connection gets the history backfill of both streams queued once (1,095 days in 31-day chunks, newest first). Like AppLovin MAX, a pull reads the whole account (the replacement scope is the account day, so a part-filtered pull would drop other ad units' rows); the `ad_unit` bindings give each row its project. `lake_accounts` names the configured `publisher_id`; without one the account is known only after a call, so the recorded lake accounts count and the streams are not gap-scanned (the 30-day re-read covers recent days). Before P14.08 the card saved a key but every job stopped with "MIA can't pull AdMob data on a schedule in this version yet" (`backend/tests/unit/test_admob_app_pulls.py`).
- **Capability entry:** `CAPABILITIES` (`campaign_cohort_ad_revenue` = `unavailable`, with the reason and the API reference as evidence) for `meta.capabilities` (built in P5.06, [meta layer](../data/meta-layer.md#metacapabilities-as-built-p506)); the card notice, the connection test and the catalog pitfalls say the same.

## Freshness floors (P11.56)

Each stream's `schedule.min_every` is the shortest interval it is pulled at, however short the connection's "Sync every" is ([ADR-0038](../architecture/adr/0038-per-connection-sync-interval.md), [framework](framework.md#scheduler)). Where it differs from the old `every`:

- `network_daily`, `mediation_daily` 3 hours (were 6 hours): AdMob updates the current day's estimates during the day.
