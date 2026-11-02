---
title: Remote access
description: Put HTTPS in front of MIA for claude.ai, ChatGPT and other remote agents.
---

MIA listens on `127.0.0.1:8790` only. Local clients (Claude Code, Cursor, Codex, Gemini CLI on the same machine or through an SSH tunnel) need nothing more. Remote agents (claude.ai and Claude Desktop custom connectors, ChatGPT developer mode, another machine) need one HTTPS address in front of that port. MIA itself never opens a public port.

## Rules for every path

- **HTTPS only.** The panel refuses a public URL that is not `https://`.
- **Set the public URL after the path works:** panel → Settings → Public URL = `https://<your name>` (origin only, no path). The MCP endpoint becomes `https://<your name>/mcp` and OAuth sign-in for claude.ai and ChatGPT turns on. Changing it later signs those clients out.
- **Authentication stays on.** The panel needs its login (turn on TOTP) and `/mcp` a token. Do not put an extra login page (such as Cloudflare Access) in front of `/mcp`, `/oauth/*` or `/.well-known/*`: agents cannot pass it, and MIA authenticates those routes itself.
- **Client addresses:** behind a proxy MIA sees the proxy as the client, so all visitors share one login rate limit until `MIA_TRUSTED_PROXIES` names the proxy. Leaving it empty is safe; the limit is only coarser.

## Caddy with automatic HTTPS

For a server with a public IP, a DNS name (A/AAAA record) pointing at it and ports 80 and 443 open.

1. Put `Caddyfile` next to `compose.yaml` (the installer downloads both).
2. In `.env` next to them: `MIA_DOMAIN=mia.example.com`.
3. `docker compose --profile public up -d`. Caddy gets a certificate, redirects HTTP to HTTPS, sends HSTS and proxies to MIA with streaming unbuffered.
4. Panel → Settings → Public URL = `https://mia.example.com`.
5. Optional, for per-visitor login limits: `docker network inspect mia_default --format '{{(index .IPAM.Config 0).Subnet}}'`, put the answer in `.env` as `MIA_TRUSTED_PROXIES=<subnet>` and run step 3 again.

The Caddy service runs with a read-only root, no new privileges and only the capability to bind ports 80 and 443; it never sees your master key or data.

## Cloudflare Tunnel

For a machine without a public IP or open ports (home server, NAT). Needs a domain on Cloudflare.

1. Cloudflare Zero Trust → Networks → Tunnels → create a tunnel and install its connector on the MIA host (`cloudflared service install <token>`).
2. Add a public hostname, for example `mia.example.com`, with the service `http://localhost:8790`.
3. Panel → Settings → Public URL = `https://mia.example.com`.
4. Optional: `docker network inspect mia_default --format '{{(index .IPAM.Config 0).Gateway}}'` gives the value for `MIA_TRUSTED_PROXIES`.

Keep Bot Fight Mode and challenge pages off for this hostname, or allow `/mcp`, `/oauth/*` and `/.well-known/*`: an agent cannot solve a challenge.

## Tailscale Funnel

For a machine already in a tailnet, without a domain of your own.

1. In the tailnet admin console, enable HTTPS certificates and give the host the `funnel` node attribute.
2. On the MIA host: `tailscale funnel --bg 8790`. The address is `https://<machine>.<tailnet>.ts.net`.
3. Panel → Settings → Public URL = `https://<machine>.<tailnet>.ts.net`.
4. Leave `MIA_TRUSTED_PROXIES` empty unless you have checked that `tailscaled` sends `X-Forwarded-For`.

`tailscale serve` (without Funnel) gives the same address inside your tailnet only: fine for your own machines, but claude.ai and ChatGPT connect from the internet.

Then connect the agent: [connecting agents](/connect-agents/).
