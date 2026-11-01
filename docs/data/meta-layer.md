# `meta` layer

> Last updated: 2026-10-31 — P6.08 · Source: blueprint §8.8 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Table | Contents |
|---|---|
| `meta.datasets` | Tables and views: description, grain, keys, sources, layer (plus join recipes, pitfalls, restatement window and the catalog file); loaded from `warehouse/catalog` on every build ([catalog](catalog.md)) |
| `meta.columns` | Column dictionary: type, description, unit, example, `vendor_computed`, equivalent source field name, **`additivity`** (`sum_safe` / `not_additive` / `overlaps_with:<column>`; a documentation property, not a calculation), **`pii_class`** (`none` / `pseudonymous_id` / `ad_id` / `direct`), **`mcp_exposure`** (`show` / `hash` / `hide`; S-10) |
| `meta.sources` | Connected sources, accounts, status (including token expiry) |
| `meta.streams` | Stream: cursor, last success, restatement window, history depth, backfill progress, schedule |
| `meta.pulls` | Each pull: window, row count, duration, error, warnings, API version. Since P1.15 written from the lake's pull records on every build: status `written` / `unchanged` (no file; `content_hash` equals that of `same_as`) / `empty`, `complete`, revision, file count; duration, errors and warnings arrive with the connector runs |
| `meta.retention_log` | Every deletion under the retention policy (and, from P7.09, erasure; V-01): setting, months, file, row and byte counts, never the deleted content; written from the lake's retention records ([storage](storage.md#retention-and-size)) |
| `meta.gaps` | Permanent or temporary gaps (source, stream, date, reason); written by the scheduler's daily gap scan into `state.sqlite` `gaps` ([scheduler](../connectors/framework.md#scheduler)) |
| `meta.caveats` | Known limits per source (in natural language, in English): thresholding, latency, restatement |
| `meta.coverage` | Source × app × date range: which data exists for which day (plain counts; not a business metric) |
| `meta.capabilities` | Source × platform × question type: `user_level_join`, `aggregate_only`, `campaign_cohort_ad_revenue`, `ios_user_level_attribution`… → `available` / `restricted` / `observed` / `vendor_modeled` / `unavailable`, effective date, evidence link. Filled automatically from the user's connections and plan detection. A connector declares its entries in `CAPABILITIES` (AdMob since P5.04: `campaign_cohort_ad_revenue` `unavailable`). Built since P5.06, see below. |
| `meta.ga4_report_defs` | GA4 report definitions in standard mode (the default set + the ones the agent creates on demand). Since P5.01 the five defaults of the GA4 connector, written on every build: id, title, origin `default`, stream, dimensions, metrics, cohort flag, definition JSON |

## `meta.capabilities` as built (P5.06)

`mia.warehouse.capabilities.publish_capabilities` writes the table on every warehouse build (empty without projects; catalog `warehouse/catalog/meta/capabilities.yaml`). Nothing in it is computed from data (U-01).

- **Entries:** each connector declares `CAPABILITIES` on its class: `question_type`, `status` (`available` / `restricted` / `observed` / `vendor_modeled` / `unavailable`), `reason`, `evidence` (https link) and optionally `platform` (`ios`/`android`; absent = both), `effective_date`, `measurement` and `plan`. An invalid or duplicate entry fails the build. Declared today: GA4 (`aggregate_only` available, `user_level_join` unavailable), BigQuery bridge (`user_level_join` available, `campaign_cohort_ad_revenue` observed), AdMob (`campaign_cohort_ad_revenue` unavailable), AppLovin MAX (`user_level_join` and `campaign_cohort_ad_revenue` available), AppsFlyer since P6.05 (`mmp_campaign_attribution` and `user_level_attribution` per detected plan, since P6.08 iOS `skan_attribution` per detected plan, `meta_user_level_attribution` restricted, iOS `aak_attribution` unavailable), Adjust since P6.06 (`mmp_campaign_attribution` per detected plan, `user_level_attribution` and `meta_user_level_attribution` restricted, iOS `aak_attribution` unavailable), Tenjin since P6.07 (`mmp_campaign_attribution` and `campaign_cohort_ad_revenue` `vendor_modeled` per detected plan, `user_level_attribution` and iOS `aak_attribution` unavailable).
- **Connections:** a project gets the entries of every connection it owns or has a binding to, one row per platform, with `connection_id` and `connection_status`; an unbound connection gives no row. A project with apps keeps only its app platforms.
- **Plan detection:** an entry with `plan` applies only when that plan is detected for the connection (`plans`: connection id → plan labels); its row has `basis` `plan_detection`, the others `connection`. Since P6.05 the labels come from the lake: a connector that tests its plan writes a `plan_access` stream (`checked_stream`, `access`, `checked_at`, append); the newest row per account and stream gives the label `<stream>` (available) or `<stream>:denied`, and the account reaches its connection through the bindings whose value it is (`detected_plans`). AppsFlyer is the first ([appsflyer](../connectors/appsflyer.md)), Adjust the second ([adjust](../connectors/adjust.md)), Tenjin the third, per app and report stream ([tenjin](../connectors/tenjin.md)).
- **Scope:** the rows carry `project_id`, so the sandbox keeps one project's rows in project scope (U-09). The server instructions ("Attribution and capabilities") point agents to the table.
- Acceptance: `backend/tests/unit/test_meta_capabilities.py`.

