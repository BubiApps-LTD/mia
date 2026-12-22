#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P12.03: deploy/install.sh, the one-command installer of docs/operations/deployment.md.

It runs the real script under POSIX `sh` (it is piped from curl) with a fake `docker` on PATH and the compose
file fetched from this checkout over file://. Checks: it stops with a clear message without Docker, without a
reachable daemon or without Compose v2; it creates the install folder, a 32-byte master key with mode 0400,
the compose file and Caddyfile identical to deploy/; it pulls the image, hands the key to uid 10001, starts
the stack with --wait and prints the panel URL with the published port (MIA_PORT, P20.09); a second run keeps the existing key; it stays short and
shellcheck-clean; the README and the deployment doc point at it.
P21.07 changes the key and the end: the script makes no host key file and runs no `chown` container (MIA creates
its key in the volume mia-keys, P21.01) while an install that already has a host key keeps it as the secret; the
image is pinned to the pyproject version; with 8790 taken it picks the next free loopback port and passes it
as MIA_PORT (compose derives MIA_LOCAL_URL from it); it ends with the first-start banner read from
`docker logs mia` (P21.02). Run: python3 this file"""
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
    case " $* " in *" up "*) echo "env MIA_PORT=${MIA_PORT:-} MIA_IMAGE=${MIA_IMAGE:-}" >> "$FAKE_DOCKER_LOG" ;; esac
    exit 0 ;;
  container) [ "$2" = inspect ] && [ "${FAKE_EXISTS:-}" != 1 ] && exit 1; exit 0 ;;
  logs)
    # The container log as MIA writes it: other records, an older banner of an earlier start, then the
    # banner of this start (one multi-line record of the logger mia.banner, P21.02). MIA_LOCAL_URL follows
    # MIA_PORT as in deploy/compose.yaml.
    [ "${FAKE_NO_BANNER:-}" = 1 ] && { echo "2026-12-22T10:00:00.000Z INFO mia.app: started"; exit 0; }
    p=${MIA_PORT:-8790}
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


def pyproject_version():
    text = open(os.path.join(REPO, 'backend', 'pyproject.toml'), encoding='utf-8').read()
    return re.search(r'^version = "([^"]+)"', text, flags=re.M).group(1)


def run(home, *, docker=True, env_extra=None):
    bindir = os.path.join(home, 'bin')
    os.makedirs(bindir, exist_ok=True)
    for tool in ('curl', 'head', 'chmod', 'mkdir', 'cat', 'mv', 'rm', 'dirname', 'wc', 'tr', 'id', 'cmp', 'awk',
                 'sleep', 'date', 'grep'):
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
           'MIA_BASE_URL': 'file://' + os.path.join(REPO, 'deploy')}
    env.update(env_extra or {})
    return subprocess.run(['/bin/sh', SCRIPT], env=env, capture_output=True, text=True, timeout=60)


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


def test_installs_compose_and_starts_without_a_host_key():
    """P21.07: no host key file and no `chown` container; MIA makes its key in the volume mia-keys."""
    with tempfile.TemporaryDirectory() as home:
        r = run(home)
        assert r.returncode == 0, r.stdout + r.stderr
        d = os.path.join(home, 'mia')
        assert not os.path.exists(os.path.join(d, 'mia_master_key')), 'the installer made a host key file'
        assert not os.path.exists(os.path.join(d, 'compose.override.yaml')), 'a fresh install got the secret path'
        for name in ('compose.yaml', 'Caddyfile'):
            want = open(os.path.join(REPO, 'deploy', name), 'rb').read()
            assert open(os.path.join(d, name), 'rb').read() == want, f'{name} differs from deploy/{name}'
        calls = docker_calls(home)
        assert not any('chown' in c for c in calls), calls
        assert not any(c.startswith('run ') for c in calls), calls
        pull = next(i for i, c in enumerate(calls) if c.startswith('compose') and ' pull' in c)
        up = next(i for i, c in enumerate(calls) if c.startswith('compose') and ' up ' in c + ' ')
        logs = next(i for i, c in enumerate(calls) if re.fullmatch(r'logs --since \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ mia', c))
        assert pull < up < logs, calls
        assert '--wait' in calls[up] and '--no-build' in calls[up] and '-d' in calls[up].split(), calls[up]
        assert f'--project-directory {d}' in calls[up] and 'compose.secret.yaml' not in calls[up], calls[up]
        assert f' -f {d}/compose.yaml ' in calls[up] + ' ' and 'compose.override.yaml' not in calls[up], calls[up]
        assert 'http://127.0.0.1:8790' in r.stdout, r.stdout
        assert 'mia-keys' in r.stdout and 'back up' in r.stdout.lower(), 'no backup hint for the key volume'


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
    with tempfile.TemporaryDirectory() as home:  # a port the user gave is used as given
        r = run(home, env_extra={'FAKE_BUSY_PORTS': '9200', 'MIA_PORT': '9200'})
        assert r.returncode == 0, r.stdout + r.stderr
        assert [c for c in docker_calls(home) if c.startswith('env ')][0].startswith('env MIA_PORT=9200 ')


def test_prints_the_host_port_it_published():
    """P20.09: with MIA_PORT the panel URL and the SSH tunnel name the published port, never 8790; the port
    in the install folder's .env (which compose reads on a re-run) counts too; a bad port stops early."""
    with tempfile.TemporaryDirectory() as home:
        r = run(home, env_extra={'MIA_PORT': '8791'})
        assert r.returncode == 0, r.stdout + r.stderr
        assert 'http://127.0.0.1:8791' in r.stdout, r.stdout
        assert 'ssh -L 8791:127.0.0.1:8791' in r.stdout, r.stdout
        assert '8790' not in r.stdout, r.stdout
    with tempfile.TemporaryDirectory() as home:
        d = os.path.join(home, 'mia')
        os.makedirs(d)
        with open(os.path.join(d, '.env'), 'w') as f:
            f.write('# local overrides\nMIA_PORT=9100\n')
        r = run(home)
        assert r.returncode == 0, r.stdout + r.stderr
        assert 'http://127.0.0.1:9100' in r.stdout and 'ssh -L 9100:127.0.0.1:9100' in r.stdout, r.stdout
        assert '8790' not in r.stdout, r.stdout
    for bad in ('abc', '0', '70000', '87 90'):
        with tempfile.TemporaryDirectory() as home:
            r = run(home, env_extra={'MIA_PORT': bad})
            assert r.returncode != 0 and 'MIA_PORT' in r.stderr, (bad, r.returncode, r.stderr)
            assert not any(' up ' in c + ' ' for c in docker_calls(home)), bad


def test_reads_the_port_from_env_lines_compose_accepts():
    """P20 review r1: a `.env` line compose accepts (an inline ` #` comment, quotes with a comment after them,
    `export`, surrounding blanks, blanks between `=` and a quoted value, CRLF) gives the port compose publishes; a re-run never stops on it."""
    lines = {
        'MIA_PORT=9101 # local panel\n': '9101',
        'MIA_PORT="9102" # quoted\n': '9102',
        "MIA_PORT='9103'\n": '9103',
        'export MIA_PORT=9104\n': '9104',
        '  MIA_PORT=9105   \n': '9105',
        'MIA_PORT=9106\r\n': '9106',
        'MIA_PORT=9000\nMIA_PORT=9107 # the last line wins\n': '9107',
        # P20.14: blanks after `=` come before the value, quoted or not, as compose reads them.
        'MIA_PORT= "9108" # note\n': '9108',
        "MIA_PORT=  '9109'\n": '9109',
        'MIA_PORT= 9110 # bare\n': '9110',
    }
    for text, port in lines.items():
        with tempfile.TemporaryDirectory() as home:
            d = os.path.join(home, 'mia')
            os.makedirs(d)
            with open(os.path.join(d, '.env'), 'w', newline='') as f:
                f.write(text)
            r = run(home)
            assert r.returncode == 0, (text, r.stdout + r.stderr)
            assert f'http://127.0.0.1:{port}' in r.stdout, (text, r.stdout)
            assert any(' up ' in c + ' ' for c in docker_calls(home)), text


def test_ignores_port_lines_inside_a_multiline_value():
    """P20 review r2: compose keeps a quoted value open across lines, so a `MIA_PORT=` line inside it is text,
    not an assignment; the installer must not read it as the port (or stop on it) and must still see a real
    assignment after the value closes; an escaped quote (`\\'`, `\\"`) does not close it (P20.15); a value
    after a `:` delimiter (`NOTE: 'a`) opens one as well (P20.16)."""
    cases = {
        "DESCRIPTION='notes\nexport MIA_PORT=bogus\nend'\n": '8790',
        'DESCRIPTION="notes\nMIA_PORT=bogus\nend"\n': '8790',
        'DESCRIPTION="a \\" quote\nMIA_PORT=bogus\n"\nMIA_PORT=9111\n': '9111',
        "MIA_PORT=9112\nNOTE='one\nMIA_PORT=9999\ntwo' # c\n": '9112',
        # P20.15: compose skips a quote preceded by a backslash in either quoting, so `\'` keeps the value open.
        "NOTE='it\\'s a note\nMIA_PORT=bogus\nend'\n": '8790',
        "NOTE='one\nit\\'s\nMIA_PORT=bogus\n'\nMIA_PORT=9113\n": '9113',
        # P20.16: compose also takes `KEY: value` (the first `=` or `:` ends the key), so a colon opens a value too.
        "NOTE: 'a note\nMIA_PORT=bogus\nend'\n": '8790',
        'NOTE:"one\nMIA_PORT=9999\n"\nMIA_PORT=9114\n': '9114',
        "MIA_PORT: 9115 # yaml style\n": '9115',
        "URL=http://x:1 'y\nMIA_PORT=9116\n": '9116',
    }
    for text, port in cases.items():
        with tempfile.TemporaryDirectory() as home:
            d = os.path.join(home, 'mia')
            os.makedirs(d)
            with open(os.path.join(d, '.env'), 'w', newline='') as f:
                f.write(text)
            r = run(home)
            assert r.returncode == 0, (text, r.stdout + r.stderr)
            assert f'http://127.0.0.1:{port}' in r.stdout, (text, r.stdout)
            assert any(' up ' in c + ' ' for c in docker_calls(home)), text


def test_rerun_with_a_host_key_keeps_the_secret_path_and_honours_mia_dir():
    """An install made by the earlier script keeps its host key file as the Docker secret: the script adds a
    compose override that mounts it (the secret wins over the mia-keys volume, P21.01) and never touches it.
    P21 review r2: the override is `compose.override.yaml`, the file a plain `docker compose up` in the folder
    loads by itself, so a later start without the script or `-f` still mounts the key. P21 root cause: the
    script itself names both files with `-f`, so an ambient COMPOSE_FILE cannot replace them."""
    with tempfile.TemporaryDirectory() as home:
        target = os.path.join(home, 'srv', 'mia')
        os.makedirs(target)
        key = os.path.join(target, 'mia_master_key')
        with open(key, 'wb') as f:
            f.write(os.urandom(32))
        os.chmod(key, 0o400)
        first = open(key, 'rb').read()
        r = run(home, env_extra={'MIA_DIR': target})
        assert r.returncode == 0, r.stdout + r.stderr
        assert open(key, 'rb').read() == first, 'the run replaced the master key'
        assert stat.S_IMODE(os.stat(key).st_mode) == 0o400
        assert 'existing master key' in r.stdout.lower(), r.stdout
        assert not os.path.exists(os.path.join(target, 'compose.secret.yaml')), 'a plain compose up skips it'
        override = os.path.join(target, 'compose.override.yaml')
        text = open(override).read()
        assert 'secrets:' in text and '- mia_master_key' in text and 'mia_master_key}' in text, text
        calls = docker_calls(home)
        up = [c for c in calls if c.startswith('compose') and ' up ' in c + ' ']
        files = f'--project-directory {target} -f {target}/compose.yaml -f {target}/compose.override.yaml up'
        assert len(up) == 1 and files in up[0], up
        assert not any('chown' in c for c in calls), calls
        assert not os.path.exists(os.path.join(home, 'mia')), 'MIA_DIR was ignored'
        # A second run keeps the override it wrote.
        r = run(home, env_extra={'MIA_DIR': target})
        assert r.returncode == 0 and open(override).read() == text, r.stdout + r.stderr
        real = shutil.which('docker')
        if real and subprocess.run([real, 'compose', 'version'], capture_output=True).returncode == 0:
            # The real Compose: the plain command of a later start mounts the host key as the secret.
            cfg = subprocess.run([real, 'compose', '--project-directory', target, 'config', '--format', 'json'],
                                 capture_output=True, text=True, env={**os.environ, 'MIA_MASTER_KEY_FILE': ''})
            assert cfg.returncode == 0, cfg.stderr
            conf = json.loads(cfg.stdout)
            assert [s['source'] for s in conf['services']['mia']['secrets']] == ['mia_master_key'], conf
            assert conf['secrets']['mia_master_key']['file'] == key, conf['secrets']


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
            args = calls[0].split()[:-2]  # `compose --project-directory D -f D/compose.yaml` without `pull mia`
            cfg = subprocess.run([real, *args, 'config', '--services'], capture_output=True, text=True,
                                 env={**os.environ, 'COMPOSE_FILE': foreign})
            assert cfg.returncode == 0 and cfg.stdout.split() == ['mia'], (cfg.stdout, cfg.stderr)


def test_a_foreign_compose_override_without_the_key_stops_the_upgrade():
    """P21 review r2: an operator's own compose.override.yaml is never overwritten. Without the key secret in
    it, a plain `docker compose up` would start without the host key, so the script stops before any start."""
    with tempfile.TemporaryDirectory() as home:
        target = os.path.join(home, 'mia')
        os.makedirs(target)
        with open(os.path.join(target, 'mia_master_key'), 'wb') as f:
            f.write(os.urandom(32))
        own = 'services:\n  mia:\n    environment:\n      TZ: UTC\n'
        with open(os.path.join(target, 'compose.override.yaml'), 'w') as f:
            f.write(own)
        r = run(home)
        assert r.returncode != 0 and 'compose.override.yaml' in r.stderr, r.stdout + r.stderr
        assert open(os.path.join(target, 'compose.override.yaml')).read() == own
        assert not any(' up ' in c + ' ' for c in docker_calls(home)), docker_calls(home)


def test_short_readable_and_documented():
    text = open(SCRIPT, encoding='utf-8').read()
    assert text.startswith('#!/bin/sh\n'), 'install.sh must be POSIX sh (curl ... | sh)'
    assert 'SPDX-License-Identifier: AGPL-3.0-only' in text
    assert len(text.splitlines()) <= 120, 'install.sh is no longer short'
    assert 'set -eu' in text
    if shutil.which('shellcheck'):
        r = subprocess.run(['shellcheck', '-s', 'sh', SCRIPT], capture_output=True, text=True)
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
