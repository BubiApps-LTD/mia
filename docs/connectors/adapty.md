# C-02 Adapty

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Main path:** Daily (04:00 UTC) CSV export to the user's S3 or GCS bucket. Events of the previous UTC day + a separate paywall visits table.
  - Columns: `profile_id`, `customer_user_id`, `event_type`, `event_datetime`, transaction IDs, revenue/proceeds/net/tax in USD and local currency, `attribution_*`, paywall and A/B fields, IDFA/IDFV.
  - Deduplication uses `profile_event_id` or the transaction ID.
  - History: a manual date-range export is taken from the Adapty dashboard; MIA ingests every file it finds in the bucket.
  - Plan requirement (SP-15).
- **Analytics Export API** (optional, vendor): `POST /api/v1/client-api/metrics/{analytics|cohort|conversion|funnel|ltv|retention}`, key per app, 2 requests/s per app → `core.vendor_charts`.
- **The server API has no bulk list.** A REST scan is therefore not possible.
