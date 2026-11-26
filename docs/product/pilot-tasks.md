# P11 pilot task specs (P11.13–P11.28)

> Last updated: 2026-11-27 — pilot setup friction and connector pulls
> Source: P11 tasks in [TODO](../../TODO.md); kept here so TODO stays within its budget.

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
