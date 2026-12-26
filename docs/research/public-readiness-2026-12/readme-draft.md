> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: base round-1 draft `readme-a.md` (raw material), grafts from `readme-b.md`; binding decisions `decisions.md` appendix A; judge reports from the round-1 README judges (kept outside the repo); the research files in this folder; repo facts and every decision cited in `readme-draft-notes.md`.
> Draft v2 for owner approval. Strip these header lines when this file becomes `README.md`. In this pack, links to existing files carry a `../../../` prefix (drop it in `README.md`), and a link to a page that does not exist yet is written as `<!-- LINK … -->`; restore it when the page exists (P25.05). Image and `<picture>` paths stay root-relative. `<!-- TARGET … -->` marks a sentence that is not true yet; `<!-- ASSET … -->` describes a visual that does not exist yet.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/mia-logo-dark.svg">
    <img src="docs/assets/brand/mia-logo.svg" alt="MIA" width="240" height="80">
  </picture>
</p>
<!-- ASSET A01 · wordmark lockup, light + dark SVG (paths only) · shown 240×80, ≤10 KB · l3 "Insignia" letters: M.I.A with two brass lozenge stops, no trailing stop, brass hairline, spaced "MOBILE INTELLIGENCE AGENT" · same paths as today so test_brand.py and site:check keep working -->
<!-- Superseded 2026-12-21: the owner chose the nameplate (decisions.md) -->

<h1 align="center">MIA (Mobile Intelligence Agent)</h1>

<p align="center">
  <b>Talk to your app data.</b><br>
  MIA is an open-source, self-hosted MCP server for mobile apps. It keeps your ads, subscriptions, store, analytics and code data in one place on your own machine, with a memory for each project, and serves it to the AI agent you already use.
</p>

<p align="center">
  <a href="#install-then-let-your-agent-set-it-up">Install</a> ·
  <a href="#what-can-i-ask">What can I ask?</a> ·
  <a href="#alternatives-what-mia-does-better-and-worse">Alternatives</a> ·
  <a href="docs/README.md">Docs</a> ·
  <img alt="License: AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-5a6578" height="20"> <img alt="Latest release" src="https://img.shields.io/github/v/release/BubiApps-LTD/mia?color=5a6578&label=release" height="20"> <!-- TARGET: the release badge depends on the first tagged release (P12.09, M19) -->
</p>

<p align="center">
  <a href="docs/use-cases/why-revenue-dropped.md">
    <picture>
      <source media="(max-width: 600px)" srcset="docs/assets/readme/hero-mobile.svg">
      <img src="docs/assets/readme/hero.svg" width="838" alt="Animation: ad, subscription, store, analytics and code sources flow into MIA on your machine, and one MCP connection leads to your AI agent. Asked why Snap Recipes is earning less than the other apps, the agent reads RevenueCat, Google Play releases, the GA4 paywall funnel, a GitHub commit and its project memory, and answers: Android trial starts fell from 7% to 2% when release 4.12.0 reached Google Play, because commit #212 picks the annual plan by an ID that Google Play writes differently.">
    </picture>
  </a>
  <br>
  <sub>Fictional demo apps with a planted cause, so you can check the answer. MIA serves the rows; your agent does the math.</sub>
</p>
<!-- ASSET A02 · hero.svg: animated SVG (CSS keyframes; prefers-reduced-motion shows the last frame), its own ink card so one file serves light and dark, 1676×838 viewBox shown at 838, ≤120 KB · hero-mobile.svg: square 648×648 (4:5 if the answer does not fit at ≥14 px rendered), six sources, question and answer, ≤90 KB · hero-static.png: the last frame, 1676×838, ≤300 KB, for the social preview, the site and launch posts · copy deck: `decisions.md` appendix A §3, numbers from the recorded run REC-1 · source names as text chips with MIA glyphs until M08 -->
<!-- TARGET: hero, caption and alt depend on the demo story G-01, G-02, G-05, G-08 and the recorded run REC-1 (demo-story.md §1, §4, §5) -->

```bash
docker run -d --name mia -p 127.0.0.1:8790:8790 \
  -v mia-data:/data -v mia-keys:/keys ghcr.io/bubiapps-ltd/mia
claude mcp add-json -s user mia '{"type":"http","url":"http://127.0.0.1:8790/mcp",
  "headersHelper":"docker exec mia mia agent-header"}'
# then tell your agent: "Set up MIA with the demo data."
```
<!-- TARGET: depends on the published image (P12.09, M19), the key volume (AS-1), the header helper `mia agent-header` (AS-5, M33), the setup prompt (AS-6) and demo reads before the admin password (AS-7, M33b) -->

The demo needs no account and no key. Codex, Cursor, Gemini CLI, VS Code and remote servers: one line each in [Install](#install-then-let-your-agent-set-it-up).

**Status: pre-release.** 8 of 17 connectors are checked on a real account; 9, including Meta Ads, TikTok Ads and AdMob, only against the vendors' API docs. No change has been sent to a real ad account yet. [Details](#status)

## At a glance

- **What it is.** One container that collects your app's ad, subscription, store, analytics and attribution data into a dated, SQL-queryable store on your machine or server. It serves that data, your GitHub repositories and a memory for each project through one MCP server.
- **Who it is for.** Mobile developers and small studios, from one app to a few dozen, who already work with an AI agent: Claude Code, Codex, Cursor, Gemini CLI, VS Code or any other MCP client.
- **What it sees.** 16 data sources, daily exchange rates and your GitHub repositories. [The list](#what-does-it-connect-to).
- **What you get.** Answers to questions that cross sources, numbers as they stood on any past day, a fresh pull when your agent asks for one, your code next to your numbers, and notes that carry findings and decisions from one conversation to the next.
- **What it never does.** Compute a metric, change an ad account before you approve that one change, send telemetry, or show a saved key again.
- **Cost and license.** Free, AGPL-3.0. You pay for your own machine and your own agent.

## What can I ask?

The questions you answer today by opening five dashboards and finishing the sum in a spreadsheet. Your agent pulls the rows it needs from MIA, joins them, does the math and says where each number came from.

| You ask | Your agent reads |
|---|---|
| *Am I making money this week after ad spend and refunds?* | Spend from each ad network, subscription revenue and refunds, exchange rates |
| *Why is one of my apps earning less than the others?* | Revenue and installs per app, store releases, the analytics funnel by app version, the app's repository |
| *Did the last release cost me trials?* | Release dates per store, trial starts by version, the paywall code and its commits |
| *What's my ROAS by country and platform over the last 90 days?* | Spend by campaign and country, installs, the revenue of each install cohort |
| *Which campaign should I pause?* | Spend, the network's install claims against store installs, attribution on paying users; it ends in a change you approve |
| *Meta says I got more installs than the App Store shows. Who is right?* | Meta Ads, App Store Connect, attribution on paying users |
| *Meta restated last week's conversions. What changed?* | The same rows today and as they were last Monday |
| *Why did refunds jump in September?* | Refunds by product and day, the history of your subscription offerings |

On your own data these work once the sources are connected. The demo data has a planted cause behind each one. <!-- TARGET: the demo answers depend on G-01…G-10 (demo-story.md §2: spend model, offerings, weekly pulls, sandbox ad accounts) --> Revenue per campaign needs attribution, from an MMP (AppsFlyer, Adjust, Tenjin) or the attribution your subscription SDK records. Without it, your agent answers by country and platform instead.

**The question in the animation, as the agent worked it** (trimmed from a recorded run on the demo data): <!-- TARGET: calls and numbers come from REC-1; depends on G-01…G-08 and R-01 -->

```text
project_overview  Snap Recipes: 2 apps, RevenueCat, both stores, GA4, a repo, memory brief
sql_query         revenue per install by app and month, USD: Snap Android falls from Aug 18
sql_query         trial starts per install by store: Android 7% -> 2%, trial-to-paid flat
sql_query         Google Play production releases: 4.12.0 at 20% Aug 18, 100% Aug 21
sql_query         GA4 funnel by app version: paywall tap -> purchase 82% -> 30% on 4.12.x
repo_log          src/paywall: "paywall: preselect the annual trial plan (#212)", Aug 11
repo_read         the paywall screen: the plan is chosen by product.identifier
sql_query         store product IDs: Google Play writes snap_premium_annual:annual-p1y
memory_write      the cause, the suggested fix, the decision to hold Android spend
```

**Answer:** Android trial starts fell from 7% to 2% when 4.12.0 reached Google Play. Commit #212 picks the annual plan by an ID that Google Play writes differently, so "Start free trial" does nothing.

![Recorded session: asked "Am I making money this week after ad spend and refunds?", the agent queries spend, revenue, refunds and exchange rates through MIA and answers with profit per app, listing the tables it used.](docs/assets/readme/ask-week.svg)
<!-- ASSET A03 · animated SVG transcript from infra/scripts/session_recording.py (raise its 48 KB cap per recording, R-01), its own ink card, system mono stack · 1676×760, shown at 838, ≤200 KB · the Monday question on demo data: tool calls, their row counts, the answer per app with the provenance line · source of truth: recorded run REC-6 after the spend model G-03 -->

**MIA does not compute metrics.** It hands your agent the numbers each source reported, with where and when they were pulled. Your agent writes the SQL and does the math, so you can read the definition it used. Values a source computed itself, such as an MMP's LTV, are kept and labelled as the vendor's. If the numbers should be fresher, your agent asks MIA to pull again before it answers. More questions, each with a recorded answer: use cases <!-- LINK docs/use-cases/README.md: page does not exist yet -->. <!-- TARGET: new page -->

## Does it remember what we found?

Yes. Each project has a memory that your agent writes and reads, a small second brain in Markdown: what the app is for, its products and releases, ad and revenue notes, data quirks, a glossary, your conventions, and dated decisions with the reason behind each. A project is one product: its iOS and Android apps, their sources and their repositories. Topic notes link with `[[wikilinks]]`, and a run log keeps one line per conversation: what was asked and what was found. The next conversation starts with a short brief of all this, so your agent picks up where you stopped.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/memory-brief-dark.svg"><img src="docs/assets/readme/memory-brief-light.svg" width="838" alt="Left: the memory brief the agent receives when a new conversation about Snap Recipes starts, with the overview, the note index and last week's run log line. Right: the agent's first reply, which picks up the decision to hold Android ad spend until the paywall fix ships."></picture></p>
<!-- ASSET A04 · static two-pane SVG, light + dark · 1676×900, shown at 838, ≤60 KB · left: the brief project_overview returns in conversation 2; right: the first agent turn ("On Dec 22 you decided to hold Android spend until the paywall fix is live. Checking whether a fix shipped…") · source of truth: raw/demo-story/conversation-2-brief.txt and REC-3 (demo-story.md §3) · TARGET: depends on G-11, REC-2, REC-3, P19.08 -->

- **Findings, not figures.** Notes hold causes, decisions and context. Current numbers always come from the data.
- **Every edit is a revision** you can compare and revert. Each write is checked for size, keys, personal data and instructions hidden in text.
- **Obsidian-compatible.** Export a project's memory as a vault, or import a vault, a `CLAUDE.md` or loose Markdown notes.
- **No transcripts.** MIA keeps what a conversation found, not the conversation. You can turn memory off for a project.
- **Why not just `CLAUDE.md`?** It lives in one repo, for one client, and is cut off when it grows too long. MIA's notes sit next to the data they describe, every client you connect reads the same notes, and a write over the size limit is refused instead of truncated.

How it works: project memory <!-- LINK docs/memory.md: page does not exist yet -->. <!-- TARGET: new user page; the spec is docs/product/project-memory.md -->

## Install, then let your agent set it up

You need Docker and 2 vCPU, 2 GB RAM and 10 GB of disk: Linux, macOS with Docker Desktop or OrbStack, or Windows with WSL2. A laptop is fine. MIA pulls while it runs and catches up on the missed days when it starts again; campaign settings and other snapshots are recorded only while it runs. For syncing around the clock, use a small always-on machine or VPS.

### 1. Start MIA

Run the `docker run` line from the top. You get one container and two named volumes: one for your data, one for the encryption key that MIA creates on first start. MIA listens on `127.0.0.1:8790` only. Port taken, hardened flags, Compose or the install script [`deploy/install.sh`](../../../deploy/install.sh): [deployment](../../../docs/operations/deployment.md). <!-- TARGET: depends on P12.09 (M19) and AS-1; install.sh picking a free port depends on AS-2, AS-3 -->

### 2. Connect your agent

The `claude mcp add-json` line from the top holds no token. Each time Claude Code connects, it runs `docker exec mia mia agent-header`, which asks MIA for a short-lived one, so nothing secret lands in your config or in the container log. <!-- TARGET: depends on AS-5 and M33 (option 2) -->

- **Codex:** add this to `~/.codex/config.toml`: <!-- TARGET: depends on AS-5 -->
  ```toml
  [mcp_servers.mia]
  url = "http://127.0.0.1:8790/mcp"
  http_headers_helper = "docker exec mia mia agent-header"
  ```
- **Cursor, Gemini CLI, VS Code:** `docker exec mia mia setup-token` prints a 60-minute setup token and the line for your client. Your agent finishes setup with it, and MIA then shows you a long-lived token once, on its own page. <!-- TARGET: depends on P16.14 (M33) and P17.21 -->
- **MIA on another machine:** open a tunnel first (`ssh -L 8790:127.0.0.1:8790 <server>`) and use `ssh <server> docker exec mia mia agent-header` as the helper. <!-- TARGET: depends on AS-5, AS-9 -->
- **claude.ai and ChatGPT** connect from the vendor's cloud, so MIA needs a public HTTPS address first: [remote access](../../../docs/operations/remote-access.md).

### 3. Ask

Tell your agent *"Set up MIA with the demo data."* It loads three fictional apps with twelve months of data and answers from them. For your own apps, say *"Connect my RevenueCat"*, or App Store Connect, Google Ads, GitHub. Your agent creates the project, adds the apps, connects and tests each source, links your repositories and starts the first sync. <!-- TARGET: depends on AS-6, AS-7 and the loopback fix for connection_credential_link (C-02); end to end, P17.32 --> You do the three things an agent should not:

- set an admin password and save a backup of the encryption key, once, on a MIA page; <!-- TARGET: P16.15 -->
- type each source key on MIA's own page, so keys never pass through the chat;
- approve ad changes.

If your client cannot open those pages itself, your agent gives you a single-use link instead. <!-- TARGET: depends on P16.10 (M32) --> The demo's three projects stay in the install you load them into; to keep your real install clean, try the demo in a throwaway container (getting started <!-- LINK docs/getting-started.md: page does not exist yet -->). <!-- TARGET: depends on AS-8 and the new page -->

![Terminal recording: one docker run line starts MIA, one line connects Claude Code, the agent loads the demo and answers its first question, then MIA opens its own page for a RevenueCat key, which afterwards shows only as saved.](docs/assets/readme/setup.svg)
<!-- ASSET A05 · animated SVG terminal (brand palette and --mia-font-mono, test_brand.py rules), its own ink card · 1676×760, shown at 838, ≤150 KB · source of truth: the K4 clean-VM run of scn_time_to_first_answer (agent-setup.md §3.6), recorded with session_recording.py; successor of docs/assets/readme-install.svg · TARGET: AS-1…AS-7, P16.14, P16.15, C-02 -->

<details>
<summary>Build from source and set it up in the panel (the path that works before the first release)</summary>

```bash
git clone https://github.com/BubiApps-LTD/mia.git && cd mia/deploy
head -c 32 /dev/urandom > mia_master_key && chmod 0400 mia_master_key
sudo chown 10001:10001 mia_master_key   # the container runs as uid 10001
docker compose up -d --build --wait     # panel and MCP on 127.0.0.1:8790
```

Open <http://127.0.0.1:8790>, set the admin password, save the key backup and choose demo data or a source. The wizard's last step prints the line for your client, for Claude Code:

```bash
claude mcp add --transport http mia http://127.0.0.1:8790/mcp --header "Authorization: Bearer mia_…"
```

Back up `mia_master_key` somewhere other than this machine: without it, saved keys cannot be opened.
</details>

Every client, the failure cases and a throwaway demo: getting started <!-- LINK docs/getting-started.md: page does not exist yet -->. <!-- TARGET: new page -->

## What does it connect to?

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/sources-dark.svg"><img src="docs/assets/readme/sources-light.svg" width="838" alt="The sources MIA collects from, by kind. Ads: Google Ads, Apple Ads, Meta Ads, TikTok Ads. Subscriptions: RevenueCat, Adapty, Superwall. Stores: App Store Connect, Google Play. Analytics: GA4 and Firebase raw events in BigQuery. Ad revenue: AdMob, AppLovin MAX. Attribution: AppsFlyer, Adjust, Tenjin. Code: GitHub. Reference: ECB exchange rates. A small mark shows the sources checked on a real account."></picture></p>
<!-- ASSET A07 · static SVG grid, light + dark · 1676×560, shown at 838, ≤40 KB · source names as text chips grouped by kind with MIA-drawn category glyphs; a small mark on the 8 real-account connectors · generated from backend/mia/connectors/*/connector.yaml (display_name, category, verification) so it cannot drift; vendor marks only where M08 grants them -->

Checked on a real account: RevenueCat, App Store Connect, Google Play, GA4 (Firebase Analytics), Google Ads, Apple Ads, AppLovin MAX, ECB exchange rates.

Docs-verified ([report a difference](../../../.github/ISSUE_TEMPLATE/connector-report.yml)): AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, Firebase raw events (BigQuery). These are built and tested against each vendor's API documentation, not yet on a live account.

Plus your GitHub repositories, read-only: file tree, search, file contents and commit log (no diffs, pull requests or issues).

**History.** The first sync pulls the newest days first, so recent data arrives before old data, then works back as far as each source allows: 37 months of Google Ads and Meta Ads, 365 days of App Store daily sales, 45 days of AppLovin MAX user-level revenue. Setup guide and limits per source: [source catalog](../../../docs/connectors/README.md). Missing one? The connector guide is in [CONTRIBUTING.md](../../../CONTRIBUTING.md).

## How does it work?

**MIA collects. Your agent analyzes. You decide.**

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/how-it-works-dark.svg"><img src="docs/assets/readme/how-it-works-light.svg" width="838" alt="Diagram: sources feed write-once pulls into a versioned DuckDB and Parquet store on your machine; one MCP server serves it, with your repositories and the project memory, to your agent; ad changes go back only through your approval."></picture></p>
<!-- ASSET A08 · static SVG diagram, light + dark · 1676×700, shown at 838, ≤40 KB · a labelled still of the hero's rail: sources → write-once pulls → versioned store → one MCP server (+ repos, + memory) → your agent → proposal → your approval → read-back; three labels collects / analyzes / decides · source of truth: docs/architecture/overview.md, AGENTS.md invariants -->

- **Collects.** Connectors pull each source on its own schedule. Every pull is kept as a write-once file, and a versioned DuckDB + Parquet store keeps the history, so "as it was last Tuesday" is one query and restated numbers become new versions. MIA links a store app to its subscription app and its campaigns only by IDs the sources report. It never guesses.
- **Analyzes.** Your agent reaches everything through one MCP server: read-only SQL in a sandbox, a catalog of what each table means, your repositories and the project memory. Every result names its tables, when each source was last pulled and what to watch out for.
- **Decides.** You. Nothing changes in an ad account until you approve it.

**Is it heavy on my agent's context?** MIA has about 90 tools. Claude Code loads only their names at the start and fetches a tool's details when it needs it. Every result is cut to about 8,000 tokens by default (20,000 at most) and the rest is paged, and the memory brief stays under 8.5 KB.

Details: [architecture](../../../docs/architecture/overview.md) · [storage](../../../docs/data/storage.md) · [MCP tools](../../../docs/mcp/tools.md).

## Can my agent change my ads?

Only after you approve that one change. Your agent can propose a pause, a budget, a bid, keywords or countries on Google Ads, Meta Ads, Apple Ads or TikTok Ads. MIA checks the proposal against your guardrails and shows it on its Approvals page. <!-- TARGET: a single-use review link from the chat depends on P17.27 (M31) --> After you approve, MIA re-reads the campaign, sends the change only if nothing moved in between, and reads the result back.

No MCP tool can approve, and writes stay off until you turn them on. No change has been sent to a real ad account yet: writes are tested against simulated ad platforms.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/approval-dark.png"><img src="docs/assets/readme/approval-light.png" width="838" alt="MIA's Approvals page with one proposed change: pause one TikTok campaign, with the values before and after, the guardrail checks, the agent's reason and evidence queries, and Approve and Reject buttons."></picture></p>
<!-- ASSET A09 · screenshot PNG (or WebP), light + dark · 1676 wide, shown at 838, ≤250 KB each, cropped to the proposal card · source of truth: panel/e2e/capture.spec.ts on demo data, proposal from REC-4 · TARGET: needs the capture fix C-05, demo sandbox ad accounts G-10 and the new panel (O-04) -->

How it is enforced: [approval engine](../../../docs/writes/approval-engine.md) · [guardrails](../../../docs/writes/guardrails.md).

## Where does my data go?

- **It stays on your machine.** One container, one data folder.
- **MIA sends nothing home.** No telemetry. Each connector can reach only its own source's API domains, enforced in the one HTTP client every connector uses and checked by a test.
- **Keys are typed on MIA's own page**, encrypted at rest and never shown again, in the panel or over MCP. The encryption key lives on the same machine, so keep its backup somewhere else.
- **Every agent query is logged** with its full SQL; `mia mcp-calls` lists them.
- **Repositories are read-only.** MIA clones them with a fine-grained GitHub token that can only read contents.
- **Tokens can be narrowed.** A new agent token reads every project; limit it to one project and it sees only that project's data, notes and errors.
- **Your agent's model provider sees what your agent reads**, as with any tool you connect. If your agent also has a tool that sends data out, such as web fetch or email, what it read from MIA can leave through that tool. Text from sources and repositories reaches the agent marked as untrusted.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/key-page-dark.png"><img src="docs/assets/readme/key-page-light.png" width="838" alt="MIA's own page for a source key, opened at 127.0.0.1: after saving, the field shows only that a key is saved and will never be shown again."></picture></p>
<!-- ASSET A10 · screenshot PNG, light + dark · 1676 wide, shown at 838, ≤200 KB · /connect/<id> after saving: the masked field reads "saved · never shown again", MIA's own address visible in the page header · source of truth: panel/e2e/capture.spec.ts · TARGET: C-05, C-02, O-04 -->

Details: what leaves your machine <!-- LINK docs/security/privacy.md: page does not exist yet --> · [secrets](../../../docs/security/secrets.md) · [threat model](../../../docs/security/threat-model.md). <!-- TARGET: privacy.md is a new page -->

## Who is it for?

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/why-dark.svg"><img src="docs/assets/readme/why-light.svg" width="838" alt="Before: one question spread across five console windows, each showing its own slice. After: the same question asked once to your agent and answered from one place, with the source tables listed."></picture></p>
<!-- ASSET A11 · static SVG, light + dark · 1676×560, shown at 838, ≤30 KB · five neutral MIA-styled frames labelled store, subscriptions, ads, analytics, commits → one question card with its source list · no vendor UI, no vendor marks (legal-brand.md §3.2 rule 6) -->

Mobile developers and small studios, from one app to a few dozen, who open five consoles every morning and still finish the sum in a spreadsheet. If you already use an AI agent for code, MIA gives it the business side too. In a studio, the growth lead can ask the questions while a developer runs the server: payback by install cohort, spend pacing across networks, what moved after a network restated last week.

**Why it exists.** The answer to "why did revenue drop?" is usually split between a store console, RevenueCat, an ad network, your analytics and a commit from three weeks ago. Each tool shows its own slice for its own time window. None keeps last month's view, reads your code or remembers what you decided. MIA keeps all of it in one place your agent can read.

**Not for you if** you want dashboards or a daily KPI email without an agent (MIA computes none), you will not run any machine, you want an agent to run campaigns on its own, you already have a warehouse with ETL and a semantic layer (put an MCP server on that), you need team roles or SSO, or your company cannot use AGPL software.

## Alternatives: what MIA does better and worse

*As of December 2026. Sources, prices and corrections: MIA and its alternatives <!-- LINK docs/alternatives.md: page does not exist yet -->.* <!-- TARGET: new page, draft in alternatives.md §10 -->

| | Self-hosted | One SQL query across store, revenue and ads | Own history ("as of") | Reads your repo | Memory per project |
|---|---|---|---|---|---|
| **MIA** | ✓ | ✓ | ✓ | ✓ tree, search, files, log | ✓ |
| Vendor MCP servers (Google Ads, Meta, RevenueCat, GA4…) | some | — one source each | — live API windows | add a git server | add a memory tool |
| Airbyte or dlt + DuckDB + your own MCP server | ✓ | you build it | you build it | add a git server | add a memory tool |
| BI on a warehouse (Looker, Metabase) | if you host it | once you model it | if you snapshot it | — | — |
| Your MMP (AppsFlyer, Adjust, Tenjin) | — | partial; MIA reads it as a source | its own retention | — | — |
| Supermetrics, Windsor.ai, Coupler.io | — | partial: no App Store Connect | not stated | — | — |
| Seametric, HeyMetra, Ertori | — | reports, no SQL | partial | — | — |
| PostHog Cloud warehouse + MCP | — | ✓ HogQL | partial | — | — |
| `CLAUDE.md`, Claude memory, mem0, basic-memory | ✓ | — | — | — | per repo or per client |

**Better.** We found no other tool that combines these five: open source you run yourself, a dated history you can query as of any day, your code in the same conversation, a memory per project, and ad changes approved outside the chat.

**Worse.** Setup is a container, not a URL. Data is synced on each source's schedule, not live; your agent can ask for a fresh pull. Per-vendor actions are shallow: MIA does not configure RevenueCat products or paywalls, publish builds or answer reviews. Nine connectors are checked against documentation only. Repository reading stops at the commit log. One owner, no team roles.

**Why not dlt + DuckDB + the vendors' own MCP servers?** You can, and for one question about one source the vendor's server is the better tool; it runs next to MIA in the same client. What you would rebuild: 16 maintained connectors that handle restated numbers and keep versions, exchange rates, links between store apps, subscription apps and campaigns from the IDs the sources report, raw pulls the store can be rebuilt from, a SQL sandbox sized for an agent's context, the source and pull time on every result, a memory with revisions, and an approval flow for ad changes with read-back.

## Status

Pre-release. MIA runs on a real install today with the connectors above, SQL history "as of" any day, on-demand refresh, repository reading, project memory with Obsidian export and import, and ad-change proposals approved in the panel. Not done yet: <!-- TARGET: re-check this list and every count on release day (P12.10) -->

- a published image, so the one-line install above works (until then, build from source as shown under Install);
- agent-led setup on a default local install, end to end;
- the planted stories in the demo data;
- a write sent to a real ad account, and real-account checks for the 9 docs-verified connectors.

Found a difference with your account? Use the [connector report](../../../.github/ISSUE_TEMPLATE/connector-report.yml).

## FAQ

<details><summary><b>Does MIA calculate ROAS, LTV or churn?</b></summary>

No. Your agent does, from the raw numbers MIA serves, and it can show you the SQL. MIA stores what each source reported, including values the vendor computed itself, labelled as the vendor's.
</details>

<details><summary><b>Can my company run it internally without publishing anything?</b></summary>

Yes. Running MIA for your own team, even modified, publishes nothing. AGPL-3.0 asks for your changes only if you let people outside your organization use a modified MIA over a network. Your agent and your scripts talk to MIA over HTTP and keep their own license.
</details>

<details><summary><b>Why do contributors sign a CLA?</b></summary>

So that BubiApps can also offer MIA under a commercial license later, for example a hosted or team edition ([ADR-0017](../../../docs/architecture/adr/0017-agpl-plus-cla.md)). Every version released under AGPL-3.0 stays available under AGPL-3.0.
</details>

<details><summary><b>What is in the demo data?</b></summary>

Three fictional apps (Puzzle Pals, Habit Harbor, Snap Recipes) on iOS and Android, with twelve months of synthetic ads, store, subscription and analytics data, one sample repository and a few memory notes. Each demo question has a cause planted in the data and written down, so you can check your agent's answer. The wording of the answer changes from run to run. <!-- TARGET: depends on G-01…G-12 --> Demo data <!-- LINK docs/demo-data.md: page does not exist yet -->. <!-- TARGET: new page -->
</details>

<details><summary><b>Is this related to other projects called MIA?</b></summary>

No. Here MIA stands for Mobile Intelligence Agent, a data layer for mobile apps. More answers: FAQ <!-- LINK docs/faq.md: page does not exist yet -->. <!-- TARGET: new page -->
</details>

## Contributing

Read [CONTRIBUTING.md](../../../CONTRIBUTING.md), which holds the connector guide, and the [Code of Conduct](../../../CODE_OF_CONDUCT.md). Contributions need a signed CLA. Report security issues privately: [SECURITY.md](../../../SECURITY.md). Changes per release: [CHANGELOG.md](../../../CHANGELOG.md). Documentation map: [docs/README.md](../../../docs/README.md).

## License

[AGPL-3.0-only](../../../LICENSE).

<sub>MIA is an independent open-source project. It is not affiliated with, endorsed by or sponsored by any company named here. Product names are used only to describe compatibility. App Store and Apple Ads are trademarks of Apple Inc., registered in the U.S. and other countries and regions. Google Ads, AdMob, Google Analytics, Google Play and Firebase are trademarks of Google LLC. Meta is a trademark of Meta Platforms, Inc. Claude and Claude Code are trademarks of Anthropic, PBC. ChatGPT and Codex are trademarks of OpenAI. GitHub is a trademark of GitHub, Inc. TikTok, RevenueCat, Adapty, Superwall, AppLovin, AppsFlyer, Adjust, Tenjin, Cursor and all other names are trademarks of their respective owners.</sub>
