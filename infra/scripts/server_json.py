#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The MCP registry file `server.json` (P25.08; discoverability research, section 8, steps 2 and 3).

Rules: valid JSON, at most 128 KiB, schema 2025-12-11; `name` is NAME (the registry's GitHub namespace for
the BubiApps-LTD organization); `description` 1 to 100 characters; `version` is `[project].version` of
backend/pyproject.toml; exactly one package, `registryType` "oci", identifier IMAGE_REPO pinned to that version
(the compose default, P21.07), over `streamable-http` at the local MCP URL; the runtime stage of the Dockerfile
carries `LABEL io.modelcontextprotocol.server.name="<NAME>"`, which the registry reads to verify the image.
container:check runs problems() when server.json exists (test_server_json.py keeps it in the repository).
Publishing to the registry is an owner action (TODO manual table): nothing here submits anything.

Usage: server_json.py [--root .]   Exit: 0 clean · 1 problem
"""
import argparse
import json
import os
import re
import sys

FILE = 'server.json'
DOCKERFILE = 'Dockerfile'
PYPROJECT = 'backend/pyproject.toml'
NAME = 'io.github.BubiApps-LTD/mia'
NAME_RE = re.compile(r'^[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+$')  # the registry's reverse-DNS/name pattern
SCHEMA = 'https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json'
IMAGE_REPO = 'ghcr.io/bubiapps-ltd/mia'
MCP_URL = 'http://127.0.0.1:8790/mcp'
LABEL = 'io.modelcontextprotocol.server.name'
MAX_DESCRIPTION = 100
MAX_BYTES = 128 * 1024


def project_version(root):
    import tomllib
    try:
        with open(os.path.join(root, PYPROJECT), 'rb') as f:
            return (tomllib.load(f).get('project') or {}).get('version')
    except (OSError, tomllib.TOMLDecodeError):
        return None


def runtime_labels(root):
    """{key: value} of the LABEL instructions of the Dockerfile's last stage (continuation lines joined)."""
    path = os.path.join(root, DOCKERFILE)
    if not os.path.isfile(path):
        return None
    with open(path, encoding='utf-8') as f:
        text = re.sub(r'\\\n', ' ', f.read())
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith('#')]
    stages = [i for i, ln in enumerate(lines) if re.match(r'(?i)FROM\s', ln)]
    last = lines[stages[-1]:] if stages else lines
    labels = {}
    for ln in last:
        if re.match(r'(?i)LABEL\s', ln):
            for k, v in re.findall(r'([\w.-]+)=("[^"]*"|\S+)', ln[len('LABEL'):]):
                labels[k] = v.strip('"')
    return labels


def problems(root):
    path = os.path.join(root, FILE)
    if not os.path.isfile(path):
        return [f'{FILE}: missing (the MCP registry file, P25.08)']
    if os.path.getsize(path) > MAX_BYTES:
        return [f'{FILE}: over {MAX_BYTES} bytes (the registry limit)']
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except ValueError as e:
        return [f'{FILE}: not valid JSON ({e})']
    if not isinstance(data, dict):
        return [f'{FILE}: not a JSON object']
    found = []
    if data.get('$schema') != SCHEMA:
        found.append(f'{FILE}: $schema must be {SCHEMA}')
    name = data.get('name')
    if name != NAME or not NAME_RE.match(str(name)):
        found.append(f'{FILE}: name must be {NAME} (got {name!r})')
    desc = data.get('description')
    if not isinstance(desc, str) or not 1 <= len(desc) <= MAX_DESCRIPTION:
        n = len(desc) if isinstance(desc, str) else None
        found.append(f'{FILE}: description must be 1 to {MAX_DESCRIPTION} characters (got {n})')
    version = project_version(root)
    if not version or data.get('version') != version:
        found.append(f'{FILE}: version must be [project].version of {PYPROJECT} ({version!r}, got '
                     f'{data.get("version")!r})')
    packages = data.get('packages')
    if not isinstance(packages, list) or len(packages) != 1 or not isinstance(packages[0], dict):
        found.append(f'{FILE}: packages must hold exactly one package, the ghcr image')
    else:
        pkg = packages[0]
        if pkg.get('registryType') != 'oci':
            found.append(f'{FILE}: the package registryType must be oci (got {pkg.get("registryType")!r})')
        ident = str(pkg.get('identifier') or '')
        repo, _, tag = ident.partition(':')
        if repo != IMAGE_REPO:
            found.append(f'{FILE}: the package must be {IMAGE_REPO} (got {ident!r})')
        elif tag != version:
            found.append(f'{FILE}: the package must be pinned to {IMAGE_REPO}:{version} (got {ident!r})')
        transport = pkg.get('transport') if isinstance(pkg.get('transport'), dict) else {}
        if transport.get('type') != 'streamable-http' or transport.get('url') != MCP_URL:
            found.append(f'{FILE}: the package transport must be streamable-http at {MCP_URL}')
    labels = runtime_labels(root)
    if labels is None:
        found.append(f'{DOCKERFILE}: missing (the {LABEL} label)')
    elif labels.get(LABEL) != NAME:
        found.append(f'{DOCKERFILE}: the runtime stage needs the label {LABEL}="{NAME}" equal to the '
                     f'{FILE} name (got {labels.get(LABEL)!r})')
    return found


def main():
    ap = argparse.ArgumentParser(description='P25.08: the MCP registry file')
    ap.add_argument('--root', default='.')
    found = problems(os.path.abspath(ap.parse_args().root))
    for p in found:
        print(f'FAIL {p}')
    print(f"server.json {'FAIL' if found else 'PASS'}")
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
