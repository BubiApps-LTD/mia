#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# MIA installer: curl -fsSL https://getmia.download/install.sh | sh  (read it first; it is short on purpose).
# 1. checks Docker and Compose v2  2. creates ~/mia (or $MIA_DIR)  3. generates the master key once
# 4. fetches compose.yaml and Caddyfile  5. pulls the image and starts it  6. prints the panel URL.
# Nothing is sent anywhere else; MIA has no telemetry. Re-running it updates the compose file and the
# image and keeps the existing master key. Docs: docs/operations/deployment.md
set -eu

MIA_DIR=${MIA_DIR:-"$HOME/mia"}
MIA_REF=${MIA_REF:-main}
MIA_BASE_URL=${MIA_BASE_URL:-"https://raw.githubusercontent.com/BubiApps-LTD/mia/$MIA_REF/deploy"}
IMAGE=${MIA_IMAGE:-ghcr.io/bubiapps-ltd/mia:latest}

say() { printf '%s\n' "mia: $*"; }
die() { printf '%s\n' "mia: error: $*" >&2; exit 1; }

# 1. Docker with a reachable daemon and Compose v2 (the `docker compose` plugin).
command -v docker >/dev/null 2>&1 || die "Docker is not installed: https://docs.docker.com/get-docker/"
docker info >/dev/null 2>&1 \
  || die "the Docker daemon is not reachable (is it running, and may this user use it?)"
docker compose version >/dev/null 2>&1 \
  || die "Docker Compose v2 is missing (the 'docker compose' plugin): https://docs.docker.com/compose/install/"
command -v curl >/dev/null 2>&1 || die "curl is not installed"

# The host port compose publishes: MIA_PORT from the environment, else from $MIA_DIR/.env (compose reads it
# on every run; read here as compose does: `export`, blanks, CRLF, quotes, an inline ` #` comment, and a
# quoted value spanning lines is text, not assignments), else 8790. The panel URL and the SSH tunnel name it.
# unq Q TEXT: TEXT holds a closing Q (a double-quoted value skips backslash escapes).
unq() {
  s=$2; r=
  if [ "$1" = '"' ]; then while case $s in *\\*) true ;; *) false ;; esac; do
    r=$r${s%%\\*}; s=${s#*\\}; s=${s#?}; done; fi
  case $r$s in *"$1"*) return 0 ;; *) return 1 ;; esac
}
PORT=${MIA_PORT:-}; open=
if [ -z "$PORT" ] && [ -f "$MIA_DIR/.env" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    if [ -n "$open" ]; then unq "$open" "$line" && open=; continue; fi
    line=${line%"$(printf '\r')"}; line=${line#"${line%%[![:space:]]*}"}; line=${line#export }
    case $line in \#*) continue ;; *=*) ;; *) continue ;; esac
    v=${line#*=}; v=${v#"${v%%[![:space:]]*}"}
    case $v in \"*|\'*) q=${v%"${v#?}"}
      unq "$q" "${v#?}" || { open=$q; case $line in MIA_PORT=*) PORT=$v ;; esac; continue; } ;; esac
    case $line in MIA_PORT=*) v=${line#MIA_PORT=} ;; *) continue ;; esac
    case $v in
      \"*) v=${v#\"}; v=${v%%\"*} ;;
      \'*) v=${v#\'}; v=${v%%\'*} ;;
      *) v=${v%%[[:space:]]#*}; v=${v%"${v##*[![:space:]]}"} ;;
    esac
    PORT=$v
  done <"$MIA_DIR/.env"
fi
PORT=${PORT:-8790}
case $PORT in ''|*[!0-9]*) die "MIA_PORT must be a port number 1-65535, not '$PORT'" ;; esac
[ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "MIA_PORT must be a port number 1-65535, not '$PORT'"
URL=http://127.0.0.1:$PORT

# 2. One folder holds the compose file and the key; the data lives in the Docker volume mia-data.
umask 077
mkdir -p "$MIA_DIR"
say "installing into $MIA_DIR"

# 3. The master key encrypts every saved credential. It is created once and never replaced.
KEY="$MIA_DIR/mia_master_key"
if [ -e "$KEY" ]; then
  say "keeping the existing master key $KEY"
  NEW_KEY=0
else
  head -c 32 /dev/urandom >"$KEY.tmp"
  [ "$(wc -c <"$KEY.tmp" | tr -d ' ')" = 32 ] || die "could not read 32 random bytes"
  chmod 0400 "$KEY.tmp"
  mv "$KEY.tmp" "$KEY"
  say "generated a new master key $KEY"
  NEW_KEY=1
fi

# 4. The compose file (one service, one volume, one secret) and the Caddyfile of the optional HTTPS profile.
for f in compose.yaml Caddyfile; do
  curl -fsSL "$MIA_BASE_URL/$f" -o "$MIA_DIR/$f.tmp" || die "could not download $MIA_BASE_URL/$f"
  mv "$MIA_DIR/$f.tmp" "$MIA_DIR/$f"
done

dc() { docker compose --project-directory "$MIA_DIR" -f "$MIA_DIR/compose.yaml" "$@"; }

# 5. Pull the image, give the key to the container user (uid 10001; a file secret keeps the host owner),
#    then start and wait for the health check.
say "pulling $IMAGE"
dc pull mia || { docker image inspect "$IMAGE" >/dev/null 2>&1 \
  && say "warning: pull failed; using the local image $IMAGE"; } || die "could not pull $IMAGE"
docker run --rm --user 0:0 --network none --entrypoint chown -v "$MIA_DIR:/install" "$IMAGE" \
  10001:10001 /install/mia_master_key \
  || say "warning: could not hand the key to uid 10001; run: sudo chown 10001:10001 $KEY"
say "starting MIA"
dc up -d --no-build --wait || die "MIA did not become healthy; see: docker compose --project-directory $MIA_DIR logs mia"

# 6. Done.
say "MIA is running."
say ""
say "  Panel:   $URL   (on a remote server: ssh -L $PORT:127.0.0.1:$PORT <server>, then open it)"
say "  The setup wizard asks for an admin password, then offers demo data or a source,"
say "  and its 'Connect your agent' step prints the MCP command for your client."
if [ "$NEW_KEY" = 1 ]; then
  say ""
  say "  Back up the master key somewhere other than this server; without it the saved credentials"
  say "  cannot be opened:  sudo cat $KEY > mia_master_key.backup"
fi
say "  Update later: re-run this script. Stop: docker compose --project-directory $MIA_DIR down"
