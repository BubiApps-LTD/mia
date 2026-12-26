#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P25.08: the MCP registry file `server.json` and the Dockerfile label it needs.

The official MCP registry reads `server.json` (schema 2025-12-11) and verifies an OCI package by the image
label `io.modelcontextprotocol.server.name`, which must equal the file's `name` exactly. The name is
`io.github.BubiApps-LTD/mia`, the description at most 100 characters, the one package the ghcr image pinned to
`[project].version` (the compose default, P21.07) over streamable HTTP on the local port. container:check runs
server_json.problems() when the file exists; this test keeps the file in the repository. Submitting it is an
owner action (TODO manual table). Run: python3 this file"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import container_check  # noqa: E402
import server_json  # noqa: E402


def _copy_root():
    d = tempfile.mkdtemp(dir=os.environ.get('TMPDIR'))
    for rel in ('server.json', 'Dockerfile', 'backend/pyproject.toml'):
        os.makedirs(os.path.dirname(os.path.join(d, rel)) or d, exist_ok=True)
        shutil.copy(os.path.join(REPO, rel), os.path.join(d, rel))
    return d


def _edit(root, change):
    path = os.path.join(root, 'server.json')
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    change(data)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f)


def _problems_after(change):
    root = _copy_root()
    try:
        _edit(root, change)
        return '\n'.join(server_json.problems(root))
    finally:
        shutil.rmtree(root)


def test_repository_file_is_valid():
    assert os.path.isfile(os.path.join(REPO, 'server.json')), 'server.json is missing at the repository root'
    assert server_json.problems(REPO) == [], server_json.problems(REPO)
    with open(os.path.join(REPO, 'server.json'), encoding='utf-8') as f:
        data = json.load(f)
    assert data['name'] == 'io.github.BubiApps-LTD/mia'
    assert data['$schema'].endswith('/2025-12-11/server.schema.json')
    assert os.path.getsize(os.path.join(REPO, 'server.json')) <= 128 * 1024
    # container:check runs it, so a Dockerfile or server.json change is checked in K1
    assert container_check.check(REPO) == [], container_check.check(REPO)


def test_name_pattern():
    assert 'name' in _problems_after(lambda d: d.update(name='io.github.someone-else/mia'))
    assert 'name' in _problems_after(lambda d: d.update(name='mia'))
    assert 'name' in _problems_after(lambda d: d.update(name='io.github.BubiApps-LTD/mia server'))


def test_description_at_most_100_characters():
    assert 'description' in _problems_after(lambda d: d.update(description='x' * 101))
    assert _problems_after(lambda d: d.update(description='x' * 100)) == ''
    # characters, not bytes: 100 CJK characters are 300 bytes and still pass
    assert _problems_after(lambda d: d.update(description='東' * 100)) == ''
    assert 'description' in _problems_after(lambda d: d.update(description=''))


def test_package_points_to_ghcr():
    def other_host(d):
        d['packages'][0]['identifier'] = 'docker.io/bubiapps/mia:0.0.0'
    assert 'ghcr.io/bubiapps-ltd/mia' in _problems_after(other_host)

    def latest(d):
        d['packages'][0]['identifier'] = 'ghcr.io/bubiapps-ltd/mia:latest'
    assert 'pinned' in _problems_after(latest)

    def npm(d):
        d['packages'][0]['registryType'] = 'npm'
    assert 'oci' in _problems_after(npm)

    def stdio(d):
        d['packages'][0]['transport'] = {'type': 'stdio'}
    assert 'streamable-http' in _problems_after(stdio)

    assert 'version' in _problems_after(lambda d: d.update(version='9.9.9'))
    assert 'packages' in _problems_after(lambda d: d.update(packages=[]))


def test_dockerfile_label_equals_the_name():
    root = _copy_root()
    try:
        path = os.path.join(root, 'Dockerfile')
        text = open(path, encoding='utf-8').read()
        assert f'io.modelcontextprotocol.server.name="{server_json.NAME}"' in text
        open(path, 'w', encoding='utf-8').write(
            text.replace(f'io.modelcontextprotocol.server.name="{server_json.NAME}"',
                         'io.modelcontextprotocol.server.name="io.github.bubiapps-ltd/mia"'))
        assert 'label' in '\n'.join(server_json.problems(root))
        open(path, 'w', encoding='utf-8').write(
            text.replace(f'io.modelcontextprotocol.server.name="{server_json.NAME}"', 'org.example.other="x"'))
        assert 'label' in '\n'.join(server_json.problems(root))
        # the label belongs to the runtime stage: one in a build stage only is not on the image
        build_only = text.replace(f' \\\n      io.modelcontextprotocol.server.name="{server_json.NAME}"', '')
        build_only = build_only.replace('FROM python:3.13-slim AS backend',
                                        'FROM python:3.13-slim AS backend\n'
                                        f'LABEL io.modelcontextprotocol.server.name="{server_json.NAME}"', 1)
        open(path, 'w', encoding='utf-8').write(build_only)
        assert 'label' in '\n'.join(server_json.problems(root))
        # container:check reports it too
        assert any('label' in p for p in container_check.check_registry(root))
    finally:
        shutil.rmtree(root)


def test_invalid_json_is_reported():
    root = _copy_root()
    try:
        open(os.path.join(root, 'server.json'), 'w').write('{"name": ')
        assert 'not valid JSON' in '\n'.join(server_json.problems(root))
    finally:
        shutil.rmtree(root)


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except AssertionError as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e}')
    sys.exit(1 if failed else 0)
