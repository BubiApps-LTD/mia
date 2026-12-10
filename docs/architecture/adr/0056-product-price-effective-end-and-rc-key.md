# ADR-0056: Store prices carry an effective end date and RevenueCat's product key

> Last updated: 2026-12-10 — P15.22 · Status: Accepted · Keeps U-01, U-04 and V-07 ([hist layer](../../data/hist-layer.md), [task](../../product/pilot-leftovers-tasks.md#p1522))

## Context
`hist.product_prices` keys a price entry by store app, product, base plan, purchase option, offer, phase, country and the store's own start date, and closes a version only when a later snapshot drops or changes the entry. Apple's `GET /v1/subscriptions/{id}/prices` lists every scheduled entry of a territory, past ones included, each with only a start date. After a price raise the superseded entry is still listed and unchanged, so it stayed open (`valid_to = 'infinity'`) next to the new one, and "current price" queries returned two prices per country. Separately, the documented recipe `hist.product_prices.product_id = core.products.store_product_id` matched no Play subscription: RevenueCat's store identifier of a Play subscription is `<productId>:<basePlanId>`, while `hist.product_prices` keeps the base plan in its own column, and `catalog:check` rejects `||` in a recipe.

## Alternatives (options considered)
- **(A) Two key columns built from store-reported values (chosen):** `effective_end_date` and `store_product_ref`. Pros: an exact-equality recipe and a plain day filter; no price is touched. Cons: two MIA-built columns to document.
- **(B) Pitfalls only.** Rejected: agents would still have to rebuild the window with `lead()` and concatenate keys themselves, which is what failed in the P14 chat test.
- **(C) Drop past scheduled entries from the model.** Rejected: hides what Apple reports and loses the schedule history.

## Decision
**Accepted:** (A), the owner default of the P15.22 question.
- `effective_end_date = coalesce(source_end_date, lead(source_start_date) OVER (PARTITION BY source, account_id, pull_id, store_app_ref, product_id, base_plan_id, purchase_option_id, offer_id, offer_phase, country ORDER BY source_start_date NULLS FIRST))`. Both inputs are Apple's own dates; an entry without a start date is the original price, first in order. It is part of the version content, so when Apple schedules a new price the previous entry gets a new version and its open version is closed at that snapshot (`valid_to` = the pull's `pulled_at`). Play rows have no store dates; their value stays NULL.
- `store_product_ref` is `product_id || ':' || base_plan_id` for a Play row with a base plan (its offer phases included) and `product_id` otherwise. It is RevenueCat's documented store identifier format, built from store ids by exact rule (V-07), never matched by pattern.
- The catalog recipe is `hist.product_prices.store_product_ref = core.products.store_product_id AND hist.product_prices.project_id = core.products.project_id`; project scoping keeps stores of different projects apart. The filter for the price in effect on a day is a pitfall (`valid_to = 'infinity' AND coalesce(source_start_date, DATE '0001-01-01') <= <day> AND (effective_end_date IS NULL OR effective_end_date > <day>)`), because recipes may not hold literals.
- A Play product RevenueCat imported before base plans (store identifier without `:`) matches only its backward-compatible base plan, which Google does not flag; such rows find no match, and a pitfall says so.

## Consequences
- The next rebuild applies both columns to every stored snapshot; the first rebuild also closes superseded App Store entries that were open before.
- Raw is unchanged (U-04); no amount is converted or derived (U-01).

## Enforcement
`backend/tests/unit/test_hist_product_prices_join.py::test_the_price_of_a_revenuecat_product_on_a_day_is_one_row_per_country` (red before the fix: `effective_end_date` did not exist and the old recipe matched no Play base plan); `warehouse:rebuild`, `catalog:check`, `metrics:guard`.
