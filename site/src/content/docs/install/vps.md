---
title: Linux VPS
description: Run MIA on a Linux server.
sidebar:
  order: 1
---

Any Linux server with 2 vCPU, 2 GB RAM and 10 GB disk works; the image is built for amd64 and arm64.

1. Install Docker Engine and the Compose v2 plugin from Docker's official guide for your distribution (<https://docs.docker.com/engine/install/>), and make sure your user may run `docker` (or use `sudo`).
2. Run the installer or the manual steps from [Install with Docker](/install/).
3. From your laptop, open an SSH tunnel and use the panel at `http://127.0.0.1:8790`:

   ```bash
   ssh -L 8790:127.0.0.1:8790 <server>
   ```

MIA listens on `127.0.0.1:8790` only, so a firewall needs no rule for it. Agents on your laptop can use the same tunnel: the MCP address stays `http://127.0.0.1:8790/mcp`.

For agents that connect from the internet (claude.ai, ChatGPT), put HTTPS in front of it with Caddy, Cloudflare Tunnel or Tailscale Funnel: [remote access](/remote-access/).

Keep the server's clock synced (`mia doctor` warns when it is not) and plan where your backups go: [backup and upgrade](/backup-upgrade/).
