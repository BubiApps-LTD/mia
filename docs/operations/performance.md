# Performance and resource targets (NFR)

> Last updated: 2026-10-31 — P3.14 · Source: blueprint §17 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Target | Value | Measurement |
|---|---|---|
| Container start → panel ready | < 10 s (empty), < 30 s (100 GB lake) | `verify:smoke` + perf test |
| Demo mode → first MCP answer | < 5 min (J-01) | Scenario test `scn_install_demo` (`backend/tests/scenarios/test_scn_install_demo.py`, P3.14) |
| `sql_query` p95 (core tables, 20 apps, 2 years of ad and revenue data) | < 1.5 s | `perf:bench` (synthetic data) |
| `sql_query` p95 (deep mode, funnel-shaped query: user × time-ordered, under concurrent ingestion) | The target is set by the SP-12 measurement; initial target < 15 s for 100M events / a 30-day range (4 vCPU / 8 GB) | `perf:bench` + SP-12 |
| Daily incremental sync (20 apps, all sources) | < 30 min | `perf:bench` |
| Generation publish (new data visible to agents) | Blueprint target < 30 s for 10 GB; SP-01 measured 143 s on a shared SSD host (disk-bound, about 14 s per GB) — target not met, ingestion unaffected ([ADR-0025](../architecture/adr/0025-sp01-generation-publish-and-worker-settings.md)) | SP-01 harness `python -m spikes.sp01 load` |
| Idle memory | < 300 MB | `perf:bench` |
| Agent query share | The query worker is a separate process: by default 40% of RAM, half of the cores, at most 2 concurrent queries; a worker OOM does not stop ingestion | Load test + SP-01 |
| Panel first load | < 300 KB JS (gzip), LCP < 1.5 s (local) | Lighthouse CI (manual) |
| Image size | < 600 MB ([ADR-0028](../architecture/adr/0028-pyarrow-and-600-mb-image-limit.md)) | `image:size` |
