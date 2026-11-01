# v1 action catalog

> Last updated: 2026-10-31 — P9.07 · Source: blueprint §12.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Action | Google Ads | Meta | Apple Ads | TikTok |
|---|---|---|---|---|
| `set_status` (pause/start) | Campaign, ad group (App: SP-09), ad | Campaign, ad set, ad | Campaign, ad group, keyword | Campaign, ad set, ad |
| `set_daily_budget` | Campaign budget | Campaign (Advantage budget) or ad set | Campaign `dailyBudget` | Campaign or ad set (depending on CBO) |
| `set_bid_target` | tCPA/tROAS value (the strategy type does not change) | Ad set `bid_amount`, `roas_average_floor` (within the existing strategy type) | Ad group `bid` (MANUAL_CPT), keyword `bid` | `bid_price`, `conversion_bid_price`, `deep_cpa_bid`, `roas_bid` |
| `keywords_add` / `negative_keywords_add` / keyword status and bid | — | — | ✓ | — |
| `targeting_countries` (add/remove) | Campaign location criterion | Ad set `geo_locations.countries` | Campaign `countryOrRegion` | Ad set `location_ids` |

Every action outside this table is rejected: campaign creation, creatives, strategy type changes, audiences.

Entities are named `<kind>/<id>` as the connector's `live_get` takes them: Google Ads `campaign`, `ad_group`, `ad`; Meta `campaign`, `adset`, `ad`; Apple Ads `campaign`, `adgroup`, `keyword`; TikTok `campaign`, `adgroup`, `ad`. The table lives in code as `backend/mia/actions/catalog.py` and is what `actions_capabilities` lists (P9.01); an action type is `supported` once its platform's write spec lands (Google Ads: P9.06, [rules](../connectors/google-ads.md#implementation-p906-writes); Meta: P9.07, [rules](../connectors/meta-ads.md#implementation-p907-writes); Apple Ads, TikTok: P9.08-P9.09). Meta `set_bid_target` applies to ad sets only (the bid fields live there); its params are `field` (`bid_amount` or `roas_average_floor`, the one the ad set's bid strategy uses) and `value` (`roas_average_floor` as a ROAS such as `1.6`); Meta `set_daily_budget` params are `amount` and `currency`, and `targeting_countries` `add`/`remove`. Google Ads `targeting_countries` params are `add`/`remove` ISO codes; `set_bid_target` params are `field` (`target_cpa` or `target_roas`, the campaign's own) and `value`.
