---
title: macOS
description: Run MIA on a Mac with Docker Desktop or OrbStack.
sidebar:
  order: 2
---

1. Install [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/) or [OrbStack](https://orbstack.dev/). Both bring Compose v2. On Apple silicon the arm64 image runs natively.
2. Give the Docker VM at least 2 GB of memory (Docker Desktop: Settings → Resources).
3. Run the "Build from source" commands from [Install with Docker](/install/) in Terminal. After the first release, the one-command installer on the same page works too.

   With the manual steps, `chown 10001:10001` of the key file needs `sudo`; the installer does it inside a throwaway container instead.
4. Open `http://127.0.0.1:8790` and finish the setup wizard.

MIA keeps pulling only while the Mac and Docker are running. A laptop that sleeps a lot misses scheduled pulls; MIA catches up when it wakes (gap scans), but a source with a short retention window (for example AppLovin MAX user-level data, 45 days) can lose days. For always-on collection, use a server.
