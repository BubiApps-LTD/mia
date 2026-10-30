# v1 action catalog

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §12.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Action | Google Ads | Meta | Apple Ads | TikTok |
|---|---|---|---|---|
| `set_status` (pause/start) | Campaign, ad group (App: SP-09), ad | Campaign, ad set, ad | Campaign, ad group, keyword | Campaign, ad set, ad |
| `set_daily_budget` | Campaign budget | Campaign (Advantage budget) or ad set | Campaign `dailyBudget` | Campaign or ad set (depending on CBO) |
| `set_bid_target` | tCPA/tROAS value (the strategy type does not change) | `bid_amount`, `roas_average_floor` (within the existing strategy type) | Ad group `bid` (MANUAL_CPT), keyword `bid` | `bid_price`, `conversion_bid_price`, `deep_cpa_bid`, `roas_bid` |
| `keywords_add` / `negative_keywords_add` / keyword status and bid | — | — | ✓ | — |
| `targeting_countries` (add/remove) | Campaign location criterion | Ad set `geo_locations.countries` | Campaign `countryOrRegion` | Ad set `location_ids` |

Every action outside this table is rejected: campaign creation, creatives, strategy type changes, audiences.
