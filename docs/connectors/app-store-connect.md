# C-04 App Store Connect

> Last updated: 2026-10-31 — P4.06 · Source: blueprint §10.6 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Credential:** ES256 JWT, `aud = appstoreconnect-v1`. Most endpoints reject a token with a lifetime longer than 20 minutes; MIA generates a token on every run.
  - Creating the Analytics report request **for the first time requires the Admin role**. After that, the "Sales and Reports" or "Finance" role is enough to download.
  - The panel recommends doing the setup once with an Admin key and then switching to a narrower key (D-13).
- **Rate limit:** 3,500 requests per rolling hour per API key (`X-Rate-Limit` header).
- **Sales & Trends** (`/v1/salesReports`, gzip TSV):
  - Report types: SALES/SUMMARY (daily), SUBSCRIPTION, SUBSCRIPTION_EVENT, SUBSCRIBER (daily, version 1_3).
  - Daily reports are ready the next day at ~08:00 PT. Daily, weekly and monthly reports are kept for 1 year, yearly reports for 10 years.
  - For a new user, history is at most 365 days (daily) + yearly reports.
  - Each file is treated as immutable; its key is (vendor, type, frequency, date, version).
- **Analytics Reports API:**
  - At connection time an `ONGOING` request is created (first data within 24-48 hours) and a `ONE_TIME_SNAPSHOT` is taken.
  - Categories: App Store engagement (impressions, page views, taps; breakdown by source type and country), commerce (Downloads, Purchases, Subscription Event/State), app usage (Sessions, Crashes, Installations/Deletions; opt-in users only).
  - According to Apple, the commerce subscription reports are replacing the old Sales & Trends subscription reports. Both are pulled; a note is added to the catalog.
  - **Restatement rule:** An instance that carries a newer `processingDate` for the same `Date` **replaces** the older rows. Instances are not summed. The stream's rule is `replace_scope` (scope: report × `Date`); the revision order is `processingDate`. A row that is not in the new instance drops out of `core` (V-02).
  - Privacy: rows with fewer than 5 users are dropped, and noise is added (V-05).
  - Backfill depth is unclear; instances are reported to drop off after ~35 days (SP-06).
  - A request being stopped after a long period of non-use (`stoppedDueToInactivity`) is monitored, and the request is recreated if needed.
- **Finance:** Monthly, per region (parameter details are within the scope of SP-06).
- **Reviews:** `/v1/apps/{id}/customerReviews`. Read from the newest backward, up to the last seen ID.

## Implementation (P4.05)

`backend/mia/connectors/app_store_connect/` (`connector.py`, `token.py`, `reports.py`, `fake.py`, `connector.yaml`); account-level connection, card category `store`, egress only `api.appstoreconnect.apple.com`, 2 requests/second and 3,500/hour (`X-Rate-Limit` kept as the quota header). Analytics Reports since P4.06 (below).

- **Credential:** issuer ID, key ID, the pasted `.p8` text (multi-line, masked) and the vendor number. `token.py` signs an ES256 JWT (`kid`, `iss`, `iat`, `exp`, `aud = appstoreconnect-v1`, JWS `r || s` signature) that lives 15 minutes and is signed anew once less than a minute is left. A key that is not a P-256 PEM is an `AuthError` that never echoes the key. `mia dev record app_store_connect` reads `MIA_ASC_ISSUER_ID`, `MIA_ASC_KEY_ID`, `MIA_ASC_PRIVATE_KEY_FILE` and `MIA_ASC_VENDOR_NUMBER`.
- **Card:** `test_connection` lists the apps, reads the SALES file of three Pacific days ago (a 404 there still proves the role and the vendor; a 403 names the "Sales and Reports role"), then the financial report and one review page as optional checks that name the missing Finance or Customer Support role. `discover` offers every app as a `store_app` binding (Apple ID).
- **Report files** (`reports.py`): streams `sales_summary_daily` (SALES/SUMMARY 1_1), `subscription_summary_daily` (SUBSCRIPTION/SUMMARY 1_3), `subscription_event_daily` (SUBSCRIPTION_EVENT/SUMMARY 1_3), `subscriber_detailed_daily` (SUBSCRIBER/DETAILED 1_3) and `finance_monthly` (FINANCIAL, region `ZZ`). One file is one pull: account = vendor number, window = the day (finance: the first day of the `YYYY-MM` label), `replace_scope` by account day, so a re-read of an unchanged file writes nothing and a file Apple published late fills its day on the 3-day re-read. The raw row is one data line: `line_number` (header = 1) and `fields_json`, the line's cells keyed by Apple's headers, so a new Apple column needs no code change. SALES lines are checked on the way in (integer units, exact amounts with at most 9 decimals, ISO currency and country codes, `MM/DD/YYYY` days), a bad line is `BadResponse`. Finance keeps the data lines and drops Apple's `Total_*` block. Bodies are gzip or plain TSV (a recorded fixture keeps plain text; recording a live gzip answer is refused by the recorder until P4.14).
- **Missing file:** HTTP 404 is a day without a file (an `empty` pull); before 12:00 PT of the next day (finance: before the second month after the label) it is `NotPublished` with the wait until then.
- **Reviews:** `customer_reviews`, newest first (`sort=-createdDate`, `include=response`, 200 a page), stopping at the last seen review id; one pull per read, `keyed_upsert` on the review id; a monthly full re-read (`deep_reconcile`) brings replies written later to older reviews.
- **Apps:** `apps`, full snapshot by account; maps an in-app purchase line's Parent Identifier (the app's SKU) to the app's Apple ID.
- **Models:** `core.store_sales` (one row per SALES line of the newest pull of each vendor day; Apple's per-unit proceeds and price as `DECIMAL(38,9)` in their own currencies, units negative for refunds; `store_app_ref` and `project_id` through the `store_app` binding) and `core.store_reviews` (newest observation per review; the reviewer nickname is `pii_class: direct`, hashed for agents). The subscription reports and the financial report stay in `raw`.

## Analytics Reports (P4.06)

`analytics.py` + `connector.py` (`ensure_requests`, `pull_analytics_to_lake`); streams `analytics_engagement_daily` ("App Store Discovery and Engagement Standard", category `APP_STORE_ENGAGEMENT`) and `analytics_downloads_daily` ("App Downloads Standard", category `COMMERCE`), cursor `report_instance`.

- **Request lifecycle (per app):** `ensure_requests` lists the app's requests. With no active `ONGOING` request it creates one; when every `ONGOING` request has `stoppedDueToInactivity`, it creates a new one and reports `recreated`. It creates a `ONE_TIME_SNAPSHOT` once, when the app has none. Creating needs the Admin role: a 403 is `PermissionMissing` naming it. A 409 means Apple already has the request, and the next listing reads it. Every analytics pull runs this first, so the first run after connecting starts the requests.
- **Instances:** every report of every request of the app (snapshot and stopped requests included), `DAILY` granularity only. Each instance is one pull: `source_revision` = `processingDate`, window = the span of its `Date` values, account = vendor number. The pulls run oldest `processingDate` first. The caller keeps the read instance ids (`AnalyticsResult.instance_ids`) and passes them as `seen`, so a read instance is not downloaded again. An instance without lines is an `empty` pull that replaces no day.
- **Segments:** pre-signed gzip TSV downloads. The API token is not sent with them. The MD5 `checksum` is checked, and a mismatch is `BadResponse`. Egress allows `*.apple.com` for them; the live check confirms the exact host (SP-06).
- **Raw row:** one data line: `app_id`, `report_id`, `report_name`, `instance_id`, `granularity`, `processing_date`, `line_number` (segments in id order, from 1), `fields_json` (Apple's headers) and `privacy_note` (V-05: Apple's 5-user threshold and noise). Before a line is stored, its `Date` (`YYYY-MM-DD`), integer `Counts`/`Unique Counts` and app id are checked. `source_tz` is `UTC` until the live check confirms Apple's day boundary (SP-06).
- **Replacement:** `replace_scope` by account x `app_id` x `source_date`, revision `processing_date`. Per app day, the instance with the newest `processingDate` wins in full: its rows replace the day, and lines it no longer has drop out of `core`. Instances are never summed.
- **Models:** `core.store_engagement_daily` holds one row per engagement line with Apple's dimensions, `counts` and `unique_counts` (not additive). `core.store_installs_daily` adds the downloads lines with `download_type` First-time download or Redownload, carrying Apple's dimensions, `line_number`, `processing_date` and `privacy_note`. Updates and restores stay in raw. The demo install day files are declared streams now, so the table builds from Analytics Reports alone.
