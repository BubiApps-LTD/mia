#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# The local MIA server for the Playwright wizard E2E (P2.11): the real backend (uvicorn) on a fresh data folder
# and a freshly generated master key, serving the panel built into node_modules/.e2e/dist. Started by
# playwright.config.ts; verify:smoke drives the container instead (MIA_E2E_BASE_URL). The capture harness
# (P13.15) starts its own instance on another port with its own panel build.
# Usage: scripts/e2e-server.sh <port> [panel build folder, default node_modules/.e2e/dist] [offline]
# "offline" (every capture harness instance, P20 review r1 and r2) starts the app without the scheduler: no
# built-in ECB connection, no pull of a saved connection and no update check, so the backend makes no
# outbound call either (U-05).
set -euo pipefail
cd "$(dirname "$0")/.."
panel=$(pwd -P)
port=${1:?usage: e2e-server.sh <port> [panel build folder]}
build=${2:-node_modules/.e2e/dist}
mode=${3:-}
# A fixed per-port folder, wiped on every start: Playwright kills the server, so an exit trap would not run.
root="${TMPDIR:-/tmp}/mia-e2e-$port"
rm -rf "$root"
mkdir -p "$root/data" "$root/secrets"
chmod 0700 "$root/data" "$root/secrets"
export MIA_DATA_DIR="$root/data" MIA_MASTER_KEY_PATH="$root/secrets/mia_master_key"
export MIA_PANEL_DIR="$panel/$build"
cd ../backend
if [ "$mode" = offline ]; then
  exec uv run --frozen python -c '
import sys
import uvicorn
from mia.app import create_app
uvicorn.run(create_app(scheduler=False), host="127.0.0.1", port=int(sys.argv[1]), server_header=False)
' "$port"
fi
exec uv run --frozen uvicorn mia.app:create_app --factory --host 127.0.0.1 --port "$port" --no-server-header
