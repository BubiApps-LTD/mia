# ARCHITECTURE.md — MIA architecture rules, ADR index, deferred decisions

> Last updated: 2026-12-31 — ADR-0066; 2026-12-25 — P25.22 (ADR-0065: `tools/list` follows the token's scopes); 2026-12-23 — P24.22 (ADR-0064: panel times read as UTC from one helper); 2026-12-23 — P24.17 (ADR-0063: the panel budget measures the first load); 2026-12-22 — P21.09 (ADR-0062 rewritten: compose keeps the file secret); 2026-12-22 — P21 root cause (ADR-0062); 2026-12-21 — P18.02 (ADR-0053 accepted, M41 option 1); 2026-12-21 — P18.01 (ADR-0052 accepted, M40 option 1); 2026-12-21 — P16.03 (ADR-0045 accepted, M33 option 2); 2026-12-21 — P16.02 (ADR-0043 accepted, M32 option 1); 2026-12-21 — P16.01 (ADR-0044 accepted, M31 option 1); 2026-12-21 — public-readiness plan (ADR-0057…0061; ADR-0036 superseded); 2026-12-10 — P15.22 (ADR-0056); 2026-12-10 — P15.20 (ADR-0055); 2026-12-10 — P15.18 (ADR-0048); 2026-12-09 — P16 plan (proposed ADRs 0043–0047); 2026-12-09 — P18 plan (ADR-0050…0054 proposed); 2026-11-27 — P11.45 · Not auto-loaded. Details: [docs/architecture/overview.md](docs/architecture/overview.md), invariants: [docs/architecture/invariants.md](docs/architecture/invariants.md).

## MUST
- Pull, store, link, serve and apply approved changes — nothing else ([philosophy](docs/product/philosophy.md)).
- Keep raw Parquet append-only and the source of truth; rebuild DuckDB from it at any time (U-04, T-04, V-01).
- Carry `source`, `stream`, `account_id`, `pulled_at`, `pull_id`, `source_revision` on every fact row and declare a replacement rule per stream (V-02).
- Store time as UTC `TIMESTAMPTZ` plus `source_date`/`source_tz`, money as `DECIMAL(38,9)` + ISO currency (V-03, V-04).
- Derive `project_id` in models from bindings; scope every MCP data tool and every proposal to one project unless portfolio scope is explicitly granted (U-09, D-21).
- Attach provenance (tables, freshness, restatement window, caveats) to every result served to an agent (U-03).
- Route every outbound call through the connector layer's allowlisted HTTP wrapper with one API version constant per connector (U-05, T-07, T-08, S-11).
- Require authentication on MCP and panel in every configuration; HTTPS for remote access (S-03, S-09).

## MUST NOT
- Compute business metrics, scores, signals, forecasts or metric summary tables (U-01, D-02).
- Write to an ad account without a per-action human approval recorded in the panel; expose an approve/execute tool over MCP (U-02, S-05).
- Run agent SQL anywhere except the query worker sandbox on a published generation; attach `state.sqlite` to it (S-02, T-01).
- Show a stored credential again, log it, or return it over MCP (U-08, S-01).
- Match identities probabilistically (V-07); arbitrate attribution between sources.
- Send telemetry or call home (U-05); write to user repos (S-04).

## Trust boundaries
| Boundary | Inside | Outside | Guard |
|---|---|---|---|
| Agent ↔ MIA | MCP tools, sandboxed SQL | Agent, its LLM provider | Bearer/OAuth, scopes, project scope, `mcp_exposure`, untrusted-data marking (S-03, S-08, S-10) |
| User ↔ panel | Panel API, approvals | Browser | argon2id, sessions, CSRF, re-auth for high-risk actions (S-06) |
| MIA ↔ sources | Connectors | Ad/store/revenue/analytics APIs, user buckets | Allowlist, SSRF guards, separate write credentials (U-05, S-11, D-13) |
| Writer ↔ worker | Writer owns `mia.duckdb` | Worker reads published generations only | Locked DuckDB settings, process isolation (D-22) |
| Data ↔ secrets | `state.sqlite` vault | DuckDB, lake, logs | Envelope encryption, separate master key file (S-01) |

## Module boundaries
- `connectors/*` are the only modules that make external HTTP calls, and only through `connectors/base` (T-07, import-linter).
- `actions/executor.py` is callable only from `ApprovalService.execute` (U-02, `writes:guard`).
- `mcp/sandbox/**` is the only path from agent SQL to DuckDB (S-02); only `lake`, `warehouse` and `mcp/sandbox` import `duckdb` (`sandbox:test`).
- Every network or subprocess import is listed in the `egress:test` inventory; every outbound URL passes the `net/ssrf.py` policy first (S-11).
- `warehouse/sql/**` holds models only: deterministic, no business metrics (T-04, U-01).
- Critical paths and their gates: the table in [AGENTS.md](AGENTS.md#critical-paths).

## ADR index
| ADR | Title | Blueprint |
|---|---|---|
| [0001](docs/architecture/adr/0001-product-name-mia.md) | Product name MIA | D-01 |
| [0002](docs/architecture/adr/0002-mia-does-not-compute.md) | MIA does not compute metrics | D-02 |
| [0003](docs/architecture/adr/0003-duckdb-parquet-sqlite-storage.md) | Storage: DuckDB + hive Parquet lake + SQLite | D-03 |
| [0004](docs/architecture/adr/0004-in-process-scheduler.md) | In-process scheduler, no external queue | D-04 |
| [0005](docs/architecture/adr/0005-python-backend-react-panel.md) | Python backend + React panel in one image | D-05 |
| [0006](docs/architecture/adr/0006-single-user.md) | Single user; no roles, no multi-tenancy | D-06 |
| [0007](docs/architecture/adr/0007-chat-only-through-mcp.md) | Chat only through MCP; no LLM in the panel | D-07 |
| [0008](docs/architecture/adr/0008-firebase-ga4-and-bigquery-bridge.md) | Firebase via GA4 Data API plus optional BigQuery bridge; no SDK | D-08 |
| [0009](docs/architecture/adr/0009-no-attribution-recipes.md) | No attribution setup recipes | D-09 |
| [0010](docs/architecture/adr/0010-vendor-computed-values.md) | Source-computed values stored raw with `vendor_computed` | D-10 |
| [0011](docs/architecture/adr/0011-mcp-prompts-are-method-templates.md) | MCP prompts are optional method templates | D-11 |
| [0012](docs/architecture/adr/0012-optional-duckdb-encryption.md) | DuckDB encryption optional; disk encryption recommended | D-12 |
| [0013](docs/architecture/adr/0013-separate-read-write-credentials.md) | Separate read and write credentials | D-13 |
| [0014](docs/architecture/adr/0014-apple-ads-platform-api-only.md) | Apple Ads: Platform API 1.0 only | D-14 |
| [0015](docs/architecture/adr/0015-private-first-public-after-pilot.md) | Private repo first; public after pilot acceptance | D-15 |
| [0016](docs/architecture/adr/0016-self-hosted-ci-dispatch-only.md) | CI: self-hosted runners only (replaced by 0066), `workflow_dispatch` only | D-16 |
| [0017](docs/architecture/adr/0017-agpl-plus-cla.md) | License AGPL-3.0-only + CLA | D-17 |
| [0018](docs/architecture/adr/0018-mcp-auth-bearer-then-oauth.md) | MCP auth: bearer first, OAuth 2.1 + CIMD later (scopes: [0039](docs/architecture/adr/0039-mcp-sync-scope.md)) | D-18 |
| [0019](docs/architecture/adr/0019-local-clone-and-ripgrep.md) | Repo reading through local shallow clones and ripgrep | D-19 |
| [0020](docs/architecture/adr/0020-no-notifications.md) | No notifications | D-20 |
| [0021](docs/architecture/adr/0021-project-as-main-unit.md) | The project is the main unit; account/project-level connections and bindings | D-21 |
| [0022](docs/architecture/adr/0022-writer-worker-published-generations.md) | Writer process + query worker + read-only published generations (publish trigger: [0037](docs/architecture/adr/0037-coalesced-warehouse-publishing.md)) | D-22 |
| [0023](docs/architecture/adr/0023-honest-privacy-promise.md) | Honest privacy promise and per-field `mcp_exposure` | D-23 |
| [0024](docs/architecture/adr/0024-blueprint-system-setup.md) | blueprint-system v3 setup — layered verification, phase workflow, root budget | — |
| [0025](docs/architecture/adr/0025-sp01-generation-publish-and-worker-settings.md) | SP-01 result: keep generations, publish with `COPY FROM DATABASE`, worker settings order; 10 GB publish misses 30 s | — |
| [0026](docs/architecture/adr/0026-sp07-as-of-validity-intervals-and-table-macros.md) | SP-07 result: `as_of` through validity intervals on `hist` versions and `core_as_of` table macros (1.0–1.24x of `core`) | — |
| [0027](docs/architecture/adr/0027-sp08-mcp-sdk-2-fastapi-mount-and-bearer-hook.md) | SP-08 result: MCP SDK 2.x in FastAPI (exact `/mcp` route since P3.01), SDK bearer hook without OAuth metadata, explicit Host/Origin allowlist | — |
| [0028](docs/architecture/adr/0028-pyarrow-and-600-mb-image-limit.md) | Keep PyArrow, trim its unused native libraries, image limit 600 MB | D-05 |
| [0029](docs/architecture/adr/0029-bigquery-storage-read-over-rest.md) | BigQuery Storage Read API over its REST mapping through the base client; no gRPC SDK | D-05, D-08 |
| [0030](docs/architecture/adr/0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md) | P6 desk spikes: Superwall probes retention and schema, MMP plan access by test call, SKAN streams from the MMP APIs, Meta AMM row-level data hidden | — |
| [0031](docs/architecture/adr/0031-cimd-restricted-fetcher-outside-the-connector-allowlist.md) | CIMD documents come through a restricted fetcher, outside any connector allowlist | D-18 |
| [0032](docs/architecture/adr/0032-sp03-revenuecat-export-mapping-and-rest-scan-budget.md) | SP-03 result: RevenueCat export mapping from the docs; the full nightly REST scan misses 100k < 6 h, bounded scan above a 6 h estimate | — |
| [0033](docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md) | Internal pilot on BubiApps' own apps first; connectors without a BubiApps account ship docs-verified | — |
| [0034](docs/architecture/adr/0034-master-key-backup-confirm-to-close.md) | Master-key backup: downloadable until confirmed, re-authentication after the first serve, closed when setup completes | — |
| [0035](docs/architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md) | Panel visual language "Instrument", app shell and sitemap, and real provider logos | D-05 |
| [0036](docs/architecture/adr/0036-logo-precise-monogram.md) | Superseded by [0057](docs/architecture/adr/0057-brand-system-nameplate-and-source-marks.md): Logo C "Precise monogram" | — |
| [0037](docs/architecture/adr/0037-coalesced-warehouse-publishing.md) | Coalesced warehouse publishing: jobs mark the lake dirty, one publisher publishes when the queue is idle or after a 10-minute cap | D-22 |
| [0038](docs/architecture/adr/0038-per-connection-sync-interval.md) | Per-connection "Sync every" (default 3 h, 1–24 h) over a per-stream freshness floor; no-drift `next_due` | — |
| [0039](docs/architecture/adr/0039-mcp-sync-scope.md) | A `sync` MCP scope that allows `sync_request` only; `propose` implies it | D-18 |
| [0040](docs/architecture/adr/0040-open-month-compaction-threshold.md) | Open lake months are compacted once they hold more than 64 live files (no thinning); closed months as before | D-03 |
| [0041](docs/architecture/adr/0041-raw-current-views.md) | `raw.<source>__<stream>__current` views apply each stream's declared replacement rule; `raw.*` stays the audit trail | D-03 |
| [0042](docs/architecture/adr/0042-targeted-caveat-footer.md) | `sql_query` text quotes only `always` caveats and those of referenced columns, counts the rest; structuredContent keeps every caveat | U-03 |
| [0043](docs/architecture/adr/0043-secret-entry-through-url-elicitation.md) | Accepted (M32 option 1): source credentials from MCP only through a single-use, session-bound MIA page (URL elicitation, or a printed link on clients without it); secrets pasted into chat are refused | U-08, S-01 |
| [0044](docs/architecture/adr/0044-human-approval-over-mcp.md) | Accepted (M31 option 1): an MCP tool may only open a per-action approval page with panel re-authentication; no MCP tool approves or executes | U-02, S-05 |
| [0045](docs/architecture/adr/0045-mcp-bootstrap-and-admin-scopes.md) | Accepted (M33 option 2, amended by 0058): one-time setup token for a fresh install, only from `mia setup-token`; `configure`, `secrets`, `admin` scopes, no `approve` scope; `insufficient_scope` step-up | S-03, U-08, U-09, D-13 |
| [0046](docs/architecture/adr/0046-agent-first-setup-and-mcp-parity-rule.md) | Proposed: generated MCP instructions, guide resources and setup prompts; no panel change merges without its MCP counterpart (`mcp:parity`) | U-03, S-08 |
| [0047](docs/architecture/adr/0047-transient-auth-failures-and-auth-recovery.md) | Proposed: a 401 is re-signed and retried once; `auth_error` only after repeated failures across jobs; periodic re-test recovers it | T-07, U-08 |
| [0048](docs/architecture/adr/0048-source-query-ga4-answers-from-its-own-pull.md) | source_query_ga4 answers from the rows of its own pull and never waits for the publish; a property bound to several projects is refused | U-03, U-09, T-01 |
| [0050](docs/architecture/adr/0050-project-memory-store-and-note-model.md) | Proposed: project memory as Markdown notes with append-only revisions in `state.sqlite`; eight hub kinds, topics, runlog; Obsidian export and import | U-06, U-09 |
| [0051](docs/architecture/adr/0051-memory-mcp-tools-scope-and-untrusted-serving.md) | Proposed: `memory_*` tools, a `memory` scope, a brief in `project_overview`; confirm and approve panel-only; notes served escaped as untrusted context | U-03, S-08 |
| [0052](docs/architecture/adr/0052-agent-memory-writes-direct-revisioned-labelled.md) | Accepted (M40 option 1): agent writes direct and labelled `unconfirmed`; changes to confirmed text held for panel review | U-02 |
| [0053](docs/architecture/adr/0053-figures-in-project-memory.md) | Accepted (M41 option 1): figures in memory only with a date and a source | U-01 |
| [0054](docs/architecture/adr/0054-memory-budgets-and-runlog-rotation.md) | Proposed: byte limits refused at write time (`memory:budget`), runlog rotation, staleness and duplicate checks | — |
| [0055](docs/architecture/adr/0055-google-play-no-value-zeros-are-null.md) | Google Play statistics read Google's no-value 0 as NULL in the two star averages and total_user_installs; raw keeps the cell | U-01, U-04 |
| [0056](docs/architecture/adr/0056-product-price-effective-end-and-rc-key.md) | hist.product_prices carries effective_end_date (store end, else next scheduled start) and store_product_ref (RevenueCat's store identifier) for an exact join to core.products | U-01, V-07 |
| [0057](docs/architecture/adr/0057-brand-system-nameplate-and-source-marks.md) | Owner decision: the M.I.A nameplate mark and its reductions, one ink-paper-brass token set (violet retired), forbidden elements; real vendor source marks unmodified, never Apple, one flag for a text-tile variant, trademark footnote; supersedes 0036, amends 0035 | U-05, U-07 |
| [0058](docs/architecture/adr/0058-agent-header-helper-and-demo-reads-for-setup.md) | Owner decision M33 option 2: setup token only from `mia setup-token`; token-less header helper `mia agent-header` for Claude Code and Codex; a shell that reaches Docker on the MIA host is an administrator; the setup principal reads demo data only while the install holds only demo data; amends 0045 | S-03, U-02, U-08, U-09 |
| [0059](docs/architecture/adr/0059-demo-story-rolling-window-local-repo-and-sandbox-platforms.md) | The demo plants a story with known truths, ends yesterday (`--end` pins it), writes its own local repository (MIA never writes to a repository it syncs) and runs its ad accounts on in-process fake platforms; no demo removal (U-04) | U-01, U-02, U-04, U-05, V-07 |
| [0060](docs/architecture/adr/0060-panel-information-architecture-home-activity-system.md) | Panel information architecture: Home at `/`, Projects at `/projects`, Activity with `activity_list`, one Approvals inbox incl. held memory writes, three-pane Data explorer, Agents & access, System and security; one administrator; MCP counterpart per page | U-01, U-02, U-09 |
| [0061](docs/architecture/adr/0061-readme-truth-gate-and-media-pipeline.md) | README truth gate (every sentence and number sourced, no `TARGET` marker at the swap), `docs/assets/media.json` and `media:check`, recordings from real MCP sessions on demo data, animated SVG hero with a complete still, no third-party loads, nothing published without the owner | U-01, U-03, U-05 |
| [0062](docs/architecture/adr/0062-compose-keeps-the-file-secret-key-volume-is-the-docker-run-path.md) | Compose keeps the file secret `mia_master_key` (`${MIA_MASTER_KEY_FILE:-./mia_master_key}`) as before P21; the key volume `mia-keys` is the one-line `docker run` path; a secret path that is a directory stops the start; the installer names one compose file with `-f` | S-01, U-06 |
| [0063](docs/architecture/adr/0063-panel-budget-measures-the-first-load-pages-load-on-demand.md) | Pages outside the first screen load on demand, one chunk per area (loading state while it loads, error state with Reload when it fails); `pnpm budget` reads the build manifest: first load (entry + static imports) < 300 KB gzip, all chunks < 450 KB gzip | U-06 |
| [0064](docs/architecture/adr/0064-panel-times-read-as-utc-from-one-helper.md) | Every panel time is UTC in one format from `panel/src/lib/time.ts` (`<UtcTime>`), the reader's time only as the hover title; supersedes U-55 (local time); a source's publication zone is the one exception (V-03) | P24.22 |
| [0065](docs/architecture/adr/0065-tools-list-follows-the-token-scopes.md) | `tools/list` holds exactly the tools the token's scopes can call (`Caller.may_call`, the same decision as the call-time check); a call outside it answers the scope refusal; measured per token preset in `docs/mcp/tool-schemas.md` | P25.22 |
| [0066](docs/architecture/adr/0066-github-hosted-runners-for-the-public-repo.md) | CI and releases run on GitHub's standard hosted runner `ubuntu-24.04`, in parts; actions pinned by SHA; dispatch-only triggers stay | D-16 |

## Deferred decisions and their triggers
Source: blueprint §23.2. A deferred decision becomes an ADR when its trigger fires.

| Topic | Trigger |
|---|---|
| Multiple users and roles | Demand for team use (≥ 10 votes in Discussions) |
| Multi-tenant agency mode | Concrete demand from agency users |
| Paid version: hosted MIA and/or team-enterprise features (multiple users, roles, SSO, audit export) | When the star count and enterprise demand rise clearly (product owner decision). Thanks to the CLA, there is no license obstacle. No feature is withdrawn from the open source core. |
| Multiple processes with ClickHouse or Quack | > 2 billion events in deep mode, or the p95 target is missed |
| Time travel with DuckLake | If `hist` views are not enough for the `as_of` need |
| GitHub App | Demand from users with multiple organizations |
| Unity Ads, ironSource, Mintegral, Snap, Reddit Ads connectors | Community demand or contribution |
| Tenjin DataVault, AppsFlyer Data Locker | User demand |
| Campaign and creative creation | Re-evaluation after the write engine has run without problems for 6 months |
| Coolify, Railway, Render templates | Demand after P12 |
| Exchange rate source other than ECB | Demand for a currency that is not in ECB |
