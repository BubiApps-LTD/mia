#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# MIA installer: curl -fsSL https://getmia.download/install.sh | sh  (read it first; it is short on purpose).
# 1. checks Docker and Compose v2, picks the host port  2. creates ~/mia (or $MIA_DIR)  3. fetches compose.yaml and Caddyfile
# 4. generates the master key once  5. pulls the pinned image and starts it  6. prints the banner. Nothing is sent anywhere else;
# MIA has no telemetry. Re-running it updates the compose file and the image and keeps the key, the data and the port. Docs: docs/operations/deployment.md
set -eu

MIA_DIR=${MIA_DIR:-"$HOME/mia"}
MIA_REF=${MIA_REF:-main}
MIA_BASE_URL=${MIA_BASE_URL:-"https://raw.githubusercontent.com/BubiApps-LTD/mia/$MIA_REF/deploy"}
# Pinned to the release this script belongs to ([project].version of backend/pyproject.toml).
IMAGE=${MIA_IMAGE:-ghcr.io/bubiapps-ltd/mia:0.0.0}

say() { printf '%s\n' "mia: $*"; }; die() { printf '%s\n' "mia: error: $*" >&2; exit 1; }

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

# The host port compose publishes: MIA_PORT from the environment, else from $MIA_DIR/.env (compose reads it on every run; read here as compose does: `export`, `KEY=` or `KEY:` (the first wins), blanks (also after it),
# CRLF, quotes, an inline ` #` comment, and a quoted value spanning lines is text, not assignments), else 8790 or, when that is taken and no `mia`
# container holds it, the next free port (saved in .env so a re-run keeps it). The banner names it.
# unq Q TEXT: TEXT holds a closing Q, one no backslash precedes (compose skips \' and \" in either quoting).
unq() {
  s=$2; while case $s in *"$1"*) true ;; *) false ;; esac; do
    case ${s%%"$1"*} in *\\) s=${s#*"$1"} ;; *) return 0 ;; esac; done; return 1
}
EPORT='' open=''; setv() { [ "$1" != MIA_PORT ] || EPORT=$2; }
if [ -f "$MIA_DIR/.env" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    if [ -n "$open" ]; then unq "$open" "$line" && open=; continue; fi
    line=${line%"$(printf '\r')"}; line=${line#"${line%%[![:space:]]*}"}; line=${line#export }
    case $line in \#*) continue ;; *[=:]*) ;; *) continue ;; esac
    k=${line%%[=:]*}; v=${line#"$k"?}; k=${k%"${k##*[![:space:]]}"}; v=${v#"${v%%[![:space:]]*}"}
    case $v in \"*|\'*) q=${v%"${v#?}"}
      unq "$q" "${v#?}" || { open=$q; setv "$k" "$v"; continue; } ;; esac
    case $v in
      \"*) v=${v#\"}; v=${v%%\"*} ;;
      \'*) v=${v#\'}; v=${v%%\'*} ;;
      *) v=${v%%[[:space:]]#*}; v=${v%"${v##*[![:space:]]}"} ;;
    esac
    setv "$k" "$v"
  done <"$MIA_DIR/.env"
fi
PORT=${MIA_PORT:-$EPORT} PICKED=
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

# 2. One folder holds the compose file and the key; the data lives in the Docker volume mia-data.
umask 077
mkdir -p "$MIA_DIR"; MIA_DIR=$(cd "$MIA_DIR" && pwd)
say "installing into $MIA_DIR"
[ -z "$PICKED" ] || { printf '\nMIA_PORT=%s\n' "$PORT" >>"$MIA_DIR/.env"; say "port 8790 is taken; using $PORT"; }

# 3. compose.yaml (one service, volume and secret) and the HTTPS profile's Caddyfile. Every call names that one file (P21-R2-1).
for f in compose.yaml Caddyfile; do
  curl -fsSL "$MIA_BASE_URL/$f" -o "$MIA_DIR/$f.tmp" || die "could not download $MIA_BASE_URL/$f"
  mv "$MIA_DIR/$f.tmp" "$MIA_DIR/$f"
done
dc() { docker compose --project-directory "$MIA_DIR" -f "$MIA_DIR/compose.yaml" "$@"; }

# 4. The master key (the compose file secret, P21.09) encrypts every saved credential; made once, never replaced. It is the file compose
# resolves (MIA_MASTER_KEY_FILE, .env, interpolation; no second key, P21 review r2), read back from compose's YAML: plain or '...' ('' is ');
# "..." or a block only for a control character or line break (refused); compose prints every literal $ as $$ (P21 root cause).
KEY=$(dc config | awk '/^secrets:/{s=1} s && sub(/^    file: /, "") {q = substr($0, 1, 1)
  if (q == "|" || q == ">" || q == "\"" && index($0, "\\")) { print "?"; exit }
  if (q == "\047" || q == "\"") { $0 = substr($0, 2, length($0) - 2); if (q == "\047") gsub("\047\047", "\047") }
  gsub(/[$][$]/, "$"); print; exit}') && [ -n "$KEY" ] || die "docker compose could not read $MIA_DIR/compose.yaml (or its .env)"
[ "$KEY" != "?" ] || die "the compose secret path holds a control character or a line break; name a plain file"
[ -e "$KEY" ] || [ "$KEY" = "$MIA_DIR/mia_master_key" ] || die "the compose secret names $KEY, which does not exist"
if [ -e "$KEY" ]; then
  say "keeping the existing master key $KEY"
else
  head -c 32 /dev/urandom >"$KEY.tmp"
  [ "$(wc -c <"$KEY.tmp" | tr -d ' ')" = 32 ] || die "could not read 32 random bytes"
  chmod 0400 "$KEY.tmp"; mv "$KEY.tmp" "$KEY"
  say "generated a new master key $KEY"
fi

# 5. Pull the image, give the key to uid 10001 (a file secret keeps the host owner), start, wait for health.
say "pulling $IMAGE"
dc pull mia || { docker image inspect "$IMAGE" >/dev/null 2>&1 \
  && say "warning: pull failed; using the local image $IMAGE"; } || die "could not pull $IMAGE"
docker run --rm --user 0:0 --network none --entrypoint chown -v "$KEY:/install/mia_master_key" "$IMAGE" \
  10001:10001 /install/mia_master_key || say "warning: could not hand the key to uid 10001; run: sudo chown 10001:10001 $KEY"
START=$(date -u +%Y-%m-%dT%H:%M:%SZ); say "starting MIA"
dc up -d --no-build --wait || die "MIA did not become healthy; see: docker logs mia"

# 6. This start's banner (P21.02) from MIA's log; none after setup (or unchanged container): the panel URL.
banner='' i=0
while [ -z "$banner" ] && [ "$i" -lt 10 ]; do
  banner=$(docker logs --since "$START" mia 2>&1 | awk '/mia\.banner: /{sub(/.*mia\.banner: /, ""); b=""; on=1}
    on{b=b $0 "\n"} /^Named the container differently/{on=0} END{printf "%s", b}')
  [ -n "$banner" ] || { i=$((i + 1)); sleep 1; }
done
if [ -n "$banner" ]; then printf '\n%s\n\n' "$banner"
else say "MIA is running. Panel: $URL (on a remote server: ssh -L $PORT:127.0.0.1:$PORT <server>)"; fi
say "Back up the master key $KEY somewhere other than this server; without it the saved credentials"
say "cannot be opened: (umask 077 && t=\$(mktemp mia_master_key.backup.XXXXXX) && { sudo cat '$KEY' >\"\$t\" && mv -f \"\$t\" mia_master_key.backup || { rm -f \"\$t\"; false; }; })"
say "Update later: re-run this script. Stop: docker compose --project-directory $MIA_DIR down"
