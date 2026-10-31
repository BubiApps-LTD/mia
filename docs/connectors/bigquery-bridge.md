# C-07 Firebase / BigQuery bridge (deep mode)

> Last updated: 2026-10-31 — P5.03 · Source: blueprint §10.9 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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

## Implementation (P5.03)

`backend/mia/connectors/bigquery_bridge/` (`connector.py`, `events.py`, `fake.py`, `connector.yaml`); account-level connection (a pull's account = the dataset `<project>.analytics_<property id>`), card category `analytics`, egress only `oauth2.googleapis.com`, `bigquery.googleapis.com`, `bigquerystorage.googleapis.com`, `storage.googleapis.com` and `analyticsadmin.googleapis.com`. Versions: Storage Read API `v1` (`API_VERSION`), BigQuery `v2`, Cloud Storage JSON API `v1`, Admin API `v1beta` ([deprecations](../deprecations.yaml)).

- **Credential:** the pasted service account JSON key (masked); optional `extract_bucket` (the fallback) and `property_time_zone`. The read path signs the assertion for `bigquery.readonly` and `analytics.readonly` only; the extract fallback asks `bigquery` and `devstorage.read_only` only when it runs. Roles: BigQuery Data Viewer on the dataset, BigQuery Read Session User on the project, Viewer on the GA4 property (its time zone); the fallback adds BigQuery Job User and Storage Object Creator/Viewer on the bucket. `mia dev record bigquery_bridge` reads `MIA_BIGQUERY_SERVICE_ACCOUNT_FILE` and `MIA_BIGQUERY_DATASET` and records the non-personal probe columns (`event_date`, `event_timestamp`, `event_name`) only.
- **Card:** `test_connection` lists the `analytics_*` datasets of every project the key sees (none: a missing role), opens a read session on the newest daily table of the first one and adds the warnings: tables that expire (the dataset's default table expiration; "BigQuery sandbox" at 60 days or less) and a table above 1M events. `discover` offers every dataset as a `bq_dataset` binding.
- **Read path** ([ADR-0029](../architecture/adr/0029-bigquery-storage-read-over-rest.md)): the Storage Read API over its REST mapping through the base client, one Arrow read session per table (at most 4 streams), every stream read again from its row offset until its progress reaches 1. `tables.get` first: a missing table of the last 3 days is `NotPublished`, an older one `RequestRejected` (never exported, or expired). The table's `lastModifiedTime` is the pull's `source_revision`.
- **Fallback:** a 403 from the Storage Read API with an `extract_bucket` set starts an extract job (Parquet, ZSTD) to `gs://<bucket>/mia-bigquery-bridge/<project>/<dataset>/<table>/<job id>/`, polls it with growing pauses (still running after 30 minutes: `NotPublished`) and downloads the files. MIA never deletes them; without a bucket the 403 names the missing role.
- **Raw layer:** one pull per daily table (`max_window_days` 1), `replace_scope` by dataset × day, restatement 3 days (D-1…D-3), schedule every 12 hours. The rows keep the export's own columns, names and nesting (`event_params`, `user_properties`, `device`, `geo`, `app_info`, `traffic_source`, `collected_traffic_source`, `publisher`, …) plus `source_date` (the table's day) and `source_tz` (the property's time zone). The kept columns are pinned (`events.EVENTS_SCHEMA`): a field an older table lacks is NULL, a field Google adds later is not stored until it is pinned, so every file has the same schema. `retention.deep_mode_months` (default 25) deletes old months of this stream.
- **Model:** `core.firebase_events` (one row per event; `event_ts` UTC from `event_timestamp`; `params` and `user_props` as `MAP(name → typed value struct)`, the first entry winning on a repeated key; project from the `bq_dataset` binding). Untouched export columns stay in `raw.bigquery_bridge__events`.
