#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P12.03: deploy/install.sh, the one-command installer of docs/operations/deployment.md.

It runs the real script under POSIX `sh` (it is piped from curl) with a fake `docker` on PATH and the compose
file fetched from this checkout over file://. Checks: it stops with a clear message without Docker, without a
reachable daemon or without Compose v2; it creates the install folder, a 32-byte master key with mode 0400,
the compose file and Caddyfile identical to deploy/; it pulls the image, hands the key to uid 10001, starts
the stack with --wait and prints the panel URL with the published port (MIA_PORT, P20.09; P20.17: the port compose
publishes, the script parses no `.env`); a second run keeps the existing key; it stays short and
shellcheck-clean; the README and the deployment doc point at it.
P21.07 changes the end: the image is pinned to the pyproject version; with 8790 taken it picks the next free loopback port and passes it
as MIA_PORT (compose derives MIA_LOCAL_URL from it); it ends with the first-start banner read from
`docker logs mia` (P21.02). P21.09: the key stays the compose file secret as before P21 (the key volume is the
one-line `docker run` path), the script writes no compose override and names only compose.yaml. Run: python3 this
file"""
import json
import re
import os
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
SCRIPT = os.path.join(REPO, 'deploy', 'install.sh')

FAKE_DOCKER = r'''#!/bin/sh
echo "$*" >> "$FAKE_DOCKER_LOG"
case "$1" in
  info) [ "${FAKE_NO_DAEMON:-}" = 1 ] && exit 1; exit 0 ;;
  compose)
    if [ "$2" = version ]; then [ "${FAKE_NO_COMPOSE:-}" = 1 ] && exit 1; echo "Docker Compose version v2.40.0"; fi
    case " $* " in *" config "*)
      # The real Compose when the test found one (it resolves the port and the secret path from the environment
      # and .env as a start does, P21 review r2, P20.17); else MIA_PORT and MIA_MASTER_KEY_FILE of the environment,
      # the path printed with a literal $ as $$ as compose prints it (P21 root cause). The published port is kept
      # for `up` and `logs` (a start publishes what config resolved).
      out="$FAKE_DOCKER_LOG.cfg"
      if [ -n "${REAL_DOCKER:-}" ]; then "$REAL_DOCKER" "$@" >"$out" || exit $?
      else
        k=${MIA_MASTER_KEY_FILE:-./mia_master_key}; case $k in /*) ;; *) k="$3/${k#./}" ;; esac
        k=$(printf '%s\n' "$k" | awk '{gsub(/[$]/, "$$"); print}')
        p=${MIA_PORT:-$(sed -n 's/^MIA_PORT=//p' "$3/.env" 2>/dev/null | tail -n 1)}
        printf 'services:\n  mia:\n    ports:\n      - mode: ingress\n        published: "%s"\nsecrets:\n  mia_master_key:\n    file: %s\n' \
          "${p:-8790}" "$k" >"$out"
      fi
      awk '/^ +published: /{gsub(/[^0-9]/, ""); print; exit}' "$out" >"$FAKE_DOCKER_LOG.port"; cat "$out"; exit 0 ;; esac
    case " $* " in *" up "*) echo "env MIA_PORT=$(cat "$FAKE_DOCKER_LOG.port") MIA_IMAGE=${MIA_IMAGE:-}" >> "$FAKE_DOCKER_LOG" ;; esac
    exit 0 ;;
  container) [ "$2" = inspect ] && [ "${FAKE_EXISTS:-}" != 1 ] && exit 1; exit 0 ;;
  logs)
    # The container log as MIA writes it: other records, an older banner of an earlier start, then the
    # banner of this start (one multi-line record of the logger mia.banner, P21.02). MIA_LOCAL_URL follows
    # the published port as in deploy/compose.yaml.
    [ "${FAKE_NO_BANNER:-}" = 1 ] && { echo "2026-12-22T10:00:00.000Z INFO mia.app: started"; exit 0; }
    p=$(cat "$FAKE_DOCKER_LOG.port")
    printf '%s\n' "2026-12-22T09:00:00.000Z INFO mia.banner: MIA is running. Panel: http://127.0.0.1:7777" \
      "Named the container differently? Use that name in the lines above." \
      "2026-12-22T10:00:00.000Z INFO mia.app: started" \
      "2026-12-22T10:00:01.000Z INFO mia.banner: MIA is running. Panel: http://127.0.0.1:$p" \
      "Connect your agent (no token to copy):" \
      "Claude Code, run:" \
      "  claude mcp add-json mia '{\"type\": \"http\", \"url\": \"http://127.0.0.1:$p/mcp\", \"headersHelper\": \"docker exec mia agent-header\"}'" \
      "On a remote server? On your computer run: ssh -L $p:127.0.0.1:$p <server>" \
      "  then see docs/operations/remote-access.md." \
      "Named the container differently? Use that name in the lines above." \
      "2026-12-22T10:00:02.000Z INFO mia.sync: scheduler idle"
    exit 0 ;;
esac
exit 0
'''
# A stand-in for `nc -z 127.0.0.1 PORT`: the ports in FAKE_BUSY_PORTS are taken.
FAKE_NC = r'''#!/bin/sh
for p in ${FAKE_BUSY_PORTS:-}; do [ "$p" = "$3" ] && exit 0; done
exit 1
'''


def real_docker():
    """The real `docker` binary when it has Compose v2 (to resolve the secret path as compose does), else None."""
    real = shutil.which('docker')
    if real and subprocess.run([real, 'compose', 'version'], capture_output=True).returncode == 0:
        return real
    return None


REAL_DOCKER = real_docker()


def pyproject_version():
    text = open(os.path.join(REPO, 'backend', 'pyproject.toml'), encoding='utf-8').read()
    return re.search(r'^version = "([^"]+)"', text, flags=re.M).group(1)


def run(home, *, docker=True, env_extra=None, cwd=None):
    bindir = os.path.join(home, 'bin')
    os.makedirs(bindir, exist_ok=True)
    for tool in ('curl', 'head', 'chmod', 'mkdir', 'cat', 'mv', 'rm', 'dirname', 'wc', 'tr', 'id', 'cmp', 'awk',
                 'sleep', 'date', 'grep', 'sed', 'tail'):
        path = shutil.which(tool)
        if path and not os.path.exists(os.path.join(bindir, tool)):
            os.symlink(path, os.path.join(bindir, tool))
    fake = os.path.join(bindir, 'docker')
    if docker:
        with open(fake, 'w') as f:
            f.write(FAKE_DOCKER)
        os.chmod(fake, 0o755)
    elif os.path.exists(fake):
        os.remove(fake)
    with open(os.path.join(bindir, 'nc'), 'w') as f:
        f.write(FAKE_NC)
    os.chmod(os.path.join(bindir, 'nc'), 0o755)
    env = {'HOME': home, 'PATH': bindir, 'FAKE_DOCKER_LOG': os.path.join(home, 'docker.log'),
           'MIA_BASE_URL': 'file://' + os.path.join(REPO, 'deploy'), 'REAL_DOCKER': REAL_DOCKER or ''}
    env.update(env_extra or {})
    return subprocess.run(['/bin/sh', SCRIPT], env=env, capture_output=True, text=True, timeout=60, cwd=cwd)


def docker_calls(home):
    path = os.path.join(home, 'docker.log')
    return open(path).read().splitlines() if os.path.exists(path) else []


def test_refuses_without_docker_daemon_or_compose_v2():
    with tempfile.TemporaryDirectory() as home:
        r = run(home, docker=False)
        assert r.returncode != 0 and 'Docker' in r.stderr, (r.returncode, r.stderr)
        assert not os.path.exists(os.path.join(home, 'mia')), 'created the folder although Docker is missing'
    with tempfile.TemporaryDirectory() as home:
        r = run(home, env_extra={'FAKE_NO_DAEMON': '1'})
        assert r.returncode != 0 and 'daemon' in r.stderr, (r.returncode, r.stderr)
    with tempfile.TemporaryDirectory() as home:
        r = run(home, env_extra={'FAKE_NO_COMPOSE': '1'})
        assert r.returncode != 0 and 'Compose v2' in r.stderr, (r.returncode, r.stderr)
        assert not any(c.startswith('compose up') for c in docker_calls(home))


def test_installs_the_key_file_and_starts_without_an_override():
    """P21.09: the installer makes the key file the compose file secret mounts (32 bytes, 0400), hands it to
    uid 10001, writes no compose.override.yaml and names only compose.yaml in its compose calls."""
    with tempfile.TemporaryDirectory() as home:
        r = run(home)
        assert r.returncode == 0, r.stdout + r.stderr
        d = os.path.join(home, 'mia')
        key = os.path.join(d, 'mia_master_key')
        assert os.path.getsize(key) == 32, 'master key is not 32 bytes'
        assert stat.S_IMODE(os.stat(key).st_mode) == 0o400, oct(os.stat(key).st_mode)
        assert not os.path.exists(os.path.join(d, 'compose.override.yaml')), 'the installer wrote an override'
        for name in ('compose.yaml', 'Caddyfile'):
            want = open(os.path.join(REPO, 'deploy', name), 'rb').read()
            assert open(os.path.join(d, name), 'rb').read() == want, f'{name} differs from deploy/{name}'
        calls = docker_calls(home)
        pull = next(i for i, c in enumerate(calls) if c.startswith('compose') and ' pull' in c)
        chown = next(i for i, c in enumerate(calls) if c.startswith('run ') and '--entrypoint chown' in c
                     and c.endswith('10001:10001 /install/mia_master_key'))
        up = next(i for i, c in enumerate(calls) if c.startswith('compose') and ' up ' in c + ' ')
        logs = next(i for i, c in enumerate(calls) if re.fullmatch(r'logs --since \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ mia', c))
        assert pull < chown < up < logs, calls
        assert '--wait' in calls[up] and '--no-build' in calls[up] and '-d' in calls[up].split(), calls[up]
        assert calls[up].startswith(f'compose --project-directory {d} -f {d}/compose.yaml up '), calls[up]
        assert 'override' not in ' '.join(calls), calls
        assert 'http://127.0.0.1:8790' in r.stdout, r.stdout
        assert key in r.stdout and 'back up' in r.stdout.lower(), 'no backup hint naming the key file'


def test_pins_the_image_to_the_pyproject_version():
    version = pyproject_version()
    text = open(SCRIPT, encoding='utf-8').read()
    assert f'ghcr.io/bubiapps-ltd/mia:{version}' in text, 'install.sh does not pin the pyproject version'
    assert 'latest' not in text, 'install.sh names latest'
    with tempfile.TemporaryDirectory() as home:
        r = run(home)
        assert r.returncode == 0, r.stdout + r.stderr
        env = [c for c in docker_calls(home) if c.startswith('env ')]
        assert env == [f'env MIA_PORT=8790 MIA_IMAGE=ghcr.io/bubiapps-ltd/mia:{version}'], env
        assert f'pulling ghcr.io/bubiapps-ltd/mia:{version}' in r.stdout, r.stdout


def test_prints_the_banner_it_read_from_docker_logs():
    """P21.02/P21.07: the end of the run is MIA's own first-start banner of this start, without log prefixes;
    with no banner in the log (setup already complete) it falls back to the panel URL and the tunnel."""
    with tempfile.TemporaryDirectory() as home:
        r = run(home)
        assert r.returncode == 0, r.stdout + r.stderr
        out = r.stdout
        assert 'MIA is running. Panel: http://127.0.0.1:8790\n' in out, out
        assert 'Connect your agent (no token to copy):' in out, out
        assert '"headersHelper": "docker exec mia agent-header"' in out, out
        assert 'ssh -L 8790:127.0.0.1:8790 <server>' in out, out
        assert 'mia.banner' not in out and 'INFO' not in out and 'scheduler idle' not in out, out
        assert '7777' not in out, 'printed the banner of an earlier start'
        assert out.count('Named the container differently?') == 1, out
    with tempfile.TemporaryDirectory() as home:
        r = run(home, env_extra={'FAKE_NO_BANNER': '1'})
        assert r.returncode == 0, r.stdout + r.stderr
        assert 'http://127.0.0.1:8790' in r.stdout and 'ssh -L 8790:127.0.0.1:8790' in r.stdout, r.stdout
        assert 'Connect your agent' not in r.stdout, r.stdout


def test_picks_the_next_free_port_when_8790_is_taken():
    """P21.07: no port given and 8790 taken -> the next free loopback port, passed as MIA_PORT (compose derives
    MIA_LOCAL_URL from it) and saved in .env so a re-run keeps it; a given port or an existing `mia` container
    is never moved."""
    with tempfile.TemporaryDirectory() as home:
        r = run(home, env_extra={'FAKE_BUSY_PORTS': '8790 8791'})
        assert r.returncode == 0, r.stdout + r.stderr
        env = [c for c in docker_calls(home) if c.startswith('env ')]
        assert len(env) == 1 and env[0].startswith('env MIA_PORT=8792 '), env
        assert 'MIA is running. Panel: http://127.0.0.1:8792' in r.stdout, r.stdout
        assert 'ssh -L 8792:127.0.0.1:8792' in r.stdout, r.stdout
        dotenv = open(os.path.join(home, 'mia', '.env')).read()
        assert re.search(r'^MIA_PORT=8792$', dotenv, flags=re.M), dotenv
        # The re-run: MIA itself now holds 8792 and the container exists; the saved port stays.
        os.remove(os.path.join(home, 'docker.log'))
        r = run(home, env_extra={'FAKE_BUSY_PORTS': '8790 8791 8792', 'FAKE_EXISTS': '1'})
        assert r.returncode == 0, r.stdout + r.stderr
        env = [c for c in docker_calls(home) if c.startswith('env ')]
        assert len(env) == 1 and env[0].startswith('env MIA_PORT=8792 '), env
        assert open(os.path.join(home, 'mia', '.env')).read() == dotenv, 'the re-run changed .env'
    with tempfile.TemporaryDirectory() as home:  # an existing container on 8790 without .env keeps 8790
        r = run(home, env_extra={'FAKE_BUSY_PORTS': '8790', 'FAKE_EXISTS': '1'})
        assert r.returncode == 0, r.stdout + r.stderr
        assert [c for c in docker_calls(home) if c.startswith('env ')][0].startswith('env MIA_PORT=8790 ')
        assert not os.path.exists(os.path.join(home, 'mia', '.env'))
    with tempfile.TemporaryDirectory() as home:  # a port the user gave is never moved: taken, it stops and names it
        r = run(home, env_extra={'FAKE_BUSY_PORTS': '9200', 'MIA_PORT': '9200'})
        assert r.returncode != 0 and '9200' in r.stderr and 'MIA_PORT' in r.stderr, (r.returncode, r.stderr)
        assert not any(' up ' in c + ' ' for c in docker_calls(home))
        assert not os.path.exists(os.path.join(home, 'mia', '.env')), 'moved a port the user gave'
    with tempfile.TemporaryDirectory() as home:  # ... and held by MIA's own container it is used as given
        r = run(home, env_extra={'FAKE_BUSY_PORTS': '9200', 'MIA_PORT': '9200', 'FAKE_EXISTS': '1'})
        assert r.returncode == 0, r.stdout + r.stderr
        assert [c for c in docker_calls(home) if c.startswith('env ')][0].startswith('env MIA_PORT=9200 ')
    with tempfile.TemporaryDirectory() as home:  # MIA_PORT in the environment wins over .env
        d = os.path.join(home, 'mia')
        os.makedirs(d)
        with open(os.path.join(d, '.env'), 'w') as f:
            f.write('MIA_PORT=9300\n')
        r = run(home, env_extra={'MIA_PORT': '9301'})
        assert r.returncode == 0, r.stdout + r.stderr
        assert 'http://127.0.0.1:9301' in r.stdout and '9300' not in r.stdout, r.stdout


def test_prints_the_host_port_it_published():
    """P20.09: with MIA_PORT the panel URL and the SSH tunnel name the published port, never 8790; the port
    in the install folder's .env is in ENV_CORPUS (P20.17); a bad port stops before any start."""
    with tempfile.TemporaryDirectory() as home:
        r = run(home, env_extra={'MIA_PORT': '8791'})
        assert r.returncode == 0, r.stdout + r.stderr
        assert 'http://127.0.0.1:8791' in r.stdout, r.stdout
        assert 'ssh -L 8791:127.0.0.1:8791' in r.stdout, r.stdout
        assert '8790' not in r.stdout, r.stdout
    for bad in ('abc', '0', '70000', '87 90'):
        with tempfile.TemporaryDirectory() as home:
            r = run(home, env_extra={'MIA_PORT': bad})
            assert r.returncode != 0 and 'MIA_PORT' in r.stderr, (bad, r.returncode, r.stderr)
            assert not any(' up ' in c + ' ' for c in docker_calls(home)), bad


# P20.17: every `.env` shape a review round found (P20.09, P20.14, P20.15, P20.16, the escaped backslash before a
# closing quote) and the plain ones (CRLF, `export`, a duplicate MIA_PORT, no `.env`). The value is the port compose
# publishes for it, as the review rounds read compose; the test checks it against the real Compose as well.
ENV_CORPUS = {
    None: '8790',
    '# local overrides\nMIA_PORT=9100\n': '9100',
    'MIA_PORT=9101 # local panel\n': '9101',
    'MIA_PORT="9102" # quoted\n': '9102',
    "MIA_PORT='9103'\n": '9103',
    'export MIA_PORT=9104\n': '9104',
    '  MIA_PORT=9105   \n': '9105',
    'MIA_PORT=9106\r\n': '9106',
    'MIA_PORT=9000\nMIA_PORT=9107 # the last line wins\n': '9107',
    'MIA_PORT=9000\r\nexport MIA_PORT=9120\r\n': '9120',
    'MIA_PORT= "9108" # note\n': '9108',
    "MIA_PORT=  '9109'\n": '9109',
    'MIA_PORT= 9110 # bare\n': '9110',
    "DESCRIPTION='notes\nexport MIA_PORT=bogus\nend'\n": '8790',
    'DESCRIPTION="notes\nMIA_PORT=bogus\nend"\n': '8790',
    'DESCRIPTION="a \\" quote\nMIA_PORT=bogus\n"\nMIA_PORT=9111\n': '9111',
    "MIA_PORT=9112\nNOTE='one\nMIA_PORT=9999\ntwo' # c\n": '9112',
    "NOTE='it\\'s a note\nMIA_PORT=bogus\nend'\n": '8790',
    "NOTE='one\nit\\'s\nMIA_PORT=bogus\n'\nMIA_PORT=9113\n": '9113',
    "NOTE: 'a note\nMIA_PORT=bogus\nend'\n": '8790',
    'NOTE:"one\nMIA_PORT=9999\n"\nMIA_PORT=9114\n': '9114',
    "MIA_PORT: 9115 # yaml style\n": '9115',
    "URL=http://x:1 'y\nMIA_PORT=9116\n": '9116',
    # The P20 review r4 finding: an escaped backslash before the closing quote closes the value.
    'NOTE="a\\\\"\nMIA_PORT=9118\n': '9118',
    "NOTE='a\\\\'\nMIA_PORT=9117\n": '9117',
}


def compose_published(d):
    """The host port and MIA_LOCAL_URL the real Compose resolves for `mia` in install folder D (no MIA_ variable
    of this process leaks in)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(('MIA_', 'COMPOSE_'))}
    cfg = subprocess.run([REAL_DOCKER, 'compose', '--project-directory', d, '-f', os.path.join(d, 'compose.yaml'),
                          'config', '--format', 'json', 'mia'], capture_output=True, text=True, env=env)
    assert cfg.returncode == 0, cfg.stderr
    mia = json.loads(cfg.stdout)['services']['mia']
    return str(mia['ports'][0]['published']), mia['environment']['MIA_LOCAL_URL']


def test_the_printed_port_is_the_port_compose_publishes():
    """P20.17 (root cause of P20.14-P20.17): the installer parses no `.env`; for every `.env` of the corpus the port
    it prints (panel URL and SSH tunnel) is the host port `docker compose config` publishes, MIA_LOCAL_URL names it,
    and a re-run never stops on the file."""
    if not REAL_DOCKER:
        print('SKIP test_the_printed_port_is_the_port_compose_publishes: no real docker compose')
        return
    for text, port in ENV_CORPUS.items():
        with tempfile.TemporaryDirectory() as home:
            d = os.path.join(home, 'mia')
            os.makedirs(d)
            if text is not None:
                with open(os.path.join(d, '.env'), 'w', newline='') as f:
                    f.write(text)
            r = run(home)
            assert r.returncode == 0, (text, r.stdout + r.stderr)
            published, local = compose_published(d)
            assert published == port, (text, published, port)
            assert f'MIA is running. Panel: http://127.0.0.1:{published}\n' in r.stdout, (text, r.stdout)
            assert f'ssh -L {published}:127.0.0.1:{published} <server>' in r.stdout, (text, r.stdout)
            assert local == f'http://127.0.0.1:{published}', (text, local)
            ups = [c for c in docker_calls(home) if c.startswith('env ')]
            assert ups == [f'env MIA_PORT={published} MIA_IMAGE=ghcr.io/bubiapps-ltd/mia:{pyproject_version()}'], \
                (text, ups)
            if text is not None:
                assert open(os.path.join(d, '.env'), newline='').read() == text, (text, 'the installer changed .env')


def test_a_moved_port_is_the_one_compose_then_publishes():
    """P20.17: a taken port from `.env` (no `mia` container) moves to the next free port, saved in `.env`; the port
    printed is the one compose publishes after that, and a re-run with MIA's container on it keeps it."""
    if not REAL_DOCKER:
        print('SKIP test_a_moved_port_is_the_one_compose_then_publishes: no real docker compose')
        return
    with tempfile.TemporaryDirectory() as home:
        d = os.path.join(home, 'mia')
        os.makedirs(d)
        with open(os.path.join(d, '.env'), 'w') as f:
            f.write('export MIA_PORT="8800" # pinned\n')
        r = run(home, env_extra={'FAKE_BUSY_PORTS': '8800 8801'})
        assert r.returncode == 0, r.stdout + r.stderr
        published, local = compose_published(d)
        assert published == '8802' and local == 'http://127.0.0.1:8802', (published, local)
        assert 'MIA is running. Panel: http://127.0.0.1:8802\n' in r.stdout and 'using 8802' in r.stdout, r.stdout
        saved = open(os.path.join(d, '.env')).read()
        os.remove(os.path.join(home, 'docker.log'))
        r = run(home, env_extra={'FAKE_BUSY_PORTS': '8800 8801 8802', 'FAKE_EXISTS': '1'})
        assert r.returncode == 0, r.stdout + r.stderr
        assert 'http://127.0.0.1:8802' in r.stdout, r.stdout
        assert open(os.path.join(d, '.env')).read() == saved, 'the re-run changed .env'


def test_an_empty_exported_mia_port_is_no_port_given():
    """P20.18: `MIA_PORT= sh install.sh` counts as no port given: 8790 taken moves to the next free port (saved in
    `.env`), and a port saved in `.env` is the one compose publishes (an empty environment value would hide it)."""
    with tempfile.TemporaryDirectory() as home:
        r = run(home, env_extra={'FAKE_BUSY_PORTS': '8790', 'MIA_PORT': ''})
        assert r.returncode == 0, r.stdout + r.stderr
        env = [c for c in docker_calls(home) if c.startswith('env ')]
        assert len(env) == 1 and env[0].startswith('env MIA_PORT=8791 '), env
        assert 'MIA is running. Panel: http://127.0.0.1:8791\n' in r.stdout, r.stdout
        assert re.search(r'^MIA_PORT=8791$', open(os.path.join(home, 'mia', '.env')).read(), flags=re.M)
    if not REAL_DOCKER:
        print('SKIP test_an_empty_exported_mia_port_is_no_port_given (saved .env part): no real docker compose')
        return
    with tempfile.TemporaryDirectory() as home:
        d = os.path.join(home, 'mia')
        os.makedirs(d)
        with open(os.path.join(d, '.env'), 'w') as f:
            f.write('MIA_PORT=8805\n')
        r = run(home, env_extra={'MIA_PORT': ''})
        assert r.returncode == 0, r.stdout + r.stderr
        assert 'MIA is running. Panel: http://127.0.0.1:8805\n' in r.stdout, r.stdout
        env = [c for c in docker_calls(home) if c.startswith('env ')]
        assert len(env) == 1 and env[0].startswith('env MIA_PORT=8805 '), env


def test_the_script_parses_no_env_file():
    """P20.17: the port comes from compose, so the script holds no `.env` read loop or dotenv unquoting."""
    text = open(SCRIPT, encoding='utf-8').read()
    assert not re.search(r'<\s*"?\$MIA_DIR/\.env', text), 'install.sh reads $MIA_DIR/.env'
    assert 'read -r' not in text and 'while IFS' not in text, 'install.sh has a read loop'
    assert not re.search(r'^\s*(unq|setv)\s*\(\)', text, flags=re.M), 'install.sh keeps its dotenv helpers'
    assert re.search(r'published', text), 'install.sh does not take the port compose publishes'


def test_rerun_keeps_the_key_and_a_main_installer_folder_upgrades():
    """P21.09 (P21-R0-1, P21-FIX-1): a second run keeps the key byte for byte. A folder the `main` installer made
    (folder 0700, key file 0400, a backup file beside it) upgrades with compose calls that name only
    `-f compose.yaml`, and the real Compose resolves the secret to that key file."""
    with tempfile.TemporaryDirectory() as home:
        target = os.path.join(home, 'srv', 'mia')
        assert run(home, env_extra={'MIA_DIR': target}).returncode == 0
        key = os.path.join(target, 'mia_master_key')
        first = open(key, 'rb').read()
        r = run(home, env_extra={'MIA_DIR': target})
        assert r.returncode == 0, r.stdout + r.stderr
        assert open(key, 'rb').read() == first, 'a second run replaced the master key'
        assert 'existing master key' in r.stdout.lower(), r.stdout
        assert not os.path.exists(os.path.join(home, 'mia')), 'MIA_DIR was ignored'
    with tempfile.TemporaryDirectory() as home:
        target = os.path.join(home, 'mia')
        os.makedirs(target)
        key = os.path.join(target, 'mia_master_key')
        with open(key, 'wb') as f:
            f.write(os.urandom(32))
        os.chmod(key, 0o400)
        with open(os.path.join(target, 'mia_master_key.backup'), 'wb') as f:
            f.write(os.urandom(32))
        os.chmod(target, 0o700)
        first = open(key, 'rb').read()
        r = run(home)
        assert r.returncode == 0, r.stdout + r.stderr
        assert open(key, 'rb').read() == first and stat.S_IMODE(os.stat(key).st_mode) == 0o400
        assert not os.path.exists(os.path.join(target, 'compose.override.yaml')), 'the upgrade wrote an override'
        calls = [c for c in docker_calls(home) if c.startswith('compose ') and c.split()[1] != 'version']
        assert calls and all(c.startswith(f'compose --project-directory {target} -f {target}/compose.yaml ')
                             and c.count(' -f ') == 1 for c in calls), calls
        real = shutil.which('docker')
        if real and subprocess.run([real, 'compose', 'version'], capture_output=True).returncode == 0:
            # The real Compose: a plain command of a later start mounts the key file as the secret.
            env = {k: v for k, v in os.environ.items() if not k.startswith(('MIA_', 'COMPOSE_'))}
            cfg = subprocess.run([real, 'compose', '--project-directory', target, 'config', '--format', 'json'],
                                 capture_output=True, text=True, env=env)
            assert cfg.returncode == 0, cfg.stderr
            conf = json.loads(cfg.stdout)
            assert [s['source'] for s in conf['services']['mia']['secrets']] == ['mia_master_key'], conf
            assert conf['secrets']['mia_master_key']['file'] == key, conf['secrets']
            assert not any(str(v.get('target')) == '/keys' for v in conf['services']['mia']['volumes']), conf


def test_an_exported_cdpath_keeps_a_relative_mia_dir_one_path():
    """P21.13: from /srv with MIA_DIR=mia and an exported CDPATH=/srv, `cd` prints the folder it found and `pwd`
    prints it again. The installer resolves MIA_DIR to that one absolute folder, so the compose file, the key and
    every compose call name it (no path with a line break). P21.14: the temp folder is resolved first, because
    with TMPDIR behind a symlink `cd`/`pwd` in /bin/sh print the physical path, not the alias."""
    with tempfile.TemporaryDirectory() as tmp:
        home = os.path.realpath(tmp)
        srv = os.path.join(home, 'srv')
        os.makedirs(srv)
        target = os.path.join(srv, 'mia')
        r = run(home, env_extra={'MIA_DIR': 'mia', 'CDPATH': srv}, cwd=srv)
        assert r.returncode == 0, r.stdout + r.stderr
        assert f'installing into {target}\n' in r.stdout, r.stdout
        assert os.path.isfile(os.path.join(target, 'compose.yaml')), os.listdir(target)
        assert os.path.isfile(os.path.join(target, 'mia_master_key')), os.listdir(target)
        assert sorted(os.listdir(srv)) == ['mia'], os.listdir(srv)
        calls = [c for c in docker_calls(home) if c.startswith('compose ') and c.split()[1] != 'version']
        assert calls and all(c.startswith(f'compose --project-directory {target} -f {target}/compose.yaml ')
                             for c in calls), calls


def test_an_ambient_compose_file_never_redirects_the_installer():
    """P21 root cause (P21-R2-1): COMPOSE_FILE in the environment or in $MIA_DIR/.env names another stack. Every
    compose call of the script names its own files, so it pulls and starts MIA, never that stack."""
    with tempfile.TemporaryDirectory() as home:
        other = os.path.join(home, 'other')
        os.makedirs(other)
        foreign = os.path.join(other, 'compose.yaml')
        with open(foreign, 'w') as f:
            f.write('services:\n  web:\n    image: nginx\n')
        d = os.path.join(home, 'mia')
        os.makedirs(d)
        with open(os.path.join(d, '.env'), 'w') as f:
            f.write(f'COMPOSE_FILE={foreign}\n')
        r = run(home, env_extra={'COMPOSE_FILE': foreign})
        assert r.returncode == 0, r.stdout + r.stderr
        calls = [c for c in docker_calls(home) if c.startswith('compose ') and c.split()[1] != 'version']
        assert calls and all(c.startswith(f'compose --project-directory {d} -f {d}/compose.yaml ') for c in calls), calls
        real = shutil.which('docker')
        if real and subprocess.run([real, 'compose', 'version'], capture_output=True).returncode == 0:
            # The real Compose with the script's own arguments resolves MIA's service, not the foreign one.
            pull = next(c for c in calls if c.endswith(' pull mia'))
            args = pull.split()[:-2]  # `compose --project-directory D -f D/compose.yaml` without `pull mia`
            cfg = subprocess.run([real, *args, 'config', '--services'], capture_output=True, text=True,
                                 env={**os.environ, 'COMPOSE_FILE': foreign})
            assert cfg.returncode == 0 and cfg.stdout.split() == ['mia'], (cfg.stdout, cfg.stderr)


def backup_command(stdout):
    """The key backup command the installer printed (one line)."""
    m = re.search(r'(\(\S*\s*umask 077 .*\))\s*$', stdout, flags=re.M)
    assert m, stdout
    return m.group(1)


def test_refreshing_a_backup_never_erases_the_existing_copy():
    """P21 review r1 (P21-R2-2): the printed backup command reads the key before it replaces the backup, so a
    failed read (sudo denied) leaves the existing backup byte for byte; a working read refreshes it."""
    with tempfile.TemporaryDirectory() as home:
        r = run(home)
        assert r.returncode == 0, r.stdout + r.stderr
        key = os.path.join(home, 'mia', 'mia_master_key')
        cmd = backup_command(r.stdout)
        work = os.path.join(home, 'backups')
        os.makedirs(work)
        backup = os.path.join(work, 'mia_master_key.backup')
        old = os.urandom(32)
        with open(backup, 'wb') as f:
            f.write(old)
        os.chmod(backup, 0o600)  # the mode the command's own umask 077 gave the earlier copy
        fakes = os.path.join(home, 'fakes')
        os.makedirs(fakes)
        sudo = os.path.join(fakes, 'sudo')
        with open(sudo, 'w') as f:
            f.write('#!/bin/sh\n[ "${FAKE_SUDO_DENY:-}" = 1 ] && { echo "sudo: denied" >&2; exit 1; }\nexec "$@"\n')
        os.chmod(sudo, 0o755)
        env = {'PATH': fakes + os.pathsep + '/usr/bin:/bin', 'HOME': home}
        denied = subprocess.run(['/bin/sh', '-c', cmd], cwd=work, env={**env, 'FAKE_SUDO_DENY': '1'},
                                capture_output=True, text=True)
        assert denied.returncode != 0, denied
        assert open(backup, 'rb').read() == old, 'a failed read erased the existing backup'
        assert sorted(os.listdir(work)) == ['mia_master_key.backup'], os.listdir(work)
        done = subprocess.run(['/bin/sh', '-c', cmd], cwd=work, env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert open(backup, 'rb').read() == open(key, 'rb').read(), 'the backup was not refreshed'
        assert stat.S_IMODE(os.stat(backup).st_mode) & 0o077 == 0, oct(os.stat(backup).st_mode)
        assert sorted(os.listdir(work)) == ['mia_master_key.backup'], os.listdir(work)


def test_a_configured_key_file_is_the_key_it_keeps_and_backs_up():
    """P21 review r1 (P21-R2-3): MIA_MASTER_KEY_FILE (environment or $MIA_DIR/.env, absolute or relative to the
    install folder, as compose resolves the secret) names the key compose mounts. The installer generates no
    second key beside compose.yaml, hands that file to uid 10001 and prints the backup command for it; a
    configured key that does not exist stops the installer before it writes a key."""
    for where in ('env', 'dotenv', 'relative') if REAL_DOCKER else ('env',):
        with tempfile.TemporaryDirectory() as home:
            d = os.path.join(home, 'mia')
            os.makedirs(d)
            keys = os.path.join(home, 'keys') if where != 'relative' else os.path.join(d, 'keys')
            os.makedirs(keys)
            external = os.path.join(keys, 'mia key')
            first = os.urandom(32)
            with open(external, 'wb') as f:
                f.write(first)
            os.chmod(external, 0o400)
            extra = {}
            if where == 'env':
                extra['MIA_MASTER_KEY_FILE'] = external
            else:
                value = external if where == 'dotenv' else './keys/mia key'
                with open(os.path.join(d, '.env'), 'w') as f:
                    f.write(f'MIA_PORT=8790\nMIA_MASTER_KEY_FILE="{value}"\n')
            r = run(home, env_extra=extra)
            assert r.returncode == 0, (where, r.stdout + r.stderr)
            assert not os.path.exists(os.path.join(d, 'mia_master_key')), (where, 'generated an unused local key')
            assert open(external, 'rb').read() == first, where
            assert 'existing master key' in r.stdout.lower(), (where, r.stdout)
            cmd = backup_command(r.stdout)
            assert external in cmd and os.path.join(d, 'mia_master_key') not in cmd, (where, cmd)
            calls = docker_calls(home)
            chown = [c for c in calls if c.startswith('run ') and '--entrypoint chown' in c]
            assert len(chown) == 1 and f'-v {external}:/install/mia_master_key' in chown[0], (where, chown)
            # the printed command copies the configured key
            work = os.path.join(home, 'backups')
            os.makedirs(work)
            fakes = os.path.join(home, 'fakes')
            os.makedirs(fakes)
            with open(os.path.join(fakes, 'sudo'), 'w') as f:
                f.write('#!/bin/sh\nexec "$@"\n')
            os.chmod(os.path.join(fakes, 'sudo'), 0o755)
            done = subprocess.run(['/bin/sh', '-c', cmd], cwd=work,
                                  env={'PATH': fakes + os.pathsep + '/usr/bin:/bin', 'HOME': home},
                                  capture_output=True, text=True)
            assert done.returncode == 0, (where, done.stderr)
            assert open(os.path.join(work, 'mia_master_key.backup'), 'rb').read() == first, where
    with tempfile.TemporaryDirectory() as home:
        missing = os.path.join(home, 'keys', 'mia_master_key')
        r = run(home, env_extra={'MIA_MASTER_KEY_FILE': missing})
        assert r.returncode != 0 and missing in r.stderr, (r.returncode, r.stderr)
        assert not os.path.exists(missing), 'the installer wrote a key outside its folder'
        assert not os.path.exists(os.path.join(home, 'mia', 'mia_master_key')), 'generated an unused local key'
        assert not any(c.startswith('compose') and ' up ' in c + ' ' for c in docker_calls(home))


def test_an_apostrophe_in_the_key_path_keeps_the_backup_command_working():
    """P21.12: compose accepts a key path with an apostrophe (`/home/operator/keys/owner's.key`). The printed
    backup command quotes it for the shell ('\\'' for each '), so pasted as printed it copies that key byte for byte
    instead of failing with a syntax error."""
    for name in ("owner's.key", "it's o'k.key", "'lead.key"):
        with tempfile.TemporaryDirectory() as home:
            keys = os.path.join(home, 'keys')
            os.makedirs(keys)
            key = os.path.join(keys, name)
            first = os.urandom(32)
            with open(key, 'wb') as f:
                f.write(first)
            os.chmod(key, 0o400)
            r = run(home, env_extra={'MIA_MASTER_KEY_FILE': key})
            assert r.returncode == 0, (name, r.stdout + r.stderr)
            cmd = backup_command(r.stdout)
            work = os.path.join(home, 'backups')
            os.makedirs(work)
            fakes = os.path.join(home, 'fakes')
            os.makedirs(fakes)
            with open(os.path.join(fakes, 'sudo'), 'w') as f:
                f.write('#!/bin/sh\nexec "$@"\n')
            os.chmod(os.path.join(fakes, 'sudo'), 0o755)
            done = subprocess.run(['/bin/sh', '-c', cmd], cwd=work,
                                  env={'PATH': fakes + os.pathsep + '/usr/bin:/bin', 'HOME': home},
                                  capture_output=True, text=True)
            assert done.returncode == 0, (name, cmd, done.stderr)
            assert open(os.path.join(work, 'mia_master_key.backup'), 'rb').read() == first, (name, cmd)
            assert sorted(os.listdir(work)) == ['mia_master_key.backup'], (name, os.listdir(work))


def write_fake_sudo_and_mv(fakes):
    """A `sudo` and an `mv` that run a second refresh while the first is between its read and its rename: the
    first `mv` starts the second refresh and waits until its `sudo` runs (its redirection has opened its output
    file by then); that `sudo` waits for RELEASE and then fails, as a canceled password prompt does."""
    os.makedirs(fakes, exist_ok=True)
    with open(os.path.join(fakes, 'sudo'), 'w') as f:
        f.write('#!/bin/sh\nif [ -n "${SECOND:-}" ]; then : >"$FLAG"\n'
                '  while [ ! -e "$RELEASE" ]; do sleep 0.05; done; echo "sudo: canceled" >&2; exit 1; fi\n'
                'exec "$@"\n')
    with open(os.path.join(fakes, 'mv'), 'w') as f:
        f.write('#!/bin/sh\nif [ -z "${SECOND:-}" ] && [ ! -e "$MARK" ]; then : >"$MARK"\n'
                '  (SECOND=1 /bin/sh -c "$CMD"; : >"$DONE") >/dev/null 2>&1 &\n'
                '  i=0; while [ ! -e "$FLAG" ] && [ $i -lt 200 ]; do sleep 0.05; i=$((i + 1)); done\n'
                'fi\nexec /bin/mv "$@"\n')
    for name in ('sudo', 'mv'):
        os.chmod(os.path.join(fakes, name), 0o755)


def test_concurrent_backup_refreshes_never_leave_an_empty_backup():
    """P21 review r2 (P21-R2-2): two refreshes of the printed backup command in one folder. The second opens its
    output while the first has read the key but not yet renamed its copy, then its sudo prompt is canceled. The
    backup still holds the key byte for byte and no temporary file stays behind."""
    with tempfile.TemporaryDirectory() as home:
        r = run(home)
        assert r.returncode == 0, r.stdout + r.stderr
        key = os.path.join(home, 'mia', 'mia_master_key')
        cmd = backup_command(r.stdout)
        work = os.path.join(home, 'backups')
        os.makedirs(work)
        backup = os.path.join(work, 'mia_master_key.backup')
        with open(backup, 'wb') as f:
            f.write(os.urandom(32))
        fakes = os.path.join(home, 'fakes')
        write_fake_sudo_and_mv(fakes)
        sig = os.path.join(home, 'sig')
        os.makedirs(sig)
        names = ('MARK', 'FLAG', 'RELEASE', 'DONE')
        env = {'PATH': fakes + os.pathsep + '/usr/bin:/bin', 'HOME': home, 'CMD': cmd,
               **{n: os.path.join(sig, n.lower()) for n in names}}
        first = subprocess.run(['/bin/sh', '-c', cmd], cwd=work, env=env, capture_output=True, text=True,
                               timeout=30)
        assert os.path.exists(env['FLAG']), 'the second refresh never reached its sudo prompt'
        with open(env['RELEASE'], 'w'):
            pass
        for _ in range(200):
            if os.path.exists(env['DONE']):
                break
            subprocess.run(['sleep', '0.05'])
        assert os.path.exists(env['DONE']), 'the second refresh did not end'
        assert first.returncode == 0, first.stderr
        assert open(backup, 'rb').read() == open(key, 'rb').read(), 'a concurrent refresh emptied the backup'
        assert sorted(os.listdir(work)) == ['mia_master_key.backup'], os.listdir(work)


def test_the_key_file_is_the_one_compose_resolves():
    """P21 review r2 (P21-R2-3): the installer takes the key path compose resolves for the secret, so the key it
    keeps, chowns and backs up is the one a start mounts. A `.env` value that interpolates another variable
    (`${KEY_HOME}/mia.key`) names that resolved file; an exported but empty MIA_MASTER_KEY_FILE overrides `.env`
    and compose falls back to the default key beside compose.yaml."""
    if not REAL_DOCKER:
        print('SKIP test_the_key_file_is_the_one_compose_resolves: no real docker compose to resolve .env')
        return
    with tempfile.TemporaryDirectory() as home:
        d = os.path.join(home, 'mia')
        keys = os.path.join(home, 'operator keys')
        os.makedirs(d)
        os.makedirs(keys)
        key = os.path.join(keys, 'mia.key')
        first = os.urandom(32)
        with open(key, 'wb') as f:
            f.write(first)
        with open(os.path.join(d, '.env'), 'w') as f:
            f.write(f'KEY_HOME={keys}\nMIA_MASTER_KEY_FILE=${{KEY_HOME}}/mia.key\n')
        r = run(home)
        assert r.returncode == 0, r.stdout + r.stderr
        assert open(key, 'rb').read() == first
        assert not os.path.exists(os.path.join(d, 'mia_master_key')), 'generated an unused local key'
        cmd = backup_command(r.stdout)
        assert key in cmd, cmd
        chown = [c for c in docker_calls(home) if c.startswith('run ') and '--entrypoint chown' in c]
        assert len(chown) == 1 and f'-v {key}:/install/mia_master_key' in chown[0], chown
    with tempfile.TemporaryDirectory() as home:
        d = os.path.join(home, 'mia')
        os.makedirs(d)
        other = os.path.join(home, 'other.key')
        with open(other, 'wb') as f:
            f.write(os.urandom(32))
        with open(os.path.join(d, '.env'), 'w') as f:
            f.write(f'MIA_MASTER_KEY_FILE={other}\n')
        r = run(home, env_extra={'MIA_MASTER_KEY_FILE': ''})
        assert r.returncode == 0, r.stdout + r.stderr
        default = os.path.join(d, 'mia_master_key')
        assert os.path.getsize(default) == 32, 'no key where compose mounts it'
        cmd = backup_command(r.stdout)
        assert default in cmd and other not in cmd, cmd
        chown = [c for c in docker_calls(home) if c.startswith('run ') and '--entrypoint chown' in c]
        assert len(chown) == 1 and f'-v {default}:/install/mia_master_key' in chown[0], chown


def test_the_key_path_reads_back_through_compose_escaping():
    """P21 root cause (P21-R2-3): `docker compose config` prints the secret path in its own escaping, not as the
    file name: every literal $ as $$, and a path with ` #` or `: ` as a YAML single-quoted scalar with '' for a
    quote. The installer reads it back to the file compose mounts: a configured key and a key in an install
    folder with $ in its name are kept (no second key beside compose.yaml) and handed to uid 10001, a fresh
    install there makes its key in that folder. A path compose can only print with escapes (a tab) stops the
    installer before it writes a key."""
    cases = [('env', "keys/it's #$a$$b.key"), ('dir', 'mia $2026 $$x'), ('fresh', 'mia $2026 $$x')]
    for where, name in cases:
        if where == 'env' and not REAL_DOCKER:
            name = 'keys/mia $a$$b.key'  # the fake prints no YAML quoting, only compose's $$
        with tempfile.TemporaryDirectory() as home:
            d = os.path.join(home, name if where != 'env' else 'mia')
            key = os.path.join(home, name) if where == 'env' else os.path.join(d, 'mia_master_key')
            first = os.urandom(32)
            if where != 'fresh':
                os.makedirs(os.path.dirname(key), exist_ok=True)
                with open(key, 'wb') as f:
                    f.write(first)
                os.chmod(key, 0o400)
            extra = {'MIA_MASTER_KEY_FILE': key} if where == 'env' else {'MIA_DIR': d}
            r = run(home, env_extra=extra)
            assert r.returncode == 0, (where, r.stdout + r.stderr)
            assert os.path.getsize(key) == 32, where
            if where != 'fresh':
                assert open(key, 'rb').read() == first, (where, 'the existing key was replaced')
                assert 'existing master key ' + key in r.stdout, (where, r.stdout)
            assert sorted(os.listdir(d)) == sorted(['Caddyfile', 'compose.yaml'] + (['mia_master_key'] * (where != 'env'))), \
                (where, os.listdir(d))
            chown = [c for c in docker_calls(home) if c.startswith('run ') and '--entrypoint chown' in c]
            assert len(chown) == 1 and f'-v {key}:/install/mia_master_key' in chown[0], (where, chown)
    if not REAL_DOCKER:
        print('SKIP the tab case of test_the_key_path_reads_back_through_compose_escaping: no real docker compose')
        return
    with tempfile.TemporaryDirectory() as home:
        key = os.path.join(home, 'keys', 'mia\tkey')
        r = run(home, env_extra={'MIA_MASTER_KEY_FILE': key})
        assert r.returncode != 0 and 'control character' in r.stderr, (r.returncode, r.stderr)
        assert not os.path.exists(os.path.join(home, 'keys')) and not os.path.exists(os.path.join(home, 'mia', 'mia_master_key'))
        assert not any(c.startswith('compose') and ' up ' in c + ' ' for c in docker_calls(home))


def test_short_readable_and_documented():
    text = open(SCRIPT, encoding='utf-8').read()
    assert text.startswith('#!/bin/sh\n'), 'install.sh must be POSIX sh (curl ... | sh)'
    assert 'SPDX-License-Identifier: AGPL-3.0-only' in text
    assert len(text.splitlines()) <= 120, 'install.sh is no longer short'
    assert 'set -eu' in text
    if shutil.which('shellcheck'):  # SC2015 (info): `a && b || die` is meant; only older versions report it
        r = subprocess.run(['shellcheck', '-s', 'sh', '-e', 'SC2015', SCRIPT], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout
    readme = open(os.path.join(REPO, 'README.md'), encoding='utf-8').read()
    assert 'deploy/install.sh' in readme, 'README does not point at deploy/install.sh'
    deploy = open(os.path.join(REPO, 'docs/operations/deployment.md'), encoding='utf-8').read()
    assert 'deploy/install.sh' in deploy, 'deployment doc does not point at deploy/install.sh'


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except (AssertionError, StopIteration, subprocess.CalledProcessError, OSError) as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e!r}')
    sys.exit(1 if failed else 0)
