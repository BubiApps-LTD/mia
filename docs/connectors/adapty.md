# C-02 Adapty

> Last updated: 2026-12-25 — P25.23 (not connectable yet); 2026-11-27 — P11.56 · Source: blueprint §10.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

> **Not connectable yet (P14.08):** MIA ships this connector, but this version has no scheduled sync for it, so Adapty cannot be connected yet: the panel shows its card as "Not syncing in this version" and refuses its key. The rest of this page describes the connector as built.

- **Main path:** Daily (04:00 UTC) CSV export to the user's S3 or GCS bucket. Events of the previous UTC day + a separate paywall visits table.
  - Columns: `profile_id`, `customer_user_id`, `event_type`, `event_datetime`, transaction IDs, revenue/proceeds/net/tax in USD and local currency, `attribution_*`, paywall and A/B fields, IDFA/IDFV.
  - Deduplication uses `profile_event_id` or the transaction ID.
  - History: a manual date-range export is taken from the Adapty dashboard; MIA ingests every file it finds in the bucket.
  - Plan requirement: none for the standard export (SP-15, below).
- **Analytics Export API** (optional, vendor): `POST /api/v1/client-api/metrics/{analytics|cohort|conversion|funnel|ltv|retention}`, key per app, 2 requests/s per app → `core.vendor_charts`.
- **The server API has no bulk list** of profiles or events. A REST scan is therefore not possible. It does list paywalls (P7.14, below).

## Spike outcome (SP-15, P6.01)

Sources (read 2026-10-31): https://adapty.io/docs/s3-exports , https://adapty.io/docs/google-cloud-storage , https://adapty.io/pricing/ . Decision: [ADR-0030](../architecture/adr/0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md).

- **Plan:** the pricing page lists "server-side API, webhooks, integrations and cloud data export" among the features of every plan; only "custom data exports" are an Enterprise add-on. MIA implements no plan gate; a missing bucket means the stream is not configured.
- **Export facts:** every 24 h at 04:00 UTC, the previous UTC day, `.csv`, into the bucket and folder the user sets (nested paths allowed); a separate paywall visits file; manual exports cover Date A 00:00:00 to Date B 23:59:59 UTC; the "Exclude Historical Events" option drops events before the SDK install. Converted currency rates are fixed at transaction time. The file naming and retention are not documented.
- **Schema:** "this structure may grow over time"; C-02 (P6.02) reads columns by name and keeps unknown columns in raw.

## Implementation (P6.02)

Code: `backend/mia/connectors/adapty/` (`connector.yaml`, `export.py`, `analytics.py`, `fake.py`). Tests: `backend/tests/unit/test_adapty.py`.

- **Connection:** project level, one Adapty app per connection (keys and exports are per app). Credential: `app_id` (required; the account of every pull and the `adapty_app` binding), the read-only bucket key (`export_provider` `s3`/`gcs`, `export_bucket`, `export_prefix`, `export_region`, `export_access_id`, `export_secret`) and the optional `secret_key`. The connection test lists the bucket (a missing right fails it) and asks one chart (a 403 is reported as optional).
- **Export streams** `events` and `paywall_visits` (`file_listing`, `append`): every `.csv` (or gzip) file under the prefix not read yet is one pull; the bucket is read with C-01's S3 SigV4 / GCS HMAC reader. File names are undocumented, so the kind comes from the header (`event_type` → events, `paywall_showed_at` → paywall visits). Columns are read by name; unknown columns go to `extra_columns` (JSON); `ip_address` is not stored. A wrong bucket key stops the connection (main path).
- **Deduplication:** raw keeps every copy; `event_key` is `profile_event_id` when present (the current column list does not show it), else `h:` + a SHA-256 of profile, event type, event time and transaction id (`event_key_basis`); paywall visits use a hash of profile, showing time, placement and paywall revision. `core.revenue_events` and `core.paywall_events` keep the first pulled copy per key.
- **Event mapping** to the common enum: `trial_started` → trial_start, `trial_converted` → trial_convert, `subscription_started` → initial_purchase, `subscription_renewed` → renewal, `*_renewal_cancelled` → cancellation, `*_renewal_reactivated` → uncancellation, `*_expired` → expiration, `billing_issue_detected`/`entered_grace_period` → billing_issue, `*_refunded` → refund, `non_subscription_purchase` → non_renewing_purchase, everything else `other`; the Adapty type stays in `raw_event_type`. Amount: `revenue_local` + `currency` with the exported sign (`amount_semantics` `as_reported`), `revenue_usd` as Adapty's own USD.
- **Analytics stream** `analytics` (`date_window` ≤ 31 days, `replace_scope` by app day, 30-day restatement): every documented `chart_id` by UTC day (`Adapty-Tz: UTC`, `period_unit: day`, `date_type: purchase_date`), one pull per window written only after all charts were read → `core.vendor_charts` (`vendor_computed`). The point shape inside a metric is undocumented: every point is kept as `item_json`; `date`/`period`, `value` and `segment` are read when present. The real shape is checked on an account in P6.10.
- **Rate limit:** 1.8 requests a second (2 per app, shared by every key; a 429 has no `Retry-After`).

## Paywall configuration (P7.14)

`paywalls.py` + `connector.py` (`pull_paywall_configs_to_lake`); stream `paywall_configs`, cursor `full_snapshot`, one pull per app a day, rule `append` (every snapshot stays; owner decision KR4). The schema moved here from `mia.warehouse.config_streams` with the columns P7.05 declared.

- **API:** the server-side API (`https://api.adapty.io/api/v2/server-side-api/`, OpenAPI document `https://adapty.io/docs/api-specs/adapty-api.yaml`, read 2026-11-02): `GET .../paywalls/` (`page[number]`, `page[size]` ≤ 100, `meta.pagination.pages`) and `GET .../paywalls/{paywall_id}/` (adds `remote_configs`), with the app's secret key as `Authorization: Api-Key`. Version constant `SERVER_API_VERSION` (`docs/deprecations.yaml`); `api.adapty.io` joined the egress allowlist. The server-side API publishes no rate limit; the connection's 1.8 requests a second applies.
- **Placements and A/B tests: not available.** The public server-side API has no placement or A/B test endpoint (its paywall object carries none); Adapty's CLI lists placements and A/B tests through an undocumented, login-authenticated API, which MIA does not call. So Adapty rows have `placement_id`, `experiment_id`, `variant_id` NULL; the placement and A/B test that showed a paywall come per visit from the export's paywall visits (`core.paywall_events`). The catalog joins Adapty rows to `core.paywall_events` by paywall name.
- **Permission:** the optional `secret_key`. Without it, or on a 403, the pull is a `PermissionMissing` marked `optional` (only this stream stops, nothing is written). With a key the card test asks one paywall page and notes "Paywall configuration is readable" or "not readable (optional; needs …)".
- **Rows:** one per paywall that is not deleted (a deleted paywall leaves the snapshot and its version ends): `paywall_name` = the title, `paywall_revision` NULL (not reported), `product_ids_json` = Adapty's product ids (not store ids), `config_json` (canonical JSON) = state, builder flags, web purchase URL, products with offers and remote configs (timestamps and the screenshot are left out). Archived and inactive paywalls stay, with their state.
- **Path to `hist`:** before the first pull `hist.paywall_config` is empty; after it the rows are versions with `project_id` from the `adapty_app` binding; an unchanged snapshot writes nothing (V-08). Fixtures: the fake API's docs sample (`fake.docs_paywalls`: two live paywalls, one with remote configs and a trial offer, an archived and a deleted one). Acceptance test: `backend/tests/unit/test_paywall_configs.py`.

## Freshness floors (P11.56)

Each stream's `schedule.min_every` is the shortest interval it is pulled at, however short the connection's "Sync every" is ([ADR-0038](../architecture/adr/0038-per-connection-sync-interval.md), [framework](framework.md#scheduler)). Where it differs from the old `every`:

- `analytics` 6 hours (was 1 day): the Analytics API serves the current day and has its own rate limit.
