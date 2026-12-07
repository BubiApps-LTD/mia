# Project isolation

> Last updated: 2026-12-07 — P14.04 · Source: blueprint §3.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

The user thinks in terms of products: "How is tROAS doing in my Twitter video download project?" MIA works the same way.

**Hierarchy:**

```
Project: Twitter Video Downloader   (aliases: "tw", "twitter indirici")
├── Apps: iOS (com.bubi.twdl) · Android (com.bubi.twdl)
├── Data sources (bindings)
│   ├── RevenueCat      → project key (this project only)
│   ├── Firebase / GA4  → property 123456 (iOS + Android streams)
│   ├── App Store       → this app, from the account connection "BubiApps ASC"
│   ├── Google Play     → this package, from the account connection "BubiApps Play"
│   ├── Meta Ads        → account connection "BubiApps BM" → ad account X → campaigns promoting this app
│   ├── Apple Ads       → account connection → this app's campaigns
│   └── AdMob / MAX     → this app's ad units
└── Repos: example-org/clip-downloader (+ backend)
```

**Why connections and bindings are separate:** Some credentials by nature see **many projects**. Examples: a single App Store Connect API key sees all apps in the team, a single Play service account sees all packages, and a single Meta Business account sees the campaigns of many apps. Re-entering these for every project both tires the user and wastes source quotas (ASC 3,500 requests per hour per key, Google Ads daily operations quota). Therefore:

| Connection type | Sources | What the user does |
|---|---|---|
| **Project-level** (the credential sees only one project) | RevenueCat (project key), Adapty (app key), Superwall (app), Firebase/GA4 (property), BigQuery bridge (dataset), Tenjin/AppsFlyer/Adjust app IDs | Inside the project, "Add source" → enters the key; the connection belongs to that project |
| **Account-level** (the credential sees many projects) | App Store Connect, Google Play, Google Ads, Meta Ads, Apple Ads, TikTok, AdMob, AppLovin MAX, MMP account tokens, GitHub PAT | The connection is created when it is first added in a project; in later projects the user selects "use existing connection" and marks only **the part that belongs to this project** (app, ad account, campaigns) |

What the user sees is always **the project's own source list.** Account-level connections are listed separately under Settings (key rotation, expiry).

**Campaign assignment:** Campaigns are assigned to the project automatically. The campaign's `app_id` is used in Google Ads, `promoted_object` / the store URL in Meta, the `promotedObjectId` of campaigns with `promotedObjectType = APPSTORE_APP` in Apple Ads (the app's Adam ID; scoped to the ad account), and `app_id` in TikTok. Other promotion types (e.g. Apple Maps brands) are explicitly stored as "unsupported". Campaigns that cannot be assigned automatically (e.g. web traffic campaigns) fall into the "Unassigned" list, and the user assigns them manually. Data from an unassigned campaign never mixes into any project.

**What isolation means:**

- `project_id` is **not written** to raw data; it is computed in `core` during modeling from the bindings (`core.project_bindings`, `link.campaign_app`). This way, if a campaign is later assigned to another project, a rebuild also moves its history to the correct project ([§8.4](../data/core-tables.md)).
- On MCP, data tools work **in project scope**. The agent first finds the project with `project_resolve("twitter video download")`; all later calls are limited to that project ([§11.4](../mcp/sandbox.md), [§11.5](../mcp/tools.md)).
- A write proposal can only be made on entities **assigned to that project**. A proposal on another project's campaign is rejected ([§12.1](../writes/approval-engine.md)).
- Portfolio questions ("which of my projects is doing best?") are possible, but the agent must request this explicitly with `scope: "portfolio"`. Project-scoped tokens do not have this scope.
- An MCP token can optionally be limited to a single project (e.g. to open only one project to a consultant).
- **Parts bound to no project (P14.04):** an app of a shared store account that no project binds is read only by the snapshot streams (Google Play prices and releases, App Store Connect price schedules, builds and product pages), which stay account-wide; its failure there never holds a project's stream, and the per-app time-series and review streams never read it ([Google Play](../connectors/google-play.md#bound-apps-only-in-the-per-app-api-streams-p1404), [App Store Connect](../connectors/app-store-connect.md)). Status texts served in project scope (`sync_status`, `sync_request`) redact every discovered part of a connection that is not bound to the project, also one bound to no project, and a connector's skip list names only the project's own apps and counts the rest (`scrub_foreign_parts`, `mia.connectors.base.skips`).
