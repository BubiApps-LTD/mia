# Panel

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §14.1, §14.2, §14.3 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Principles

- The panel is a **setup and control** surface; it is not an analysis surface. It has no business metric charts (U-01). It has only operational visuals: freshness, row counts, storage, quota.
- Single user. The session cookie is `HttpOnly`, `Secure` (on HTTPS), `SameSite=Strict`. Optional TOTP.
- Accessible (WCAG 2.2 AA), usable with the keyboard, light/dark theme.

## Setup wizard (first launch)

1. **Welcome:** What MIA does and does not do, in 3 points.
2. **Admin password** (+ optional TOTP).
3. **Master key:** Generated on first launch if `/run/secrets/mia_master_key` does not exist. A "Back up this key; if you lose it, you will have to re-enter your credentials" warning and a one-time download.
4. **Mode selection:** "Try with demo data" or "Connect a source".
5. **First project:** Name and aliases → apps (iOS/Android).
6. **The project's sources:** In category order: revenue → store → ads → analytics → ad revenue → MMP. For a project-level source, a key is entered; for an account-level source, a connection is created (or an existing connection is selected) and the part that belongs to this project is marked. Each card: a step-by-step guide to the official console (credential setup only; not an attribution recipe), form, test, discovery.
7. **GitHub:** Connect the project's repo (can be skipped).
   Later projects are added from the Projects page with the same flow; account-level connections are not asked for again.
8. **Connect your agent:** Create a token; copyable commands for Claude Code, Cursor, Codex and Gemini CLI. Public URL and OAuth guide for claude.ai and ChatGPT.
9. **Done:** "Ask your agent: *What's connected in MIA and how fresh is the data?*"

## Information architecture

| Section | Content |
|---|---|
| **Projects** (home page) | Project cards: apps, source statuses (green/yellow/red), pending approvals. Project page tabs: **Sources** (the project's sources and bindings), **Apps**, **Campaigns** (bound campaigns), **Repos**, **Actions** (the project's proposals), **Data** (project-scoped catalog and SQL console) |
| **Connections** | Account-level connections and the projects they are bound to; credentials (hidden, "change" only); streams (on/off, schedule, restatement window information); backfill progress; recent errors; token expiry dates |
| **Unassigned** | Campaigns, store apps and ad units that could not be bound to any project; one-click binding to a project |
| **Data** | Catalog browser, table preview, column dictionary, freshness, `meta.gaps`; read-only SQL console (the same sandbox as MCP) |
| **Actions** (all projects) | Pending proposals with project labels (rationale, evidence, before/after diff, guardrail results, approve/reject), history, undo, guardrail settings, write master switch |
| **MCP** | Endpoint, tokens (create, revoke, scope), client configuration snippets, OAuth settings, recent calls |
| **Settings** | Public URL, backups, retention, security (password, TOTP, key rotation), update check (off by default), logs, "about" |
