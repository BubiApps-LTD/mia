# C-17 ECB exchange rates

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.19 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Source:** European Central Bank daily reference rates (XML/CSV). No credential required.
- **Scope:** ~30 currencies against EUR; since 1999. Published daily at ~16:00 CET.
- **Usage:** `core.fx_rates`. Cross-rate calculation belongs to the agent (U-01). The catalog example shows only the join key.
- **Note:** Adding a source for currencies that ECB does not cover is a deferred decision.
