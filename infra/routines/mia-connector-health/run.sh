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
# The credential file is data, never run: KEY=value lines (optional `export `, matching quotes stripped).
# A quoted value ends at the first matching quote followed only by whitespace or a `# comment`; it
# continues on the next lines while that quote is missing. An unquoted value continues while it is an open
# PEM block, or until a blank or comment line: the Apple Ads .p8 key is pasted under
# MIA_APPLE_ADS_PRIVATE_KEY=. Nothing of a value is ever printed.
load_env() {
  local line name="" value="" inner="" key rest n=0 re='^[[:space:]]*(export[[:space:]]+)?([A-Z_][A-Z0-9_]*)=(.*)$'
  quoted() {  # the value opens with a quote; 0 when it is closed, the text between the quotes in $inner
    local q="${value:0:1}" i tail
    for ((i = 1; i < ${#value}; i++)); do
      [ "${value:i:1}" = "$q" ] || continue
      tail="${value:i+1}"
      if [[ "$tail" =~ ^[[:space:]]*(#.*)?$ ]]; then
        inner="${value:1:i-1}"
        return 0
      fi
    done
    return 1
  }
  is_quoted() { [ "${value:0:1}" = '"' ] || [ "${value:0:1}" = "'" ]; }
  flush() {
    if [ -n "$name" ]; then
      if is_quoted && quoted; then
        value="$inner"
      fi
      export "$name=$value"
    fi
    name="" value=""
  }
  open() {  # the current value goes on: an unclosed quote or a PEM block without its END line
    if is_quoted; then
      ! quoted
      return
    fi
    [[ "$value" == *"-----BEGIN "* && "$value" != *"-----END "*"-----"* ]]
  }
  while IFS= read -r line || [ -n "$line" ]; do
    n=$((n + 1))
    line="${line%$'\r'}"
    if [ -n "$name" ] && open; then
      value+=$'\n'"$line"
    elif [[ "$line" =~ $re ]]; then
      key="${BASH_REMATCH[2]}" rest="${BASH_REMATCH[3]}"  # flush runs its own match
      flush
      name="$key" value="$rest"
    elif [[ "$line" =~ ^[[:space:]]*(#|$) ]]; then
      flush
    elif [ -n "$name" ]; then
      value="${value:+$value$'\n'}$line"
    else
      echo "run.sh: $ENV_FILE line $n ignored (not KEY=value)" >&2
    fi
  done < "$1"
  flush
}

if [ -f "$ENV_FILE" ]; then
  load_env "$ENV_FILE"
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
