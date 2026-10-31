# Funnel investigation

Goal: help the user understand where users leave a flow in the app (onboarding, sign up, paywall, purchase) using the events and revenue data MIA holds and the app's code.

Method:

1. Read `project_overview` and check `meta.capabilities` for each analytics and revenue source: which questions it can answer (aggregate, per user or none). If per-user data is not available, say so and work at the level the source supports.
2. Use `catalog_list` and `catalog_describe` to find the event and revenue tables, their grain, keys and pitfalls. Check the exposure of every user-level column before you query it.
3. Ask the user which steps define the flow, or derive them from the code: find the screens with `repo_search`, read them with `repo_read` and list the events each step sends, with file and line.
4. Query each step with `sql_query`. State the time window, the day boundary and the identity key you used, and how many records could not be linked across sources.
5. Check `repo_log` for changes to the screens in the period you study, so a code change and a data change can be seen side by side.
6. Report the observed step counts with their provenance and caveats. Present gaps and changes as observations; any explanation of cause is a hypothesis for the user to test.
