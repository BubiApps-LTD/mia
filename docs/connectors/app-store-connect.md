# C-04 App Store Connect

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.6 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Credential:** ES256 JWT, `aud = appstoreconnect-v1`. Most endpoints reject a token with a lifetime longer than 20 minutes; MIA generates a token on every run.
  - Creating the Analytics report request **for the first time requires the Admin role**. After that, the "Sales and Reports" or "Finance" role is enough to download.
  - The panel recommends doing the setup once with an Admin key and then switching to a narrower key (D-13).
- **Rate limit:** 3,500 requests per rolling hour per API key (`X-Rate-Limit` header).
- **Sales & Trends** (`/v1/salesReports`, gzip TSV):
  - Report types: SALES/SUMMARY (daily), SUBSCRIPTION, SUBSCRIPTION_EVENT, SUBSCRIBER (daily, version 1_3).
  - Daily reports are ready the next day at ~08:00 PT. Daily, weekly and monthly reports are kept for 1 year, yearly reports for 10 years.
  - For a new user, history is at most 365 days (daily) + yearly reports.
  - Each file is treated as immutable; its key is (vendor, type, frequency, date, version).
- **Analytics Reports API:**
  - At connection time an `ONGOING` request is created (first data within 24-48 hours) and a `ONE_TIME_SNAPSHOT` is taken.
  - Categories: App Store engagement (impressions, page views, taps; breakdown by source type and country), commerce (Downloads, Purchases, Subscription Event/State), app usage (Sessions, Crashes, Installations/Deletions; opt-in users only).
  - According to Apple, the commerce subscription reports are replacing the old Sales & Trends subscription reports. Both are pulled; a note is added to the catalog.
  - **Restatement rule:** An instance that carries a newer `processingDate` for the same `Date` **replaces** the older rows. Instances are not summed. The stream's rule is `replace_scope` (scope: report × `Date`); the revision order is `processingDate`. A row that is not in the new instance drops out of `core` (V-02).
  - Privacy: rows with fewer than 5 users are dropped, and noise is added (V-05).
  - Backfill depth is unclear; instances are reported to drop off after ~35 days (SP-06).
  - A request being stopped after a long period of non-use (`stoppedDueToInactivity`) is monitored, and the request is recreated if needed.
- **Finance:** Monthly, per region (parameter details are within the scope of SP-06).
- **Reviews:** `/v1/apps/{id}/customerReviews`. Read from the newest backward, up to the last seen ID.
