# C-14 AppsFlyer

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.16 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Credential:** V2 bearer token. Tokens created before 2026-03-10 were revoked; the guide asks for a new token.
- **Plan fact:** The free "Zero" plan **does not measure attribution** (only clicks and impressions). Raw Pull API data is accessible only if the package includes it. MIA detects the plan with a test call and enables only the accessible streams.
- **Aggregate Pull API:** geo-by-date, partners-by-date, daily. If the range is 3 days or more, 24 calls per day per app. 25 months of history. Cost data only for UA.
- **Raw Pull API:** `installs_report/v5`, in-app events, organic, uninstalls, ad revenue. CSV, at most 1M rows; if the result equals the limit, it is split into hour chunks. Per app per day, 24 calls for installs and 12 for events. Installs can be retrieved for 60 of the last 90 days, events for 31 (V-06).
- **Restatement:** Aggregate 14 days; raw D-1 + one day of overlap.
