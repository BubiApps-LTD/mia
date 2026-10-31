# ADR-0025: SP-01 result — keep published generations, publish with `COPY FROM DATABASE`, fixed worker settings order

> Last updated: 2026-10-30 — P0.15 · Status: Accepted · Spike SP-01 ([spikes](../../reference/spikes.md)); refines [ADR-0022](0022-writer-worker-published-generations.md)

## Context
[ADR-0022](0022-writer-worker-published-generations.md) chose a writer process, a separate query worker process and read-only published generations; SP-01 had to confirm or replace it on DuckDB 2.0.0. Success criterion: ingestion is not affected; generation publish < 30 s for 10 GB; p95 targets. Fallbacks in the spike table: Parquet export instead of generations, or one DuckDB "Quack" server.

Harness: `backend/spikes/sp01.py` (`python -m spikes.sp01 load --scale N`); acceptance suite: `backend/tests/spikes/test_sp01_generations.py` (demo x1, runs in `verify:batch`). The synthetic store has the demo shape (6 apps, 2 years, campaign x day x country ad facts, revenue events, DECIMAL money, provenance columns). "Ingestion" in the harness is a thread appending a 1,000-row batch to `mia.duckdb` every 50 ms, i.e. the worst case (the warehouse builder); raw pulls go to the lake as Parquet and never touch `mia.duckdb`.

Host: shared 20-core Linux box, ext4 on LVM SSD, load average about 16 during the runs, raw `cp`+`sync` throughput about 390 MB/s. Writer `memory_limit` 2 GB; worker 1 GB / 4 threads.

## Results

| Measurement | demo x100 (1.38 GB, 105 M + 26 M rows) | demo x730 (9.98 GB, 767 M + 192 M rows) |
|---|---|---|
| Publish, `CHECKPOINT` + file copy under the write lock | 7.5–15.1 s; writes blocked for the whole copy | 58.6–62.6 s; writes blocked 58.6–62.6 s |
| Publish, `ATTACH` + `COPY FROM DATABASE` (snapshot) | 19.0 s; largest ingestion gap 0.63 s | 142.8 s; largest ingestion gap 0.48 s |
| Generation size vs store | 1.00x | 1.00x |
| Disk at steady state (store + 2 kept generations) | 3x store | 3x store (29.9 GB), plus 1 partial during a publish |
| Worker `READ_ONLY` open | 0.06 s | 0.11 s |
| Query p95 under ingestion (full-scan monthly spend / 90-day top countries / 30-day revenue) | 1.27 / 0.06 / 0.06 s | 12.4 / 0.76 / 1.87 s |
| Parquet read under the lake root with locked settings | works (0.009 s) | works (0.004 s) |
| `max_execution_time` = 3,000 ms | interrupted at 3.01 s; connection usable after | interrupted at 3.01 s; usable after |
| Busy worker killed with SIGKILL (cgroup OOM killer) | 0 ingestion errors, 63 batches while it ran, largest gap 0.32 s | 0 errors, 70 batches, largest gap 0.11 s |

Behaviour (asserted by the acceptance suite):

1. A worker process cannot open `mia.duckdb`, not even `READ_ONLY`, while the writer holds it ("Could not set lock"). A separate file per generation is required; the design stands.
2. Both publish methods give a consistent snapshot: rows written after the publish are not in the generation, no `.wal` file is left, and the hidden partial file is renamed only after fsync; the `state.sqlite` pointer switches in one transaction.
3. Locked worker settings hold: `SET`/`RESET` of every setting fails ("configuration has been locked"), writes, `CREATE`, `ATTACH`, `INSTALL`/`LOAD` fail, `read_parquet` outside the lake root (also through `..`) raises a permission error. The writer's file cannot be attached.
4. DuckDB 2.0.0 quirks the worker must follow: `allowed_directories` cannot be passed in the connect config ("before the database is started") and is SET after the open; `max_temp_directory_size` passed in the connect config is reported by `current_setting()` but **not enforced**, so it is SET after the open (then enforced: out-of-memory error naming the setting); DuckDB adds `temp_directory` to `allowed_directories` by itself.
5. Spill works under the locked settings (a window sort over the demo table finishes at `memory_limit = 64MB`). A worker out-of-memory error (`memory_limit = 32MB`, non-spillable list) leaves the worker usable and ingestion running.
6. Retention keeps the newest two generations and any generation a worker still has open.

## Decision
- Keep ADR-0022: writer + query worker + read-only published generations. Neither fallback helps: a Parquet export writes the same bytes plus compression, and one Quack server brings back global settings shared with the writer, which is what ADR-0022 avoids.
- Publish with `ATTACH '<published>/.gen-<n>.duckdb.partial'` + `COPY FROM DATABASE` from a transaction snapshot, then fsync, rename to `gen-<n>.duckdb` and switch the pointer in `state.sqlite`. It is the only method that meets the primary criterion (warehouse writes are not blocked); `CHECKPOINT` + copy is faster but blocks the writer for the whole copy (about 60 s at 10 GB).
- At most one publish runs at a time; a publish requested while one runs is coalesced into the next one.
- Worker open order: connect `READ_ONLY` with `memory_limit`, `threads`, `max_execution_time`, `temp_directory` and the three extension flags; then `SET max_temp_directory_size`, `SET allowed_directories = [lake root]`, `SET enable_external_access = false`, `SET lock_configuration = true` ([sandbox](../../mcp/sandbox.md)). The spill directory is private to the worker and never under the lake root. The locked `max_execution_time` is the instance ceiling; shorter per-query timeouts use `interrupt()`.

## Alternatives
- `CHECKPOINT` + file copy under the write lock: rejected, blocks warehouse writes for the whole copy (about 60 s at 10 GB).
- Parquet export instead of generations (spike fallback): rejected, writes the same bytes plus compression and loses the single-file snapshot.
- One DuckDB "Quack" server for writer and agents (spike fallback): rejected, settings are global again, which ADR-0022 exists to avoid.
- Worker opening `mia.duckdb` `READ_ONLY` directly: impossible while the writer holds the file lock.

## Consequences
"Generation publish < 30 s (10 GB)" is **not met** on this host: 143 s with the chosen method, 59–63 s with `CHECKPOINT` + copy, against a raw disk copy of about 26 s. Publish time is linear in store size and bound by disk throughput. Consequence: after a warehouse run, agents see the new data with a delay of about 14 s per GB of store on comparable disks; ingestion and agent queries on the previous generation continue meanwhile. The monthly-spend full scan at 10 GB (12.4 s p95) is far above the 20-app core-table volume of the `sql_query` p95 target in [performance](../../operations/performance.md); demo x100 meets it (1.27 s).

## Revisit when
- A real store exceeds 5 GB or `meta` shows publish times above 2 minutes: split the generation per schema (only changed schemas are copied) or use reflink copies where the filesystem supports them.
- A DuckDB patch release: rerun the acceptance suite before adding it to [ADR-0003](0003-duckdb-parquet-sqlite-storage.md) (T-06).

## Enforcement
`backend/tests/spikes/test_sp01_generations.py` (pytest, part of `verify:batch`), `sandbox:test`, T-01.
