# Country expansion

Goal: give the user a factual, per-country view of the project's existing data so they can judge where to put more effort. You assemble the evidence; the user makes the decision.

Method:

1. Read `project_overview` and `sync_status`. Name the sources that report a country and any source that is stale or has gaps.
2. Use `catalog_describe` on the store, revenue and ad performance tables to learn how each one encodes country, which day boundary it uses and what its pitfalls are.
3. Query each source per country with `sql_query`. Keep currencies apart until you convert them yourself, and say which rate date you used.
4. Note where a country has little data, where the store and the ad platforms disagree about country, and which days are still inside a restatement window.
5. If localisation matters to the question, inspect the app's string resources and store listing files with `repo_search` and `repo_read` and cite what you found.
6. Report per country what the data shows, with provenance and caveats, and keep observations apart from your own judgement.
