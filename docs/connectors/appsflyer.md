# C-14 AppsFlyer

> Last updated: 2026-10-31 — P6.01 · Source: blueprint §10.16 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Credential:** V2 bearer token. Tokens created before 2026-03-10 were revoked; the guide asks for a new token.
- **Plan fact:** The free "Zero" plan **does not measure attribution** (only clicks and impressions). Raw Pull API data is accessible only if the package includes it. MIA detects the plan with a test call and enables only the accessible streams.
- **Aggregate Pull API:** geo-by-date, partners-by-date, daily. If the range is 3 days or more, 24 calls per day per app. 25 months of history. Cost data only for UA.
- **Raw Pull API:** `installs_report/v5`, in-app events, organic, uninstalls, ad revenue. CSV, at most 1M rows; if the result equals the limit, it is split into hour chunks. Per app per day, 24 calls for installs and 12 for events. Installs can be retrieved for 60 of the last 90 days, events for 31 (V-06).
- **Restatement:** Aggregate 14 days; raw D-1 + one day of overlap.

## Spike outcome (SP-17, P6.01)

Sources (read 2026-10-31): https://dev.appsflyer.com/hc/reference/skan-agg-performance-report-api-get , https://support.appsflyer.com/hc/en-us/articles/360014104157 , https://support.appsflyer.com/hc/en-us/articles/207033826 . Decision: [ADR-0030](../architecture/adr/0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md).

- **SKAN aggregated performance report:** `GET https://hq1.appsflyer.com/api/skadnetworks/v3/data/app/{app_id}` (SKAN 4) or `/v2/` (SKAN 3; SKAN 4 fields are NULL for SKAN 3 postbacks); V2 bearer token. `start_date`/`end_date` (at most 90 days per call, earliest 2020-11-01; AppsFlyer suggests ending at the UTC date minus 3 days for complete data), `date_type` `install` (default) or `arrival` → `date_basis`, `view_type` `unified` (default; cost, clicks, impressions only here), `acquisition` or `retargeting`, `modeled_conversion_values` (default false; MIA keeps false, modeled values would be vendor_modeled). CSV answer; an empty report is the header only; 403 = no permission (stream disabled by plan detection). Exact CSV columns are not listed on the reference page: they are pinned from the first real answer (P6.10).
- **AAK:** not documented in the SKAN APIs; capability `unavailable` until it is.
- **Meta AMM:** device-level Meta attribution is available only for devices attributed after an admin of the advertiser's Meta app accepts the AMM terms; MIA marks such columns `mcp_exposure: hide` until M12 and does not request the data itself.
