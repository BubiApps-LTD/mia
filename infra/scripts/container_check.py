#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""container:check (S-07): the shipped container settings keep the runtime locked down.

deploy/compose.yaml, service `mia`:
  user 10001 · read_only root · tmpfs /tmp · no-new-privileges · not privileged · every published port
  bound to 127.0.0.1 (remote access only through the HTTPS profile, S-09) · the master key comes from the
  volume `mia-keys` at /keys or the secret `mia_master_key` (P21.01), never from inside /data (S-01: the key
  stays out of the backup) · the only writable mounts are /data and /keys · ulimits nofile soft and hard ≥ 65536 (P11.29) ·
  logging driver `json-file` with `max-size` and `max-file` rotation options (P11.48) · `container_name: mia`
  (the `docker exec mia …` lines, P20.03) · `MIA_LOCAL_URL` is `http://127.0.0.1:<the published host port>` ·
  the image default (`${MIA_IMAGE:-…}`) is ghcr.io/bubiapps-ltd/mia pinned to `[project].version` of
  backend/pyproject.toml, never `latest` or untagged (P21.07).
Dockerfile: multi-stage, the last stage runs as USER 10001, EXPOSE 8790.
MCP registry (P25.08): when server.json exists, server_json.py's rules hold (name, description, the ghcr package
pinned to the project version, the runtime label io.modelcontextprotocol.server.name equal to the name).
Remote access (P10.04, S-09, U-06): `mia` belongs to no profile and every other service declares one, so a
plain `docker compose up` starts one container. Service `caddy` runs only under the `public` profile, with a
read-only root, no-new-privileges, cap_drop ALL, not privileged, without the master key or the `mia-data`
volume. deploy/Caddyfile serves `{$MIA_DOMAIN}` with automatic HTTPS (no `auto_https off`, no `http://` site)
and proxies only to mia:8790.

Usage: container_check.py [--root .]   Exit: 0 clean · 1 violation
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

COMPOSE = 'deploy/compose.yaml'
CADDYFILE = 'deploy/Caddyfile'
PROXY = 'caddy'
PROXY_PROFILE = 'public'
DATA_VOLUME = 'mia-data'
DOCKERFILE = 'Dockerfile'
SERVICE = 'mia'
UID = '10001'
PORT = '8790'
SECRET = 'mia_master_key'
KEYS_DIR = '/keys'
KEYS_VOLUME = 'mia-keys'
WRITABLE = {'/data', KEYS_DIR}
NOFILE_MIN = 65536
IMAGE_REPO = 'ghcr.io/bubiapps-ltd/mia'
PYPROJECT = 'backend/pyproject.toml'


def _mount_target(entry):
    """Return (target, read_only) for a short or long volume entry."""
    if isinstance(entry, dict):
        return entry.get('target'), bool(entry.get('read_only'))
    parts = str(entry).split(':')
    if len(parts) == 1:
        return parts[0], False
    return parts[1], len(parts) > 2 and 'ro' in parts[2].split(',')


def check_compose(root):
    import yaml
    path = os.path.join(root, COMPOSE)
    if not os.path.isfile(path):
        return [f'{COMPOSE}: missing']
    data = yaml.safe_load(open(path, encoding='utf-8')) or {}
    svc = (data.get('services') or {}).get(SERVICE)
    if not isinstance(svc, dict):
        return [f'{COMPOSE}: service `{SERVICE}` missing']
    p = []
    if str(svc.get('user', '')).split(':')[0] != UID:
        p.append(f'{COMPOSE}: user must be {UID} (got {svc.get("user")!r})')
    if svc.get('read_only') is not True:
        p.append(f'{COMPOSE}: read_only must be true')
    tmpfs = svc.get('tmpfs') or []
    tmpfs = [tmpfs] if isinstance(tmpfs, str) else tmpfs
    if not any(str(t).split(':')[0] == '/tmp' for t in tmpfs):
        p.append(f'{COMPOSE}: tmpfs must include /tmp')
    if not any(str(o).replace('=', ':') in ('no-new-privileges', 'no-new-privileges:true')
               for o in svc.get('security_opt') or []):
        p.append(f'{COMPOSE}: security_opt must include no-new-privileges:true')
    if svc.get('privileged'):
        p.append(f'{COMPOSE}: privileged is not allowed')
    for port in svc.get('ports') or []:
        host_ip = port.get('host_ip') if isinstance(port, dict) else (
            str(port).split(':')[0] if str(port).count(':') >= 2 else None)
        if host_ip != '127.0.0.1':
            p.append(f'{COMPOSE}: port {port!r} must bind 127.0.0.1 (remote access only over HTTPS, S-09)')
    key_problems, reported = check_master_key(svc, data)
    p += key_problems
    for entry in svc.get('volumes') or []:
        target, ro = _mount_target(entry)
        if target not in WRITABLE and not ro and target not in reported:
            p.append(f'{COMPOSE}: writable mount {target!r} not allowed (only /data, /keys and /tmp are writable)')
    p += check_nofile(svc)
    p += check_logging(svc)
    p += check_local_url(svc)
    p += check_image(root, svc)
    if svc.get('profiles'):
        p.append(f'{COMPOSE}: `{SERVICE}` must not declare profiles: the default `up` starts it alone (U-06)')
    services = data.get('services') or {}
    for name, other in services.items():
        if name not in (SERVICE, PROXY) and not (isinstance(other, dict) and other.get('profiles')):
            p.append(f'{COMPOSE}: {name}: needs a profile; the default `up` starts only `{SERVICE}` (U-06)')
    return p + check_proxy(services.get(PROXY))


def _inside_data(path):
    return str(path or '').rstrip('/').startswith('/data/')


def check_master_key(svc, data):
    """P21.01 (S-01): the key volume `mia-keys` at /keys or the secret; never inside /data (the backup).

    Returns the problems and the mount targets they already name (the writable-mount check skips those).
    """
    p, reported = [], set()
    mounted = [s.get('source') if isinstance(s, dict) else s for s in svc.get('secrets') or []]
    has_secret = SECRET in mounted and SECRET in (data.get('secrets') or {})
    if SECRET in mounted and not has_secret:
        p.append(f'{COMPOSE}: secret {SECRET} is mounted but not declared')
    has_volume = False
    for entry in svc.get('volumes') or []:
        target, _ro = _mount_target(entry)
        source = _source(entry)
        if source == KEYS_VOLUME and target != KEYS_DIR:
            p.append(f'{COMPOSE}: volume {KEYS_VOLUME} must mount at {KEYS_DIR} (got {target!r})')
            reported.add(target)
        elif source == DATA_VOLUME and target != '/data':
            p.append(f'{COMPOSE}: {DATA_VOLUME} must not mount at {target!r}: the key stays out of the data '
                     'volume and its backup (S-01)')
            reported.add(target)
        elif _inside_data(target):
            p.append(f'{COMPOSE}: mount {target!r} sits inside /data: a key there would land in the backup (S-01)')
            reported.add(target)
        elif target == KEYS_DIR:
            has_volume = True
            if source == KEYS_VOLUME and KEYS_VOLUME not in (data.get('volumes') or {}):
                p.append(f'{COMPOSE}: volume {KEYS_VOLUME} must be declared under the top-level volumes')
    env = svc.get('environment') or {}
    if isinstance(env, list):
        env = dict(str(e).split('=', 1) if '=' in str(e) else (str(e), None) for e in env)
    key_path = env.get('MIA_MASTER_KEY_PATH')
    if key_path and (_inside_data(key_path) or str(key_path).rstrip('/') == '/data'):
        p.append(f'{COMPOSE}: MIA_MASTER_KEY_PATH {key_path!r} sits inside /data: the key would land in the '
                 'backup (S-01)')
    if not p and not has_secret and not has_volume:
        p.append(f'{COMPOSE}: the master key needs the secret {SECRET} or the volume {KEYS_VOLUME} at '
                 f'{KEYS_DIR} (S-01)')
    return p, reported


def _host_port(entry):
    """The host side of a `127.0.0.1:<host>:<container>` port entry (it may be `${MIA_PORT:-8790}`)."""
    if isinstance(entry, dict):
        return str(entry.get('published', ''))
    text = str(entry)
    if not text.startswith('127.0.0.1:'):
        return None
    head, _, _container = text[len('127.0.0.1:'):].rpartition(':')
    return head or None


def check_local_url(svc):
    """P20.03: `docker exec mia` needs the fixed name; MIA_LOCAL_URL must name the published host port."""
    p = []
    if svc.get('container_name') != SERVICE:
        p.append(f'{COMPOSE}: container_name must be {SERVICE} (`docker exec {SERVICE} …` in the panel and docs)')
    env = svc.get('environment') or {}
    if isinstance(env, list):
        env = dict(str(e).split('=', 1) if '=' in str(e) else (str(e), None) for e in env)
    local = env.get('MIA_LOCAL_URL')
    published = {_host_port(e) for e in svc.get('ports') or []} - {None}
    if not published:  # nothing bound to 127.0.0.1: the port check above reports it
        return p
    if len(published) != 1 or local != f'http://127.0.0.1:{next(iter(published))}':
        p.append(f'{COMPOSE}: MIA_LOCAL_URL must be http://127.0.0.1:<published host port> '
                 f'(got {local!r}, ports {sorted(published)})')
    return p


def project_version(root):
    """`[project].version` of backend/pyproject.toml, or None."""
    import tomllib
    try:
        with open(os.path.join(root, PYPROJECT), 'rb') as f:
            return (tomllib.load(f).get('project') or {}).get('version')
    except (OSError, tomllib.TOMLDecodeError):
        return None


def check_image(root, svc):
    """P21.07 (J-34): the compose image default is the published image pinned to the project version."""
    image = str(svc.get('image') or '')
    m = re.fullmatch(r'\$\{MIA_IMAGE:-([^}]*)\}', image)
    default = m.group(1) if m else image
    version = project_version(root)
    if not version:
        return [f'{PYPROJECT}: no [project].version to pin the compose image default to']
    want = f'{IMAGE_REPO}:{version}'
    if default != want:
        return [f'{COMPOSE}: image default must be {want} (got {default!r}): pinned to [project].version, '
                'never latest']
    return []


def check_nofile(svc):
    """P11.29: a lake of many pull files needs a high open-file limit; the compose file must set it."""
    nofile = (svc.get('ulimits') or {}).get('nofile') if isinstance(svc.get('ulimits'), dict) else None
    if isinstance(nofile, dict):
        values = [nofile.get('soft'), nofile.get('hard')]
    else:
        values = [nofile, nofile]
    try:
        ok = all(int(v) >= NOFILE_MIN for v in values)
    except (TypeError, ValueError):
        ok = False
    return [] if ok else [f'{COMPOSE}: ulimits nofile soft and hard must be at least {NOFILE_MIN} (got {nofile!r})']


def check_logging(svc):
    """P11.48: container logs must rotate so a host without daemon log-opts cannot fill its disk."""
    cfg = svc.get('logging')
    if not isinstance(cfg, dict):
        return [f'{COMPOSE}: logging must configure json-file log rotation (max-size and max-file)']
    p = []
    if cfg.get('driver') != 'json-file':
        p.append(f'{COMPOSE}: logging driver must be json-file (got {cfg.get("driver")!r})')
    opts = cfg.get('options')
    if not isinstance(opts, dict):
        return p + [f'{COMPOSE}: logging options must set max-size and max-file']
    max_size = opts.get('max-size')
    if not isinstance(max_size, str) or not re.fullmatch(r'[1-9]\d*[kmgKMG]?', max_size.strip()):
        p.append(f'{COMPOSE}: logging options max-size must be set (e.g. "10m", got {max_size!r})')
    max_file = opts.get('max-file')
    try:
        files_ok = not isinstance(max_file, bool) and int(str(max_file).strip()) >= 1
    except (TypeError, ValueError):
        files_ok = False
    if max_file is None or not files_ok:
        p.append(f'{COMPOSE}: logging options max-file must be a positive integer (got {max_file!r})')
    return p


def _source(entry):
    return entry.get('source') if isinstance(entry, dict) else str(entry).split(':')[0]


def check_proxy(proxy):
    """The `public` profile's HTTPS reverse proxy (S-09): locked down and kept away from MIA's key and data."""
    if not isinstance(proxy, dict):
        return [f'{COMPOSE}: service `{PROXY}` (HTTPS reverse proxy of the profile `public`, S-09) missing']
    p = []
    profiles = proxy.get('profiles')
    if not profiles:
        p.append(f'{COMPOSE}: {PROXY}: must belong to the profile `{PROXY_PROFILE}` (U-06)')
    elif list(profiles) != [PROXY_PROFILE]:
        p.append(f'{COMPOSE}: {PROXY}: must run only under the profile `{PROXY_PROFILE}` (got {profiles!r})')
    if proxy.get('read_only') is not True:
        p.append(f'{COMPOSE}: {PROXY}: read_only must be true')
    if not any(str(o).replace('=', ':') in ('no-new-privileges', 'no-new-privileges:true')
               for o in proxy.get('security_opt') or []):
        p.append(f'{COMPOSE}: {PROXY}: security_opt must include no-new-privileges:true')
    if [str(c).upper() for c in proxy.get('cap_drop') or []] != ['ALL']:
        p.append(f'{COMPOSE}: {PROXY}: cap_drop must be [ALL]')
    if proxy.get('privileged'):
        p.append(f'{COMPOSE}: {PROXY}: privileged is not allowed')
    if proxy.get('secrets'):
        p.append(f'{COMPOSE}: {PROXY}: must not mount the secret {SECRET} or any other secret (S-01)')
    if any(_source(v) == DATA_VOLUME for v in proxy.get('volumes') or []):
        p.append(f'{COMPOSE}: {PROXY}: must not mount {DATA_VOLUME} (one data folder, MIA only)')
    return p


def check_caddyfile(root):
    path = os.path.join(root, CADDYFILE)
    if not os.path.isfile(path):
        return [f'{CADDYFILE}: missing (the profile `public` serves it)']
    lines = [ln.split('#', 1)[0].strip() for ln in open(path, encoding='utf-8')]
    lines = [ln for ln in lines if ln]
    p = []
    upstreams = [ln.split()[1:] for ln in lines if ln.split()[0] == 'reverse_proxy']
    if not upstreams or any(u[:1] != ['mia:8790'] or len([w for w in u if w != '{']) != 1 for u in upstreams):
        p.append(f'{CADDYFILE}: every site must use `reverse_proxy mia:8790` and nothing else (got {upstreams!r})')
    if not any('{$MIA_DOMAIN}' in ln and ln.endswith('{') for ln in lines):
        p.append(f'{CADDYFILE}: the site address must be {{$MIA_DOMAIN}} (domain from the environment)')
    if any(re.match(r'auto_https\s+(off|disable_certs)', ln) for ln in lines):
        p.append(f'{CADDYFILE}: auto_https off/disable_certs is not allowed (S-09: HTTPS only)')
    if any(re.match(r'(https?://)?\S*:80\b', ln) or ln.startswith('http://') for ln in lines if ln.endswith('{')):
        p.append(f'{CADDYFILE}: an http:// site is not allowed (S-09: HTTPS only; Caddy redirects port 80 itself)')
    return p


def check_dockerfile(root):
    path = os.path.join(root, DOCKERFILE)
    if not os.path.isfile(path):
        return [f'{DOCKERFILE}: missing']
    lines = [ln.strip() for ln in open(path, encoding='utf-8') if ln.strip() and not ln.lstrip().startswith('#')]
    stages = [i for i, ln in enumerate(lines) if re.match(r'(?i)FROM\s', ln)]
    p = []
    if len(stages) < 2:
        p.append(f'{DOCKERFILE}: must be multi-stage (build stages + a slim runtime stage)')
    last = lines[stages[-1]:] if stages else lines
    users = [ln.split(None, 1)[1].strip() for ln in last if re.match(r'(?i)USER\s', ln)]
    if not users or users[-1].split(':')[0] != UID:
        p.append(f'{DOCKERFILE}: the runtime stage must end with USER {UID}')
    exposed = [w for ln in last if re.match(r'(?i)EXPOSE\s', ln) for w in ln.split()[1:]]
    if PORT not in [e.split('/')[0] for e in exposed]:
        p.append(f'{DOCKERFILE}: the runtime stage must EXPOSE {PORT}')
    return p


def check_registry(root):
    """P25.08: the MCP registry file and the Dockerfile label that names the image, when server.json exists."""
    import server_json
    return server_json.problems(root) if os.path.isfile(os.path.join(root, server_json.FILE)) else []


def check(root):
    return check_compose(root) + check_caddyfile(root) + check_dockerfile(root) + check_registry(root)


def main():
    ap = argparse.ArgumentParser(description='S-07 container settings check')
    ap.add_argument('--root', default='.')
    problems = check(os.path.abspath(ap.parse_args().root))
    for prob in problems:
        print(f'  ✗ {prob}')
    print(f"container:check {'FAIL' if problems else 'PASS'}")
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
