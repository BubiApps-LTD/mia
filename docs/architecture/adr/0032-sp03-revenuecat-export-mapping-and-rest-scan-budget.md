# ADR-0032: SP-03 result — RevenueCat export mapping from the docs, the full nightly REST scan does not fit a large project

> Last updated: 2026-12-09 — P15.11 (amendment: scan coverage); 2026-12-07 — P14.11 (amendment); 2026-11-04 — P4.01 · Status: Accepted · Spike SP-03 ([spikes](../../reference/spikes.md)); amends the REST path of [revenuecat](../../connectors/revenuecat.md)

## Context
SP-03 asked two things before the pilot: how the Scheduled Data Exports **Transactions** columns map to `core.transactions`, `core.customer_attributes` and the attribution fields, and how long the nightly REST customer scan takes at 10k, 100k and 1M customers. Success criterion: mapping table complete, 100k customers in under 6 hours. Fallback named by the blueprint: REST for the fields the export lacks, the webhook path for large projects.

Inputs: the RevenueCat v2 key of the pilot project PX Clip Downloader (PX v4) from M04, used **read-only** (GET only; the v2 GETs used create nothing, unlike v1 `GET /v1/subscribers/<id>`). The project has no export bucket, so the column list is the official one (RevenueCat "Scheduled Data Exports" page, read 2026-11-04) and every mapping row is `origin = docs`. Harness: `backend/spikes/sp03.py` (`python -m spikes.sp03 probe|table`); acceptance suite `backend/tests/spikes/test_sp03_revenuecat.py`.

## Results

**Export columns (docs).** The official Transactions feed has 46 columns. 37 are parsed into `raw.revenuecat__transactions` today and all but `grace_period_end_time`, `entitlement_identifiers` and the two attribute JSON columns reach `core.transactions` (mapping table: `EXPORT_COLUMNS` in the harness, summarized in [revenuecat](../../connectors/revenuecat.md#spike-outcome-sp-03-p401)). 9 are dropped by the parser, which keeps known columns only: `country_source`, `product_display_name`, `effective_end_time`, `first_seen_time`, `auto_resume_time`, `enrolled_experiments_by_layer`, and the not-selected-by-default `first_seen_or_purchased_time`, `cancel_survey_reason`, `payment_objects`. `reserved_subscriber_attributes` and `custom_subscriber_attributes` are JSON objects `{key: {value, updated_at_ms}}`; the reserved one carries every `$` attribute, so by the docs the attribution attributes (`$mediaSource`, `$campaign`, `$appleAds*` …) arrive there — but only on rows of customers who bought something.

**Real project (2026-11-04, read-only):**

| Measure | Value |
|---|---|
| Customers (every list page read, about 2,000 pages) | about 200,000 |
| List page round trip (limit 100) | median 0.597 s, p90 0.789 s; whole list 20.4 min |
| Per-customer request round trip (600 requests) | median 0.326 s, p90 0.380 s, mean 0.348 s |
| Rate limit headers | customers, subscriptions, purchases, attributes 480/min; projects 60/min; `metrics/overview` 25/min |
| Attributes on 200 sampled customers | only `$firebaseAppInstanceId` (100); 0 with an attribution attribute; 0 subscriptions or purchases among them |
| `expand=attributes` | honoured on `GET /customers/{id}`, ignored on the customer list: no request is saved |

**Scan duration.** One scan sends `ceil(n/100) + 3n + 2` requests (the fake API confirms the count for the connector as built). The scan awaits one request at a time, so it runs at the round trip (~2.9 requests a second), not at the declared 8 a second:

| Customers | Requests | As built (0.348 s each) | At the declared pace (8/s) |
|---|---|---|---|
| 10,000 | 30,102 | 2.9 h | 1.0 h |
| 100,000 | 301,002 | 29.1 h | 10.5 h |
| about 200,000 (pilot) | about 590,000 | 56.9 h | 20.5 h |
| 1,000,000 | 3,010,002 | 291 h | 104.5 h |

The criterion **fails**: 100k customers need 10.5 h even at the rate limit, and the pilot project itself does not fit one night. Three requests in flight reach the declared pace at the measured round trip.

## Decision
- **Export mapping:** the docs-based table is the mapping until a real export exists (P4.14, M22). The 9 dropped columns are kept in raw and the useful ones (`effective_end_time`, `country_source`, `product_display_name`, `auto_resume_time`) surface in `core.transactions` (P4.20). `core.customer_attributes` stays fed by REST, which covers every customer; the export's attribute JSON stays raw (a per-transaction copy, payers only).
- **REST scan, the blueprint fallback:** the per-night full scan is kept only while its estimate at the declared pace fits the budget of 6 hours (about 57k customers). Above it (P4.21):
  - the scan keeps three requests in flight so it runs at the declared pace, never above it;
  - the customer list is still read every night (20 min for 196k customers), and the per-customer reads go to new customers, customers whose `last_seen_at` moved since the last complete read, and a rolling slice so every customer is re-read within a bounded number of days; the streams' replacement rule changes from one project-wide snapshot to the newest complete read per customer, declared and tested like every rule (V-02);
  - status changes between those reads come from the export (transactions) and the webhook path (subscription events); the panel shows the estimated duration and recommends both for a large project.
- The attribution question stays open on a real export: the pilot project sends no attribution attributes to RevenueCat in the sample, and it has no export bucket. P4.14 records the answer on the first project that has both.

## Amendment (P14.11)
The current API v2 reference serves per-renewal transactions (`GET /projects/{id}/subscriptions/{subscription_id}/transactions`, App Store and Play Store only, `customer_information:subscriptions:read`) and each customer's event history (`GET /projects/{id}/customers/{customer_id}/events`, `customer_information:customers:read`); the 2026-11 assumption that REST cannot give transactions no longer holds. The nightly read now asks, per customer, for its events (a fourth request) and, per App Store or Play Store subscription, for its transactions (one more request each), into the per-customer streams `subscription_transactions` and `customer_events` (`replace_scope [account, customer_id]`, marker rows as before). `core.transactions` takes the REST subscription transactions (store transaction id, local and USD amounts, store, country, product and day of the parent subscription) while the project has no export files, and `core.revenue_events` gets a `rest` feed. So the **Scheduled Data Export becomes optional** for small and medium projects: it adds `renewal_number`, `refunded_at`, offers and tax rates, and it is still the advice for a project whose scan is bounded. Web-store subscriptions (Stripe, RevenueCat Billing, Paddle) have no transactions endpoint and stay in `total_revenue_in_usd` and the Charts.

The budget model becomes `ceil(n/100) + 4n + s + 2` requests (`s` = the App Store and Play Store subscriptions of the last reads): the full-scan limit at 8 a second falls from about 57,400 to about 43,100 customers, 100k customers take 13.9 h instead of 10.5 h, and 1,000,000 customers leave 40,699 reads a night (refresh bound 25 days instead of 19). A bounded night takes the `s` transactions requests off its budget before the per-customer reads are counted.

## Amendment (P15.11)
The bounded scan's coverage is no longer left to agents' SQL: two readings of `details_read` (one night's reads vs. any read) called the same generation partial and complete. MIA counts it once per published generation and lake account from the raw views and `raw.published_pulls` (`mia.mcp.scan_coverage`: listed, read in the newest scan, read at least once in total and per per-customer stream, never read, known subscribers not read in the newest scan, oldest last read, newest scan time) and serves it as `scan_coverage` on the RevenueCat `customers` row of `sync_status` and as one generated provenance caveat of the REST-backed tables. Revenue coverage is per stream, so reads from before this ADR's P14.11 amendment count as never read for `subscription_transactions` and `customer_events`. Counts of MIA's own reads are sync state, not a business metric (U-01); the plan facts stay on the connection test card.

## Alternatives
- **Full scan, only faster:** at the rate limit 100k customers take 10.5 h and 1M take 4.4 days; the limit is RevenueCat's, so no concurrency fixes it.
- **Customer list with `expand`:** the list ignores `expand=attributes`; per-customer requests are unavoidable.
- **v1 `GET /subscribers/<id>` (one request a customer):** it creates the customer when it is missing (a write), and v1 is not the pinned version (T-08).
- **Export only:** it has no customers without a purchase and no subscription status of its own; REST stays required.

## Consequences
- P4.20 (export columns) and P4.21 (bounded REST scan) are added to TODO; the REST path text in the connector doc is amended.
- The live check stays bounded (one page per list), so it is not affected.
- The P4.03 statement "full nightly customer scan" holds only for projects under the budget.

## Revisit when
- RevenueCat adds an `updated_since` filter or attribute expansion to the customer list, or raises the Customer Information limit.
- A real export (P4.14) shows columns that differ from the docs table.

## Enforcement
`backend/tests/spikes/test_sp03_revenuecat.py`: every official column mapped once and `kept`/`gap` equal to the parser's raw schema; every `core.transactions` target exists in the model; the request model equals the connector's requests on the fake API; the estimates and the failed criterion; the probe sends GET only and reports no id or value.
