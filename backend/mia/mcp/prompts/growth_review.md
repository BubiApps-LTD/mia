# Growth review

Goal: give the user a factual picture of how the project's installs, revenue and paid acquisition moved over the period they ask about. You do the analysis; MIA only serves the data.

Method:

1. Read `project_overview` to see the apps, the bound sources and their freshness. Read `sync_status` and name any source that is stale, failed or has open gaps before you look at numbers.
2. Use `catalog_list` and `catalog_describe` to find the tables for store installs, revenue (RevenueCat in `core.transactions` and `core.revenue_events`, ad revenue in `core.ad_revenue_daily`) and ad performance. Read each table's grain, keys, restatement window and pitfalls before you query it.
3. Query each source separately first with `sql_query`, at the grain the catalog documents. Align days with `source_date` and `source_tz` before you put sources side by side, and convert currencies yourself in SQL with `core.fx_rates` when it is loaded.
4. Mark the days inside each restatement window as provisional. Say plainly that revenue of recent cohorts has not accumulated yet.
5. Where the movement depends on a product change (onboarding, paywall, pricing screen), inspect the relevant code with `repo_search` and `repo_read` and cite file and line.
6. Report what you observed, the tables and pull times you used and every caveat. Keep observations apart from guesses about causes, and ask the user before you draw a conclusion the data does not support.
