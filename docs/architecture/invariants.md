# Invariants

> Last updated: 2026-12-21 — P17.27 (U-02 enforcement: the review page re-authenticates before every approval; no approval ID in MCP output schemas); 2026-12-21 — P16.03 (S-03: the single-use admin setup page, M33 option 2, ADR-0045); 2026-12-21 — P16.01 (U-02 reworded, M31 option 1, ADR-0044); 2026-12-10 — P16.18 (`mcp:parity` on U-02 and S-03); 2026-12-08 — P14.22 (U-03 text form, ADR-0042); 2026-10-31 — P10.04 · Source: blueprint §22, §6.3, §7.7, §8.3, §15.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Invariants index

| ID | Short name | Section |
|---|---|---|
| U-01 | MIA does not compute | §6.3, [§3.2](../product/philosophy.md) |
| U-02 | No writes without a per-action, re-authenticated human approval; no approve or execute tool in MCP | §6.3, [§12](../writes/approval-engine.md), [ADR-0044](adr/0044-human-approval-over-mcp.md) |
| U-03 | Every result carries provenance | §6.3, [§11.4](../mcp/sandbox.md) |
| U-04 | Raw data is immutable; the normalized layer can be rebuilt | §6.3 |
| U-05 | No telemetry; outbound calls are on the allowlist | §6.3 |
| U-06 | Single container, single data folder | §6.3 |
| U-07 | Everything in the repo is in English | §6.3 |
| U-08 | Secrets are never shown back | §6.3 |
| U-09 | Project isolation | [§3.4](../product/project-isolation.md), §6.3 |
| S-10, S-11 | Personal/restricted data exposure policy; network path inventory and SSRF | §15.2 |
| V-08 | Lake file count limit | §8.3 |
| T-01…T-08 | Process model, idempotency, stream declaration, determinism, migration, version lock, HTTP layer, API version constant | §7.7 |
| V-01…V-08 | Append-only raw (with the erasure exception), replacement rules + provenance, time, money, caveats, short-retention sources, deterministic matching | §8.3 |
| S-01…S-09 | Secrets, sandbox, authentication, repo, write protection, panel, container, untrusted text, HTTPS | §15.2 |

## Product and user experience invariants

| # | Invariant | Enforcement |
|---|---|---|
| U-01 | MIA does **not compute** business metrics, scores, signals or forecasts. The `core`, `link` and `hist` layers have no derived business metric columns. Values that the source computes itself are presented raw, with the `vendor_computed` label. | `metrics:guard` (forbidden column name and expression patterns, warehouse SQL scan) + review checklist |
| U-02 | Nothing is written to any ad account without a human approval that is recorded in the panel and given per action, after panel re-authentication. No MCP tool approves or executes; an MCP tool may only open a human approval channel bound to the panel credentials, per action ([ADR-0044](adr/0044-human-approval-over-mcp.md), owner decision M31 option 1, 2026-12-21). | `writes:guard` (the executor can only be called from the approval service; static import check; the review page of `actions_review_link` calls `reauthenticate` before every `approve`, an AST check, P17.27; no MCP output schema has an approval ID or signature field) + scenario test (`test_review_link_approves_once_after_reauthentication`) + `mcp:parity` (every approval route stays a `panel-only: approval` exception row; `TOOLS`, which `writes:guard` checks, equals the live list) |
| U-03 | Every result given to the agent carries provenance: tables used, last pull time, restatement window, source caveats. The structured form lists every caveat; the text form quotes the table-wide caveats and those of the columns a query references and counts the rest ([ADR-0042](adr/0042-targeted-caveat-footer.md)). | `mcp:conformance` (output schema) |
| U-04 | Raw data is never modified or deleted (except under the retention policy). The normalized layer can always be rebuilt from raw. | `warehouse:rebuild` test |
| U-05 | There is no telemetry and no "phone home". Every outbound HTTP request passes through the domain allowlist that the connector declares. Update checks are off by default and opt-in. OAuth Client ID Metadata Documents are the one fetch outside a connector allowlist, through the restricted fetcher ([ADR-0031](adr/0031-cimd-restricted-fetcher-outside-the-connector-allowlist.md)). | `egress:test` |
| U-06 | The installation runs with a single container and a single data folder. No additional service (database server, queue) is required. | `verify:smoke` (in a clean environment) |
| U-07 | The panel and MCP language is English; all text in the repo is English. | `lang:check` (scan for Turkish characters in docs and UI strings) |
| U-08 | Once the user's credentials are saved, they are never shown in plain text again, neither in the panel nor in MCP. | Scenario test + S-01 |
| U-09 | Project isolation: every `core`/`hist`/`link` row carries a `project_id` derived in the model; MCP data tools, resources, metadata, sample rows, error messages and caches return no data outside the selected project; write proposals can only be made on entities assigned to the project; project memory (notes, revisions, held writes, full-text search, link, duplicate and broken-link hints) is read and written only inside the selected project, another project's slug answers like a missing one, and deleting a project deletes its memory (P18.15); portfolio scope must be requested explicitly. | `isolation:test` + `scn_project_isolation` |

## Technical invariants

| # | Invariant | Enforcement |
|---|---|---|
| T-01 | Only the writer process writes to `mia.duckdb`. Agent queries run only in the query worker, on the published read-only generation. | Architecture test + `sandbox:test` + SP-01 (ingestion continues during a worker OOM) |
| T-02 | Every connector is idempotent: pulling the same window twice does not change the `core` result (V-02 replacement rule); it only adds a version to `hist`. | `connector:contract` |
| T-03 | Every stream **declares** its restatement window, history depth, cursor type and rate limit policy; the scheduler follows them. | Connector schema validation |
| T-04 | Warehouse models are deterministic and can be rebuilt from raw, from scratch. | `warehouse:rebuild` |
| T-05 | Schema changes are versioned; migrations are forward-only and are tested with fixture data from the previous version. | `migrations:test` |
| T-06 | Dependency versions are locked (`uv.lock`, `pnpm-lock.yaml`). The DuckDB version is the stable release approved in the ADR: initially **2.0.0** (on 2026-10-30, 2.0.1 is only a dev pre-release); when a patch release ships, it is upgraded if the SP-01 tests pass. MCP Python SDK 2.x. | `deps:check` (against the version list in the ADR) |
| T-07 | External API calls are made only from the connector layer; no other module opens an HTTP client directly. | Import rule (import-linter) |
| T-08 | Each external API version is defined in a single constant inside the connector; a version migration is a single PR. | `connector:contract` |

## Data invariants

| # | Invariant | Enforcement |
|---|---|---|
| V-01 | A raw pull file is written once and never modified. **Two exceptions:** (1) the user's retention policy, (2) a personal data erasure request (`mia purge --user-key …`): the affected Parquet files are rewritten by following the identity mappings; derived tables, caches, proposal evidence and logs are cleaned; a "suppress on restore" list is kept for backups; the same record is not ingested again on re-pull. Each erasure is written to `meta.retention_log` as a record that does not contain the erased content. Compaction (V-08) does not break this rule: the merged file is a new object with a manifest. | Lake writer API + `erasure:test` |
| V-02 | Every fact row carries `source`, `stream`, `account_id`, `pulled_at`, `pull_id`, `source_revision`. Every stream declares a **replacement rule**: `append` (event log), `keyed_upsert` (the newest source revision per key) or `replace_scope` (a scope, e.g. account × day, is replaced **in full** on each pull). For `replace_scope` streams, `core` consists of the rows of the **newest completed pull** that covers that scope; a row that disappears in a new pull leaves `core` and stays in `hist` with `retracted_at`. Precedence is determined not by `pulled_at` but by the source's own revision order (`processingDate`, GCS `generation`, report time). An empty result is also an explicit "empty scope" record. An incomplete pull (with truncated pagination) is never published. | Model template + `catalog:check` + `replacement:test` (disappearing row, truncated pagination, out-of-order download, `as_of`) |
| V-03 | Time: every event timestamp is stored as UTC `TIMESTAMPTZ`. The day the source reports, `source_date` (in the source's time zone), and `source_tz` are also stored separately. No model redistributes days across time zones. | Model template + test |
| V-04 | Money: amounts are stored as `DECIMAL(38,9)` + `currency` (ISO 4217), in the currency the source provides. If the source also provides the USD equivalent, it is kept in a separate column (`*_usd`) and marked `vendor_reported`. MIA does not convert currencies; it provides `core.fx_rates`. | `metrics:guard` + schema test |
| V-05 | The source's privacy and thresholding warnings (GA4 `subjectToThresholding`/`samplingMetadatas`, Apple's <5 user threshold, AppsFlyer row limit warning) are stored at the row or pull level and are visible in the catalog. | `connector:contract` |
| V-06 | Sources with short retention (MAX 45 days, AppsFlyer raw 31-60 days, ASC Analytics ~35 days, BigQuery sandbox 60 days, Google Ads `change_event` 30 days, Apple Ads change history 6 months, Meta `activities`) are pulled at least daily. A missed day is retried automatically before the window closes; if the window closes, the day is written to `meta.gaps` as a permanent gap. | Scheduler test + `meta.gaps` |
| V-07 | Identity matching (link) is done only from keys that the sources report themselves. No probabilistic (fingerprint) matching is done. | Review + test (`backend/tests/unit/test_identity_links.py`, P7.03) |
| V-08 | The number of lake files is bounded: one file per pull, month partitions, compaction on by default, no file for an unchanged pull. | `perf:bench` (file count and open time) |

## Security invariants

| # | Invariant | Enforcement |
|---|---|---|
| S-01 | All credentials are stored in `state.sqlite` with envelope encryption (a data key per record, AES-256-GCM, wrapped with the master key; rotatable via `key_id`). The master key is in a file separate from the data (`0400`). Secrets are not logged and are not read back through MCP or the panel. | `secrets:test` (log redaction, API response scan) + gitleaks |
| S-02 | Agent SQL cannot be run through any path other than the [§11.4](../mcp/sandbox.md) sandbox. | `sandbox:test` |
| S-03 | MCP and the panel always require authentication. The panel binds to `127.0.0.1` by default. The one exception is the single-use admin setup page, authenticated by its link and the bootstrap token until the admin password exists ([ADR-0045](adr/0045-mcp-bootstrap-and-admin-scopes.md), M33 option 2). | `verify:smoke` + configuration test + `mcp:parity` (sign-in and session routes stay `panel-only: session` exception rows) |
| S-04 | Repo reads happen only on registered repos and with protection against path escapes; denied file patterns are not read. | `repo:test` |
| S-05 | Write actions do not count as "applied" until they have passed the guardrails, the staleness check and read-back. The write master switch is off by default. | `writes:guard` + scenario tests |
| S-06 | The panel password is stored with argon2id. Sessions are server-side, time-limited and revocable. Login attempts are rate-limited. CSRF protection is in place. | `panel:security` tests |
| S-07 | The container runs as a non-root user, with a read-only root file system (only `/data` and `/tmp` are writable) and with `no-new-privileges`. | `container:check` (compose + Dockerfile, in `invariants:check`) |
| S-08 | Free text from source data (reviews, campaign names, event parameters) **and repo content** (code comments, README, file contents) is marked as "untrusted data" in tool output. The instructions warn the agent not to follow commands in these texts. In the panel, the proposal rationale appears as plain text, below the before/after diff read from the platform, and separately from it. | `mcp:conformance` (including the injection set with repo content) |
| S-10 | Personal and restricted data: each column has a `pii_class` and an `mcp_exposure` (`show` / consistent `hash` / `hide`) value. Defaults: advertising IDs (IDFA/GAID) and direct identifiers are `hash`; fields whose contract restricts onward sharing (e.g. Meta AMM row-level data) are `hide` until M-12 is resolved. There is a per-token table allowlist and a "turn off user-level tables" switch. The hash is consistent; the agent can do joins. | `isolation:test` + `secrets:test` extension |
| S-11 | All network paths are inventoried: connector HTTP, gRPC (BigQuery Storage), git subprocesses, OAuth/CIMD metadata fetches, signed report download URLs. Every redirect and every resolved address is validated; private and link-local addresses are blocked; credentials are not forwarded on a redirect to a different host. A separate, restricted fetcher is used for CIMD (SSRF). | `egress:test` + `ssrf:test` |
| S-09 | HTTPS is mandatory for remote access. The panel does not accept a public URL over HTTP. | Configuration validation (`test_settings_api.py`); `container:check` keeps the `public` profile's Caddy HTTPS-only ([remote access](../operations/remote-access.md)) |
