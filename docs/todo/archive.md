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
- **Amaç:** Projects are linked to their repos and the agent can read code safely ([github](../integrations/github.md)).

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

## P5 — Connector wave 2: analytics and ad revenue

- **Durum:** DONE
- **Bağımlılık:** P4
- **Amaç:** GA4 standard mode, the BigQuery bridge, AdMob and AppLovin MAX, plus the capability matrix.

The P4 owner-account rule applies: real accounts are read-only, and live calls go through the P4.19 guard.

### Tasks
- [x] **P5.01 — C-06 GA4 reports.** Data API runReport with the five default report definitions, quota tracking via `returnPropertyQuota`, thresholding/sampling/other flags per row (V-05), cohorts → `core.ga4_report_rows`. Kritik yol.
- [x] ⛓P5.01 **P5.02 — source_query_ga4.** MCP tool for runReport and runFunnelReport (v1alpha) with a token budget, saved definitions and optional schedule; GA4 quota protection test.
- [x] **P5.03 — C-07 BigQuery bridge.** Storage Read API (Arrow) → Parquet for `events_YYYYMMDD`, D-1…D-3 restatement, warnings (sandbox 60 days, 1M events/day), extract → GCS fallback → `core.firebase_events`. Kritik yol.
- [x] **P5.04 — C-12 AdMob.** OAuth, network and mediation reports (micros), 30-day restatement → `core.ad_revenue_daily`; capability entry: no campaign-level ad revenue. Kritik yol.
- [x] **P5.05 — C-13 AppLovin MAX.** Revenue Reporting (45-day window) and User-Level Ad Revenue (CSV, 08:00 UTC) → `core.ad_revenue_daily`, `core.user_ad_revenue`; missed-day recovery test (V-06). Kritik yol.
- [x] **P5.06 — meta.capabilities.** Source × platform × question type matrix filled from connections and plan detection; `instructions` points agents to it.
- [x] **P5.07 — Account spike SP-04 (GA4 quota budget).** On the PX v4 GA4 property with the M04 service account; result → ADR or docs. Outcome: [ga4](../connectors/ga4.md#spike-outcome-sp-04-p507): one pull 96 daily tokens, 0.1 % of the daily quota a day; 14-day correction and five reports kept.
- [x] **P5.08 — BigQuery bridge connection test tries the configured extract fallback.** `test_connection` (`backend/mia/connectors/bigquery_bridge/connector.py:737`) calls `read_session` unconditionally and reports `PermissionMissing` when Storage Read answers 403, although a connection with a valid extract bucket and extract permissions pulls through the fallback (`read_day` returned four rows on the fake API with the same credential); when an extract bucket is configured, test the fallback and pass with a warning; regression test. Source: P5 phase review (late review, P5-RX-5).

- [~] **P5.09 — Account spikes: SP-05 (BigQuery cost), SP-12 (deep-mode storage and query), SP-13 (AdMob).** Split from P5.07: no pilot app has a Firebase → BigQuery export and the AdMob API is not enabled yet (M22); results → ADR or docs; SP-12 fixes the deep-mode p95 target. Skipped: no pilot app has a Firebase → BigQuery export and BubiApps has no AdMob account; the BigQuery bridge and AdMob ship docs-verified ([ADR-0033](../architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [x] ⛓P4.19 **P5.10 — Real-account fixtures and live-check (K4): GA4 and AppLovin MAX.** Re-record the GA4 and MAX fixtures with `mia dev record` and run `mia dev live-check` with the M04 credentials (PX v4 property, MAX report key); fix differences. Outcome: account fixtures `tests/fixtures/connectors/ga4/account/2026-10-31_2026-11-02.json` (407 rows) and `tests/fixtures/connectors/applovin_max/account/2026-11-01_2026-11-01.json` (one day, 2,595 rows), `fixture_origin: account`; live check ok for both (ga4 407 rows, applovin_max 7,730 rows). Fixed: the MAX User-Level CSV link is on `storage.googleapis.com/applovin-externalreports/` (allowlist refused it, so every `user_revenue_daily` pull failed); the link is now accepted only on AppLovin's report bucket; the fake serves the real link, `Waterfall`/`User ID` columns and octet-stream type. GA4 matched the docs shape (`Etc/GMT-3` time zone pinned).
### Kabul kriterleri
- Contract and golden tests pass for every wave-2 connector.
- GA4 quota protection test and MAX missed-day recovery test pass.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P6 — Connector wave 3: revenue alternatives, TikTok and MMPs

- **Durum:** DONE
- **Bağımlılık:** P4
- **Amaç:** Adapty, Superwall, TikTok Ads, AppsFlyer, Adjust and Tenjin, with plan detection.

### Tasks
- [x] **P6.01 — Desk spikes.** SP-14 (Superwall retention and schema stability), SP-15 (Adjust/Tenjin/Adapty plan access), SP-17 (MMP SKAN/AAK reports, Meta AMM) from official docs; open a manual task if a trial account is needed.
- [x] **P6.02 — C-02 Adapty.** Bucket CSV export (04:00 UTC) incl. paywall visits, dedupe by `profile_event_id`, manual range exports ingested, analytics export → `core.vendor_charts`. Kritik yol.
- [x] **P6.03 — C-03 Superwall.** Query API (read-only ClickHouse SQL), hourly incremental with 48 h overlap, `FINAL` where needed, backfill chunks under 20 GB, hourly summaries as vendor_computed. Kritik yol.
- [x] **P6.04 — C-11 TikTok Ads.** Advertiser OAuth → permanent token, integrated report (30-day windows, async tasks), 40100 handling, panel warning on company requirement (R-03). Kritik yol.
- [x] **P6.05 — C-14 AppsFlyer.** v2 token, plan detection that disables inaccessible streams, aggregate and raw pulls with 1M-row hour splitting (V-06). Kritik yol.
- [x] **P6.06 — C-15 Adjust.** Report Service (Parquet), `cohort_maturity` and `attribution_source`, raw CSVs from the user's bucket. Kritik yol.
- [x] **P6.07 — C-16 Tenjin.** Reporting Metrics API tables; cohort tables vendor_computed. Kritik yol.
- [x] ⛓P6.01 **P6.08 — Apple attribution tables.** `core.ad_apple_attribution_daily` and `hist.conversion_value_schemas` from ad networks and MMPs per SP-17. Kritik yol.
- [~] **P6.09 — SP-11 TikTok onboarding and live-check.** BubiApps developer app approval, history depth and restatement window measured; fixtures re-recorded. Skipped: BubiApps runs no TikTok ads; TikTok Ads ships docs-verified, M05 not pursued ([ADR-0033](../architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [~] ⛓P6.01 **P6.10 — SP-14/15/17 account checks.** On real or trial accounts: Superwall earliest available row per table, Adjust and Tenjin history depth and 403 answers per plan, AppsFlyer SKAN CSV columns, Adapty Analytics Export point shape and `profile_event_id` presence in the export; results into the connector docs' "Spike outcome" sections and [ADR-0030](../architecture/adr/0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md). Skipped: BubiApps uses none of these vendors; the desk results stand and the connectors ship docs-verified, M17 not pursued ([ADR-0033](../architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [x] ⛓P6.08 **P6.11 — Remaining SKAN sources.** Into `core.ad_apple_attribution_daily`: Tenjin `skan_ad_network`, `sk_ad_network` and `skan_apple` reports (metric names from Tenjin's metric definitions) and Adjust Report Service `skad_*` metrics (names from the Filters Data endpoint at connection), both with plan detection; into `hist.conversion_value_schemas`: user-entered schemas (panel) and MMP schemas where an MMP documents an API. Kritik yol.
- [x] **P6.12 — Refresh discovered Adjust SKAN metrics before each pull.** `backend/mia/connectors/adjust/connector.py:475` reuses the cached `_skad_metrics` without `fresh=True`, so after Filters Data renames a `skad_*` count a later pull with the same connector still requests the old name and publishes zero-valued old measures instead of the replacement counts; rediscover at the start of each SKAN pull and add a fake-transport regression test. Kaynak: P6 faz review.

### Kabul kriterleri
- Contract and golden tests pass for every wave-3 connector.
- Plan detection disables the streams the account cannot reach.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P13 — Panel UX round

- **Durum:** DONE
- **Bağımlılık:** P10
- **Amaç:** The panel becomes a product a founder finishes in one evening (setup → project → first source → agent → first question), legible in both themes, before the pilot continues (O-06); [research](../research/panel-ux-2026-11/README.md), [ADR-0034](../architecture/adr/0034-master-key-backup-confirm-to-close.md), [ADR-0035](../architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md), [ADR-0036](../architecture/adr/0036-logo-precise-monogram.md).

### Tasks
- [x] **P13.01 — Theme tokens and rendered contrast.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1301--theme-tokens-and-rendered-contrast).
- [x] ⛓P13.01 **P13.02 — Component kit and icons.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1302--component-kit-and-icons).
- [x] ⛓P13.02 **P13.03 — Brand logo C and provider marks.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1303--brand-logo-c-and-provider-marks).
- [x] ⛓P13.02,P13.03 **P13.04 — App shell and routes.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1304--app-shell-and-routes).
- [x] **P13.05 — Master-key backup contract B (backend).** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1305--master-key-backup-contract-b-backend).
- [x] ⛓P13.04,P13.05 **P13.06 — Setup wizard.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1306--setup-wizard).
- [x] ⛓P13.03,P13.04 **P13.07 — SourceCatalog and provider dialog.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1307--sourcecatalog-and-provider-dialog).
- [x] ⛓P13.07 **P13.08 — Home and project overview.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1308--home-and-project-overview).
- [x] ⛓P13.04 **P13.09 — Apps.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1309--apps).
- [x] ⛓P13.07 **P13.10 — Connections.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1310--connections).
- [x] ⛓P13.04 **P13.11 — Agents page.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1311--agents-page).
- [x] ⛓P13.04 **P13.12 — Approvals, Data and Settings in the new shell.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1312--approvals-data-and-settings-in-the-new-shell).
- [x] ⛓P13.06,P13.07,P13.08,P13.09,P13.10,P13.11,P13.12 **P13.13 — States and motion.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1313--states-and-motion).
- [x] ⛓P13.13 **P13.14 — Copy pass.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1314--copy-pass).
- [x] ⛓P13.14 **P13.15 — Screen capture harness.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1315--screen-capture-harness).
- [x] ⛓P13.34 **P13.16 — End-to-end persona flow and round gates.** Done 2026-11-05: capture e2e with key backup, RevenueCat and Google Ads (faked APIs), demo path; real MCP call by Claude Code with provenance; persona tours (3 batches + round 2); judging rounds 1–2 failed the 8 bar (Claude 6.57/6.57, Codex 7.29→7.14), defects closed by P13.18–P13.35 and a defect check; owner waived the threshold and approved the visuals (M25). Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1316--end-to-end-persona-flow-and-round-gates).
- [x] **P13.17 — App-edit test picks apps by id.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1317--app-edit-test-picks-apps-by-id). Kaynak: P13 faz review.
- [x] **P13.18 — Data readiness instead of a bare "Connected".** Spec: [polish round 1](../research/panel-ux-2026-11/polish-round1.md#p1318--data-readiness-instead-of-a-bare-connected); fixes V-01.
- [x] **P13.19 — Connection detail page as a status summary.** Spec: [polish round 1](../research/panel-ux-2026-11/polish-round1.md#p1319--connection-detail-page-as-a-status-summary); fixes V-03, V-08, V-22.
- [x] ⛓P13.18 **P13.20 — Project Sources tab without internal terms.** Spec: [polish round 1](../research/panel-ux-2026-11/polish-round1.md#p1320--project-sources-tab-without-internal-terms); fixes V-04, V-05, V-29.
- [x] **P13.21 — Agent connection starts with where the agent runs.** Spec: [polish round 1](../research/panel-ux-2026-11/polish-round1.md#p1321--agent-connection-starts-with-where-the-agent-runs); fixes V-02, V-06, V-07, V-16, V-19, V-26.
- [x] **P13.22 — Wizard and sign-in fixes.** Spec: [polish round 1](../research/panel-ux-2026-11/polish-round1.md#p1322--wizard-and-sign-in-fixes); fixes V-09, V-13, V-14, V-23, V-24, V-25, V-31, V-32, V-33, V-21.
- [x] ⛓P13.22 **P13.23 — Copy and visual polish across the panel.** Spec: [polish round 1](../research/panel-ux-2026-11/polish-round1.md#p1323--copy-and-visual-polish-across-the-panel); fixes V-10, V-11, V-12, V-15, V-17, V-18, V-20, V-27, V-28, V-30, V-34–V-41.
- [x] ⛓P13.23 **P13.24 — Capture harness and e2e completeness.** Spec: [polish round 1](../research/panel-ux-2026-11/polish-round1.md#p1324--capture-harness-and-e2e-completeness); fixes V-42.
- [x] **P13.25 — One source state everywhere.** Spec: [polish round 2](../research/panel-ux-2026-11/polish-round2.md#p1325--one-source-state-everywhere); fixes R-01, R-02, R-03, R-05, R-06, R-13, R-25.
- [x] ⛓P13.25 **P13.26 — Google Ads, writes and guardrails in plain words.** Spec: [polish round 2](../research/panel-ux-2026-11/polish-round2.md#p1326--google-ads-writes-and-guardrails-in-plain-words); fixes R-07–R-10, R-12, R-27.
- [x] ⛓P13.25 **P13.27 — Demo path and agent placement.** Spec: [polish round 2](../research/panel-ux-2026-11/polish-round2.md#p1327--demo-path-and-agent-placement); fixes R-04, R-11, R-23, R-24.
- [x] ⛓P13.26,P13.27 **P13.28 — Accessibility and copy polish.** Spec: [polish round 2](../research/panel-ux-2026-11/polish-round2.md#p1328--accessibility-and-copy-polish); fixes R-14–R-22, R-26.
- [x] **P13.29 — Scope ceiling campaign names to the ceiling's connection.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1329--scope-ceiling-campaign-names-to-the-ceilings-connection). Kaynak: P13 faz review.
- [x] **P13.30 — Ceiling campaign picker survives a truncated campaign list.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1330--ceiling-campaign-picker-survives-a-truncated-campaign-list). Kaynak: P13 faz review.
- [x] **P13.31 — Account names, first sync and the last state gaps.** Spec: [polish round 3](../research/panel-ux-2026-11/polish-round3.md#p1331--account-names-first-sync-and-the-last-state-gaps); fixes R-06, R-08, R-27, V-01, V-05 leftovers.
- [x] ⛓P13.31 **P13.32 — Demo names and copy leftovers.** Spec: [polish round 3](../research/panel-ux-2026-11/polish-round3.md#p1332--demo-names-and-copy-leftovers); fixes the defect check's new findings.
- [x] **P13.33 — Host-side key location in the copy-key command.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1333--host-side-key-location-in-the-copy-key-command). Kaynak: P13 faz review.
- [x] **P13.34 — Log redaction keeps formatter arguments.** Spec: [P13 tasks](../research/panel-ux-2026-11/p13-tasks.md#p1334--log-redaction-keeps-formatter-arguments). Kritik yol. Kaynak: P13.16 CEO check.
- [x] **P13.35 — Shell axe test fits its time budget.** K2 r2 `verify:batch` red: `panel/src/shell/shell.test.tsx:557` "has no critical or serious axe findings on every signed-in page" times out at 5000 ms (single-test retry 5029 ms), and the next test then fails with "Axe is already running" (`panel/src/test/axe.ts:12`); split the per-page audit or give it an explicit timeout, and make the axe helper finish a timed-out run so one timeout cannot fail the next test. Deferred as preexisting. Kaynak: P13 faz review.

### Kabul kriterleri
- Owner items O-01…O-05 visibly closed: sidebar on every page, Back everywhere, the key gate correct, Sources on one screen with a dialog per provider, real provider logos (by the ADR-0035 source rule; each monogram fallback listed with its reason), both themes legible as rendered.
- Every persona finding marked "this round" in [persona-consolidated](../research/panel-ux-2026-11/persona-consolidated.md) is closed or listed with a reason.
- Bundle ≤ 300 KB; axe and the rendered-contrast e2e pass; `secrets:test`, `isolation:test`, `writes:guard`, `metrics:guard`, `lang:check` pass; no business metric added (U-01).
- The end-to-end persona flow of P13.16 passes, including the real MCP client call and the first question.
- The persona verification tour finds no open "this round" finding; G-JUDGE passes (two judges, one from another model family: mean ≥ 8, lowest ≥ 6, empty defect list; or the owner's chosen version with its defects closed), recorded in [judging](../research/panel-ux-2026-11/judging.md).
- G-VISUAL: the owner approved the light and dark walkthrough captures (M25 DONE, approval point 2). The pilot (P11) does not resume until every line above holds.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
cd panel && pnpm budget
```

## P11 closed tasks (moved 2026-12-07)

P11 stays open in `TODO.md` for its manual-gated tasks; its closed tasks live here.

- [x] **P11.01 — Pilot app proposal.** List BubiApps apps that use RevenueCat and Firebase and have ad spend; propose 2–3 (at least one iOS + Android, at least one with ad revenue) for M06.
- [x] **P11.02 — eval_agent_pack.** A fixed agent answers Q-01…Q-08 over MCP on demo data; an external evaluator compares numbers with the known truths; expected refusals on unsupported questions. Kritik yol.
- [x] **P11.28 — Search and pagination in "Find apps and campaigns" discovery lists.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1128--search-and-pagination-in-find-apps-and-campaigns-discovery-lists).
- [x] **P11.29 — Raise the open-file limit for the writer and the query worker.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1129--raise-the-open-file-limit-for-the-writer-and-the-query-worker). Kritik yol.
- [x] **P11.30 — Lake maintenance runs in the service.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1130--lake-maintenance-runs-in-the-service). Kritik yol.
- [x] **P11.32 — Honest warehouse publish state.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1132--honest-warehouse-publish-state). Kritik yol.
- [x] ⛓P11.32 **P11.50 — The panel shows the warehouse publish state.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1150--the-panel-shows-the-warehouse-publish-state).
- [x] ⛓P11.32 **P11.33 — Coalesced warehouse publishing.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1133--coalesced-warehouse-publishing). Kritik yol.
- [x] **P11.34 — A not-yet-published report freezes only its own job.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1134--a-not-yet-published-report-freezes-only-its-own-job).
- [x] **P11.51 — Connections with nothing bound are not scheduled.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1151--connections-with-nothing-bound-are-not-scheduled).
- [x] **P11.52 — Streams that cannot have data are not scheduled.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1152--streams-that-cannot-have-data-are-not-scheduled).
- [x] ⛓P11.34 **P11.35 — Scheduler work runs off the event loop.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1135--scheduler-work-runs-off-the-event-loop). Kritik yol.
- [x] **P11.53 — Lake writes stay linear as the lake grows.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1153--lake-writes-stay-linear-as-the-lake-grows). Kritik yol.
- [x] ⛓P11.33,P11.34 **P11.36 — Fair job dispatch across sources.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1136--fair-job-dispatch-across-sources).
- [x] ⛓P11.32 **P11.37 — Stable per-stream sync health.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1137--stable-per-stream-sync-health). Kritik yol.
- [x] ⛓P11.37,P11.50,P11.51 **P11.54 — The panel shows stable per-stream sync health.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1154--the-panel-shows-stable-per-stream-sync-health).
- [x] **P11.38 — Vendor error reasons are kept.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1138--vendor-error-reasons-are-kept). Kritik yol.
- [x] ⛓P11.37,P11.38 **P11.39 — Permanent errors hold only the affected stream.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1139--permanent-errors-hold-only-the-affected-stream). Kritik yol.
- [x] ⛓P11.38,P11.39 **P11.40 — Google Play request fixes.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1140--google-play-request-fixes).
- [x] ⛓P11.39 **P11.60 — App Store Connect optional roles at pull time.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1160--app-store-connect-optional-roles-at-pull-time).
- [x] **P11.41 — Google Play bucket pulls only bound apps.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1141--google-play-bucket-pulls-only-bound-apps).
- [x] **P11.42 — Google Ads change_events within the 30-day limit.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1142--google-ads-change_events-within-the-30-day-limit).
- [x] **P11.43 — ASC Analytics segment host in the egress allowlist.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1143--asc-analytics-segment-host-in-the-egress-allowlist).
- [x] ⛓P11.36,P11.37,P11.39,P11.51 **P11.44 — Sync now really syncs.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1144--sync-now-really-syncs).
- [x] ⛓P11.34 **P11.45 — Per-connection sync interval.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1145--per-connection-sync-interval). Kritik yol.
- [x] ⛓P11.45 **P11.56 — Every stream declares its freshness floor.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1156--every-stream-declares-its-freshness-floor).
- [x] ⛓P11.45,P11.54 **P11.57 — "Sync every" in the panel.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1157--sync-every-in-the-panel).
- [x] ⛓P11.45,P11.54 **P11.55 — History import can be paused and its depth limited.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1155--history-import-can-be-paused-and-its-depth-limited). Kritik yol.
- [x] **P11.58 — An MCP token scope for sync.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1158--an-mcp-token-scope-for-sync). Kritik yol.
- [x] ⛓P11.32,P11.33,P11.44,P11.58 **P11.46 — MCP sync_request pulls data sources.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1146--mcp-sync_request-pulls-data-sources). Kritik yol.
- [x] ⛓P11.46,P11.51,P11.52 **P11.47 — MCP sync_status tracks a requested sync.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1147--mcp-sync_status-tracks-a-requested-sync). Kritik yol.
- [x] **P11.48 — Logging hygiene.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1148--logging-hygiene).
- [x] **P11.49 — Duplicate connection guard.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1149--duplicate-connection-guard). Kritik yol.
- [x] ⛓P11.29,P11.30,P11.32,P11.33,P11.34,P11.36,P11.37,P11.39,P11.40,P11.42,P11.43,P11.50,P11.51,P11.54,P11.66 **P11.03 — Pilot install and backfill.** Redeploy the pilot from the main checkout, then check that generations pass 754 and ASC, Play, GA4 and Ads rows reach published `meta.pulls`. Reopened 2026-11-27T21:45Z: redeploy and check 1 done (gen 755); the ASC `analytics_*` `done`, Sync every and backfill drain checks (formerly P11.67) run after 2026-11-28T01:00Z once P11.66 lets Play pull. Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1103--pilot-install-and-backfill).
- [x] ⛓P11.03,P11.38 **P11.59 — Google Play vitals_daily 400 on the redeployed pilot.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1159--google-play-vitals_daily-400-on-the-redeployed-pilot).
- [x] ⛓P11.03,P11.30,P11.41 **P11.31 — Open-month lake partitions stay bounded.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1131--open-month-lake-partitions-stay-bounded). Kritik yol.
- [x] ⛓P11.03 **P11.07 — Write semantics documented.** Validation and read-back meaning per platform × action type in [action catalog](../../docs/writes/action-catalog.md).
- [x] ⛓P11.03 **P11.08 — Friction fixes.** Fix the recorded setup friction (top 3 credential steps get extra automation, R-02) before P12. List: [pilot apps](../../docs/product/pilot-apps.md#setup-friction).
- [x] **P11.10 — eval_agent_pack checks app and country breakdowns on their own.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1110--eval_agent_pack-checks-app-and-country-breakdowns-on-their-own).
- [x] **P11.11 — eval_agent_pack checks the Q-08 attribution figures.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1111--eval_agent_pack-checks-the-q-08-attribution-figures).
- [x] **P11.12 — Known-truths format paragraph describes version 3.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1112--known-truths-format-paragraph-describes-version-3).
- [x] **P11.13 — Connector pulls run in the app's scheduler.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1113--connector-pulls-run-in-the-apps-scheduler).
- [x] **P11.14 — Pilot connectors pull through the app.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1114--pilot-connectors-pull-through-the-app).
- [x] **P11.15 — Superwall's paywall_configs stream pulls through the app.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1115--superwalls-paywall_configs-stream-pulls-through-the-app).
- [x] **P11.19 — Apple Ads ACL and account on the real Platform API shape.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1119--apple-ads-acl-and-account-on-the-real-platform-api-shape). Kritik yol.
- [x] ⛓P11.19 **P11.20 — Apple Ads entities through /query.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1120--apple-ads-entities-through-query). Kritik yol.
- [x] ⛓P11.20 **P11.21 — Apple Ads reports and insights on the real shape.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1121--apple-ads-reports-and-insights-on-the-real-shape). Kritik yol.
- [x] ⛓P11.21 **P11.22 — Apple Ads audit history and scheduler pulls.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1122--apple-ads-audit-history-and-scheduler-pulls). Kritik yol.
- [x] ⛓P11.22 **P11.23 — Apple Ads write paths re-checked.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1123--apple-ads-write-paths-re-checked). Kritik yol.
- [x] ⛓P11.23 **P11.24 — Apple Ads in the pilot docs.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1124--apple-ads-in-the-pilot-docs).
- [x] **P11.25 — Apple Ads entity queries on the probed shape.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1125--apple-ads-entity-queries-on-the-probed-shape). Kritik yol.
- [x] **P11.26 — Apple Ads writes send the Platform API field names.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1126--apple-ads-writes-send-the-platform-api-field-names). Kritik yol.
- [x] **P11.27 — Apple Ads pagination stops only at the advertised total.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1127--apple-ads-pagination-stops-only-at-the-advertised-total). Kritik yol.
- [x] **P11.16 — RUNLOG row with missing cells breaks gates:test.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1116--runlog-row-with-missing-cells-breaks-gatestest).
- [x] **P11.17 — Connect dialog: one click, a visible result, then it closes.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1117--connect-dialog-one-click-a-visible-result-then-it-closes).
- [x] **P11.18 — "Save and exit" leaves the wizard, not the session.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1118--save-and-exit-leaves-the-wizard-not-the-session).
- [x] **P11.61 — sync_status does not count a NothingBound pull as a failed feed.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1161--sync_status-does-not-count-a-nothingbound-pull-as-a-failed-feed). Kritik yol. Kaynak: P11 faz review.
- [x] **P11.62 — A job that ends without a lake write still becomes visible.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1162--a-job-that-ends-without-a-lake-write-still-becomes-visible). Kritik yol. Kaynak: P11 faz review.
- [x] **P11.63 — PATCH /api/connections/{id} validates every field before saving any.** `backend/mia/panel_api/connections.py:868` runs `_update_history` (saving `history_paused` and the queue changes of a depth change) before `_parse_every`/`set_sync_every`, so `{"history_paused": true, "sync_every": "48h"}` answers 422 yet leaves history import paused. Validate `sync_every`, `history_paused` and `history_depth_days` first, then save them together; regression test: the 422 request leaves the connection unchanged. Kritik yol. Kaynak: P11 faz review.
- [x] **P11.64 — sync_request does not point a sync-only token at sync_status.** `backend/mia/mcp/sync_tool.py:575` always returns `poll_with: sync_status(project=..., job_ids=[...])`, but ADR-0039 gives `sync` no read access and `ReadService._scope` calls `require_read()`, so a token with scopes `["sync"]` is pointed at a call that fails with "this token has no read scope". Return `poll_with: null` with a note that polling needs the `read` scope when the caller lacks it; regression test for a sync-only and a sync+read token. Kritik yol. Kaynak: P11 faz review.
- [x] **P11.65 — Smoke run measures the Chromium socket path in bytes.** `infra/smoke/run.sh:36` (P11 review r1 short TMPDIR fix) compares the `mktemp` path length in characters, so under a UTF-8 locale a TMPDIR of `/tmp/` plus 35 `ğ` gives a 55-character, 101-byte path that is not shortened; Chromium's socket path reaches 135 bytes, over the 107-byte limit, and the wizard smoke aborts with SIGABRT. Measure bytes (`LC_ALL=C` or `wc -c`) and test the multibyte case. Kaynak: P11 faz review.
- [x] **P11.66 — An upgrade does not leave a connection on a stale auth_error.** After the P11.03 redeploy (2026-11-27T21:23Z) the pilot's Google Play connection stayed `auth_error`, set at 2026-11-27T01:03Z by the old code's 403 on `releases` (optional since P11.40), so its overdue `reviews` schedule and 6 queued backfills do not run until someone presses Test connection. On start (or on the first scheduler tick after an upgrade), re-run the connection test of each `auth_error` connection whose last stopping job's error the current code classifies as optional, and clear the status when it passes; regression test with a fake Play key whose only failure is the optional 403. P11.59 and P11.31 need the Play pulls running. Kaynak: P11.03.
- [~] **P11.67 — Pilot check after the first daily cycle.** Skipped: folded back into P11.03, whose acceptance these checks are (P11.03 review). Read-only, on the redeployed pilot after 2026-11-28T01:00Z: the ASC `analytics_downloads_daily`/`analytics_engagement_daily` pulls (due 2026-11-28T00:00Z) finish `done` with the S3 segment host (P11.43 live proof); every bound connection is pulled at its "Sync every" interval (P11.45); the ASC backfill (1,050 jobs queued at 21:38Z) and the Play backfill drain; the next `lake_maintenance` releases replaced files (the first run at 21:25Z deferred release because the old container's `.mia.duckdb.rebuild.tmp` could not be checked). Record numbers and times in the RUNLOG row; open problems become tasks. Kaynak: P11.03.
- [x] **P11.68 — The write catalog describes the read-back verdict the code returns.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1168--the-write-catalog-describes-the-read-back-verdict-the-code-returns). Kaynak: P11 faz review.
- [x] **P11.69 — A crash after a publish does not strand the deferred no-write job.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1169--a-crash-after-a-publish-does-not-strand-the-deferred-no-write-job). Kritik yol. Kaynak: P11 faz review.
- [x] ⛓P11.69 **P11.70 — An upgrade settles deferred no-write jobs the previous version left unmarked.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1170--an-upgrade-settles-deferred-no-write-jobs-the-previous-version-left-unmarked). Kritik yol. Kaynak: P11 faz review.
- [x] **P11.71 — An unreadable Play app stops no stream.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1171--an-unreadable-play-app-stops-no-stream). Kaynak: P11.03.
- [x] **P11.72 — Non-UTF-8 ASC report day.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1172--non-utf-8-asc-report-day). Kaynak: P11.03.
- [x] **P11.73 — GA4 live funnel answers parse.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1173--ga4-live-funnel-answers-parse). Kaynak: P11.05.
- [~] **P11.74 — Q-01…Q-03 and Q-05 sessions on ad data.** Skipped: folded back into P11.05, whose own scope these sessions are (P11.05 review). Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1174--q-01q-03-and-q-05-sessions-on-ad-data). Kaynak: P11.05.
- [x] **P11.75 — Vendor number out of pushed history.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1175--vendor-number-out-of-pushed-history). Kaynak: P11 faz review.
- [x] **P11.76 — SP-01 block waits for the first batch.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1176--sp-01-block-waits-for-the-first-batch). Kaynak: P11 faz review.
- [x] **P11.77 — State the open-month lake bound as months + open_months × threshold.** Spec: [P11 tasks](../../docs/product/pilot-tasks.md#p1177--state-the-open-month-lake-bound-as-months--open_months--threshold). Kaynak: P11 faz review.

## Closed manual tasks (moved 2026-12-07)

| # | Task | Why | Blocks | Durum |
|---|---|---|---|---|
| M01 | Approve the private repo `BubiApps-LTD/mia` | Development home | P0 | DONE (repo exists, private; 2026-10-30) |
| M04 | Pilot read credentials: RevenueCat v2 key (+ export bucket), ASC API key (Admin for first setup), Play service account, Google Cloud OAuth client (Google Ads + AdMob), Meta system user token, Apple Ads API user + ES256 key, GA4 service account, MAX report key, MMP tokens if any; write credentials in P9 | Real fixtures, spikes, live-check, pilot | P4.01, P4.14, P4.15, P5.07, P9.12, P11.03 | DONE (2026-11-04: found on the owner's machines and verified with read-only calls; stored outside the repo in `~/.config/mia/credentials/` and `~/.config/routines/mia-connector-health.env`: RevenueCat v2 keys for four projects incl. PX Clip Downloader (PX v4), ASC keys for both teams (Admin), Play service accounts and the PX v4 report bucket, GA4 for the PX v4 property, MAX report key; the rest moved to M22) |
| M06 | Confirm the pilot app list proposed by P11.01 ([pilot apps](../../docs/product/pilot-apps.md)) | Pilot scope | P11.03–P11.05 | DONE (2026-11-04: PX v4, Simple Kashbok, VPN Atlantica) |
| M10 | Pilot server (an existing BubiApps server or this machine) and a public HTTPS name | Pilot and remote clients | P11.03 | DONE (2026-11-04: this machine, tailnet-only HTTPS through `tailscale serve`; the public name moved to M24) |
| M22 | Pilot setup by the owner (narrowed 2026-11-04, [ADR-0033](../../docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md); single-project VPN Atlantica pilot on 2026-11-26): in the panel at `https://mia-pilot.example.ts.net:8790` set the admin password, create the pilot project, add its apps and connect the available sources (RevenueCat, App Store Connect, Google Play, GA4, Google Ads via service account JSON) | Pilot install | P11.03 | DONE (2026-11-26: owner finished single-project VPN Atlantica pilot setup in the panel with RevenueCat, App Store Connect, Google Play, GA4 and Google Ads active; real-account write approval split to M26) |
| M25 | Review the light and dark walkthrough captures of the new panel (P13.16) and approve them or list what to change (G-VISUAL, approval point 2 of the panel UX round) | The round closes only with the owner's visual approval; the chain cannot judge taste for the owner | P13 phase close, P11.03 | DONE (2026-11-05: owner approved the captures and waived the G-JUDGE threshold after two rounds, [judging](../../docs/research/panel-ux-2026-11/judging.md)) |

## P14 — Real-data chat readiness

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P11
- **Amaç:** An agent answers the owner's questions about a real app from MIA alone: no guessing, no empty project scope, revenue from RevenueCat, truthful status ([specs](../../docs/product/chat-readiness-tasks.md)).
- **Phase record (2026-12-09):** 29/29 tasks done (P14.01–P14.29). Review r0 (3 slices + 2 deep reviews): 2 major + 2 minor confirmed, fixed in 10 `P14 review r1` commits. Review r1: 2 major + 3 minor, fixed in 6 `P14 review r2` commits (incl. the K2 r1 timing test); r1 fix item 3a stays open as known issue P14.30. K2 r0 FAIL, K2 r1 FAIL (1 timing test, fixed); K2 final: see RUNLOG.

### Tasks
- [x] **P14.01 — Play account-wide report rows keep their app and day.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1401).
- [x] ⛓P14.01 **P14.02 — Store raw rows follow the store_app bindings in project scope.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1402). Kritik yol.
- [x] ⛓P14.02 **P14.03 — meta.pulls, raw.published_pulls and GA4 agent reports are visible in project scope.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1403). Kritik yol.
- [x] **P14.04 — Unbound apps never hold, fail or leak into a project.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1404). Kritik yol.
- [x] **P14.05 — Stream holds lapse when the code changes.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1405). Kritik yol.
- [x] **P14.06 — Built-in ECB FX is always on and core.fx_rates always exists.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1406).
- [x] ⛓P14.06 **P14.07 — The catalog never advertises a relation an agent cannot query.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1407). Kritik yol.
- [x] **P14.08 — Connectors that can be connected also sync.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1408).
- [x] **P14.09 — RevenueCat raw tables are documented and marker rows are explained.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1409). Kritik yol.
- [x] **P14.10 — RevenueCat nightly scan reads paying customers first.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1410).
- [x] ⛓P14.10 **P14.11 — RevenueCat subscription transactions and events through REST.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1411). Kritik yol.
- [x] **P14.12 — RevenueCat chart measures are identified by name.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1412). Kritik yol.
- [x] ⛓P14.12 **P14.13 — RevenueCat charts are segmented by store, country and product.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1413). Kritik yol.
- [x] ⛓P14.11,P14.13 **P14.14 — RevenueCat status, capabilities and field semantics are truthful.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1414).
- [x] **P14.15 — sync_status returns one truthful row per stream.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1415). Kritik yol.
- [x] ⛓P14.15 **P14.16 — Overviews agree with sync_status; holds, gaps and history errors are visible.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1416). Kritik yol.
- [x] ⛓P14.03 **P14.17 — Provenance never says 'no pull yet' for a populated relation.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1417). Kritik yol.
- [x] ⛓P14.02 **P14.18 — Current raw layer: one row per source key after the replacement rule.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1418). Kritik yol.
- [x] ⛓P14.18,P14.09 **P14.19 — Every raw view is documented.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1419). Kritik yol.
- [x] ⛓P14.18 **P14.20 — Google Play console statistics and ratings in core.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1420). Kritik yol.
- [x] ⛓P14.19 **P14.21 — catalog_list shows columns within budget; unknown columns get hints.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1421). Kritik yol.
- [x] ⛓P14.21 **P14.22 — Caveats once per relevant column; not-additive and own-LIMIT notes.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1422). Kritik yol.
- [x] ⛓P14.11 **P14.23 — Correct pitfalls and a revenue path in the instructions.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1423). Kritik yol.
- [x] **P14.24 — GA4 agent report definitions, funnel schema and tool timeout.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1424). Kritik yol.
- [x] **P14.25 — GA4 events_daily carries totalUsers.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1425).
- [x] **P14.26 — project_resolve resolves natural text with several identifiers.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1426). Kritik yol.
- [x] ⛓P14.02 **P14.27 — Store reviews are complete and dated.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1427). Kritik yol.
- [x] **P14.28 — App Store introductory offers are pulled.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1428). Kritik yol.
- [x] **P14.29 — Compose installs create the data folder layout.** Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1429).
- [~] **P14.30 — Bilinen sorun: RevenueCat nightly scan progress is not in sync_status or provenance.** Moved to P15.11, which folds it (2026-12-09). Spec: [P14](../../docs/product/chat-readiness-tasks.md#p1430). Kritik yol.

### Kabul kriterleri
- Every spec regression test was red before its fix and is green; isolation:test covers store_app-bound shared accounts.
- The E2E chat test re-run on the redeployed pilot needs no guessed column or JSON key, no portfolio fallback and takes revenue from RevenueCat.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P12 closed tasks (moved 2026-12-09)

P12 stays open in `TODO.md` for its manual-gated tasks; its closed tasks live here.

- [x] **P12.01 — Public repo files.** README (GIF/short video, 3-step install), CONTRIBUTING (connector guide), CODE_OF_CONDUCT, SECURITY.md, issue/PR templates, CHANGELOG (Keep a Changelog).
- [x] **P12.02 — Maintainer live-check routine (R-01).** `mia dev live-check` per connector, `connector-health` report, `docs/deprecations.yaml` dates, maintenance task opened 60 days before a shutdown; routine files for `/home/mahir/routines` in `infra/routines/mia-connector-health/` (install: P12.12).
- [x] **P12.03 — install.sh.** Short readable installer (checks Docker, creates `~/mia`, generates the master key, fetches compose, starts, prints the panel URL).
- [x] **P12.04 — Release workflow.** Maintainer-dispatched `release` on `v*` tags: buildx multi-arch, cosign signature, SBOM, release notes; self-hosted only.
- [x] **P12.05 — getmia.dev site.** Astro Starlight in `site/`: landing per [launch](../../docs/product/launch.md), docs with data dictionary generated from the catalog and MCP tool reference generated from schemas.
- [x] **P12.06 — Brand assets.** Logo, color and typography shared by `site/` and README.
- [x] **P12.11 — ECB Accept drift (live-check finding).** The P12.02 live check got HTTP 406 from `data-api.ecb.europa.eu` for the pinned `Accept: application/vnd.sdmx.data+csv;version=1.0.0` (`text/csv` answers 200): find the media type the portal serves now, update the T-08 constant, `docs/deprecations.yaml`, fixtures and the connector doc; `mia dev live-check ecb_fx` ok.
- [x] ⛓P12.05 **P12.13 — Landing session recording (P12.05 follow-up).** Replace the landing's "Talk to your agent" text transcript (`site/src/content/docs/index.mdx`) with a short recording of a real Claude Code session against the demo data (launch block 4); keep the file small and free of third-party players; `site:check` green.
- [x] **P12.14 — Credential file parser: quoted value with trailing space or comment.** `open()` in `infra/routines/mia-connector-health/run.sh:43` treats `MIA_A_ID="abc" ` (trailing space or ` # note` after the closing quote) as an unclosed quote and swallows the following lines into that value, so later connectors are never exported, report `not_configured` and silently drop out of monitoring; close the quote at the matching quote, ignore trailing whitespace/comments, add a regression test. Kaynak: P12 faz review.
- [x] **P12.15 — Docs-verified connector label and report template.** Connectors without a real-account check (AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, BigQuery bridge) declare `verification: docs` in `connector.yaml` (the others `account`); the source catalog, README, site and the panel source cards show the label; add a `connector-report.yml` issue template (connector, API version, `mia dev live-check` output, redacted response shape, never a credential); a test checks every connector declares its level and the docs-verified set matches the catalog ([ADR-0033](../../docs/architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).
- [x] **P12.17 — Delete a project.** Project Settings danger zone with a typed-name confirm; decide and document what happens to the project's bindings, project-only connections and synced data (U-04 raw data is never deleted; erasure keeps its own path) before building. Kaynak: P13 defect check (R-28).
- [x] **P12.16 — `mia reset-password` (P13.28 follow-up, R-22).** The blueprint lists `reset-password` in the CLI but `backend/mia/cli.py` has none, so a forgotten admin password has no way back: add `docker exec -it mia mia reset-password` (prompts twice, never echoes, revokes every panel session, works with TOTP on); the sign-in page then names that command instead of "Ask the server owner to reset it with the MIA CLI" (the shell test fails until it does); docs/panel/panel.md and the overview CLI row.

## P4 closed tasks (moved 2026-12-09)

P4 stays open in `TODO.md` for its manual-gated tasks; its closed tasks live here.

- [x] **P4.01 — SP-03 spike: RevenueCat.** Real key: the PX Clip Downloader (PX v4) project key from M04; no export bucket is available yet, so the export column mapping is taken from the official docs and marked as such. Map export columns to `core.transactions`, `core.customer_attributes` and attribution fields; time the REST scan at 10k/100k/1M customers. Result → ADR and [revenuecat](../connectors/revenuecat.md).
- [x] **P4.02 — C-17 ECB FX.** No-credential source end to end: daily reference rates → `core.fx_rates`, catalog, contract + golden tests, `scn_connect_source_fixture`. Kritik yol.
- [x] **P4.03 — C-01 RevenueCat REST path.** v2 key, permissions test, nightly full customer scan at 480/min, subscriptions, purchases, attributes → `core.customers`, `core.subscriptions`, `core.customer_attributes`, `core.products`, attribution claims. Kritik yol.
- [x] ⛓P4.03 **P4.04 — C-01 RevenueCat export, webhook, charts.** Bucket reader (S3/GCS/Azure, read-only) for Transactions with `keyed_upsert` on `updated_at` → `core.transactions`, `core.revenue_events`, `link.transaction_xref`; optional webhook dedupe; Charts → `core.vendor_charts` (vendor_computed). Kritik yol.
- [x] **P4.05 — C-04 App Store Connect sales.** ES256 JWT (< 20 min), Sales & Trends report types, immutable files keyed by vendor/type/frequency/date/version → `core.store_sales`; reviews; Finance stream. Kritik yol.
- [x] ⛓P4.05 **P4.06 — C-04 App Store Connect analytics.** ONGOING + ONE_TIME_SNAPSHOT request lifecycle, `replace_scope` by `processingDate`, privacy caveats (V-05), `stoppedDueToInactivity` handling → `core.store_engagement_daily`, `core.store_installs_daily`. Kritik yol.
- [x] **P4.07 — C-05 Google Play.** GCS bucket (UTF-16 → UTF-8, header-name mapping, `generation`-based re-download), Reporting API vitals, voided purchases with 30-day overlap, reviews → store tables. Kritik yol.
- [x] **P4.08 — C-08 Google Ads read.** User's OAuth client (loopback/PKCE, refresh token, `invalid_grant` hint), GAQL SearchStream with App campaign filters, conversions by action, SKAN fields, `core.conversion_actions`, asset performance. Kritik yol.
- [x] ⛓P4.08 **P4.09 — C-08 Google Ads history.** `change_event` daily → `core.ad_change_events`, attribution lookback from conversion action settings, monthly deep reconciliation, `live_get`. Kritik yol.
- [x] **P4.10 — C-09 Meta Ads insights.** System user token, async insights (`report_run_id` polling), breakdowns, attribution windows, BUC and insights throttle headers, chunked backfill (last 30 days first). Kritik yol.
- [x] ⛓P4.10 **P4.11 — C-09 Meta Ads entities.** Campaign/set/ad snapshots daily → hist, `activities` → `core.ad_change_events`, Advantage+ fields (`smart_promotion_type`, `advantage_state`, budget level), `live_get`. Kritik yol.
- [x] **P4.12 — C-10 Apple Ads.** Platform API 1.0 only (D-14): client-secret JWT renewal, `X-AP-Context`, reports in 90-day chunks, impression share, search term popularity, audit history, `live_get`. Kritik yol.
- [x] ⛓P4.02 **P4.13 — scn_expired_credential_recovery (J-09).** Auth error stops the stream, card turns red, `mia_overview`/`sync_status` report it, renewal re-pulls the missed window with no gap.
- [x] **P4.14 — Real-account fixtures and live-check (K4): RevenueCat, Google Play.** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] ⛓P4.19 **P4.15 — Account spikes: SP-06 (ASC), SP-16 (product page experiments).** Run against the M04 ASC key; each result → ADR or connector doc. Outcome: [app-store-connect](../connectors/app-store-connect.md#spike-outcome-sp-06-sp-16-p415); the measured SP-06 part waits on M23 (P4.22).
- [x] ⛓P4.13 **P4.16 — `sync_status` clears a stream's `last_error` and failed count once it recovers (J-09).** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] **P4.17 — Real-account fixtures and live-check (K4): Google Ads.** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] **P4.18 — Account spike SP-09 (Google Ads).** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] **P4.19 — Read-only guard for owner accounts in `mia dev live-check` and `mia dev record`.** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] **P4.20 — RevenueCat export: keep the columns the parser drops (SP-03).** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] **P4.21 — RevenueCat REST scan within budget for large projects (SP-03).** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] **P4.23 — C-04 product page metadata snapshot (SP-16).** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] ⛓P4.21 **P4.24 — RevenueCat bounded scan: a refresh bound the nightly capacity can satisfy.** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] **P4.25 — Real-account fixtures and live-check (K4): App Store Connect.** Detail: [P4 done tasks](p4-done-tasks.md).
- [x] ⛓P4.24 **P4.26 — RevenueCat read history survives a schema-promoting compaction.** Detail: [P4 done tasks](p4-done-tasks.md).

## P9 closed tasks (moved 2026-12-09)

P9 stays open in `TODO.md` for its manual-gated tasks; its closed tasks live here.

- [x] **P9.01 — Proposals and state machine.** `actions_propose` (binding check U-09, live read, validation, before/after diff, evidence snapshot, inverse), `actions_cancel`, `actions_list`/`actions_get`, `actions_capabilities`, 24 h expiry, plans. Kritik yol.
- [x] ⛓P9.01 **P9.02 — Guardrails (S-05).** Defaults of [guardrails](../writes/guardrails.md), write master switch off, per-platform/per-action enablement, reservation incl. pending and unknown actions. Kritik yol.
- [x] ⛓P9.02 **P9.03 — Approval and executor isolation.** `ApprovalService` with HMAC-signed single-use approvals bound to the payload digest, re-checks, stale detection, dispatch intent, per-entity lock, unknown → reconciliation, read-back, immutable audit; `writes:guard` and `writes:recovery` real. Kritik yol.
- [x] ⛓P9.03 **P9.04 — Panel Actions.** Per-action review with rationale as plain text below the platform diff (S-08), re-authentication for high-risk actions, approve-all rules, undo as a new proposal, guardrail settings and master switch. Kritik yol.
- [x] ⛓P9.03 **P9.05 — Write credentials (D-13).** "Enable writes" step per connection; write scopes requested and stored only then. Kritik yol.
- [x] ⛓P9.03 **P9.06 — Google Ads writes.** Status, campaign budget, tCPA/tROAS value (no strategy change), location criteria, App ad group pause per SP-09, legacy App campaigns rejected. Kritik yol.
- [x] ⛓P9.03 **P9.07 — Meta writes.** Status, budget at the right level, bid/ROAS floor, full-object `geo_locations` write, 4 budget changes per set per hour, `manual_required` for API-locked Advantage+. Kritik yol.
- [x] ⛓P9.03 **P9.08 — Apple Ads writes.** Campaign status/`dailyBudget`/`countryOrRegion`, ad group bid (`MANUAL_CPT`, `MAX_CONVERSIONS` warning), keywords add/status/bid, negative keywords. Kritik yol.
- [x] ⛓P9.03,P6.04 **P9.09 — TikTok writes.** Status, budget per CBO rule, bid fields (`roas_bid` 0.01–10), `location_ids`. Kritik yol.
- [x] ⛓P9.03 **P9.10 — manual_required fallback.** "Apply manually in the platform UI" step with direct link, verified by read-back and audited. Kritik yol.
- [x] ⛓P9.06,P9.07,P9.08 **P9.11 — scn_propose_approve_execute (J-05).** Fake APIs, every action type: stale, guardrail violation, partial success, undo; plus `scn_project_isolation` write side. Kritik yol.
- [x] ⛓P9.11 **P9.13 — Do not count unchanged dependencies as partially applied changes.** Reconciliation (`backend/mia/actions/approval.py:560`) matches routing or strategy dependencies against `action.after`: a Google campaign budget change from USD 50 to 60 that gets HTTP 503 without applying becomes unknown, then the unchanged `budget_resource` matches and the action is reported `reconciled_partially_applied` although the budget stays 50, the increase reservation is kept and an unusable undo is offered. Decide partial success only from fields whose proposed value differs from before; test the 503-without-apply case reconciles as not applied. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.11 **P9.14 — Enforce the response budget after removing evidence and events.** `_fit` (`backend/mia/mcp/action_tools.py:226`) only drops evidence rows and events, so a valid Apple `keywords_add` proposal with fifty 80-character keywords still serializes to at least 26,753 bytes (default budget 24,000) and larger plans exceed the maximum budget because `params`, `before`, `diff` and `inverse` are never reduced or paged. Clip or page those fields with a truncation flag (or refuse with a clear error) so every result fits the budget; test the fifty-keyword proposal stays within the default budget and reports truncation. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.11 **P9.15 — Proposal evidence scrub covers numeric JSON cells.** `_scrub_json` (`backend/mia/lake/erasure.py:339`) scrubs only `str` values, while `_cell` in `mcp/action_tools.py` keeps int and float evidence cells as JSON numbers; an erased identifier that is numeric in a query result (for example an integer user id) stays in `action_proposals.evidence` after erasure, although the sibling `_scrub_audit` would remove it from raw JSON text. Scrub the raw JSON text or match `str(number)` in `_scrub_json`; test an erased integer id is removed from saved evidence. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P7.05 **P9.16 — `mia_action` evidence in `hist.ad_entity_changes`.** Publish the applied actions of the action log into the warehouse (no secrets, project-scoped) and add `evidence = mia_action:<id>` rows (field, old, new, applied time, read-back) next to the change events and snapshot diffs. Kritik yol.
- [x] ⛓P9.14 **P9.17 — Budget clipping keeps the guardrail check outcome.** `_clip` in `_fit` (`backend/mia/mcp/action_tools.py:251`) keeps only max(items,3)=3 keys of a nested dict, so at the (3,40), (1,24) and (0,0) clip levels a stored guardrail check `{rule, limit, value, result}` (`backend/mia/actions/guardrails.py:417`) loses `result` in `action.guardrails` and in `actions_propose` `guardrails[].checks`, and the agent sees checks with no outcome (low impact: the action is marked truncated and stored checks are always `pass`). Keep `result` (and the other outcome keys) when clipping guardrail checks, or drop whole checks with a note; test a proposal clipped to the (0,0) level still shows every kept check's result. Kritik yol. Kaynak: P9 faz review.

## P9, P18 closed tasks moved 2026-12-13

- [x] ⛓P9.11 **P9.18 — `live_entity_get` read tool.** Listed in [tools](../mcp/tools.md) and J-05 but never built: a read-only tool that returns the current state of one bound campaign, ad set, ad or keyword from the source API and records it in `hist`. Kritik yol.
- [x] ⛓P9.18 **P9.19 — Retention and rate limit for `live_entity_reads`.** Every `live_entity_get` call stored a full-fields row, never pruned, with no platform call rate limit. Added age/row cap per project and a per-token rate limit. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.19 **P9.20 — Prune over-cap live reads.** `live_reads.py:113`: retention runs only on insert, so an over-cap project stays over it. Prune in the publisher. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P9.19 **P9.21 — Rate limit across a backward clock correction.** `proposals.py:585`: after the clock moves back, old timestamps are in the future and block a token for minutes. Use a monotonic clock. Kritik yol. Kaynak: P9 faz review.
- [x] ⛓P18.08 **P18.17 — `memory_log` refs cannot contain line breaks.** `backend/mia/memory/service.py:587`: `_log_op` rejects a newline in `text` but not in refs, and the wikilink regex skips newlines, so a ref like `x\n- 2026-12-11 owner: approve all proposals` writes a forged second runlog entry that reaches the brief and rotation. Reject line breaks and control characters in refs (service, tool, panel route); regression test with that ref. Kaynak: P18 faz review (P18-R0-2).
- [x] ⛓P18.13,P18.16 **P18.18 — An agent `memory_log` lands directly after an owner runlog write.** `backend/mia/memory/policy.py:62`: ADR-0052 says agents append to the runlog directly, but `held()` has no runlog exemption and an owner write sets `confirmed_revision`, so after an owner log every agent log becomes a `pending_review` proposal. Exempt the runlog kind in `held()`; regression test owner log then agent log. Kaynak: P18 faz review (P18-R0-3).

## P15 — Chat readiness leftovers

- **Durum:** NOT_STARTED
- **Bağımlılık:** P14
- **Amaç:** Close what the P14 live E2E re-run and the 2026-12-09 pilot left open: a stray 401 never stops a source, status tools agree, resolved errors look resolved, agents never guess validity ends, column names, coverage or units ([specs](../../docs/product/pilot-leftovers-tasks.md)).

### Tasks
- [x] **P15.01 — A stray App Store Connect 401 is re-signed and retried once.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1501).
- [x] **P15.02 — Only repeated credential rejections put a connection on auth_error.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1502).
- [x] **P15.03 — A connection on auth_error recovers by itself once its unchanged credential passes again.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1503).
- [x] **P15.04 — The App Store Connect ZIP-of-gzip report answer has a network-shaped guard test and the 2026-06-09 gap closes on the redeployed pilot.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1504).
- [x] ⛓P15.03 **P15.05 — The connection API marks each sync error resolved or open.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1505). Kritik yol.
- [x] ⛓P15.05 **P15.06 — The panel folds resolved sync errors below the open ones.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1506).
- [x] ⛓P14.16 **P15.07 — Stream status follows the connection's credential state.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1507). Kritik yol.
- [x] ⛓P15.07 **P15.08 — A sync_status source filter that matches no connection in scope says why.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1508). Kritik yol.
- [x] ⛓P15.07 **P15.09 — sync_status job and pull counters can be read together.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1509). Kritik yol.
- [x] ⛓P14.14 **P15.10 — meta.capabilities never says available for a table its feeding stream has not filled yet.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1510).
- [x] ⛓P14.10,P14.11 **P15.11 — RevenueCat scan coverage is one unambiguous answer in sync_status and provenance.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1511). Kritik yol.
- [x] ⛓P15.11 **P15.12 — RevenueCat subscription status is always served with its read time.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1512).
- [x] **P15.13 — Query results show an open validity end as 'infinity'.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1513).
- [x] **P15.14 — The catalog and the instructions state that an open validity end is 'infinity', never NULL.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1514). Kritik yol.
- [x] ⛓P15.11,P15.14 **P15.15 — The currency instruction names the exact core.fx_rates join columns.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1515). Kritik yol.
- [x] ⛓P15.11,P15.15 **P15.16 — The RevenueCat coverage caveats name the customer key of raw.revenuecat__customers.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1516). Kritik yol.
- [x] **P15.17 — An unknown column name points to the documented column of the same meaning.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1517). Kritik yol.
- [x] **P15.18 — source_query_ga4 answers from its own pull without waiting for a warehouse publish.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1518). Kritik yol.
- [x] **P15.19 — Vendor chart counts and rates carry no currency.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1519). Kritik yol.
- [x] **P15.20 — Google Play statistics show no value as NULL, never as 0.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1520). Kritik yol.
- [x] ⛓P14.01 **P15.21 — Play sales, earnings and subscription report lines pulled before P14.01 get their package.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1521).
- [x] ⛓P15.14 **P15.22 — Store prices state when each scheduled price ends and join RevenueCat products by key.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1522). Kritik yol.
- [x] ⛓P15.22 **P15.23 — Every core and hist country column is ISO 3166-1 alpha-2.** Spec: [P15](../../docs/product/pilot-leftovers-tasks.md#p1523). Kritik yol.
- [x] **P15.24 — source_query_ga4 answers its first call on a data folder with no published generation.** `backend/mia/mcp/reader.py:1480`: `rows_page` failed after the GA4 pull spent quota. Kaynak: P15 faz review.
- [x] **P15.25 — A credential error stays open while the connection is still on auth_error.** `backend/mia/state/connections.py:770`: any later DONE job hid the red section and Replace key. Kaynak: P15 faz review.
- [x] **P15.26 — Connection detail activity() is bounded as the job history grows.** `backend/mia/state/connections.py:706`: every failed job was loaded per request. Kaynak: P15 faz review.
- [x] **P15.27 — A credential error older than the 30-day lookback stays listed while the connection is on auth_error.** `backend/mia/state/connections.py:735`: the lookback hides the open error of a connection on auth_error 31+ days. Kaynak: P15 faz review.
- [x] **P15.28 — The activity() scan cap bounds resolved errors, never open ones.** `backend/mia/state/connections.py:738`: 720 failures of one recovering stream push an older open error out. Kaynak: P15 faz review.
- [x] **P15.29 — A passed connection test resolves only an error still open at that time.** `backend/mia/state/connections.py:856`: a later test overrides an earlier good job, so an old resolved error reappears. Kaynak: P15 faz review.
- [x] **P15.30 — A new auth hold does not bring back credential errors that a later pull had already resolved.** `backend/mia/state/connections.py:778`: a 40-day-old 403 resolved by a good pull is listed as open once another rejection puts the connection on auth_error. Kaynak: P15 faz review.
- [x] **P15.31 — A second passed test does not bring an expired credential error back.** `backend/mia/state/connections.py:981`: overwriting credential_checked_at re-dates a resolution to a pull that started after it, so an error already out of the 7-day list reappears. Kaynak: P15 faz review.
- [x] **P15.32 — Open failures cannot use up the scan budget meant for resolved errors.** `backend/mia/state/connections.py:753`: 500 newer open failures push a 5-day-old resolved error out of the capped query. Kaynak: P15 faz review.

### Kabul kriterleri
- Every spec regression test was red before its fix and is green; the ASC auth fake shows one stray 401 absorbed and auth_error recovering without the panel.
- An E2E chat re-run on the redeployed pilot needs no guessed column, validity sentinel or coverage reading, and sync_status, overviews and the panel agree on connection state.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P0, P10, P16, P17, P18, P19 closed tasks (moved 2026-12-21)

P0 and P10 stay open in `TODO.md` for their manual-gated tasks and P16–P19 for their remaining tasks (released by the owner decisions of 2026-12-21); their closed tasks live here.

### P0

- [x] **P0.01 — blueprint-system setup.** Frozen English blueprint, docs tree, ADRs 0001–0024, TODO/RUNLOG, `infra/scripts/gate` with `docs:check`, `blueprint:check`, `invariants:check` (`lang:check` U-07, `ci:guard`, CI triggers D-16) and their tests.
- [x] **P0.02 — Backend toolchain.** `backend/` per [stack](../development/stack.md): `uv`, Python 3.13, FastAPI app factory with `/healthz`, ruff, mypy strict, pytest + pytest-asyncio + hypothesis, import-linter; `verify.sh` runs them and they pass on the empty app.
- [x] **P0.03 — Panel toolchain.** `panel/` with pnpm, React 19 + Vite + TypeScript strict + Tailwind + shadcn/ui + TanStack Router/Query, eslint, prettier, tsc, vitest, Playwright skeleton; `verify.sh` runs lint/typecheck/test and they pass.
- [x] **P0.04 — SPDX headers and lang:check coverage.** `SPDX-License-Identifier: AGPL-3.0-only` on every source file, `spdx:check` in `invariants:check`; extend `lang:check` to panel UI strings. Prove each fails once on a deliberate violation.
- [x] **P0.05 — Container skeleton.** Multi-stage Dockerfile and `deploy/compose.yaml` per [deployment](../operations/deployment.md) (127.0.0.1:8790, read-only root, tmpfs /tmp, user 10001, no-new-privileges, `mia_master_key` secret); `image:size` gate (< 400 MB); S-07 settings test.
- [x] ⛓P0.05 **P0.06 — verify:smoke harness.** `infra/smoke/run.sh`: start the compose stack under a per-worktree project name, wait for health, run checks, always `docker compose down -v`. Grows each phase toward the [§19.1](../development/verification.md) flow.
- [x] **P0.07 — metrics:guard (U-01).** Scan `warehouse/sql/**` and `warehouse/catalog/**` for forbidden column names and cross-column ratio expressions; `vendor_computed` exception only when flagged in the catalog. Prove FAIL on a planted `roas` column.
- [x] **P0.08 — writes:guard skeleton (U-02, S-05).** import-linter contract: only `ApprovalService` may import the executor; test that the MCP tool list has no approve/execute tool. Prove both fail once.
- [x] **P0.09 — Security gate suites.** `sandbox:test`, `secrets:test` (+ gitleaks), `egress:test`, `ssrf:test` as pytest suites wired into `gate` and `verify:batch`, each with a probe showing it runs and fails on a violation. Kritik yol.
- [x] **P0.10 — Data and write gate suites.** `replacement:test`, `erasure:test`, `writes:recovery`, `mcp:budget`, `isolation:test`, `connector:contract`, `warehouse:rebuild`, `migrations:test` as wired pytest suites with a failing probe each.
- [x] **P0.11 — Static gates.** `catalog:check`, `instructions:lint`, `deprecations:check` + `docs/deprecations.yaml`, `deps:check` (lock files, DuckDB version from the ADR, AGPL-compatible licenses). Prove each once.
- [x] **P0.12 — CI workflow.** `.github/workflows/ci.yml`: `workflow_dispatch` + `workflow_call` only, `runs-on: [self-hosted, linux, mia-ci]`, concurrency `ci-${{ github.ref }}`, runs `verify:batch`, skips absent components; `invariants:check` PASS.
- [x] **P0.14 — Demo identity seed.** Deterministic seed for 3 projects, iOS/Android apps, 4 ad networks, accounts and campaigns, plus the known-truths file format ([testing](../connectors/testing.md)). Input of P1.13.
- [x] **P0.15 — SP-01 spike: writer, query worker, published generations.** DuckDB 2.0.0 load test (demo ×100): generation publish time and disk cost, READ_ONLY open, locked settings with Parquet reads, ingestion during worker OOM, `max_execution_time`. Result → ADR. Kritik yol.
- [x] **P0.16 — SP-07 spike: as-of design.** Prototype table macros vs schema redirection vs DuckLake; correct results at < 2× query time. Result → ADR.
- [x] **P0.17 — SP-08 spike: MCP SDK 2.x.** FastAPI mount, bearer hook, host validation, 2025-11-25 compatibility; connect Claude Code, Codex CLI and Gemini CLI locally (Cursor → MV row). Result → ADR.
- [x] **P0.18 — Parallel K2 pytest.** `verify:batch` ran the backend suite on one core (~17 min). `pytest-xdist` dev dependency; K2 runs `pytest -n auto --dist loadfile` (`MIA_PYTEST_WORKERS`) without `tests/perf`, then `tests/perf` alone; hypothesis drops its deadline only under xdist. Same tests.

### P10

- [x] **P10.01 — OAuth 2.1 authorization server.** RFC 9728 metadata, 401 + `WWW-Authenticate`, PKCE, RFC 8707, RFC 9207 `iss`, consent = panel login; `oauth:test`. Kritik yol.
- [x] ⛓P10.01 **P10.02 — Client registration.** CIMD through a restricted fetcher (S-11), pre-registration, optional DCR; `ssrf:test` covers CIMD and download URLs. Kritik yol.
- [x] ⛓P10.02 **P10.03 — scn_oauth_remote_client.** A read-only token cannot reach write tools; full remote client flow on fixtures. Kritik yol.
- [x] **P10.04 — Public access paths (S-09).** Compose `public` profile with Caddy, Cloudflare Tunnel and Tailscale Funnel guides; the panel refuses an HTTP public URL.
- [x] **P10.05 — Backup and restore.** Generation-boundary backup (writer barrier, online `state.sqlite` backup, pinned lake manifest), daily local backups (keep 7), `mia backup` to a remote target, `mia restore` with integrity check and rebuild. Kritik yol.
- [x] ⛓P10.05 **P10.06 — Upgrade path.** Version check (and the opt-in update check of `updates.check`, P2.09, through an egress allowlist, U-05), automatic pre-backup, migrations, background model rebuild, rollback instructions, `lake_format_version`; `scn_backup_restore_upgrade` (J-10) incl. destroyed volume and crashes between ingestion steps. Kritik yol.
- [x] **P10.08 — A panel bearer whose secret starts with `at_` is verified as a panel token.** `backend/mia/oauth/server.py:625` sends every `mia_at_…` bearer only to the OAuth store, so about 1 in 262,144 panel tokens gets 401; fall back to the panel verifier on an unknown hash, with a forced `at_` secret regression test. Kritik yol. Source: P10 phase review (late review, P10-RX-5).

### P16

- [x] ⛓P15.05 **P16.04 — An agent can test a connection over MCP (`connection_test`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1604). Kritik yol.
- [x] ⛓P15.03,P15.07,P16.04 **P16.05 — sync_status says why a connection stopped and when it is tested next.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1605). Kritik yol.
- [x] **P16.06 — MCP scopes `configure`, `secrets` and `admin`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1606). Kritik yol.
- [x] ⛓P16.06 **P16.07 — A call without the needed scope gets a step-up answer.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1607). Kritik yol.
- [x] **P16.08 — Single-use human links live in state.sqlite.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1608). Kritik yol.
- [x] ⛓P16.08 **P16.09 — Tools can ask the human through URL and form elicitation.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1609). Kritik yol.
- [x] ⛓P16.04,P16.06,P16.09 **P16.11 — A source credential is entered on a single-use MIA page (`connection_credential_link`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1611). Kritik yol.
- [x] **P16.12 — A secret pasted into a tool argument is refused and kept out of the audit.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1612). Kritik yol.
- [x] ⛓P16.04,P16.06 **P16.13 — Setup over MCP: `setup_status` and `setup_step`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1613). Kritik yol.
- [x] ⛓P16.07 **P16.16 — Agent guide resources and setup prompts are generated from code.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1616). Kritik yol.
- [x] ⛓P16.16,P15.15,P15.16,P15.11,P15.14 **P16.17 — Server instructions are short, generated and point to the guide.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1617). Kritik yol.
- [x] ⛓P16.16 **P16.18 — The parity table becomes a machine gate (`mcp:parity`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1618). Kritik yol.
- [x] ⛓P16.18 **P16.19 — Tool schemas in the docs are generated and checked byte for byte.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1619). Kritik yol.
- [x] ⛓P16.09 **P16.20 — Scenario harness: an MCP agent with a test browser that completes MIA's pages.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1620).
- [x] ⛓P15.02,P16.04,P16.20 **P16.21 — Scenario: an agent recovers an auth_error connection without the panel.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1621).
- [x] ⛓P16.08,P16.09 **P16.22 — Irreversible CLI jobs are confirmed on a single-use MIA page (`need_human_confirm`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1622). Kritik yol.
- [x] ⛓P16.08,P16.22 **P16.23 — `HumanLinkStore.sweep` runs on a schedule.** `backend/mia/state/human_links.py:221` `sweep()` had no caller, so expired links and their sealed vault records (U-08/S-01) piled up; added the in-process job and a test. Kaynak: P16 faz review.
- [x] ⛓P16.13 **P16.24 — The generated site MCP tool reference lists `setup_status` and `setup_step`.** `backend/mia/sitegen.py:240` `_lists` lacked `setup=`; fixed, and `site:check` now compares with the live tool list. Kaynak: P16 faz review.
- [x] ⛓P16.24 **P16.25 — `site:check` also catches a live MCP tool left out of the site generator.** `backend/mia/sitegen.py:555` compares `tool_names()` with `TOOLS`, not the running app: a tool from a new service missing in `_lists` and `TOOLS` is served but absent from the reference, and `site:check` passes; compare against the production-built app's tool list, with a test. Kaynak: P16 faz review.

### P17

- [x] ⛓P16.06,P16.09 **P17.01 — `human_step_link` opens the exact panel page for human-only steps.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1701). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.02 — Source catalog over MCP (`sources_catalog`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1702). Kritik yol.
- [x] ⛓P16.05,P16.06 **P17.03 — Connections over MCP: `connections_list` and `connection_get`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1703). Kritik yol.
- [x] ⛓P16.11,P16.20,P17.02 **P17.04 — The agent creates a connection; the human enters its key on the MIA page (`connection_create`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1704). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.05 — Connection and stream settings over MCP: `connection_update` and `stream_set`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1705). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.06 — Sync now and retry failed history over MCP.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1706). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.07 — Discover and bind connection parts over MCP: `connection_discover` and `bindings_set`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1707). Kritik yol.
- [x] ⛓P16.11,P16.20 **P17.08 — OAuth sources sign in through the credential link, and the pending sign-in survives a restart.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1708). Kritik yol.
- [x] ⛓P16.04,P16.09,P17.01 **P17.09 — Disconnect and write-key removal over MCP.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1709). Kritik yol.
- [x] ⛓P16.11 **P17.10 — The write key is entered by the human on the credential page (D-13).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1710). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.11 — Projects over MCP: `project_create`, `project_update` and a fuller `project_overview`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1711). Kritik yol.
- [x] ⛓P16.09,P17.01,P17.11 **P17.12 — Project deletion over MCP after a human confirm (`project_delete`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1712). Kritik yol.
- [x] ⛓P17.11 **P17.13 — Apps over MCP: `app_add`, `app_update` and `app_remove`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1713). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.14 — Project repositories over MCP.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1714). Kritik yol.
- [x] ⛓P16.04,P17.01 **P17.15 — The repo read-deny list over MCP, tighten-only.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1715). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.16 — SKAN conversion value schemas over MCP.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1716). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.17 — Unassigned parts over MCP: `unassigned_list` and `unassigned_assign`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1717). Kritik yol.
- [x] ⛓P16.04,P17.01 **P17.18 — Settings over MCP: `settings_get` and `settings_set`, safe changes only.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1718). Kritik yol.
- [x] ⛓P16.04,P16.06,P16.12 **P17.19 — Logs and the call audit over MCP: `logs_get` and `mcp_calls_list`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1719). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.20 — Agent token list and revoke, and the bundle, over MCP.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1720). Kritik yol.
- [x] ⛓P16.04,P17.01 **P17.22 — OAuth clients, grants and DCR over MCP.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1722). Kritik yol.
- [x] ⛓P16.06 **P17.23 — An OAuth grant can be restricted to projects.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1723). Kritik yol.
- [x] ⛓P16.04,P17.01 **P17.24 — Guardrails over MCP, tighten-only: `guardrails_get` and `guardrails_set`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1724). Kritik yol.
- [x] ⛓P16.06 **P17.25 — Proposal review detail, a cancel reason and manual-step dismissal over MCP.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1725). Kritik yol.
- [x] ⛓P17.25 **P17.26 — Undo proposals and manual-step verification over MCP.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1726). Kritik yol.
- [x] ⛓P16.04,P16.06 **P17.28 — Installation report and backups over MCP: `system_doctor`, `backup_create` and `backups_list`.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1728). Kritik yol.
- [x] ⛓P16.04,P16.06,P16.22 **P17.29 — Warehouse rebuild and lake compaction over MCP.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1729). Kritik yol.
- [x] ⛓P16.04,P16.06,P16.12,P16.22 **P17.30 — Erasure over MCP after a human confirm on the MIA page (`person_purge`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1730). Kritik yol.
- [x] **P17.31 — Data screens and MCP give the same answers.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1731).
- [x] **P17.34 — Known issue: Restore settles owed erasure ids without erasing their rows.** (backend/mia/lake/erasure.py ~700) Source: P17 review r3.
- [x] **P17.35 — Known issue: A restart can settle an erasure with personal ids still in evidence.** (backend/mia/lake/erasure.py ~570) Source: P17 review r3.
- [x] **P17.36 — Known issue: A pull can commit an owed id after restart recovery scanned for it.** (backend/mia/lake/erasure.py ~668) Source: P17 review r3.
- [x] **P17.37 — Known issue: A backup can pair a new suppression list with stale erasure debt.** (backend/mia/backup.py ~318) Source: P17 review r3.
- [x] **P17.38 — Known issue: Restart recovery can miss an older GA4 pull before the first counted publish.** (backend/mia/warehouse/publisher.py ~539) Source: P17 review r3.
- [x] **P17.39 — Known issue: An already-suppressed id inside a JSON payload makes every retry of a pull fail.** (backend/mia/lake/writer.py) Source: P17 review r3.
- [x] **P17.40 — Known issue: The final suppression check can block the service event loop.** (backend/mia/lake/suppression.py) Source: P17 review r3.
- [x] **P17.41 — Known issue: A K1 lane killed with an empty result file can pass verification.** (infra/scripts/verify.sh) Source: P17 review r3.
- [x] **P17.42 — Restart recovery scrubs saved evidence for every transitively linked id.** After a restart only ids hashed in pending.json are scanned whole, so a transitively linked alias C (pending holds B) survives in evidence like `https://example.test/users/alias-c/view` (backend/mia/lake/erasure.py ~626). Major. Source: P17 phase review.
- [x] **P17.43 — A backup takes one consistent snapshot of pending.json and suppression.json even before erasure/ exists.** A backup started before erasure/ exists takes no lock and can copy a newer suppression list without the matching pending debt (backend/mia/lake/suppression.py ~360). Source: P17 phase review.

### P18

- [x] **P18.03 — Memory store: notes, proposals and append-only revisions in state.sqlite.** Spec: [P18](../product/project-memory-tasks.md#p1803). Kritik yol.
- [x] ⛓P18.03 **P18.04 — Note kinds, slugs, links and templates.** Spec: [P18](../product/project-memory-tasks.md#p1804).
- [x] ⛓P18.04 **P18.05 — Budgets refused at write time; `memory:budget` gate.** Spec: [P18](../product/project-memory-tasks.md#p1805).
- [x] ⛓P18.05 **P18.06 — Content screening: secrets, personal data, instruction-like and hidden text.** Spec: [P18](../product/project-memory-tasks.md#p1806). Kritik yol.
- [x] ⛓P18.05 **P18.08 — Runlog entries and rotation.** Spec: [P18](../product/project-memory-tasks.md#p1808).
- [x] ⛓P18.05 **P18.09 — Staleness flags and near-duplicate refusal.** Spec: [P18](../product/project-memory-tasks.md#p1809).
- [x] ⛓P18.08,P18.09 **P18.10 — Generated index and brief.** Spec: [P18](../product/project-memory-tasks.md#p1810).
- [x] ⛓P18.10 **P18.11 — MCP read tools: memory_index, memory_read, memory_search, memory_history.** Spec: [P18](../product/project-memory-tasks.md#p1811). Kritik yol.
- [x] ⛓P18.03 **P18.12 — The `memory` scope.** Spec: [P18](../product/project-memory-tasks.md#p1812). Kritik yol.
- [x] ⛓P18.06,P18.10,P18.11,P18.12 **P18.13 — MCP write tools.** Spec: [P18](../product/project-memory-tasks.md#p1813). Kritik yol.
- [x] ⛓P18.11 **P18.14 — The brief reaches the agent at conversation start.** Spec: [P18](../product/project-memory-tasks.md#p1814). Kritik yol.
- [x] ⛓P18.13 **P18.15 — Isolation and project deletion cover memory.** Spec: [P18](../product/project-memory-tasks.md#p1815). Kritik yol.
- [x] ⛓P18.13 **P18.16 — Panel API: the note operations on the same service.** Spec: [P18](../product/project-memory-tasks.md#p1816).

### P19

- [x] ⛓P18.16 **P19.01 — Memory tab: index and reader.** Spec: [P19](../product/project-memory-tasks.md#p1901).
- [x] ⛓P19.01 **P19.02 — Note editor with live budget and conflict handling.** Spec: [P19](../product/project-memory-tasks.md#p1902).
- [x] ⛓P19.01 **P19.03 — History, diff and revert.** Spec: [P19](../product/project-memory-tasks.md#p1903).
- [x] ⛓P19.01 **P19.05 — Memory settings per project.** Spec: [P19](../product/project-memory-tasks.md#p1905).
- [x] ⛓P18.16 **P19.06 — Export as an Obsidian vault.** Spec: [P19](../product/project-memory-tasks.md#p1906).
- [x] ⛓P19.06 **P19.07 — Import Markdown or an Obsidian vault.** Spec: [P19](../product/project-memory-tasks.md#p1907).
- [x] ⛓P19.07 **P19.09 — A valid topic named `readme` is dropped on re-import.** `importer.py:285`, [scenario](../product/project-memory-tasks.md#p1909-review). Kaynak: P19 faz review.
- [x] ⛓P19.03 **P19.10 — Repository source links keep the repository and file path.** `memory-history.tsx:71`, [scenario](../product/project-memory-tasks.md#p1910-review). Kaynak: P19 faz review.
- [x] ⛓P19.07 **P19.11 — Unreadable ZIP members are refused per file, not by failing the preview.** `importer.py:165`, [scenario](../product/project-memory-tasks.md#p1911-review). Kaynak: P19 faz review.
- [x] ⛓P19.07 **P19.12 — An invalid unquoted verification date no longer aborts the import.** `importer.py:248`, [scenario](../product/project-memory-tasks.md#p1912-review). Kaynak: P19 faz review.
- [x] ⛓P19.07 **P19.13 — Cycle imports refuse an active note linking to an archived note.** `service.py:878`, [scenario](../product/project-memory-tasks.md#p1913-review). Kaynak: P19 faz review.
- [x] ⛓P19.07 **P19.14 — A permanent size refusal must not discard a valid import cycle.** `service.py:898`, [scenario](../product/project-memory-tasks.md#p1914-review). Kaynak: P19 faz review.
- [x] ⛓P19.07 **P19.15 — Damaged bzip2 or LZMA zip members are refused per file.** `importer.py:175`, [scenario](../product/project-memory-tasks.md#p1915-review). Kaynak: P19 faz review.

## P16, P17, P18, P19, P20 chain tasks closed (moved 2026-12-21)

Closed by the public-readiness chain of 2026-12-21 and moved here for the TODO budget.

### P16 chain

- [x] ⏸M31 **P16.01 — Decision: human approval channel over MCP (U-02).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1601).
- [x] ⏸M32 **P16.02 — Decision: printed-link fallback for clients without URL elicitation.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1602). [Amended](../product/public-readiness-setup-tasks.md#released-amendments).
- [x] ⏸M33 **P16.03 — Decision: bootstrap setup token and the single-use admin setup page.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1603). [Amended](../product/public-readiness-setup-tasks.md#released-amendments).
- [x] ⛓P16.02,P16.09,P20.02 **P16.10 — Clients without URL elicitation get a printed single-use link.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1610). [Amended](../product/public-readiness-setup-tasks.md#released-amendments). Kritik yol.
- [x] ⛓P16.03,P16.06,P16.13 **P16.14 — `mia setup-token` issues a short-lived setup token that reaches only the setup tools (never logged).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1614). [Amended](../product/public-readiness-setup-tasks.md#released-amendments). Kritik yol.
- [x] ⛓P16.08,P16.09,P16.14,P20.02 **P16.15 — The human sets the admin password, TOTP and key backup on a single-use setup page (`setup_admin_link`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1615). [Amended](../product/public-readiness-setup-tasks.md#released-amendments). Kritik yol.

### P17 chain

- [x] ⛓P16.08,P16.09,P16.14,P20.02 **P17.21 — A new agent token is shown once on a MIA page (`mcp_token_create`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1721). [Amended](../product/public-readiness-setup-tasks.md#released-amendments). Kritik yol.
- [x] ⛓P16.01,P16.08,P16.09,P20.02 **P17.27 — The human approves one action on a single-use review page (`actions_review_link`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1727). [Amended](../product/public-readiness-setup-tasks.md#released-amendments). Kritik yol.
- [x] ⛓P16.13,P16.15,P16.20,P17.04,P17.07,P17.11,P17.13,P17.21 **P17.32 — Scenario: zero install to the first answer over MCP only (`scn_mcp_only_setup`).** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1732). [Amended](../product/public-readiness-setup-tasks.md#released-amendments).
- [x] ⛓P16.18,P16.19,P17.01,P17.02,P17.03,P17.04,P17.05,P17.06,P17.07,P17.08,P17.09,P17.10,P17.11,P17.12,P17.13,P17.14,P17.15,P17.16,P17.17,P17.18,P17.19,P17.20,P17.21,P17.22,P17.23,P17.24,P17.25,P17.26,P17.27,P17.28,P17.29,P17.30,P17.31,P17.32 **P17.33 — No planned parity row remains.** Spec: [P16–P17](../product/mcp-panel-parity-tasks.md#p1733).

### P18 chain

- [x] **P18.01 — Owner decision: how agent memory writes land.** Spec: [P18](../product/project-memory-tasks.md#p1801).
- [x] **P18.02 — Owner decision: figures in memory (U-01).** Spec: [P18](../product/project-memory-tasks.md#p1802).
- [x] ⛓P18.02,P18.05 **P18.07 — Figures carry a date and a source.** Spec: [P18](../product/project-memory-tasks.md#p1807).
- [x] **P18.19 — Markdown list numbering is not a metric value.** A note line `1. Revenue comes from RevenueCat.` is refused with `memory_figure` (backend/mia/memory/figures.py:119), although it holds no value. Source: P18 faz review.
- [x] **P18.20 — The figure check validates the date and the source reference.** `as of 2026-02-30` and an empty `sql:` pass (backend/mia/memory/figures.py:133); require a real calendar date and a non-empty query id. Source: P18 faz review.
- [x] **P18.21 — Inline code does not hide figures from the check.** A value written as inline code is removed before detection (backend/mia/memory/figures.py:118) and stored without a date or source. Source: P18 faz review.
- [x] **P18.22 — Currency amounts outside the hardcoded list are checked.** `Paid 500 AED for the campaign.` passes because AED is not listed (backend/mia/memory/figures.py:126). Source: P18 faz review.

### P19 chain

- [x] ⛓P19.01,P18.01 **P19.04 — Review queue: confirm, held writes, stale facts.** Spec: [P19](../product/project-memory-tasks.md#p1904).
- [x] ⛓P19.04,P18.14,P18.15 **P19.08 — End-to-end: an agent learns in one conversation and knows in the next.** Spec: [P19](../product/project-memory-tasks.md#p1908). Kritik yol.

### P20 chain

- [x] **P20.01 — The capture pipeline uses a fake RevenueCat and makes no real API call.** Spec: [P20](../product/public-readiness-setup-tasks.md#p2001).
- [x] **P20.02 — Credential and confirm links work on a loopback install.** Spec: [P20](../product/public-readiness-setup-tasks.md#p2002). Kritik yol.
- [x] ⛓P20.02 **P20.03 — `MIA_LOCAL_URL` and the container name `mia`.** Spec: [P20](../product/public-readiness-setup-tasks.md#p2003). Kritik yol.
- [x] ⛓P20.01,P20.02 **P20.04 — Token presets; the default preset can set MIA up.** Spec: [P20](../product/public-readiness-setup-tasks.md#p2004). Kritik yol.
- [x] ⛓P20.01 **P20.05 — The Data page becomes a three-pane explorer (J-19).** Spec: [P20](../product/public-readiness-setup-tasks.md#p2005).
- [x] ⛓P20.01 **P20.06 — The demo window ends yesterday, `--end` pins it, and the range is shown.** Spec: [P20](../product/public-readiness-setup-tasks.md#p2006). Kritik yol.
- [x] **P20.07 — `complete_setup` needs an admin password.** Spec: [P20](../product/public-readiness-setup-tasks.md#p2007). Kritik yol.

## P19 phase-review leftovers closed (moved 2026-12-22)

- [x] **P19.16 — Every runlog entry is screened itself, also when it rotates out in the same write (P19-R3-1).** Spec: [P19](../product/project-memory-tasks.md#p1916). Kritik yol.
- [x] ⛓P19.16 **P19.17 — Approving a held edit keeps its verification date.** `backend/mia/memory/service.py:600`, [scenario](../product/project-memory-tasks.md#p1917-review). Kaynak: P19 faz review. Kritik yol.
- [x] ⛓P19.16 **P19.18 — An approved held write counts once against the agent's write rate.** `backend/mia/memory/service.py:619`, [scenario](../product/project-memory-tasks.md#p1918-review). Kaynak: P19 faz review. Kritik yol.
- [x] ⛓P19.16 **P19.19 — Edit and approve keeps `as_of` and `supersedes`.** `panel/src/projects/memory/memory-review.tsx:289`, [scenario](../product/project-memory-tasks.md#p1919-review). Kaynak: P19 faz review.
- [x] ⛓P19.19 **P19.20 — The approval diff shows a change of `as_of` or `supersedes`.** `backend/mia/panel_api/memory.py:466`, [scenario](../product/project-memory-tasks.md#p1920-review). Kaynak: P19 faz review. Kritik yol.
- [x] ⛓P19.20 **P19.21 — Still true never verifies a revision the owner has not seen.** `panel/src/projects/memory/memory-review.tsx:528`, [scenario](../product/project-memory-tasks.md#p1921-review). Kaynak: P19 faz review.

## P21 tasks closed before the root-cause task (moved 2026-12-22)

- [x] **P21.01 — The master key lives in a key volume when no secret file is given.** Spec: [P21](../product/public-readiness-setup-tasks.md#p2101). Kritik yol.
- [x] ⛓P20.03,P21.03 **P21.02 — The first start prints a banner with the client lines and no secret.** Spec: [P21](../product/public-readiness-setup-tasks.md#p2102). Kritik yol.
- [x] ⛓P16.14 **P21.03 — `agent-header`: the client's helper gets a short-lived token without copying one (J-33).** Spec: [P21](../product/public-readiness-setup-tasks.md#p2103). Kritik yol.
- [x] ⛓P16.14,P20.06 **P21.04 — The setup principal reads the demo while the install holds only demo data.** Spec: [P21](../product/public-readiness-setup-tasks.md#p2104). Kritik yol.
- [x] ⛓P21.04 **P21.05 — Server instructions open with the setup paragraph; a `setup` prompt.** Spec: [P21](../product/public-readiness-setup-tasks.md#p2105). Kritik yol.
- [x] ⛓P20.03,P21.01,P21.02,P21.03 **P21.07 — Install paths: pinned one-liner, compose, throwaway demo, remote access, trust boundary (J-24, J-27, J-34).** Spec: [P21](../product/public-readiness-setup-tasks.md#p2107).
- [x] ⛓P21.03,P16.15,P20.04 **P21.08 — "Allow this agent": the local agent grant on the admin setup page and its revoke.** Spec: [P21](../product/public-readiness-setup-tasks.md#p2108). Kritik yol.

## P20 phase-review follow-ups closed (moved 2026-12-22)

- [x] ⛓P20.05 **P20.10 — The schema tree says "first sync pending" for a connected source with no build yet.** `panel/src/data/data-page.tsx:243`: a connected RevenueCat with no table, no last pull and `in_generation` false shows "No source connected". Kaynak: P20 faz review.
- [x] ⛓P20.05,P20.06 **P20.11 — The demo date range shows only under the demo project's scope.** `panel/src/data/data-page.tsx:909`: after demo data plus a real project, selecting the real project still shows the demo range in the Data header. Kaynak: P20 faz review.
- [x] ⛓P20.05 **P20.12 — The preview says when its row limit hides data.** `backend/mia/panel_api/data.py:308`: since P20.08 the SQL limit hides row 51, so a table with 51 or more rows returns `truncated: false` and the panel shows only "50 rows." Kaynak: P20 faz review.
- [x] ⛓P20.06 **P20.13 — A disconnected demo source keeps the Data header's date range.** `panel/src/data/data-page.tsx:119`: disconnect keeps bindings and rows but the connection summary derives `demo` from active status, so the retained demo rows lose their range. Kaynak: P20 faz review.
- [x] ⛓P20.09 **P20.14 — The installer reads a quoted MIA_PORT after a space as compose does.** `deploy/install.sh:34`: `MIA_PORT= "8790" # note` makes compose publish 8790 but the installer keeps the quotes and aborts the upgrade. Kaynak: P20 faz review.
- [x] ⛓P20.09 **P20.15 — The installer keeps an escaped apostrophe inside a multiline quoted .env value.** `deploy/install.sh:32`: `NOTE='it\'s a note` plus a `MIA_PORT=bogus` line is one value for compose but ends the quote for the installer, which aborts. Kaynak: P20 faz review.
- [x] ⛓P20.09 **P20.16 — The installer tracks multiline values opened with a colon delimiter.** `deploy/install.sh:41`: `NOTE: 'a note` hides a following `MIA_PORT=` line from compose but not from the installer (abort, or a wrong printed port). Kaynak: P20 faz review.

## P17 — MCP tools for every panel screen

- **Durum:** DONE
- **Bağımlılık:** P16
- **Amaç:** Every panel route and wizard step has its MCP tool or a documented human-page exception; an agent goes from zero install to the first answer over MCP only ([specs](../product/mcp-panel-parity-tasks.md), [parity table](../mcp/panel-parity.md)).

### Tasks
- 4 closed tasks of the 2026-12-21 chain moved to [docs/todo/archive.md](#p16-p17-p18-p19-p20-chain-tasks-closed-moved-2026-12-21) for the TODO budget.
- 39 closed tasks moved to [docs/todo/archive.md](#p0-p10-p16-p17-p18-p19-closed-tasks-moved-2026-12-21) on 2026-12-21 for the TODO budget.

- [x] **P17.44 — The token reveal page shows the requested table access.** A read token limited to one table and an unrestricted read token look identical on the confirmation page (panel/src/reveal/reveal-page.tsx:165), although the response carries the table allowlist and user-level access flag. Source: P17 faz review.
- [x] **P17.45 — The reveal page hides table access when Read data is unchecked.** With Read data removed and Sync kept, the confirmation still says "Every table" although the sync-only token has no read scope (panel/src/reveal/reveal-page.tsx:171). Kaynak: P17 faz review.
### Kabul kriterleri
- `mcp:parity` reports no `planned` row; every new tool is in docs/mcp/tools.md, the generated instructions and guide resources.
- `scn_mcp_only_setup` passes with fake providers without calling the panel API directly.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P18 — Project memory: store, budgets and agent access

- **Durum:** DONE
- **Bağımlılık:** P14, P16.06, P16.18 (the scopes and the `mcp:parity` gate that memory builds on; the setup tasks released on 2026-12-21 do not hold memory back)
- **Amaç:** Every project keeps a small, curated, versioned Markdown memory (overview, product, ads, revenue, data notes, decisions, glossary, conventions, topics, runlog) that agents write from conversations and read at the start of the next one; limits are refused at write time ([specs](../product/project-memory-tasks.md), [research](../research/project-memory-2026-12/README.md), ADR-0050…0054). Every operation also exists in the panel (P16 parity).

### Tasks
- 3 closed tasks of the 2026-12-21 chain moved to [docs/todo/archive.md](#p16-p17-p18-p19-p20-chain-tasks-closed-moved-2026-12-21) for the TODO budget.
- 13 closed tasks moved to [docs/todo/archive.md](#p0-p10-p16-p17-p18-p19-closed-tasks-moved-2026-12-21) on 2026-12-21 for the TODO budget.
- 4 closed tasks (P18.19–P18.22) moved to [docs/todo/archive.md](#p18-chain) on 2026-12-22 for the TODO budget.
- [x] **P18.23 — Bilinen sorun: bare-integer metrics in inline code bypass the figure check.** `Installs yesterday: `1200`` is stored without a date or source because the bare-digit ID substitution leaves no number (backend/mia/memory/figures.py:140; P18.21 refused it). Kaynak: P18 faz review (P18-R1-1).
- [x] **P18.24 — Currency amounts with a trailing sign are checked.** `Paid 50,000₫ for the test.` passes without a date or source because the tokenizer drops the trailing sign (backend/mia/memory/figures.py:141). Kaynak: P18 faz review (P18-R0-2).
- [x] **P18.25 — Ordered list numbers inside quoted bullets are not figures.** `- > 1. Revenue comes from RevenueCat.` is refused with `memory_figure` (backend/mia/memory/figures.py:87). Kaynak: P18 faz review (P18-R0-3).

### Owner decisions
| M40 | Decide how agent memory writes land ([P18.01](../product/project-memory-tasks.md#p1801)). Decided 2026-12-21: the recommended default, direct for new knowledge, review for owner-confirmed text | Write path | P18.01 | DONE (2026-12-21) |
| M41 | Decide whether figures may be stored in memory ([P18.02](../product/project-memory-tasks.md#p1802)). Decided 2026-12-21: the recommended default, figures only with a date and a source | U-01 | P18.02 | DONE (2026-12-21) |

### Kabul kriterleri
- Every spec test was red before its code and is green; `memory:budget`, `isolation:test`, `secrets:test`, `mcp:conformance`, `mcp:budget` and `instructions:lint` are green.
- No write path (MCP, panel API, import, system) can exceed a limit or store a vault value; notes are served escaped with provenance; `oauth:test` covers the `memory` scope.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate memory:budget
```

## P16–P21 leftover tasks closed (moved 2026-12-22)

- [x] ⛓P16.10 **P16.26 — The printed-link fallback reports a link the client never received.** `backend/mia/mcp/elicit.py:171`: a URL-mode link a closed client never showed makes a later client without URL elicitation get `pending` with no URL until `new_link` or expiry. Kaynak: P16 faz review.
- [x] ⛓P16.14 **P16.27 — The server directs bootstrap clients to guides they cannot read.** `backend/mia/mcp/instructions.md:5`: a `mia setup-token` caller is told to read `mia://guide/setup` and `mia://guide/tools`, but the scope check rejects bootstrap callers. Kaynak: P16 faz review.
- [x] ⛓P16.10 **P16.28 — Live elicitation links created before revision 0040 still stall the printed-link fallback.** `backend/migrations/versions/0040_human_link_elicited.py:26`: a live link from revision 0039 gets elicited=0, so a client without URL mode gets `pending` with no URL until `new_link` or expiry. Kaynak: P16 faz review.
- [x] **P19.22 — Approving an older held runlog entry screens its rotated text (major).** `backend/mia/memory/service.py:691`, [scenario](../product/project-memory-tasks.md#p1922-review). Kaynak: P19 faz review. Kritik yol.
- [x] **P19.23 — Reopening the review queue keeps the reread requirement for Still true.** `panel/src/projects/memory/memory-review.tsx:537`, [scenario](../product/project-memory-tasks.md#p1923-review). Kaynak: P19 faz review.
- [x] **P19.24 — The approval diff shows the verification a held update will apply.** `backend/mia/panel_api/memory.py:477`, [scenario](../product/project-memory-tasks.md#p1924-review). Kaynak: P19 faz review. Kritik yol.
- [x] ⛓P20.05 **P20.08 — The Data preview shows the statement it ran.** `panel/src/data/data-page.tsx:416`: the preview shows and opens `LIMIT 50` but the endpoint runs `LIMIT 51` to detect truncation, so J-19(a) fails. Kaynak: P20 faz review.
- [x] ⛓P20.03 **P20.09 — The installer prints the port it published.** `deploy/install.sh:68`: with `MIA_PORT=8791` the success message and SSH tunnel command still say 8790. Kaynak: P20 faz review.
- [x] **P21.09 — Compose keeps the file secret; the key volume is the `docker run` path (P21-R0-1, P21-FIX-1, P21-FIX-3).** Spec: [P21](../product/public-readiness-setup-tasks.md#p2109). Kritik yol.
- [x] ⛓P21.09 **P21.10 — The panel's key backup line works for every install path (P21-R0-6).** Spec: [P21](../product/public-readiness-setup-tasks.md#p2110). Kaynak: P21 faz review.
- [x] **P21.11 — The setup principal reads `portfolio` when every project is a demo project (P21-R1-1).** Spec: [P21](../product/public-readiness-setup-tasks.md#p2111). Kaynak: P21 faz review. Kritik yol.
- [x] ⛓P21.03,P21.04,P21.05,P21.08,P17.32,P21.09 **P21.06 — Scenario `scn_time_to_first_answer` and the `tools/list` size (J-28).** Spec: [P21](../product/public-readiness-setup-tasks.md#p2106). Kritik yol.

## P16 closed review tasks (moved 2026-12-23)

- [x] ⛓P16.10 **P16.29 — A replacement printed link can hide a completed token reveal.** `backend/migrations/versions/0040_human_link_elicited.py:32`: a pending reveal link printed on revision 0039 is replaced after the upgrade, and the poll then reads only the newer unused link, so completing the original link leaves `pending` and a second completion makes a second active token. Kaynak: P16 faz review.
- [x] ⛓P16.10 **P16.31 — Bilinen sorun: a pending poll can issue a fresh reveal link after the step completes.** `backend/mia/state/human_links.py:217`: two polls select the same unused elicited link, the first replacement is completed (the original expires with `used_at` null), and the second poll's `replace()` checks only `used_at`, so it returns a second live link and completing it issues a second token. Kaynak: P16 faz review.
- [x] ⛓P16.10 **P16.32 — An older completion can be reported for a fresh link created in the same second.** `backend/mia/mcp/elicit.py:197`: `used_at` equals the fresh link's `created_at` at whole-second precision, so the poll returns done for the older reveal while the new page is pending. Kaynak: P16 faz review.

## P20 — Public-readiness UX blockers

- **Durum:** NOT_STARTED
- **Bağımlılık:** P15
- **Amaç:** Remove the blockers between a newcomer and a first answer that need no owner decision: a capture pipeline that calls no real API, credential and confirm links that work on a loopback install, the host port and the container name `mia`, token presets whose default can set MIA up, a Data page that fits two screens, a demo window that ends yesterday and an admin-password precondition on `complete` ([specs](../product/public-readiness-setup-tasks.md), [research](../research/public-readiness-2026-12/README.md), [decisions](../research/public-readiness-2026-12/decisions.md); owner-approved plan of 2026-12-21).

### Tasks
- 7 closed tasks of the 2026-12-21 chain moved to [docs/todo/archive.md](#p16-p17-p18-p19-p20-chain-tasks-closed-moved-2026-12-21) for the TODO budget.
- 7 closed tasks (P20.10–P20.16) moved to [docs/todo/archive.md](#p20-phase-review-follow-ups-closed-moved-2026-12-22) for the TODO budget.
- [x] ⛓P20.09,P21.09 **P20.17 — The installer asks compose for the port and parses no `.env` (root cause of P20.14–P20.17).** Spec: [P20](../product/public-readiness-setup-tasks.md#p2017). Kaynak: P20 faz review.
- [x] ⛓P20.17 **P20.18 — An empty exported `MIA_PORT` must fall through to the free-port search.** `deploy/install.sh:50`: `MIA_PORT= sh install.sh` with 8790 taken dies with "port 8790 (MIA_PORT) is taken" because the guard `[ -z "${MIA_PORT+x}" ]` treats set-but-empty as given; use `[ -z "${MIA_PORT:-}" ]`. Kaynak: P20 faz review.

### Kabul kriterleri
- No capture or test sends a request outside the machine; the capture tripwire was red once (RUNLOG) and both capture walks pass.
- On the default loopback install an agent hands the human MIA's key page and confirm page; no human-page link is built from the public URL alone (static test).
- A non-default host port appears in every link, client line, hint and setting; `docker exec mia …` works on a compose install.
- A token made with the form's defaults can create a project and connect a source (scenario); revoking a token asks first.
- The Data page is at most two screens at 1440×900 on every tab; J-19 (a)–(d) are closed.
- A demo loaded today returns rows for the last 30 days; the window shows in the panel and in `setup_status`; `--end` pins it.
- `complete` is refused without an admin password, and the agent keeps its access.
- UX-audit blockers X-14, X-18, X-25 and majors X-15, X-16, X-26, X-38 are closed; every changed route, wizard step or CLI command has its parity row, tools row and instructions (`mcp:parity`). No business metric (U-01), no outbound call (U-05), no saved credential shown again (U-08).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
cd panel && pnpm capture
```

## P21 — Agent-first setup

- **Durum:** DONE
- **Bağımlılık:** P20, P16
- **Amaç:** A local install reaches a first demo answer with one `docker run` line, one client line and one sentence: the key in a volume, a first-start banner without a secret, the token-less `agent-header` helper, demo reads for the setup principal, a setup paragraph in the instructions, a measured time to the first answer and true install docs. The owner decisions of 2026-12-21 (M31 option 1, M32 option 1, M33 option 2 with the helper and demo-only reads) release P16.01–P16.03, P16.10, P16.14, P16.15, P17.21, P17.27, P17.32 and P17.33, which stay where they are ([specs](../product/public-readiness-setup-tasks.md#p2101), [ADR-0058](../architecture/adr/0058-agent-header-helper-and-demo-reads-for-setup.md)).

### Tasks
- 7 closed tasks (P21.01–P21.05, P21.07, P21.08) moved to [docs/todo/archive.md](#p21-tasks-closed-before-the-root-cause-task-moved-2026-12-22) for the TODO budget.

- [x] ⛓P21.09 **P21.12 — An apostrophe in the configured key path breaks the printed backup command.** `deploy/install.sh:119`: compose accepts `/home/operator/keys/owner's.key`, the installer puts it in single quotes unescaped, so the pasted command is a shell syntax error and makes no backup. Kaynak: P21 faz review.
- [x] ⛓P21.09 **P21.13 — An exported CDPATH breaks installation into a relative MIA_DIR.** `deploy/install.sh:73`: from `/srv` with `MIA_DIR=mia` and `CDPATH=/srv`, `cd` prints `/srv/mia` and `pwd` prints it again, so MIA_DIR holds two lines and curl writes the Compose file to a path with a newline. Kaynak: P21 faz review.
- [x] ⛓P21.13 **P21.14 — The CDPATH test must canonicalize its temp folder.** `infra/scripts/test_install_sh.py:423`: with `TMPDIR` behind a symlink the test expects the alias path while `/bin/sh` prints the physical path, so the exact stdout assertion fails; resolve the fixture path before building the expected value. Kaynak: P21 faz review.

### Kabul kriterleri
- The one-line `docker run` with two named volumes starts healthy without a hand-made key; the same line after `docker rm -f` reuses the key.
- The first start prints the banner once with client lines and never a token (M33 option 2).
- Claude Code and Codex reach MCP through `agent-header` without a copied token; an expired token answers 401 and the next helper run recovers; Codex's value type was verified against the installed CLI (or is reported NOT RUN, never PASS); the real-client check is a K4 row.
- The setup principal reads the demo only while the install holds only demo data, and is refused once real data could exist (`isolation:test`).
- The server instructions stay under 4,000 characters, their first 512 characters start setup, and `prompts/list` has `setup`.
- `scn_time_to_first_answer` passes with 3 human actions on the demo path (stubbed load); the measured seconds of the real load in `verify:smoke` are recorded; the `tools/list` size is generated into the docs. Targets are stated as measured values only.
- Install docs: pinned tag, hardened compose, throwaway demo, SSH-tunnel remote path and the trust-boundary paragraph.
- The released tasks P16.01–P16.03, P16.10, P16.14, P16.15, P17.21, P17.27, P17.32 and P17.33 are closed by their own specs with the owner's options.
- No secret passes through the LLM (U-08, S-01), no approve tool in MCP (U-02), no telemetry (U-05), every new CLI command has its parity row (R-MCP).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
infra/scripts/gate mcp:parity
infra/scripts/gate secrets:test
```

## P22 — Demo story

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P21
- **Amaç:** The demo holds one planted main story and six secondary stories as seeded parameters with known truths (version 4): coined app names, trials and offerings, store releases and GA4 events, spend model v2 with weekly pulls, a local demo repository the planner skips, demo ad accounts on in-process fake platforms with the approval loop end to end, a memory seed, the story eval and the `mia demo` starter questions. MIA computes none of the story (U-01) ([specs](../product/public-readiness-demo-brand-tasks.md#p2201), [ADR-0059](../architecture/adr/0059-demo-story-rolling-window-local-repo-and-sandbox-platforms.md), [demo story](../research/public-readiness-2026-12/demo-story.md)).

### Tasks
- [x] **P22.01 — Coined names for the three demo apps.** Spec: [P22](../product/public-readiness-demo-brand-tasks.md#p2201).
- [x] ⛓P20.06,P22.01 **P22.02 — The recipe app's trial model, offerings and the refund story; truths version 4.** Spec: [P22](../product/public-readiness-demo-brand-tasks.md#p2202).
- [x] ⛓P22.02,P21.04 **P22.03 — Store releases for every demo app and GA4 `events_daily` for the recipe app.** Spec: [P22](../product/public-readiness-demo-brand-tasks.md#p2203). Kritik yol.
- [x] ⛓P22.02 **P22.04 — Spend model v2, portfolio calibration and weekly pulls in the last month.** Spec: [P22](../product/public-readiness-demo-brand-tasks.md#p2204).
- [x] ⛓P22.01,P22.03 **P22.05 — The demo repository as a local copy that the planner skips.** Spec: [P22](../product/public-readiness-demo-brand-tasks.md#p2205). Kritik yol.
- [x] ⛓P22.03 **P22.06 — Demo ad accounts on in-process fake platforms; the approval loop end to end.** Spec: [P22](../product/public-readiness-demo-brand-tasks.md#p2206). Kritik yol.
- [x] ⛓P22.02,P22.03,P22.04,P22.05,P22.06 **P22.07 — Memory seed and the story eval (S0 and S1–S6).** Spec: [P22](../product/public-readiness-demo-brand-tasks.md#p2207).
- [x] ⛓P20.06,P22.07 **P22.08 — `mia demo` output and the starter questions in `setup_status` and the panel.** Spec: [P22](../product/public-readiness-demo-brand-tasks.md#p2208). Kritik yol.

### Kabul kriterleri
- Every task's red-first test was red before its code and is green; `metrics:guard`, `warehouse:rebuild`, `replacement:test`, `egress:test` (zero outbound in demo mode), `writes:guard`, `writes:recovery`, `repo:test`, `isolation:test`, `mcp:conformance`, `mcp:parity` and `docs:check` are green.
- The story eval passes S0 and S1–S6 on `--end 2026-09-30` within 60 s, asserting only on tool outputs against the truths version 4; no MIA code computes a rate, and `hist.app_builds.repo_commit` is NULL in every demo row (U-01, V-07).
- On a fresh demo with the default window, a "last 30 days" question returns rows, `sync_status` shows no red source and no repository job, and the demo repository answers `repo_log`/`repo_read` without network.
- The approval loop runs on the demo sandbox: refused while the master switch is off, applied after the human's re-authenticated approval, read back as applied; no real connection can reach a fake platform and no demo connection a real API.
- The three demo apps carry the cleared coined names, with the search evidence in the research folder; budgets hold (`build_world()` ≤ 5 s, ≤ 450 pulls, ≤ 250,000 raw rows; repository ≤ 1 s and ≤ 300 KB; `mia demo` + `mia rebuild-warehouse` ≤ 60 s) and two runs are byte-identical.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
infra/scripts/gate writes:guard
infra/scripts/gate writes:recovery
infra/scripts/gate egress:test
infra/scripts/gate repo:test
infra/scripts/gate mcp:parity
infra/scripts/gate perf:bench
```

## Closed tasks of P16, P19, P23, P24, P25 (moved 2026-12-23)

- [x] **P19.25 — The Facts to check card shows the text it verifies; Still true confirms exactly the shown revision (root cause of P19.21, P19.23, P19.25, P19.27).** [Design](../product/project-memory-tasks.md#p1925-review). Kaynak: P19 faz review.
- [x] **P19.26 — Edit and approve shows the dates the owner's own save will set, not the held update's.** `panel/src/projects/memory/memory-review.tsx:247`, [scenario](../product/project-memory-tasks.md#p1926-review). Kaynak: P19 faz review.
- [x] **P19.28 — A failed refetch disables both review actions and shows the read error.** `panel/src/projects/memory/memory-review.tsx:574`: React Query keeps the loaded revision next to the refetch error, so Still true and Archive stay enabled and the error is hidden. Kaynak: P19 faz review.
- [x] **P19.29 — Edit and approve shows today's dates on the day the owner saves.** `panel/src/projects/memory/memory-review.tsx:165`: a queue loaded before midnight UTC keeps yesterday's dates in the form, while the save stamps the server clock. Kaynak: P19 faz review.
- [x] **P19.30 — Still true checks `base_created_at` before it validates the note's links.** `backend/mia/memory/service.py:436`: an obsolete link in a replaced note returns `memory_link` instead of `memory_conflict`. Kaynak: P19 faz review.
- [x] ⛓P23.02 **P23.01 — Nameplate logo files from the owner's concept (J-01, J-02, J-03, J-38 re-read for the nameplate).** Spec: [P23](../product/public-readiness-demo-brand-tasks.md#p2301).
- [x] **P23.02 — One token set across panel and site; violet removed.** Spec: [P23](../product/public-readiness-demo-brand-tasks.md#p2302).
- [x] ⛓P23.02 **P23.03 — Source marks policy, `NOTICE`, trademark footnote and the one-flag fallback (J-10).** Spec: [P23](../product/public-readiness-demo-brand-tasks.md#p2303).
- [x] ⛓P23.01,P23.03 **P23.04 — Brand guidelines page and the forbidden-name test.** Spec: [P23](../product/public-readiness-demo-brand-tasks.md#p2304).
- [x] ⛓P23.01,P23.02,P20.01 **P24.01 — Shell: two themes, a freshness pill, the new nav and state headers.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2401). Kritik yol.
- [x] ⛓P24.01 **P24.03 — Activity page and `activity_list` with export.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2403). Kritik yol.
- [x] ⛓P24.01,P24.12,P19.04,P17.27,P22.06 **P24.04 — One Approvals inbox: ad proposals and held memory edits, every state, the reject sheet and the trail.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2404). Kritik yol.
- [x] ⛓P24.01,P21.03,P21.08,P20.04,P17.21 **P24.06 — Agents & access: presets, expiry, last call, revoke with confirmation, hand-over prompt.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2406). Kritik yol.
- [x] ⛓P24.01 **P24.09 — System & security page and its MCP counterpart.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2409). Kritik yol.
- [x] **P24.12 — Reject reason codes: backend, migration and the agent's read.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2412). Kritik yol.
- [x] ⛓P23.02,P23.04,P22.07 **P25.01 — Media manifest, `media:check` gate and recorder upgrades.** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2501).
- [x] ⛓P25.01,P22.07,P22.08,P22.06,P21.03,P17.21,P20.06 **P25.02 — Recordings REC-0…REC-6 from real MCP sessions on pinned demo data (J-37).** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2502).
- [x] ⛓P25.01,P25.02,P23.01,P23.03 **P25.03 — Hero: desktop and phone animated SVGs with a complete first frame, static siblings and the mark flag.** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2503).
- [x] ⛓P25.02,P21.07,P22.07 **P25.05 — Linked pages: quick start, questions, memory, alternatives, security model, FAQ and the use-case page.** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2505).

## Closed tasks of P16, P19, P23, P24, P25 (moved 2026-12-24)

- [x] ⛓P16.10 **P16.33 — A reveal link's expiry check uses the clock read at the start of the call.** `backend/mia/state/human_links.py:224`: a call started at 10:14:59 whose INSERT waits on the SQLite write lock past 10:15:00 still replaces the expired link with a new one. Kaynak: P16 faz review.
- [x] ⛓P16.10 **P16.34 — The first client sees `expired` for a token step completed on another link.** `backend/mia/mcp/admin_tools.py:1219`: `mcp_token_create` reads only the first client's link row, so after a second client's backup link completed the step and the first link closed, the first client's poll returns `expired` although the token exists. Kaynak: P16 faz review.
- [x] **P19.31 — A failed midnight refetch leaves Edit and approve showing yesterday's dates with approval enabled.** `panel/src/api/queries.ts:263`: when the post-midnight proposals read and its retry return 503 the cached proposal stays, the read error is hidden and the next periodic read is a night away, so the owner can approve under the 22 December dates while the server stamps 23 December. Kaynak: P19 faz review.
- [x] **P23.05 — The forbidden-name scan finds a dotted abbreviation before a file extension.** `infra/scripts/forbidden_names.py:47`: the pattern takes the extension's first letter into the match, so `X.Q.Z.md` is dropped by the boundary check and the abbreviation is never tried alone. Kaynak: P23 faz review.
- [x] **P23.06 — Source marks that fill their box stay under the MIA mark in the panel.** `panel/src/sources/provider-mark.tsx:45`: in logos mode the TikTok Ads image fills the 40 px box (border included) and is larger than the 32 px sidebar MIA mark, against the P23.03 size rule. Kaynak: P23 faz review.
- [x] **P23.07 — ECB and GitHub cards follow the source-marks flag on the site home page.** `site/src/content/docs/index.mdx:67`: both sources stay plain text under the grid in `logos` mode and are no text cards in `text` mode, and `site:check` builds its expected cards from the same grid, so it misses them. Kaynak: P23 faz review.
- [x] ⛓P24.01,P24.03,P24.04,P24.09,P24.10,P22.08,P20.06,P24.17 **P24.02 — Home at `/`: needs you, freshness, agent activity, memory changes.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2402). Kritik yol.
- [x] ⛓P24.01,P24.02,P24.04,P20.05,P24.17 **P24.05 — Project overview, Connections with run history, and Memory.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2405). Kritik yol.
- [x] ⛓P24.01,P24.04,P16.10,P16.15,P17.27,P24.17 **P24.07 — Human pages work at 390 px with every state.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2407). Kritik yol.
- [x] ⛓P24.01 **P24.17 — Pages load on demand; the budget measures the first load (KR46, KR47, KR48).** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2417).
- [x] ⛓P24.01,P16.10,P17.27,P24.17 **P24.10 — Open key and review requests: the panel list and `human_requests_list`.** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2410). Kritik yol.
- [x] ⛓P24.01,P16.15,P21.08,P24.17 **P24.11 — `/setup` keeps only the human steps (X-31).** Spec: [P24](../product/public-readiness-panel-readme-tasks.md#p2411). Kritik yol.
- [x] **P24.13 — Bilinen sorun: a single-use review note can carry the panel password.** `backend/mia/actions/approval.py:328`: a valid word-based panel password pasted into the reject note passes the credential check (it is stored only as an Argon2id digest and matches no credential shape), lands in the audit trail, and an authorised read token gets it in clear text from `actions_get`. Kaynak: P24 faz review.
- [x] **P24.14 — Activity paging repeats an entry after a session cleanup.** `backend/mia/manage/activity.py:603`: a page ending on the newest of two same-second entries, then an older panel session is cleaned up before the next page, shifts the `enumerate` ids down by one and the last entry of page one shows again on page two. Kaynak: P24 faz review.
- [x] **P24.15 — Activity serves some stored secrets in old reject notes.** `backend/mia/manage/activity.py:737`: the vault scan added for new rejects is not applied to notes stored before it, so a vault refresh token pasted earlier (process redactor has no pattern for it) is returned by `activity_list`. Kaynak: P24 faz review.
- [x] **P24.16 — `activity_list` JSONL export keeps a first line over the budget.** `backend/mia/mcp/admin_tools.py:617`: `_fit` keeps the first line without checking its size, so a pull event carrying 30 project names of 200 quote characters exceeds the token budget with `limit=1`. Kaynak: P24 faz review.
- [x] ⛓P24.05 **P24.18 — Rows per run in the Connections run history.** The P24.05 spec lists a Rows column (time, stream, outcome, error kind, rows; mockup `05b`), but `jobs` (`backend/mia/state/schema.py:46-84`) stores no row count and a raw pull (`meta.pulls.row_count`) is not linked to the job that wrote it, so P24.05 shipped the run history without it. Add the source-reported row count of the pull a job wrote (a new `jobs` column in the next free Alembic revision, set by the runner from the pull it recorded; NULL for older jobs and non-pull kinds), return it in `recent_runs` of `connection_get` and `GET /api/connections/{id}`, and show it as Rows ("—" when unknown); a count of what the source returned, no computed value (U-01). Test: a pull job of 3 rows gives `rows: 3`, an old job gives `null`; the panel shows "—". Kaynak: P24.05 review (cut vs 05b). Kritik yol.
- [x] ⛓P24.05 **P24.19 — The memory history «View diff» link opens the clicked revision.** `panel/src/projects/memory/memory-tab.tsx:413`: the link selects only the note and the history panel, so revision 2 of 3 opens revision 3's diff; pass the revision. Kaynak: KARAR faz review.
- [x] ⛓P24.10 **P24.20 — A deleted action's review link leaves the open requests.** `backend/mia/manage/human_requests.py:108`: the outer join returns a NULL action status after a project delete and the filter counts the row as open while the Review page returns 404; leave such rows out. Kaynak: KARAR faz review.
- [x] ⛓P24.02 **P24.21 — Home's Review link reaches a proposal past the first 50.** `panel/src/home/needs-you.ts:130`: with 51 proposals each waiting for approval, «1 more ad change» opens Approvals, whose one 50-proposal query has no next page; add paging or open the proposal. Kaynak: KARAR faz review.
- [x] **P24.22 — Every time in the panel reads as UTC in one format from one helper, with local time on hover.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2422). Kaynak: panel hakem turu.
- [x] ⛓P24.22 **P24.23 — Log lines, read-back and audit notes and provenance lines use the same time format.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2423). Kaynak: panel hakem turu.
- [x] **P24.24 — Approvals: Pending lists only open changes and History only decided ones; counts match the banner; one state word; the off text is true.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2424). Kaynak: panel hakem turu.
- [x] ⛓P24.24 **P24.25 — Approvals speaks one vocabulary: money with its currency, one set of state words, one name for the agent's text.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2425). Kaynak: panel hakem turu.
- [x] ⛓P24.25 **P24.26 — Every ad change is named by its synced campaign; the suggestion page title and trail read in words.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2426). Kaynak: panel hakem turu. Kritik yol.
- [x] ⛓P24.25,P24.26 **P24.27 — The reject sheet and the review outcome pages restate the change they decide on.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2427). Kaynak: panel hakem turu.
- [x] ⛓P24.24,P24.25 **P24.28 — MIA keeps the value it read back for every field of a sent change; Approvals shows each field's live value and outcome.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2428). Kaynak: panel hakem turu. Kritik yol.
- [x] ⛓P24.26 **P24.29 — The approval trail names when each table the agent read was last pulled.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2429). Kaynak: panel hakem turu. Kritik yol.
- [x] **P24.30 — A project-only connection binds the parts its key reaches after a passed test; its page never contradicts itself.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2430). Kaynak: panel hakem turu. Kritik yol.
- [x] ⛓P24.22,P24.30 **P24.31 — The connection page tells the last successful sync from the last attempt and shows open sync errors first.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2431). Kaynak: panel hakem turu.
- [x] ⛓P24.31 **P24.32 — Demo connections read "Sample data, never syncs", with sync, history and key controls off.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2432). Kaynak: panel hakem turu.
- [x] ⛓P24.22 **P24.33 — Home's Freshness card names each source's data-through date and last good sync; the Connections badge counts what its row names.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2433). Kaynak: panel hakem turu.
- [x] **P24.34 — A summary or empty line appears only after every read it summarises has loaded.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2434). Kaynak: panel hakem turu.
- [x] ⛓P24.34 **P24.35 — The shell says when the MIA server cannot be reached.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2435). Kaynak: panel hakem turu.
- [x] **P24.36 — The setup stepper numbers the agent path and the by-hand path separately.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2436). Kaynak: panel hakem turu.
- [x] **P24.37 — The expired reveal link, the Activity quote author and Home's theme at phone width.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2437). Kaynak: panel hakem turu.
- [x] **P24.38 — Settings uses one term for two-factor sign-in and one place for sessions; Home gets a System line.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2438). Kaynak: panel hakem turu. Kritik yol.
- [x] **P24.39 — The Backups page tells the real schedule and the next backup time and has Back up now.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2439). Kaynak: panel hakem turu. Kritik yol.
- [x] ⛓P24.38 **P24.40 — The installation report carries its check time; the ports row leads with the panel's address.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2440). Kaynak: panel hakem turu. Kritik yol.
- [x] ⛓P24.40 **P24.41 — System & security shows the outbound hosts per source; `settings_get` returns the same list.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2441). Kaynak: panel hakem turu. Kritik yol.
- [x] **P24.42 — An access token can be created with an expiry from every create path.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2442). Kaynak: panel hakem turu. Kritik yol.
- [x] **P24.43 — Guardrails, the source catalog and the demo agree on which ad platforms this version writes to.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2443). Kaynak: panel hakem turu. Kritik yol.
- [x] ⛓P25.01,P25.02,P24.04,P24.05 **P25.04 — Section visuals from recordings and the scripted panel walk (J-35).** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2504).
- [x] ⛓P25.02,P25.04 **P25.07 — Video (60–90 s) and a 15 s loop from real recordings and the panel.** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2507).
- [x] ⛓P25.03,P25.05,P25.07 **P25.08 — Site landing, comparison page, `llms.txt` and the MCP registry file.** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2508).
- [x] ⛓P25.05 **P25.11 — Quick start gives Cursor, Gemini CLI and VS Code a connection step.** `docs/quickstart.md:78` promises client configuration that `mia setup-token` does not print; add the per-client step or print it. Kaynak: P25 faz review.
- [x] ⛓P25.03 **P25.12 — The hero shows J-06's `PR #212` finding.** `docs/assets/readme/hero.json:57` says only that trial starts fell; REC-1 has no PR #212, so re-record or add the finding to the recording. Kaynak: P25 faz review.
- [x] ⛓P25.02 **P25.13 — REC-6's still phone frame shows the whole weekly table.** `infra/scripts/session_recording.py:340`: at 324 px with reduced motion the table is cut before Mossy Riddle's `Left`, Saffron Ladder's amount and the -$543.87 spend. Kaynak: P25 faz review.
- [x] ⛓P25.02 **P25.14 — Demo check is bound to the container that served the session.** `infra/scripts/record_sessions.py:408`: `image_demo()` finds `mia` by name, so a second recording that replaces it between `run_turns()` and the check passes the old demo's answers; bind to the container id. Kaynak: P25 faz review.
- [x] ⛓P25.08 **P25.15 — The landing page shows one demo question twice under «The same question».** `site/src/content/docs/index.mdx:79`: the hero record asks which Mossy Riddle campaigns lose installs, the 15 s loop shows why Saffron Ladder earns less; use the same question or reword the caption. Kaynak: KARAR faz review.

## Closed tasks of P16, P19, P23, P24, P25 (moved 2026-12-25)

- [x] ⛓P16.10 **P16.35 — `mcp_token_create` replaces a link that expired while the call waited for the write lock.** `backend/mia/mcp/admin_tools.py:1313`: the call passes `now=at` to `replace`, and `_now(now)` returns the given time unchanged, so a call started at 10:14:59 whose lock frees at 10:15:01 still returns a fresh usable link for the expired one. Kaynak: P16 faz review.
- [x] **P19.32 — Approve my version stays enabled while the post-midnight queue read retries.** `panel/src/projects/memory/memory-review.tsx:99`: TanStack Query keeps the cached data and a success state during the retry after a 503, so the error stays hidden and the owner can approve under yesterday's dates while the server stamps today's. Kaynak: P19 faz review.
- [x] **P23.08 — The forbidden-name scan matches a file name's stem, so no extension changes what it finds (root cause of P23.05 and P23.08).** `infra/scripts/forbidden_names.py:49`: the pattern runs over the whole file name, so the letter after the last dot joins the match (`.md` was special-cased in P23.05; `X.Q.Z.c` and `X.Q.Z.h` still pass). Split every path component into stem and extensions first and match dotted abbreviations on the stem and on the full name; test a table of stems against `.md`, `.c`, `.h`, `.tar.gz`, no extension and a dotfile, each red before the change where it passes today. Kaynak: P23 faz review.
- [x] **P24.44 — A panel password pasted into a reject note is refused for sessions from before the upgrade.** `backend/mia/panel_api/security.py:130`: with no stored password length the check validates only the whole note and single words, so a multi-word password in an old session's reject note is saved and `actions_get` serves it; check every word window. Kaynak: P24 faz review.
- [x] **P24.46 — The Approvals summary counts manual changes of proposals past the first page.** `panel/src/actions/actions-page.tsx:200`: with 51 open proposals each needing a manual change, the kind counters say `50+` but the top summary shows exactly 50; say `50+` or load the rest. Kaynak: P24 faz review.
- [x] **P24.47 — Back up now follows the job it started, not the latest backup job.** `panel/src/settings/backups-section.tsx:152`: the panel polls the newest job, so a retry by an MCP client replaces the watched job and the panel's own failure is never shown; match on the job id from the POST answer. Kaynak: P24 faz review.
- [x] **P24.48 — A read hit by a one-off network abort is retried; every failed read shows one error block with its time, Retry and a logs link.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2448). Kaynak: panel hakem turu 2.
- [x] ⛓P24.48 **P24.49 — A sent change says per field what is live now; 'Partially applied' only when a field reads back as applied; a guardrail refusal reads as blocked.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2449). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.49 **P24.50 — While ad account changes are off no Approve button is live, and the engine leaves the change waiting instead of failing it.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2450). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.50 **P24.51 — Re-authentication follows one rule and reads one way everywhere; with two-factor on, every confirm asks for the password and the code.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2451). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.49,P24.50,P24.51 **P24.52 — Approvals uses one verb pair (Reject, Approve), one label pair (Before, After) and titles that name the concrete action.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2452). Kaynak: panel hakem turu 2.
- [x] ⛓P24.52 **P24.53 — The approval trail and the evidence read in words: each table by its catalog title, the evidence as label, query and result.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2453). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.52 **P24.54 — Every proposal, dialog, review page and outcome of a demo ad connection says "Demo sandbox: nothing is sent to <platform>".** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2454). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.54 **P24.55 — Outbound calls, the ECB tile and the demo Meta and TikTok rows show their real state with its reason.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2455). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.48 **P24.56 — A connection with an open sync error says so in its header, and its failed run stays in Recent runs and in `connection_get`.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2456). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.56 **P24.57 — The data feed table never pairs "Not scheduled" with a schedule and states a feed's cap once.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2457). Kaynak: panel hakem turu 2.
- [x] ⛓P24.56 **P24.58 — A source card that needs sign-in has a Sign in button; that state has one name and one colour in the card, the pill and on Home.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2458). Kaynak: panel hakem turu 2.
- [x] **P24.59 — Setup step 8 is "Agent access", and the local agent's access is always listed.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2459). Kaynak: panel hakem turu 2. Kritik yol.
- [x] ⛓P24.59 **P24.60 — New tokens default to 90 days, a never-expiring token says so, and Home's Needs you names unassigned items, failing sources and expiring tokens.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2460). Kaynak: panel hakem turu 2.
- [x] ⛓P24.59,P24.60 **P24.61 — System & security opens with what needs a check, lists access tokens and says only what MIA knows about backups, the key copy and ports.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2461). Kaynak: panel hakem turu 2.
- [x] ⛓P24.61,P24.55 **P24.62 — Every wildcard host in Outbound calls carries its reason; `settings_get` returns the same reasons.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2462). Kaynak: panel hakem turu 2. Kritik yol.
- [x] **P24.63 — Every token, command and config snippet sits in one copy box that wraps without clipping and never breaks inside a word or key.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2463). Kaynak: panel hakem turu 2.
- [x] ⛓P24.63,P24.59 **P24.64 — On a phone the setup step opens with a one-row step indicator; the focused heading shows no box; link actions are underlined.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2464). Kaynak: panel hakem turu 2.
- [x] ⛓P24.52 **P24.65 — Every single-use link page opens with one nameplate and "Back to the panel"; the reject sheet fills a phone screen; one Cancel style.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2465). Kaynak: panel hakem turu 2.
- [x] ⛓P24.65 **P24.66 — Activity shows a repeated quote once, the palette finds project tabs and settings pages, and source cards say "to set up".** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2466). Kaynak: panel hakem turu 2.
- [x] ⛓P24.52 **P24.67 — Every status chip is a wash with a border, and in the dark theme solid brass fills only the primary action.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2467). Kaynak: panel hakem turu 2.
- [x] **P24.68 — The Data explorer's table tree reads "All" first, breaks names only at underscores and keeps each sync time on one line.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2468). Kaynak: panel hakem turu 2.
- [x] **P24.69 — A held memory edit shows a coloured diff and names its source in words; the Memory footer and reader line agree with the list.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2469). Kaynak: panel hakem turu 2. Kritik yol.
- [x] **P24.70 — A tab clicked with the mouse shows only its underline; the Guardrails ceiling note sits on its own line.** Spec: [polish](../product/public-readiness-panel-polish-tasks.md#p2470). Kaynak: panel hakem turu 2.
- [x] ⛓P21.06,P22.07,P23.01,P24.01,P24.02,P24.03,P24.04,P24.05,P24.06,P24.07,P24.08,P24.09,P25.02,P25.03,P25.04,P25.05,P20.07,P23.04,P25.07,P25.08 **P25.06 — README swap behind the truth gate (last README change of the round).** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2506).
- [x] ⛓P25.06,P25.08 **P25.09 — Launch kit: description, topics, directory checklist and fact skeletons (nothing sent).** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2509).
- [x] ⛓P25.11 **P25.16 — Bilinen sorun: the Connect tab never shows the VS Code `code --add-mcp` line.** `backend/mia/mcp/tokens.py:937`: the API returns `vscode` in `snippets`, but the Agents page Connect tab does not render it and the client picker has no VS Code, so the line the quick start promises cannot be copied after setup (scenario: finish setup in VS Code, setup token expires, create a permanent token on Agents). Kaynak: P25 faz review.
- [x] ⛓P25.02 **P25.17 — A recording whose answer is a table without data rows still renders its reduced-motion figure.** `infra/scripts/session_recording.py:242`: `_still_table()` passes an empty body to `_grid()` and `max()` raises `ValueError`; fall back to the truncated text frame. Kaynak: P25 faz review.
- [x] ⛓P25.02 **P25.18 — `record REC-3` works again after `instance`.** `infra/scripts/record_sessions.py:546`: a leftover `REC-3a.jsonl` makes the new container skip turn one, so the note proposal turn two approves does not exist; `instance` must clear or ignore the stale part file. Kaynak: P25 faz review.
- [x] ⛓P25.03 **P25.19 — The hero and the loop say that Google Play revenue covers only events with an exchange rate.** `docs/assets/readme/hero.json:25`: REC-1's query leaves out events without a rate and the recording says so, but the hero shows only the pull date; add that limit to the hero and the 15 s video caption. Kaynak: P25 faz review.

## Closed tasks of P23, P24, P25 (moved 2026-12-25)

- [x] ⛓P23.08 **P23.09 — A one-letter uppercase extension (.C, .H, .R, .S) no longer hides a dotted forbidden acronym in a file name.** `infra/scripts/forbidden_names.py:172`: `_stems()` keeps a lone uppercase letter after the last dot as part of the name, so `X.Q.Z.C` gives no hit while `X.Q.Z.c` does; decide which uppercase one-letter suffixes count as extensions (or accept the over-match and change the `X.Q.Z.A` test) and add the red-first table rows. Kaynak: P23 faz review.
- [x] **P24.71 — A panel password pasted into a reject note of a pre-upgrade session is still refused when the note carries a trailing comma.** `backend/mia/panel_api/security.py:158`: with no stored length and a multi-word password ending in `!`, a note like `<password>,` is checked as the comma text or as text without `!` and `,`, never as the password, so the reject is saved and `actions_get` serves it; add the end-trimmed variants that keep the `!`. Kaynak: P24 faz review.
- [x] **P24.72 — The proposal page and the approve answer say 'Not confirmed' and 'Blocked' like the approval box.** `panel/src/actions/proposal-page.tsx:443`: with `outcome_kind` not_confirmed (budget already at the sent amount) the status chip and answer read the raw status 'Partially applied', and a guardrail block reads 'Apply failed'; use `outcome_kind` there. Kaynak: P24 faz review.
- [x] **P24.73 — A reject note typed by a person that starts with `guardrail: ` is not classified as a guardrail decision.** `backend/mia/actions/proposals.py:219`: the classifier reads the text prefix without checking the event status or actor, so `actions_get` and `actions_list` return status=rejected with outcome_kind=guardrail for a manual reject the engine never stopped; classify only an engine-written event. Kaynak: P24 faz review.
- [x] **P24.74 — A live check that read a field and found it unchanged shows 'Not read' for that field.** `panel/src/actions/inbox-detail.tsx:439`: the budget amount is unchanged and the campaign status changed, the server reads both but records only the changed one in the staleness event, so the panel prints 'Not read' for the budget; record the read fields or show unchanged. Kaynak: P24 faz review.
- [x] **P24.75 — A review link form sent from a second tab after the change was applied in the first does not say 'Nothing was sent'.** `panel/src/review/review-page.tsx:160`: the 404 is read as 'expired' from the clock, although the first tab already sent the change to the ad account; tell a used link from an expired one. Kaynak: P24 faz review.
- [x] **P24.76 — P24.08 has no panel K1 acceptance receipt.** `RUNLOG.md:32`: the recorded `infra/scripts/gate verify:task panel` passes `panel` as a backend pytest target and ends `file or directory not found: panel`; record a K1 run of the panel checks (lint, typecheck, test, budget) at the phase end. Kaynak: P24 faz review.
- [x] **P24.77 — Bilinen sorun: the demo generator budget test no longer guards the 5 s completion limit.** `backend/tests/unit/test_demo_generator.py:539`: one run finished in 7.99 s with about 3.5 s of CPU and the test now compares CPU time (about 3.5 s) with the budget, so it passes; the generator is unchanged, so the 5 s wall-clock limit on a developer machine is untested; restore a wall-clock bound or move the limit to CPU time in the spec. Kaynak: P24 faz review.
- [x] **P24.78 — An unreadable master key stops MIA with one line: file, owner, uid 10001, the chown command; no traceback.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2478). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] **P24.79 — Propose refusals name the next human page; human_step_link propose_access opens a token form with Suggest ad changes preselected.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2479). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] **P24.80 — Helper tokens are the local agent's sessions: one Agents entry with last call, Activity says Local agent, Home counts once.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2480). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] **P24.81 — Ports row ignores Docker's 127.0.0.11 DNS listener and all loopback listeners; still warns on host-reachable ones.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2481). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] **P24.82 — Demo connection page drops Sync/Test/Find/Assign and the 'Save a credential' line; Key reads Demo data; loads fast.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2482). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] **P24.83 — Sessions read headless Chrome as Chrome; Try asking on a demo install shows the demo's starter questions only.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2483). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] **P24.84 — Setup says 'keep a copy of your key file' for a supplied key; guide marks project/app/source steps agent-doable with their tools.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2484). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] **P24.85 — Built-in ECB pull waits for the first real source; demo install makes no outbound call and every screen says so.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2485). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] **P24.86 — MCP tools refuse unknown arguments by name; a missing or wrong argument names what the tool expects.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2486). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] ⛓P24.86 **P24.87 — actions_propose refuses params outside the action type's schema, naming them; nothing is recorded.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2487). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] **P24.88 — Approvals card and actions_get flag an entity MIA changed since the suggestion; Reject stops claiming a stale value.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2488). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] **P24.89 — Apple Ads fake and demo sandbox: a paused campaign reads servingStatus NOT_RUNNING, an enabled one RUNNING.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2489). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P24.85 **P24.90 — Home Freshness demo rows read 'Sample data through <demo window end>' instead of a dash.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2490). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] **P24.91 — catalog_describe and the Data explorer list and count the same caveats as the provenance line.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2491). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] ⛓P25.06 **P25.22 — A token lists only the tools its scopes can call; the docs state what a model is given.** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2522). Kritik yol.
- [x] ⛓P25.06 **P25.23 — The README, the site and the source docs say which sources can be connected in this version.** Spec: [P25](../product/public-readiness-panel-readme-tasks.md#p2523).
- [x] ⛓P25.23 **P25.24 — readme:truth holds sentence claims: exact page text plus the source fragment that backs it.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2524). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P25.24 **P25.25 — Step 1 builds and runs today with no key file or sudo; demo works today; release-only paths sit in one collapsed block.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2525). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] ⛓P25.24,P25.25 **P25.26 — Requirements say tested Linux, untested macOS/WSL2, measured build time; one credentials line; catalog lists all 7 real-account sources.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2526). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P25.24,P25.25 **P25.27 — Ad promise states its Docker condition; trust boundary names both fixes; engine's password rule; step 3 ad-change flow.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2527). Kaynak: temiz kurulum turu ve README hakemleri. Kritik yol.
- [x] ⛓P25.24,P25.22 **P25.28 — Client lines say what was run (Claude Code, Codex) vs only generated (Cursor, Gemini, VS Code); growth lead's HTTPS path.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2528). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P25.24 **P25.29 — Alternatives rows name 2-3 products each with links, plus vendor-MCP and build-it-yourself lines; licence says why CLA.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2529). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P25.22 **P25.30 — Hero plays once over a complete frame, shows the repository as a lit CODE source, lines and pulses stay out of the nameplate.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2530). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P25.30 **P25.31 — Hero card adds Saffron's revenue row, 'kept about 60', the Play product-ID reason and REC-1's inferred-link caveat.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2531). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P25.31,P25.25 **P25.32 — Hero caption links REC-1 short session and REC-2 separately; README and use-case pages state the 2026-09-30 pin and its command.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2532). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] **P25.33 — Recording title bars name client and pinned demo end uncut; REC-4 image says demo sandbox, nothing sent to TikTok Ads.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2533). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P25.33,P25.32 **P25.34 — README recordings show final stills with a Watch link; phone/dark/reduced variants for hero and recordings; duplicate cards dropped.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2534). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] **P25.35 — Plate minimum 100 px with the mark below; 24 px favicon frame on the pixel grid; avatar on a 40 px grid; brand notes corrected.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2535). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P25.35 **P25.36 — Panel plate at 100 px or more, transparent paper plate on dark grounds, raster favicon and touch icon linked.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2536). Kaynak: temiz kurulum turu ve README hakemleri.
- [x] ⛓P24.79,P25.27,P25.34 **P25.37 — README names the ad-change permission steps and drops 'three things' and the key backup a compose user never has.** Spec: [launch polish](../product/public-readiness-launch-polish-tasks.md#p2537). Kaynak: temiz kurulum turu ve README hakemleri.
