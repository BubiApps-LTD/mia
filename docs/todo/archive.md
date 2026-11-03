# TODO arşivi — kapanmış fazlar

> Taşıyan: `doc_budget.py --archive-phases`. İş kimlikleri burada yaşar; `next` arşivdeki işleri kapalı sayar.

## P1 — Core platform

- **Durum:** DONE
- **Bağımlılık:** P0
- **Amaç:** The skeleton in which data is written, modeled and read safely: vault, state, lake, warehouse, project model, writer/worker processes, scheduler, connector base, demo data and CLI.

### Tasks
- [x] **P1.01 — Vault (S-01).** Envelope encryption: per-record data key, AES-256-GCM, wrapped by the master key with `key_id`; master key file `0400`, generated on first start; secrets never logged. `secrets:test` covers redaction. Kritik yol.
- [x] ⛓P1.01 **P1.02 — mia rotate-key.** Re-wrap every data key with a new master key; optionally keep the old key for old backups; test that rotated secrets decrypt and old ones do not with a wrong key. Kritik yol.
- [x] **P1.03 — State schema and migrations.** `state.sqlite` (WAL) with SQLAlchemy Core + Alembic, forward-only; `migrations:test` upgrades a fixture of the previous version. Kritik yol.
- [x] **P1.04 — Lake writer.** Arrow → Parquet (ZSTD), hive layout of [overview](../architecture/overview.md#directory-layout-data-volume), tmp → rename, pull manifest, one file per pull, no file for unchanged content (V-01, V-08). Kritik yol.
- [x] ⛓P1.04 **P1.05 — Replacement rules (V-02).** `append` / `keyed_upsert` / `replace_scope` by source revision, explicit empty scope, truncated pagination never published, `retracted_at` in hist; `replacement:test` real. Kritik yol.
- [x] ⛓P1.05 **P1.06 — Warehouse builder.** Model graph from `warehouse/sql`, incremental runs of changed partitions, deterministic models (T-04); `warehouse:rebuild` proves full = incremental. Kritik yol.
- [x] ⛓P1.06 **P1.07 — Catalog loader.** `warehouse/catalog/*.yaml` → `meta.datasets`/`meta.columns` (additivity, `pii_class`, `mcp_exposure`); `catalog:check` real: no undocumented table or column.
- [x] ⛓P1.06 **P1.08 — Project model (U-09).** `core.projects`, `core.connections`, `core.project_bindings`, minimal `link.campaign_app`; `project_id` derived in models, never in raw; re-binding moves history to the new project (test). Kritik yol.
- [x] ⛓P1.06 **P1.09 — Writer and query worker processes (D-22, T-01).** Supervisor, published generations with atomic pointer in `state.sqlite`, keep the last 2, worker opens READ_ONLY with its own locked limits; test that a worker OOM does not stop ingestion. Kritik yol.
- [x] ⛓P1.03 **P1.10 — Scheduler.** In-process asyncio queue in `state.sqlite`: priorities, per-source buckets, backfill newest → oldest at low priority, daily gap scan into `meta.gaps` (V-06).
- [x] **P1.11 — Connector contract and base.** `connector.yaml` schema ([framework](../connectors/framework.md)), stream declaration validation (T-03), httpx allowlist wrapper (U-05) enforced by import-linter (T-07), window splitting, retry/backoff table, rate-limit buckets; `egress:test` real.
- [x] ⛓P1.11 **P1.12 — Fixture recorder and contract suite.** `mia dev record` with mandatory redaction; `connector:contract` runs against a fake connector (pagination, window split, idempotency T-02, error mapping, egress refusal).
- [x] ⛓P0.14,P1.04 **P1.13 — Demo generator v1.** 3 projects, 4 ad networks, 12 months in raw lake format, consistent IDs and claims, the deliberate traps of [testing](../connectors/testing.md), known-truths file (seeded, never computed by MIA).
- [x] **P1.14 — CLI skeleton.** `mia init`, `doctor` (redacted report of [diagnostics](../operations/upgrade-diagnostics.md)), `demo`, `rebuild-warehouse`, runnable as `docker exec mia mia …`.
- [x] ⛓P1.04 **P1.15 — Compaction and retention.** Closed months merged into one file per month with manifest (V-08), unchanged pulls recorded by content hash, `mia compact --versions`, deep-mode retention setting (default 25 months) logged per V-01. Kritik yol.

### Kabul kriterleri
- Demo data flows lake → core → catalog end to end.
- `warehouse:rebuild` equality holds; `egress:test` is green.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P3 — MCP core

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P1
- **Amaç:** An agent can query the demo data through one authenticated, sandboxed, project-scoped MCP endpoint ([server](../mcp/server.md), [tools](../mcp/tools.md), [sandbox](../mcp/sandbox.md)).

### Tasks
- [x] **P3.01 — MCP mount.** `MCPServer` on FastAPI (`/mcp`, streamable HTTP, lifespan session manager), `server/discover`, deterministic `tools/list` with `ttlMs`, host validation filled from the public URL. Kritik yol.
- [x] ⛓P3.01 **P3.02 — Bearer tokens (S-03).** Panel MCP tab: create/revoke, scopes `read`/`propose`, project restriction, hash-only storage, client config snippets; unauthenticated request → 401 in every configuration. Kritik yol.
- [x] ⛓P3.01 **P3.03 — Server instructions.** `mia/mcp/instructions.md` (English, ≤ 2,500 tokens, the ten headings of [instructions](../mcp/instructions.md)); `instructions:lint` real. Kritik yol.
- [x] **P3.04 — Query sandbox (S-02).** Worker-side DuckDB settings locked, single-statement pre-check, allowed statement list, rejected file functions, timeout 30 s default / 120 s max; `sandbox:test` with 40+ hostile queries. Kritik yol.
- [x] ⛓P3.04 **P3.05 — Permission-aware SQL compiler (U-09).** sqlglot (DuckDB dialect) rewrites project-scoped logical names to filtered physical ones; rejects catalog-qualified names, system views, dynamic SQL, non-allowlisted functions; filters mixed raw pulls row-level; portfolio only with permission. Kritik yol.
- [x] ⛓P3.05 **P3.06 — Provenance and token budget (U-03).** Provenance footer first in every result, compact table text + `structuredContent`, ~8k default / ~20k max tokens, `query_id` paging bound to token + project + permission version; `mcp:budget` real. Kritik yol.
- [x] ⛓P3.06 **P3.07 — Read tools.** `mia_overview`, `projects_list`, `project_resolve` (fuzzy, returns candidates when ambiguous), `project_overview`, `catalog_list`, `catalog_describe`, `sql_query`, `sql_page`, `sync_status`, `entity_history` with schemas and annotations. Kritik yol.
- [x] ⛓P3.07 **P3.08 — Resources and prompts.** `mia://catalog`, `mia://caveats`, `mia://projects/{project_id}`; the six method prompts of [instructions](../mcp/instructions.md) passing `instructions:lint` (D-11). Kritik yol.
- [x] ⛓P3.07 **P3.09 — Exposure policy (S-10).** `pii_class`/`mcp_exposure` applied by the compiler (consistent hash, hide), per-token table allowlist, "disable user-level tables" switch. Kritik yol.
- [x] ⛓P3.07 **P3.10 — Untrusted data and conformance (S-08).** Free text from sources and repos marked as untrusted data; `mcp:conformance` (deterministic list, valid schemas, annotations, 401, provenance, injection set). Kritik yol.
- [x] ⛓P3.09 **P3.11 — isolation:test and scn_project_isolation (query side).** Two projects sharing one account connection; escape attempts, cross-token `query_id`, leaks in samples/meta/resources/errors, restricted token asking for portfolio. Kritik yol.
- [x] ⛓P3.02 **P3.12 — MCP audit.** `mcp_calls` table (no secrets) and the recent-calls view in the panel MCP tab.
- [x] ⛓P3.02 **P3.13 — mia mcp-stdio.** Local stdio bridge to the HTTP endpoint with the same bearer token, then a `.mcpb` package for Claude Desktop.
- [x] ⛓P3.07 **P3.14 — scn_install_demo (J-01).** Clean machine, demo mode → first MCP answer in < 5 min; `verify:smoke` calls every read tool.
- [x] ⛓P3.07 **P3.15 — perf:bench.** Benchmarks for the [performance targets](../operations/performance.md) on synthetic data (20 apps × 2 years): `sql_query` p95, boot time, idle memory, lake file count and open time.
- [x] ⛓P3.13 **P3.16 — Real client check (K4).** Connect Claude Code, Cursor and Codex CLI to a local demo install; add an MV row with screenshots.
- [x] ⛓P3.07 **P3.17 — Keep the EXPLAIN, DESCRIBE or SUMMARIZE prefix when `sql_query` binds params.** `bind_params` (`backend/mia/mcp/reader.py:1040`) re-renders only `precheck(sql).tree`, so `EXPLAIN SELECT ... WHERE project_id = $1` with `params=['x']` runs as a plain SELECT and returns rows instead of a plan; `DESCRIBE`/`SUMMARIZE` and `EXPLAIN ANALYZE` lose their keyword too. Keep the statement keyword when binding; test each statement with and without params gives the same kind of result. Kritik yol. Kaynak: P3 faz review.
- [x] ⛓P3.07 **P3.18 — `Caller.of` fails closed for an unknown token type (U-09).** `Caller.of` (`backend/mia/mcp/reader.py:123`) returns `projects=None` for any token that is not a `MiaAccessToken`, which `resolve_scope` reads as all projects plus the portfolio; a custom `token_verifier` passed to `create_app` that returns a plain SDK `AccessToken` can read every project. Map an unknown token type to no projects (or refuse it); test a plain `AccessToken` is refused for project and portfolio queries. Kritik yol. Kaynak: P3 faz review.

### Kabul kriterleri
- `scn_install_demo` passes.
- Real connection with Claude Code, Cursor and Codex CLI (K4, screenshot evidence).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P2 — Panel shell and setup wizard

- **Durum:** DONE
- **Bağımlılık:** P1
- **Amaç:** A panel in which the user completes installation: auth, wizard, projects, connections, unassigned items, data explorer and settings ([panel](../panel/panel.md)).

### Tasks
- [x] **P2.01 — Panel API and client.** Panel REST endpoints, OpenAPI → generated TypeScript client, FastAPI serves the built SPA.
- [x] **P2.02 — Panel auth (S-06).** argon2id password, server-side expiring and revocable sessions, rate-limited login, CSRF, `HttpOnly`/`Secure`/`SameSite=Strict` cookies, optional TOTP; `panel:security` tests.
- [x] ⛓P2.02 **P2.03 — Setup wizard.** The nine steps of [panel](../panel/panel.md#setup-wizard-first-launch) incl. one-time master key download and demo/connect choice.
- [x] **P2.04 — Projects.** Create/edit with aliases, apps (from an account connection or bundle/package name), project sources and bindings, repos tab placeholder; `scn_app_registry_mapping` (J-03) basic path; wizard step 5 adds apps with the same flow.
- [x] **P2.05 — Connections.** Account-level connections and their project assignments, hidden credentials with replace-only (U-08), streams on/off and schedule, backfill progress, last errors, token expiry.
- [x] **P2.06 — Source card framework.** Form generated from the connector JSON schema, step-by-step official-console guide, test, discovery, readable error with fix link (J-02); wizard step 6 shows the same cards in category order.
- [x] **P2.07 — Unassigned.** Unassigned campaigns, store apps and ad units with one-click assignment to a project.
- [x] ⛓P3.05 **P2.08 — Data page.** Catalog explorer, table preview, column dictionary, freshness, `meta.gaps`, read-only SQL console through the same sandbox as MCP.
- [x] **P2.09 — Settings.** Public URL (HTTPS only, S-09), backups, retention, password/TOTP/key rotation, update check (off by default), logs, about.
- [x] **P2.10 — Theme, accessibility, budget.** Light/dark theme tokens only, keyboard use, WCAG 2.2 AA; axe audit zero critical; < 300 KB JS gzip.
- [x] ⛓P2.03 **P2.11 — Wizard E2E.** Playwright drives the wizard end to end in demo mode; added to `verify:smoke`.
- [x] ⛓P2.02,P3.02 **P2.12 — Panel MCP tab: tokens.** Authenticated panel endpoints and UI over `mia.mcp.tokens.TokenStore`: create (name, scopes, all/selected projects; token and client snippets shown once), list, revoke; the recent-calls view over `mia.mcp.audit.AuditLog.recent`; wizard step 8 uses the same flow (split from P3.02 and P3.12: the panel API and auth did not exist yet).
- [x] **P2.13 — Manual store-app binding respects one store key per project (U-09).** `ProjectStore.bind()` (`backend/mia/state/projects.py:388`) ignores the `apps` table, so `POST /api/projects/B/bindings` with `selector_type: store_app` for an App Store ID that project A registered is accepted; both bindings exist, Unassigned then reports the part as `conflict` and A loses its store data. Refuse (409) a store_app binding whose key belongs to another project's app, as `add_app()` and `assign_part()` already do; test the cross-project bind is refused and A keeps its scope. Kaynak: P2 faz review.
- [x] **P2.14 — SPA catch-all returns 404 for a path with a NUL byte.** `_inside()` (`backend/mia/panel_api/spa.py:55`) calls `Path.resolve()` on a path containing `\x00`, which raises `ValueError: embedded null byte`; `GET /%00` and `GET /a/%00b` return 500 and log a traceback on the unauthenticated shell. Treat an invalid path as outside the root (404); test both URLs give 404, not 500. Kaynak: P2 faz review.
- [x] **P2.15 — Login rate limit works behind the TLS reverse proxy (S-06, S-09).** The limiter (`backend/mia/panel_api/auth.py:109`) keys on `request.client.host`; behind the reverse proxy S-09 requires, every visitor shares the proxy or Docker gateway IP, so five wrong passwords from anyone lock the owner out for 15 minutes. Add an explicit trusted-proxy setting (uvicorn `--forwarded-allow-ips` or equivalent, off by default) and document it in [panel](../panel/panel.md) and deployment; test that with a trusted proxy two clients get separate buckets and an untrusted `X-Forwarded-For` is ignored. Kaynak: P2 faz review.
- [x] **P2.16 — Sign out of the current browser from the panel.** `panel/src/settings/settings-page.tsx:546` hides Sign out for the current session and nothing in `panel/src` calls `POST /api/auth/logout`, so the owner cannot end their own session on a shared machine (valid up to 12 h idle / 7 d). Add a Sign out control in the panel header that calls logout, clears the cache and goes to `/login`; test it with vitest and axe. Kaynak: P2 faz review.
- [x] ⛓P2.15 **P2.17 — Trusted proxy CIDRs with host bits are normalized (S-06, S-09).** `mia.panel_api.proxy` (`backend/mia/panel_api/proxy.py:30`) validates `MIA_TRUSTED_PROXIES` with `strict=False` but passes the original string on; uvicorn parses networks strictly and treats `172.17.0.1/16` as a literal host, so forwarded addresses and the HTTPS scheme from proxy `172.17.0.1` are silently ignored and five wrong passwords from one forwarded visitor lock out every other visitor. Pass the normalized network (or refuse a host-bit CIDR at startup); test that `172.17.0.1/16` gives separate rate-limit buckets for two forwarded clients. Kaynak: P2 faz review.
- [x] ⛓P2.16 **P2.18 — Sign out recovers from a network failure.** `SignOutButton` (`panel/src/components/sign-out-button.tsx:29`) does not catch a transport error: openapi-fetch rejects with `TypeError` on a connection failure, so `busy` stays true, no error is shown and Sign out stays disabled after connectivity returns. Catch transport errors, show the alert and reset `busy` in `finally`; vitest with a rejecting fetch checks the button is enabled again and the error is shown. Kaynak: P2 faz review.

### Kabul kriterleri
- Playwright: the wizard completes end to end in demo mode.
- Accessibility audit (axe): zero critical findings.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P7 — Link layer and automatic assignment

- **Durum:** DONE
- **Bağımlılık:** P4
- **Amaç:** Cross-source links, automatic campaign → app → project assignment, entity history and as-of queries ([link layer](../data/link-layer.md), [hist layer](../data/hist-layer.md)).

### Tasks
- [x] **P7.01 — link.campaign_app.** Automatic assignment (Google `app_id`, Meta promoted object/store URL, Apple `promotedObjectId` for `APPSTORE_APP` only, TikTok `app_id`), manual override, unsupported types stored as such; panel Unassigned flow. Kritik yol.
- [x] **P7.02 — link.store_app.** Discovery candidates plus manual confirmation in the panel. Kritik yol.
- [x] **P7.03 — Identity links (V-07).** `link.user_alias` and `link.user_identity` from source-reported keys only; test that no probabilistic matching exists. Kritik yol.
- [x] ⛓P7.03 **P7.04 — Attribution claims.** `link.acquisition_episodes` and `link.attribution_claims` (many claims per user, claim sources of [link layer](../data/link-layer.md)); no arbitration. Kritik yol.
- [x] **P7.05 — Entity and configuration history.** `hist.*_versions`, `hist.ad_entity_changes` (change events ∪ snapshot diffs, intervals), `hist.product_prices`, `hist.offerings`, `hist.paywall_config`, `hist.app_builds`. Kritik yol.
- [x] ⛓P7.05 **P7.06 — as_of queries.** `sql_query(as_of=…)` per the SP-07 ADR; `scn_as_of_query` (J-11). Kritik yol.
- [x] ⛓P7.04 **P7.07 — Join recipes.** Catalog join recipes (keys only, no formulas) for revenue ↔ claims ↔ campaigns and the other core questions.
- [x] ⛓P7.07 **P7.08 — scn_agent_troas_data_path (J-04).** An MCP client finds and queries the tables Q-01 needs on demo data and gets provenance.
- [x] ⛓P7.03 **P7.09 — Personal data erasure (V-01 exception).** `mia purge --user-key`: rewrite affected Parquet via identity links, clean derived tables, caches, evidence and logs, suppress-on-restore list, no re-ingest, `meta.retention_log`; `erasure:test` real. Kritik yol.
- [x] ⛓P7.01 **P7.10 — scn_app_registry_mapping (J-03) full path.** Second project reuses account connections; unassigned campaigns land in Unassigned; manual assignment persists.
- [x] ⛓P7.05 **P7.11 — App Store Connect price schedules and builds (KR4).** Pull `app_store_connect/price_schedules` (in-app purchase and subscription price schedules with price points and proceeds) and `app_store_connect/builds` (builds, app store versions, release state) into the streams declared in `mia.warehouse.config_streams` (move them to the connector's `RAW_SCHEMAS`); document the App Manager role the key needs, fixtures and the empty-to-filled `hist.product_prices`/`hist.app_builds` path; repo tag → `repo_commit` when the build names it. Kritik yol.
- [x] ⛓P7.05 **P7.12 — Google Play base plan prices and releases (KR4).** Pull `google_play/base_plan_prices` (monetization API: subscription base plans, offers and one-time products by region) and `google_play/releases` (track releases with version codes); document the Play monetization/release read permission; fixtures; `hist.product_prices`/`hist.app_builds` rows. Kritik yol.
- [x] ⛓P7.05 **P7.13 — RevenueCat offerings (KR4).** Pull `revenuecat/offerings` (offerings, packages, products, metadata, targeting) with the project configuration read permission of the v2 key; fixtures; `hist.offerings` rows. Kritik yol.
- [x] ⛓P7.05 **P7.14 — Superwall and Adapty paywall configuration (KR4).** Find out whether Superwall has a public paywall/placement configuration API (if none, document it as not available like Meta install referrer); pull `adapty/paywall_configs` (placements, paywalls, A/B variants) and, if possible, `superwall/paywall_configs`; fixtures; `hist.paywall_config` rows. Kritik yol.
- [x] ⛓P7.05 **P7.15 — Versions of the remaining core facts.** `hist.<fact>_versions` with `valid_from`/`valid_to`/`retracted_at` (the P7.05 replay pattern, checked against `mia.lake.replacement.resolve`) for every other `core` fact table (store, revenue, MMP, GA4, ad revenue, Apple Ads and Google asset facts) under its declared rule; the open versions equal `core`. Kritik yol.
- [x] ⛓P7.06 **P7.16 — `parse_as_of` rejects out-of-range instants cleanly.** `parse_as_of` (`backend/mia/mcp/sandbox/compiler.py:291`) lets `OverflowError` escape from `moment.astimezone(UTC)` for `as_of="9999-12-31T23:59:59-05:00"` or `"0001-01-01T00:00:00+05:00"`; `ReadService.sql_query` catches only `SandboxRejected`, so the call ends as an unhandled tool exception instead of the clean `as_of must be an ISO 8601 ...` rejection. Catch `OverflowError` (and guard the `strftime` literal at `compiler.py:462` for years below 1000) and raise `SandboxRejected("as_of", _AS_OF_FORMAT)`; test both extreme values give the clean rejection. Kritik yol. Kaynak: KARAR faz review.
- [x] **P7.17 — Erasure matches integer identifier leaves.** Arrow integer leaves are never compared with erased ids in `backend/mia/lake/suppression.py`, so a GA4/BigQuery `user_id` event parameter sent as `int_value` (or any integer id column) is not erased; compare integer leaves under personal-id fields as their decimal text, without matching integer metadata siblings (P7 review rx2 rule); regression test on the GA4 export schema. Kritik yol. Source: P7 late review rx2 (preexisting).

### Kabul kriterleri
- `scn_app_registry_mapping`, `scn_agent_troas_data_path`, `scn_as_of_query` pass.
- V-07 test proves there is no probabilistic matching.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P8 — GitHub integration

- **Durum:** DONE
- **Bağımlılık:** P4
- **Amaç:** Projects are linked to their repos and the agent can read code safely ([github](docs/integrations/github.md)).

### Tasks
- [x] **P8.01 — PAT connection and repo binding.** Account-level fine-grained PAT (several orgs allowed, expiry shown), project ↔ repo binding with monorepo `paths` and role; wizard step 7 offers the same binding (skippable).
- [x] ⛓P8.01 **P8.02 — Repo sync.** `git clone --depth 1 --filter=blob:none` into `/data/repos`, hourly fetch, `sync_request`, optional `repo_log` depth (default 500 commits); git subprocess egress inventoried (S-11).
- [x] ⛓P8.02 **P8.03 — Repo tools (S-04).** `repo_list`, `repo_tree`, `repo_search` (ripgrep), `repo_read`, `repo_log`; path normalization, `..`/symlink escape blocked, deny list, untrusted marking; `repo:test`. Kritik yol.
- [x] ⛓P8.03,P5.02 **P8.04 — scn_funnel_with_repo (J-06).** GA4 fixture + repo fixture: the agent locates the funnel break and answers with file and line references.
- [x] ⛓P8.03 **P8.05 — repo_search reports truncation caused by the per-file match cap.** `run_ripgrep` (`backend/mia/repos/ripgrep.py:90`) passes `--max-count 50`, so a file with more than 50 matching lines stops at 50, ripgrep exits successfully and `more=false`; with `max_results=200` the MCP response says `truncated=false` although matches were omitted (reproduced on the 579-line `read.py` with pattern `^`). Report truncation when a file hits the per-file cap (or raise the cap to the remaining budget); test a file with more matching lines than the cap gives `truncated=true`. Kritik yol. Kaynak: P8 faz review.
- [x] ⛓P8.03 **P8.06 — repo_read preserves or reports clipped long lines.** `_cut_line` (`backend/mia/repos/read.py:445`) drops everything after character 2,000 before budget handling, yet `repo_read` returns `truncated=false`, `notes=[]` and `next_start_line=null`, so a file with one 5,000-character line reaches the agent as an apparently complete read with no way to get the rest. Mark clipped lines (note + `truncated=true`) and give a way to read the remainder; test a 5,000-character line is reported as clipped. Kritik yol. Kaynak: P8 faz review.
- [x] ⛓P8.03 **P8.07 — Decode Git filenames before scope and deny-list checks.** The `repo_log` changed-file parser (`backend/mia/repos/read.py:560`) reads Git's default `--name-only` output, which C-quotes non-ASCII paths, as literal names: for `café/view.dart` and `café/.env` monorepo scope checks drop the legitimate file and the deny list misses the quoted `.env` (it ends with a quote). Use unambiguous framing (`-z` / `core.quotePath=false`) and decode paths before filtering; test both files with a non-ASCII directory. Kritik yol. Kaynak: P8 faz review.
- [x] ⛓P8.03 **P8.08 — Apply the response budget to repo_list.** `repo_list` (`backend/mia/mcp/repo_tools.py:248`) returns every repository row and monorepo path with no budget check, pagination or truncation flag; one repository with 50 paths of ~700 characters gives ~35 KB, above the default 24 KB budget, and more repositories exceed the maximum. Budget the response like the other repo tools (truncation flag + cursor or clipped paths); test an oversized binding set stays within the budget and reports truncation. Kritik yol. Kaynak: P8 faz review.
- [x] ⛓P8.06 **P8.09 — repo_read fits the clipped-line metadata into the response budget.** `repo_read` (`backend/mia/mcp/repo_tools.py:439`) fits the lines to the budget first and adds `clipped_lines` and the explanatory notes afterwards, so a file of 100 ASCII lines of 3,000 characters read with `budget=20000` keeps 29 clipped lines and the response measures 60,769 bytes, above the 60,000-byte maximum. Budget the complete response including the clipping metadata; test that case stays within the budget. Kritik yol. Kaynak: P8 faz review.
- [x] ⛓P8.08 **P8.10 — repo_list keeps a short sync error when the default branch is what overflows.** The row-cutting loop in `repo_list` (`backend/mia/mcp/repo_tools.py:261`) cuts the `error` key before `default_branch`: a first row with a short sync error (`auth failed`) and a 255-astral-character default branch exceeds the room, the error shrinks to `...` with a note saying the sync error was cut, and only then is the branch cut, so the agent loses the actionable error for no reason. Cut `default_branch` first, or cut a key only when cutting it can bring the row under the target; test that case keeps the full error. Kritik yol. Kaynak: P8 faz review.
- [x] ⛓P8.10 **P8.11 — repo_list cuts the default branch only when that can fit the row.** Since P8.10 the row-cutting loop in `repo_list` (`backend/mia/mcp/repo_tools.py:263`) cuts `default_branch` first whenever the row is over the target, without checking that cutting it can fit the row: a row with `default_branch='main'`, a 5,000-character sync error and room 1,500 loses the branch (shrunk to `...`) and the error is cut as well, with both notes. Cut the branch only when it is the larger overflow, or keep it when cutting it cannot make the row fit; test a long sync error with a short branch keeps the branch whole. Kritik yol. Kaynak: P8 faz review.

### Kabul kriterleri
- `repo:test` and `scn_funnel_with_repo` pass.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```
