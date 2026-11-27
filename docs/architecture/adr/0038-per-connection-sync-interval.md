# ADR-0038: Per-connection "Sync every" over a per-stream freshness floor

> Last updated: 2026-11-27 — P11.57 · Status: Accepted · Amends the stream schedule of blueprint §9.2 within [ADR-0004](0004-in-process-scheduler.md) (U-06) and T-02/T-03

## Context
The owner expects MIA to sync about every 3 hours, and no setting could say that. Each stream's interval came only from its `connector.yaml` `schedule.every` (1d ×56, 6h ×38, 12h ×6, 24h ×3, 1h ×5, 7d ×2, 3h ×2), and the panel's per-stream override could only make it longer. `next_due = now + every` drifted with every late tick, ignored when a daily report is published, and moved on even when the pull was deduplicated against one still waiting in the queue (pilot sync investigation, 2026-11-27).

## Decision
- **The declared `every` is a default, not a floor.** Each connection has a **"Sync every"** (`connections.sync_every_seconds`; NULL = the default of **3 hours**, the owner's instruction; allowed range **1 to 24 hours**). `PATCH /api/connections/{id}` (`updateConnection`) sets it; the panel control (P11.57) is a whole number of hours from 1 to 24 on the connection page and in the source dialog's Manage view.
- **Each stream has a freshness floor `min_every`**, the shortest interval it is ever pulled at. Until P11.56 declares it per stream, it defaults from the schedule: **1 day** for a stream with `publication_lag_days` ≥ 1 (the source publishes it once a day), otherwise **the smaller of the declared `every` and 1 hour**.
- **Effective interval = `max(Sync every, min_every)`.** A per-stream override (`PATCH …/streams/{stream}`, `every`) wins over "Sync every" but is never shorter than `min_every` (422); this replaces the old "never shorter than declared" rule.
- **A daily-published stream is pulled once a day after publication:** its `next_due` lands on the next publication moment (`publication_time` + grace in `publication_tz`, midnight of that zone when none is declared; ASC: 08:00 PT + 4 h = 12:00 PT, P11.34), however short "Sync every" is.
- **No drift:** an intraday stream's `next_due` advances from its previous value by whole intervals, to the first one after now. A pull deduplicated against a still-queued pull of the stream leaves `next_due` unchanged (the waiting pull is this run); a running one counts as the run and `next_due` advances. A `next_due` further out than one interval from now (the interval was shortened since it was set) is pulled back to now + interval.

## Quota impact (default 3 h, default floors)
- **Fewer pulls:** every daily-published stream drops to one pull a day after publication: ASC Sales, Subscription and Analytics reports (from 4 a day), GA4 daily reports (from 2 a day), Google Play statistics and reports. RevenueCat `webhook_events` goes from 1 h to 3 h.
- **More pulls:** intraday streams declared longer than 3 h are pulled every 3 h: Google Ads lag-0 streams 2× their 6 h plan and `change_events` 8× its 1 d plan; RevenueCat `transactions` 2×, its 1 d snapshots (`customers`, `subscriptions`, `purchases`, `products`, `charts`, `offerings`, `customer_attributes`) 8×; Play `reviews` 2×; ASC `customer_reviews` 2×, its 1 d catalog streams 8×; GA4 `skan_cv_schemas` 8×. A pull that is still running is never queued twice, so a long snapshot (RevenueCat `customers` ran for hours on the pilot) cannot pile up; per-source buckets (P11.36) still bound the request rate.
- P11.56 declares `min_every` per stream from each vendor's publication cadence and quota and closes the gaps above (a weekly or slow snapshot gets a longer floor).

## Declared floors (P11.56)
- Every stream of every `connector.yaml` now declares `schedule.min_every` (required; positive, at most 30 days, at least 1 day when `publication_lag_days` ≥ 1), chosen from the source's publication cadence and quota; the derived default above remains only for plans built outside a `connector.yaml`.
- The floors close the quota gaps listed above: daily-published reports and exports stay at 1 day (now also AppLovin MAX, the BigQuery export and RevenueCat's export `transactions`); slow snapshots (RevenueCat scan streams and `offerings`, ASC and Play catalogs, GA4 `skan_cv_schemas`) keep 1 day; Apple Ads `search_term_popularity` is weekly (7 days); ad entity snapshots and intraday reports are pulled at 3 or 6 hours, never hourly. Each connector doc lists its floors where they differ from the old `every`.

## Alternatives
- **A global interval only:** one value cannot say that a daily report is useless to pull more than once a day, and would raise every source to the same quota.
- **Keep the declared `every` as a floor:** the owner's 3 hours would not apply to most streams (6 h, 12 h, 1 d declarations), which is the complaint.
- **Cron-like fixed times:** precise, but harder to explain in the panel than "every N hours" plus the publication moment.

## Consequences
- An upgrade moves every existing connection to "Sync every" 3 h with the default floors; the panel shows each feed's effective interval (`StreamInfo.every`/`effective_every`) and why (`interval_reason`: Sync every, freshness floor, override or publication; P11.57).
- Tests that relied on `now + every` for a daily-published plan now see its publication moment.

## Revisit when
- A source's quota cannot sustain a 3-hour default, or the owner wants intervals below 1 hour.

## Enforcement
`backend/tests/unit/test_sync_every.py` (effective intervals 3h/1d/12h, override floor, 100-tick no-drift, ASC publication moment, dedupe against a queued pull, pull-back after shortening, migration column), `backend/tests/unit/test_connections_api.py::test_sync_every_is_validated_and_sets_the_intervals` (range 1–24 h), `migrations:test`; floors (P11.56): `backend/tests/unit/test_freshness_floor.py` (parse, validation, every shipped stream, daily streams pulled once a day with "Sync every" 1 h) and `connector:contract` (`test_every_stream_of_every_connector_declares_its_freshness_floor`); panel (P11.57): `backend/tests/unit/test_sync_every_panel.py` (`effective_every`/`interval_reason` match the scheduler's plans), `panel/src/connections/connections.test.tsx` and `panel/src/sources/provider-dialog.test.tsx` (Sync every range, per-feed interval and reason, axe).
