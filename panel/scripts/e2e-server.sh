#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# The local MIA server for the Playwright wizard E2E (P2.11): the real backend (uvicorn) on a fresh data folder
# and a freshly generated master key, serving the panel built into node_modules/.e2e/dist. Started by
# playwright.config.ts; verify:smoke drives the container instead (MIA_E2E_BASE_URL).
# Usage: scripts/e2e-server.sh <port>
set -euo pipefail
cd "$(dirname "$0")/.."
panel=$(pwd -P)
port=${1:?usage: e2e-server.sh <port>}
# A fixed per-port folder, wiped on every start: Playwright kills the server, so an exit trap would not run.
root="${TMPDIR:-/tmp}/mia-e2e-$port"
rm -rf "$root"
mkdir -p "$root/data" "$root/secrets"
chmod 0700 "$root/data" "$root/secrets"
export MIA_DATA_DIR="$root/data" MIA_MASTER_KEY_PATH="$root/secrets/mia_master_key"
export MIA_PANEL_DIR="$panel/node_modules/.e2e/dist"
cd ../backend
exec uv run --frozen uvicorn mia.app:create_app --factory --host 127.0.0.1 --port "$port" --no-server-header
