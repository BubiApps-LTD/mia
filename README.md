<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/mia-logo-dark.svg">
    <img src="docs/assets/brand/mia-logo.svg" alt="MIA" width="205" height="120">
  </picture>
  <br>
  <a href="https://getmia.download">getmia.download</a> · <a href="https://bubiapps.com">bubiapps.com</a>
</p>

# MIA (Mobile Intelligence Agent)

**Talk to your app data.** MIA is an open-source, self-hosted MCP server for mobile apps. It keeps your ads, subscriptions, store, analytics and code data in one place on your own machine, with a memory for each project, and serves it to the AI agent you already use.

> [!NOTE]
> **Why?** We are BubiApps, a mobile app publisher with more than 50 million downloads so far. We needed an in-house tool to analyze the data behind our apps, so we built one. MIA grew out of that real company need, and we wanted to share it with you.

<a href="docs/use-cases/why-revenue-dropped.md#the-short-session-rec-1">
  <picture>
    <source media="(max-width: 600px) and (prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-phone-dark-static.svg">
    <source media="(max-width: 600px) and (prefers-reduced-motion: reduce)" srcset="docs/assets/readme/hero-phone-light-static.svg">
    <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-phone-dark.svg">
    <source media="(max-width: 600px)" srcset="docs/assets/readme/hero-phone-light.svg">
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-dark-static.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/readme/hero-light-static.svg">
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-dark.svg">
    <img src="docs/assets/readme/hero-light.svg" width="838" alt="MIA's app data sources and the app's GitHub repository feed MIA on your server; one MCP channel leads to your agent. Asked why Saffron Ladder earns less than the other demo apps, comparing July with September 2026, Claude Code read RevenueCat and store rows and the app's repository through MIA: Saffron revenue 3,290 to 2,446 EUR, Google Play revenue 1,127 to 466 EUR, Android trial starts 141 to 44, iOS kept about 60 trial starts a week, Google Play release 4.12.0 on Aug 21. The cause is PR #212: it looks for the product ID saffron_premium_annual, and on Play that ID is saffron_premium_annual:annual-p1y, so no plan gets selected. The link to #212 is inferred from timing and the code; revenue counts only events with an exchange rate.">
  </picture>
</a>

<sub>A recorded Claude Code session on fictional demo apps with a planted cause, so you can check the answer: [the short session](docs/use-cases/why-revenue-dropped.md#the-short-session-rec-1) this picture comes from, and [the longer investigation](docs/use-cases/why-revenue-dropped.md#the-longer-investigation-rec-2) of the same question. Both ran on demo data pinned to end on 2026-09-30; a fresh demo ends the day before you load it, so its months and counts differ: to see these numbers, have your agent load the demo with `end` set to 2026-09-30 (`mia demo --end 2026-09-30`).</sub>

**Status: pre-release.** No release image yet; you build MIA from source. 12 of 16 sources can be connected today: 7 checked on a real account, 5 only against the vendors' API documentation. Meta Ads, TikTok Ads, Adapty and Firebase raw events (BigQuery) are built but cannot be connected yet: this version has no scheduled sync for them. No change has been sent to a real ad account yet.

## Who is it for?

Mobile developers and small studios who already work with an AI agent over MCP and still open several consoles to answer one question. In a studio, the growth lead can ask from claude.ai or ChatGPT in a browser once a developer puts MIA on HTTPS and gives them a read-only token ([ask without a terminal](docs/quickstart.md#ask-without-a-terminal)).

**Not for you if** you want dashboards or a daily KPI email without an agent (MIA computes no metric), you will not run any machine, you want an agent to run campaigns on its own, you already have a warehouse with a semantic layer, you need team roles or SSO, or your company cannot use AGPL software.

## What can I ask?

Your agent pulls the rows from MIA, joins them, does the math and cites each number's source. **MIA does not compute metrics**: values a source computed itself, such as an MMP's LTV, are kept and labelled as the vendor's.

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/recordings/REC-6-phone-dark-static.svg">
  <source media="(max-width: 600px)" srcset="docs/assets/recordings/REC-6-phone-light-static.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/recordings/REC-6-dark-static.svg">
  <img src="docs/assets/recordings/REC-6-light-static.svg" width="838" alt="The weekly question: how much is left this week after ad spend and refunds, per demo app, computed by the agent from MIA's rows.">
</picture>

<sub>The final frame of a recorded session on the same pinned demo data. [Watch the session](docs/assets/recordings/REC-6-light.svg).</sub>

- *How much is left this week after ad spend and refunds?*
- *Why is one of my apps earning less than the others?*
- *What did we decide last time?*
- *Which campaign should I pause?*
- *What changed last week, and what did MIA know at the time?*

Each has a recorded answer on the demo data: [what to ask](docs/questions.md). Revenue per campaign needs attribution from an MMP or your subscription SDK; without it your agent answers by country and platform.

## Install

You need Docker and 2 vCPU, 2 GB RAM and 10 GB disk; the hardened compose path also needs Compose v2. Tested on Linux; macOS with Docker Desktop or OrbStack and Windows with WSL2 are not tested yet. On our 24-core Linux test host the build and first start took under 2 minutes, with part of Docker's layer cache warm; a cold build and the 2 vCPU minimum are not measured. MIA listens on `127.0.0.1:8790` only.

Each source needs its own credential from its console: an API key, a service account or your own Google OAuth client. Some take a wait or a paid plan: App Store Connect's analytics reports arrive 24 to 48 hours after the first connection, Google Ads access above its Explorer level needs Google's review, and AppsFlyer's free plan has no attribution data (raw data comes only with some paid packages). What each source needs: [source catalog](docs/connectors/README.md).

### 1. Start MIA

**Build from source (today).** There is no key file to make and no `sudo`: MIA creates its encryption key on the `mia-keys` volume at its first start.

```bash
git clone https://github.com/BubiApps-LTD/mia.git && cd mia
docker build -t mia:local .
docker run -d --name mia --restart unless-stopped \
  -p 127.0.0.1:8790:8790 \
  -v mia-data:/data -v mia-keys:/keys \
  mia:local
docker logs mia
```

`docker logs mia` prints the panel address and the lines for your agent. Empty? Run it again. Port 8790 taken? Change both places in the `docker run` line: `-p 127.0.0.1:8797:8790 -e MIA_LOCAL_URL=http://127.0.0.1:8797`.

Back up the key apart from the data (step 3's admin page also offers it as a download); without it, saved keys cannot be opened ([secrets](docs/security/secrets.md)):

```bash
(umask 077 && touch ~/mia_master_key.backup \
  && chmod 600 ~/mia_master_key.backup \
  && docker exec mia cat /keys/mia_master_key > ~/mia_master_key.backup)
```

This line has no read-only root and no dropped capabilities; the hardened compose path below has them.

<details>
<summary>After the first release: the published image, hardened compose and install.sh</summary>

```bash
docker run -d --name mia --restart unless-stopped \
  -p 127.0.0.1:8790:8790 \
  -v mia-data:/data -v mia-keys:/keys \
  ghcr.io/bubiapps-ltd/mia:0.0.0
```

`deploy/compose.yaml` runs MIA as a non-root user with a read-only root, no capabilities and the key as a file secret. In a folder holding that file (from a checkout this works today with `--build`):

```bash
head -c 32 /dev/urandom > mia_master_key && chmod 0400 mia_master_key
sudo chown 10001:10001 mia_master_key   # read as uid 10001
docker compose up -d --wait
```

[`deploy/install.sh`](deploy/install.sh) does this path in one command and gives the key file to uid 10001 without `sudo`; read it before you run it. Other ports, upgrades and failure cases: [deployment](docs/operations/deployment.md).

</details>

### 2. Connect your agent

The client line holds no token. On each connection your client runs `docker exec mia agent-header`, which prints a short-lived token. For Claude Code:

```bash
claude mcp add-json mia '{"type": "http", "url": "http://127.0.0.1:8790/mcp",
  "headersHelper": "docker exec mia agent-header"}'
```

Codex, in `~/.codex/config.toml`:

```toml
[mcp_servers.mia]
url = "http://127.0.0.1:8790/mcp"
http_headers_helper = "docker exec mia agent-header"
```

Cursor, Gemini CLI and VS Code: `docker exec mia mia setup-token` prints a setup token and the filled-in line for each of them ([quick start](docs/quickstart.md#connect-your-agent)). For claude.ai or ChatGPT in a browser, MIA needs a public HTTPS address: [ask without a terminal](docs/quickstart.md#ask-without-a-terminal).

Tested: Claude Code 2.1.354 ran every recorded session here through the helper; a model in Codex CLI 0.165.0 called MIA's tools with a pasted token, and its helper line is checked against 0.179.0. Cursor, Gemini CLI and VS Code get generated lines only: no model has called MIA's tools through them yet. Whether Claude Code loaded tool definitions on demand was not measured.

**Trust boundary.** An agent with Docker access is an administrator: a shell that can run `docker` on the MIA host can mint tokens, reset the password and read the data folder, and the helper relies on that. With ad writes on, or MIA on another machine, do both: give the agent a scoped token, and keep its shell from reaching the Docker socket of the MIA host ([threat model](docs/security/threat-model.md#trust-boundary)).

**Context cost.** `tools/list` holds only the tools a token can call. For an analyst token (read, sync, memory) a client hands the model 50 tools: 54,451 bytes, about 18,151 tokens. The full result for a token with every scope, output schemas included, is 509,912 bytes, about 169,971 tokens (measured 2026-12-25). A client that puts every tool definition into the model's context pays the first figure on each turn. Which clients do so, Codex, Cursor, Gemini CLI or VS Code among them, is not tested yet: [context cost](docs/mcp/server.md#context-cost).

### 3. Ask

Tell your agent *"Set up MIA with my apps."* It creates the project and apps, connects and tests each source, links your repositories and starts syncing. You do the rest on MIA's own pages:

- set the admin password (and save the key backup when MIA made the key);
- click **Allow this agent**, or its access ends with setup ([missed it?](docs/quickstart.md#connect-your-agent));
- type each source key, and approve ad changes.

**Try the demo first (works on today's build).** A throwaway container beside your install, on port 8791; Ctrl-C removes it and its data:

```bash
docker run --rm --name mia-demo -p 127.0.0.1:8791:8790 \
  -e MIA_LOCAL_URL=http://127.0.0.1:8791 \
  -v /data -v /keys -e MIA_TRY=demo mia:local
```

Connect your agent with the lines this container prints (they name `mia-demo`, so they never touch your install), then tell it *"Set up MIA with the demo data."* Demo data loaded into a real install stays there.

## Can my agent change my ads?

Only after you approve that one change, as long as your agent's shell cannot run `docker` on the MIA host. Before the first proposal you allow it on MIA's pages: on **Agents & access** you confirm a token with *Suggest ad changes*, which your agent's link opens, and put it in your agent's client (the `agent-header` helper never gets that permission); on **Guardrails** you turn on *Allow ad account changes* and the action type. Your agent can propose a pause, a budget, a bid, keywords or countries on Google Ads or Apple Ads, the ad platforms you can connect today. MIA checks it against your guardrails and shows it on its own review page. MIA asks for your password again, and your authenticator code when two-factor sign-in is on, before a budget increase, adding countries or starting a paused campaign, and before any change you approve from a link your agent sends. After you approve, MIA re-reads the campaign, sends the change only if nothing moved in between, and reads the result back. No MCP tool can approve, and writes stay off until you turn them on. With the token-less helper of step 2 your agent's shell is an administrator of MIA: it can reset the password, and re-authentication does not stop it. Before you turn writes on, give the agent a scoped token and a shell that cannot reach the Docker socket ([trust boundary](docs/security/threat-model.md#trust-boundary)).

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/recordings/REC-4-phone-dark-static.svg">
  <source media="(max-width: 600px)" srcset="docs/assets/recordings/REC-4-phone-light-static.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/recordings/REC-4-dark-static.svg">
  <img src="docs/assets/recordings/REC-4-light-static.svg" width="838" alt="Claude Code finds the Mossy Riddle campaign to pause, proposes it, and the session ends on MIA's review card, where the owner approves with the password again.">
</picture>

<sub>The final frame of a recorded session on MIA's demo sandbox: MIA applied the approved pause on its in-process demo platform, and nothing was sent to TikTok. TikTok Ads cannot be connected in this version. [Watch the session](docs/assets/recordings/REC-4-light.svg).</sub>

How it is enforced: [approval engine](docs/writes/approval-engine.md) · [guardrails](docs/writes/guardrails.md).

## Does it remember what we found?

Yes. Each project has a Markdown memory your agent writes and reads: what the app is for, data quirks, conventions and dated decisions. The next conversation starts with a short brief. Notes hold findings, not figures; every edit is a revision you can compare and revert. [Project memory](docs/memory.md).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/memory-dark.svg">
    <img src="docs/assets/readme/memory.svg" width="400" alt="Project memory: a decision saved as a note in one conversation, approved on MIA's Memory page, read back by the agent in the next conversation.">
  </picture>
</p>

## What does it connect to?

- **Ads:** Google Ads, Meta Ads (not yet: no scheduled sync in this version), Apple Ads, TikTok Ads (not yet: no scheduled sync in this version)
- **Revenue:** RevenueCat, Adapty (not yet: no scheduled sync in this version), Superwall
- **Stores:** App Store Connect, Google Play
- **Analytics:** GA4 (Firebase Analytics), Firebase raw events (BigQuery) (not yet: no scheduled sync in this version)
- **Ad revenue:** AdMob, AppLovin MAX
- **Attribution (MMPs):** AppsFlyer, Adjust, Tenjin

Checked on a real account: RevenueCat, App Store Connect, Google Play, GA4 (Firebase Analytics), Google Ads, Apple Ads, AppLovin MAX.

Docs-verified (not yet run on a real account; [report a difference](.github/ISSUE_TEMPLATE/connector-report.yml)): AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, Firebase raw events (BigQuery). Of these, Meta Ads, TikTok Ads, Adapty and Firebase raw events (BigQuery) are not connectable yet.

Plus ECB exchange rates and your GitHub repositories, read-only.

## How does it work?

- **MIA collects.** Each source is pulled on its schedule; every pull is kept as a write-once file, and a versioned DuckDB + Parquet store keeps the history, so "as it was last Tuesday" is one query. Apps, subscriptions and campaigns are linked only by IDs the sources report.
- **Your agent analyzes.** One MCP server gives it read-only SQL in a sandbox, a table catalog, your repositories and the project memory. Every result names its tables and their last pull.
- **You decide.** Nothing changes in an ad account until you approve it.

Details: [architecture](docs/architecture/overview.md) · [storage](docs/data/storage.md) · [MCP tools](docs/mcp/tools.md).

## Where does my data go?

- **Two volumes on your machine:** `mia-data` for everything MIA collects, `mia-keys` for the key that encrypts your saved keys (with compose, the key file `mia_master_key`).
- **No telemetry.** Each connector reaches only its own source's API domains. One update check to `api.github.com` is opt-in and off by default.
- **Repositories:** MIA only reads the repository, never pushes, with a fine-grained GitHub token that can read contents.
- **Keys** are typed on MIA's own page, encrypted at rest and never shown again.
- **Memory history:** the retention rule keeps every revision of the last 365 days and the newest 50 of each note; no job applies it yet, so today every revision stays.
- **Your agent's model provider sees what your agent reads**, as with any tool you connect.

The full list: [security model](docs/security-model.md#where-does-my-data-go).

## Alternatives

*As of December 2026. Sources and corrections: [MIA and its alternatives](docs/alternatives.md).*

| | Runs on your server | Store, revenue and ads in one SQL query | Keeps its own history ("as of") | Reads your repo | Per-project agent memory |
|---|---|---|---|---|---|
| **MIA** | ✓ | ✓ | ✓ | ✓ | ✓ |
| [Vendor MCP servers](docs/alternatives.md#vendor-mcp-servers) (Google Ads, Meta, RevenueCat) | partial | — one source each | — | — | — |
| [Hosted marketing-data MCPs](docs/alternatives.md#hosted-marketing-data-platforms) (Supermetrics, Windsor.ai, Coupler.io) | — | partial | not stated | — | — |
| [Hosted app-data MCPs](docs/alternatives.md#hosted-app-data-mcps) (Seametric, HeyMetra, Ertori) | — | partial, no SQL | partial | — | — |
| [PostHog Cloud warehouse + MCP](docs/alternatives.md#posthog-data-warehouse) | — | ✓ | partial | — | — |

We found no other tool that combines these five:

- Runs on your server
- Store, revenue and ads in one SQL query
- Keeps its own history ("as of")
- Reads your repo
- Per-project agent memory

If you ask one question about one source, use that vendor's own MCP server. To build it yourself (Airbyte or dlt, DuckDB and a SQL MCP server): [what you would still need](docs/alternatives.md#build-it-yourself).

Where MIA is weaker: setup is a container, not a URL; data syncs on each source's schedule, not live; per-vendor actions are shallow.

## FAQ

Licence, the demo data, why sources disagree and more: [FAQ](docs/faq.md).

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md). Contributors sign a CLA so that BubiApps can also offer MIA under a commercial licence later; every version released under the AGPL stays available under it ([why](docs/faq.md#why-do-contributors-sign-a-cla)). Report security issues privately: [SECURITY.md](SECURITY.md). Changes per release: [CHANGELOG.md](CHANGELOG.md). Documentation map: [docs/README.md](docs/README.md).

## License

[AGPL-3.0-only](LICENSE).

## Trademarks

MIA is an independent open-source project. It is not affiliated with, endorsed by, or sponsored by any company named in this repository. Product names are used only to describe compatibility. App Store and Apple Ads are trademarks of Apple Inc., registered in the U.S. and other countries and regions. Google Ads, AdMob, Google Analytics, Google Play, Firebase, BigQuery and Gemini are trademarks of Google LLC. Meta is a trademark of Meta Platforms, Inc. Claude and Claude Code are trademarks of Anthropic, PBC. ChatGPT, Codex and OpenAI are trademarks of OpenAI. GitHub is a trademark of GitHub, Inc. RevenueCat, Adapty, Superwall, AppLovin, AppsFlyer, Adjust, Tenjin, TikTok and Cursor are trademarks of their respective owners. All other names are the property of their respective owners.
