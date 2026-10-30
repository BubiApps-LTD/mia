# C-07 Firebase / BigQuery bridge (deep mode)

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.9 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Prerequisite:** BigQuery export is enabled in the user's Firebase project. Daily export is recommended; streaming export is paid and lacks attribution fields.
- **Read path:** With the BigQuery **Storage Read API** (Arrow), `events_YYYYMMDD` is written directly to Parquet. Reads of up to 300 TiB per month are free. Column selection and simple row filters are supported.
  - Network egress cost is unclear (SP-05).
  - Fallback path: Parquet to the user's GCS bucket through an extract job (no processing fee), then download. GCS egress is free for the first 100 GB/month (North America), then ~$0.12/GiB.
- **Restatement:** Late events are added to the daily table for up to 3 days. That is why D-1…D-3 are re-pulled.
- **Warnings** (panel and `meta.caveats`):
  - In the sandbox, tables are deleted after 60 days. If MIA does not pull daily, data is lost.
  - On a standard property, the daily export limit is 1M events/day. If it is exceeded, the export stops and past days are not reprocessed.
  - Making the table in BigQuery short-lived (e.g. a 7-day table expiration) keeps the cost at ~0. The panel recommends this but does not do it on the user's behalf.
- **Schema:** The GA4 BigQuery schema goes into the raw layer as is; it is normalized into `core.firebase_events` (params and user_properties as MAP).
