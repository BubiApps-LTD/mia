# Attribution health

Goal: help the user see how well installs, users and revenue link across the project's sources, and how to fix their setup where linking is weak.

Method:

1. Read `project_overview` and `meta.capabilities`: which sources report which identifiers and which question types each can answer.
2. Use `catalog_describe` on the link tables (for example `link.campaign_app` and `link.attribution_claims` when present). MIA links records only through keys the sources report; it never guesses a match.
3. With `sql_query`, count linked and unlinked records per source and per key, and show where several sources claim the same user. MIA does not pick a winner between claims; show them side by side.
4. Find the reason for each gap in the data: missing identifiers, keys in different formats, time zone or day boundary differences, consent settings.
5. Inspect the app's connected repo with `repo_search` and `repo_read`: SDK setup, identifier calls, consent flow. Cite file and line.
6. Research the current official documentation of the platform involved and give the user current, actionable setup steps. MIA has no fixed recipe; do not rely on remembered steps.
7. Report the linking picture with provenance and caveats, and separate what the data shows from what you suspect.
