#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""container:check (S-07): the shipped container settings keep the runtime locked down.

deploy/compose.yaml, service `mia`:
  user 10001 · read_only root · tmpfs /tmp · no-new-privileges · not privileged · every published port
  bound to 127.0.0.1 (remote access only through the HTTPS profile, S-09) · secret `mia_master_key`
  declared and mounted · the only writable mount is /data.
Dockerfile: multi-stage, the last stage runs as USER 10001, EXPOSE 8790.

Usage: container_check.py [--root .]   Exit: 0 clean · 1 violation
"""
import argparse
import os
import re
import sys

COMPOSE = 'deploy/compose.yaml'
DOCKERFILE = 'Dockerfile'
SERVICE = 'mia'
UID = '10001'
PORT = '8790'
SECRET = 'mia_master_key'
WRITABLE = {'/data'}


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
    mounted = [s.get('source') if isinstance(s, dict) else s for s in svc.get('secrets') or []]
    if SECRET not in mounted or SECRET not in (data.get('secrets') or {}):
        p.append(f'{COMPOSE}: secret {SECRET} must be declared and mounted')
    for entry in svc.get('volumes') or []:
        target, ro = _mount_target(entry)
        if target not in WRITABLE and not ro:
            p.append(f'{COMPOSE}: writable mount {target!r} not allowed (only /data and /tmp are writable)')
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


def check(root):
    return check_compose(root) + check_dockerfile(root)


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
