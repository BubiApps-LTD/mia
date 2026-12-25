# Guardrails

> Last updated: 2026-12-25 — P24.96 (the missing-account-limit refusal names the limit and the Guardrails page); 2026-11-08 — KARAR review r1 · Source: blueprint §12.3 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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
| Platform constraints (fixed) | Meta: at most 4 budget changes per ad set per hour; Google App: strategy type lock; TikTok CBO constraint (P9.09: the budget on the campaign under CBO, else on the ad group; the other level is refused at proposal time; `roas_bid` 0.01–10); Apple Ads `MAX_CONVERSIONS` warning (P9.08: a keyword bid, or keywords added with a bid, under a `MAX_CONVERSIONS` ad group; an ad group default bid changes only under `MANUAL_CPT`) |

## As built (P9.02)

- **Code:** `backend/mia/actions/guardrails.py`: `GuardrailStore` (settings and their audit), `reservation` and `evaluate`. A platform write spec declares what an action measures as `Impact` on its `Change` (`mia.actions.spec`): currency, budget before/after, bid or target before/after, countries and keywords added, starting a paused entity and its daily budget. Amounts are whole currency units.
- **Settings:** `settings` keys `writes.master_switch` (absent = off), `writes.enabled` (`<platform>:<action type>` pairs; absent = none) and `writes.limits` (only the values that differ from the defaults: `budget_increase_per_action` 30, `budget_decrease_per_action` 50, `bid_target_change_per_action` 25 (percent), `countries_added_per_action` 5, `keywords_added_per_action` 50, `actions_applied_per_day` 50); table `write_budget_limits` for each entity's daily budget ceiling and each account's (connection's) daily increase limit, both with a currency. Every change appends a `write_setting_events` row (actor, setting, new value); the panel page is P9.04.
- **Checks at proposal time** (refusing the whole plan, nothing recorded): master switch and enablement before any API call; then per action the percent limits measured against the live value (an increase from zero or a bid change without a current value is refused), the entity ceiling and the account limit (an increase or a start of a paused entity with a budget is refused until the user enters them; currencies must match; P24.96: a missing account limit names it as the panel labels it, "Daily budget increase limit" for the connection, and the Guardrails page `/actions/guardrails` with `human_step_link step=guardrails`), the country and keyword counts.
- **Reservation:** the account's daily increase limit and the daily action limit (installation-wide) count pending actions of unexpired proposals, `approved`, `dispatching`, `unknown` and `manual_required` actions, actions applied (also partially or by reconciliation) in the last 24 hours, and the plan's earlier actions. A budget increase reserves its difference, a start the entity's daily budget. Cancelled, rejected, expired and failed actions reserve nothing. The checks run again inside the write transaction; P9.03 runs them again before dispatch. A deleted project's actions keep counting (KARAR review r1): before its history goes, `delete_project` copies every applied action of the last 24 hours (counted from its application) and every open manual step (counted from the deletion) into `write_usage` (revision `0022`, no project id), and `reservation` counts those rows for the same 24-hour and one-hour windows, so a deletion never frees room for another project's writes.
- **Meta budget changes per hour (P9.07):** a fixed rule, not a setting (`BUDGET_CHANGES_PER_HOUR`): per (platform, connection, entity) the `set_daily_budget` actions that are pending (unexpired), in flight or applied in the last hour, plus the plan's earlier ones, may not exceed 4; checked at proposal time and before dispatch, stored as the check `budget_changes_per_hour`. Changes made outside MIA are not counted (Meta's own refusal is `failed`).
- **Stored per action:** the checks it passed (`rule`, `limit`, `value`, `result: pass`), `budget_increase` with `budget_currency`, and `reauth_required` (budget increase, adding countries, starting a paused campaign); fixed like the payload. `actions_capabilities` shows the current values. A refusal names the rule and the user's limit, never another project's actions or amounts (U-09).
- Acceptance: `backend/tests/unit/test_guardrails.py`.
