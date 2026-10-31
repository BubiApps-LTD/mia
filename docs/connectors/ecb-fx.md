# C-17 ECB exchange rates

> Last updated: 2026-10-31 — P4.02 · Source: blueprint §10.19 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Source:** European Central Bank daily reference rates (XML/CSV). No credential required.
- **Scope:** ~30 currencies against EUR; since 1999. Published daily at ~16:00 CET.
- **Usage:** `core.fx_rates`. Cross-rate calculation belongs to the agent (U-01). The catalog example shows only the join key.
- **Note:** Adding a source for currencies that ECB does not cover is a deferred decision.

## Implementation (P4.02)

- **Code:** `backend/mia/connectors/ecb_fx/` (`connector.yaml`, `connector.py`, `fake.py`); registered in `mia.connectors.registry`. Category `reference`, `auth.type: none`, so it has no source card (wizard step 6 lists only credential sources).
- **API:** ECB Data Portal SDMX 2.1 REST data API, `GET https://data-api.ecb.europa.eu/service/data/EXR/D..EUR.SP00.A?startPeriod=…&endPeriod=…&detail=dataonly`, answered in SDMX-CSV. The pinned version (T-08) is the SDMX-CSV version `1.0.0`, sent as `Accept: application/vnd.sdmx.data+csv;version=1.0.0` on every request ([deprecations](../deprecations.yaml)). Only `data-api.ecb.europa.eu` is allowlisted (U-05).
- **Stream `daily_rates`:** `date_window`, at most 366 days a request, history back to 1999-01-04, no restatement, every 6 h (fixing ~16:00 Europe/Berlin, lag 0), kept indefinitely. `replace_scope` by account × `source_date` under the single account `ecb`: each pull replaces every day of its window, so a corrected or withdrawn rate follows the newest pull. A window with no business day is answered with HTTP 404 "No results found" and is an explicit empty pull.
- **Parsing:** rows with `FREQ=D`, `CURRENCY_DENOM=EUR`, `EXR_TYPE=SP00`, `EXR_SUFFIX=A`; `OBS_VALUE` is kept exact as `DECIMAL(38,9)` (more than 9 decimals, a non-positive value, a non-ISO currency, a non-day period, a repeated currency day or a day outside the window → `BadResponse`); an empty or `NaN` value is no observation. Other columns are ignored.
- **Raw → core:** `raw.ecb_fx__daily_rates` (`source_date`, `source_tz` = `Europe/Berlin`, `base` = `EUR`, `quote`, `rate` + provenance) → `core.fx_rates` (`warehouse/sql/core/fx_rates.sql`). `rate` is the ECB's own fixing (`vendor_computed`); MIA derives no cross rate.
- **Scope:** `core.fx_rates` carries no project data, so the query sandbox treats it as global: every project scope reads it unfiltered ([sandbox](../mcp/sandbox.md)).
- **Tests:** `connector:contract` through the connector's own fake API (`contract_api`); `tests/unit/test_ecb_fx.py` (declaration, parsing, error kinds, fixture = recorder output, golden rows); `scn_connect_source_fixture` (fixture → lake → `core.fx_rates` = golden, unchanged re-pull, restatement, empty window). The fixture `tests/fixtures/connectors/ecb_fx/2026-01-01_2026-01-09.json` is `fixture_origin: docs` (the documented answer shape); P4.14 re-records it with `mia dev live-check`. The recorder masks the SDMX `KEY` column as a credential-named field; the connector does not read it.
