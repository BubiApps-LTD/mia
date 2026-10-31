# C-05 Google Play

> Last updated: 2026-10-31 — P4.07 · Source: blueprint §10.7 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Credential:** Service account. It is invited as a user in Play Console.
  - "View app information" (Global) for aggregate reports, "View financial data" (Global) for financial reports.
  - Scopes: `devstorage.read_only`, `playdeveloperreporting`, `androidpublisher`.
- **GCS report bucket** (`gs://pubsite_prod_rev_*`, monthly CSV, UTF-16):
  - `stats/installs/` (breakdowns by version, carrier, country, device, language, OS)
  - `stats/ratings/`, `stats/crashes/`
  - `stats/store_performance/` (country and traffic source)
  - `reviews/`, `sales/`, `earnings/` (around the 5th of each month), `financial-stats/subscriptions/`, `subscriptions/cancellations/`
  - **Strategy:** Daily object listing. A file whose GCS `generation` has changed is downloaded again. The current and previous month's files change completely every time; each download is a new version.
  - UTF-16 → UTF-8. The column count is not trusted; mapping is done by header name.
  - History: everything in the bucket.
- **Play Developer Reporting API:** Vitals only (crash, ANR, slow startup…). Daily (America/Los_Angeles) or hourly (UTC). 10 QPS. There is no install or acquisition data; the bucket is the only source.
- **Android Publisher API:**
  - Voided purchases: last 30 days, daily pull with a 30-day overlap.
  - The Reviews API returns only the last 7 days; the bucket is the primary source.

## Implementation (P4.07)

`backend/mia/connectors/google_play/` (`connector.py`, `token.py`, `bucket.py`, `vitals.py`, `fake.py`, `connector.yaml`); account-level connection (account = the bucket's developer number), card category `store`, egress only `oauth2.googleapis.com`, `storage.googleapis.com`, `playdeveloperreporting.googleapis.com` and `androidpublisher.googleapis.com`, 5 requests/second. Versions: Android Publisher `v3` (`API_VERSION`), Reporting `v1beta1`, Cloud Storage JSON `v1` ([deprecations](../deprecations.yaml)).

- **Credential:** the pasted service account JSON key (masked) and the bucket's Cloud Storage URI (`gs://pubsite_prod_rev_<number>/`). `token.py` signs an RS256 assertion (`aud` = the token URL, the three read scopes, one hour) and trades it for an access token, cached and traded anew 5 minutes before it expires; HTTP 400 `invalid_grant` is an `AuthError`. A key that is not a service account RSA key is an `AuthError` that never echoes the key. `mia dev record google_play` reads `MIA_PLAY_SERVICE_ACCOUNT_FILE`, `MIA_PLAY_BUCKET` and `MIA_PLAY_PACKAGE` and records voided purchases.
- **Card:** `test_connection` lists the apps (`apps:search`; 403 names "View app information"), one page of `stats/` in the bucket (required), then `sales/` ("View financial data"), reviews and one vitals day as optional checks. `discover` offers every app as a `store_app` binding (package name).
- **Bucket** (`bucket.py`): streams `stats_installs`, `stats_ratings`, `stats_crashes`, `stats_store_performance`, `bucket_reviews`, `sales_reports`, `earnings_reports`, `subscriptions_financial`, `subscription_cancellations` (cursor `file_listing`). Each family's prefix is listed; a name the family pattern does not match is skipped. An object is downloaded (exactly its listed `generation`) only when the generation differs from the cursor's and its `md5Hash` is new, so a daily rewrite with the same content writes nothing (V-08). One download is one pull: window = the file's month, `source_revision` = `<object>@<generation, 20 digits>`, `replace_scope` by account x object; the newest generation replaces the object's lines in full, even with no line left. Files are UTF-16 (BOM or NUL bytes), UTF-8, or a ZIP with one CSV (sales, earnings). The raw row is one data line: `object_name`, `report_month`, `package_name` and `dimension` (from the file name), `line_number` (header = 1) and `fields_json` keyed by Google's headers; statistics lines need a `YYYY-MM-DD` `Date` and integer counts, review lines a 1-5 star rating. Days are read as UTC until the live check (P4.14).
- **Vitals** (`vitals.py`): stream `vitals_daily`, `crashRateMetricSet`, `anrRateMetricSet` and `slowStartRateMetricSet` (`startType`) as DAILY America/Los_Angeles points, windows of at most 30 days (end exclusive in the query), one raw row per day, dimension combination and metric with Google's decimal string.
- **Voided purchases:** stream `voided_purchases`, `type=1` (subscriptions too), the last 30 days in every daily pull, paged by `token`, `keyed_upsert` on the order id; raw only.
- **Reviews:** stream `reviews` (the API's last 7 days), user comment and developer reply, `keyed_upsert` on the review id.
- **Models:** `core.store_installs_daily` takes the country files (`first_time_installs` = Daily User Installs, `install_events` = Install events; other breakdowns stay in raw), `core.store_reviews` merges the API and the review files (review id from `Review Link`; the newest review update wins; author name from the API, submit time from the file; rating-only lines stay in raw), `core.store_vitals_daily` holds Google's values as `DECIMAL(38,9)`, `vendor_computed`. Ratings, crashes, store performance, sales, earnings, subscriptions and voided purchases stay in `raw`.
