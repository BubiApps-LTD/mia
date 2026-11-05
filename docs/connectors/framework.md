# Connector framework

> Last updated: 2026-11-05 — P11.13 · Source: blueprint §9.1, §9.2, §9.3, §9.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Contract

Each connector lives under `mia/connectors/<id>/` and declares the following (Python class + `connector.yaml`):

| Field | Content |
|---|---|
| `id`, `display_name`, `category` | E.g. `meta_ads`, "Meta Ads", `ads` |
| `api_version` | A single pinned version (T-08) |
| `auth` | Type (`oauth2_user` / `service_account` / `api_key` / `jwt_es256` / `none`) + credential JSON schema (the panel form is generated from it) + links to the official setup guides |
| `egress_domains` | Allowed domain names (U-05) |
| `discover()` | Finds accounts, apps, properties and campaigns |
| `test_connection()` | Verifies the credential and permissions with a minimal call; reports a missing permission by name |
| `streams[]` | List of streams (below) |
| `live_get(entity)` | Live entity read (ad networks only): `async live_get(entity) -> LiveEntity(entity, fields, read_at)` with the fields the write actions touch; an entity outside the connection is `EntityNotFoundError` (a `LookupError`); both types live in `connectors/base/live.py` (Google Ads since P4.09, Meta Ads since P4.11, Apple Ads since P4.12, TikTok Ads since P6.04) |
| `writes[]` | Supported write actions; each has `validate()`, `build_payload()`, `apply()`, `read_back()`, `inverse()` ([§12](../writes/approval-engine.md)). As built: a `WriteSpec` per action type plans the change (`mia.actions.spec`), the connector's `async apply_write(DispatchRequest)` sends it (`mia.actions.dispatch`, called only by the executor), and read-back is `live_get`; a write request goes out through `HttpClient.send_once` (one try, no retry or redirect; P9.06) |
| `rate_limit` | Bucket policy: requests/second, requests/hour, quota headers, backoff |

**Stream declaration:**

| Field | Meaning |
|---|---|
| `name` | E.g. `insights_daily_country` |
| `cursor` | `date_window` / `updated_since` / `file_listing` / `report_instance` / `full_snapshot` |
| `max_window` | Maximum number of days in a single request (TikTok 30, Apple Ads daily 90, MAX 45…) |
| `backfill_depth` | Oldest date the source allows (Meta 37 months, ASC Sales daily 365 days…) |
| `restatement_days` | Number of days re-read backward on each pull (publication delay and the source's restatement policy) |
| `replacement` | `append` / `keyed_upsert` / `replace_scope` + scope definition (e.g. `account × source_date`) and the `source_revision` field (V-02) |
| `attribution_lookback` | Attribution/conversion window at the source (e.g. up to 90 days per conversion action in Google). The restatement window is **separate** from this: publication delay ≠ attribution maturity. Where possible, the window is derived from the user's actual settings (e.g. `ConversionAction.click_through_lookback_window_days`). |
| `deep_reconcile` | Infrequent deep re-pull for older periods outside the restatement window (default: once a month, last 90 days); differences enter `hist` as a new revision |
| `schedule` | Default frequency (e.g. every 6 hours) and the source's data publication time (e.g. ASC daily reports ~08:00 PT) |
| `retention_window` | Period after which data disappears at the source (V-06) |
| `schema` | Arrow schema + raw field mapping |
| `caveats` | `meta.caveats` text |

## Base implementation

`backend/mia/connectors/base/` (P1.11) is the only module in `mia` that may import an HTTP library (T-07: import-linter forbids `httpx`/`httpx2`/`requests`/`urllib3`/`aiohttp` everywhere else, and only `mia.connectors.*` may import `base.http`).

- **`connector.yaml` schema** (`spec.py`, T-03): top-level keys `id`, `display_name`, `category` (`ads`, `ad_revenue`, `revenue`, `store`, `analytics`, `mmp`, `reference`), `connection_level`, `api_version` (must equal the connector's `API_VERSION` constant, T-08), `auth` (`type`, JSON-schema `credential_schema` with `type: object` whose properties are all `type: string` with an optional valid `pattern` and a non-empty string `enum`, `guides`: at least one `{title, url}` with an https URL and a title of at most 60 characters that names where the link leads (the panel's link text, e.g. "Adapty docs: S3 export"; never a number like "guide 2" and never "(optional)", P13.14), optional `steps` for the source card's guide: `{text, url?}` with an https console link, optional `notice`: a constraint the card states first, optional `setup_minutes` 1-120: about how long getting the required fields takes, shown on the catalog tile as "~N min"; `sign_in_field` (required for `oauth2_user`, refused otherwise): the optional credential property the browser sign-in fills (`refresh_token`, TikTok's `access_token`), so the panel reads "Needs sign-in" until it is there (P13.25); a property `title` never says "(optional)", the panel adds it once to every field not in `required`), `egress_domains` (host names; `*.example.com` covers subdomains only), `rate_limit` (`requests_per_second`, optional `requests_per_hour`, `quota_headers`, `retry_after_headers`, `max_inline_wait_seconds` ≤ 900) and `streams[]`. Each stream must declare `name`, `cursor`, `max_window_days`, `backfill_depth_days`, `restatement_days`, `replacement` (`mode` + `scope`, optional `source_revision`), `schedule` (`every` as `30m`/`6h`/`1d`, `publication_lag_days`, optional `publication_time` + IANA `publication_tz`) and `retention_window_days` (`null` = kept indefinitely); `attribution_lookback_days`, `deep_reconcile` (default every 30 days, last 90) and `caveats` are optional. Unknown keys, wrong types and inconsistent values (history deeper than retention, restatement longer than history, a replace scope without a scope) are rejected with every problem listed. `StreamSpec.plan()` gives the scheduler's `StreamPlan`.
- **User OAuth** (`card.py`, `pkce.py`, P4.08): an `oauth2_user` connector also implements `UserOAuthConnector`: `authorization_url(credential, redirect_uri, state, code_challenge)` and `async complete_authorization(credential, code, redirect_uri, code_verifier) -> fields to store` (the refresh token; TikTok's permanent access token since P6.04, without PKCE); `pkce_pair()` makes the S256 pair the panel keeps until the code comes back ([panel](../panel/panel.md#source-cards)).
- **Source card** (`card.py`, P2.06): a connector the panel connects implements `CardConnector`: `spec`, `async test_connection(credential) -> ConnectionCheck(message)` and `async discover(credential) -> [DiscoveredPart(selector_type, selector_value, label)]`, raising the shared error kinds; `readable_error()` turns a kind into the card's reason and fix link ([panel](../panel/panel.md#source-cards)).
- **HTTP client** (`http.py`, U-05): `make_client(egress_domains, transport=None, rate_limit=...)` returns an async client (`await client.get(url)`, `await client.request(...)`; httpx async underneath). Every request and every redirect hop must be https on port 443 to an allowlisted host, else `EgressRefused` before the transport sees it; credential headers are dropped when a redirect leaves the origin; at most 5 redirects. The network transport (`HttpxTransport`) applies the SSRF policy (S-11) to the resolved addresses and connects only to them, TLS-verified for the original host, without environment proxies. A network client must be given the connector's declared `rate_limit`. With `max_body` the transport streams the body and stops past that many bytes (`ResponseTooLarge`). **Restricted fetcher** (`fetch.py`, P10.02, S-11): `RestrictedFetcher.get_json(url)` fetches one small JSON object from a URL an outside party chose (OAuth Client ID Metadata Documents): `GET`, https on port 443, no user info or fragment, the SSRF policy with pinned addresses, no redirect followed, only `Accept` sent, 5 seconds, 5 KB, JSON media type, status 200; every refusal is `FetchRefused`. It has no `egress_domains` (the host is the client's own) and is used only by `mia.oauth.cimd`.
- **Error kinds and retry table** (`errors.py`, `retry.py`): 401 `AuthError`, 403 `PermissionMissing`, other 4xx `RequestRejected`, 429 `RateLimited`, 408/5xx/transport failures `TransientError` after 3 in-request tries (full-jitter backoff from 0.5 s, cap 8 s), unreadable JSON `BadResponse`, connector-raised `NotPublished`. `RequestRejected` and `TransientError` carry the last answer's `body` and `headers`, so a connector whose source explains an error there can refine it (Meta's error codes and usage headers, P4.10). A 429 is retried in-request only when the source names a wait (`Retry-After`, `RateLimit-Reset`: seconds or HTTP date) no longer than `max_inline_wait`, up to 3 tries; otherwise `RateLimited` carries the wait. `job_signal()` maps a kind to the scheduler: `RateLimited`/`NotPublished` → `RetryLater` (default 60 s / 1 h), auth, permission, egress and request errors → `StopJob`, the rest stays transient.
- **Request buckets** (`ratelimit.py`): per-second token bucket plus an optional rolling hourly budget per connection; a 429 pauses the bucket; a wait longer than `max_inline_wait` raises `RateLimited` instead of sleeping. Last-seen `quota_headers` values are kept on the client.
- **Windows** (`windows.py`): `pull_window()` = `[last_successful_end − restatement_days, today − publication lag]` clipped to the history depth; `split_window()` cuts it into consecutive `max_window_days` chunks, oldest first. `attribution_window(lookback)` = `[today − lookback, today − restatement_days − 1]` clipped to the history depth (the older days still maturing; `None` when the lookback is not longer than the restatement window) and `deep_reconcile_window(last_reconciled)` = `[today − depth_days, today − publication lag]` when none ran yet or `every_days` passed, else `None` (P4.09). `backfill_windows()` cuts a history window into `max_window_days` chunks newest first, aligned to its end, so the last month comes first (P4.10).

## Pull loop

1. When a stream's `next_due` time arrives, the scheduler queues the job.
2. The window is computed: `[last_successful_end − restatement_days, today]`, split into `max_window` chunks.
3. `fetch` is called for each chunk. Arrow batches stream to the lake writer (the full data set is not held in memory).
4. A successful chunk is written to `meta.pulls`, and the cursor advances.
5. When all chunks of the stream are done, the warehouse builder runs the related models incrementally.
6. Backfill proceeds backward from the newest day, at low priority. This way a new user sees current data in the first hour.
7. **Gap scan:** Daily, `meta.coverage` is compared with the expected days; missing days are re-queued (V-06).

## Scheduler

Implementation: `backend/mia/scheduler/` (P1.10; ADR-0004). The queue is the `jobs` table in `state.sqlite`; the loop runs in the writer process.

- **Priorities** (lower runs first): manual `sync_request` 0 · scheduled pull (and hourly `repo_sync`, P8.02) 10 · gap fill 20 · daily gap scan and lake maintenance 30 · backfill 40. Within a priority the newest window runs first.
- **Per-source buckets:** each source has a token bucket on job starts plus a concurrency limit (default: 1 start per minute, 1 running job), so one source never starves the others. A `RetryLater` from a handler (rate limit, report not yet published) re-queues the job after the wait without using an attempt and blocks new starts for that source for the same time. Request-level rate limits inside a job belong to `connectors/base`.
- **Planners (P8.02):** a `Scheduler` takes `planners`, callables that queue their own due jobs on every tick; repo sync uses one for the hourly `repo_sync` jobs ([GitHub](../integrations/github.md#implementation)). The app (`mia.app.create_app`) starts a `Scheduler` in its lifespan with the repo-sync planner and handler, the connector pulls (P11.13, below), `REPO_BUCKET` and `only_handled=True`: it dispatches and recovers only the kinds it has a handler for, so other queued jobs wait instead of failing. It ticks every 30 s and waits up to 30 s for running jobs on shutdown; the test suite switches it off (`RUN_SCHEDULER`).
- **Connector pulls in the app (P11.13):** `mia.connectors.pulls.ConnectionPulls` gives the app's scheduler the saved connections. `plans` may be a callable the scheduler asks on every tick: every `active` connection with a saved credential whose connector ships gets its declared streams through `ConnectionStreamStore.plans` (streams switched off dropped, schedule overrides applied); the demo's connections (no credential) are never planned, an `untested` one only runs what "Sync now" queued. The `pull`, `backfill` and `gap_fill` handlers are one handler wrapped in `credential_guard`, and `held=credential_hold` holds rejected or disconnected connections (J-09). A job decrypts the connection's credential in the writer (U-08, T-01), builds the connector with it, calls its `pull_stream_to_lake(client, writer, stream, start, end)` with a client from `make_client` (declared egress domains and rate limit) and then runs `refresh_warehouse`, so the pull is published; a failed warehouse run is logged and the next pull's run publishes the data. The window: a dated job's own window; for a scheduled or manual pull `pull_window` from the newest day this connection itself pulled (`ConnectionStreamStore.last_pulled_day`: its jobs' `window_end`, or for a pull that chose its window the day it finished minus the publication lag; never another connection's lake files, U-09); a `full_snapshot` stream pulls today. A connector without `pull_stream_to_lake` stops its job at once with "MIA can't pull … in this version yet", which the panel shows as Sync failed. The app has no coverage for the gap scan yet, so it does not gap-scan or queue backfills on its own.
- **Backfill:** split into `max_window` chunks and queued at the lowest priority, newest chunk first.
- **Retries:** any other error is transient: exponential backoff from 30 s plus jitter, failed after 5 attempts. `StopJob` (credential error, missing permission) fails at once. The stored error text passes the vault redactor (S-01). Jobs left `running` by a crash go back to the queue at startup (T-02 makes the re-run safe).
- **Daily gap scan (V-06):** compares the covered days of every stream with the expected days (`expected_from` or the oldest covered day, up to today minus the publication lag). A missing day still inside the source's `retention_window` is recorded as an `open` gap and re-queued as a gap-fill job; one older than the window becomes a `permanent` gap, which never reopens. Covered days close their open gaps. The records live in the `gaps` table of `state.sqlite` and are what `meta.gaps` publishes.

## Errors and retries

| Situation | Behavior |
|---|---|
| Rate limit (429, `RESOURCE_EXHAUSTED`, Meta BUC, TikTok 40100) | Wait according to the source's header (`Retry-After`, `RateLimit-Reset`, `X-FB-Ads-Insights-Throttle`); adapt the bucket policy |
| Transient error (5xx, timeout) | Exponential backoff + jitter, at most 5 attempts |
| Credential error (401/403, revoked token) | Stop the stream; set the source status to `auth_error`; the panel and `mia_overview` report it (J-09; see [expired credential](#expired-credential-j-09)) |
| Missing permission | `test_connection` message + the name of the missing permission |
| Schema change (unexpected column) | Raw data is still written (flexible types); the normalized model ignores the unknown column; `meta.pulls.warnings` |
| Report not ready yet (ASC 404, MAX before 08:00 UTC) | "Not yet published" status; retry at the next publication time |

## Expired credential (J-09)

Implementation: `mia.connectors.base.jobs` (P4.13). A connection's pull handler is wrapped in `credential_guard(handler, ProjectStore)`; the scheduler gets `held=credential_hold(ProjectStore)` and the gap scan `mia.lake.coverage.LakeCoverage` (a day is covered when a complete pull's window contains it, an empty pull included; per connection the source and, optionally, every account it pulls).

1. A pull ends in `AuthError` (401, revoked or expired token, missing permission): the job fails at once (`StopJob`, no retry) and the connection's status becomes `auth_error`. The source card turns red; `mia_overview` and `project_overview` warn that the credential was rejected and the data ends at the last successful pull; `sync_status` shows the stream's error, failed job and overdue `next_due`.
2. While the status is `auth_error` the connection is **held**: none of its streams is queued, its queued jobs (backfill, gap fills) wait, the daily gap scan leaves it out and `next_due` does not move. The source gets no request with the rejected credential.
3. Saving a new credential sets the status `untested` (the hold ends); a passed connection test sets `active`.
4. On the first tick after the hold ends, the scheduler gap-scans the connection at once: the missed days still inside the source's retention window are recorded as open gaps and queued as gap fills, older ones as permanent gaps. The overdue scheduled pull re-reads from its last successful day (`pull_window`: restatement window). The next daily gap scan closes the gaps the fills covered, so no day is left out.

A `PermissionMissing` marked `optional` (a 403 on a stream the connection can run without, such as RevenueCat Charts or its export bucket) stops only that job: the credential is valid, so the connection keeps its status and its other streams keep being pulled. A restart while held forgets which connections were held; the daily gap scan then re-queues their missed days instead of the first tick. Other connector errors only become their scheduler signal (`job_signal`). Scenario: `scn_expired_credential_recovery`.

## Authentication types

| Type | Sources | Panel flow |
|---|---|---|
| OAuth2 (the user's own Google Cloud OAuth client) | Google Ads, AdMob, (optional) GA4/BigQuery | The user creates their own OAuth client (guide). MIA performs the redirect with loopback/PKCE and stores the refresh token. In a remote install, the redirect address is set up through the "public URL". |
| Service account JSON | GA4, BigQuery, Google Play (GCS + Reporting API + Publisher API) | Upload the file; MIA lists the required roles and tests them |
| ES256 JWT | App Store Connect (API key), Apple Ads (client secret JWT) | Upload or paste the `.p8` + IDs; MIA regenerates the token on every run |
| Long-lived token | Meta (system user), TikTok (advertiser OAuth → permanent token), RevenueCat v2 secret, Adapty, Superwall, MAX report key, AppsFlyer v2, Adjust, Tenjin, GitHub fine-grained PAT | Paste + test |
| Cloud bucket credential | RevenueCat Scheduled Export, Adapty S3/GCS, Adjust raw | Read-only credential for the user's own bucket (S3/GCS/Azure) |
| None | ECB FX | — |

**Connection level ([§3.4](../product/project-isolation.md)):** Each connector declares `connection_level` (`account` or `project`). An account-level connection is set up once and can be bound to many projects; the pull runs once per connection, and rows get a `project_id` according to the bindings. A project-level connection writes only to the project that owns it.

**Write credentials are separate (D-13).** Different tokens or scopes can be kept for reading and writing. The write scope is requested only when the user completes the "enable writing" step. Examples: Meta `ads_management`, the Apple Ads "API Read & Write" role, Google Ads OAuth (same scope; writing can be disabled per action). As built (P9.05): the write credential is the vault record `connection_write.<id>`, saved by the panel's "Enable writes" step (tested pasted credential, or a second OAuth sign-in with `purpose: "write"`), and only the write dispatcher uses it ([approval engine](../writes/approval-engine.md#as-built-p905)).
