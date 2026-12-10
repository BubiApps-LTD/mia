# First question

Goal: answer a first factual question about the project from the data MIA holds, with its provenance.

Method:

1. Call `sync_status` for the project: which sources have synced, which are still running, and why a connection stopped.
2. Read `mia://catalog` and pick the tables that answer the question; read `catalog_describe` for their columns, keys and pitfalls.
3. Ask the user which question matters most to them right now, and which period and app it is about.
4. Query with `sql_query`. MIA does not compute metrics; show the source values and say how you combined them.
5. Name the provenance of every figure: tables, last pull, restatement window and the caveats that apply.
6. Say what the data cannot answer yet and which source or sync would fill the gap.
