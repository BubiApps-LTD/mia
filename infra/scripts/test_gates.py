#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for the project gates (lang_check, blueprint_check, docs_check, invariants_check,
spdx_check, container_check, image_size, metrics_guard) and the verify:smoke harness (infra/smoke/run.sh, fake docker).
Each gate must catch a deliberate violation and pass the clean case. Run: python3 test_gates.py"""
import hashlib
import http.server
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blueprint_check  # noqa: E402
import container_check  # noqa: E402
import docs_check  # noqa: E402
import image_size  # noqa: E402
import invariants_check  # noqa: E402
import lang_check  # noqa: E402
import metrics_guard  # noqa: E402
import spdx_check  # noqa: E402

TR = '\u015fu \u0131\u015f'  # a Turkish phrase, written with escapes so this file stays English
TR_PLAIN = 'G\u00f6nder \u00e7\u00fcnk\u00fc'  # Turkish without the four Turkish-only letters
SPDX = '// SPDX-License-Identifier: AGPL-3.0-only\n'


def write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(text)


def test_lang(root):
    write(root, 'docs/a.md', f'hello {TR}\n')
    write(root, 'docs/b.md', f'quoted marker {TR} <!-- lang-check: allow -->\n')
    write(root, 'TODO.md', f'{TR}\n')
    hits = lang_check.scan(root, ['docs/a.md', 'docs/b.md', 'TODO.md'])
    assert [h[0] for h in hits] == ['docs/a.md'], hits


def test_lang_panel_ui(root):
    # Panel UI strings may not carry any accented letter; elsewhere only Turkish-only letters fail.
    write(root, 'panel/src/routes/x.tsx', f'export const X = () => <p>{TR_PLAIN}</p>;\n')
    write(root, 'panel/src/ok.tsx', 'export const Ok = () => <p>Send \u2014 \u00d7 2</p>;\n')
    write(root, 'panel/index.html', f'<title>{TR_PLAIN}</title>\n')
    write(root, 'docs/name.md', f'{TR_PLAIN}\n')
    files = ['panel/src/routes/x.tsx', 'panel/src/ok.tsx', 'panel/index.html', 'docs/name.md']
    hits = lang_check.scan(root, files)
    assert sorted(h[0] for h in hits) == ['panel/index.html', 'panel/src/routes/x.tsx'], hits


def test_spdx(root):
    write(root, 'backend/a.py', '# SPDX-License-Identifier: AGPL-3.0-only\n"""Doc."""\n')
    write(root, 'backend/b.py', '"""No header."""\n')
    write(root, 'panel/src/a.tsx', SPDX + 'export {};\n')
    write(root, 'panel/src/b.ts', 'export {};\n' * 6 + SPDX)  # header too late
    write(root, 'panel/src/c.css', '/* SPDX-License-Identifier: AGPL-3.0-only */\n')
    write(root, 'infra/scripts/tool', '#!/usr/bin/env bash\necho hi\n')  # shebang, no extension
    write(root, 'infra/scripts/next_task.py', 'vendored\n')  # exempt
    write(root, 'panel/package.json', '{}\n')  # not a source file
    write(root, 'docs/a.md', '# A\n')
    files = ['backend/a.py', 'backend/b.py', 'panel/src/a.tsx', 'panel/src/b.ts', 'panel/src/c.css',
             'infra/scripts/tool', 'infra/scripts/next_task.py', 'panel/package.json', 'docs/a.md']
    missing = spdx_check.check(root, files)
    assert missing == ['backend/b.py', 'panel/src/b.ts', 'infra/scripts/tool'], missing


def test_metrics_guard(root):
    # U-01: a planted `roas` column fails in SQL and catalog; vendor_computed in the catalog is the only
    # exception; a cross-column ratio fails; unit conversion by a literal passes.
    write(root, 'warehouse/sql/core/ad_stats.sql',
          '-- grain: campaign x day (roas is not computed here)\n'
          'SELECT campaign_id, spend_micros / 1000000 AS spend, installs, \'ltv\' AS label\nFROM raw\n')
    write(root, 'warehouse/catalog/core.ad_stats.yaml',
          'table: core.ad_stats\ncolumns:\n  - name: spend\n    description: ROAS inputs only\n')
    assert metrics_guard.check(root) == []
    write(root, 'warehouse/sql/core/ad_stats.sql', 'SELECT campaign_id, revenue AS roas FROM raw\n')
    hits = metrics_guard.check(root)
    assert len(hits) == 1 and 'ad_stats.sql:1' in hits[0] and '`roas`' in hits[0], hits
    write(root, 'warehouse/catalog/core.ad_stats.yaml',
          'table: core.ad_stats\ncolumns:\n  - name: roas\n')
    hits = metrics_guard.check(root)
    assert len(hits) == 2 and any('core.ad_stats.roas' in h for h in hits), hits
    write(root, 'warehouse/catalog/core.ad_stats.yaml',
          'table: core.ad_stats\ncolumns:\n  - name: roas\n    vendor_computed: true\n')
    assert metrics_guard.check(root) == []
    # the exception is per table: the same name in another model still fails
    write(root, 'warehouse/sql/core/other.sql', 'SELECT "d7_ROAS", churnScore FROM raw\n')
    hits = metrics_guard.check(root)
    assert len(hits) == 2 and all('other.sql' in h for h in hits), hits
    assert metrics_guard.check(root, ['warehouse/sql/core/ad_stats.sql']) == []
    os.remove(os.path.join(root, 'warehouse/sql/core/other.sql'))
    for bad in ('SELECT revenue / spend AS x FROM raw', 'SELECT sum(a) // NULLIF(sum(b), 0) AS x FROM raw',
                'SELECT divide(a, 100) AS x FROM raw', 'SELECT a\n  / (b) AS x FROM raw'):
        write(root, 'warehouse/sql/core/r.sql', bad + '\n')
        hits = metrics_guard.check(root)
        assert len(hits) == 1 and 'ratio' in hits[0], (bad, hits)
    write(root, 'warehouse/sql/core/r.sql', 'SELECT a / 1e6, b / (100.0), c FROM raw /* a / b */\n')
    assert metrics_guard.check(root) == []
    write(root, 'warehouse/sql/core/daily_roas.sql', 'SELECT 1\n')
    assert any('model name' in h for h in metrics_guard.check(root))
    os.remove(os.path.join(root, 'warehouse/sql/core/daily_roas.sql'))
    write(root, 'warehouse/catalog/meta.sources.yaml',
          'table: meta.sources\ncolumns:\n  retention_days: {}\n  forecasts: {}\n'
          'join_recipes:\n  - formula: revenue / spend\n')
    hits = metrics_guard.check(root)
    assert len(hits) == 2 and any('forecasts' in h for h in hits) and any('formula' in h for h in hits), hits


def test_blueprint(root):
    write(root, 'docs/blueprint/x.md', 'frozen\n')
    digest = hashlib.sha256(b'frozen\n').hexdigest()
    write(root, 'docs/blueprint/README.md', f'| `docs/blueprint/x.md` | `{digest}` |\n')
    assert blueprint_check.check(root) == []
    write(root, 'docs/blueprint/x.md', 'edited\n')
    assert len(blueprint_check.check(root)) == 1


def test_links(root):
    write(root, 'docs/a.md', '# A\n')
    write(root, 'docs/c.md', '[ok](a.md) [bad](missing.md) `[code](nope.md)` [web](https://x.y)\n')
    problems = docs_check.check_links(root, ['docs/c.md'])
    assert problems == ['docs/c.md: broken link -> missing.md'], problems


def test_commands(root):
    write(root, 'infra/scripts/gate', 'case "$1" in\n  next) x ;;\n  docs:check) y ;;\nesac\n')
    write(root, 'docs/development/commands.md', '| `next` | a |\n| `verify:batch` | b |\n')
    problems = docs_check.check_commands(root)
    assert len(problems) == 2 and any('docs:check' in p for p in problems) and any('verify:batch' in p for p in problems), problems


def test_summary(root):
    # K1 catches a task commit that checks a box but leaves the status summary naming it (P4 root cause)
    head = '## Status summary\n| Phase | Status | Theme | Next open task |\n|---|---|---|---|\n'
    tasks = '\n## P4\n- [x] **P4.19 \u2014 a.**\n- [ ] **P4.14 \u2014 b.**\n'
    write(root, 'TODO.md', head + '| P4 | IN_PROGRESS | x | P4.19 (P4.14 ready) |\n' + tasks)
    assert docs_check.check_summary(root) == ['TODO.md status summary: P4: next open task P4.19 is checked']
    write(root, 'TODO.md', head + '| P4 | IN_PROGRESS | x | P4.14 (P4.19 done) |\n' + tasks)
    assert docs_check.check_summary(root) == []


def test_triggers(root):
    write(root, '.github/workflows/ok.yml', 'on:\n  workflow_dispatch:\njobs: {}\n')
    assert invariants_check.check_triggers(root) == []
    write(root, '.github/workflows/bad.yml', 'on:\n  push:\n  workflow_dispatch:\njobs: {}\n')
    problems = invariants_check.check_triggers(root)
    assert len(problems) == 1 and 'bad.yml' in problems[0], problems


GOOD_COMPOSE = """\
services:
  mia:
    container_name: mia
    image: ${MIA_IMAGE:-ghcr.io/bubiapps-ltd/mia:1.2.3}
    user: "10001:10001"
    read_only: true
    tmpfs:
      - /tmp
    security_opt:
      - no-new-privileges:true
    cap_drop: [ALL]
    ulimits:
      nofile: {soft: 65536, hard: 65536}
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "5"
    ports:
      - "127.0.0.1:${MIA_PORT:-8790}:8790"
    environment:
      MIA_LOCAL_URL: http://127.0.0.1:${MIA_PORT:-8790}
    volumes:
      - mia-data:/data
    secrets:
      - mia_master_key
  caddy:
    image: caddy:2-alpine
    profiles: [public]
    read_only: true
    tmpfs:
      - /tmp
    security_opt:
      - no-new-privileges:true
    cap_drop: [ALL]
    cap_add: [NET_BIND_SERVICE]
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy-data:/data
volumes:
  mia-data: {}
  caddy-data: {}
secrets:
  mia_master_key:
    file: ./mia_master_key
"""
GOOD_CADDYFILE = """\
{$MIA_DOMAIN} {
\treverse_proxy mia:8790
}
"""
GOOD_DOCKERFILE = 'FROM python:3.13-slim AS build\nRUN true\nFROM python:3.13-slim\nUSER 10001:10001\nEXPOSE 8790\n'


def _mia(old, new):
    """GOOD_COMPOSE with one change inside the `mia` service only."""
    at = GOOD_COMPOSE.index('  caddy:')
    return GOOD_COMPOSE[:at].replace(old, new) + GOOD_COMPOSE[at:]


def test_container(root):
    # S-07: the clean compose file and Dockerfile pass; each single deviation is reported.
    write(root, 'deploy/compose.yaml', GOOD_COMPOSE)
    write(root, 'deploy/Caddyfile', GOOD_CADDYFILE)
    write(root, 'Dockerfile', GOOD_DOCKERFILE)
    write(root, 'backend/pyproject.toml', '[project]\nname = "mia"\nversion = "1.2.3"\n')
    assert container_check.check(root) == [], container_check.check(root)
    pinned = '${MIA_IMAGE:-ghcr.io/bubiapps-ltd/mia:1.2.3}'
    bad = {
        # P21.07: the image default is the published image pinned to [project].version, never latest
        "mia:1.2.3 (got 'ghcr.io/bubiapps-ltd/mia:latest')": _mia(pinned, '${MIA_IMAGE:-ghcr.io/bubiapps-ltd/mia:latest}'),
        "mia:1.2.3 (got 'ghcr.io/bubiapps-ltd/mia')": _mia(pinned, '${MIA_IMAGE:-ghcr.io/bubiapps-ltd/mia}'),
        "mia:1.2.3 (got 'ghcr.io/bubiapps-ltd/mia:1.2.2')": _mia(pinned, '${MIA_IMAGE:-ghcr.io/bubiapps-ltd/mia:1.2.2}'),
        "image default must be ghcr.io/bubiapps-ltd/mia:1.2.3 (got 'mia:dev')": _mia(pinned, 'mia:dev'),
        'user': _mia('"10001:10001"', '"0"'),
        'read_only': _mia('read_only: true', 'read_only: false'),
        '/tmp': _mia('      - /tmp\n', '      - /run\n'),
        'no-new-privileges': _mia('no-new-privileges:true', 'seccomp:unconfined'),
        '127.0.0.1': _mia('"127.0.0.1:${MIA_PORT:-8790}:8790"', '"${MIA_PORT:-8790}:8790"'),
        # P20.03: `docker exec mia` needs the fixed name; MIA_LOCAL_URL follows the published host port
        'container_name must be mia': _mia('    container_name: mia\n', ''),
        'container_name must be': _mia('container_name: mia', 'container_name: mia-1'),
        'MIA_LOCAL_URL must be': _mia('"127.0.0.1:${MIA_PORT:-8790}:8790"', '"127.0.0.1:8791:8790"'),
        'MIA_LOCAL_URL must': _mia('    environment:\n      MIA_LOCAL_URL: http://127.0.0.1:${MIA_PORT:-8790}\n', ''),
        'mia_master_key': _mia('    secrets:\n      - mia_master_key\n', ''),
        'writable mount': _mia('      - mia-data:/data\n',
                                               '      - mia-data:/data\n      - ./x:/app\n'),
        'privileged': _mia('read_only: true', 'read_only: true\n    privileged: true'),
        # P11.29: the open-file limit is required, and a low one is refused
        'ulimits nofile': _mia('    ulimits:\n      nofile: {soft: 65536, hard: 65536}\n', ''),
        'nofile soft and hard': _mia('soft: 65536, hard: 65536', 'soft: 1024, hard: 65536'),
        # P11.48: container json-file log rotation is required
        'logging must configure': _mia(
            '    logging:\n      driver: json-file\n      options:\n        max-size: "10m"\n        max-file: "5"\n',
            '',
        ),
        'logging driver': _mia('driver: json-file', 'driver: local'),
        'max-size': _mia('        max-size: "10m"\n', ''),
        'max-file': _mia('        max-file: "5"\n', ''),
    }
    for needle, text in bad.items():
        write(root, 'deploy/compose.yaml', text)
        problems = container_check.check(root)
        assert len(problems) == 1 and needle in problems[0], (needle, problems)
    # P21.01: the key volume `mia-keys` at /keys replaces the secret; neither, or a key inside /data, fails.
    secret = '    secrets:\n      - mia_master_key\n'
    keys = _mia(secret, '').replace('      - mia-data:/data\n', '      - mia-data:/data\n      - mia-keys:/keys\n', 1)
    keys = keys.replace('volumes:\n  mia-data: {}\n', 'volumes:\n  mia-data: {}\n  mia-keys: {}\n')
    keys = keys.replace('secrets:\n  mia_master_key:\n    file: ./mia_master_key\n', '')
    write(root, 'deploy/compose.yaml', keys)
    assert container_check.check(root) == [], container_check.check(root)
    for needle, text in {
        'secret mia_master_key or the volume mia-keys': _mia(secret, ''),
        'must mount at /keys': keys.replace('mia-keys:/keys', 'mia-keys:/data/keys'),
        'inside /data': keys.replace('mia-keys:/keys', 'other-keys:/data/keys'),
        'mia-data must not': keys.replace('mia-keys:/keys', 'mia-data:/keys'),
        'MIA_MASTER_KEY_PATH': keys.replace('      MIA_LOCAL_URL:', '      MIA_MASTER_KEY_PATH: /data/k\n      MIA_LOCAL_URL:'),
        'volume mia-keys must be declared': keys.replace('  mia-keys: {}\n', ''),
    }.items():
        write(root, 'deploy/compose.yaml', text)
        problems = container_check.check(root)
        assert len(problems) == 1 and needle in problems[0], (needle, problems)
    # S-09 / U-06: the HTTPS proxy runs only under the `public` profile, locked down, away from the key and the
    # data volume; its Caddyfile serves the configured domain over HTTPS and proxies to mia:8790 only.
    write(root, 'deploy/compose.yaml', GOOD_COMPOSE)
    write(root, 'deploy/Caddyfile', GOOD_CADDYFILE)
    assert container_check.check(root) == [], container_check.check(root)
    caddy_at = GOOD_COMPOSE.index('  caddy:')
    head, tail = GOOD_COMPOSE[:caddy_at], GOOD_COMPOSE[caddy_at:]
    bad = {
        'profile `public`': head + tail.replace('    profiles: [public]\n', ''),
        'only under': head + tail.replace('profiles: [public]', 'profiles: [public, default]'),
        'caddy: read_only': head + tail.replace('read_only: true', 'read_only: false'),
        'caddy: security_opt': head + tail.replace('no-new-privileges:true', 'label:disable'),
        'caddy: cap_drop': head + tail.replace('cap_drop: [ALL]', 'cap_drop: [NET_RAW]'),
        'caddy: privileged': head + tail.replace('read_only: true', 'read_only: true\n    privileged: true'),
        'caddy: must not mount the secret': head + tail.replace('      - caddy-data:/data\n',
                                                          '      - caddy-data:/data\n    secrets:\n      - mia_master_key\n'),
        'caddy: must not mount mia-data': head + tail.replace('caddy-data:/data', 'mia-data:/data'),
        'profiles: the default': GOOD_COMPOSE.replace('    user: "10001:10001"\n', '    user: "10001:10001"\n    profiles: [x]\n', 1),
    }
    bad['extra: needs a profile'] = GOOD_COMPOSE.replace('volumes:\n  mia-data', '  extra:\n    image: redis\nvolumes:\n  mia-data', 1)
    for needle, text in bad.items():
        write(root, 'deploy/compose.yaml', text)
        problems = container_check.check(root)
        assert len(problems) == 1 and needle in problems[0], (needle, problems)
    write(root, 'deploy/compose.yaml', GOOD_COMPOSE)
    for needle, text in {
        'Caddyfile: missing': None,
        'reverse_proxy mia:8790': GOOD_CADDYFILE.replace('mia:8790', 'mia:8790 other:80'),
        '{$MIA_DOMAIN}': GOOD_CADDYFILE.replace('{$MIA_DOMAIN}', 'example.com'),
        'auto_https off': '{\n\tauto_https off\n}\n' + GOOD_CADDYFILE,
        'http:// site': GOOD_CADDYFILE.replace('{$MIA_DOMAIN}', 'http://{$MIA_DOMAIN}'),
    }.items():
        path = os.path.join(root, 'deploy', 'Caddyfile')
        if text is None:
            os.remove(path)
        else:
            write(root, 'deploy/Caddyfile', text)
        problems = container_check.check(root)
        assert len(problems) == 1 and needle in problems[0], (needle, problems)
    write(root, 'deploy/Caddyfile', GOOD_CADDYFILE)
    for needle, text in {'USER': GOOD_DOCKERFILE.replace('USER 10001:10001', 'USER root'),
                         'multi-stage': 'FROM python:3.13-slim\nUSER 10001\nEXPOSE 8790\n',
                         'EXPOSE': GOOD_DOCKERFILE.replace('EXPOSE 8790', 'EXPOSE 80')}.items():
        write(root, 'Dockerfile', text)
        problems = container_check.check(root)
        assert len(problems) == 1 and needle in problems[0], (needle, problems)


def test_image_size(_root):
    limit = image_size.LIMIT_BYTES
    assert limit == 600 * 1000 * 1000  # ADR-0028
    assert image_size.verdict(limit - 1) is None
    assert 'exceeds' in image_size.verdict(limit)
    assert 'exceeds' in image_size.verdict(limit + 1)
    assert image_size.parse_human('234MB') == 234_000_000
    assert image_size.parse_human('1.2GB') == 1_200_000_000
    assert image_size.parse_human('512kB') == 512_000
    try:
        image_size.parse_human('N/A')
    except ValueError:
        pass
    else:
        raise AssertionError('parse_human accepted N/A')


REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
SMOKE = os.path.join(REPO, 'infra', 'smoke', 'run.sh')
# A stand-in for the docker CLI: it logs every call and fails the step named in FAKE_FAIL.
FAKE_DOCKER = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
case " $* " in
  *" info "*) [ "$FAKE_FAIL" = info ] && exit 1; exit 0 ;;
  *" up "*) [ "$FAKE_FAIL" = up ] && exit 1; exit 0 ;;
  *" port "*) echo "127.0.0.1:$FAKE_PORT"; exit 0 ;;
  *"{{range .Mounts}}"*) echo "anonvol1 anonvol2 "; exit 0 ;;
  *" volume inspect "*) [ "$FAKE_FAIL" = tryvol ] && exit 0; exit 1 ;;
  *" container inspect "*) exit 1 ;;
  *" inspect "*) [ "$FAKE_FAIL" = oneline ] && { echo unhealthy; exit 0; }; echo healthy; exit 0 ;;
  *" logs "*) [ "$FAKE_FAIL" = trybanner ] && exit 0
              echo 'Then tell your agent: "Set up MIA with the demo data."'; exit 0 ;;
  *" run "*) [ "$FAKE_FAIL" = run ] && exit 125
             case " $* " in *" --rm "*) [ "$FAKE_FAIL" = tryrun ] && exit 125 ;; esac
             echo "0123456789ab"; exit 0 ;;
  *" exec "*) [ "$FAKE_FAIL" = exec ] && { echo "runtime FAIL: / is writable"; exit 1; }
    case " $* " in
      *" doctor --json "*) n=$(cat "$FAKE_LOG.n" 2>/dev/null || echo 0); echo $((n + 1)) > "$FAKE_LOG.n"
                           id=mk_00112233445566aa
                           [ "$FAKE_FAIL" = keyid ] && [ "$n" -gt 0 ] && id=mk_ffeeddccbbaa9988
                           printf '{"checks": [{"name": "master key", "status": "warn", "detail": "key %s from the key volume /keys/mia_master_key"}]}\n' "$id"
                           exit 1 ;;
      *" agent-header "*) [ "$FAKE_FAIL" = header ] && { echo "MIA is starting" >&2; exit 2; }
                          echo '{"Authorization": "Bearer mia_fake_helper_token_0123"}'; exit 0 ;;
      *" setup-token "*) [ "$FAKE_FAIL" = setup ] && { echo "no state.sqlite" >&2; exit 1; }
                         echo "MIA setup token: mia_setup_fake_code"; exit 0 ;;
      *" mcp-token "*) [ "$FAKE_FAIL" = token ] && { echo "token id: x"; exit 0; }
                       printf 'token (shown once, only its hash is stored):\nmia_fake_token\n'; exit 0 ;;
      *"MIA_SMOKE_TOKEN"*) [ "$FAKE_FAIL" = mcp ] && { echo "read tools FAIL: sql_query"; exit 1; }
                           echo "read tools ok: 10 tools"; exit 0 ;;
      *" mia doctor "*) [ "$FAKE_FAIL" = disk ] && { echo "[warn] disk: 9 GiB free; missing folders: repos"; exit 0; }
                        echo "[  ok] disk: 9 GiB free"
                        # P21.09: the compose stack's key comes from the file secret; keysrc names the key volume.
                        src="secret file /run/secrets/mia_master_key"
                        [ "$FAKE_FAIL" = keysrc ] && src="key volume /keys/mia_master_key"
                        echo "[warn] master key: key mk_00112233445566aa from the $src; stored credentials not checked"
                        exit 0 ;;
    esac
    echo "runtime ok"; exit 0 ;;
esac
exit 0
"""

# A stand-in for pnpm (the wizard E2E, P2.11): logs the call with the base URL and fails the run when FAKE_FAIL=e2e.
FAKE_PNPM = """#!/usr/bin/env bash
echo "pnpm $* base=${MIA_E2E_BASE_URL:-}" >> "$FAKE_LOG"
case " $* " in
  *" playwright test "*) [ -d "${TMPDIR:-/tmp}/" ] && echo "browser tmpdir ${TMPDIR:-/tmp}" >> "$FAKE_LOG"
                         [ -n "${MIA_E2E_SETUP_CODE:-}" ] && echo "setup code ${MIA_E2E_SETUP_CODE}" >> "$FAKE_LOG"
                         [ "$FAKE_FAIL" = e2e ] && { echo "1 failed: wizard"; exit 1; }; echo "1 passed" ;;
esac
exit 0
"""

# A stand-in for uv (P22 review r2): verify:smoke ends with the slow scenario on the real demo load, about 60 s on
# the host; the harness test only checks that it runs and that its measured seconds reach the report.
FAKE_UV = """#!/usr/bin/env bash
echo "uv $*" >> "$FAKE_LOG"
[ "$FAKE_FAIL" = scn ] && { echo "1 failed"; exit 1; }
echo "scn_time_to_first_answer: real demo load, first answer after 37 s"; echo "1 passed"; exit 0
"""


class _Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        ok = self.path == '/healthz'
        body = b'{"status":"ok"}' if ok else b'{}'
        self.send_response(200 if ok else 404)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def _smoke(root, fail, port, **extra):
    write(root, 'bin/docker', FAKE_DOCKER)
    os.chmod(os.path.join(root, 'bin', 'docker'), 0o755)
    write(root, 'bin/pnpm', FAKE_PNPM)
    os.chmod(os.path.join(root, 'bin', 'pnpm'), 0o755)
    write(root, 'bin/uv', FAKE_UV)
    os.chmod(os.path.join(root, 'bin', 'uv'), 0o755)
    log = os.path.join(root, f'docker-{fail or "ok"}.log')
    env = dict(os.environ, PATH=os.path.join(root, 'bin') + os.pathsep + os.environ['PATH'],
               FAKE_LOG=log, FAKE_FAIL=fail, FAKE_PORT=str(port), MIA_SMOKE_HEALTH_TIMEOUT='3', **extra)
    r = subprocess.run(['bash', SMOKE], capture_output=True, text=True, env=env, timeout=60)
    calls = open(log, encoding='utf-8').read().splitlines() if os.path.exists(log) else []
    return r.returncode, r.stdout + r.stderr, calls


def test_smoke(root):
    # verify:smoke: per-worktree project name, health wait, checks, and `down -v` on every exit path.
    server = http.server.HTTPServer(('127.0.0.1', 0), _Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        code, out, calls = _smoke(root, '', port)
        assert code == 0 and 'verify:smoke PASS' in out, (code, out, calls)
        compose = [c for c in calls if c.startswith('compose ')]
        project = compose[0].split('-p ', 1)[1].split()[0]
        assert project.startswith('mia-smoke-') and len(project) > len('mia-smoke-'), project
        assert all(f'-p {project} ' in c for c in compose), compose
        assert any(' up ' in f' {c} ' for c in compose) and any(' exec ' in f' {c} ' for c in compose), compose
        assert ' down ' in f' {compose[-1]} ' and '-v' in compose[-1].split(), compose
        # J-01 (P3.14): a token is issued and the read tool check gets it.
        assert any('mcp-token create' in c for c in compose), compose
        assert any('MIA_SMOKE_TOKEN=mia_fake_token' in c for c in compose), compose
        assert 'read tools ok' in out, out
        # P2.11: Playwright drives the wizard against the container's published port; P13.01 then runs
        # the rendered-contrast project and P13.04 the app shell navigation against the same container.
        e2e = [c for c in calls if c.startswith('pnpm ') and ' playwright test ' in f' {c} ']
        assert e2e == [f'pnpm exec playwright test --project wizard base=http://127.0.0.1:{port}',
                       f'pnpm exec playwright test --project contrast base=http://127.0.0.1:{port}',
                       f'pnpm exec playwright test --project navigation base=http://127.0.0.1:{port}'], calls
        assert 'setup wizard completed' in out, out
        # P16.15: the wizard's step 2 gets the code `mia setup-token` printed in the container
        assert any(c.endswith(' mia setup-token') for c in compose), compose
        assert 'setup code mia_setup_fake_code' in calls, calls
        assert 'rendered contrast holds' in out, out
        assert 'app shell navigation works' in out, out
        # P14.29: doctor runs before `mia init`, so a compose start alone must give an OK disk check.
        doctor = [i for i, c in enumerate(calls) if c.endswith(' mia doctor')]
        init = [i for i, c in enumerate(calls) if c.endswith(' mia init')]
        assert doctor and init and doctor[0] < init[0], calls
        # P21.01: the one-line `docker run` with two named volumes starts healthy without a hand-made key;
        # after `docker rm -f` the same line reuses the key (the same key_id in `mia doctor --json`).
        runs = [c for c in calls if c.startswith('run ') and ' --rm ' not in c]
        assert len(runs) == 2 and runs[0] == runs[1], runs
        vols = [w for w in runs[0].split() if w.endswith(':/data') or w.endswith(':/keys')]
        assert [v.split(':')[1] for v in vols] == ['/data', '/keys'] and all(v.startswith(project) for v in vols), runs
        assert 'mia_master_key' not in runs[0] and '/run/secrets' not in runs[0], runs
        name = runs[0].split('--name ', 1)[1].split()[0]
        assert calls.index(f'rm -f {name}') > calls.index(runs[0]), calls
        assert sum(c == f'exec {name} mia doctor --json' for c in calls) == 2, calls
        assert 'same key mk_00112233445566aa' in out, out
        assert any(c.startswith('volume rm ') and all(v.split(':')[0] in c for v in vols) for c in calls), calls
        # P21.07: the throwaway demo line (`--rm`, anonymous /data and /keys, MIA_TRY=demo) starts healthy,
        # its banner suggests the demo sentence, `agent-header` prints one Authorization header, and after
        # `docker stop` the container and both anonymous volumes are gone.
        tries = [c for c in calls if c.startswith('run ') and ' --rm ' in c]
        assert len(tries) == 1, calls
        assert ' -v /data -v /keys -e MIA_TRY=demo ' in tries[0] and ':/data' not in tries[0], tries
        demo = tries[0].split('--name ', 1)[1].split()[0]
        assert demo.startswith(project) and demo != name, (demo, name)
        header = calls.index(f'exec {demo} agent-header')
        stop = calls.index(f'stop {demo}')
        assert calls.index(tries[0]) < header < stop, calls
        assert all(calls.index(f'volume inspect {v}') > stop for v in ('anonvol1', 'anonvol2')), calls
        assert 'throwaway demo' in out, out
        # P21.09: the compose stack takes its key from the file secret.
        assert 'compose master key from the file secret' in out, out
        # P22 review r2: the slow scenario (a real demo load, about 60 s) runs through a stand-in uv here, so
        # the harness test stays under its 60 s timeout on a loaded machine; the real run is verify:smoke's.
        assert 'uv run pytest -q -m slow --show-capture=no tests/scenarios/test_scn_time_to_first_answer.py' \
            in calls, calls
        assert 'first demo answer after 37 s (target 180 s)' in out, out
        for fail in ('up', 'exec', 'e2e', 'setup', 'token', 'mcp', 'disk', 'keysrc', 'run', 'oneline', 'keyid',
                     'tryrun', 'header', 'trybanner', 'tryvol', 'scn'):
            code, out, calls = _smoke(root, fail, port)
            assert code == 1 and 'verify:smoke FAIL' in out, (fail, code, out)
            last = [c for c in calls if c.startswith('compose ')][-1]
            assert ' down ' in f' {last} ' and '-v' in last.split(), (fail, calls)
            if fail in ('run', 'oneline', 'keyid'):  # the one-line container and its volumes go too
                assert any(c.startswith('volume rm ') for c in calls), (fail, calls)
            if fail in ('header', 'trybanner', 'tryvol'):  # the throwaway container goes with its volumes
                assert any(c.startswith('rm -f -v ') and c.endswith('-try') for c in calls), (fail, calls)
        # P11 review r1: Chromium binds $TMPDIR/org.chromium.Chromium.XXXXXX/SingletonSocket, and a socket path
        # holds at most 107 bytes; under a long TMPDIR (a deep worktree) Playwright gets a short one that is
        # removed afterwards.
        deep = os.path.join(root, 'd' * 90)
        os.makedirs(deep)
        code, out, calls = _smoke(root, '', port, TMPDIR=deep)
        assert code == 0 and 'verify:smoke PASS' in out, (code, out, calls)
        browser = [c.split(' ', 2)[2] for c in calls if c.startswith('browser tmpdir ')][-3:]  # this run's
        assert all(len(t.encode()) + len('/org.chromium.Chromium.XXXXXX/SingletonSocket') <= 107
                                         for t in browser), browser
        assert not any(os.path.lexists(t) for t in browser), browser
        # P11.65: the limit is in bytes. Under a UTF-8 locale a TMPDIR of two-byte letters is short in
        # characters but long in bytes, and it still gets the short link.
        wide = tempfile.mkdtemp(prefix='\u011f' * 30, dir='/tmp')
        try:
            run_tmp = wide + '/tmp.XXXXXXXXXX'
            assert len(run_tmp) + 46 <= 107 < len(run_tmp.encode()) + 46, run_tmp
            code, out, calls = _smoke(root, '', port, TMPDIR=wide, LC_ALL='C.UTF-8')
            assert code == 0 and 'verify:smoke PASS' in out, (code, out, calls)
            browser = [c.split(' ', 2)[2] for c in calls if c.startswith('browser tmpdir ')][-3:]
            assert len(browser) == 3 and all(
                len(t.encode()) + len('/org.chromium.Chromium.XXXXXX/SingletonSocket') <= 107
                for t in browser), browser
            assert not any(os.path.lexists(t) for t in browser), browser
        finally:
            shutil.rmtree(wide, ignore_errors=True)
        with socket.socket() as closed:  # bound but not listening: nothing answers /healthz
            closed.bind(('127.0.0.1', 0))
            code, out, _calls = _smoke(root, '', closed.getsockname()[1])
        assert code == 1 and 'healthz' in out, (code, out)
    finally:
        server.shutdown()
    code, out, calls = _smoke(root, 'info', port)
    assert code != 0 and 'NOT RUN' in out and not any(c.startswith('compose ') for c in calls), (code, out, calls)


VERIFY = os.path.join(REPO, 'infra', 'scripts', 'verify.sh')
# A stand-in for the gate entry point, uv and pnpm: it logs the start and end of every call with a timestamp,
# sleeps (longer for FAKE_SLOW) so steps overlap when they run side by side, fails the calls matching FAKE_FAIL
# and kills the lane shell that runs the calls matching FAKE_KILL. A call matching FAKE_EMPTY_RES leaves its step's
# result file empty, as a lane killed after it opened that file and before it wrote the line does, then kills the lane.
FAKE_STEP = """#!/usr/bin/env bash
label="$(basename "$0") $*"
echo "start|$label|$(date +%s.%N)" >> "$FAKE_LOG"
if [[ $label =~ $FAKE_SLOW ]]; then sleep 1.2; else sleep 0.2; fi
echo "end|$label|$(date +%s.%N)" >> "$FAKE_LOG"
echo "output of $label"
if [[ -n ${FAKE_KILL:-} && $label =~ $FAKE_KILL ]]; then kill -9 "$PPID"; fi
if [[ -n ${FAKE_EMPTY_RES:-} && $label =~ $FAKE_EMPTY_RES ]]; then
  out=$(readlink "/proc/$$/fd/1"); : >"${out%.log}.res"; kill -9 "$PPID"
fi
if [[ $label =~ $FAKE_FAIL ]]; then echo "boom $label"; exit 1; fi
"""
# The K1 steps a change to backend/mia/mcp/ and panel/package.json queues, in verify.sh's step order.
K1_ORDER = ['lang:check', 'spdx:check', 'panel install', 'deps:check', 'writes:guard', 'egress:test',
            'scn_oauth_remote_client', 'eval_agent_pack', 'mcp:budget', 'mcp:conformance', 'mcp:parity',
            'isolation:test', 'site:check', 'ruff', 'mypy', 'import-linter', 'panel lint', 'panel typecheck',
            'panel test', 'panel budget', 'pytest backend/tests/unit/test_x.py']
PANEL_LANE = ['pnpm install', 'gate deps:check', 'pnpm -s lint', 'pnpm -s typecheck', 'pnpm -s test', 'pnpm -s budget']


def _k1_repo(root):
    for rel in ('infra/scripts/gate', 'bin/uv', 'bin/pnpm'):
        write(root, rel, FAKE_STEP)
        os.chmod(os.path.join(root, rel), 0o755)
    shutil.copy(VERIFY, os.path.join(root, 'infra/scripts/verify.sh'))
    write(root, 'backend/pyproject.toml', '[project]\nname = "x"\n')
    write(root, 'backend/mia/mcp/tools.py', '"""Tools."""\n')
    write(root, 'panel/package.json', '{}\n')
    write(root, '.gitignore', 'calls-*.log\n')
    git = ['git', '-C', root, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false']
    subprocess.run(git + ['init', '-q'], check=True)
    subprocess.run(git + ['add', '-A'], check=True)
    subprocess.run(git + ['commit', '-qm', 'base'], check=True)
    write(root, 'backend/mia/mcp/tools.py', '"""Tools, changed."""\n')
    write(root, 'panel/package.json', '{"changed": true}\n')


def _k1(root, jobs, fail='^$', slow='^gate lang:check', **extra):
    log = os.path.join(root, f'calls-{jobs}-{len(fail)}-{len(extra)}.log')
    env = dict(os.environ, PATH=os.path.join(root, 'bin') + os.pathsep + os.environ['PATH'], FAKE_LOG=log,
               FAKE_FAIL=fail, FAKE_SLOW=slow, VERIFY_JOBS=str(jobs), **extra)
    r = subprocess.run(['bash', os.path.join(root, 'infra/scripts/verify.sh'), 'task', 'backend/tests/unit/test_x.py'],
                       capture_output=True, text=True, env=env, timeout=120)
    spans = {}
    for line in open(log, encoding='utf-8').read().splitlines():
        kind, label, at = line.split('|')
        spans.setdefault(label, {})[kind] = float(at)
    summary = [ln for ln in r.stdout.splitlines() if ln.split(' ', 1)[0] in ('PASS', 'FAIL', 'SKIP')]
    return r.returncode, r.stdout + r.stderr, summary, {k: (v['start'], v['end']) for k, v in spans.items()}


def _max_overlap(spans):
    """The most calls that were running at one moment."""
    return max(sum(1 for s, e in spans.values() if s < at < e) for at in [s + 1e-6 for s, _ in spans.values()])


def test_verify_task_lanes(root):
    # Owner decision 2026-12-11: K1 leaves perf:bench to K2 and runs its independent steps in parallel lanes,
    # at most VERIFY_JOBS at a time; the summary keeps the step order, whatever the finish order.
    _k1_repo(root)
    code, out, summary, spans = _k1(root, 4)
    assert code == 0, out
    assert [ln.rsplit(' (', 1)[0] for ln in summary] == [f'PASS {n}' for n in K1_ORDER], summary
    assert all(re.fullmatch(r'PASS .+ \(\d+s\)', ln) for ln in summary), summary
    assert not any('perf' in label for label in spans), sorted(spans)
    assert 1 < _max_overlap(spans) <= 4, spans  # side by side, never more than VERIFY_JOBS
    # lang:check sleeps longest, so it finished after later steps and still heads the summary.
    lang = next(v for k, v in spans.items() if k.startswith('gate lang:check'))
    assert any(e < lang[1] for k, (_, e) in spans.items() if k.startswith('gate mcp:')), spans
    # Steps that share panel/node_modules run one after the other in step order.
    panel = [next(v for k, v in spans.items() if k.startswith(p)) for p in PANEL_LANE]
    assert all(a[1] <= b[0] for a, b in zip(panel, panel[1:])), panel
    # VERIFY_JOBS=1 is the old serial run with the same summary; the cap is 6 even when more are asked.
    _code, _out, serial, spans = _k1(root, 1)
    assert [ln.rsplit(' (', 1)[0] for ln in serial] == [ln.rsplit(' (', 1)[0] for ln in summary], serial
    assert _max_overlap(spans) == 1, spans
    _code, _out, _summary, spans = _k1(root, 50)
    assert 1 < _max_overlap(spans) <= 6, spans
    # A failing step fails the run, prints its log tail before the summary, and the rest of its lane still runs.
    code, out, summary, _spans = _k1(root, 4, fail='^gate mcp:conformance|^pnpm -s lint')
    assert code == 1, out
    assert [ln.split(' ', 1)[0] for ln in summary] == [
        'FAIL' if n in ('mcp:conformance', 'panel lint') else 'PASS' for n in K1_ORDER], summary
    tail = out.index('── mcp:conformance (last 40 lines) ──')
    assert 'boom gate mcp:conformance' in out[tail:] and tail < out.index(summary[0]), out
    assert out.index('── mcp:conformance') < out.index('── panel lint'), out


# What macOS's system Bash 3.2 lacks, as it reports it: associative arrays and `wait -n` (bash 4.0, 4.3). A
# non-interactive bash sources BASH_ENV first, so these functions stand in for the builtins in verify.sh.
BASH32_SHIM = """declare() { case " $* " in *" -A "*|*" -"[a-zA-Z]*A*) echo "bash: declare: -A: invalid option" >&2; return 2;; esac
  builtin declare "$@"; }
typeset() { declare "$@"; }
wait() { case " $* " in *" -n "*|*" -f "*|*" -p "*) echo "bash: wait: ${1}: invalid option" >&2; return 2;; esac
  builtin wait "$@"; }
"""
# Constructs bash 3.2 does not parse or run (bash 4.0 to 5.x); verify.sh must not use them.
BASH4_ONLY = [r'\bdeclare\s+-[a-zA-Z]*[An]', r'\blocal\s+-[a-zA-Z]*[An]', r'\btypeset\s+-[a-zA-Z]*[An]',
              r'\bwait\s+-[a-zA-Z]*[nfp]', r'\b(mapfile|readarray|coproc)\b', r'\$\{[^}]*(\^\^?|,,?)\}', r'\|&',
              r'&>>', r';;&', r'\$\{[^}]*\[-1\]\}', r'\$EPOCH(REAL)?SECONDS', r'\$\{[^}]*@[QEPAaUuLK]\}']


def test_verify_task_bash32(root):
    # P17 review round 2 (P17F-r1-P17-06): K1 runs under macOS's stock Bash 3.2, which has neither `declare -A`
    # nor `wait -n`; the lanes, their cap and the summary in step order stay the same.
    code = '\n'.join(ln.split(' #', 1)[0] for ln in open(VERIFY, encoding='utf-8').read().splitlines()
                     if not ln.lstrip().startswith('#'))
    found = [p for p in BASH4_ONLY if re.search(p, code)]
    assert not found, found
    _k1_repo(root)
    write(root, 'bash32.sh', BASH32_SHIM)
    shim = os.path.join(root, 'bash32.sh')
    for jobs in (4, 1):
        code, out, summary, spans = _k1(root, jobs, BASH_ENV=shim)
        assert code == 0, out
        assert 'invalid option' not in out, out
        assert [ln.rsplit(' (', 1)[0] for ln in summary] == [f'PASS {n}' for n in K1_ORDER], summary
        assert (1 < _max_overlap(spans) <= 4) if jobs == 4 else _max_overlap(spans) == 1, spans
        panel = [next(v for k, v in spans.items() if k.startswith(p)) for p in PANEL_LANE]
        assert all(a[1] <= b[0] for a, b in zip(panel, panel[1:])), panel
    code, out, summary, _spans = _k1(root, 4, fail='^gate mcp:conformance', BASH_ENV=shim)
    assert code == 1 and 'invalid option' not in out, out
    assert [ln.split(' ', 1)[0] for ln in summary] == [
        'FAIL' if n == 'mcp:conformance' else 'PASS' for n in K1_ORDER], summary


def test_verify_task_dead_lane(root):
    # P17 review r2 (P17F-r2-gate-lane-exit): a lane's worker shell killed before it writes its end marker
    # must not keep its slot: with VERIFY_JOBS=1 the next lanes still run, the run ends and the step of the
    # dead lane is reported as not finished.
    _k1_repo(root)
    code, out, summary, _spans = _k1(root, 1, FAKE_KILL='^gate mcp:conformance')
    assert code == 1, out
    assert [ln.rsplit(' (', 1)[0] if not ln.endswith('(did not finish)') else ln for ln in summary] == [
        'FAIL mcp:conformance (did not finish)' if n == 'mcp:conformance' else f'PASS {n}' for n in K1_ORDER
    ], summary



def test_verify_task_demo_names(root):
    # P22 root cause (P22-K2): tests and fixtures that spelled the demo app names (P22.07, P22.08) passed K1, which
    # ran only the task's own test files, and turned K2 red at test_demo_identity.py's caller guard. A change under
    # the guard's caller roots, or to the name constants, queues that guard in K1; other changes do not (K1_ORDER).
    _k1_repo(root)
    for rel in ('backend/tests/eval/fixtures/story-notes/decisions.md', 'backend/mia/demo/identity.py',
                'panel/src/setup/wizard.test.tsx', 'panel/e2e/a.spec.ts', 'infra/smoke/a.py'):
        write(root, rel, 'x\n')
        code, out, summary, spans = _k1(root, 4)
        os.remove(os.path.join(root, rel))
        assert code == 0, out
        assert 'PASS demo:names' in [ln.rsplit(' (', 1)[0] for ln in summary], (rel, summary)
        assert any('pytest' in k and 'tests/unit/test_demo_identity.py' in k for k in spans), (rel, sorted(spans))
    write(root, 'backend/tests/unit/test_x.py', 'x\n')
    code, out, summary, _spans = _k1(root, 4, fail='test_demo_identity')
    assert code == 1 and 'FAIL demo:names' in [ln.rsplit(' (', 1)[0] for ln in summary], summary

def test_verify_task_panel_target(root):
    # P24.76 (P24 review): `verify:task panel` passed `panel` to the backend pytest, which ended "file or directory
    # not found: panel", so the panel checks had no K1 receipt. The target `panel` (or `panel/`) queues the panel
    # steps (install, lint, typecheck, test, budget) even when no panel file changed, and is not a pytest target.
    _k1_repo(root)
    subprocess.run(['git', '-C', root, 'checkout', '-q', '--', 'panel/package.json'], check=True)
    for target in ('panel', 'panel/'):
        log = os.path.join(root, f'calls-panel-{len(target)}.log')
        env = dict(os.environ, PATH=os.path.join(root, 'bin') + os.pathsep + os.environ['PATH'], FAKE_LOG=log,
                   FAKE_FAIL='^$', FAKE_SLOW='^$', VERIFY_JOBS='4')
        r = subprocess.run(['bash', os.path.join(root, 'infra/scripts/verify.sh'), 'task', target,
                            'backend/tests/unit/test_x.py'], capture_output=True, text=True, env=env, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        names = [ln.rsplit(' (', 1)[0] for ln in r.stdout.splitlines() if ln.split(' ', 1)[0] in ('PASS', 'FAIL', 'SKIP')]
        for step in ('panel install', 'panel lint', 'panel typecheck', 'panel test', 'panel budget'):
            assert f'PASS {step}' in names, (target, names)
        assert 'PASS pytest backend/tests/unit/test_x.py' in names, (target, names)
        assert not any('pytest' in n and 'panel' in n for n in names), (target, names)
    # Without the target an unchanged panel queues no panel step.
    _code, out, summary, _spans = _k1(root, 4)
    assert not any(ln.startswith('PASS panel') for ln in summary), summary


# An `echo` that writes multi-line text as two writes with a pause between them, as a loaded machine can: a reader
# that stops at the first line (`grep -q`) has exited by the second write, which then dies of SIGPIPE.
SPLIT_ECHO_SHIM = """echo() { local s="$*"
  case $s in *$'\\n'*) builtin printf '%s\\n' "${s%%$'\\n'*}"; sleep 0.3; builtin printf '%s\\n' "${s#*$'\\n'}" ;;
    *) builtin echo "$@" ;; esac; }
"""


def test_verify_task_changed_list_sigpipe(root):
    # P15 review r2 (P15-K2): under `set -o pipefail`, `echo "$changed" | grep -q PATTERN` fails when grep matches
    # the first changed path and exits before echo has written the rest; the step was then silently not queued
    # (mcp:budget missing from the K1 summary on a loaded machine). Every step the changed paths queue still runs.
    _k1_repo(root)
    write(root, 'split-echo.sh', SPLIT_ECHO_SHIM)
    code, out, summary, _spans = _k1(root, 4, BASH_ENV=os.path.join(root, 'split-echo.sh'))
    assert code == 0, out
    assert [ln.rsplit(' (', 1)[0] for ln in summary] == [f'PASS {n}' for n in K1_ORDER], summary


def test_verify_task_empty_result(root):
    # P17.41 (P17 review r3): a lane killed after it opened a step's result file and before it wrote the line
    # leaves an empty file; that step must be reported as not finished and fail the run, not read as no failure.
    _k1_repo(root)
    code, out, summary, _spans = _k1(root, 1, FAKE_EMPTY_RES='^gate mcp:conformance')
    assert code == 1, out
    assert [ln.rsplit(' (', 1)[0] if not ln.endswith('(did not finish)') else ln for ln in summary] == [
        'FAIL mcp:conformance (did not finish)' if n == 'mcp:conformance' else f'PASS {n}' for n in K1_ORDER
    ], summary
    assert '' not in out.splitlines()[-len(K1_ORDER):], out


# The K2 steps of a repo with backend/ and panel/ (no Dockerfile), in verify.sh's step order; perf runs last.
K2_ORDER = ['docs:check', 'blueprint:check', 'invariants:check', 'gates:test', 'catalog:check', 'instructions:lint',
            'deprecations:check', 'ruff', 'mypy', 'import-linter', 'writes:guard', 'sandbox:test', 'secrets:test',
            'egress:test', 'ssrf:test', 'oauth:test', 'replacement:test', 'erasure:test', 'writes:recovery',
            'mcp:budget', 'mcp:conformance', 'mcp:parity', 'isolation:test', 'memory:budget', 'connector:contract',
            'warehouse:rebuild', 'migrations:test', 'panel:security', 'repo:test', 'pytest', 'panel install',
            'panel lint', 'panel typecheck', 'panel test', 'panel budget', 'site:check', 'media:check', 'readme:truth',
            'deps:check', 'pytest perf']


def _k2(root, jobs, fail='^$', slow='^uv run pytest -q -n', part=''):
    log = os.path.join(root, f'k2-calls-{jobs}-{len(fail)}{part}.log')
    open(log, 'w', encoding='utf-8').close()
    env = dict(os.environ, PATH=os.path.join(root, 'bin') + os.pathsep + os.environ['PATH'], FAKE_LOG=log,
               FAKE_FAIL=fail, FAKE_SLOW=slow, VERIFY_JOBS=str(jobs), VERIFY_PART=part)
    r = subprocess.run(['bash', os.path.join(root, 'infra/scripts/verify.sh'), 'batch'],
                       capture_output=True, text=True, env=env, timeout=180)
    spans = {}
    for line in open(log, encoding='utf-8').read().splitlines():
        kind, label, at = line.split('|')
        spans.setdefault(label, {})[kind] = float(at)
    summary = [ln for ln in r.stdout.splitlines() if ln.split(' ', 1)[0] in ('PASS', 'FAIL', 'SKIP')]
    return r.returncode, r.stdout + r.stderr, summary, {k: (v['start'], v['end']) for k, v in spans.items()}


def test_verify_batch_lanes(root):
    # Owner decision 2026-12-12: K2 runs in the K1 lanes too (it took ~44-50 minutes one step at a time). perf:bench
    # times need a quiet machine, so `pytest perf` runs alone after every lane; the backend suite leaves
    # tests/gates to the named gate steps, so each gate test runs once, and hands tests to workers one by one.
    _k1_repo(root)
    write(root, 'bin/docker', '#!/usr/bin/env bash\nexit 1\n')  # no daemon: no image:size step either way
    os.chmod(os.path.join(root, 'bin/docker'), 0o755)
    code, out, summary, spans = _k2(root, 4)
    assert code == 0, out
    assert [ln.rsplit(' (', 1)[0] for ln in summary] == [f'PASS {n}' for n in K2_ORDER], summary
    assert 1 < _max_overlap(spans) <= 4, spans
    suite = [k for k in spans if k.startswith('uv run pytest -q -n')]
    assert len(suite) == 1 and '--dist loadgroup' in suite[0], sorted(spans)
    assert '--ignore=tests/perf' in suite[0] and '--ignore=tests/gates' in suite[0], sorted(spans)
    perf = [v for k, v in spans.items() if k.startswith('uv run pytest -q tests/perf')]
    assert len(perf) == 1, sorted(spans)
    assert all(e <= perf[0][0] for k, (_, e) in spans.items() if not k.startswith('uv run pytest -q tests/perf')), spans
    # The panel lane keeps K2's step order: install, the panel steps, then deps:check.
    lane = ['pnpm install', 'pnpm -s lint', 'pnpm -s typecheck', 'pnpm -s test', 'pnpm -s budget', 'gate deps:check']
    panel = [next(v for k, v in spans.items() if k.startswith(p)) for p in lane]
    assert all(a[1] <= b[0] for a, b in zip(panel, panel[1:])), panel
    # VERIFY_JOBS=1 is the serial run with the same summary.
    _code, _out, serial, spans = _k2(root, 1)
    assert [ln.rsplit(' (', 1)[0] for ln in serial] == [ln.rsplit(' (', 1)[0] for ln in summary], serial
    assert _max_overlap(spans) == 1, spans
    # A failing lane step fails the run; the other lanes and the perf run still run and report.
    code, out, summary, spans = _k2(root, 4, fail='^gate mcp:parity')
    assert code == 1, out
    assert [ln.split(' ', 1)[0] for ln in summary] == ['FAIL' if n == 'mcp:parity' else 'PASS' for n in K2_ORDER], summary
    assert 'boom gate mcp:parity' in out[out.index('── mcp:parity (last 40 lines) ──'):], out


def test_verify_batch_parts_cover_every_step_once(root):
    # ADR-0066: CI runs K2 in parts on several machines; together they run each step once (pytest in every shard).
    _k1_repo(root)
    write(root, 'bin/docker', '#!/usr/bin/env bash\nexit 1\n')
    os.chmod(os.path.join(root, 'bin/docker'), 0o755)
    parts = re.search(r'^VERIFY_PARTS="([^"]+)"$', open(VERIFY, encoding='utf-8').read(), re.M)[1].split()
    ran = []
    for part in parts:
        code, out, summary, _spans = _k2(root, 4, slow='^$', part=part)
        assert code == 0 and summary, (part, out)
        ran += [ln.rsplit(' (', 1)[0].removeprefix('PASS ') for ln in summary]
    shards = sum(p.startswith('pytest-') for p in parts)
    assert ran.count('pytest') == shards, ran
    assert sorted(set(ran)) == sorted(K2_ORDER) and len(ran) == len(K2_ORDER) + shards - 1, ran


def main():
    for test in (test_lang, test_lang_panel_ui, test_spdx, test_metrics_guard, test_blueprint, test_links,
                 test_commands, test_triggers,
                 test_container, test_image_size, test_smoke, test_verify_task_lanes, test_verify_task_bash32,
                 test_verify_task_dead_lane, test_verify_task_changed_list_sigpipe, test_verify_task_empty_result,
                 test_verify_task_demo_names, test_verify_task_panel_target,
                 test_verify_batch_lanes, test_verify_batch_parts_cover_every_step_once):
        with tempfile.TemporaryDirectory() as root:
            test(root)
    print('gate tests passed')


if __name__ == '__main__':
    main()
