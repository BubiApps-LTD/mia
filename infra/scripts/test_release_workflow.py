#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P12.04: .github/workflows/release.yml is maintainer-dispatched only, runs on the literal
hosted runner label, after the whole of ci.yml, and does buildx multi-arch push, cosign signature, SBOM and GitHub Release notes; untrusted
values reach shell only through env; ci:guard and the D-16 trigger check pass on it and catch a planted tag push
trigger, a self-hosted or larger runner, an unpinned or foreign action; release_prep.py accepts a consistent v* tag and refuses a branch ref, a bad tag, a
version mismatch and a missing CHANGELOG section. Run: python3 this file"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import invariants_check  # noqa: E402
import release_prep  # noqa: E402

REPO = os.path.abspath(os.path.join(HERE, '../..'))
WF = os.path.join(REPO, '.github/workflows/release.yml')


def guard(root):
    return subprocess.run([sys.executable, os.path.join(HERE, 'hosted_ci_guard.py'), '--root', root],
                          capture_output=True, text=True).returncode


def load():
    data = yaml.safe_load(open(WF, encoding='utf-8'))
    return data, data['jobs']['release']


def test_shape():
    data, job = load()
    on = data.get('on', data.get(True))
    assert set(on) == {'workflow_dispatch'}, on
    assert data['permissions'] == {'contents': 'read'}, data['permissions']
    assert data['concurrency'] == {'group': 'release-${{ github.ref }}', 'cancel-in-progress': False}
    assert list(data['jobs']) == ['prepare', 'verify', 'release'], list(data['jobs'])
    assert data['jobs']['verify'] == {'needs': 'prepare', 'uses': './.github/workflows/ci.yml'}, data['jobs']['verify']
    assert job['needs'] == 'verify', 'nothing is published before every K2 part and the smoke test passed'
    assert job['runs-on'] == 'ubuntu-24.04', job['runs-on']
    assert job['permissions'] == {'contents': 'write', 'packages': 'write', 'id-token': 'write'}
    assert job['env']['PLATFORMS'] == 'linux/amd64,linux/arm64'
    steps = job['steps']
    for s in steps:
        uses = s.get('uses', '')
        if uses.startswith('actions/checkout'):
            assert s['with']['persist-credentials'] is False
    runs = [s.get('run', '') for s in steps]
    order = ['release_prep.py', 'docker login ghcr.io', 'docker buildx build',
             'cosign sign --yes', '"$SYFT" scan', 'cosign attest', 'gh release create']
    idx = [next((i for i, r in enumerate(runs) if k in r), -1) for k in order]
    assert -1 not in idx, dict(zip(order, idx))
    assert idx == sorted(idx), f'steps out of order: {dict(zip(order, idx))}'
    build = runs[idx[2]]
    assert '--platform "$PLATFORMS"' in build and '--push' in build and '--metadata-file' in build
    assert '@$DIGEST' in runs[idx[3]], 'cosign must sign the pushed digest, not a tag'
    assert '--verify-tag' in runs[idx[6]] and '--notes-file' in runs[idx[6]] and '.spdx.json' in runs[idx[6]]
    assert steps[-1]['if'] == 'always()' and 'docker logout' in steps[-1]['run']


def test_no_expression_in_shell():
    _, job = load()
    for s in job['steps']:
        assert '${{' not in s.get('run', ''), f'expression interpolated into shell in step {s.get("name")}'


def test_shellcheck_steps():
    if not shutil.which('shellcheck'):
        print('  (shellcheck not installed; step scripts not linted)')
        return
    _, job = load()
    for s in job['steps']:
        if 'run' not in s:
            continue
        r = subprocess.run(['shellcheck', '-s', 'bash', '-e', 'SC2154', '-'], input='#!/bin/bash\n' + s['run'],
                           capture_output=True, text=True)
        assert r.returncode == 0, (s['name'], r.stdout)


def test_gates_pass_on_real_workflow():
    assert guard(REPO) == 0, 'ci:guard fails on the committed workflows'
    assert invariants_check.check_triggers(REPO) == [], invariants_check.check_triggers(REPO)


def test_planted_violations_fail():
    text = open(WF, encoding='utf-8').read()
    probes = (('tag push trigger', text.replace('  workflow_dispatch:', "  push:\n    tags: ['v*']\n  workflow_dispatch:", 1)),
              ('self-hosted runner', text.replace('runs-on: ubuntu-24.04', 'runs-on: [self-hosted, linux]', 1)),
              ('larger runner', text.replace('runs-on: ubuntu-24.04', 'runs-on: ubuntu-24.04-16core', 1)),
              ('unpinned action', re.sub(r'actions/checkout@[0-9a-f]{40}', 'actions/checkout@v7', text, count=1)),
              ('foreign action', text.replace('uses: actions/checkout@', 'uses: someone/checkout@', 1)),
              ('write token', text.replace('permissions:\n  contents: read', 'permissions:\n  contents: write', 1)))
    for label, bad in probes:
        assert bad != text, f'probe {label} did not change the file'
        root = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(root, '.github/workflows'))
            open(os.path.join(root, '.github/workflows/release.yml'), 'w', encoding='utf-8').write(bad)
            caught = bool(invariants_check.check_triggers(root)) or guard(root) != 0
            assert caught, f'planted {label} not caught'
        finally:
            shutil.rmtree(root)


def fake_root(version='1.2.0', changelog_version='1.2.0', body='### Added\n\n- A thing.\n'):
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, 'backend/mia'))
    os.makedirs(os.path.join(root, 'panel'))
    open(os.path.join(root, 'backend/pyproject.toml'), 'w').write(f'[project]\nname = "mia"\nversion = "{version}"\n')
    open(os.path.join(root, 'backend/mia/__init__.py'), 'w').write(f'__version__ = "{version}"\n')
    open(os.path.join(root, 'panel/package.json'), 'w').write(f'{{"name": "panel", "version": "{version}"}}\n')
    open(os.path.join(root, 'CHANGELOG.md'), 'w').write(
        f'# Changelog\n\n## [Unreleased]\n\n## [{changelog_version}] - 2026-11-02\n\n{body}\n'
        f'## [1.1.0] - 2026-10-01\n\n- Old.\n\n[Unreleased]: https://example.invalid\n')
    return root


def refused(ref, root):
    try:
        release_prep.prepare(ref, root)
    except ValueError as e:
        return str(e)
    return None


def test_release_prep():
    root = fake_root()
    try:
        out, notes = release_prep.prepare('refs/tags/v1.2.0', root)
        img = release_prep.IMAGE
        assert out['version'] == '1.2.0' and out['prerelease'] == 'false' and out['tag'] == 'v1.2.0'
        assert out['tags'] == f'{img}:1.2.0,{img}:1.2,{img}:latest', out['tags']
        assert notes.startswith('### Added\n\n- A thing.') and '- Old.' not in notes, notes
        assert f'{img}:1.2.0' in notes and 'cosign verify' in notes and 'SBOM' in notes
        assert refused('refs/heads/main', root) and 'not a tag' in refused('refs/heads/main', root)
        for bad in ('1.2.0', 'v1.2', 'v01.2.0', 'v1.2.0+build.5', 'release-1.2.0'):
            assert refused(bad, root), f'{bad} accepted'
        assert 'has version' in refused('v1.3.0', root)
        # CLI writes notes and GITHUB_OUTPUT lines
        notes_file = os.path.join(root, 'notes.md')
        r = subprocess.run([sys.executable, os.path.join(HERE, 'release_prep.py'), '--ref', 'v1.2.0', '--root', root,
                            '--notes', notes_file], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert re.search(r'^version=1\.2\.0$', r.stdout, re.M) and os.path.exists(notes_file)
        r = subprocess.run([sys.executable, os.path.join(HERE, 'release_prep.py'), '--ref', 'v9.9.9', '--root', root],
                           capture_output=True, text=True)
        assert r.returncode == 1 and 'FAIL release:prep' in r.stderr and not r.stdout
    finally:
        shutil.rmtree(root)
    root = fake_root(version='2.0.0-rc.1', changelog_version='2.0.0-rc.1')
    try:
        out, _ = release_prep.prepare('v2.0.0-rc.1', root)
        assert out['prerelease'] == 'true' and out['tags'] == f'{release_prep.IMAGE}:2.0.0-rc.1', out
    finally:
        shutil.rmtree(root)
    for root in (fake_root(changelog_version='1.1.9'), fake_root(body='')):
        try:
            assert 'CHANGELOG.md' in (refused('v1.2.0', root) or ''), 'missing/empty section accepted'
        finally:
            shutil.rmtree(root)


def test_every_locked_package_has_wheels_for_both_image_platforms():
    # M19: ripgrep 15.1.0 had no Linux arm64 wheel, so the slim build stage tried to compile it and the release failed
    import tomllib
    with open(os.path.join(REPO, 'backend/uv.lock'), 'rb') as f:
        packages = tomllib.load(f)['package']
    missing = []
    for p in packages:
        wheels = [w['url'].rsplit('/', 1)[1] for w in p.get('wheels', [])]
        if not wheels or any(w.endswith('-none-any.whl') for w in wheels) or p['name'] == 'pywin32':  # Windows only
            continue
        missing += [f'{p["name"]} {p["version"]}: {arch}' for arch in ('x86_64', 'aarch64')
                    if not any('linux' in w and arch in w for w in wheels)]
    assert missing == [], missing


def test_repo_versions_agree():
    versions = set(release_prep.code_versions(REPO).values())
    assert len(versions) == 1, f'version files disagree: {release_prep.code_versions(REPO)}'


def main():
    fails = 0
    for t in (test_shape, test_no_expression_in_shell, test_shellcheck_steps, test_gates_pass_on_real_workflow,
              test_planted_violations_fail, test_release_prep,
              test_every_locked_package_has_wheels_for_both_image_platforms, test_repo_versions_agree):
        try:
            t()
            print(f'PASS {t.__name__}')
        except Exception as e:  # report every case, not only the first failure
            fails += 1
            print(f'FAIL {t.__name__}: {e!r}')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
