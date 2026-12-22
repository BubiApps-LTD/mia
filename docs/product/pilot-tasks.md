# P11 pilot task specs (P11.10–P11.80)

> Last updated: 2026-12-22 — P11.80 added; 2026-12-07 — P11.77 outcome; 2026-12-05 — P11.31 outcome; 2026-12-04 — P11.73, P11.72 and P11.59 outcomes; 2026-12-03 — P11.05 review (P11.74 folded back into P11.05; P11.61, P11.62, P11.68–P11.70 moved from TODO; P11.73, P11.74 added in P11.05)
> Source: P11 tasks in [TODO](../../TODO.md); kept here so TODO stays within its budget.

## P11.10 — eval_agent_pack checks app and country breakdowns on their own.

`evaluate()` (`backend/tests/eval/evaluator.py:238`) never checks Q-01's app breakdowns and checks country amounts only by their sum, so fabricated app values or every amount on an invalid country still pass; compare each app/platform and country row with the known truths; test with a tampered answer. Source: P11 phase review (late review, P11-RX-1).

## P11.11 — eval_agent_pack checks the Q-08 attribution figures.

`evaluate()` (`backend/tests/eval/evaluator.py:284`) never validates `claimed_installs`, `paying_users` and `paying_users_with_claim`, so negative or impossible figures (or a regression that loses every user-to-claim match) pass; compare them with independent expectations from the demo truths; test with a tampered answer. Source: P11 phase review (late review, P11-RX-2).

## P11.12 — Known-truths format paragraph describes version 3.

The 'Known-truths format (P0.14)' bullet in `docs/connectors/testing.md:12` still describes version 1 (`{"format", "version": 1, "seed", "computed_by_mia", "spend", "installs", "cohort_revenue"}`), while `backend/mia/demo/truths.py:34` writes version 3 with `country` on spend and cohort rows, `installs_claimed` on spend rows and a `paying_users` list; the 'Demo generator v1 (P1.13)' bullet already says version 3, so the file contradicts itself and a truths file built from the P0.14 bullet is rejected by the loader. Update the bullet to the version 3 shape. Source: P11 phase review.

## P11.13 — Connector pulls run in the app's scheduler.

The app's in-process scheduler (`backend/mia/app.py`, `Scheduler(..., {JobKind.REPO_SYNC: repo_sync.handle}, only_handled=True)`) has no handler for `pull`, `backfill` or `gap_fill` jobs and no `StreamPlan`s for the saved connections, so no connector is ever pulled on the pilot server: a scheduled pull is never queued, a "Sync now" pull (P13.18) waits in the queue and the panel truthfully shows "First sync queued". Register the connections' plans (`ConnectionStreamStore.plans`, held by `credential_hold`) and one pull handler per connector wrapped in `credential_guard` that decrypts the credential in the writer, writes the pull to the lake and triggers the warehouse run (T-01, U-06); test that a queued manual pull of a fake connector runs and the connection reaches "Data available". P11.03 needs it. Kaynak: P13.18 (found while building Sync now).

## P11.14 — Pilot connectors pull through the app.

The app's scheduler pulls a connection only through its connector's `pull_stream_to_lake(client, writer, stream, start, end)` (P11.13, `backend/mia/connectors/pulls.py`); RevenueCat, App Store Connect, Google Play, GA4 and Google Ads have per-stream `pull_*_to_lake` methods but no such entry point, so their jobs stop with "MIA can't pull … in this version yet". Add the entry point to each pilot connector (per-stream dispatch, the arguments it needs from the credential or the connection's bindings), queue the history backfill of a newly verified connection (`enqueue_backfill`, newest first) and give the app's scheduler a per-connection gap-scan coverage; test each with its fake API. P11.03 needs it. Kaynak: P11.13.

## P11.15 — Superwall's paywall_configs stream pulls through the app.

`connector.yaml` declares the full_snapshot stream `paywall_configs`, so the app's scheduler plans it and calls `SuperwallConnector.pull_stream_to_lake(..., 'paywall_configs', ...)` (`backend/mia/connectors/pulls.py:153`), but that method only handles `history_start` and `DATA_STREAMS` (events, transactions, hourly_summary) and raises `KeyError`; the scheduler treats it as transient, retries 5 times, ends FAILED every day, the panel shows a permanent 'Sync failed' and `hist.paywall_config` never reaches the lake. Dispatch `paywall_configs` to `pull_paywall_configs_to_lake` (and make an unknown stream a `ConnectorError`, not `KeyError`); test a planned `paywall_configs` pull with the fake API. Kaynak: P11 faz review.

## P11.19 — Apple Ads ACL and account on the real Platform API shape.

The owner's real account (2026-11-05, read-only probe) answers `GET /v1/acls` with `{"result":{"acls":[{"roles":[...],"adAccount":{"id","name","orgId"}}]}}` and currency/time zone only from `GET /v1/ad-accounts/{id}` (`timezone`, `currency`); the connector expects `data[].adAccountId/currency/timeZone/roleNames`, so `test` and `discover` fail with PermissionMissing. Parse the real shape, accept every read-capable role (Admin, API Account Manager, API Campaign Manager — returned by the real account though missing from Apple's role table —, API Account Read Only, Limited Access: API Read & Write, Limited Access: API Read Only), make `test` and `discover` report the same reason; fake API and a redacted `acls` fixture follow the real shape (no real names or IDs). Kritik yol. Kaynak: P11.19 probe (owner gave Apple Ads API access 2026-11-05).

## P11.20 — Apple Ads entities through /query.

Every answer is wrapped in `result`; lists are `POST /v1/<entity>/query` with filters, sorting and `pagination:{offset,pageSize,fetchTotalCount}` in the body (`GET /v1/campaigns` is 404); campaigns, ad groups and keywords (`POST /v1/keywords/query` with an `adGroupId` filter) on that envelope; fake API and fixtures follow. Kritik yol.

## P11.21 — Apple Ads reports and insights on the real shape.

Report and insights requests take `timeRange`/`filters`/`sorting` and answer in `result` with `pagination`; impression share and search term popularity included; daily report history depth recorded in the connector doc. Kritik yol.

## P11.22 — Apple Ads audit history and scheduler pulls.

Audit history on the real shape; then `pull_stream_to_lake`, history backfill and gap scan for Apple Ads like the other pilot connectors (P11.14); fake API test that a queued pull reaches "Data available". Kritik yol.

## P11.23 — Apple Ads write paths re-checked.

P9.08 writes against the real Platform API shape (bulk create `/v1/keywords/bulk-create` with `items[{correlationId,data}]`, PUT bodies without the entity wrapper); fake API follows; no real write (U-02, K4 rows only with the owner's approval). Kritik yol.

## P11.24 — Apple Ads in the pilot docs.

docs/connectors/apple-ads.md "Not verified yet" items replaced by what the real account showed; pilot docs: Apple Ads in the pilot for Simple Kashbok (owner 2026-11-05, ADR-0033 note), Q-05 no longer stated as unsupported in P11.05; `docs-verified` label removed for Apple Ads.

## P11.25 — Apple Ads entity queries on the probed shape.

The P11.21 read-only probe (2026-11-05) found the P11.20 entity query refused by the owner's real account: `sorting` takes `{field, order: ASC}` (HTTP 400 `Unrecognized field [sortOrder]`), and campaigns carry `promotedObjectId`, `dailyBudget` and `targeting` instead of `adamId`, `dailyBudgetAmount` and `countriesOrRegions` (search term popularity reads its countries from them). Fix the query body and the campaign, ad group and keyword parsing on the real shape; fake API and `entities_query.json` follow. The P11.24 probe adds: filters take `value` (`values` is HTTP 400 `REQUEST_UNRECOGNIZED_PROPERTY`), ad groups carry their bid in `bidStrategy.bid` and keywords in `bid`, and `POST /v1/negative-keywords/query` needs an `adGroupId` condition, so a campaign's own negative keywords (`live_get` of a campaign) are `campaignId` `EQUALS` plus `adGroupId` `IS_NULL` ([apple-ads](../connectors/apple-ads.md)). The query body (`order`, `value`, campaign negatives with `adGroupId IS_NULL`) was fixed in P11 review r1 (08800cd); the parsing is still open: P11 phase review (P11-R0-2, `backend/mia/connectors/apple_ads/entities.py:287`) found an ad group with `bidStrategy={bidStrategyType: MANUAL_CPT, bid: {...}}` raises BadResponse because `text()` rejects objects, campaigns with `promotedObjectId`, `dailyBudget.value` and `targeting.countryOrRegion` give NULL app/budget and empty countries, and keywords with `bid` give NULL bids; `live.py` parses the same way and follows. Kritik yol. Kaynak: P11.21 probe, P11.24 probe, P11 faz review.

## P11.26 — Apple Ads writes send the Platform API field names.

P11.23 removed the entity wrapper but `request_of` (`backend/mia/connectors/apple_ads/writes.py:533`) still sends the legacy fields: `set_daily_budget` with `after.daily_budget=60` USD emits `PUT campaigns/1` with `dailyBudgetAmount`, and the builder keeps `countriesOrRegions`, `defaultBidAmount` and `bidAmount`, so the real API refuses approved writes. Send `dailyBudget`, `targeting.countryOrRegion`, `bidStrategy` and `bid` as the connector doc records; fake API refuses the legacy fields; read-back reads the same fields as P11.25; no real write (U-02). Kritik yol. Kaynak: P11 faz review.

## P11.27 — Apple Ads pagination stops only at the advertised total.

`report_query` (`backend/mia/connectors/apple_ads/connector.py:421`) ends on an empty page even when `pagination.totalCount` says more rows exist: one row with `totalCount=2` followed by an empty page returns one row, and `pull_window_to_lake` publishes it as a complete `replace_scope` pull that removes stored rows (V-02). Raise a transient error when the rows read fall short of `totalCount` in the report, entity and audit loops, so nothing incomplete is published; fake API test with a short page. Kritik yol. Kaynak: P11 faz review.

## P11.16 — RUNLOG row with missing cells breaks gates:test.

The P13.16 row in `RUNLOG.md` (line 34, `/ceo-workflow panel UX round`) has 6 cells while the header has 9 (Artifacts, Risk/blocker, Handoff missing), so `infra/scripts/test_receipts.py::test_every_runlog_row_fills_all_cells` fails deterministically and K2 `verify:batch` is red (preexisting, not caused by P11.13). Fill the missing cells of that row (or correct it per the RUNLOG rules so the receipts test accepts it) and rerun `gates:test`. Kaynak: P11 faz review.

## P11.17 — Connect dialog: one click, a visible result, then it closes.

Pilot friction (owner, 2026-11-05): in the setup Sources step the owner pasted a RevenueCat key and clicked "Test and save"; a toast said it was added, but the dialog stayed open with an empty key field, so he could not tell whether it was saved and pasted the key twice more. Target flow for a key source: "Test and save" shows a busy state on the button ("Testing the key…" then "Saving…", inputs disabled, no double submit) → on success an inline "Connected · key works" state with the source logo for about a second → the dialog closes by itself and the list shows the source with its readiness; a shared source goes on to its Assign step instead of closing, never back to an empty form; on failure the typed key stays in the field with the error under it. Saving the same project-only source again replaces its key after a confirm instead of creating a second connection. Tests: unit for each state and the double-submit guard, e2e for setup and project Sources (dialog closed and source listed after one click). Review fix (P11.17 review): the key is tested before it is saved (`POST /api/sources/{source}/connect`), so a failed key saves nothing and no saved secret stays in a field (U-08); Replace key targets the connection Manage shows, and a replacement is refused for another project or source (U-09).

## P11.18 — "Save and exit" leaves the wizard, not the session.

Pilot friction (owner, 2026-11-05): "Save and exit" in the setup wizard signs out (`POST /api/auth/logout`), so signing in again lands on the same step. Rename it "Finish later" and send the owner to the panel (Projects) with the session kept and a "Continue setup" item at the top of the setup checklist that returns to the saved step; Sign out stays only in the account menu and the wizard header; tests that the session survives and the checklist links back to the step.

## P11.28 — Search and pagination in "Find apps and campaigns" discovery lists.

Pilot friction (owner, 2026-11-27): long discovery lists returned by "Find apps and campaigns" (Google Play, Google Ads, GA4) are hard to scan without filtering or paging. Add always-visible client-side search and pagination to every discovery list surface in the panel: `ConnectionChecks` in `panel/src/sources/provider-dialog.tsx` (Connect → Assign and Manage → Find apps and campaigns), the discovered parts table in `panel/src/connections/connection-page.tsx`, and the part picker in `panel/src/connections/assign.tsx` (searchable filter for free discovered parts). Requirements:
- Always render a search input (e.g. `Search apps, campaigns, or IDs`) whenever discovered parts are shown (even on short lists), filtering case-insensitively across display name, label, selector value/ID and detail text.
- Paginate the filtered list client-side (fixed page size, e.g. 10 rows per page) with Previous/Next controls and a `"Showing X–Y of Z"` count, a `"No matches for …"` empty state when nothing matches, and automatic reset to page 1 when the search query changes or discovery reruns.
- Updating an item's assignment state keeps the active search filter and current page (clamping only if the current page exceeds the last page).
- Accessible labels and keyboard navigation (WCAG 2.2 AA, axe clean), English UI copy (U-07), no business metrics (U-01).
- Tests: unit tests in `panel/src/sources/provider-dialog.test.tsx` and `panel/src/connections/connections.test.tsx` covering always-present search, case-insensitive name/ID filtering, multi-page navigation, page reset on search change, empty search results, and preserving filter/page on assignment; update `docs/panel/panel.md`.

## Pilot sync investigation (2026-11-27) — summary

The owner reported that the panel keeps showing "Sync failed", that it is unclear how often MIA syncs and that it seems to sync all the time (a sync about every 3 hours is expected), that a sync fails, recovers and fails again, and that an agent must be able to start a sync over MCP. A read-only investigation of the pilot (state.sqlite opened read-only, `docker logs`, the published generation opened read-only; 2026-11-26 ~23:40Z to 2026-11-27 00:15Z) found:

- **Nothing new has been published since 2026-11-26T00:22:45Z.** The current generation is 754, and its `meta.pulls` holds only `revenuecat` (182 pulls): App Store Connect, Google Play, GA4 and Google Ads data, all connected on 2026-11-26, has never reached agents. Every warehouse rebuild since then (380+) failed with DuckDB "Too many open files" (soft `nofile` 1024 in the container, about 13,000 never-compacted Google Play Parquet files), and each failure was swallowed, so the jobs ended `done` and the panel says "Data available" (P11.29–P11.33, P11.50).
- **"Syncing constantly" is the first-day history import plus one full rebuild per job.** 2,281 backfill chunks were queued on 2026-11-26 (1,952 still queued: ASC 1,201, GA4 572, Google Ads 170, Play 9); every job, including RevenueCat's no-op hourly `webhook_events`, waits for a full serialized rebuild (~36 s), so the queue drains at about 100 jobs an hour (P11.33, P11.36, P11.52, P11.53, P11.55).
- **ASC stops for about 20 hours every day.** A not-yet-published ASC report penalises the whole ASC rate bucket until 12:00 PT; on 2026-11-26 every ASC job waited from 00:26Z to 20:00Z, and the nightly gap scan restarted the freeze at 2026-11-27T00:02:49Z (P11.34).
- **The fail → OK → fail cycle is the status model, not the data.** "Sync failed" is hidden while any job of the connection runs, and a stream's state follows whichever job kind finished last, so the badge flips as backfill chunks start and stop while the same 12 feeds keep failing for permanent reasons: the unbound duplicate GA4 connection (7 feeds), ASC Analytics egress host, Play `releases` 403, Play `voided_purchases` and Google Ads `change_events` 30-day limits (P11.37–P11.43, P11.51, P11.54, P11.59).
- **No interval is "every 3 hours".** Each stream has a fixed `every` in its `connector.yaml` (1d ×56, 6h ×38, 12h ×6, 24h ×3, 1h ×5, 7d ×2, 3h ×2), and the panel only allows longer intervals (P11.45, P11.56, P11.57).
- **An agent cannot sync data over MCP.** `sync_request` re-pulls GitHub repositories only, and the pilot's only MCP token has the `read` scope (P11.44, P11.46, P11.47, P11.58, M27).
- **Deliberately not planned:** showing per-stream lake file counts in the panel (investigation finding F6, optional); the open-file limit, maintenance and linear writes (P11.29, P11.30, P11.53) remove the need for it now.

## P11.03 — Pilot install and backfill.

Pilot server on this machine (compose project `mia-pilot`, key in `~/.config/mia/pilot/`, tailnet-only `https://mia-pilot.example.ts.net:8790`, [pilot apps](pilot-apps.md#pilot-server)); the owner finished M22 on 2026-11-26 (single-project VPN Atlantica: RevenueCat, App Store Connect, Google Play, GA4, Google Ads). The running container's compose label points to a deleted worktree, so the pilot has to be redeployed from the main checkout to pick up the sync fixes.

- **Change (after the fixes in its ⛓ list are merged):** the agent redeploys the pilot from the main checkout (same compose project and data folder), then checks, read-only:
  - the published generation moves past 754, and App Store Connect, Google Play, GA4 and Google Ads rows appear in the published `meta.pulls` (until now only `revenuecat`);
  - the ASC `analytics_*` pulls finish `done` (P11.43's live proof);
  - every bound connection syncs at its interval ("Sync every" if P11.45 is merged; a K4 row otherwise) and its backfill completes;
  - friction is recorded per step.
- **Acceptance:** the checks above recorded in the RUNLOG row with numbers and times; open problems become TODO tasks.
- **Status (reopened 2026-11-27T21:45Z):** redeployed at 21:23Z and check 1 passed (gen 755 at 21:37:29Z). Still to verify, read-only, after 2026-11-28T01:00Z and once P11.66 clears Play's stale `auth_error`: `analytics_downloads_daily`/`analytics_engagement_daily` finish `done` via the S3 segment host; each bound connection is pulled at its Sync every interval; the ASC backfill (1,050 queued at 21:38Z) and the Play backfill drain; the next `lake_maintenance` releases replaced files (the 21:25Z run deferred release over the old container's rebuild tmp). These checks were briefly split out as P11.67 and are folded back here.
- **Result (closed 2026-12-03):** ASC `analytics_*` `done` every night from 2026-11-28 (148 pulls each in gen 984); the ASC, GA4 and Google Ads backfills drained (ASC 1,470 done, 1 failed); every bound stream kept its interval (3 h, 6 h, 24 h) from 2026-11-29; no superseded lake file left on disk; a second redeploy (20:05Z, `8b9f2c2`) cleared Play's stale `auth_error` (P11.66) and Play's pulls and backfill reached gen 983. Open problems: P11.71 (suspended Play app), P11.72 (ASC report not UTF-8).
- **Touches:** U-06, ADR-0033. Docs: `docs/product/pilot-apps.md` (pilot server), `docs/operations/deployment.md` if the redeploy steps change.
- Source: P11 pilot plan; redeploy step from the pilot sync investigation 2026-11-27 (owner report).

## P11.04 — Reconciliation test.

A script compares 30-day spend per network, store revenue and RevenueCat revenue with the totals shown in the platform UIs (±2% with a known-reasons list); this is ingestion quality, not a MIA metric ([blueprint](../blueprint/mia-blueprint-v1.md)).

- **Blocked on M29 (2026-12-03):** the comparison needs the owner's UI totals for one fixed 30-day window (Apple Ads and Google Ads spend per network, App Store Connect and Google Play store revenue, RevenueCat revenue); no agent reads those UIs. Using vendor API totals instead would change the blueprint's test and is an owner decision, so it is offered in M29.
- **Acceptance:** the script and its tolerance test run against the M29 window; differences above 2% are listed with a known reason or become TODO tasks.

## P11.29 — Raise the open-file limit for the writer and the query worker.

Every warehouse refresh on the pilot since 2026-11-26T00:22:45Z failed with `_duckdb.IOException: Cannot open file ".../source=google_play/stream=stats_installs/.../pull=...parquet": Too many open files` (387 log lines by 2026-11-27 00:00Z, traceback `connectors/pulls.py:442` → `app.py:398` → `mcp/ga4_tool.py:343 refresh_warehouse` → `warehouse/raw.py:313` → `warehouse/builder.py:137`). `/proc/1/limits` (uvicorn, the writer) and `/proc/51/limits` (`mia.warehouse.worker --threads 10`) both show soft `nofile` 1024, hard 524288; neither the Dockerfile (`CMD uvicorn`, line 76) nor `deploy/compose.yaml` sets `ulimits`, and `docker inspect` shows `HostConfig.Ulimits=[]`. A raw view names every file of a stream in one `read_parquet([...])`, and a DuckDB 2.0.0 parallel scan keeps many handles open: locally, with soft 1024, 1,500 files fail at 20 threads and 5,200 files fail even at 2 threads, while 5,200 files at 20 threads pass with soft 65536. It is not a leak (idle writer: 34 FDs, none Parquet). The failing process is the writer: its build connection (`warehouse/raw.py:304 duckdb.connect(str(tmp))`) sets no `threads` or `memory_limit`, so it uses DuckDB's defaults (threads = nproc = 20 on the pilot, memory 80% of RAM), unlike the worker (`warehouse/worker.py:93-106`). The worker has the same limit, so agent SQL over `raw.google_play__stats_installs` (5,103 files) or `stats_ratings` (6,491) would fail the same way once such a generation is published.

- **Change:**
  - A small `mia.runtime.raise_nofile()` sets `RLIMIT_NOFILE` soft to `min(hard, 1_048_576)` and logs the result; it needs no privilege, so the non-root user and `cap_drop: ALL` (S-07) stay. Call it first in `create_app` (`backend/mia/app.py`, before the query worker is spawned, so the worker inherits it) and in `mia.warehouse.worker` `main()` (cheap insurance). When hard is below 65,536, log a warning and show it on Settings → About.
  - `deploy/compose.yaml`: `ulimits: nofile: {soft: 65536, hard: 65536}`; `infra/scripts/container_check.py` requires the key so it cannot drift.
  - Bound the writer's rebuild connection like the worker: explicit `threads` and `memory_limit` from a WorkerLimits-like setting (one place, documented defaults). This lowers FD and memory peaks but is not enough on its own.
  - The query worker turns this `IOException` into a clear `sql_query` error ("the lake has more files than this server's open-file limit allows") instead of a generic failure.
- **Acceptance:**
  - Unit test: in a subprocess started with soft 256, `raise_nofile()` leaves `getrlimit` soft == hard (or 1,048,576).
  - Regression test (`warehouse:rebuild` area): in a subprocess with soft `nofile` 512 and the build threads pinned (a `threads` setting or hook, so the test does not depend on the runner's CPU count), 3,000 one-row `google_play/stats_installs` pull files and their manifest records, generated by a direct test fixture helper (not 3,000 `LakeWriter` calls, whose per-write `LakeIndex.read` is quadratic until P11.53), make `rebuild_warehouse` fail with "Too many open files"; the same subprocess after `raise_nofile()` builds `core.store_installs_daily` and `hist.store_installs_daily_versions`.
  - `sandbox:test`: a worker started at soft 512 answers `SELECT count(*) FROM raw.<stream>` over 3,000 files after `raise_nofile()`; without it the error names the open-file limit.
  - `container:check` fails without the `ulimits` key; `verify:smoke` shows soft ≥ 65,536 for the writer and the worker in the container.
- **Touches:** U-06 (one container, no extra service), S-07 container lock, T-01 (writer and worker both read the lake), S-02 sandbox (critical path `backend/mia/mcp/sandbox/**` if the error mapping lives there). Docs: `docs/operations/deployment.md` (ulimits), `docs/mcp/sandbox.md` (the new error). No ADR. The pilot picks it up only after the redeploy in P11.03.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.30 — Lake maintenance runs in the service.

V-08 promises "compaction on by default", and `docs/data/storage.md:87` says the scheduler queues `lake_maintenance` "when the writer registers `maintenance_handler`", but `backend/mia/app.py:400` builds `handlers = {JobKind.REPO_SYNC: repo_sync.handle, **pulls.handlers()}` and `scheduler/runner.py:143` queues the job only when that handler exists; `maintenance_handler` (`backend/mia/lake/maintenance.py:88`) is imported nowhere and was never wired (`git log -S maintenance_handler -- backend/mia/app.py` is empty). The pilot has 0 `lake_maintenance` jobs, no `mia|lake_maintenance` schedule row and 0 `compact=` files, so the Play streams keep up to 77 (`stats_installs`) and 98 (`stats_ratings`) files per month partition over 88 months. Compaction alone would bring the pilot to about 200 live `stats_installs` files (one per closed month plus the open months 2026-10 and 2026-11 at 56 files each), well under the ~900-file failure point. The deep-mode retention the panel offers (`PUT /api/settings/retention`, `panel_api/settings.py:10,314-317`) is a no-op for the same reason: `apply_retention` runs only inside `run_maintenance` (`maintenance.py:73-80`). Wiring it in has a race the code does not guard today: `lake_files_in_use` (`warehouse/raw.py:243-262`) counts `mia.duckdb` and `published/*` but not `.mia.duckdb.rebuild.tmp`, and neither `run_maintenance` nor `mia compact` (`backend/mia/cli.py:201-214`, another process with no service lock) takes the `_REFRESH` lock, so `release_replaced` can delete files a rebuild in progress names.

- **Change:**
  - Register `JobKind.LAKE_MAINTENANCE: maintenance_handler(folder / "lake", state_engine)` in `app.py` when the scheduler runs; it is queued on the first tick and daily after that.
  - Run maintenance (compaction, retention and `release_replaced`) under the warehouse refresh lock (`ga4_tool._REFRESH`, or the P11.33 publisher's lock once that exists), never only under `lake.barrier.publishing`, which takes a shared `LOCK_SH` (`lake/barrier.py:60-67`) and does not exclude a concurrent refresh; count the rebuild tmp (`.mia.duckdb.rebuild.tmp` and its `.wal`) as a reader in `lake_files_in_use`.
  - `mia compact` refuses while the service runs (take `service.lock` like `mia purge`/`mia restore`), with a message that names the background job.
  - Close-after window per stream: `max(restatement_days, DEFAULT_CLOSE_DAYS=31)`, never the declared restatement alone (Play `stats_*` declare `restatement_days: 0` but Google rewrites the current and the previous month daily).
  - After a maintenance job the next publish names the compaction files; `release_replaced` then frees the originals once no generation names them.
- **Acceptance:**
  - Unit test: `create_app(run_scheduler=True)` registers `LAKE_MAINTENANCE`, and one `enqueue_due` tick queues a `lake_maintenance` job.
  - Scenario test with a closed month holding 500 one-row files of one stream: after the job, one `compact=` file; the next refresh publishes; the raw view SQL names the compaction file; `core`/`hist` identical before and after (`replacement:test`, `warehouse:rebuild`).
  - Retention: with deep mode set to N months, the job removes older months with a `_retention` record and a `meta.retention_log` row.
  - Concurrency test: a compaction plus `release_replaced` started while a rebuild runs never deletes a file that the rebuild or a published generation names.
  - `mia compact` while the service holds `service.lock` exits non-zero without touching the lake.
- **Touches:** V-08 (now enforced), V-01/U-04 (new object plus manifest; replaced files deleted only through `release_replaced`), T-01, ADR-0003, ADR-0026. Critical path lake (`.claude/rules/lake-warehouse.md`: `warehouse:rebuild`, `replacement:test`, `migrations:test`, `metrics:guard`, `catalog:check`) and `backend/mia/mcp/ga4_tool.py` (refresh lock; `mcp:conformance`). Docs: `docs/data/storage.md` (maintenance actually runs; lock; close window), `docs/operations/deployment.md` if the CLI behaviour changes.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.31 — Open-month lake partitions stay bounded.

Compaction merges only months whose end plus the close window has passed (`backend/mia/lake/compaction.py:96-99`, `:209-212`). The Google Play `connector.yaml` caveat says Google rewrites the current and the previous month's report files daily, and the connector writes one pull per new object generation (`google_play/connector.py:522-569`, correct under V-01/V-08). With about 16 apps × 7 breakdowns, `stats_installs` could gain 112–224 files a day (the investigation's two estimates disagree, critic B8 unresolved), so the two open months alone could pass 3,000 files per stream between maintenance runs. The pilot had only one day of Play data, so "objects with more than one generation" was still 0 on 2026-11-27 00:15Z. This is a HYPOTHESIS to measure before building. The measurement needs daily Play `stats_*` pulls, but until P11.40 is deployed the Play `releases` 403 puts the whole Play connection on `auth_error` at each daily cycle, and P11.41 (bound apps only) cuts the file growth by about 8/9; both reach the pilot only with the P11.03 redeploy. So this task runs after P11.03, on the redeployed pilot, and not before 2026-11-29 (two daily Play pulls after the redeploy).

- **Change:**
  - Measure first (read-only on the pilot): from the lake `_manifest` pull records of `google_play` `stats_installs` and `stats_ratings`, count new pull records per day since the redeploy and the bucket objects with more than one generation (the manifest's object generation), over at least two daily Play pulls. Record the numbers in the task's RUNLOG row and in `docs/connectors/google-play.md`. If the Play connection is held (Needs attention or `auth_error`) or fewer than two daily pulls have run, record NOT RUN with the reason and leave the task open; do not estimate.
  - If the growth is real: extend the `Compactor` to merge an open month partition whose live file count is above a threshold (for example 64) into a new `compact=` file that replaces the earlier compaction file and the newer pull files, keeping every row and provenance column (no `--versions` thinning in open months). It runs from the maintenance job (P11.30), under the same lock. This changes the P1.15 "closed months only" rule, so write a new ADR (next free number) and update `docs/data/storage.md` (Compaction).
  - If the measurement shows no daily churn: record that, keep the closed-month rule, and add only the perf bench assertion below.
- **Acceptance:**
  - The measurement is recorded (numbers, the manifest as its source, and the date), or the task stays open with a NOT RUN reason.
  - If built: a test with 200 generations of one object in the current month compacts to 1 file; raw view row counts, `core.store_installs_daily` and `hist.store_installs_daily_versions` are identical before and after; a later pull adds one file that the next run merges again.
  - `perf:bench` variant: an uncompacted daily-churn lake keeps its live file count per stream at most months + open_months × threshold after maintenance (open_months = 2 for Play; corrected by P11.77).
- **Status (2026-12-03, NOT RUN):** Play sat on `auth_error` from 11-27 until the second redeploy (20:05Z, P11.66), so only one daily pull ran on new code. Partial counts: `stats_installs` 7 of 5,103 objects with more than one generation, `stats_ratings` 170 of 6,491. Measure again after 2026-12-05T00:15Z.
- **Outcome (2026-12-05, done):** measured from the pilot lake `_manifest` pull records over the two daily Play pulls of 12-04 and 12-05 (00:00Z, jobs 3867/3868 and 3981/3982, Play `active`): `stats_installs` 0 and 7 new pull files (new generations of the seven `202611` files of `example.atlantica.vpn`, the only bound package), `stats_ratings` 0 and 7 (the first `202612` files); multi-generation objects 7 of 5,103 and 170 of 6,498. Live files in the open months: `stats_installs` 2026-11 70, `stats_ratings` 2026-11 195 and 2026-12 7. The growth is real, about 7 files a day per bound package and stream (not the 112–224 estimated for 16 packages), so the open-month compaction was built: [ADR-0040](../architecture/adr/0040-open-month-compaction-threshold.md), threshold 64.
- **Touches:** V-01/U-04 (new object plus manifest; replaced files released only when unreferenced), V-02, V-08, ADR-0026 (as-of intervals unchanged), new ADR amending P1.15. Critical path lake (`.claude/rules/lake-warehouse.md`).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.32 — Honest warehouse publish state.

A failed publish is invisible. `ConnectionPulls.handle` (`backend/mia/connectors/pulls.py:441-445`) catches every exception from the refresh and only logs "publishing the warehouse after the <stream> pull failed", so the job ends `done` (`scheduler/runner.py:250`); the post-upgrade `model_rebuild` (`app.py:313-319`) does the same. On the pilot 380+ jobs finished `done` after generation 754 while every publish failed, and no publish has succeeded in the container's life (started 2026-11-26T00:40:31Z). MCP `sync_status` states the generation only inside the provenance text (`mcp/reader.py:1106-1111`) and `_warnings` (`reader.py:1075-1096`) has no publish warning. `source_query_ga4` refreshes inline (`ga4_tool.py:295`, `app.py:173-179`) and does not catch the error. Each failing rebuild rewrites `/data/.mia.duckdb.rebuild.tmp.wal` (12.35 MB) from scratch about every 36 s, roughly 30 GB of disk writes a day; `rebuild_warehouse` already deletes the tmp file and its `.wal` in a `finally` block (`warehouse/raw.py:320-322`), so the file critic A9 saw was most likely the next rebuild in progress, and the cost is the repeated per-job rebuild attempts, which the backoff here and P11.33 remove. The panel side (banner, "Data available" rule) is P11.50.

- **Change:**
  - Record the outcome once, inside `refresh_warehouse` (`backend/mia/mcp/ga4_tool.py:331-355`, under the lock; its real callers are `app.py:178`, `app.py:316`, `app.py:398` and `panel_api/projects.py:397`): `settings` keys `warehouse.last_attempt_at`, `warehouse.last_success_at`, `warehouse.publish_failing_since`, `warehouse.last_publish_error` (redacted with the existing REDACTOR, S-01) and a short classified reason (for example `open_file_limit`, `disk_full`, `model_error`, `other`). Success clears the failure keys. The last good generation keeps serving (already true).
  - Back off after repeated identical failures: at most 3 rebuild attempts per 10 minutes, doubling while the same error repeats, reset on success or when the lake changes in a way that could fix it (new maintenance run, restart).
  - MCP: a `warehouse` block in `sync_status` (`generation`, `published_at`, `last_publish_ok`, `publish_failing_since`, `reason`) and a `_warnings` entry "warehouse publish failing since <t>; data pulled after generation <n> (<published_at>) is not visible yet". MCP gets only the classified reason, never the raw error text (it can name another project's lake account path, U-09).
  - `source_query_ga4` returns a structured, untrusted-marked "pulled, not yet published" error when the refresh fails, still records `ga4_tool_usage`, and raises no unhandled exception.
  - Reword the log line to "warehouse publish failed after the <stream> pull (the pull itself succeeded)".
- **Acceptance:**
  - Test: with a refresh that raises the pilot's `IOException`, a pull job ends `done`, `warehouse.publish_failing_since` and the classified reason are set, and MCP `sync_status` and every read tool's warnings contain "warehouse publish failing since". The next successful refresh clears it.
  - Test: with a refresh that always raises, 50 finished jobs in 10 minutes cause at most 3 rebuild attempts.
  - Regression test: after a failed rebuild no `.mia.duckdb.rebuild.tmp` or its `.wal` is left (existing behaviour, kept).
  - Test: `source_query_ga4` with a failing refresh returns the structured error and records usage.
  - `mcp:conformance`, `instructions:lint`, `mcp:budget`, `isolation:test` (the MCP reason carries no other project's names or paths), `secrets:test` (the stored error is redacted).
- **Touches:** U-03 (honest freshness), S-01, S-08, U-09, T-01, ADR-0022. Critical path MCP (`backend/mia/mcp/**`: `mcp:conformance`, `instructions:lint`, `mcp:budget`, `isolation:test`). Docs: `docs/mcp/tools.md` (`sync_status` warehouse block and warning), `docs/operations/upgrade-diagnostics.md` if the About page changes.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.33 — Coalesced warehouse publishing.

Every pull, backfill and gap-fill job runs a full rebuild and publish and waits for it (`backend/mia/connectors/pulls.py:441-442`), behind one process-wide lock (`backend/mia/mcp/ga4_tool.py:328 _REFRESH`). The waiting job keeps one of the 4 scheduler slots, so throughput is bound by the refresh, not by the slots: on the pilot the publish failures came at a median of 35.7 s apart (min 35.2, max 39.8) from 21:00 to 22:00Z, about 100 jobs finished per hour, and job wall times since 20:00Z were 72 s (ASC backfill), 183 s (GA4), 188 s (Google Ads) and 228 s (Play), mostly waiting on the lock. Before the failures, RevenueCat alone produced 36 generations a day (2026-11-19..25) because its no-op `webhook_events` job (hourly, pulls nothing) also rebuilt; one panel Sync now (jobs 769–777) produced generations 750–754 within 67 s. A successful rebuild after P11.29 will be slower, not faster (it also builds the remaining models over a 13k-file stream).

- **Change:**
  - `_RecordingWriter` (it already sees every write) marks the lake dirty (`settings` key `warehouse.dirty_since` plus the newest `pulled_at`) only when a pull wrote at least one record; the job completes right after the lake write and never waits on the refresh lock.
  - One publisher task in the writer's lifespan (next to `run_scheduler_loop` in `app.py`, a new `backend/mia/warehouse/publisher.py`; in-process, U-06) publishes when the lake is dirty and either no pull, manual or gap-fill job is ready or running, or the oldest unpublished write is older than a cap (default 10 minutes, `settings` key). A manual request (panel Sync now, later MCP `sync_request`) asks for a publish as soon as its jobs finish, still coalesced with everything that landed meanwhile.
  - Every other caller of `refresh_warehouse` goes through the publisher or its lock: `Ga4QueryService` (`app.py:173-179`), `_refresh_after_delete` (`panel_api/projects.py:388-399`; a project deletion's publish must not be lost, U-09), `model_rebuild` (`app.py:313-318`) and lake maintenance (P11.30).
  - A lost dirty flag is recovered after a restart by comparing the lake's newest `pulled_at` with the published generation's. Publish state and backoff come from P11.32.
  - Read ADR-0022 and the blueprint §9.2 step 5 ("the builder runs when all chunks of the stream are done ... incrementally"); write a new ADR (next free number) for batched publishing and its freshness bound, linked from ADR-0022's index row.
- **Acceptance:**
  - Fake-clock test: 50 backfill jobs of a fake connector that each write one file against a real tmp lake cause at most ceil(runtime / cap) + 1 rebuilds (counter on refresh); the last pull's rows are in the published generation.
  - A job whose pull writes nothing causes no rebuild.
  - A manual pull with an idle queue is published within N seconds (fake clock), without waiting for the cap.
  - No scheduler slot is held while a refresh runs: the job is `done` before the refresh starts.
  - A rebuild failure leaves the dirty flag set and retries under P11.32's backoff; the job stays `done`.
  - `_refresh_after_delete` and `source_query_ga4` publish through the same path (tests).
  - After a restart with an unpublished pull in the lake, the publisher publishes once.
  - Benchmark: a fake-connector backfill of 1,000 chunks finishes at ≥ 4× the pre-change jobs per hour (recorded in RUNLOG).
- **Touches:** T-01 (only the writer publishes), U-04/V-01, T-02, U-03, U-06/ADR-0004, ADR-0022 (+ new ADR). Critical path MCP (`ga4_tool.py`: `mcp:conformance`, `isolation:test`). Docs: `docs/connectors/framework.md` (Scheduler), `docs/architecture/` (ADR), `docs/operations/performance.md`.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.34 — A not-yet-published report freezes only its own job.

On `RetryLater` the scheduler penalises the whole source bucket (`backend/mia/scheduler/runner.py:240-243` → `buckets.py:49-52`), and `NotPublished` maps to `RetryLater` (`connectors/base/errors.py:102-103`). An ASC Sales report that Apple has not published yet waits until 12:00 America/Los_Angeles (`app_store_connect/connector.py:471-477, 505-511`, grace constant at `:132-133`), so one 404 stops every ASC job for about 20 hours. Live: on 2026-11-26 all 13 ASC pulls and 1,471 backfill chunks created at 00:26:15Z first started at 20:00:07Z; on 2026-11-27 the nightly gap scan (job 3132, 00:00:54Z) queued an ASC gap fill for 2026-11-26, whose 404 at 00:02:49Z froze ASC again until 20:00Z (0 ASC job starts from 00:02:50 to 00:15:04 while GA4 started 7, Ads 6, Play 2). The root cause is UTC day arithmetic: `pulls.py:472` (`today = self._clock().date()`) and `scheduler/gaps.py:37-43` compute `today - lag` in UTC, so every pull or scan between 00:00 and 08:00Z asks ASC for a Pacific day that has not ended. The same scan treats today as missing for lag-0 streams: one RevenueCat `charts` gap fill every night (jobs 620, 657, 693, 730, 767) and on 2026-11-27 six Google Ads gap fills for 2026-11-27 itself. `ScheduleSpec.publication_time/publication_tz` are parsed (`connectors/base/spec.py:425-450`) but used nowhere else. The penalty lives only in memory, so a redeploy hides the freeze until the next 00:00Z scan.

- **Change:**
  - `Scheduler._run`: penalise the bucket only for `RateLimited`; a `NotPublished` RetryLater re-queues just that job (`queue.retry` already sets its `not_before`, no attempt used) and leaves the bucket alone.
  - `pulls.py` `_window`: compute "today − lag" in the stream's `publication_tz` and, for a stream with `publication_time`, only after that time plus the grace has passed (the ASC case). A lag-0 scheduled pull still includes today (intraday freshness for Google Ads spend, RevenueCat charts, `change_events`).
  - `gaps.py` `scan_stream` only: the newest expected day uses the same publication rule, and for a lag-0 stream today is not yet expected, so today is never recorded or queued as a gap.
  - The scan skips days that an active (queued or running) pull, backfill or gap-fill window of the same stream, or the stream's next scheduled pull window, already covers.
  - ASC: keep the 404 → `NotPublished` guard until `PUBLISHED_GRACE` 12:00 PT (`app_store_connect/connector.py:132-133, 505-511`), never earlier, because after it a 404 is written as an empty day (`return []`). The scheduler's publication moment equals that grace (yaml `publication_time` 08:00 plus a declared `publication_grace` of 4 h, or `publication_time` 12:00), from one source of truth. A NotPublished wait is capped (for example re-check hourly) so a late Apple file is picked up soon after it appears.
- **Acceptance:**
  - Fake-clock test: with the clock at 2026-11-27T00:00:30Z and an ASC plan (lag 1, America/Los_Angeles, publication 08:00 + 4 h grace), the scan queues nothing for 2026-11-26; at 21:00Z it does.
  - A source with one NotPublished job (delay 19 h) and three other ready jobs dispatches the other three in the same tick; only the NotPublished job's `not_before` moves.
  - The existing RateLimited tests stay unchanged (the bucket still blocks the source).
  - A lag-0 stream scanned at 00:00:10Z with yesterday covered queues nothing; days inside a queued backfill window are neither recorded as gaps nor re-queued.
  - A pull at 2026-11-27T00:26Z (16:26 PT on 2026-11-26) for an ASC plan ends its window at 2026-11-25, the last Pacific day whose report is published, not at 2026-11-26.
  - A lag-0 scheduled pull at 10:00Z still requests today (`_window` unchanged for lag 0).
  - Regression test: an ASC Sales 404 at 08:30 PT for the previous day raises `NotPublished` and writes no empty day.
- **Touches:** T-02, V-06 (gaps still re-queued before retention closes), T-07 (connector behaviour stays in `connectors/base`), ADR-0004. Docs: `docs/connectors/framework.md` (Scheduler, gap scan), `docs/connectors/app-store-connect.md` (publication time).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.35 — Scheduler work runs off the event loop.

The gap scan and scheduler planning run synchronously on the asyncio loop that also serves the panel, `/mcp` and `/healthz`: `scan_all(...)` inside `async def _run` (`backend/mia/scheduler/runner.py:235`), the resume scan in `_update_holds` (`runner.py:165-174`, ran for Play after the owner's Test at 2026-11-26T22:53:18Z) and `enqueue_due()`/`dispatch()` in `run()` (`runner.py:279-280`); `_queue_part_backfill` (`connectors/pulls.py:263`) reads every BACKFILL row (~2,300) on each tick. `LakeCoverage.covered_days` (`lake/coverage.py:38`) runs a full `LakeIndex.read` per stream (0.97 s over 13,787 manifest records, 56 MB of `_manifest`). The 2026-11-27 scan took 20.1 s (00:00:54.30 → 00:01:14.43), during which no request could be served. The per-write cost of `LakeWriter._baseline` is P11.53.

- **Change:**
  - Run `scan_all`, the planner (`plans()` / `enqueue_due`) and the hold-resume scan through `anyio.to_thread.run_sync` (state engine use from a worker thread checked).
  - Read the `LakeIndex` once per scan and share it across streams; restrict `_queue_part_backfill` to the rows it needs.
- **Acceptance:**
  - Test: 20 plans with a coverage stub that sleeps 1 s each; a concurrent `GET /healthz` answers in under 200 ms.
  - A spy shows `LakeIndex.read` is called once per scan.
  - `warehouse:rebuild` and `replacement:test` stay green (coverage results unchanged).
- **Touches:** T-01, U-06/ADR-0004, V-06 (gap results unchanged). Critical path lake (`lake/coverage.py`: `.claude/rules/lake-warehouse.md`). Docs: `docs/connectors/framework.md` (Scheduler).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.36 — Fair job dispatch across sources.

Every connector source gets the repo-sync bucket: `app.py:409` passes `default_bucket=REPO_BUCKET` (`repos/sync.py:46`: capacity 10, refill 1 per 6 s, `max_concurrent` 2) and no `buckets=`, so every connection gets the repo-sync job-start policy (request rates are enforced separately inside each job by `make_client`); `max_concurrency` is 4 (`scheduler/runner.py:78`). `queue.ready` (`scheduler/queue.py:142-147`) orders every source's backfill by `window_end DESC` globally, so a newly connected source's recent chunks jump ahead: ASC finished 86/99/81 chunks in hours 20/21/22Z on 2026-11-26, then 5 in hour 23 once GA4 (22:52) and Google Ads (23:01) were connected; Play had 9 queued and 0 running and so read "Sync failed" most of the time. A manual or scheduled pull also waits behind backfill chunks of other sources. The refresh lock is the binding limit until P11.33; after it, this becomes the limit.

- **Change:**
  - A connector job-dispatch policy, keyed by `connection_id`: job starts per minute (bucket capacity and refill) and `max_concurrent` per connection, a documented default with an optional `connector.yaml` override. It is never derived from the connector's `rate_limit` (requests per second): that limit is already enforced inside a job by `make_client(..., rate_limit=spec.rate_limit)`, and the bucket only limits job starts (`scheduler/buckets.py` docstring). Pass `buckets=` (or a policy lookup) in `app.py`; `REPO_BUCKET` stays for `repo_sync` only.
  - Round-robin dispatch by source within a priority (newest window first inside one source), so no source starves.
  - Keep a reserve for the incremental lane, both global and per source: at least one global slot always free for priority ≤ PULL (for example `max_concurrency` 6 with at most 4 backfill jobs), and the per-connection `max_concurrent` counts backfill jobs only, or keeps one slot for priority ≤ PULL, so a manual or scheduled pull of a source is never blocked by that source's own backfill. Measure after P11.33 and record the chosen numbers as `settings` defaults, not env vars.
  - Out of scope, noted for later: larger backfill windows for one-day report streams (ASC Sales/Trends declare `max_window_days: 1`, 1,471 one-day jobs); open a task if the post-fix measurement shows ASC history still takes more than a day.
- **Acceptance:**
  - Test: 500 queued backfill chunks across 3 sources and one manual pull queued last; the manual pull starts within one dispatch.
  - Test: with two sources' backfills queued, dispatch alternates sources; a new source's newer windows do not take every slot.
  - Test: connector connections get the connector dispatch policy, not `REPO_BUCKET`; `repo_sync` keeps `REPO_BUCKET`; a yaml override changes only that connector's policy.
  - Test: 2 backfill jobs of one source running and a MANUAL job of the same source queued → the manual job starts on the next dispatch.
  - Fairness check against the post-P11.33 baseline: with three sources' backfills queued, no source gets zero dispatches over 30 fake-clock minutes (recorded in RUNLOG).
- **Touches:** T-02, T-07 (request rate limits stay in `connectors/base`), U-06/ADR-0004. Docs: `docs/connectors/framework.md` (Scheduler: dispatch policy, slots, reserve, fairness).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.37 — Stable per-stream sync health.

The badge flaps although the failing feeds never change. `syncFailed` is `feeds_failed > 0 && activity !== "running"` (`panel/src/connections/state.ts:136-137`), `activity` covers every job of the connection, backfill included (`backend/mia/panel_api/connections.py:372`), and `dataState` checks `has_data` before running (`state.ts:125-128`), so a running chunk of any stream reads "Data available" (not "Syncing" as `docs/panel/panel.md:128` claims). A stream's state follows whichever of pull, backfill or gap fill finished last (`backend/mia/state/connections.py:296-315`, `_DATA_PULLS` line 63): Google Ads `change_events` read OK after its pull (23:19:54Z), failed after a backfill chunk (23:26:10Z), OK again after a gap fill for today (00:13:39Z); Play `vitals_daily`'s failing daily pull (03:40:54Z) was masked by later backfill successes. Reconstructed timelines: Play cycled Needs attention (auth hold 03:43–22:53) → Data available → Sync failed; ASC read Data available 20:00–22:54, Sync failed 22:54–23:40, Data available from 23:40; Google Ads read Sync failed from 23:42 with 170 chunks queued. The feed table uses another rule again (only the `RECENT_ERRORS=10` newest errors, `state/connections.py:62, 368-369`), so it can disagree with the badge. The MCP reader applies the same newest-finished rule (`backend/mia/mcp/reader.py:1018-1032`, documented at `docs/mcp/tools.md:45`). "Last sync" is the newest done job of any kind (`state/connections.py:234-243`). This task is the backend and MCP half; the panel half is P11.54.

- **Change:**
  - Backend computes one health per stream from the stream's newest scheduled or manual PULL only (the incremental lane). GAP_FILL and BACKFILL results form a separate history health (failed parts with reasons); a gap-fill success never clears a pull failure and a gap-fill or backfill failure never fails the stream. Values: `ok`, `failed`, `needs_attention` (filled by P11.39), `retrying` (a job of the same stream is queued or running after the failure), `never_synced`.
  - `SyncInfo` gets an incremental lane (activity, last success, next scheduled time) and a history lane (per stream and total: parts done, failed, pending; oldest day reached; parts finished in the last hour). `feeds_failed` comes from stream health over every stream, not the `RECENT_ERRORS` window; `StreamInfo` gets `health`; regenerate `panel/openapi.json` and `panel/src/api/schema.d.ts` (types only; the panel still reads the old fields until P11.54).
  - MCP `sync_status` per-stream state uses the same split (`reader.py` `_state_rows`).
  - Docs: `docs/mcp/tools.md:45` (state rule) and the `SyncInfo` fields in `docs/panel/panel.md` (API table only).
- **Acceptance:**
  - Backend unit test (`backend/tests/unit/test_connections_api.py`): stream A's newest pull failed, stream B has a backfill chunk running; `feeds_failed == 1` and `streams[A].health == "failed"` while B's job runs, finishes or queues.
  - Unit tests: pull failed at t1 and backfill done at t2 > t1 → `failed` (the vitals case); pull done at t1 and backfill failed at t2 → `ok` with `history.failed == 1`; pull done, then a gap fill for today finishes → unchanged; more than 10 failed backfill parts leave `feeds_failed` unchanged.
  - Regression test reproducing the pilot sequence idle → B running → idle with A failed throughout: `feeds_failed` and A's health never change.
  - `mcp:conformance` + `isolation:test` for the `sync_status` change.
- **Touches:** U-01 (queue counts only), U-03, U-09, S-08 (error text untrusted), P13.25/R-13 status model. Critical path MCP (`backend/mia/mcp/reader.py`). Docs: `docs/mcp/tools.md`, `docs/panel/panel.md` (API fields).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.38 — Vendor error reasons are kept.

Every rejected request is stored as `stopped: RequestRejected: HTTP 400 from <host>` (jobs 2275, 2276, 2286, 2287, 3121): `backend/mia/connectors/base/http.py:293-298` keeps `body` on the exception, but `errors.job_signal` (`errors.py:104-105`) formats only `type: str(error)`, and the logs show only the status line. The Google Ads, Play Reporting and Android Publisher reasons (`error.status`, `error.message`, `details[].errors[].errorCode`) are lost, so the `vitals_daily` and `change_events` causes had to be inferred. Transient failures leave no trace either: `runner._transient` (`scheduler/runner.py:254-264`) logs only the final failure, `queue._finish` (`queue.py:168-174`) clears `error` on done and `started_at` is overwritten on retry; jobs 2256, 2262, 2263, 2282 (2 attempts) and 2284 (3 attempts) left no reason.

- **Change:**
  - `http.py` `_permanent`: extract a short vendor reason (Google: `error.status` + `error.message` + the first `errorCode` key; others: a top-level message), at most 300 characters, passed through the existing REDACTOR (as `panel_api/sources.py:235-237` does; Google Ads bodies echo GAQL and customer IDs); append it to `RequestRejected` and `PermissionMissing`.
  - Log every transient retry at WARNING with the redacted reason and the attempt number; keep the last retry reason on the job (a new nullable `jobs.last_retry_error` column, migration) so a later `done` does not erase it.
  - The stored text stays untrusted in MCP (`untrusted: streams[].last_error`, S-08) and escaped in the panel.
- **Acceptance:**
  - Unit test: a fake 400 with Google's error JSON → the job error contains `INVALID_ARGUMENT` and the error code, with no bearer token, e-mail or query secret.
  - Unit test: a job that fails once transiently and then succeeds keeps `last_retry_error`, and a WARNING log record names the reason.
  - `secrets:test`, `migrations:test` (upgrade and downgrade) and `mcp:conformance` (untrusted marking) pass.
- **Touches:** S-01, S-08, U-08, T-07. Critical path migrations (`backend/migrations/**`: `.claude/rules/lake-warehouse.md`). Docs: `docs/connectors/framework.md` (error handling), `docs/data/storage.md` (revision list).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.39 — Permanent errors hold only the affected stream.

All 15 failed jobs on the pilot are permanent, none transient: RequestRejected 400 ×5, PermissionMissing 403 ×1, EgressRefused ×2, and NothingBound ×7 (the duplicate GA4 connection `ga4-1a2b3c4d`, handled by P11.51). The runner stores only `stopped: <text>` (`scheduler/runner.py:246-247`) and `jobs` has no error kind, so the panel cannot tell "grant a permission" from "MIA bug", and the failing streams are re-planned every cycle. The nightly gap scan re-queues them too: `plan.expected_from` is always None (`connectors/pulls.py:236` calls `s.plan(c.connection_id)`), so the scan starts at min(covered) and a hole left by a permanently failed backfill window is re-queued every night. The Play `vitals_daily` 400 at 2026-11-26T03:40:54Z was followed by 200s for the same package on 2026-11-27 00:11Z, so one Reporting-API 400 is not proof of a permanent error.

- **Change:**
  - `jobs.error_kind` (nullable): `permission`, `config_unbound`, `egress`, `request_rejected`, `auth`, `transient_exhausted`, `unknown_stream`. `StopJob` carries a kind set by `errors.job_signal` and `pulls.py` (NothingBound → `config_unbound`); reuse the existing classifier `readable_error` / `CardError.kind` (`connectors/base/card.py:87-117`) instead of a second taxonomy.
  - Hold storage: new nullable columns on `connection_streams` (`hold_kind`, `hold_reason`, `held_at`, `hold_basis`), in the same migration as `error_kind`; a missing row is created on hold. `hold_basis` records what the hold was decided against (credential `updated_at`, the binding set, the stream setting, the MIA version).
  - A permanent failure puts only that stream on a "Needs attention" hold with the reason and a fix hint ("Grant 'View financial data' in Play Console", "This MIA version cannot read this feed; update MIA"); `StreamInfo` carries `health = needs_attention`, `reason` and `hint` (P11.54 renders them). A held stream gets no scheduled pull and no gap fill (the scan skips it). The hold lapses when `hold_basis` no longer matches, or when the owner presses Test or Sync now.
  - A single `RequestRejected` is retried once after a delay (for example 1 hour) before the stream is held.
  - MCP `sync_status` exposes `error_kind` and the hold reason per stream (schema change).
  - Out of scope: holding the whole connection only for the connector's core permission contradicts the blueprint (`docs/blueprint/mia-blueprint-v1.md:721`, "Credential error (401/403…) → auth_error") and would need an ADR; Play's optional permissions are fixed in P11.40 inside the contract (`optional=True`).
- **Acceptance:**
  - Unit tests: each connector error kind maps to its `error_kind`.
  - Unit test: a held stream is not dispatched and gets no gap fill on the next cycles; changing the binding (or the credential, or the stored MIA version) releases it.
  - Unit test: the first `RequestRejected` re-queues the job once; the second holds the stream.
  - API test: a `permission` hold returns `health: needs_attention` with `reason` and `hint`, and `feeds_failed` does not count it.
  - `migrations:test` (upgrade and downgrade), `mcp:conformance`, `isolation:test`.
- **Touches:** U-09, ADR-0021, S-08, U-01, J-09, V-06 (gap scan skips held streams). Critical paths migrations (`backend/migrations/**`) and MCP (`backend/mia/mcp/reader.py`). Docs: `docs/connectors/framework.md` (error kinds, stream hold), `docs/mcp/tools.md` (`error_kind`), `docs/data/storage.md` (revision list).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.40 — Google Play request fixes.

Two Google Play feeds fail on every run because of MIA's requests, and any optional permission can stop the whole connection. **voided_purchases** has never succeeded: the request (log 2026-11-26T03:40:56Z) sends `startTime=1793059200000` (2026-10-27T00:00Z, older than now − 30 days) and `endTime=1795737599999` (2026-11-26T23:59:59.999Z, in the future), both refused by `purchases.voidedpurchases.list`; `pull_voided_to_lake` (`google_play/connector.py:662-668`) always uses `end = today (UTC)`, `start = end − 30 days`, `voided_purchases()` (`:643-647`) adds a day for `endTime`, and `pull_stream_to_lake` ignores the job window (`:912-913`), so backfill jobs 2275 (2026-10-28..11-26) and 2276 (2026-10-27) send the same bad request; `connector.yaml:261-272` declares `backfill_depth_days: 30` with `max_window_days: 30`, which queues a one-day tail chunk outside the API's range by construction. **releases** returns 403 for one app (`POST .../applications/com.example.otherapp/edits`, 2026-11-26T03:43:03Z); `releases()` (`connector.py:805-815`, `_needs` at `:448-455`) raises a non-optional `PermissionMissing`, so `credential_guard` sets the whole connection to `auth_error` (`connectors/base/jobs.py:53-57`) and no Play job ran from 03:43 to 22:53, until the owner pressed Test. The same can happen for every other permission the connection test treats as optional (finance, reviews, monetization; `connector.py:965-994`): at pull time `http.py` `_permanent` maps every 403 to a non-optional `PermissionMissing` (`connectors/base/http.py:296-297`) and `_needs`/`_get` raise it for `PERMISSION_FINANCE`, `PERMISSION_REVIEWS` and `PERMISSION_MONETIZATION` (`connector.py:512-516, 651, 739, 786-792`), so a key that passes Test without "Reply to reviews" puts the connection on `auth_error` at the next reviews pull. Per-app streams loop over packages (`connector.py:916-918`), so one package's error fails the stream for every app. `vitals_daily` is P11.59.

- **Change:**
  - voided_purchases: `startTime = max(start, now − 30 days + 5 minutes)`, `endTime = min(end of the window, now)` with `now` from `self._now()`; PullMeta records the clamped window; `backfill_depth_days: 0` (every daily pull already reads the full 30 days); the fake API refuses both limit violations with 400.
  - Optional permissions: every Play permission the connection test marks optional (releases, finance, reviews, monetization) raises `PermissionMissing(..., optional=True)` at pull time, with a per-package skip where the call is per app; the skipped packages and the missing permission are recorded on the job (and become the stream's `needs_attention` reason through P11.39's hold). The connection stays `active`.
  - Per-package isolation for per-app streams: one package's `RequestRejected` or optional `PermissionMissing` is recorded for that package and the other packages are written.
  - Audit the other connectors for permissions that are optional at test but non-optional at pull; record the result in the RUNLOG row, and open one task per connector found (not fixed here).
  - `docs/connectors/google-play.md`: voided window, optional permissions named per stream, per-package skip.
- **Acceptance:**
  - Fake-API contract test: the fake refuses `startTime < now − 30 d` and `endTime > now`; pulls at 00:00:01Z, 03:40Z and 23:59:59Z succeed and send in-range times. No backfill chunk is queued for `voided_purchases` on first plan.
  - Fake-API test: 403 on `POST /applications/{pkg}/edits` for one of two packages → the other package's tracks are written, the skip is recorded, the connection stays `active` and other streams keep being dispatched.
  - Fake-API tests: a 403 on reviews, on the finance bucket and on monetization each leaves the connection `active`. Regression test in `jobs.py`: an optional `PermissionMissing` never sets `auth_error`.
  - The stream's feed text comes from P11.39's hold (`needs_attention` with the permission named); this task's own proof is the three tests above.
- **Touches:** T-07/T-08 (one API version constant), V-02 (keyed_upsert unchanged), V-03, J-09, U-08. Docs: `docs/connectors/google-play.md`.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.41 — Google Play bucket pulls only bound apps.

The Play report-bucket streams read every app the service account sees, not just the apps bound in a project: `project_bindings` binds only `example.atlantica.vpn`, yet `stats_installs` month 2020-10 holds 56 files for 8 other packages (`com.example.otherapp`, `com.example.app3`, `com.example.app8`, …), and the `stats_*` streams declare `backfill_depth_days: 36500`. This is the main source of the ~13,000 Play files and of the 2 h 08 min `stats_installs` pull (job 2277, 00:42–02:51Z) that held a slot (`google_play/connector.py:890-915`: "for every app the service account sees").

- **Change:**
  - Read U-09, ADR-0021 and `docs/connectors/google-play.md` first. If they leave the choice open, the default is to download only objects of packages bound in some project (bucket object names carry the package), and a newly bound package gets its history through the existing part backfill (`_queue_part_backfill`). If account-level raw is a documented design choice, ask the owner through the chain's question flow with a code and do not guess.
  - Discovery ("Find apps and campaigns") keeps listing every package; only data pulls narrow.
  - Update `docs/connectors/google-play.md` and, if the rule changes for account-level connectors in general, `docs/product/project-isolation.md` (ADR addendum if ADR-0021's meaning changes).
- **Acceptance:**
  - Fake-bucket test: two packages in the bucket, one bound → only the bound package's objects are downloaded; binding the second queues its part backfill once.
  - Test: an unbound package's existing lake files are kept (U-04); the decision states whether they stay in the published `raw` views.
  - The decision (default applied, or the owner's answer) is recorded in the connector doc.
- **Touches:** U-09, U-04, ADR-0021, V-01. Docs: `docs/connectors/google-play.md`, `docs/product/project-isolation.md` if needed.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.42 — Google Ads change_events within the 30-day limit.

Backfill job 3121 (`change_events`, window 2026-10-28..2026-11-26) failed at 2026-11-26T23:26:10Z with `RequestRejected: HTTP 400 from googleads.googleapis.com`, six minutes after the scheduled pull succeeded. The account's time zone is Europe/Istanbul (UTC+3): the GAQL lower bound `change_date_time >= '2026-10-28 00:00:00'` (`google_ads/history.py:79-86`, `day_start` `:89-90`) is 2026-10-27T21:00Z, while now − 30 days was 2026-10-27T23:26Z, so the start was beyond Google's 30-day change-event limit. The window comes from the UTC date at enqueue (`connectors/pulls.py:332-334`, `oldest = today_utc − 29`, `connector.yaml:247-258` depth 29, window 30), and any run between 21:00 and 24:00 UTC overshoots for an account ahead of UTC, with or without a queue wait. The 400 body was not logged (status PLAUSIBLE until P11.38 captures it). On 2026-11-27 the nightly scan also queued a gap fill for today (lag 0), which P11.34 stops.

- **Change:**
  - `read_change_events`: at execution time, `since = max(day_start(start), local_now − 30 days + 10 minutes)` in the account's time zone (`self.time_zone`), for backfill, gap fill and the scheduled pull; PullMeta records the clamped window instead of failing; the end is clamped to local now in the account time zone, so today up to now stays in the scheduled pull (same-day changes stay visible) and the end is never in the future. A gap fill for today is stopped by P11.34, not here.
  - Generic: for any stream with `retention_window_days`, clamp dated job windows at execution time in `pulls.py` `_window`, not only at enqueue.
  - The Google Ads fake refuses a start older than 30 days in the account time zone.
- **Acceptance:**
  - Fake test: account tz Europe/Istanbul, clock 2026-11-26T23:26Z, window 2026-10-28..2026-11-26 → succeeds, and the GAQL lower bound is ≥ local now − 30 days; the same at UTC−8 and UTC+14; a run at 21:30Z with no queue delay succeeds.
  - Fake test: account at UTC−8 (America/Los_Angeles), clock 2026-11-27T02:00Z (18:00 local on 2026-11-26), scheduled pull → the GAQL upper bound is not after local now, and same-day changes of 2026-11-26 local are requested.
  - Generic test: a backfill job whose `window_start` is older than now − `retention_window_days` is clamped, not sent.
- **Touches:** V-03 (`source_date` in account tz), V-06, T-08. Docs: `docs/connectors/google-ads.md`.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.43 — ASC Analytics segment host in the egress allowlist.

ASC `analytics_engagement_daily` (job 2254) and `analytics_downloads_daily` (job 2255) failed at 2026-11-26T20:02:54Z / 20:03:06Z with `EgressRefused: host 'asp-us-west-2.s3.us-west-2.amazonaws.com' is not in egress_domains`. `app_store_connect/connector.yaml:59-63` allows only `api.appstoreconnect.apple.com` and `"*.apple.com"`, with the comment that the exact segment host is "confirmed by the live check (SP-06)"; `docs/connectors/app-store-connect.md:43` and `:72` record it as unconfirmed. The host matcher supports only a leading `*.` (`connectors/base/http.py:99-108`). Other connectors list S3 hosts explicitly (`applovin_max` `applovin-externalreports.s3.amazonaws.com`).

- **Change:**
  - Add the exact host `asp-us-west-2.s3.us-west-2.amazonaws.com` to the ASC `egress_domains`, with a comment naming it as Apple's pre-signed Analytics Reports segment host observed on the pilot (SP-06 outcome). Keep it explicit (U-05), never `*.amazonaws.com`; other regions are added one by one when seen.
  - Check that the segment download sends no `Authorization` header (pre-signed URL; the API token never leaves for S3).
  - Note the observed host in `docs/connectors/app-store-connect.md` (egress section). This task only adds the allowlist entry: P4.22 (⏸M23) still owns the formal SP-06 record, including the segment host and its regions, and the SP-06 row of `docs/reference/spikes.md` is not changed here.
- **Acceptance:**
  - `egress:test`: the ASC client allows `asp-us-west-2.s3.us-west-2.amazonaws.com` and still refuses `evil.s3.us-west-2.amazonaws.com` and `example.amazonaws.com`.
  - Fake or recorded test: an analytics segment URL on that host downloads and checks its MD5 with no `Authorization` header.
  - The task closes on `egress:test` and the fake test above. The live proof (`analytics_*` pulls finish `done`) is a step of P11.03's redeploy check, not this task's acceptance.
- **Touches:** U-05, S-01, T-07. Docs: `docs/connectors/app-store-connect.md`.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.44 — Sync now really syncs.

"Sync now" can silently do nothing. `queue.enqueue` (`backend/mia/scheduler/queue.py:62-101`) inserts with `ON CONFLICT DO NOTHING` on the dedupe key `kind:source:stream:window` (`queue.py:52-54`, no priority), so a manual pull for a stream whose scheduled PULL is already queued (for example the ASC Sales pulls held to `not_before` 20:00Z) keeps priority 10 and the future `not_before`, and the panel still reports success (`panel_api/connections.py:697-699`). The button is disabled whenever any job of the connection is queued or running (`panel/src/connections/parts.tsx:157, 193-195`), that is for days during a history import, although the backend route would accept it. A failed backfill chunk is retried by nothing except the gap scan, and only for gap-scanned streams; `POST /api/connections/{id}/sync` queues PULL jobs only (`docs/panel/panel.md:141`).

- **Change:**
  - A shared helper (for example `backend/mia/scheduler/manual.py` `request_pulls(engine, vault, specs, connection_id, streams | None, now, origin)`) holds the guard-and-enqueue logic of `sync_now` (`panel_api/connections.py:669-700`: no connector, no credential, needs sign-in, `auth_error`, expired, every stream off, nothing bound per P11.51) and returns per stream `{stream, job_id, state: queued | promoted | already_running | refused, reason}`. Enqueueing a MANUAL pull promotes an existing queued job of the same stream (`priority = MANUAL`, `not_before = min(not_before, now)`) except a real rate-limit wait, which is reported as `waiting_for`. The panel route uses the helper with no other behaviour change; MCP uses it in P11.46.
  - Sync now is enabled whenever no incremental job of the connection is queued or running (backfill does not block it), using P11.37's lanes (`SyncInfo` incremental activity; the panel button in `panel/src/connections/parts.tsx`).
  - "Retry failed parts" per stream re-queues that stream's failed backfill windows (a new route, for example `POST /api/connections/{id}/streams/{stream}/retry-history`), shown in the feed row next to "History import: N parts failed".
- **Acceptance:**
  - Unit test: a queued PULL with `not_before` now + 19 h, then Sync now → exactly one job, priority 0, ready now; the response says `promoted`.
  - Unit test: a running pull → `already_running` with its job id; refusals keep the panel's reasons; `test_panel_sync_now` passes through the helper.
  - Unit test: with 2 backfill jobs of the same source running, a Sync now job of that source starts on the next dispatch (P11.36's global and per-source reserve).
  - Panel tests: the button is enabled while backfill runs; "Retry failed parts" re-queues exactly the failed windows of that stream.
- **Touches:** T-02, U-09, ADR-0004. Docs: `docs/panel/panel.md` (Sync now, retry failed parts), `docs/connectors/framework.md` (manual priority promotion).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.45 — Per-connection sync interval.

The owner expects a sync about every 3 hours; no setting can say that. Each stream's interval comes only from its `connector.yaml` `schedule.every` (parsed in `connectors/base/spec.py:425-450`, default 6h): counts across every connector are 1d ×56, 6h ×38, 12h ×6, 24h ×3, 1h ×5, 7d ×2 and 3h ×2 (Tenjin only). The pilot runs RevenueCat `webhook_events` 1h and `transactions` 6h, ASC Sales 6h and snapshots 1d, Play reviews 6h and the rest 1d, GA4 12h (two streams 24h), Google Ads 6h and `change_events` 1d. The per-stream panel override (`PATCH /api/connections/{id}/streams/{stream}`, `every` 30m–30d) can only lengthen an interval (`state/connections.py:193-196`, `docs/panel/panel.md:145`; `connection_streams` is empty on the pilot). `next_due = now + every` (`scheduler/runner.py:133`), so it drifts and ignores publication times, and it moves on even when `enqueue` deduplicated because the previous job was still queued. Per-stream `min_every` declarations are P11.56, the panel setting P11.57, and no-op streams P11.52.

- **Change:**
  - A new ADR (next free number), written for the owner: the declared `every` becomes a default, not a floor; a connection-level "Sync every" (default 3 hours, per the owner's instruction; proposed allowed range 1–24 hours) sets the interval of its streams; each stream has a freshness floor `min_every` and the effective interval is `max(Sync every, min_every)`. Until P11.56 declares it, `min_every` defaults from the stream's schedule: 1 day for a stream with `publication_lag_days` ≥ 1, otherwise the smaller of the declared `every` and 1 hour. The per-stream override wins over "Sync every" but is never shorter than `min_every` (it replaces the "never shorter than declared" rule). A daily-published stream is pulled once a day after its `publication_time` + grace, however short "Sync every" is. The ADR states the quota impact (GA4 at 3h uses 4× the tokens of 12h; Google Ads 2× of 6h). If the range or the default is unclear, the chain asks the owner through its question flow before building.
  - Storage: `connections.sync_every_seconds` (nullable, default 3h when null; migration) and a new `PATCH /api/connections/{id}` (operation `updateConnection`) accepts `sync_every` within the ADR's range. The panel control is P11.57.
  - Scheduler: `next_due` advances from its previous value (no drift); for daily-lag streams it lands after the next `publication_time` + grace; when `enqueue` deduplicates against a still-queued job of the stream, `next_due` does not move (`runner.py:127-133`).
  - Docs: `docs/connectors/framework.md` (Scheduler), `docs/panel/panel.md` (API row), `docs/architecture/` (ADR).
- **Acceptance:**
  - Fake-clock tests: "Sync every" 3h with streams whose effective floors are 1h/1d/12h gives 3h/1d/12h; a per-stream override of 30m on a 1h-floor stream is refused, 6h is accepted and wins; `next_due` advances by exactly the interval over 100 ticks; ASC Sales `next_due` lands after the publication moment agreed in P11.34; a dedupe against a queued job leaves `next_due` unchanged.
  - Panel API test: PATCH `sync_every` validates the ADR's range; `migrations:test` upgrade and downgrade.
  - Not part of this task's proof: after the next pilot redeploy, a K4 row checks that the pilot's connections follow "Sync every" (P11.03 records it).
- **Touches:** U-06/ADR-0004, T-02, T-03, ADR (new). Critical path migrations (`backend/migrations/**`). Docs as above.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.46 — MCP sync_request pulls data sources.

An agent cannot start a data sync. `sync_request` takes a required `repo` and only calls `RepoSync.request` (`backend/mia/mcp/sync_tool.py:61-90, 129-143`), although the frozen blueprint (§11.5, `docs/blueprint/mia-blueprint-v1.md:1129`) and `docs/mcp/tools.md:28` define it as a "priority re-pull for a stream or window"; the P8.02 run-log row records "sync_request stream/window re-pulls not built" (`docs/run-log/2026-10.md:127`), and no open task tracked it. The only manual data pull is the panel's Sync now. The pilot's only MCP token (`tok_1a2b3c4d5e6f7a8b`) has scopes `["read"]`, while `sync_request` needs `propose` (`sync_tool.py:68-69`; `SCOPES = ("read", "propose")` in `mcp/tokens.py:44` and `oauth/store.py:41-42`), and `mcp_calls` is empty, so no agent caused the symptoms. Enqueue-only is required: connector pulls are long, bucket- and quota-governed and run in the scheduler (ADR-0004); a manual pull can run for hours (RevenueCat customers job 769: 00:20:59 → 03:43:51Z). Adding stream re-pulls closes a gap against the blueprint and needs no ADR; the token scope does, and is P11.58.

- **Change:**
  - `sync_request` (both modes) requires the scope chosen in P11.58.
  - `sync_request` takes exactly one target: `repo` (unchanged) or `source` (a `connection_id`, or a connector id that resolves to the project's single connection of that source) plus optional `streams` (default: every enabled stream). Only connections bound to the token's project (U-09). It calls P11.44's helper (dedupe + promotion), enqueues only, and returns provenance, untrusted fields and `requests: [{connection_id, source, stream, job_id, state, reason, retry_after, waiting_for}]`, the current published generation time and `poll_with: "sync_status(project, job_ids=[...])"`.
  - Limits for MCP only (constants documented in `docs/mcp/tools.md`): per stream a 15-minute cooldown (a MANUAL job created or a successful pull finished in the last 15 minutes → `state: cooldown` with `retry_after`); per token at most 30 stream jobs per rolling hour and 3 calls per minute. A stream held for a permanent error (P11.39) is refused with its reason until the hold lapses. Record `requested_by` (`panel`, `mcp:<token_id>`, `oauth:<client>`) on the job (migration) and the call in `mcp_calls`.
  - A shared account-level connection is pulled as a whole: document "refreshes the connection for every project bound to it" and count the cooldown for all of them (narrowing to one project's parts would need an ADR-0021 addendum; not in this task). Error text returned to project A never names B's parts.
  - `backend/mia/mcp/instructions.md`, method only (D-11): if a source the agent needs is stale, call `sync_request`, then poll `sync_status` a bounded number of times; never loop.
- **Acceptance:**
  - `backend/tests/unit/test_mcp_sync_request.py`: a token with the chosen scope for project A gets one MANUAL job per enabled stream of A's connection, with job ids matching `jobs`; a second call returns `already_queued`/`promoted` with the same ids and inserts nothing; a running pull returns `already_running`; refusals match the panel's; an unknown or disabled named stream is refused; a cooldown and the 31st stream job in an hour are refused while another token is unaffected; `jobs.requested_by` is `mcp:<token_id>`.
  - A read-only token's `sync_request(source=...)` is refused and creates no job (extend `scn_oauth_remote_client`).
  - `isolation:test`: one Play connection bound to projects A (`pkg.a`) and B (`pkg.b`) with a failing pull whose error names `pkg.b`: nothing returned to A contains `pkg.b`.
  - `mcp:conformance` (annotations stay readOnly false, destructive false, idempotent true), `writes:guard` (no forbidden tool word), `instructions:lint`, `mcp:budget`, `migrations:test`.
- **Touches:** U-02 (no ad write; `sync_request` never reaches a write path), U-03, U-09, S-03, S-08, T-01/ADR-0004/ADR-0022, P11.58's ADR. Critical paths MCP (`backend/mia/mcp/**`) and migrations. Docs: `docs/mcp/tools.md` (`sync_request` as built), `docs/mcp/instructions.md`, `docs/product/pilot-apps.md` (agent token).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.47 — MCP sync_status tracks a requested sync.

After `sync_request` an agent cannot tell when its data is visible. `sync_status` (`backend/mia/mcp/reader.py:956-991`, `SyncStream` at `read_tools.py:112-116`) has no job filter, no per-job state and no visibility flag; `last_error` clears after any later done job (`reader.py:1028-1033`), and streams that will never sync look like any other. Per-stream `pulls`, `last_pull` and `covered_through` come from `meta.pulls` grouped by `source, stream` across all accounts (`reader.py:98-105`) and filtered by connector name (`reader.py:454, 964`), so project A sees counts and times of project B's separate connection of the same connector (U-09 leak; `meta.pulls` has `account_id`). The existing isolation scenario (`backend/tests/scenarios/test_scn_project_isolation.py:197`) checks names only and cannot catch it.

- **Change:**
  - `sync_status` takes optional `job_ids` (at most 50) and returns per job `{job_id, connection_id, source, stream, kind, priority, status, created_at, started_at, finished_at, attempts, not_before, error (escaped, untrusted), waiting_for ("source slot", "retry after <t>", "rate limit until <t>", "source held: <reason>", null), published_generation, visible}`; ids of other projects' jobs return `not_found` with no detail.
  - `jobs.published_generation` (nullable, migration) is set by the publisher (P11.33) for every done job with `finished_at` < the generation's build start, which the publisher records. After P11.33 a job completes right after its lake write and never waits on the refresh, so `finished_at` is the pull-end time and no extra column is needed. `visible` = not null and ≤ the current generation.
  - Per stream: `last_pulled_at` (lake), `last_published_at` (the current generation's `meta.pulls` for the project's own lake accounts only), `pending_publish`, `visible_to_queries`, and `will_not_sync: "<reason>"` from the stream hold (P11.39), the binding wait (P11.51), a no-op stream (P11.52) or a disabled stream.
  - A typical duration hint per stream (from its recent jobs) so the bounded poll in the instructions is realistic.
- **Acceptance:**
  - Unit test: `sync_status(project=A, job_ids=[id])` shows queued → running → done with `visible=false` until a publish succeeds, then `true`.
  - `isolation:test`: an A-scoped token gets `not_found` for B's job ids; two connections of the same connector bound to A and B → A's `pulls` and `last_pull` equal A's own.
  - Unit test: a held stream reports `will_not_sync` with its reason; `waiting_for` names the rate limit or slot.
  - `mcp:conformance` (`jobs[].error` in `untrusted.fields`, readOnly stays true), `mcp:budget` (50 job entries fit), `migrations:test`.
- **Touches:** U-03, U-09, S-08, S-10, U-01 (queue state only), ADR-0004. Critical paths MCP and migrations. Docs: `docs/mcp/tools.md` (`sync_status`).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.48 — Logging hygiene.

Settings → Logs, the owner's only diagnostic view, loses errors within about 20 minutes: `LogBuffer` keeps the newest 1,000 records of all levels and applies `min_level` after eviction (`backend/mia/panel_api/logs.py:43-44, 66-71`), and httpx `HTTP Request:` INFO lines are 66,892 of 87,022 log lines in about 23 hours (77%, roughly 2,900 an hour). App log lines carry no timestamp, level or logger name in `docker logs` (no logging config; the Dockerfile runs uvicorn with its defaults). The container's json-file log is not rotated (`HostConfig.LogConfig={}`, no `/etc/docker/daemon.json`): 12.7 MB in 23 hours on a host whose `/` is 93% used.

- **Change:**
  - In `create_app`, set the `httpx` and `httpcore` loggers to WARNING.
  - `LogBuffer` keeps WARNING and above in their own ring (or filters before eviction), so INFO traffic never evicts an error.
  - A stderr formatter with UTC timestamp, level and logger name.
  - `deploy/compose.yaml`: `logging: {driver: json-file, options: {max-size: "10m", max-file: "5"}}`; `infra/scripts/container_check.py` requires it.
- **Acceptance:**
  - Unit test: 1 ERROR followed by 5,000 INFO records → `recent(min_level=ERROR)` still returns the ERROR.
  - Unit test: after `create_app`, `logging.getLogger("httpx").level >= WARNING`; a formatted record contains an ISO UTC time, the level and the logger.
  - `container:check` fails without the logging options. `secrets:test` stays green (redaction unchanged).
- **Touches:** S-01, U-06, S-07 container lock. Docs: `docs/operations/deployment.md` (log rotation), `docs/panel/panel.md` (Logs).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.49 — Duplicate connection guard.

The owner ended up with two GA4 connections: the log has `POST /api/sources/ga4/connect` five times (2026-11-26 00:43:36, 00:45:20, 00:45:57, 22:49:29, 22:52:56) and `ga4-1a2b3c4d` and `ga4-5e6f7a8b` were created 3.4 minutes apart; only the second was bound (22:53:02). `connection_id=None` always creates a new connection (`backend/mia/panel_api/sources.py:141-142`) with no check for the same account. The unbound copy accounts for 7 of the 12 permanently failing feeds (hypothesis on cause: the owner connected again while looking for the property picker).

- **Change:**
  - After a successful test, compare a non-secret fingerprint (service-account `client_email` or OAuth subject, plus the visible account or property ids) with the source's existing connections. A match answers 409 "Already connected as <name>" with two choices: "Replace key" on the existing connection or "Add anyway".
  - Storage: a new nullable column `connections.identity_hash` (migration) holding a salted SHA-256 of the identity (service-account `client_email` or OAuth subject, plus the account or property ids); the salt is a per-install value kept in `settings`. It is computed once at test time from the credential the request already carries, so no vault record is decrypted and no `client_email` is stored in clear text (U-08). Existing connections are back-filled lazily on their next successful test; until then they never match.
  - Panel: the connect dialog shows the 409 with both choices.
- **Acceptance:**
  - Test: connecting the same fake GA4 key twice → 409 and no second row; "Add anyway" creates it; a different key connects normally.
  - `secrets:test`: the stored hash, the 409 body and the logs never contain the key or the `client_email`.
  - `migrations:test` (upgrade and downgrade of `identity_hash`).
  - Panel test: the dialog renders both choices and "Replace key" targets the existing connection.
- **Touches:** U-08, U-09, S-01. Critical path migrations (`backend/migrations/**`: `.claude/rules/lake-warehouse.md`); no vault read. Docs: `docs/panel/panel.md` (Sources), `docs/data/storage.md` (revision list).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.50 — The panel shows the warehouse publish state.

The panel cannot see a failed publish. It computes `has_data` from any done job of the connection (`backend/mia/panel_api/connections.py:373`), so on the pilot 4 of 5 connections read "Data available" although their data was never published (`meta.pulls` of generation 754 holds only `revenuecat`), and their "covered through" is null (`_own_covered`, `connections.py:303-313`). Nothing on Overview, Connections or Data says that no publish has succeeded since 2026-11-26T00:22:45Z. P11.32 records the publish state; this task shows it.

- **Change:**
  - Panel API: the overview and `GET /api/connections` return P11.32's publish state (`last_success_at`, `publish_failing_since`, classified reason, redacted error text, published generation time); regenerate `panel/openapi.json` and `panel/src/api/schema.d.ts`.
  - `has_data` / "Data available" requires a published `meta.pulls` row for one of the connection's own lake accounts (`connection_lake_accounts`); a connection with done pulls but nothing published reads "Synced, not yet published".
  - Panel: a banner on Overview, Connections and Data, "New data has not been published since <time>: <reason>. Agents see data as of <published_at>." It is a panel banner, not a notification (ADR-0020).
- **Acceptance:**
  - API test: with `warehouse.publish_failing_since` set, `GET /api/connections` and the overview return the failure; after a successful publish they do not.
  - API test: a connection with done pulls and no published `meta.pulls` row for its accounts reads "Synced, not yet published", not "Data available"; after a publish it reads "Data available"; another project's published rows never count (`isolation:test`).
  - Panel test: the banner renders the time and the reason; axe clean. `secrets:test` stays green (redacted text only).
- **Touches:** U-03, U-09, S-01, ADR-0020, R-13 status model. Docs: `docs/panel/panel.md` (banner and "Synced, not yet published").
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.51 — Connections with nothing bound are not scheduled.

The duplicate GA4 connection `ga4-1a2b3c4d` has no bound property, yet its streams are planned and fail every cycle with NothingBound ("no GA4 property of this connection is bound to a project yet"): 7 of the pilot's 12 failing feeds, `events_daily` next due 2026-11-27T10:49:40Z. `plans()` (`backend/mia/connectors/pulls.py:224-242`) plans every stream of an active connection; the NothingBound guard exists only for backfill (`pulls.py:267-269`), and Sync now (`panel_api/connections.py:669-699`) queues jobs that are sure to fail. Small and independent: it needs no migration.

- **Change:**
  - `plans()` skips a `bound_selector` connector while nothing of it is bound: no `next_due`, no scheduled pull, no gap scan. After the first binding the next tick plans its streams and the existing part backfill (`_queue_part_backfill`) queues history once.
  - `SyncInfo` says `waiting_for: "binding"`; the panel reads "Waits for a property to be bound" with the Assign action instead of "Sync failed"; earlier NothingBound failures of that connection do not count as failed feeds.
  - Sync now answers 409 with that reason.
- **Acceptance:**
  - Unit test: an active GA4 connection with no binding gets no planned pull and no job over 3 days of fake-clock ticks; after a binding the next tick plans its streams and queues the backfill once.
  - API test: Sync now on it returns 409 "waits for a property to be bound" and queues nothing; `SyncInfo.waiting_for == "binding"`.
  - Panel test: `waiting_for: binding` renders "Waits for a property to be bound", not "Sync failed".
- **Touches:** U-09, ADR-0021, T-02. Docs: `docs/panel/panel.md` (Sync now 409, waiting for binding), `docs/connectors/framework.md` (Scheduler).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.52 — Streams that cannot have data are not scheduled.

Streams that pull nothing are scheduled anyway: RevenueCat `webhook_events` runs hourly although no webhook route is mounted on the pilot, and `transactions` without an export bucket and the scan sub-streams return `[]` (`backend/mia/connectors/revenuecat/connector.py:1044-1047`). Before P11.33 each of these rebuilt the warehouse (36 generations a day on 2026-11-19..25), and each still takes a scheduler slot and shows as a sync.

- **Change:**
  - A connector hook in `connectors/base` (for example `plannable(stream, connection) -> str | None`, the reason when it is not plannable; default: plannable), called by `plans()` with non-secret connection metadata only.
  - RevenueCat implements it for `webhook_events` (no webhook route or no webhook secret saved), `transactions` (no export bucket) and the scan sub-streams.
  - `StreamInfo` and `SyncInfo` show "Not scheduled: <reason>" for such a stream (P11.47 reuses it as `will_not_sync`).
- **Acceptance:**
  - Fake-clock test: over 24 hours an RC connection without an export bucket and without webhooks plans no `webhook_events` or `transactions` jobs; with an export bucket it plans `transactions`.
  - API test: the stream reads "Not scheduled: <reason>". `connector:contract` stays green (hook signature checked).
- **Touches:** T-02, T-07, U-01, U-08 (no credential read for the decision). Docs: `docs/connectors/framework.md` (Scheduler), `docs/connectors/revenuecat.md`.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.53 — Lake writes stay linear as the lake grows.

`LakeWriter._baseline` (`backend/mia/lake/writer.py:365`) runs a full `LakeIndex.read` plus an `rglob` of the partition's manifests for every pull, so the write cost grows with the lake: on the pilot `stats_installs` wrote 5,103 files in 7,707 s (about 1.5 s a file) and `stats_ratings` 6,491 in 10,516 s (jobs 2277 and 2278 held a slot for 2–3 hours). Pull records are never rewritten, so this keeps growing after compaction. Split from P11.35, which moves the scan off the event loop.

- **Change:**
  - Read the index once per pull job and update it incrementally, or keep a per-partition baseline cache, so a write costs about the same at 13k files as at 10. Content-hash dedupe and the baseline semantics stay unchanged.
- **Acceptance:**
  - `perf:bench` variant: N = 5,000 writes of one stream stay linear (time per write at the end within 2× of the start).
  - Unit test: the same content written twice still produces no second file (baseline dedupe unchanged with the cache).
  - `replacement:test` and `warehouse:rebuild` stay green.
- **Touches:** V-01/V-08 (dedupe unchanged), U-04, T-01. Critical path lake (`lake/writer.py`: `.claude/rules/lake-warehouse.md`). Docs: `docs/data/storage.md` (writer), `docs/operations/performance.md`.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.54 — The panel shows stable per-stream sync health.

P11.37 gives every stream one health from its incremental lane and a separate history lane; the panel still uses the old rules: `syncFailed` is `feeds_failed > 0 && activity !== "running"` (`panel/src/connections/state.ts:136-137`), `dataState` checks `has_data` before running (`state.ts:125-128`), `feedStatus` reads the 10 newest errors (`panel/src/connections/feeds.ts:134-141`), Overview and Projects "Needs your attention" use the same `syncFailed` (`panel/src/projects/overview-state.ts:216`, `syncLine` at `state.ts:290, 318, 340`), and "Next sync" shows "Syncing now"/"Queued" instead of a time (`connection-page.tsx:264-268`). So the badge flips as backfill chunks start and stop while the same feeds keep failing.

- **Change:**
  - `syncFailed = feeds_failed > 0` with no connection-wide running exception; `dataState` order: needs attention > failed > waiting for binding (P11.51) > first sync > data; the summary keeps "N feeds failed" while other feeds run.
  - A separate line "Importing history: X of Y parts (Z%)" from the history lane; "Last sync" = newest incremental success; "Next sync" = the next scheduled time.
  - `feedStatus` uses `stream.health`, renders a `needs_attention` stream's `reason` and `hint` (filled by P11.39) and "History import: N parts failed". Overview, Projects and `syncLine` use the same health.
  - Update deliberately (not delete): the R-13 test at `panel/src/connections/connections.test.tsx:1511-1513` ("a retry that runs reads Syncing" becomes the same-stream rule), `docs/panel/panel.md:128` and `:134`.
- **Acceptance:**
  - Panel tests (`connections.test.tsx`, `overview.test.tsx`, `projects.test.tsx`): `connectionHealth` with `feeds_failed=1` and activity running or queued → failed; a retry of the failed stream itself → "Retrying"; the feed table and the badge agree with more than 10 failed backfill parts; a `needs_attention` stream shows its reason and hint while the badge reads "Data available · 1 feed needs attention"; the "Importing history" line renders the part counts.
  - Axe clean; English UI copy (U-07).
- **Touches:** P13.25/R-13 status model, U-01 (queue counts only), S-08 (error text escaped). Docs: `docs/panel/panel.md`.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.55 — History import can be paused and its depth limited.

Most of "it syncs all the time" is the first-day history import: 2,281 backfill chunks were queued on 2026-11-26 (1,952 still queued: ASC 1,201, GA4 572, Google Ads 170, Play 9). GA4 streams declare `backfill_depth_days: 2190` (about 597 chunks) and Google Ads 1,125 days. The owner's only control today is switching a stream off.

- **Change:**
  - Per connection "Pause history import" and "History depth" (days; at most the connector's declared depth), stored in `connections` (migration) and accepted by P11.45's `PATCH /api/connections/{id}`.
  - Paused: the dispatcher skips the connection's BACKFILL jobs (they stay queued); scheduled pulls, gap fills and Sync now are unaffected.
  - Lowering the depth deletes only queued backfill rows older than the new depth (done rows and lake files are kept, U-04); raising it again queues the missing parts through the part backfill.
  - Panel: both controls next to the "Importing history" line (P11.54).
- **Acceptance:**
  - Unit test: a paused connection's backfill jobs are not dispatched while its pulls are; unpausing resumes them.
  - Unit test: lowering the depth deletes only queued backfill rows older than it; done rows stay; raising it queues the missing windows once.
  - API test: the depth is validated against the declared depth; `migrations:test` upgrade and downgrade.
  - Panel test: both controls render, are labelled and save.
- **Touches:** U-04, U-01, T-02, ADR-0004. Critical path migrations (`backend/migrations/**`). Docs: `docs/panel/panel.md`, `docs/connectors/framework.md` (backfill).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.56 — Every stream declares its freshness floor.

P11.45's ADR makes `max(Sync every, min_every)` the interval and derives a default `min_every` from the schedule. Each connector knows better: a daily report is useless to pull more than once a day, a snapshot may change weekly, and quota limits differ (`connector.yaml` files hold 112 `every:` declarations today).

- **Change:**
  - `min_every` in `connector.yaml` `schedule` for every stream of every connector, from the vendor's publication cadence and quota, parsed in `connectors/base/spec.py`; `connector:contract` requires it.
  - Connector docs list the floor where it differs from the old `every`.
- **Acceptance:**
  - `connector:contract`: a stream without `min_every` fails the gate; every shipped connector passes.
  - Spec unit test: `min_every` parses and is validated (positive, at most 30 days).
  - Fake-clock test: a daily-published stream with "Sync every" 1h is pulled once a day.
- **Touches:** T-02, T-08 (quota plan per connector), P11.45's ADR. Docs: `docs/connectors/framework.md` (`connector.yaml` reference), the affected connector docs.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.57 — "Sync every" in the panel.

P11.45 stores a connection-level "Sync every"; the owner needs to see and set it, and to see why a feed is pulled less often than that.

- **Change:**
  - `StreamInfo` gets `effective_every` and `interval_reason` (Sync every, the stream's floor, a per-stream override, or the publication time); regenerate `panel/openapi.json` and `schema.d.ts`.
  - Panel: "Sync every" on the connection page and in the source dialog (range from the ADR); each feed shows its effective interval and why ("every 3 h; this feed changes once a day, so once a day after 08:00 PT").
- **Acceptance:**
  - API test: `effective_every` and `interval_reason` match the scheduler's plan for a 3h connection with daily, 12h and 1h-floor streams.
  - Panel tests: the control saves within the range and refuses outside it; each feed renders its interval and reason; axe clean.
- **Touches:** U-01, U-07, P11.45's ADR. Docs: `docs/panel/panel.md` (Sync every).
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.58 — An MCP token scope for sync.

The owner wants the agent to start a sync when it needs fresh data. `sync_request` needs `propose` (`backend/mia/mcp/sync_tool.py:68-69`; `SCOPES = ("read", "propose")` in `mcp/tokens.py:44` and `oauth/store.py:41-42`), and the pilot's only MCP token (`tok_1a2b3c4d5e6f7a8b`) has `["read"]`. Giving the agent `propose` would also let it record ad proposals.

- **Change:**
  - ADR (next free number): (A) keep `propose` for `sync_request` (blueprint contract; safe only because the write master switch is off by default, S-05), or (B) a new `sync` scope that allows only `sync_request` (the repo mode now, the data mode from P11.46), with `propose` implying `sync`. Default B (least privilege); if the chain is unsure, it asks the owner through its question flow.
  - Under B: add `sync` to `mcp/tokens.py` and `oauth/store.py` `SCOPES`, to the OAuth protected-resource and authorization-server metadata, and to the panel's token form.
  - Docs: `docs/mcp/server.md` (scopes), `docs/architecture/` (ADR, linked from ADR-0018's index row).
- **Acceptance:**
  - Test: a `sync`-only token can call `sync_request` (repo mode today) and cannot call `actions_propose`; a read-only token can call neither.
  - Test: OAuth metadata lists the scope; an OAuth client can request it; `oauth:test`, `ssrf:test`, `mcp:conformance` and `scn_oauth_remote_client` pass.
  - Panel test: the token form offers the scope.
- **Touches:** U-02 (no ad write), S-03, ADR-0018. Critical paths MCP (`backend/mia/mcp/**`) and OAuth (`backend/mia/oauth/**`). Docs as above.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.59 — Google Play vitals_daily 400 on the redeployed pilot.

The scheduled `vitals_daily` pull got 400 on `crashRateMetricSet:query` (2026-11-26T03:40:54Z, window 2026-11-24), but a gap fill for 2026-11-25 got 200 for the same package at 2026-11-27 00:11Z, and vitals returned 200 for every package after that (critic A7), so the freshness hypothesis is weak and the 400 may not reproduce. The body was never logged. P11.38 keeps the vendor reason and P11.40 isolates one package's failure; this task reads the reason on the redeployed pilot (P11.03).

- **Change:**
  - Read-only: on the redeployed pilot, read `vitals_daily` job errors and WARNING retry reasons for at least 3 daily pulls.
  - If a 400 appears: fix what its body says; only if it names data freshness, clamp the window to each metric set's `freshnessInfo` per package and raise `NotPublished` when the clamped window is empty.
  - If no 400 appears in 3 daily pulls: record "not reproduced" with the dates in the RUNLOG row and in `docs/connectors/google-play.md`, and change nothing else.
- **Acceptance:**
  - Either a test reproducing the captured (redacted) 400 body maps it to the chosen handling and one package's error leaves the other package's rows written, or the non-reproduction is recorded with three pull dates.
- **Status (2026-12-03):** one daily pull on new code (job 3840) and backfills 2269–2274 finished `done`, no 400. The third daily pull lands about 2026-12-05T00:10Z; read the jobs for 2026-12-03, -04 and -05 after 2026-12-05T00:15Z.
- **Outcome (2026-12-04):** reproduced. The scheduled pull of 2026-12-04T01:02Z (job 3876) stopped for all 17 apps with HTTP 400 `INVALID_ARGUMENT: 'timeline_spec.end_date' field should be at most the current freshness 2026-12-02 00:00` (its retry got the same), so the body names data freshness: the pull now clamps each app's window to its metric sets' `freshnessInfo` and raises `NotPublished` when the clamped window is empty ([google-play](../connectors/google-play.md)). Regression: `backend/tests/unit/test_play_vitals_freshness.py`.
- **Touches:** T-07/T-08, U-01 (vendor-computed vitals stay raw), S-01 (the recorded body is redacted). Docs: `docs/connectors/google-play.md`.
- Source: pilot sync investigation 2026-11-27 (owner report).

## P11.60 — App Store Connect optional roles at pull time.

Found by the P11.40 audit (optional at the connection test, non-optional at pull time). `test_connection` (`app_store_connect/connector.py:1089-1130`) reports the Finance role, the Customer Support role and the App Manager role as optional, but at pull time `_needs` (`connector.py:462-469`) raises a non-optional `PermissionMissing` for `ROLE_FINANCE` (finance reports, `:501`), `ROLE_REVIEWS` (customer reviews, `:642`) and `ROLE_APP_MANAGER` (prices, subscriptions, builds, `:843-988`), so a key that passes Test without one of these roles puts the whole connection on `auth_error` at the next pull of that stream (`connectors/base/jobs.py`). RevenueCat (Charts, export bucket, offerings), Adapty (Analytics, paywalls) and Superwall (configuration) already raise `optional=True`; Google Play is fixed in P11.40.

- **Change:** every role the connection test marks optional raises `PermissionMissing(..., optional=True)` at pull time, with a per-app skip where the call is per app (as Google Play does since P11.40); the connection stays `active` and P11.39 holds only the stream. The Sales role (sales reports) stays required.
- **Acceptance:** fake-API tests: a 403 on finance reports, on customer reviews and on an App Manager read each leaves the connection `active`; one app's 403 writes the other apps.
- **Touches:** J-09, U-09, T-07. Docs: `docs/connectors/app-store-connect.md`.
- Source: P11.40 audit (2026-11-27).

## P11.71 — An unreadable Play app stops no stream.

On the pilot (2026-12-03 redeploy) the Play service account lists 17 apps, one of them suspended (`com.example.otherapp`): every `releases` pull stops with an optional 403 "The app is suspended" and every `voided_purchases` pull with a 404 "No application was found", so `releases` is never published for the whole account (a snapshot that skipped an app is written `complete = false`) and `voided_purchases` retries and stops each run, keeping "Needs attention" on the connection. Decide from Google's answer (suspended / not found) that the app is out of reach, read the other apps as complete and name the unreachable app once; regression test with a fake account holding one suspended and one removed app. Source: P11.03.

- **Outcome (2026-12-04):** Google's 403 "The app is suspended" and 404 "No application was found" now mark the app out of reach: it is named once in the pull's log and the other apps' `releases`, `voided_purchases`, `reviews` and `base_plan_prices` pulls end `done` and complete ([google-play](../connectors/google-play.md#optional-permissions-and-per-app-skips-p1140)). Regression: `backend/tests/unit/test_play_unreachable_apps.py`. Live check on the pilot after the next redeploy.

## P11.72 — Non-UTF-8 ASC report day.

On the pilot the App Store Connect `subscription_event_daily` report for 2026-06-09 fails with `BadResponse: … the report is not UTF-8 text` in its backfill (2026-11-27T22:30Z) and in every nightly gap fill since (2026-11-28 … 2026-12-03, `transient_exhausted`), so the day stays a gap and the connection shows a failure daily. Find the report's real encoding or shape (the redacted fixture via `mia dev record`), read it or record it once as a permanent per-day gap instead of a nightly retry; regression test with that fixture. Source: P11.03.

- **Outcome (2026-12-04):** not an encoding problem. Read once more, read-only, from the pilot container: Apple answers that day (HTTP 200, `application/gzip`) with a deflated ZIP archive holding one `Subscription_Event_<vendor>_20260609_V1_3.txt.gz`, whose content is ordinary UTF-8 TSV (header plus 3 lines); 2026-06-10 is the usual gzip file. `decode_body` now opens a ZIP holding exactly one gzip or text file, so the day is read and written like any other ([app-store-connect](../connectors/app-store-connect.md)), not recorded as a gap. `mia dev record` refuses binary bodies, so the regression serves the same shape from the fake with invented lines: `backend/tests/unit/test_asc_zipped_report.py`. The pilot fills the day on the first gap fill after the next redeploy.

## P11.73 — GA4 live funnel answers parse.

In the P11.05 Q-06 session (2026-12-03, pilot property 312345678) `source_query_ga4` with a `funnel` definition (four `funnelEventFilter` steps, dimension `platform`, closed funnel, 2026-11-03…11-30) failed with `BadResponse: … a row's metricValues does not match its headers` (`backend/mia/connectors/ga4/reports.py` `_values`), and two `report` calls on the same property (`platform` × `eventName`, `totalUsers`) ended in the client's "The operation timed out". Record the real `runFunnelReport` answer shape (redacted with `mia dev record`), parse its funnel table (and its visualization table if present) so a valid answer is returned, and find why the report calls exceed the client's wait (answer within it or return a handle); regression test with the recorded funnel fixture. Source: P11.05.

- **Outcome (2026-12-04):** the same funnel was recorded once more, read-only, from the pilot container through `mia dev record`'s redactor (account fixture outside the repo): GA4 lists the four funnel metric headers twice while every row has four values, types every metric `TYPE_INTEGER` and sends a `funnelVisualization` with the steps' `activeUsers` (the funnel table's `RESERVED_TOTAL` numbers). The funnel table is now read as one block of headers when the list is that block repeated; the visualization is not written ([GA4](../connectors/ga4.md)). The slow calls were the warehouse publish, not GA4: `mcp_calls` shows 423 s, 764 s and 945 s for four parallel calls, each holding the tool's lock through a 4–7 minute full rebuild. A call now waits at most 60 s for the publish, which runs outside the lock, and past that returns a `publish_pending` handle with `pull_id`, `row_count` and `read_sql` ([tools](../mcp/tools.md)). Regression: `backend/tests/unit/test_ga4_live_funnel.py` with the committed fixture in the recorded shape (invented values). The rebuild time itself stays as it is. The pilot runs the old code until the next redeploy.

## P11.74 — Q-01…Q-03 and Q-05 sessions on ad data.

Skipped: folded back into P11.05 (P11.05 review); this paragraph is the part of P11.05 that waits on M28.

After M28, run the Q-01, Q-02, Q-03 and Q-05 sessions again the way P11.05 did ([Q sessions](pilot-apps.md#q-sessions)): one headless Claude Code session per question over MCP with a `read` token, Q-05 on Simple Kashbok's Apple Ads data; record the result in the same table and replace MV-04, MV-05, MV-06 and MV-08 with rows for the new transcripts. Source: P11.05.

## P11.61 — sync_status does not count a NothingBound pull as a failed feed.

MCP `_state_rows` (`backend/mia/mcp/reader.py:1384`) has no `NOTHING_BOUND_TEXT` filter, unlike the panel's stream health (`state/connections.py`, P11.51): a GA4 or RevenueCat connection whose newest finished pull failed with "no property of this connection is bound to a project yet" and is now unscheduled while it waits for a binding is reported by `sync_status` and `mia_overview` as `health: failed` with `last_error` and the warning "last pull failed", while the panel shows it as waiting (U-03 honest freshness). Apply the same filter (report the stream as waiting for a binding); regression test with an old NothingBound failed job on an unbound connection. Source: P11 phase review.

## P11.62 — A job that ends without a lake write still becomes visible.

Only `_RecordingWriter.write_pull` calls `mark_dirty` (`backend/mia/warehouse/publisher.py:160`), so a pull that writes no record (the `retention_clamp` early return in `ConnectionPulls.handle`, the Google Ads `change_window` None return, connectors returning `[]`) ends `done` with `published_generation` NULL; `Publisher.due()` stays False, `Publisher.request()` does nothing, and `sync_status(job_ids=[...])` reports `visible: false`, `pending_publish: true` until an unrelated pull publishes, possibly hours later. Mark such jobs published at once against the current generation (or mark the lake dirty); regression test: a zero-record pull reports `visible: true` without another publish. Source: P11 phase review.

## P11.77 — State the open-month lake bound as months + open_months × threshold.

The ADR-0040 Consequences (`docs/architecture/adr/0040-open-month-compaction-threshold.md:21`), the P11.31 spec and the docstring of `test_an_uncompacted_daily_churn_lake_stays_bounded_after_maintenance` (`backend/tests/perf/test_perf_bench.py`, about lines 386-390) say live files per stream stay at about months + threshold (64) after maintenance. The threshold applies per month partition and Play keeps two months open (the current and the previous month, through the 31-day close window): with Nov and Dec both at 64 files maintenance compacts neither, so the lake holds about (months - 2) + 2 x 64 live files, roughly 130 for 6 months, not about 70. The test passes only because of its shape (Nov 217 files, compacted; Dec 35 files, left alone; 40 live files); a Dec case of 63 files holds about 4 + 64 + 63 files, above the stated bound, and fails although nothing is broken, so the bound neither matches the behaviour nor guards a regression. State the bound as months + open_months x threshold (open_months = 2 for Play) in the ADR, this spec and the docstring, and assert that, adding a case that leaves both open months just under the threshold. Source: P11 phase review (P11-R3-1).

- **Outcome (2026-12-07, done):** ADR-0040, the P11.31 acceptance and the perf test docstring state the bound as months + open_months × threshold; `test_an_uncompacted_daily_churn_lake_stays_bounded_after_maintenance` gained a case with both open months at 63 files (130 live files after maintenance, red against the old months + threshold bound of 70) and also checks one file per closed month and at most the threshold per open month.

## P11.76 — SP-01 block waits for the first batch.

`ingesting()` in `backend/spikes/sp01.py:369` starts the block even when `first.wait(FIRST_BATCH_WAIT_S)` returns False after 60 s, so a fast out-of-memory query can still see an empty trace and fail the `before >= 1` check of `test_worker_out_of_memory_does_not_stop_ingestion` (the reviewer reproduced it with a shorter wait and a delayed first write: both the batch count and the error list were empty at block entry). Fail loudly (or keep waiting) when the first batch has not landed; regression test with a delayed first write, red first. Source: P11 phase review (P11-R2-1).

## P11.75 — Vendor number out of pushed history.

Review round 0 found the pilot's real App Store Connect vendor number in the zipped-report test of commit 77a58cc; aa59289 replaced it with the fake's invented `DOCS_VENDOR` (RUNLOG.md:46), and review round 1 rewrote the unpushed branch history (77a58cc is no longer an ancestor of the branch head). Before the branch is pushed, confirm `git log -S<value> origin/main..HEAD` is empty and that no pushed ref holds 77a58cc; if one does, rewrite that history before any push, since real account data must not be committed in fixtures. Source: P11 phase review (P11-R0-5).

## P11.70 — An upgrade settles deferred no-write jobs the previous version left unmarked.

`Publisher.recover` (`backend/mia/warehouse/publisher.py:303`) settles leftover deferrals only through `warehouse.published_marks`, which P11.69 introduced: when the previous version published a generation and cleared the dirty flag but stopped before marking a deferred no-write backfill job, the data folder holds a `warehouse.deferred_jobs` entry and no `published_marks`, so after the upgrade `recover()` marks nothing and schedules no publish (no new lake data); the job keeps `published_generation` NULL and `sync_status` shows it `visible: false` with its stream `pending_publish: true` until an unrelated publish. When `published_marks` is missing, settle leftover deferrals against the current published generation (or schedule one publish); regression test that starts from an old-version data folder with an unmarked deferral and no marks. Source: P11 phase review.

## P11.69 — A crash after a publish does not strand the deferred no-write job.

`Publisher._publish` (`backend/mia/warehouse/publisher.py:359`) activates the new generation and clears the dirty flag in `_published` before `mark_deferred_jobs` runs: a no-write backfill deferred while the lake was dirty that ends `done` after the rebuild started, then a process stop between the two calls, leaves the durable deferral unmarked; on restart `recover()` sees the newest lake pull already published, schedules no publish, so `sync_status` shows the published job `visible: false` and its stream `pending_publish: true` until an unrelated publish. Mark the deferred jobs in the same step as the publish record (or have `recover()` settle leftover deferrals against the current generation); regression test that stops between `_published` and `mark_deferred_jobs` and restarts. Source: P11 phase review.

## P11.68 — The write catalog describes the read-back verdict the code returns.

`docs/writes/action-catalog.md:23` says a field kept only for the request (Google `budget_resource`) never decides the outcome, but `ApprovalService._verdict` derives unchanged fields from the match count only: a Google Ads daily budget change 100 → 110 whose read-back shows `daily_budget: 110` and a different `budget_resource` (the campaign moved to another budget of the same amount) returns `partially_applied`, not the documented `applied` (checked directly against `_verdict`). Make the doc and `_verdict` agree (decide from fields whose proposed value differs from before, as P9.13 does for reconciliation, or document the stricter rule); regression test for this read-back. Source: P11 phase review.

## P11.80 — Phase gate within 15 minutes.

`infra/scripts/verify.sh batch` runs every step on every phase end; it only spreads them over parallel lanes. It has no scope option and never reads its arguments, so `verify:batch --since <base>` silently runs the full suite today. Measured on 39 gate runs of 8–22 December: median 19 min, backend pytest about 14 min, `erasure:test` about 5.5 min.

- **Change, in this order:**
  1. **Scope.** `infra/scripts/gate verify:batch --since <base>` maps the files changed since `<base>` to steps and test files with a new `infra/scripts/affected.py`.
     - Changed files are `git diff --name-only --no-renames <base>...HEAD` plus uncommitted and untracked files, so a moved or deleted file counts under its old path too.
     - Full suite, with the reason printed: a path without a mapping, a git error or an unknown base, an `affected.py` error, or a change to the gate itself (`gate`, `verify.sh`, `affected.py`), `backend/tests/conftest.py`, `backend/pyproject.toml` or `backend/uv.lock`. An unknown argument is a usage error.
     - Every step outside the scope prints `SKIP <step> untouched since <sha>`. The cheap static checks (`docs:check`, `blueprint:check`, `invariants:check`) always run.
     - Backend tests are chosen by what they import, directly or through other `mia` modules, including imports inside functions, and by the non-Python files they read (`warehouse/`, `connector.yaml`, fixtures, docs). `conftest.py` imports `mia.app`, so following it would select every test: leave that edge out.
     - The `changed_has` rules of `verify.sh task` are a lower bound, not the K2 mapping: they start `erasure:test` only for `mia/lake/`, but `test_erasure.py` also drives `mia.app`, `mia.mcp`, `mia.panel_api` and `mia.state`.
     - Without `--since` the full suite runs as today: by hand, in CI (K3), and when the mapping changes.
  2. **Slowest files.** Measure with `pytest --durations=0`, starting with the backend suite and `test_erasure.py`; split or speed up the slowest files. No test or assertion is dropped, skipped or moved out of the gate.
  3. **Docs.** `AGENTS.md`, `commands.md`, `verification.md` and `workflow.md` name `infra/scripts/gate verify:batch --since <base>` as the phase-end command; `/faz` takes its gate command from there and fills in the base.
- **Acceptance:**
  - `gates:test` cases, red first: a change in one module selects its tests and the tests of its importers and skips the rest with a SKIP line; a change only in Markdown that no test reads starts no heavy step; an unmapped path, a bad base and a changed `verify.sh` each run the full suite; a deleted module still selects the tests that used it.
  - The test ids collected by the full suite after the task include every id collected before it (a split file maps old id to new id); both counts are in RUNLOG.
  - Three phase gate runs in a row that change `backend/mia/` have a median ≤ 15 min; RUNLOG has the three times and the time of one full run.
- Source: gate time measurement 2026-12-22 (owner decision).
