# ADR-0030: P6 desk spikes: Superwall probes retention and schema, MMP plan access by test call, SKAN streams from the MMP APIs, Meta AMM row-level data hidden

> Last updated: 2026-10-31 — P6.01 · Status: Accepted · Amends blueprint §10.5, §10.17, §10.18 ([superwall](../../connectors/superwall.md), [adjust](../../connectors/adjust.md), [tenjin](../../connectors/tenjin.md))

## Context
Wave 3 (P6) builds Adapty, Superwall, AppsFlyer, Adjust and Tenjin. Three spikes had to be answered from official documentation first ([spikes](../../reference/spikes.md)): SP-14 (Superwall Query API retention and table schema stability), SP-15 (Adjust and Tenjin API access per plan, endpoints and history; Adapty export plan requirement) and SP-17 (SKAN/AAK report streams of AppsFlyer, Adjust and Tenjin; Meta Advanced Mobile Measurement (AMM) data through an MMP and its terms). The documentation was read on 2026-10-31; what it states and what it leaves open is recorded in the "Spike outcome" section of each connector doc. Three blueprint statements do not match the current documentation: the Superwall table list, the Adjust Parquet path (a separate `parquet_report` endpoint, not a format of `report`) and the Tenjin report names (`/v2/reports/*` endpoints, not `app_report`, `campaign_report`…).

## Decision
- **SP-14 Superwall.** No retention period and no schema stability promise is published; the published facts are the table list, the `FINAL` tables and the per-query ceilings (300 s, 20 GB read, 8 GB memory, 4 threads). The connector therefore measures instead of assuming:
  - at connection and at every backfill start it asks each table for its earliest available timestamp and records that date as the history start (a `meta.caveats` record "retention not published; earliest available row is …"); data older than that is not requested;
  - before each pull it runs `DESCRIBE TABLE` and compares it with the pinned column set of the stream; a missing or retyped pinned column stops that stream with a schema-drift error (no silent NULLs), a new column is kept in raw and logged;
  - the webhook path (the spike's fallback) is not built in P6; it is reconsidered if the account check (P6.10) shows retention shorter than the 48 h overlap plus one missed day.
- **SP-15 Adjust, Tenjin, Adapty.** None of the three publishes an API-per-plan matrix in machine-readable form. Plan access is detected per stream with one small test call at connection and on every token change (401 → bad credential; 403 → stream disabled with reason `plan_or_permission`, a `meta.capabilities` entry with `basis: plan_detection`); no plan name is guessed from the price page.
  - Adjust: `GET https://automate.adjust.com/reports-service/parquet_report` (brotli Parquet), required `dimensions`, `metrics`, `date_period`; `cohort_maturity` and `attribution_source` set explicitly; 50 requests/s per source IP with a burst of 100. History depth is not published: the connector records the earliest day that answers.
  - Tenjin: `https://api.tenjin.com/v2/reports/{spend,ad_revenue,skan_ad_network,sk_ad_network,skan_apple}` with a bearer token, 100 report requests per minute per token (429 with `X-Retry-After`), data refreshed every 2–3 hours. P6.07 implements these endpoints; the blueprint's table names are not used. The free plan (2,000 conversions a month) is a real plan, so a 403 on the free plan is expected and handled by detection.
  - Adapty: the daily S3/GCS export is listed under the features of every plan ("cloud data export"); only "custom data exports" are Enterprise. No plan gate is implemented; a missing bucket means the stream is not configured. The export "structure may grow", so columns are read by name and unknown columns are kept in raw.
- **SP-17 SKAN, AAK, Meta AMM.**
  - SKAN streams for P6.08: AppsFlyer SKAN aggregated performance report (`https://hq1.appsflyer.com/api/skadnetworks/v3/data/app/{app_id}` for SKAN 4, `/v2/` for SKAN 3; `date_type` install or arrival; at most 90 days per call; earliest 2020-11-01; CSV); Adjust Report Service `skad_*` metrics (names discovered with the Filters Data endpoint at connection, not pinned from third-party lists) and, if the user configured cloud storage upload, the SKAN install, conversion value update and SKAN event raw activities; Tenjin `skan_ad_network`/`sk_ad_network` (ad network postbacks) and `skan_apple`. Each stream fills `date_basis` from its own date type.
  - AAK: none of the three MMPs documents AdAttributionKit fields in its report APIs. `framework = 'aak'` rows come only from a source that labels them; until then each MMP has a `meta.capabilities` entry `unavailable` for AAK with that reason.
  - Meta AMM: Meta re-enabled AMM on 2025-06-17. Row-level Meta attribution reaches an MMP export only after an admin of the advertiser's Meta app accepts the AMM terms, and only for attributions after acceptance; before that, Meta-attributed engagements are anonymized. Adjust delivers it only to the advertiser through callbacks and cloud storage uploads, not in reports. MIA does not request or contract for it; when it appears in a raw MMP export, its columns are `mcp_exposure: hide` (S-10) until M12 decides, and the MMP gets a `meta.capabilities` entry `restricted` for Meta user-level attribution.
- Open points that need an account (Superwall retention, Adjust and AppsFlyer history and plan answers, Tenjin per-plan API access, AppsFlyer SKAN CSV columns) go to manual task M17 and account-check task P6.10; they stay "documented as unknown" until then.

## Alternatives
- **Trust the blueprint names and paths:** rejected; the current documentation shows other endpoints for Adjust Parquet and Tenjin, and a different Superwall table list.
- **Infer plan access from price pages:** rejected; the pages do not state API access per plan in text, and plans change without notice. A test call is the only reliable signal.
- **Build the Superwall webhook path now:** rejected; it needs a public URL, and nothing documented says the Query API data expires faster than the 48 h overlap.
- **Pin SKAN column names from third-party connector lists:** rejected; Adjust renamed dimensions in 2024 and exposes the live list through Filters Data.

## Consequences
- P6.03, P6.05–P6.08 implement against the documented endpoints above; `connector.yaml` and the source catalog follow the corrected names.
- Every MMP and Superwall connection carries detected history start and plan entries in `meta.capabilities`, so an agent sees what the account cannot reach instead of empty tables.
- Facts still open are visible as caveats until P6.10 records the real-account answers.

## Enforcement
`tests/spikes/test_p6_desk_spikes.py` (outcome rows, connector "Spike outcome" sections with official sources, the manual task); `connector:contract` and the P6 connector suites once the connectors exist; `isolation:test` for `mcp_exposure: hide` on AMM columns.
