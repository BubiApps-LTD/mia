#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# MIA installer: curl -fsSL https://getmia.download/install.sh | sh  (read it first; it is short on purpose).
# 1. checks Docker and Compose v2, picks the host port  2. creates ~/mia (or $MIA_DIR)  3. the master key
# 4. fetches compose.yaml and Caddyfile  5. pulls the pinned image and starts it  6. prints MIA's banner.
# Nothing is sent anywhere else; MIA has no telemetry. Re-running it updates the compose file and the image
# and keeps the key, the data and the port. Docs: docs/operations/deployment.md
set -eu

MIA_DIR=${MIA_DIR:-"$HOME/mia"}
MIA_REF=${MIA_REF:-main}
MIA_BASE_URL=${MIA_BASE_URL:-"https://raw.githubusercontent.com/BubiApps-LTD/mia/$MIA_REF/deploy"}
# Pinned to the release this script belongs to ([project].version of backend/pyproject.toml).
IMAGE=${MIA_IMAGE:-ghcr.io/bubiapps-ltd/mia:0.0.0}

say() { printf '%s\n' "mia: $*"; }
die() { printf '%s\n' "mia: error: $*" >&2; exit 1; }

# 1. Docker with a reachable daemon and Compose v2 (the `docker compose` plugin).
command -v docker >/dev/null 2>&1 || die "Docker is not installed: https://docs.docker.com/get-docker/"
docker info >/dev/null 2>&1 \
  || die "the Docker daemon is not reachable (is it running, and may this user use it?)"
docker compose version >/dev/null 2>&1 \
  || die "Docker Compose v2 is missing (the 'docker compose' plugin): https://docs.docker.com/compose/install/"
command -v curl >/dev/null 2>&1 || die "curl is not installed"
# busy PORT: something listens on 127.0.0.1:PORT (nc, else ss; without either the port counts as free).
busy() { if command -v nc >/dev/null 2>&1; then nc -z 127.0.0.1 "$1" >/dev/null 2>&1
  elif command -v ss >/dev/null 2>&1; then ss -Hltn "sport = :$1" | grep -q .; else return 1; fi; }

# The host port compose publishes: MIA_PORT from the environment, else from $MIA_DIR/.env (compose reads it
# on every run; read here as compose does: `export`, `KEY=` or `KEY:` (the first wins), blanks (also after it),
# CRLF, quotes, an inline ` #` comment, and a quoted value spanning lines is text, not assignments), else 8790 or, when that is taken and no `mia`
# container holds it, the next free port (saved in .env so a re-run keeps it). The banner names it.
# unq Q TEXT: TEXT holds a closing Q, one no backslash precedes (compose skips \' and \" in either quoting).
unq() {
  s=$2; while case $s in *"$1"*) true ;; *) false ;; esac; do
    case ${s%%"$1"*} in *\\) s=${s#*"$1"} ;; *) return 0 ;; esac; done; return 1
}
PORT=${MIA_PORT:-}; open=
if [ -z "$PORT" ] && [ -f "$MIA_DIR/.env" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    if [ -n "$open" ]; then unq "$open" "$line" && open=; continue; fi
    line=${line%"$(printf '\r')"}; line=${line#"${line%%[![:space:]]*}"}; line=${line#export }
    case $line in \#*) continue ;; *[=:]*) ;; *) continue ;; esac
    k=${line%%[=:]*}; v=${line#"$k"?}; k=${k%"${k##*[![:space:]]}"}; v=${v#"${v%%[![:space:]]*}"}
    case $v in \"*|\'*) q=${v%"${v#?}"}
      unq "$q" "${v#?}" || { open=$q; [ "$k" != MIA_PORT ] || PORT=$v; continue; } ;; esac
    [ "$k" = MIA_PORT ] || continue
    case $v in
      \"*) v=${v#\"}; v=${v%%\"*} ;;
      \'*) v=${v#\'}; v=${v%%\'*} ;;
      *) v=${v%%[[:space:]]#*}; v=${v%"${v##*[![:space:]]}"} ;;
    esac
    PORT=$v
  done <"$MIA_DIR/.env"
fi
PICKED=
if [ -z "$PORT" ]; then
  PORT=8790
  if ! docker container inspect mia >/dev/null 2>&1; then
    while busy "$PORT"; do
      PORT=$((PORT + 1)); [ "$PORT" -lt 8890 ] || die "no free port 8790-8889 on 127.0.0.1; set MIA_PORT"
    done
    [ "$PORT" = 8790 ] || PICKED=1
  fi
fi
case $PORT in ''|*[!0-9]*) die "MIA_PORT must be a port number 1-65535, not '$PORT'" ;; esac
[ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "MIA_PORT must be a port number 1-65535, not '$PORT'"
URL=http://127.0.0.1:$PORT
# compose publishes MIA_PORT and derives MIA_LOCAL_URL from it, so links and client lines name this port.
export MIA_PORT="$PORT" MIA_IMAGE="$IMAGE"

# 2. One folder holds the compose file; the data lives in the Docker volume mia-data.
umask 077
mkdir -p "$MIA_DIR"
say "installing into $MIA_DIR"
[ -z "$PICKED" ] || { printf '\nMIA_PORT=%s\n' "$PORT" >>"$MIA_DIR/.env"; say "port 8790 is taken; using $PORT"; }

# 3. MIA creates its key in the volume mia-keys. A host key (mia_master_key, made by an earlier script in this
#    0700 folder, which uid 10001 cannot enter) stays the Docker secret through compose.override.yaml, which
#    a plain `docker compose up` loads too; an operator's own override is kept.
SECRET=; OVR="$MIA_DIR/compose.override.yaml"
if [ -e "$MIA_DIR/mia_master_key" ]; then
  SECRET=1; say "keeping the existing master key $MIA_DIR/mia_master_key"
  if [ ! -e "$OVR" ]; then printf 'services:\n  mia:\n    secrets:\n      - %s\nsecrets:\n  %s:\n    file: %s\n' \
    mia_master_key mia_master_key "\${MIA_MASTER_KEY_FILE:-./mia_master_key}" >"$OVR"
  elif ! grep -q mia_master_key "$OVR"; then die "add the secret mia_master_key to $OVR (docs/operations/upgrade-diagnostics.md)"; fi
fi

# 4. The compose file (one service, the data and key volumes) and the Caddyfile of the optional HTTPS profile.
for f in compose.yaml Caddyfile; do
  curl -fsSL "$MIA_BASE_URL/$f" -o "$MIA_DIR/$f.tmp" || die "could not download $MIA_BASE_URL/$f"
  mv "$MIA_DIR/$f.tmp" "$MIA_DIR/$f"
done

# Every call names its files: COMPOSE_FILE (environment or .env) never picks another stack (P21 root cause).
dc() { o="$MIA_DIR/compose.override.yaml"; [ ! -e "$o" ] || set -- -f "$o" "$@"; docker compose --project-directory "$MIA_DIR" -f "$MIA_DIR/compose.yaml" "$@"; }

# 5. Pull the image, then start and wait for the health check.
say "pulling $IMAGE"
dc pull mia || { docker image inspect "$IMAGE" >/dev/null 2>&1 \
  && say "warning: pull failed; using the local image $IMAGE"; } || die "could not pull $IMAGE"
START=$(date -u +%Y-%m-%dT%H:%M:%SZ); say "starting MIA"
dc up -d --no-build --wait || die "MIA did not become healthy; see: docker logs mia"

# 6. MIA's first-start banner (P21.02) of this start from its log: the panel, one line per client, no token.
#    With setup complete (or an unchanged running container) there is none; then the panel URL and tunnel.
banner='' i=0
while [ -z "$banner" ] && [ "$i" -lt 10 ]; do
  banner=$(docker logs --since "$START" mia 2>&1 | awk '/mia\.banner: /{sub(/.*mia\.banner: /, ""); b=""; on=1}
    on{b=b $0 "\n"} /^Named the container differently/{on=0} END{printf "%s", b}')
  [ -n "$banner" ] || { i=$((i + 1)); sleep 1; }
done
if [ -n "$banner" ]; then printf '\n%s\n\n' "$banner"
else say "MIA is running. Panel: $URL (on a remote server: ssh -L $PORT:127.0.0.1:$PORT <server>)"; fi
[ -n "$SECRET" ] || say "Back up the key volume mia-keys apart from the data: docs/operations/backup-restore.md"
say "Update later: re-run this script. Stop: docker compose --project-directory $MIA_DIR down"
