# Guardrails

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §12.3 ([frozen copy](../blueprint/mia-blueprint-v1.md))

The user sets them in the panel; the defaults are on the safe side. Guardrails are safety rules, not business metrics; they do not conflict with U-01.

| Limit | Default |
|---|---|
| Write master switch (kill switch) | **Off.** The user enables it explicitly. |
| Enablement per platform and per action type | All off; enabled one by one |
| Budget increase in a single action | At most 30% |
| Budget decrease in a single action | At most 50% |
| Absolute daily budget ceiling per entity | No budget increase can be proposed until the user enters it |
| Total daily budget increase per account | Defined by the user |
| Bid and target change | At most 25% in a single action |
| Adding countries | At most 5 countries in a single action |
| Adding keywords | At most 50 in a single action |
| Number of actions applied per day | 50 |
| Starting a paused entity | Counts as a budget increase: the daily budget of the started entity is included in the account's daily increase limit |
| Actions that require re-authentication | Budget increase, adding countries, starting a paused campaign |
| Budget semantics | The panel states the platform's budget semantics explicitly (e.g. "average daily budget" on Google; daily spend can reach 2 times this amount). Every proposal states that undo does not bring back money already spent or the learning state. |
| Platform constraints (fixed) | Meta: at most 4 budget changes per ad set per hour; Google App: strategy type lock; TikTok CBO constraint; Apple Ads `MAX_CONVERSIONS` warning |
