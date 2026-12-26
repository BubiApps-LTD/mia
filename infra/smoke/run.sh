#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# verify:smoke (K2, docs/development/verification.md): start the compose stack under a per-worktree project
# name, wait for health, run the checks, and always remove the stack with `docker compose down -v`.
# Steps so far: build + start (deploy/compose.yaml + infra/smoke/compose.smoke.yaml) → container health →
# GET /healthz on the published loopback port → S-07 runtime check inside the container → the setup wizard
# end to end in demo mode with Playwright on the host (P2.11) → `mia init` and
# `mia doctor` through `docker exec` (P1.14) → `mia demo` + `mia rebuild-warehouse` with no waiting model (P1.13)
# → `mia mcp-token create` and every MCP read tool called on the demo data (infra/smoke/mcp_read_tools.py, P3.14)
# → the compose key from the file secret (P21.09) → the one-line `docker run` with two named volumes: healthy without a hand-made key, and after `docker rm -f`
# the same line reuses the key (P21.01) → the throwaway demo line (`--rm`, anonymous /data and /keys,
# MIA_TRY=demo): healthy, the banner suggests the demo sentence, `agent-header` prints one Authorization
# header, and `docker stop` removes the container and both anonymous volumes (P21.07).
# Later phases add the proposal → approve → execute → read-back flow.
# Exit: 0 PASS · 1 FAIL · 3 NOT RUN (no docker daemon). No paid calls, no real accounts, nothing published.
set -uo pipefail
cd "$(dirname "$0")/../.."
root=$(pwd -P)
timeout=${MIA_SMOKE_HEALTH_TIMEOUT:-180}

if ! docker info >/dev/null 2>&1; then
  echo "verify:smoke NOT RUN — docker daemon not reachable"
  exit 3
fi

# One compose project per worktree, so parallel worktrees never share containers, networks or volumes.
project="mia-smoke-$(printf '%s' "$root" | sha256sum | cut -c1-12)"
tmp=$(mktemp -d)
# P21.09: the compose path keeps the file secret, as an install made by deploy/install.sh does. The app reads
# the key on startup as uid 10001; a compose file secret keeps the host owner, so this throwaway key is
# world-readable (the loader warns). A real install chowns a 0400 key to 10001. The one-line `docker run`
# path below keeps its key in a key volume (P21.01).
head -c 32 /dev/urandom >"$tmp/mia_master_key"
chmod 0444 "$tmp/mia_master_key"
export MIA_IMAGE=${MIA_IMAGE:-mia:dev} MIA_MASTER_KEY_FILE="$tmp/mia_master_key"
# The one-line path's container and named volumes, per worktree like the compose project.
oneline="$project-oneline" oneline_data="$project-oneline-data" oneline_keys="$project-oneline-keys"
demo="$project-try"

dc() { docker compose -p "$project" -f deploy/compose.yaml -f infra/smoke/compose.smoke.yaml "$@"; }
# Full Chromium binds $TMPDIR/org.chromium.Chromium.XXXXXX/SingletonSocket and aborts (SIGABRT) when that
# path is longer than a socket path holds (107 bytes), as under a deep worktree's TMPDIR. Playwright then
# gets a short link to the run's own temp folder, so its files stay there and the link goes with cleanup.
# The limit is in bytes: ${#tmp} counts characters under a UTF-8 locale, so measure with `wc -c` (P11.65).
browser_tmp=$tmp browser_link=
if [ $(( $(printf '%s' "$tmp" | LC_ALL=C wc -c) + 46 )) -gt 107 ]; then
  browser_link=$(mktemp -u /tmp/mia-pw.XXXXXX) && ln -s "$tmp" "$browser_link" && browser_tmp=$browser_link
fi
cleanup() {
  [ -z "${demo_started:-}" ] || docker rm -f -v "$demo" >/dev/null 2>&1
  if [ -n "${oneline_started:-}" ]; then
    docker rm -f "$oneline" >/dev/null 2>&1
    docker volume rm "$oneline_data" "$oneline_keys" >/dev/null 2>&1 \
      || echo "verify:smoke WARN — docker volume rm failed for $oneline_data $oneline_keys"
  fi
  dc down -v --remove-orphans >/dev/null 2>&1 || echo "verify:smoke WARN — docker compose down -v failed for $project"
  [ -z "$browser_link" ] || rm -f "$browser_link"
  rm -rf "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

fail() {
  echo "  ✗ $1"
  echo "── container log (last 60 lines) ──"
  dc logs --no-color --tail 60 2>&1 | sed 's/^/    /'
  echo "verify:smoke FAIL — $1"
  exit 1
}
ok() { echo "  ✓ $1"; }

echo "verify:smoke — project $project, image $MIA_IMAGE"

dc up -d --build --wait --wait-timeout "$timeout" >"$tmp/up.log" 2>&1 \
  || { tail -40 "$tmp/up.log" | sed 's/^/    /'; fail "stack did not start healthy within ${timeout}s"; }
ok "stack up and container healthy"

addr=$(dc port mia 8790 2>/dev/null | head -1)
[ -n "$addr" ] || fail "port 8790 is not published"
python3 - "http://$addr/healthz" "$timeout" <<'PY' || fail "GET /healthz on $addr did not return 200 {\"status\": \"ok\"}"
import json, sys, time, urllib.request
url, deadline = sys.argv[1], time.monotonic() + float(sys.argv[2])
while True:
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            sys.exit(0 if r.status == 200 and json.load(r) == {"status": "ok"} else 1)
    except OSError:
        if time.monotonic() > deadline:
            sys.exit(1)
        time.sleep(1)
PY
ok "GET /healthz on $addr"

out=$(dc exec -T mia python - <infra/smoke/runtime_check.py 2>&1) || fail "${out:-runtime check failed}"
ok "$out (uid 10001, read-only /, writable /data and /tmp, key volume or secret mounted, no-new-privileges, no capabilities, writer soft nofile >= 65536)"

# P2.11: Playwright drives the setup wizard end to end in demo mode against the container (panel/e2e/wizard.spec.ts),
# with an axe audit on every step. The browser runs on the host; the container stays as shipped.
if command -v pnpm >/dev/null 2>&1; then pnpm=(pnpm); else pnpm=(corepack pnpm); fi
export COREPACK_ENABLE_DOWNLOAD_PROMPT=0
[ -d panel/node_modules ] || (cd panel && "${pnpm[@]}" install --frozen-lockfile) >"$tmp/pnpm.log" 2>&1 \
  || { tail -20 "$tmp/pnpm.log" | sed 's/^/    /'; fail "pnpm install for the wizard E2E failed"; }
(cd panel && "${pnpm[@]}" exec playwright install chromium) >"$tmp/browser.log" 2>&1 \
  || { tail -20 "$tmp/browser.log" | sed 's/^/    /'; fail "playwright install chromium failed"; }
# P16.15: step 2 asks for the code `mia setup-token` prints (ADR-0045 M33 option 2); the owner runs it on the host
setup_code=$(dc exec -T mia mia setup-token 2>"$tmp/setup-token.log" | sed -n 's/^MIA setup token: //p')
[ -n "$setup_code" ] || { tail -5 "$tmp/setup-token.log" | sed 's/^/    /'; fail "docker exec mia mia setup-token printed no code"; }
(cd panel && TMPDIR="$browser_tmp" MIA_E2E_BASE_URL="http://$addr" MIA_E2E_SETUP_CODE="$setup_code" "${pnpm[@]}" exec playwright test --project wizard) >"$tmp/e2e.log" 2>&1 \
  || { tail -60 "$tmp/e2e.log" | sed 's/^/    /'; fail "Playwright: the setup wizard did not complete in demo mode"; }
ok "Playwright: setup wizard completed end to end in demo mode, no critical or serious axe finding"
# P13.01: the panel CSS the container ships, drawn at DPR 1, 1.25 and 2 in both themes; every control
# boundary ≥ 3:1 and text pair ≥ 4.5:1 as rendered pixels (panel/e2e/contrast-rendered.spec.ts, ADR-0035).
(cd panel && TMPDIR="$browser_tmp" MIA_E2E_BASE_URL="http://$addr" "${pnpm[@]}" exec playwright test --project contrast) >"$tmp/contrast.log" 2>&1 \
  || { tail -60 "$tmp/contrast.log" | sed 's/^/    /'; fail "Playwright: a control boundary or text pair renders below its contrast minimum"; }
ok "Playwright: rendered contrast holds at DPR 1, 1.25 and 2 in both themes"
# P13.04: the app shell of the container's panel: every sidebar item from every signed-in page, Back,
# project tabs and redirects, the drawer below 1024 px, axe in both themes (panel/e2e/navigation.spec.ts,
# a page.route API fixture, so the demo data does not matter).
(cd panel && TMPDIR="$browser_tmp" MIA_E2E_BASE_URL="http://$addr" "${pnpm[@]}" exec playwright test --project navigation) >"$tmp/navigation.log" 2>&1 \
  || { tail -60 "$tmp/navigation.log" | sed 's/^/    /'; fail "Playwright: the app shell navigation or its axe audit failed"; }
ok "Playwright: app shell navigation works from every page, no critical or serious axe finding"

# P14.29: a compose install never runs `mia init`, so doctor runs first and the service start alone must
# leave a clean disk check (every layout folder present); `mia init` then stays idempotent on that folder.
out=$(dc exec -T mia mia doctor 2>&1) || { printf '%s\n' "$out" | sed 's/^/    /'; fail "docker exec mia mia doctor reported a failed check"; }
printf '%s\n' "$out" | sed 's/^/    /'
printf '%s\n' "$out" | grep -Eq '^\[ *ok\] disk:' \
  || fail "mia doctor's disk check is not OK after a compose start alone (layout folders missing?)"
ok "docker exec mia mia doctor (disk check OK without mia init)"
# P21.09: the compose stack takes its key from the file secret, never from a key volume.
printf '%s\n' "$out" | grep -Eq 'master key: key mk_[0-9a-f]{16} from the secret file /run/secrets/mia_master_key' \
  || fail "mia doctor does not name the compose file secret as the master key source"
ok "compose master key from the file secret /run/secrets/mia_master_key"
out=$(dc exec -T mia mia init 2>&1) || fail "docker exec mia mia init: ${out:-failed}"
ok "docker exec mia mia init"
out=$(dc exec -T mia mia demo 2>&1) || fail "docker exec mia mia demo: ${out:-failed}"
ok "docker exec mia mia demo ($(printf '%s\n' "$out" | grep -m1 '^pulls written'))"
out=$(dc exec -T mia mia rebuild-warehouse 2>&1) || fail "docker exec mia mia rebuild-warehouse: ${out:-failed}"
printf '%s\n' "$out" | grep -q 'waiting' && fail "demo data left models waiting: $out"
ok "docker exec mia mia rebuild-warehouse ($(printf '%s\n' "$out" | grep -m1 '^models built'))"
# J-01 (P3.14): issue an MCP token as the owner would, then call every read tool with an MCP client.
out=$(dc exec -T mia mia mcp-token create --name smoke 2>&1) || fail "docker exec mia mia mcp-token create: ${out:-failed}"
token=$(printf '%s\n' "$out" | awk 'found { print; exit } /^token \(shown once/ { found = 1 }')
[ -n "$token" ] || fail "mia mcp-token create printed no token"
ok "docker exec mia mia mcp-token create"
out=$(dc exec -T -e MIA_SMOKE_TOKEN="$token" mia python - <infra/smoke/mcp_read_tools.py 2>&1) \
  || fail "${out:-MCP read tool check failed}"
ok "$out"
# P11.29: the query worker the read tools started inherits the writer's raised open-file limit.
out=$(dc exec -T mia python - worker <infra/smoke/runtime_check.py 2>&1) || fail "${out:-open-file limit check failed}"
ok "$out"

# P21.01: the one-line `docker run` with two named volumes starts healthy without a hand-made key, and the
# same line after `docker rm -f` reuses the key from the key volume (the same key_id in `mia doctor --json`).
wait_healthy() {  # NAME WHAT
  local deadline=$(( SECONDS + timeout )) health=
  while :; do
    health=$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)
    [ "$health" = healthy ] && return 0
    if [ "$SECONDS" -ge "$deadline" ]; then
      docker logs --tail 40 "$1" 2>&1 | sed 's/^/    /'
      fail "the $2 container is not healthy within ${timeout}s (last: ${health:-none})"
    fi
    sleep 2
  done
}
oneline_up() {
  docker run -d --name "$oneline" --label t3.project=mia -p 127.0.0.1::8790 \
    -v "$oneline_data:/data" -v "$oneline_keys:/keys" "$MIA_IMAGE" >"$tmp/oneline.log" 2>&1 \
    || { tail -20 "$tmp/oneline.log" | sed 's/^/    /'; fail "the one-line docker run did not start"; }
  wait_healthy "$oneline" one-line
}
oneline_key() {
  docker exec "$oneline" mia doctor --json 2>/dev/null | python3 -c '
import json, re, sys
checks = {c["name"]: c["detail"] for c in json.load(sys.stdin)["checks"]}
detail = checks.get("master key", "")
m = re.search(r"\bkey (mk_[0-9a-f]{16}) from the key volume ", detail)
print(m.group(1) if m else "")'
}
oneline_started=1
oneline_up
first_key=$(oneline_key)
[ -n "$first_key" ] || fail "mia doctor --json names no master key from the key volume in the one-line container"
docker rm -f "$oneline" >/dev/null 2>&1 || fail "docker rm -f $oneline failed"
oneline_up
second_key=$(oneline_key)
[ "$second_key" = "$first_key" ] || fail "the re-created one-line container has key ${second_key:-none}, expected $first_key"
ok "one-line docker run with mia-data and mia-keys volumes: healthy, same key $first_key after docker rm -f"

# P21.07: the throwaway demo line of docs/operations/deployment.md. Its volumes are anonymous, so they go with
# the container; MIA_TRY=demo only changes the banner's first sentence; the helper needs no copied token.
demo_started=1
docker run -d --rm --name "$demo" --label t3.project=mia -p 127.0.0.1::8790 \
  -v /data -v /keys -e MIA_TRY=demo "$MIA_IMAGE" >"$tmp/try.log" 2>&1 \
  || { tail -20 "$tmp/try.log" | sed 's/^/    /'; fail "the throwaway demo docker run did not start"; }
wait_healthy "$demo" "throwaway demo"
deadline=$(( SECONDS + timeout ))
until docker logs "$demo" 2>&1 | grep -qF 'Then tell your agent: "Set up MIA with the demo data."'; do
  [ "$SECONDS" -lt "$deadline" ] || fail "the throwaway demo banner does not suggest the demo sentence"
  sleep 2
done
out=$(docker exec "$demo" agent-header 2>&1) || fail "docker exec $demo agent-header: ${out:-failed}"
printf '%s' "$out" | python3 -c '
import json, sys
header = json.loads(sys.stdin.read())
sys.exit(0 if list(header) == ["Authorization"] and header["Authorization"].startswith("Bearer mia_") else 1)' \
  || fail "agent-header did not print one {\"Authorization\": \"Bearer mia_…\"} object"
read -r -a vols <<<"$(docker inspect -f '{{range .Mounts}}{{.Name}} {{end}}' "$demo" 2>/dev/null)"
[ "${#vols[@]}" = 2 ] || fail "the throwaway demo has not exactly two anonymous volumes: ${vols[*]:-none}"
docker stop "$demo" >/dev/null 2>&1 || fail "docker stop $demo failed"
deadline=$(( SECONDS + 60 ))
while docker container inspect "$demo" >/dev/null 2>&1; do
  [ "$SECONDS" -lt "$deadline" ] || fail "the throwaway demo container was not removed after docker stop"
  sleep 1
done
for v in "${vols[@]}"; do
  docker volume inspect "$v" >/dev/null 2>&1 && fail "the anonymous volume $v outlived the throwaway demo"
done
demo_started=
ok "throwaway demo docker run (--rm, MIA_TRY=demo): healthy, demo banner, agent-header header, both anonymous volumes gone after docker stop"

# P21.06 (J-28): scn_time_to_first_answer with the real demo load (the `slow` marker K1 and K2 deselect): three
# human actions to the first demo answer; it fails above 180 s and prints the measured seconds for RUNLOG.
out=$(cd backend && uv run pytest -q -m slow --show-capture=no tests/scenarios/test_scn_time_to_first_answer.py 2>&1) \
  || { printf '%s\n' "$out" | tail -40 | sed 's/^/    /'; fail "scn_time_to_first_answer with the real demo load failed (or took over 180 s)"; }
secs=$(printf '%s\n' "$out" | sed -n 's/^scn_time_to_first_answer: real demo load, first answer after \([0-9]*\) s$/\1/p')
[ -n "$secs" ] || fail "scn_time_to_first_answer printed no measured seconds"
ok "scn_time_to_first_answer (real demo load): 3 human actions, first demo answer after ${secs} s (target 180 s)"

echo "verify:smoke PASS"
