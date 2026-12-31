#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P0.12 and ADR-0066: .github/workflows/ci.yml is dispatch/call only, runs on the literal
hosted label, uses the ci-<ref> concurrency group and runs every part of verify:batch and verify:smoke; ci:guard
and the D-16 trigger check in invariants:check pass on it and catch a planted push trigger, a self-hosted or larger
runner, an unpinned or foreign action. Run: python3 this file"""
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

REPO = os.path.abspath(os.path.join(HERE, '../..'))
CI = os.path.join(REPO, '.github/workflows/ci.yml')


def guard(root):
    return subprocess.run([sys.executable, os.path.join(HERE, 'hosted_ci_guard.py'), '--root', root],
                          capture_output=True, text=True).returncode


def test_shape():
    data = yaml.safe_load(open(CI, encoding='utf-8'))
    on = data.get('on', data.get(True))
    assert set(on) == {'workflow_dispatch', 'workflow_call'}, on
    assert data['concurrency']['group'] == 'ci-${{ github.ref }}', data['concurrency']
    assert data['concurrency']['cancel-in-progress'] is True
    assert data['jobs'], 'no jobs'
    for name, job in data['jobs'].items():
        want = 'ubuntu-24.04-arm' if name == 'smoke-arm64' else 'ubuntu-24.04'
        assert job['runs-on'] == want, (name, job['runs-on'])
    runs = [s.get('run', '') for job in data['jobs'].values() for s in job.get('steps', [])]
    assert any('infra/scripts/gate verify:batch' in r for r in runs), runs
    assert sum('infra/scripts/gate verify:smoke' in r for r in runs) == 2, 'the smoke test runs on both architectures'


def test_the_matrix_names_every_part_of_k2():
    text = open(os.path.join(REPO, 'infra/scripts/verify.sh'), encoding='utf-8').read()
    parts = re.search(r'^VERIFY_PARTS="([^"]+)"$', text, re.M)[1].split()
    job = yaml.safe_load(open(CI, encoding='utf-8'))['jobs']['verify']
    # perf:bench needs a quiet reference machine: only local K2 runs it (ADR-0066)
    assert job['strategy']['matrix']['part'] == [p for p in parts if p != 'perf'], 'ci.yml and verify.sh name different parts'
    assert job['strategy']['fail-fast'] is False
    shards = int(re.search(r'^PYTEST_SHARDS=(\d+)$', text, re.M)[1])
    assert [p for p in parts if p.startswith('pytest-')] == [f'pytest-{n}' for n in range(1, shards + 1)], parts
    r = subprocess.run(['bash', os.path.join(REPO, 'infra/scripts/verify.sh'), 'batch'], capture_output=True, text=True,
                       env=dict(os.environ, VERIFY_PART='nope'))
    assert r.returncode == 2 and 'unknown VERIFY_PART' in r.stderr, r


def test_gates_pass_on_real_workflow():
    assert guard(REPO) == 0, 'ci:guard fails on the committed workflow'
    assert invariants_check.check_triggers(REPO) == [], invariants_check.check_triggers(REPO)


def test_planted_violations_fail():
    text = open(CI, encoding='utf-8').read()
    for label, bad in (('push trigger', text.replace('  workflow_dispatch:', '  push:\n  workflow_dispatch:', 1)),
                       ('self-hosted runner', text.replace('runs-on: ubuntu-24.04', 'runs-on: [self-hosted, linux]', 1)),
              ('larger runner', text.replace('runs-on: ubuntu-24.04', 'runs-on: ubuntu-24.04-16core', 1)),
              ('unpinned action', re.sub(r'actions/checkout@[0-9a-f]{40}', 'actions/checkout@v7', text, count=1)),
              ('foreign action', text.replace('uses: actions/checkout@', 'uses: someone/checkout@', 1)),
              ('write token', text.replace('permissions:\n  contents: read', 'permissions:\n  contents: write', 1))):
        assert bad != text, f'probe {label} did not change the file'
        root = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(root, '.github/workflows'))
            open(os.path.join(root, '.github/workflows/ci.yml'), 'w', encoding='utf-8').write(bad)
            caught = bool(invariants_check.check_triggers(root)) or guard(root) != 0
            assert caught, f'planted {label} not caught'
        finally:
            shutil.rmtree(root)


def main():
    fails = 0
    for t in (test_shape, test_the_matrix_names_every_part_of_k2, test_gates_pass_on_real_workflow, test_planted_violations_fail):
        try:
            t()
            print(f'PASS {t.__name__}')
        except Exception as e:  # report every case, not only the first failure
            fails += 1
            print(f'FAIL {t.__name__}: {e!r}')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
