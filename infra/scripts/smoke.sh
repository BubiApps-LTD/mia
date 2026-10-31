#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# verify:smoke — phase-end run test (K2). The real flow (§19.1 of the blueprint): start the container in
# demo mode → panel health → call every read tool with an MCP client → create a proposal, approve it through
# the panel API, execute it against a fake connector and read it back → stop. It lives in infra/smoke/run.sh
# and is built in P0 (P0.06) and grown phase by phase.
set -uo pipefail
cd "$(dirname "$0")/../.."
if [ -x infra/smoke/run.sh ]; then
  exec infra/smoke/run.sh "$@"
fi
if [ -f deploy/compose.yaml ] || [ -f backend/pyproject.toml ]; then
  echo "verify:smoke FAIL — the app exists but infra/smoke/run.sh does not (task P0.06)"
  exit 1
fi
echo "verify:smoke NOT RUN — no runnable application yet (deploy/compose.yaml and backend/ arrive in P0)"
exit 0
