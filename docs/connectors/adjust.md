# C-15 Adjust

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.17 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Report Service API:** `GET https://automate.adjust.com/reports-service/report`, Parquet output.
  - Dimensions: app, partner, network, campaign, country, os…
  - `cohort_maturity` is given explicitly, `attribution_source` first/dynamic.
  - 50 requests/s per IP.
- **Raw data:** There is no Pull API. If the user points Adjust's cloud upload to their own S3/GCS bucket, MIA ingests the hourly CSVs.
- **Restatement:** 14 days. Plan and backfill depth: SP-15.
