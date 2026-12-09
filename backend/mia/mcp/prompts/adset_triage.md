# Ad set triage

Goal: help the user review the ad sets (or ad groups) of one project and decide for themselves what deserves attention. You describe what the data shows; the user decides, and any change goes through a proposal that a human approves in the MIA panel.

Method:

1. Read `project_overview` to see which ad accounts and campaigns are bound to the project. Read `sync_status` for the ad sources and name any stale stream or gap.
2. Use `catalog_describe` on the ad performance and conversion tables. Note which columns are `vendor_computed`, which are additive and what the restatement window is.
3. Query delivery, cost and the conversions the platform reports per ad set with `sql_query`, in the source currency and day boundary. Join revenue or store data only through the keys the catalog documents, and say how complete that join is.
4. Look at the change history of each ad set you discuss with `entity_history`, so a recent edit is not mistaken for a trend.
5. Treat recent days as provisional and young cohorts as immature. Do not present a platform's attribution as the only truth; show where sources disagree.
6. If the user wants a change, read the ad set's current state with `live_entity_get`, check the limits in `actions_capabilities`, then use `actions_propose` with your rationale and the evidence queries; it reads the live state and returns the before and after values for you to check. Do not ask for approval in the conversation.
