#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P0.12: .github/workflows/ci.yml is dispatch/call only, runs on the literal self-hosted
label set, uses the ci-<ref> concurrency group and runs verify:batch; ci:guard and the D-16 trigger check in
invariants:check pass on it and catch a planted push trigger or hosted runner. Run: python3 this file"""
import os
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
    return subprocess.run([sys.executable, os.path.join(HERE, 'ci_guard.py'), '--root', root],
                          capture_output=True, text=True).returncode


def test_shape():
    data = yaml.safe_load(open(CI, encoding='utf-8'))
    on = data.get('on', data.get(True))
    assert set(on) == {'workflow_dispatch', 'workflow_call'}, on
    assert data['concurrency']['group'] == 'ci-${{ github.ref }}', data['concurrency']
    assert data['concurrency']['cancel-in-progress'] is True
    assert data['jobs'], 'no jobs'
    for name, job in data['jobs'].items():
        assert job['runs-on'] == ['self-hosted', 'linux', 'mia-ci'], (name, job['runs-on'])
    runs = [s.get('run', '') for job in data['jobs'].values() for s in job.get('steps', [])]
    assert any('infra/scripts/gate verify:batch' in r for r in runs), runs
    for job in data['jobs'].values():
        for s in job.get('steps', []):
            uses = s.get('uses', '')
            assert not uses.startswith('actions/setup-'), f'no toolchain download on the runner: {uses}'


def test_gates_pass_on_real_workflow():
    assert guard(REPO) == 0, 'ci:guard fails on the committed workflow'
    assert invariants_check.check_triggers(REPO) == [], invariants_check.check_triggers(REPO)


def test_planted_violations_fail():
    text = open(CI, encoding='utf-8').read()
    for label, bad in (('push trigger', text.replace('  workflow_dispatch:', '  push:\n  workflow_dispatch:', 1)),
                       ('hosted runner', text.replace('runs-on: [self-hosted, linux, mia-ci]', 'runs-on: ubuntu-latest', 1))):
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
    for t in (test_shape, test_gates_pass_on_real_workflow, test_planted_violations_fail):
        try:
            t()
            print(f'PASS {t.__name__}')
        except Exception as e:  # report every case, not only the first failure
            fails += 1
            print(f'FAIL {t.__name__}: {e!r}')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
