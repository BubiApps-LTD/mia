# Product overview

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §0.1, §1.1, §1.2, §1.3, §1.4, §1.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Purpose

This document contains everything needed to turn MIA into a system that a one-person team (the product owner and AI agents) can develop autonomously: the product definition, philosophy and scope boundary, the data model, the real API behavior of each data source, the MCP contract, the security model for write actions, installation and operation, phases, acceptance criteria, and the rules to be enforced by machine.

**Most important goals:**

1. **MIA is a data layer, not an analyst.** Over time, agents may drift into adding metrics, scores or predictions on their own. We block this with an invariant (U-01) and a gate (`metrics:guard`).
2. **No ad account is touched without human approval.** There is a single approval path; it exists only in the panel and is enforced by machine (U-02, S-05).
3. **The user's data stays with the user.** There is no telemetry; every outbound request is on an allowlist (U-05).
4. **Self-hosting is easy.** One container, one data folder, first data in 15 minutes (J-01).

## Name, tagline, one sentence

- **Name:** MIA (Mobile Intelligence Agent)
- **Tagline (draft):** *"All your app growth data. One MCP. Your server."*
- **One sentence:** MIA is an open-source data layer that collects mobile app developers' ad, revenue, store, analytics and code data into a single historized database on their own servers, exposes it to any AI agent through a single MCP, and applies the ad changes the agent proposes with human approval.

## Five promises

1. **Your data stays with you.** The installation runs on your server. There is no telemetry. MIA sends no data to BubiApps or to any third party. **Honest note:** If your agent is a cloud LLM, the results of the agent's queries go to that provider. You choose this; you also decide, field by field, whether personal and restricted fields are shown over MCP (S-10).
2. **Everything in one place, with its history.** Ad, revenue, store, analytics and ad revenue data are stored together with their history. Even if a source changes past figures, old versions are not lost.
3. **One MCP, every agent.** Claude, ChatGPT, Cursor, Codex: all of them access the same data with the same tools.
4. **The agent proposes, you approve, MIA applies safely.** Limited, audit-logged and reversible write actions.
5. **It sees the code too.** Each app is linked to its GitHub repo; the agent can examine data and code together.

## Who it is for

- **Primary:** Indie developers and small studios with more than one mobile app. Teams that use RevenueCat/Adapty/Superwall, use Firebase, advertise on Google Ads, Meta, Apple Ads and TikTok, and work with an agent such as Claude Code. BubiApps itself is the first user.
- **Secondary:** Growth consultants and one-person marketing operators. They manage several client apps in their own installation; however, there is no multi-tenant structure in v1 (D-06).
- **Not for:** Enterprise BI teams, those looking for an attribution engine to replace an MMP, and those who want a ready-made dashboard without an LLM.

## What MIA is not

- It is not an analytics tool or a dashboard. It does not compute metrics and does not offer a chart board (U-01).
- It is not an MMP or an attribution engine. It stores the attribution claims reported by sources as they are and does not arbitrate between them.
- It is not an SDK. It does not add code to apps and does not collect events.
- It is not a chat app. There is no LLM inside it.
- It is not a notification or alerting system.
- It is not a tool for creating campaigns or producing creatives. Write actions are limited to the list in [§12.2](../writes/action-catalog.md).
- It is not a hosted SaaS (v1).

## Ownership and license

- **Copyright holder:** BUBIAPPS BILGI TEKNOLOJILERI ARGE LTD. STI.
- **Repo:** `github.com/BubiApps-LTD/mia`. Private first; made public in P12.
- **License:** AGPL-3.0-only. Rationale: anyone can install and use it for free, but if someone turns MIA into a closed cloud service, they must open their code. The door stays open for BubiApps to build its own hosted edition later.
- **Contribution model: CLA** (Contributor License Agreement; product owner decision, D-17). The product owner plans a paid edition in the future: if the star count rises, hosted MIA and/or team/enterprise features. The CLA makes it possible to also offer the code, including external contributions, under a commercial license. The CLA bot (CLA Assistant) is set up **before** the first external PR (M-13); a PR without a CLA is not merged.
- **Trademark:** Registering the word "MIA" on its own is difficult. A trademark search is recommended for the phrase "MIA – Mobile Intelligence Agent" and for the logo (M-09).
