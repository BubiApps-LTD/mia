# ADR-0037: Coalesced warehouse publishing with a freshness bound

> Last updated: 2026-12-10 — P15.18 (amended by ADR-0048); 2026-11-27 — P11.33 · Status: Accepted · Amends the publish trigger of blueprint §9.2 step 5 within [ADR-0022](0022-writer-worker-published-generations.md) (T-01) and [ADR-0004](0004-in-process-scheduler.md) (U-06)

## Context
Blueprint §9.2 step 5 says "when all chunks of the stream are done, the warehouse builder runs the related models incrementally". As built (P11.13), every pull, backfill and gap-fill job ran a full rebuild and publish after its lake write and waited for it, behind the one process-wide refresh lock. On the pilot (2026-11-26/27) a job kept one of the 4 scheduler slots while it waited, so throughput was bound by the refresh: about 100 jobs an hour, job wall times of 72–228 s that were mostly lock waits, RevenueCat's no-op hourly job alone produced 36 generations a day, and one "Sync now" produced 5 generations in 67 s. A rebuild over the whole lake gets slower as the lake grows, so the per-job publish cannot scale.

## Decision
- **A job never publishes.** A pull that writes at least one lake record marks the lake dirty in `state.sqlite` (`warehouse.dirty_since`, `warehouse.dirty_pulled_at`, `warehouse.dirty_marks`) and its job ends right after the lake write. A pull that writes nothing marks nothing.
- **One publisher** (`mia.warehouse.publisher.Publisher`) runs in the writer's lifespan next to the scheduler loop (in process, U-06; only the writer publishes, T-01). Every 5 s it publishes when the lake is dirty and either no `pull`, `backfill` or `gap_fill` job is ready or running (a held connection's jobs do not count), or the oldest unpublished write is older than the **cap**: `settings` key `warehouse.publish_cap_seconds`, default 600 s.
- **Manual requests** (panel "Sync now"; later MCP `sync_request`) publish as soon as no manual-priority pull is ready or running, coalesced with everything written meanwhile, without waiting for the cap or for a running backfill.
- **One path.** `source_query_ga4` (which since P15.18 starts it in the background and answers from its own pull, [ADR-0048](0048-source-query-ga4-answers-from-its-own-pull.md)), the publish after a project deletion and the rebuild after an upgrade call `Publisher.publish`; lake maintenance holds the same refresh lock (P11.30). An explicit publish marks the lake dirty first, so a failed one stays owed and the loop retries it (a project deletion's publish is never lost, U-09).
- **Failures and restarts.** A failed rebuild leaves the flag set; P11.32's backoff and publish state decide the retry. A successful publish clears the flag only when no write marked it after the rebuild started. A flag lost in a crash is recovered on start by comparing the lake's newest `pulled_at` with the one the last publish saw (`warehouse.published_pulled_at`, before P11.33 the current generation's `published_at`).
- **Freshness bound:** data a pull wrote is visible to agents at most the cap plus one rebuild after it was written; with an idle queue, one poll plus one rebuild. Agents see the gap honestly: `sync_status` states the published generation (P11.32).
- §9.2 step 5's "incrementally" stays open: each publish is still a full rebuild; coalescing bounds how many run.

## Alternatives
- **Keep the per-job publish and only drop the wait:** the slots are freed, but the rebuild count stays one per job and the lake keeps growing; the disk writes of failing rebuilds (P11.32) stay.
- **Publish per stream when "all chunks of the stream are done"** (the blueprint wording): a backfill of 1,471 chunks would publish only at its end, hours later, and scheduled pulls of other streams would still publish one by one.
- **A fixed timer only:** simple, but a manual "Sync now" would wait up to the full interval.

## Consequences
- The P11.33 benchmark (fake-connector backfill of 1,000 chunks, 4 connections, real rebuilds) finishes at well over 4× the jobs per hour of the per-job publish; the numbers are in RUNLOG.
- During a long backfill new data appears in steps of at most the cap instead of after every job.
- Tests that relied on a pull publishing by itself tick the publisher or run its loop.

## Revisit when
- A publish (rebuild plus copy) takes longer than the cap on a real lake, or the owner wants a shorter freshness bound.
- Incremental model runs (§9.2 step 5) are built.

## Enforcement
`backend/tests/unit/test_warehouse_publisher.py` (rebuild count bound, no-write pull, manual request, free slots, failure backoff, deletion and GA4 paths, restart recovery), `backend/tests/perf/test_publish_throughput.py` (≥ 4× jobs per hour), `test_warehouse_publish_state.py` (P11.32 behaviour through the publisher).
