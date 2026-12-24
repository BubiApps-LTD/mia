# Quick start

> Last updated: 2026-12-23 — P25.11 (`mia setup-token` prints the Cursor, Gemini CLI and VS Code lines); 2026-12-23 — P25.05 · Source: [deployment](operations/deployment.md#install-paths), [remote access](operations/remote-access.md), [MCP server](mcp/server.md#authentication), [threat model](security/threat-model.md#trust-boundary)

MIA is one container on your machine or server. It listens on `127.0.0.1:8790` only and needs Docker. This page is the short path; every option, the hardware and the failure cases are in [deployment](operations/deployment.md#install-paths).

## Build from source (today)

No release image is published yet, so today you build it from a checkout:

```bash
git clone https://github.com/BubiApps-LTD/mia.git
cd mia/deploy
head -c 32 /dev/urandom > mia_master_key && chmod 0400 mia_master_key
sudo chown 10001:10001 mia_master_key   # the container reads it as uid 10001
docker compose up -d --build --wait
docker logs mia
```

`docker logs mia` prints the panel address and the lines for your agent. Back up `mia_master_key` somewhere other than this machine: without it, saved keys cannot be opened.

## After the first release

The image tag is pinned to a version, never `latest`.

### Throwaway demo (After the first release)

Try MIA on the demo data without touching an install. Ctrl-C removes the container and its data:

```bash
docker run --rm --name mia-demo -p 127.0.0.1:8790:8790 \
  -v /data -v /keys -e MIA_TRY=demo \
  ghcr.io/bubiapps-ltd/mia:0.0.0
```

Connect your agent as below, with `mia-demo` in place of `mia` in the helper command, then tell it: *"Set up MIA with the demo data."* A real install starts clean; demo data loaded into it would stay there.

### One line (After the first release)

Two named volumes: `mia-data` for the data, `mia-keys` for the key MIA creates on its first start.

```bash
docker run -d --name mia --restart unless-stopped \
  -p 127.0.0.1:8790:8790 \
  -v mia-data:/data -v mia-keys:/keys \
  ghcr.io/bubiapps-ltd/mia:0.0.0
```

### Hardened compose (After the first release)

`deploy/compose.yaml` runs MIA as a non-root user with a read-only root, no capabilities and the key as a file secret. In a folder holding that file and the key file `mia_master_key`:

```bash
docker compose up -d --wait
```

Then tell your agent: *"Set up MIA with my apps."*

## Connect your agent

The client line holds no token. Each time your client connects, it runs `docker exec mia agent-header`, which prints a short-lived token for that session only (it lives 12 hours).

Claude Code:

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

Cursor, Gemini CLI, VS Code: run `docker exec mia mia setup-token`. It prints a setup token (60 minutes, setup tools only) and, already filled in, the `.cursor/mcp.json` entry, the `.gemini/settings.json` entry and the `code --add-mcp` line. Paste the one for your client. When setup completes that token stops; MIA's token page then shows the same line with your agent's own token.

**Trust boundary.** An agent whose shell can run `docker` on the MIA host is an administrator of MIA; the helper relies on that. With ad writes on, or MIA on another machine, give the agent a scoped token instead ([threat model](security/threat-model.md#trust-boundary)).

## Ask without a terminal

For a growth lead who works in a browser:

1. Someone with the server sets up HTTPS for MIA once: [remote access](operations/remote-access.md).
2. They create a narrow token on MIA's token page: read only, limited to your projects.
3. You add MIA as a connector in claude.ai (with that token) or ChatGPT (you sign in on MIA's page).
4. Revenue per campaign needs attribution from an MMP (AppsFlyer, Adjust, Tenjin); on iOS, campaign data from SKAN is aggregated by Apple, not per user.

Next: [what to ask](questions.md) · [where your data goes](security-model.md#where-does-my-data-go) · [FAQ](faq.md).
