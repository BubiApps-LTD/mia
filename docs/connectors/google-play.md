# C-05 Google Play

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.7 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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
