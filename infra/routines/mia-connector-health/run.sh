#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Maintainer live check (R-01, P12.02): `mia dev live-check` for every connector with the maintainer's
# credentials, writing the connector-health report (JSON + Markdown) into a small state folder.
#
# Environment (all optional):
#   MIA_REPO        MIA checkout to run from      (default: /home/mahir/Documents/mia)
#   MIA_HEALTH_ENV  credential file, KEY=value    (default: ~/.config/routines/mia-connector-health.env)
#   MIA_HEALTH_DIR  report folder                 (default: ~/.local/state/mia-connector-health)
#   MIA_HEALTH_KEEP reports kept                  (default: 26)
#   MIA_LIVE_CHECK  command that runs the check   (default: uv run --project backend --frozen mia dev live-check)
# Exit: 0 healthy · 1 a connector failed or a version in use is past its shutdown · 2 no report written.
set -uo pipefail

REPO="${MIA_REPO:-/home/mahir/Documents/mia}"
ENV_FILE="${MIA_HEALTH_ENV:-$HOME/.config/routines/mia-connector-health.env}"
OUT="${MIA_HEALTH_DIR:-$HOME/.local/state/mia-connector-health}"
KEEP="${MIA_HEALTH_KEEP:-26}"
read -r -a CHECK <<< "${MIA_LIVE_CHECK:-uv run --project backend --frozen mia dev live-check}"

[ -d "$REPO" ] || { echo "run.sh: MIA checkout not found: $REPO" >&2; exit 2; }
mkdir -p "$OUT"
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
else
  echo "run.sh: no credential file at $ENV_FILE: only connectors without a credential are checked" >&2
fi

day="$(date -u +%F)"
json="$OUT/$day.json"
md="$OUT/$day.md"
rm -f "$json" "$md"
cd "$REPO" || exit 2
"${CHECK[@]}" --deprecations docs/deprecations.yaml --json "$json" --markdown "$md"
status=$?
if [ ! -s "$json" ] || [ ! -s "$md" ]; then
  echo "run.sh: the live check wrote no report (exit $status)" >&2
  exit 2
fi
ln -sfn "$day.json" "$OUT/latest.json"
ln -sfn "$day.md" "$OUT/latest.md"

# Keep the newest $KEEP reports (small JSON/Markdown files only).
mapfile -t old < <(find "$OUT" -maxdepth 1 -type f -name '20??-??-??.json' -printf '%f\n' | sort -r | tail -n "+$((KEEP + 1))")
for f in "${old[@]}"; do rm -f "$OUT/$f" "$OUT/${f%.json}.md"; done

echo "report: $md"
[ "$status" -le 1 ] || exit 2
exit "$status"
