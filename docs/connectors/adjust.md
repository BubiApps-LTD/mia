# C-15 Adjust

> Last updated: 2026-10-31 — P6.01 · Source: blueprint §10.17 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Report Service API:** `GET https://automate.adjust.com/reports-service/parquet_report` (brotli Parquet; `report` is the JSON variant).
  - Dimensions: app, partner, network, campaign, country, os…
  - `cohort_maturity` is given explicitly, `attribution_source` first/dynamic.
  - 50 requests/s per source IP, burst 100.
- **Raw data:** There is no Pull API. If the user points Adjust's cloud upload to their own S3/GCS bucket, MIA ingests the hourly CSVs.
- **Restatement:** 14 days. Plan and backfill depth: SP-15.

## Spike outcome (SP-15, SP-17, P6.01)

Sources (read 2026-10-31): https://dev.adjust.com/en/api/rs-api/ , https://dev.adjust.com/en/api/rs-api/parquet , https://dev.adjust.com/en/api/rs-api/reports/ , https://dev.adjust.com/en/api/rs-api/rate-limits , https://help.adjust.com/en/article/skad-raw-data-export , https://help.adjust.com/en/article/facebook-raw-data-reporting . Decision: [ADR-0030](../architecture/adr/0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md).

- **Access (SP-15):** an API token from the user's account settings, sent as `Authorization: Bearer`; resetting it invalidates the old one. Required parameters `dimensions`, `metrics`, `date_period` (logical, absolute `YYYY-MM-DD:YYYY-MM-DD` or relative `-10d:-3d`). Answers: 204 empty, 403 no permission to the requested data, 429 rate limit, 504 query too long. No plan-to-API matrix and no history limit is published; plan access is detected per stream with a test call (403 → stream disabled), and the earliest day that answers is recorded.
- **Parameters MIA sets explicitly:** `cohort_maturity` (`immature` / `mature`), `attribution_source` (`first` / `dynamic`, default `dynamic`), `attribution_types` (`click`, `impression`, `engaged_ad`), `utc_offset`, `currency`.
- **SKAN (SP-17):** the Report Service carries `skad_*` metrics (e.g. `skad_installs`); the full list is read from the Filters Data endpoint at connection, not pinned. With cloud storage upload, the raw activities "SKAdNetwork install", "SKAdNetwork CV update" and "SKAdNetwork event" (one row per decoded conversion value) are available. AAK is not documented.
- **Meta AMM (SP-17):** row-level Meta attribution appears in callbacks and cloud storage uploads only after the advertiser accepts Meta's AMM terms (re-enabled 2025-06-17), only for attributions after that, and never in reports; without it Meta engagements are anonymized (`unattr`, empty campaign fields). MIA marks those columns `mcp_exposure: hide` until M12.
- Open: real history depth and plan answers (P6.10, M17).
