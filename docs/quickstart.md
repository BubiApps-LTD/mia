# Quick start

> Last updated: 2026-12-30 — P12.09 (allow the agent before setup ends; the setup code); 2026-12-25 — P25.39 (the key backup goes to the home folder); 2026-12-25 — P24.95 (the throwaway demo banner names mia-demo); 2026-12-25 — P25.37 (new: let your agent suggest ad changes); 2026-12-25 — P25.28 (the Cursor, Gemini CLI and VS Code lines are generated only); 2026-12-25 — P25.27 (the trust boundary names both fixes: a scoped token and a shell kept from the Docker socket); 2026-12-25 — P25.25 (today's path builds `mia:local` and runs it on the key volume, no key file or `sudo`; the demo works on today's build); 2026-12-23 — P25.11 (`mia setup-token` prints the Cursor, Gemini CLI and VS Code lines); 2026-12-23 — P25.05 · Source: [deployment](operations/deployment.md#install-paths), [remote access](operations/remote-access.md), [MCP server](mcp/server.md#authentication), [threat model](security/threat-model.md#trust-boundary)

MIA is one container on your machine or server. It listens on `127.0.0.1:8790` only and needs Docker. This page is the short path; every option, the hardware and the failure cases are in [deployment](operations/deployment.md#install-paths).

## Build from source (today)

No release image is published yet, so today you build it from a checkout. There is no key file to make and no `sudo`: MIA creates its encryption key on the `mia-keys` volume at its first start.

```bash
git clone https://github.com/BubiApps-LTD/mia.git && cd mia
docker build -t mia:local .
docker run -d --name mia --restart unless-stopped \
  -p 127.0.0.1:8790:8790 \
  -v mia-data:/data -v mia-keys:/keys \
  mia:local
docker logs mia
```

`docker logs mia` prints the panel address and the lines for your agent; if they are not there yet, MIA is still starting, so run it again. Port `8790` taken? Change both places in the `docker run` line: `-p 127.0.0.1:8797:8790 -e MIA_LOCAL_URL=http://127.0.0.1:8797`. The lines `docker logs mia` prints then name your port; use them instead of the ones below. A container with another name needs that name in every `docker exec` line.

Back up the key apart from the data; without it, saved keys cannot be opened:

```bash
(umask 077 && touch ~/mia_master_key.backup \
  && chmod 600 ~/mia_master_key.backup \
  && docker exec mia cat /keys/mia_master_key > ~/mia_master_key.backup)
```

### Throwaway demo (today)

Try MIA on the demo data without touching an install, beside it on port `8791`. Ctrl-C removes the container and its data:

```bash
docker run --rm --name mia-demo -p 127.0.0.1:8791:8790 \
  -e MIA_LOCAL_URL=http://127.0.0.1:8791 \
  -v /data -v /keys -e MIA_TRY=demo mia:local
```

Connect your agent with the lines this container prints: they name the container and the server `mia-demo` (`docker exec mia-demo agent-header`), so they never touch your install. Then tell it: *"Set up MIA with the demo data."* A real install starts clean; demo data loaded into it would stay there.

## After the first release

The image tag is pinned to a version, never `latest`. The throwaway demo then takes the same image in place of `mia:local`.

### One line (After the first release)

The line above with the published image; two named volumes: `mia-data` for the data, `mia-keys` for the key MIA creates on its first start.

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

Cursor, Gemini CLI, VS Code: run `docker exec mia mia setup-token`. It prints a setup token (60 minutes, setup tools only) and, already filled in, the `.cursor/mcp.json` entry, the `.gemini/settings.json` entry and the `code --add-mcp` line. Paste the one for your client. When setup completes that token stops; MIA's token page then shows the same line with your agent's own token. These three lines are generated only: no model has called MIA's tools through Cursor, Gemini CLI or VS Code yet ([real clients](mcp/server.md#real-clients-p316-k4)).

**Allow the agent before setup ends.** During setup the helper's token can only set MIA up. On the setup page, after the password and the key backup, click **Allow this agent**; otherwise the agent loses access when setup completes. Missed it? Open **Agents & access → Access tokens**, click **Allow the agent on this machine**, and reconnect. When the browser steps are done, go back to your agent and tell it to finish. If you open `/setup` yourself instead of through your agent's link, it asks for a setup code: `docker exec mia mia setup-token` prints it.

**Trust boundary.** An agent whose shell can run `docker` on the MIA host is an administrator of MIA; the helper relies on that. With ad writes on, or MIA on another machine, do both: give the agent a scoped token, and keep its shell from reaching the Docker socket of the MIA host ([threat model](security/threat-model.md#trust-boundary)).

### Let your agent suggest ad changes

The access your agent gets in setup cannot suggest ad changes. Before the first proposal you allow it on MIA's pages:

1. On **Agents & access** you confirm a token with *Suggest ad changes*. Your agent's link opens that form with the permission preselected: an agent refused for lacking it asks for `human_step_link` with `step=propose_access`, which opens `/agents?section=connect&permissions=propose`.
2. You put that token in your agent's client in place of the helper line. The `agent-header` helper never gets that permission.
3. On **Guardrails** you turn on *Allow ad account changes* and the action type.

Your agent then proposes, and you approve each change on its review page ([approval engine](writes/approval-engine.md)).

## Ask without a terminal

For a growth lead who works in a browser:

1. Someone with the server sets up HTTPS for MIA once: [remote access](operations/remote-access.md).
2. They create a narrow token on MIA's token page: read only, limited to your projects.
3. You add MIA as a connector in claude.ai (with that token) or ChatGPT (you sign in on MIA's page).
4. Revenue per campaign needs attribution from an MMP (AppsFlyer, Adjust, Tenjin); on iOS, campaign data from SKAN is aggregated by Apple, not per user.

Next: [what to ask](questions.md) · [where your data goes](security-model.md#where-does-my-data-go) · [FAQ](faq.md).
