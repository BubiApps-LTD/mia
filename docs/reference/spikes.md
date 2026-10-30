# Spikes (assumptions to validate)

> Last updated: 2026-10-30 — P0.16 · Source: blueprint §26 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| # | Question | Method | Success criterion | If it fails | Phase |
|---|---|---|---|---|---|
| SP-01 | Writer + query worker + published generations (DuckDB 2.0.0): generation publish time and disk cost, `READ_ONLY` opening, reading Parquet with locked settings, ingestion continuing during a worker OOM/spill, `max_execution_time` | Load test (demo data ×100) | Ingestion is not affected; generation publish < 30 s (10 GB); p95 targets | Parquet export instead of generations, or a single server with DuckDB "Quack" (ADR) | P0 |
| SP-02 | Meta: (a) are the Limited tier limits enough for a daily sync + 20 writes/day; (b) duration, job count and error codes of the 12-month ad × country × action historical pull; (c) are status, budget, bid and country writes possible through the API for three campaign types (old Advantage+ / new Advantage+ app / manual app); (d) behavior of a `geo_locations` update | Trial with a real account | (a)–(d) documented; `actions_capabilities` matrix filled in | Full Access application guide; spread writes with a queue; `manual_required` for unsupported types | P4 |
| SP-03 | RevenueCat: mapping of the export columns to `core.transactions`, `core.customer_attributes` and the attribution fields (in particular, are `$mediaSource`, `$campaign`, `$appleAds*` present in the JSON); REST scan duration (10k, 100k, 1M customers) | Real project + measurement (**first task of P4**) | Mapping table complete; 100k customers < 6 hours | REST required for missing fields; webhook path for large projects | P4 |
| SP-04 | GA4 quota budget: do 20 apps × the default report set × a 14-day correction fit into the daily quota? | Calculation + trial | < 40% of the daily quota per property | Shrink the report set; reduce the correction to 7 days | P5 |
| SP-05 | Real cost of the BigQuery Storage Read API (read + network egress) | Real project, invoice | < $2 per month for 1M events per day | Extract → GCS path as the default | P5 |
| SP-06 | ASC Analytics Reports historical depth, snapshot frequency, inactivity stop rule; Finance parameters | Real account | Behavior documented | Emphasis on starting at connection time; gap record | P4 |
| SP-07 | Best practice for `as_of`: table macros, schema redirection, or DuckLake | Prototype | Correct result + < 2× query time | Manual filter through `hist.*_versions` only | P0 |
| SP-08 | MCP SDK 2.x: FastAPI mount, bearer validation hook, host validation, compatibility with 2025-11-25 clients; connection from Claude Code, Cursor, Codex, Gemini CLI | Prototype | Four clients connect and call tools | Our own ASGI bearer middleware | P0 |
| SP-09 | Google Ads: pausing an ad group in an App campaign; deriving the attribution window from conversion action settings; `change_event` scope; whether the Explorer quota is enough | Real account + documentation | Behavior documented | Reduce the action to campaign level only; "In production" mandatory in the guide | P4 |
| SP-10 | Apple Ads Platform API: report and write endpoints on a real account; rate limit behavior | Real account | [§10.12](../connectors/apple-ads.md) verified | Adaptation ADR | P4 |
| SP-11 | TikTok: BubiApps developer onboarding time; report history depth; correction window | Application + trial | Approval + behavior documented | TikTok with an "experimental" label | P6 |
| SP-12 | Deep mode storage and query: Parquet size per event, lake file count and open time, duration of funnel-shaped queries under concurrent ingestion (real BubiApps data) | Measurement | [§8.9](../data/storage.md) estimates within ±50%; [§17](../operations/performance.md) target finalized | Partitioning or compression setting ADR | P5 |
| SP-13 | AdMob: service account support (official), quota, historical depth, time until estimated earnings become final | Documentation + trial | Documented | Extend the correction window | P5 |
| SP-14 | Superwall Query API data retention period and stability of the table schemas | Documentation + trial | Documented | Additional webhook path | P6 |
| SP-15 | Adjust and Tenjin: API access per plan, endpoints, history; Adapty export plan requirement | Documentation + trial account | Documented | Mark the connector "experimental" | P6 |
| SP-16 | Are Apple custom product pages and Product Page Optimization results, and Google Play store listing experiments, available in the API or in analytics reports? Do Apple Ads ads come with a product page reference? | Documentation + real account | Documented; a stream if available, otherwise a `meta.caveats` + `meta.capabilities` record | Documented as out of scope | P4 |
| SP-17 | SKAN/AAK report streams of the MMPs (AppsFlyer, Adjust, Tenjin), and access to Meta AMM data through the MMP and its terms of use | Documentation + trial account | Stream definitions + restriction notes | Only the networks' own SKAN data | P6 |

## Outcomes

| # | Outcome | Record |
|---|---|---|
| SP-01 | Design confirmed: ingestion is not affected by worker queries, a killed worker or a worker OOM; locked settings and Parquet reads under the lake root hold; `max_execution_time` interrupts. Publish < 30 s at 10 GB **not met** on the test host (143 s with `COPY FROM DATABASE`, disk-bound); generations kept, revisit trigger set | [ADR-0025](../architecture/adr/0025-sp01-generation-publish-and-worker-settings.md) |
| SP-07 | Table macros over validity intervals on `hist` versions chosen: correct against an oracle of the replacement rule, 0.99–1.24x of `core` at demo x10. Query-time resolve 3–14x, DuckLake 4–26x (and a bundled extension, multi-file generation); schema redirection as fast but fails silently without its variable | [ADR-0026](../architecture/adr/0026-sp07-as-of-validity-intervals-and-table-macros.md) |
