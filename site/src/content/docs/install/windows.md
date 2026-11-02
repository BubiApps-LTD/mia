---
title: Windows (WSL2)
description: Run MIA on Windows with WSL2 and Docker.
sidebar:
  order: 3
---

MIA runs in Linux containers, so on Windows it runs through WSL2.

1. Install WSL2 with a Linux distribution (`wsl --install` in an administrator PowerShell; see <https://learn.microsoft.com/windows/wsl/install>).
2. Install [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) with the WSL2 backend and enable integration with your distribution (Settings → Resources → WSL integration), or install Docker Engine inside the distribution.
3. Open your WSL2 distribution's shell and run the installer from [Install with Docker](/install/). Keep the MIA folder inside the Linux file system (for example `~/mia`), not under `/mnt/c`: the master key's owner and mode must hold.
4. Open `http://127.0.0.1:8790` in your Windows browser; WSL2 forwards the loopback port.

As on a laptop, pulls run only while the machine is on. For always-on collection, use a server.
