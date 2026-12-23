<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/mia-logo-dark.svg">
    <img src="docs/assets/brand/mia-logo.svg" alt="MIA" width="205" height="120">
  </picture>
</p>

# MIA (Mobile Intelligence Agent)

**All your app growth data. One MCP. Your server.**

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/readme-install-static.svg">
  <img src="docs/assets/readme-install.svg" alt="MIA install in three steps: master key, docker compose up, connect your agent">
</picture>

MIA is a self-hosted, open-source data layer for mobile app developers. It pulls data from these sources into a local, versioned DuckDB + Parquet store on your own server:

- **Ads:** Google Ads, Meta, Apple Ads, TikTok
- **Revenue:** RevenueCat, Adapty, Superwall
- **Stores:** App Store Connect, Google Play
- **Analytics:** Firebase / GA4
- **Ad revenue:** AdMob, AppLovin MAX
- **Attribution (MMPs):** AppsFlyer, Adjust, Tenjin

Docs-verified (checked against the official API documentation, not yet on a real account; [report a difference](.github/ISSUE_TEMPLATE/connector-report.yml)): AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, Firebase raw events (BigQuery). The others are checked on a real account in the internal pilot.

Each project is linked to its GitHub repositories. Any AI agent (Claude, ChatGPT, Cursor, Codex…) reaches all of this through a single MCP server.

- **MIA does not compute metrics.** Your agent does the analysis. MIA delivers complete, historical, provenance-tagged data.
- **Human-approved writes.** Your agent can propose ad changes (pause, budget, bid, keywords, countries). MIA applies them only after you approve each one in the panel, within guardrails, and verifies the result.
- **Project isolation.** Ask about "my Twitter video downloader app" and the agent only sees that project's data.
- **Your data stays with you.** No telemetry; every outbound call goes only to the source's own API domains.

> Status: pre-release. The repository becomes public after the launch preparation (P12) is accepted. Until the first release image is published, step 2 builds the image from this checkout.

## Install

You need Docker with Compose v2 (Linux, macOS with Docker Desktop or OrbStack, Windows with WSL2) and 2 vCPU, 2 GB RAM and 10 GB disk. The demo data needs no account and no credential.

**Shortcut:** [`deploy/install.sh`](deploy/install.sh) does steps 1 and 2 in one go once the release image is published: it checks Docker, creates `~/mia` with the master key file `mia_master_key`, fetches the compose file, starts the pinned image and prints MIA's first-start banner with the panel URL. It is short; read it before you run it (`curl -fsSL https://raw.githubusercontent.com/BubiApps-LTD/mia/main/deploy/install.sh | sh`). The manual steps:

### 1. Get MIA

```bash
git clone https://github.com/BubiApps-LTD/mia.git && cd mia/deploy
head -c 32 /dev/urandom > mia_master_key && chmod 0400 mia_master_key
sudo chown 10001:10001 mia_master_key   # the container reads it as uid 10001
```

The master key encrypts every saved credential; `deploy/compose.yaml` mounts this file as the Docker secret `mia_master_key`. Back up `mia_master_key` somewhere other than this server: without it the saved credentials cannot be opened ([secrets](docs/security/secrets.md)).

### 2. Start it

```bash
docker compose up -d --build --wait
```

One container (`mia`), one data volume (`mia-data`) and the key file as a Docker secret. The one-line `docker run` of the [deployment guide](docs/operations/deployment.md) needs no key file: MIA creates the key in the volume `mia-keys` on its first start; back that key up apart from the data with `(umask 077 && touch mia_master_key.backup && chmod 600 mia_master_key.backup && docker exec mia cat /keys/mia_master_key > mia_master_key.backup)` (the umask and the `chmod` keep the copy readable by you only, also when you refresh an older copy) ([secrets](docs/security/secrets.md)). The panel and the MCP server listen on `127.0.0.1:8790` only.

### 3. Set up in the panel and connect your agent

Open <http://127.0.0.1:8790> (on a remote server: `ssh -L 8790:127.0.0.1:8790 <server>` first). The setup wizard asks for an admin password, an encryption key backup and your first project, then offers **Try with demo data** (3 synthetic projects, 12 months) or **Connect a source**. Its "Connect your agent" step creates an MCP token and shows the command for your client; for Claude Code:

```bash
claude mcp add --transport http mia http://127.0.0.1:8790/mcp --header "Authorization: Bearer mia_…"
```

Or connect your agent first: run `docker exec mia mia setup-token`, put the printed setup token in place of `mia_…` in the line above, and ask the agent to set MIA up. It reads `mia://guide/setup` and sends you to MIA's own pages for the password, the keys and your agent token; no secret goes through the chat.

Then ask your agent about your apps. Cursor, Codex and Gemini CLI snippets are on the same page; claude.ai and ChatGPT need a public HTTPS address ([remote access](docs/operations/remote-access.md)).

More: [deployment](docs/operations/deployment.md) · [backup and restore](docs/operations/backup-restore.md) · [upgrade and `mia doctor`](docs/operations/upgrade-diagnostics.md) · [MCP tools](docs/mcp/tools.md) · [source catalog](docs/connectors/README.md).

## Contributing

- Read [CONTRIBUTING.md](CONTRIBUTING.md) (the connector guide is there) and the [Code of Conduct](CODE_OF_CONDUCT.md). Contributions require signing a CLA.
- Security issues: never in a public issue, see [SECURITY.md](SECURITY.md).
- Changes per release: [CHANGELOG.md](CHANGELOG.md).
- Agents and maintainers start with [AGENTS.md](AGENTS.md); the documentation map is [docs/README.md](docs/README.md). Plan and status: [TODO.md](TODO.md); log: [RUNLOG.md](RUNLOG.md). Every gate runs through `infra/scripts/gate <command>` ([commands](docs/development/commands.md)).

## License

[AGPL-3.0-only](LICENSE).

## Trademarks

MIA is an independent open-source project. It is not affiliated with, endorsed by, or sponsored by any company named in this repository. Product names are used only to describe compatibility. App Store and Apple Ads are trademarks of Apple Inc., registered in the U.S. and other countries and regions. Google Ads, AdMob, Google Analytics, Google Play, Firebase, BigQuery and Gemini are trademarks of Google LLC. Meta is a trademark of Meta Platforms, Inc. Claude and Claude Code are trademarks of Anthropic, PBC. ChatGPT, Codex and OpenAI are trademarks of OpenAI. GitHub is a trademark of GitHub, Inc. RevenueCat, Adapty, Superwall, AppLovin, AppsFlyer, Adjust, Tenjin, TikTok and Cursor are trademarks of their respective owners. All other names are the property of their respective owners.
