# Independent review of the MIA blueprint (v1 draft)

Today is 2026-10-30. You are an independent senior reviewer with deep experience in mobile app growth / user acquisition (UA), subscription apps, ad-network APIs, data engineering and MCP-based AI agents. Do your OWN research on the web (official docs first, then credible practitioner sources). Do not trust the blueprint's claims just because they are written there.

## What to read

`mia-blueprint-v1.md` in the current directory (written in Turkish; ~1.850 lines). Read all of it.

## What MIA is (short)

MIA (Mobile Intelligence Agent) is an open-source (AGPL-3.0), self-hosted, single-user product by BubiApps. One Docker container pulls a mobile developer's data from ~17 sources (RevenueCat, Adapty, Superwall, App Store Connect, Google Play, Firebase/GA4 Data API, optional BigQuery bridge, Google Ads, Meta Ads, Apple Ads, TikTok Ads, AdMob, AppLovin MAX, AppsFlyer, Adjust, Tenjin, ECB FX) into a local DuckDB + Parquet store with full history, links them (campaign → app → project, user identities, attribution claims), and exposes everything to the user's own AI agent (Claude Code, ChatGPT, Cursor…) through one MCP server. The agent does all analysis; MIA also executes agent-proposed ad changes (pause/enable, budget, bid/target, keywords, countries) only after the human approves each one in the panel. Projects are the isolation unit: the agent resolves "my Twitter video downloader project" to a project and only sees that project's data. Each app project is linked to its GitHub repo so the agent can also read code.

The goal the owner cares about: the agent must be able to answer "what is my current tROAS, which ad sets are improving, which ads to pause / open / scale, which country and keyword to target, where is my funnel breaking, what change (price/paywall/onboarding) would improve conversion" — using MIA data plus the app's code.

## LOCKED owner decisions (do NOT propose changing these; work within them)

1. MIA computes NO business metrics, scores, signals, forecasts or LTV projections. It is only a data warehouse + input/output layer. Normalization and linking are allowed; calculation is the agent's job.
2. Chat happens only through MCP in the user's own agent. No LLM/chat inside the panel.
3. No notifications/alerts of any kind.
4. No MIA SDK / event collector inside apps.
5. BigQuery is optional, never required.
6. No fixed attribution-setup recipes/docs; the agent inspects the repo + current official docs and advises the user.
7. Single user (no roles, no multi-tenant) in v1.
8. Writes in v1 = human-approved only: status, daily budget, bid/target value, Apple Ads keywords/negatives, country targeting. No campaign/creative creation.
9. AGPL-3.0, repo private until a pilot on BubiApps' own apps passes, everything in the repo in English.
10. Storage = DuckDB + hive-partitioned Parquet + SQLite, single container.
11. Project isolation as described above.

If you believe a locked decision is genuinely harmful, you may add at most 3 short items in a separate final section "Challenges to locked decisions" — but the main findings must respect them.

## What to look for

1. **Gaps**: things a real growth team needs for the owner's questions that the blueprint's data model / connectors / MCP tools do not provide (missing data streams, missing fields, missing joins/keys, missing entity history, missing creative-level data, cohort-ready revenue data, SKAN/AdAttributionKit, refunds/chargebacks, trials, price changes, store experiments, etc.).
2. **Sector-reality corrections**: claims that are wrong or outdated vs. how these platforms and APIs actually behave in 2026 (API versions, auth, permissions, quotas, lookbacks, restatement windows, attribution realities like SKAN 4 / AdAttributionKit / Privacy Sandbox on Android / Meta AEM / Google ODM, Apple Ads attribution changes, GA4 limitations, RevenueCat plan gating, Play reporting, etc.). Verify with sources.
3. **Design flaws / risks**: architecture, DuckDB single-process concurrency, data volume, write-safety, MCP spec/client compatibility, security, self-host friction, OSS maintenance, legal/ToS issues with storing or acting on platform data, anything that would make the product fail.
4. **Missing items in phases / acceptance / spikes** that would block success.

Be concrete and skeptical. Prefer fewer, high-value, well-evidenced findings over long generic lists. Do not restate what the blueprint already handles correctly.

## Output format (Markdown, English)

```
# Review by <your model name>

## Findings
### F-01 <short title>
- Section: §x.y (blueprint section)
- Type: gap | sector-correction | factual-error | design-risk | phase/acceptance
- Severity: blocker | major | minor
- Finding: what is wrong or missing (2-5 sentences)
- Evidence: URLs (official docs preferred) + one-line what each says
- Suggested fix: concrete change to the blueprint
- Conflicts with a locked decision?: no | yes (#n) — explain

(repeat; aim for 10-25 findings, ordered by severity)

## Challenges to locked decisions (optional, max 3)

## Things the blueprint got right that you verified (max 5 bullets)
```
