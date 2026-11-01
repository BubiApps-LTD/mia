# C-02 Adapty

> Last updated: 2026-10-31 — P6.01 · Source: blueprint §10.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Main path:** Daily (04:00 UTC) CSV export to the user's S3 or GCS bucket. Events of the previous UTC day + a separate paywall visits table.
  - Columns: `profile_id`, `customer_user_id`, `event_type`, `event_datetime`, transaction IDs, revenue/proceeds/net/tax in USD and local currency, `attribution_*`, paywall and A/B fields, IDFA/IDFV.
  - Deduplication uses `profile_event_id` or the transaction ID.
  - History: a manual date-range export is taken from the Adapty dashboard; MIA ingests every file it finds in the bucket.
  - Plan requirement: none for the standard export (SP-15, below).
- **Analytics Export API** (optional, vendor): `POST /api/v1/client-api/metrics/{analytics|cohort|conversion|funnel|ltv|retention}`, key per app, 2 requests/s per app → `core.vendor_charts`.
- **The server API has no bulk list.** A REST scan is therefore not possible.

## Spike outcome (SP-15, P6.01)

Sources (read 2026-10-31): https://adapty.io/docs/s3-exports , https://adapty.io/docs/google-cloud-storage , https://adapty.io/pricing/ . Decision: [ADR-0030](../architecture/adr/0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md).

- **Plan:** the pricing page lists "server-side API, webhooks, integrations and cloud data export" among the features of every plan; only "custom data exports" are an Enterprise add-on. MIA implements no plan gate; a missing bucket means the stream is not configured.
- **Export facts:** every 24 h at 04:00 UTC, the previous UTC day, `.csv`, into the bucket and folder the user sets (nested paths allowed); a separate paywall visits file; manual exports cover Date A 00:00:00 to Date B 23:59:59 UTC; the "Exclude Historical Events" option drops events before the SDK install. Converted currency rates are fixed at transaction time. The file naming and retention are not documented.
- **Schema:** "this structure may grow over time"; C-02 (P6.02) reads columns by name and keeps unknown columns in raw.
