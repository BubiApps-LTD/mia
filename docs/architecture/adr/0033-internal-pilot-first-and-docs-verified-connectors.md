# ADR-0033: Internal pilot first; connectors without a BubiApps account ship docs-verified

> Last updated: 2026-11-05 — P11.24 · Status: Accepted · Amends the P4–P6, P10 and P11 task plan in `TODO.md`; pilot scope in [pilot apps](../../product/pilot-apps.md)

## Context
Every connector is built and tested against fixtures written from the official API documentation (`fixture_origin: docs`). The plan then asked for a real-account check of every source (live-check, re-recorded fixtures and account spikes) and made the pilot (P11.03) wait for all remaining credentials (M22), TikTok onboarding (M05) and paid/trial accounts of vendors BubiApps does not use (M17). On 2026-11-04 every open task waited on a manual item, so the `/faz` chain had nothing to run.

BubiApps has no account for several sources: AdMob (the PX v4 account closed on 2026-09-25), Meta Ads, TikTok Ads, Apple Ads (the owner cannot provide API access), Adapty, Superwall, AppsFlyer, Adjust, Tenjin, and no Firebase → BigQuery export. Waiting for them blocks the pilot for sources no pilot app can exercise.

## Decision
- **Internal pilot first, public later.** The pilot runs on BubiApps' own apps with the sources BubiApps really uses. Going public (P12.10) stays the last step, with its own manual items (domain, CLA, trademark, legal review, isolated runner).
- **Pilot apps (M06):** PX v4 (PX Clip Downloader), Simple Kashbok and VPN Atlantica.
- **Pilot server (M10):** this machine (`pilot-host`), compose project `mia-pilot`, reached inside the tailnet only through `tailscale serve` at `https://mia-pilot.example.ts.net:8790` (HTTPS, S-09). No public HTTPS name for the pilot.
- **Owner-entered credentials:** the owner creates the projects, adds the apps and connects the sources in the panel; the agent then connects an MCP client and runs the question sessions. Real-account sources: RevenueCat, App Store Connect (with the vendor number), Google Play, GA4, AppLovin MAX and Google Ads.
- **Docs-verified connectors:** AdMob, Meta Ads, Apple Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin and the BigQuery bridge keep their docs-based fixtures and ship labeled "verified against the official API documentation, not yet on a real account". Their real-account tasks (P4.17 and P4.18 for Meta and Apple Ads, P5.09, P6.09, P6.10) are skipped (`[~]`), and M05 and M17 are closed as not pursued. After the repo is public, users report differences through an issue template, and a report becomes a fix task like any live-check finding.
- **Remote clients (P10.07):** claude.ai and ChatGPT connect from the internet, so they need a public HTTPS name; P10.07 waits on the new manual item M24 instead of M10.

## Alternatives
- **Trial or paid accounts for every vendor:** cost and onboarding time for sources no BubiApps app uses, and the accounts would hold no real traffic to compare with.
- **Wait for all credentials before the pilot:** the original plan; it stopped every agent task.
- **Drop the unverified connectors from v1:** loses most of the catalog for a check that users can do on their own accounts.

## Consequences
- P5 and P6 close; P4 keeps only the Google Ads and App Store Connect real-account tasks; P11.03 waits only on M22 (the owner's panel setup) instead of M06, M10 and M22.
- The pilot cannot answer Apple Ads (Q-05) or Meta and TikTok questions; the Q sessions state those parts as unsupported.
- A label for docs-verified connectors in the README, the site and the panel, and a connector-report issue template, become a P12 task (P12.15).

## Note 2026-11-05: Apple Ads joins the pilot
The owner gave the agent Apple Ads API access on 2026-11-05 (the first trigger below). Apple Ads leaves the docs-verified list: P11.19–P11.23 moved the connector to the shape the owner's real account answered (read-only checks), P11.25 follows for the entity queries, and Simple Kashbok pilots `apple_ads`, so the Q sessions answer Q-05 ([pilot apps](../../product/pilot-apps.md), [Apple Ads](../../connectors/apple-ads.md)). No real Apple Ads write is sent without the owner's approval (U-02).

## Revisit when
- BubiApps opens an account for one of the docs-verified sources; its skipped real-account task is reopened as a new task.
- A user report shows a docs-based fixture differing from a real account.

## Enforcement
Plan-level decision: `TODO.md` task markers and the manual table; `infra/scripts/next_task.py --list` shows no task waiting on a closed or dropped manual item. The label is enforced by P12.15's test.
