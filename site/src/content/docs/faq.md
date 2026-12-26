---
title: FAQ
description: Common questions about MIA.
---

More answers, each with its source, are in the repository's [FAQ](https://github.com/BubiApps-LTD/mia/blob/main/docs/faq.md) and its linked pages (quick start, security model, alternatives).

## Why doesn't MIA compute metrics?

Because your agent should. MIA is a data warehouse with an entry and an exit: it stores what the sources report, completely, with history and provenance, and serves it through MCP. It has no ROAS, LTV, score, signal or forecast of its own.

- **One place for logic.** Definitions such as "a payer" or "day-7 revenue" differ per team and per question. If MIA computed them, your agent would have to second-guess MIA's choices; with raw data it states its own and you can read them.
- **It does not get stale.** Agents get better every month; a metric layer frozen into a product does not.
- **It keeps MIA small.** A smaller product is easier to trust, to audit and to run on your own server.

What MIA does give the agent: a catalog of every table and column with grain, keys, join recipes and pitfalls, the restatement window of each source, and caveats with every result. A value the source itself computed (a vendor chart, a cohort LTV in an MMP report) is kept as the source reported it and marked `vendor_computed`.

## Which agents work with it?

Any MCP client that speaks streamable HTTP: Claude Code, Cursor, Codex CLI and Gemini CLI with a token, Claude Desktop through a bundle, claude.ai and ChatGPT through OAuth over HTTPS. See [connecting agents](/connect-agents/).

## Does MIA send my data anywhere?

No. There is no telemetry. MIA calls only the API hosts of the sources you connect (each [source page](/sources/) lists them) and, only if you turn it on, GitHub's release endpoint for the update check. Your agent receives the data it queries; that is between you and your agent's provider.

## Can my agent change my ad accounts?

Only by proposing. Each action waits for your approval in the panel, within guardrails, with the master switch off by default. See [write actions](/writes/).

## What does it cost?

MIA is free and open source (AGPL-3.0). You pay for your own server and for the API plans of your sources, where a source charges for API access.

## What if I lose the master key?

The saved credentials cannot be opened without it; you would enter them again. Your data in the lake stays readable. Back the key up away from the server.
