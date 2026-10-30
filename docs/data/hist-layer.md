# `hist` layer

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §8.6 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **`hist.<fact>_versions`:** All pull versions of every `core` fact table (replacement rule not applied); `retracted_at` marks rows that disappeared in a newer pull.
- **`hist.ad_entity_changes`:** SCD2 history of campaign, ad set, ad and keyword fields: `entity`, `field`, `old_value`, `new_value`, `effective_at` (the platform's change time; if known), `observed_at` (when MIA saw the difference), `actor`, `evidence` (`change_event` | `snapshot_diff` | `mia_action:<id>`). The source is the union of `core.ad_change_events` (the platform's own history) and snapshot diffs. A change seen only through snapshots is an **interval** (between the previous and the next observation), and its actor is unknown; the agent must not present it as an exact time.
- **Configuration history (SCD2):** `hist.product_prices` (store × product × country × price point × validity; ASC price schedules and Play base plan regional prices), `hist.offerings` (RevenueCat offerings, packages and targeting), `hist.paywall_config` (Superwall/Adapty paywall and placement configuration), `hist.app_builds` (app version × build × release date × repo commit; from store and repo tags).
- **Time travel:** A `sql_query(as_of => TIMESTAMP)` call replaces the `core` views with the latest version where `pulled_at <= as_of`. Implementation: DuckDB table macros (`core_as_of.<table>(ts)`) and schema redirection inside the sandbox (within the scope of SP-07).
