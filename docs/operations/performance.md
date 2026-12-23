# Performance and resource targets (NFR)

> Last updated: 2026-12-23 — P24.17 (the panel budget measures the first load, ADR-0063); 2026-11-27 — P11.53 · Source: blueprint §17 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Target | Value | Measurement |
|---|---|---|
| Container start → panel ready | < 10 s (empty), < 30 s (100 GB lake) | `verify:smoke` + `perf:bench` (process start → `/healthz` on the 20-app lake, held to < 10 s) |
| Demo mode → first MCP answer | < 5 min (J-01) | Scenario test `scn_install_demo` (`backend/tests/scenarios/test_scn_install_demo.py`, P3.14) |
| `sql_query` p95 (core tables, 20 apps, 2 years of ad and revenue data) | < 1.5 s | `perf:bench` (synthetic data, six agent queries over MCP, project and portfolio scope) |
| `sql_query` p95 (deep mode, funnel-shaped query: user × time-ordered, under concurrent ingestion) | The target is set by the SP-12 measurement; initial target < 15 s for 100M events / a 30-day range (4 vCPU / 8 GB) | `perf:bench` + SP-12 |
| Daily incremental sync (20 apps, all sources) | < 30 min | `perf:bench` |
| Generation publish (new data visible to agents) | Blueprint target < 30 s for 10 GB; SP-01 measured 143 s on a shared SSD host (disk-bound, about 14 s per GB) — target not met, ingestion unaffected ([ADR-0025](../architecture/adr/0025-sp01-generation-publish-and-worker-settings.md)) | SP-01 harness `python -m spikes.sp01 load` |
| Publish freshness and pull throughput (P11.33) | Pulled data is published at most the cap (`warehouse.publish_cap_seconds`, default 10 min) plus one rebuild after it was written; with an idle pull queue or after "Sync now", one 5 s poll plus one rebuild. Pull jobs never wait on a rebuild: a 1,000-chunk backfill runs at ≥ 4× the jobs per hour of the per-job publish ([ADR-0037](../architecture/adr/0037-coalesced-warehouse-publishing.md)) | `backend/tests/perf/test_publish_throughput.py` (prints one `perf:publish` line; RUNLOG has the run) |
| Idle memory | < 300 MB | `perf:bench` (resident memory of the service process tree after boot) |
| Agent query share | The query worker is a separate process: by default 40% of RAM, half of the cores, at most 2 concurrent queries; a worker OOM does not stop ingestion | Load test + SP-01 |
| Warehouse rebuild share | The writer's rebuild connection is bounded the same way (`mia.warehouse.worker.default_build_limits()`, P11.29): `memory_limit` 40% of RAM and `threads` half of the cores, not DuckDB's defaults (80% of RAM, every core); fewer threads also keep fewer Parquet files open | `warehouse:rebuild` (3,000 pull files at a pinned thread count) |
| Panel first load | < 300 KB JS (gzip), LCP < 1.5 s (local); all chunks together < 450 KB JS (gzip) | JS: `pnpm budget` in the panel steps of `verify:task`/`verify:batch` reads `dist/.vite/manifest.json` (P24.17, [ADR-0063](../architecture/adr/0063-panel-budget-measures-the-first-load-pages-load-on-demand.md)): first load = the entry chunk plus every chunk it reaches through static imports, each once, never a dynamic import; all chunks = every `dist/` JS file; both gzipped (P2.10 counted every file: 135.7 KB at first run, 299.95 KB as one bundle before P24.17; 210.0 KB first load and 333.0 KB all chunks after it); LCP: Lighthouse (manual) |
| Lake write cost (P11.53) | Linear as the lake grows: 5,000 one-row pulls of one stream, the median time per write of the last 250 within 2× of the first 250 (the baseline no longer reads the whole manifest) | `perf:bench` (`test_lake_writes_stay_linear_as_the_lake_grows`) |
| Lake file count and open time (V-08) | At most one file per pull; after compaction one per source, stream, account and month; the raw views over the whole lake open within the boot target | `perf:bench` |
| Image size | < 600 MB ([ADR-0028](../architecture/adr/0028-pyarrow-and-600-mb-image-limit.md)) | `image:size` |

`perf:bench` (`backend/tests/perf/test_perf_bench.py`, P3.15) runs on synthetic data: the demo world scaled to 20 apps × 2 years. A run prints one `perf:bench {...}` line; the first run (2026-10-31, macOS dev host) measured boot 0.9 s, idle memory 149 MB, `sql_query` p95 0.05 s, 548 pulls → 543 lake files → 537 after compaction, lake open 0.22 s. The deep-mode target waits for SP-12, the daily sync target for the first real connectors (P4).
