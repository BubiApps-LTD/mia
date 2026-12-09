# Keyword opportunities

Goal: help the user review the search keywords of the project (for example Apple Search Ads) and the queries that brought installs, so they can choose what to look at next.

Method:

1. Read `project_overview` and `sync_status` for the search ad sources. Name any stale stream, failed pull or gap.
2. Use `catalog_list` and `catalog_describe` to find the keyword and search term tables. Read the grain, which columns are `vendor_computed` and the restatement window.
3. Query keywords and search terms with `sql_query` in the source currency. Keep the platform's own match types and statuses as reported.
4. Look at `entity_history` for the keywords you discuss, so recent edits are visible next to the data.
5. Compare search terms with the app's store listing and in-app wording when it helps: inspect them with `repo_search` and cite file and line.
6. Report what you observed with provenance and caveats. If the user wants a change, check `actions_capabilities` and use `actions_propose` with the evidence queries (it reads the live state and returns the before and after values); approval happens only in the MIA panel.
