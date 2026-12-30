---
title: Install with Docker
description: Install MIA with Docker Compose in three steps.
sidebar:
  order: 0
  label: Docker (any machine)
---

MIA is one container (`mia`) with one data volume (`mia-data`). It runs wherever Docker with Compose v2 runs: a Linux VPS, a home server, macOS with Docker Desktop or OrbStack, Windows with WSL2.

**Hardware:** 2 vCPU, 2 GB RAM and 10 GB disk. With the BigQuery deep mode for Firebase events: 4 vCPU, 8 GB RAM and disk for your event volume.

## Build from source (today)

```bash
git clone https://github.com/BubiApps-LTD/mia.git && cd mia
docker build -t mia:local .
docker run -d --name mia --restart unless-stopped \
  -p 127.0.0.1:8790:8790 \
  -v mia-data:/data -v mia-keys:/keys \
  mia:local
docker logs mia
```

MIA creates its encryption key on the `mia-keys` volume at its first start; there is no key file to make and no `sudo`. `docker logs mia` prints the panel address and the lines for your agent.

## One command (after the first release)

The installer pulls the published image, so it works once the first release is out:

```bash
curl -fsSL https://getmia.download/install.sh | sh
```

The script is short and readable; [read it before you run it](https://github.com/BubiApps-LTD/mia/blob/main/deploy/install.sh). It checks Docker, the daemon and Compose v2, creates `~/mia` (or the folder in `MIA_DIR`), generates a 32-byte master key there (only if none exists), downloads the compose file, starts MIA, waits until it is healthy and prints the panel address. It sends nothing anywhere else. Running it again is the upgrade path: new compose file and image, same key and data.

## Manual steps

### 1. Get MIA and create the master key

```bash
git clone https://github.com/BubiApps-LTD/mia.git && cd mia/deploy
head -c 32 /dev/urandom > mia_master_key && chmod 0400 mia_master_key
sudo chown 10001:10001 mia_master_key   # the container reads it as uid 10001
```

The master key encrypts every saved credential. **Back it up somewhere other than this server:** without it the saved credentials cannot be opened. Backups never contain it.

### 2. Start it

```bash
docker compose up -d --wait
```

Before the first release image is published, add `--build` to build the image from the checkout.

The container runs as uid 10001 with a read-only root file system, no capabilities and no new privileges. The panel and the MCP server listen on `127.0.0.1:8790` only; nothing is exposed to the network.

### 3. Set up in the panel

Open `http://127.0.0.1:8790`. The setup wizard asks for an admin password, an encryption key backup and your first project, then offers **Try with demo data** (three synthetic projects, twelve months, no account needed) or **Connect a source**. Its agent step creates an MCP token and prints the command for your agent ([connecting agents](/connect-agents/)).

On a remote machine, reach the panel through an SSH tunnel first:

```bash
ssh -L 8790:127.0.0.1:8790 <server>
```

To let claude.ai or ChatGPT connect from the internet, add an HTTPS address: [remote access](/remote-access/).
