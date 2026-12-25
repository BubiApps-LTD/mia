---
title: Write actions and guardrails
description: How an agent proposes ad changes and how MIA applies only what you approve.
---

Your agent can **propose** changes on Google Ads and Apple Ads, the ad platforms you can connect today. Meta Ads and TikTok Ads are built but cannot be connected yet (no scheduled sync in this version); the demo shows them on a sandbox where nothing is sent. MIA applies a change only after **you approve that action in the panel**. There is no approve or execute tool in MCP, so no agent can apply a change by itself.

## The flow

1. The agent calls `actions_propose` with one or more actions, a plain-text rationale and evidence queries.
2. MIA checks that every entity belongs to the project, reads its live state from the platform, validates the platform's constraints and your guardrails, and records the proposal with a before/after diff. The agent gets the panel link.
3. You review each action in the panel and approve or reject it. Some actions ask you to sign in again (budget increases, adding countries, starting a paused campaign).
4. Before applying, MIA checks again that the live state has not changed since the proposal (a stale proposal is refused), applies the action, reads the result back and only then marks it applied. Every step is audited.

## What can be proposed

| Action | Google Ads | Meta Ads (not connectable yet) | Apple Ads | TikTok Ads (not connectable yet) |
|---|---|---|---|---|
| `set_status` (pause/start) | Campaign, ad group, ad | Campaign, ad set, ad | Campaign, ad group, keyword | Campaign, ad group, ad |
| `set_daily_budget` | Campaign budget | Campaign or ad set | Campaign | Campaign or ad group (by CBO) |
| `set_bid_target` | tCPA/tROAS value | Ad set bid or ROAS floor | Ad group or keyword bid | The ad group's bid field |
| `keywords_add`, `negative_keywords_add` | — | — | ✓ | — |
| `targeting_countries` (add/remove) | Campaign locations | Ad set countries | Campaign countries | Ad group locations |

Anything else is refused: campaign creation, creatives, bid strategy changes, audiences. `actions_capabilities` lists what is enabled on your installation right now.

## Guardrails

| Limit | Default |
|---|---|
| Write master switch | **Off.** You turn it on explicitly. |
| Platforms and action types | All off; you enable them one by one |
| Budget increase in one action | At most 30% |
| Budget decrease in one action | At most 50% |
| Daily budget ceiling per entity | No budget increase until you enter it |
| Total daily budget increase per account | You set it |
| Bid and target change | At most 25% in one action |
| Countries added | At most 5 in one action |
| Keywords added | At most 50 in one action |
| Actions applied per day | 50 |
| Starting a paused entity | Counts as a budget increase |

Fixed platform rules apply on top, for example at most 4 budget changes per Meta ad set per hour. Every proposal states the platform's budget semantics and that undoing a change does not bring back money already spent or the learning state.
