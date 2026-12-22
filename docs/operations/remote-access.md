# Remote access

> Last updated: 2026-10-31 — P10.04 · Source: blueprint §7.5, §15.2 S-09 ([frozen copy](../blueprint/mia-blueprint-v1.md))

MIA listens on `127.0.0.1:8790` only. Local clients (Claude Code, Cursor, Codex, Gemini CLI) need nothing more. Remote agents (claude.ai and Claude Desktop custom connectors, ChatGPT developer mode, another machine) need one HTTPS address in front of that port. Pick one of the three paths below; MIA itself never opens a public port.

## Rules for every path (S-03, S-06, S-09)

- **HTTPS only.** The panel's Settings page refuses a public URL that is not `https://` (`PUT /api/settings/public-url` answers 422; `normalize_public_url` in `backend/mia/state/settings.py`). Without a public URL the OAuth routes answer 404 and remote hosts get 421 from the MCP host check.
- **Set the public URL after the path works:** Settings → Public URL = `https://<your name>` (origin only, no path). The MCP host allowlist, the OAuth issuer and the protected resource `<public URL>/mcp` follow at once ([MCP server](../mcp/server.md#authentication)). Changing it later invalidates OAuth access tokens bound to the old address.
- **Authentication stays on:** the panel needs its login (TOTP recommended) and `/mcp` a bearer token or an OAuth token. Do not put an extra login page (for example Cloudflare Access) in front of `/mcp`, `/oauth/*` or `/.well-known/*`: agents cannot pass it, and MIA authenticates those routes itself.
- **Client addresses:** behind any proxy MIA sees the proxy as the client, so all visitors share one login rate-limit bucket until `MIA_TRUSTED_PROXIES` names the proxy ([panel authentication](../panel/panel.md#authentication)). Leaving it empty is safe; it only makes the limit coarser.
- Then connect the agent: [real clients](../mcp/server.md#real-clients-p316-k4).

## Path 1: Caddy with automatic HTTPS (compose profile `public`)

For a server with a public IP. Needs a DNS name (A/AAAA record) pointing at the server and ports 80 and 443 open.

1. Put `deploy/Caddyfile` next to `compose.yaml`.
2. In `.env` next to them: `MIA_DOMAIN=mia.example.com`.
3. `docker compose --profile public up -d`. Caddy gets a certificate (Let's Encrypt or ZeroSSL), redirects port 80 to HTTPS, sends HSTS and proxies everything to `mia:8790` with streaming (server-sent events) unbuffered.
4. Panel → Settings → Public URL = `https://mia.example.com`.
5. Optional, for per-visitor login limits: `docker network inspect mia_default --format '{{(index .IPAM.Config 0).Subnet}}'` and put the answer in `.env` as `MIA_TRUSTED_PROXIES=<subnet>`, then `docker compose --profile public up -d` again.

Without the profile, `docker compose up -d` still starts the `mia` service alone (U-06). The `caddy` service runs with a read-only root, `no-new-privileges`, all capabilities dropped except binding ports 80/443, and never mounts the master key or `mia-data`; `container:check` fails when the compose file or the Caddyfile drifts from this (no `auto_https off`, no `http://` site, no upstream other than `mia:8790`). `MIA_CADDY_IMAGE` overrides the Caddy image.

## Path 2: Cloudflare Tunnel

For a machine without a public IP or open ports (home server, NAT). Needs a domain on Cloudflare.

1. Cloudflare Zero Trust → Networks → Tunnels → create a tunnel and install its connector on the MIA host (`cloudflared service install <token>`).
2. Add a public hostname, e.g. `mia.example.com`, with service `http://localhost:8790`. Cloudflare terminates HTTPS; the hop from `cloudflared` to MIA stays on the loopback.
3. Panel → Settings → Public URL = `https://mia.example.com`.
4. Optional: requests reach the container from the Docker network gateway; `docker network inspect mia_default --format '{{(index .IPAM.Config 0).Gateway}}'` gives the value for `MIA_TRUSTED_PROXIES` (Cloudflare sends `X-Forwarded-For`).

Keep Bot Fight Mode and challenge pages off for this hostname, or allow `/mcp`, `/oauth/*` and `/.well-known/*`: an agent cannot solve a challenge.

## Path 3: Tailscale Funnel

For a machine already in a tailnet, without a domain of your own.

1. In the tailnet admin console enable HTTPS certificates and give the host the `funnel` node attribute in the policy file.
2. On the MIA host: `tailscale funnel --bg 8790`. The address is `https://<machine>.<tailnet>.ts.net` (Funnel serves only ports 443, 8443 and 10000).
3. Panel → Settings → Public URL = `https://<machine>.<tailnet>.ts.net`.
4. Leave `MIA_TRUSTED_PROXIES` empty unless you have checked that your `tailscaled` sends `X-Forwarded-For`.

`tailscale serve` (without Funnel) gives the same HTTPS address inside the tailnet only; it works for your own machines but not for claude.ai or ChatGPT, which connect from the internet.

## Verification

- `container:check` (K1 when `deploy/` changes) and its regression cases in `infra/scripts/test_gates.py`.
- The HTTP refusal: `backend/tests/unit/test_settings_api.py::test_public_url_is_https_only_and_feeds_the_mcp_allowlist`.
- The OAuth flow over the public URL: `scn_oauth_remote_client` (P10.03). A real claude.ai and ChatGPT connection through one of these paths is a K4 check (P10 acceptance).
