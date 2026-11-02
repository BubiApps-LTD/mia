#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Installs the maintainer live-check routine (R-01, P12.02) into the owner's routines repo and creates the
# credential file with empty keys. It does not schedule, commit or push: the printed next steps do.
#
#   ROUTINES  routines repo         (default: /home/mahir/routines)
#   ENV_FILE  credential file        (default: ~/.config/routines/mia-connector-health.env)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
ROUTINES="${ROUTINES:-/home/mahir/routines}"
ENV_FILE="${ENV_FILE:-$HOME/.config/routines/mia-connector-health.env}"
NAME=mia-connector-health

[ -d "$ROUTINES/routines" ] || { echo "install.sh: no routines repo at $ROUTINES" >&2; exit 1; }
mkdir -p "$ROUTINES/routines/$NAME"
cp "$HERE/routine.md" "$ROUTINES/routines/$NAME/routine.md"
echo "routine: $ROUTINES/routines/$NAME/routine.md"

if [ ! -f "$ENV_FILE" ]; then
  mkdir -p "$(dirname "$ENV_FILE")"
  ( umask 077
    echo "# MIA live-check credentials (maintainer's BubiApps accounts). Fill the values; never commit."
    echo "# run.sh reads this file as data (KEY=value, never executed). Paste a multi-line value such as the"
    echo "# Apple Ads .p8 key on the lines right under its KEY= line, with no blank line in between."
    (cd "$REPO" && uv run --project backend --frozen python -c \
      'from mia.connectors.livecheck import LIVE_ENV
for cid, names in LIVE_ENV.items():
    print(f"# {cid}") if names else None
    for n in names: print(f"{n}=")') ) > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo "credential file (empty keys): $ENV_FILE"
else
  echo "credential file kept: $ENV_FILE"
fi

cat <<EOF
next:
  cd $ROUTINES && bin/routine-run $NAME --dry-run && bin/routine-sync --only $NAME
  git -C $ROUTINES add routines/$NAME && git -C $ROUTINES commit -m "feat: $NAME routine" && git -C $ROUTINES push
EOF
