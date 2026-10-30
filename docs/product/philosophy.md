# Product philosophy and scope boundary

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §3.1, §3.2, §3.3 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## One-sentence principle

> **MIA pulls, stores, links, serves data, and applies approved changes. It does not interpret, compute or recommend.**

All analysis, comparison, computation and decision-making happen in the agent. MIA's value is that the data is accurate, complete, historized, provenance-tracked and fast to query.

## The line between normalization and computation

Because this distinction will come up again and again throughout development, it is given as a definitive table. The `metrics:guard` gate and code review decide based on this table.

| Allowed (normalization and linking) | Forbidden (computation) |
|---|---|
| Type conversion: string → date, micros → decimal (the raw value is also stored) | ROAS, LTV, ARPU, CPI, CPA, CTR, CVR, retention rate, churn |
| Converting timestamps to UTC; storing the source's local date and time zone separately | Cohort maturity, D7/D30 cumulative revenue |
| Storing money amounts in the source's currency and providing a **separate** exchange rate table | Currency-converted totals (the agent converts) |
| Serving the metrics that sources report themselves as they are (`spend`, `installs`, `impressions`, and the platform's own `roas` field, if it exists, in raw form with the `vendor_reported` label) | Scores, signals, anomaly flags, "scale / turn off" labels |
| Removing duplicate records; applying the source's restatement (replacement rule: the newest source revision for the same scope wins, V-02) | Predictions, projections, regression, statistical confidence |
| Entity matching: campaign → app, store ID → app, user IDs | Cross-source attribution arbitration (deciding "Meta brought this user") |
| Carrying event names and values as they are in the source; mapping enums to a shared dictionary (the raw value is also stored) | Producing derived columns with `SUM/AVG/ratio` over a table (the agent does this at query time) |
| Operational metadata: last pull time, row count, errors, restatement window | Summary tables that contain business metrics (such as `daily_roas`) |

**Values the source computes itself:** Data such as RevenueCat Charts, the GA4 funnel report and the Adapty analytics export are the source's own product. They are stored and served like raw data, but they always carry the `vendor_computed = true` label (D-10). MIA does not merge, correct or recompute them.

## Where guidance to the agent ends

The MCP server's `instructions` field and the optional MCP prompts ([§11.6](../mcp/instructions.md)) tell the agent how to work: read the data dictionary, check provenance and warnings, account for restatement windows, remember that cohorts have not matured yet, and inspect the repo and current official sources when there are matching problems. These are **method guidance; they are not calculations or ready-made results.** The guidance text contains no rule tables, threshold values or fixed recommendation sentences.
