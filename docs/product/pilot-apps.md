# Pilot app proposal (P11)

> Last updated: 2026-12-03 — P11.03, P11.46 (M06, M10, [ADR-0033](../architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)) · Source: blueprint §25 M-06, §28 open question 1 ([frozen copy](../blueprint/mia-blueprint-v1.md))

The P11 pilot proves v1 on BubiApps' own apps ([core questions](core-questions.md)) before the repo goes public. The product owner confirmed the list in **M06** on 2026-11-04: PX v4, Simple Kashbok and VPN Atlantica (added by the owner). Sources BubiApps has no account for are not part of the pilot ([ADR-0033](../architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)).

## Confirmed pilot (2026-11-04)

| App | Store IDs | Platforms | Sources in the pilot | Not in the pilot |
|---|---|---|---|---|
| PX v4 (PX Clip Downloader) | Android `com.example.clipdownloader` | Android | `revenuecat`, `google_play`, `ga4`, `applovin_max`, `google_ads`, `ecb_fx`, `github` | `admob` (account closed) |
| Simple Kashbok | iOS `com.example.simplekashbok.jp`, Android `com.example.simplekashbok` | iOS, Android | `revenuecat`, `app_store_connect`, `google_play`, `ga4`, `google_ads`, `apple_ads` (API access given by the owner on 2026-11-05), `ecb_fx`, `github` | `admob` |
| VPN Atlantica | iOS `example.atlantica.vpn`, Android `example.atlantica.vpn` | iOS, Android | `revenuecat`, `app_store_connect`, `google_play`, `ga4`, `google_ads` if it has campaigns, `ecb_fx`, `github` (`example-org/vpn-atlantica`) | `admob` (the app uses `google_mobile_ads`; no account access) |

The owner connects these sources in the panel (M22); the agent then checks the syncs and runs the Q sessions over MCP (P11.03–P11.05). Q-05 (Apple Ads keywords) is answered from Simple Kashbok's Apple Ads data; every Meta, TikTok, MMP and paywall-vendor part is stated as unsupported.

## Owner pilot narrowing (2026-11-26)

To validate the end-to-end flow faster, the owner narrowed the live pilot install (M22) on 2026-11-26 to a single project, **VPN Atlantica** (iOS `example.atlantica.vpn`, App Store ID `1234567890`; Android `example.atlantica.vpn`), on `https://mia-pilot.example.ts.net:8790` with RevenueCat, App Store Connect, Google Play, GA4 and Google Ads connected (Google Ads part assignment follows `P11.28`; Apple Ads stays optional; AppLovin MAX is not used by VPN Atlantica). M22 (panel setup) is closed and the real-account ad write approval is tracked separately in M26 (`P9.12`, `P11.06`). Setup friction found and logged during M22: minimum password length lowered to 8 characters (`ba8ca99`), Google Play HTTP 204 empty monetization listings fixed (`9b5e293`), and always-visible search + pagination for "Find apps and campaigns" discovery lists queued as `P11.28`.

<a id="pilot-server"></a>
## Pilot server

- Host: `pilot-host` (this Ubuntu machine), compose project `mia-pilot` from `deploy/compose.yaml`, image `mia:pilot`, data volume `mia-pilot_mia-data` (real pilot data, kept).
- Master key: `~/.config/mia/pilot/mia_master_key` (owned by uid 10001, mode 0400) with an owner-readable copy `mia_master_key.backup` next to it; both stay outside every checkout.
- Access: tailnet only, `tailscale serve --bg --https=8790 http://127.0.0.1:8790` → `https://mia-pilot.example.ts.net:8790` (HTTPS, S-09). claude.ai and ChatGPT need a public name (M24, P10.07).
- Restart or upgrade from a checkout of `main`: `MIA_IMAGE=mia:pilot MIA_MASTER_KEY_FILE=~/.config/mia/pilot/mia_master_key docker compose -p mia-pilot -f deploy/compose.yaml up -d --build --wait`.
- Last redeploy (P11.03): 2026-12-03T20:05Z from the main checkout (`/home/mahir/Documents/mia` at `8b9f2c2`, the documented command above); the start re-tested Google Play (stale `auth_error` from 2026-11-27) and set it `active`, its pulls and 6 queued backfills finished by 20:13Z and gen 983 published them at 20:19Z. The previous one (2026-11-27T21:23Z at `3e380a3`, the first from the main checkout) migrated state 0023 → 0030 and ran the first `lake_maintenance`; its first new generation (755) published 14 minutes after the start. Every start takes a pre-upgrade backup in `/data/backups/`. A connection left on `auth_error` by an older version for a 403 the current code treats as optional (Play's `releases` before P11.40) is tested again on the next start and pulled again once the test passes (P11.66).
- Agent MCP token (P11.46, [ADR-0039](../architecture/adr/0039-mcp-sync-scope.md)): to query data and trigger `sync_request` without write-proposal rights, issue a token with the `read` and `sync` scopes (tracked for the live pilot as M27).

## Original proposal (P11.01)

The rest of this page is the agent's proposal from P11.01, kept for its reasons.

## Selection rules

- The app uses RevenueCat and Firebase and has had ad spend, so Q-01…Q-08 have real inputs.
- 2–3 apps; at least one ships on iOS **and** Android; at least one earns ad revenue (AdMob or AppLovin MAX).
- Every source the app needs is a connector MIA ships, so P11.03 can connect it without new code.

## How the list was built

The agent read the BubiApps app repos on the owner's machine (dependency files and store identifiers: `purchases_flutter`/RevenueCat, Firebase, `google_mobile_ads`/AppLovin MAX, attribution SDKs) and the owner's portfolio review of 2026-10-17 (which apps had paid campaigns and on which networks). Code shows which SDKs an app uses; it cannot show ad spend, so the spend column comes from that review and is for the owner to confirm in M06. No revenue or spend figures are copied here.

## Proposed pilot apps

| App | Store IDs | Platforms | RevenueCat | Firebase | Ad spend | Ad revenue | MIA connectors | Repo |
|---|---|---|---|---|---|---|---|---|
| Simple Kashbok | iOS `com.example.simplekashbok.jp`, Android `com.example.simplekashbok` | iOS, Android | yes (`purchases_flutter`) | yes (Analytics) | yes: Google App Campaigns, Apple Ads | yes: AdMob (with Pangle bidding) | `google_ads`, `apple_ads`, `admob`, `revenuecat`, `ga4`, `app_store_connect`, `google_play`, `ecb_fx`, `github` | `example-org/simple-kashbok` |
| PX Clip Downloader v4 ("PX Clip Downloader") | Android `com.example.clipdownloader` | Android | yes (Android SDK) | yes (Analytics, linked to Google Ads) | yes: Google Ads tROAS campaigns | yes: AppLovin MAX (AdMob until its account closed on 2026-09-25) | `google_ads`, `applovin_max`, `admob`, `revenuecat`, `ga4`, `google_play`, `ecb_fx`, `github` | `example-org/clip-downloader-v4` |

Why these two:

- **Simple Kashbok** is the only app with paid campaigns on both stores, so it covers the iOS-only paths: Apple Ads keywords (Q-05), App Store Connect analytics (Q-04) and the AdServices gap in attribution (Q-08). It sells in JPY, so FX handling is exercised.
- **PX Clip Downloader v4** has the longest continuous paid history and its revenue is ad-heavy, so it covers MAX ad revenue, the AdMob-to-MAX switch (Q-02 change history) and a Google Ads write target for P11.06.
- Together they cover every Q-01…Q-08 source family except Meta Ads, TikTok Ads, MMPs and paywall vendors, which none of the qualifying apps uses today. The pilot states those parts as unsupported in the Q sessions.

Points for the owner in M06:

- Simple Kashbok is published under the sister company EXAMPLECO (its Google Ads account is shared with v4). Confirm it counts as a BubiApps pilot app; with MIA's project isolation (U-09) each app stays its own project even though the ad account is shared.
- The v4 repo is in a personal GitHub account, not `BubiApps-LTD`; the M11 PAT for P11.09 must reach it.
- The v4 AdMob account is closed; the `admob` connection gives history only if the reporting API still answers, otherwise it is dropped for v4.
- An optional third app is possible only if the owner confirms paid campaigns for one of the near misses below.

## Considered, not proposed

| App | Platforms | Why not |
|---|---|---|
| Hide Calculator | iOS, Android | RevenueCat, Firebase and AdMob, but no known ad spend |
| FamilyLocation | iOS, Android | RevenueCat, Firebase and the Meta SDK, but no known ad spend |
| Breathing Exercise | iOS, Android | RevenueCat and Firebase, but no known ad spend and no ad revenue |
| Video Downloader v5, All Video Downloader, Pinterest Downloader, RedNote Downloader | Android | RevenueCat, Firebase and AppLovin MAX, but organic only today |
| X Video Downloader | Android | RevenueCat, Firebase and AppLovin MAX; past paid installs, no current spend |
| ParodifyAI, TryCut, Mochi Pack, Smart Alarm | iOS and/or Android | Not live in the stores yet, so no spend or revenue history |
