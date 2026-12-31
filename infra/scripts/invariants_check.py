#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""invariants:check: repository-wide scans for invariants that can be enforced without the app.

  U-01  metrics_guard.py (no business metric names or ratio expressions in warehouse SQL and catalog)
  U-07  lang_check.py (no Turkish text outside the exempt paths)
  ADR-0017  spdx_check.py (every source file carries the AGPL-3.0-only SPDX identifier)
  S-07  container_check.py (deploy/compose.yaml and Dockerfile keep the runtime locked down)
  D-16  hosted_ci_guard.py (GitHub's standard hosted runner only) + CI triggers are only workflow_dispatch/workflow_call
  V-02  catalog_check.py (every warehouse table and column documented, grain/keys agree)
  ADR-0011  instructions_lint.py (no rule tables, thresholds, decisions or formulas in MCP text)
  R-01/T-08  deprecations_check.py (docs/deprecations.yaml matches the connector API version constants)

Further product gates (writes:guard, sandbox:test…) join this list in P0 as they are built.
Usage: invariants_check.py [--root .]   Exit: 0 clean · 1 violation
"""
import argparse
import glob
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ALLOWED_TRIGGERS = {'workflow_dispatch', 'workflow_call'}


def workflow_triggers(path):
    import yaml
    data = yaml.safe_load(open(path, encoding='utf-8')) or {}
    on = data.get('on', data.get(True))  # YAML 1.1 reads a bare `on:` key as True
    if on is None:
        return set()
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return set(on)
    return set(on.keys())


def check_triggers(root):
    problems = []
    for p in sorted(glob.glob(os.path.join(root, '.github/workflows/*.y*ml'))):
        extra = workflow_triggers(p) - ALLOWED_TRIGGERS
        if extra:
            problems.append(f'{os.path.relpath(p, root)}: triggers {sorted(extra)} not allowed '
                            f'(only workflow_dispatch/workflow_call; D-16)')
    return problems


def run(cmd, root):
    r = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def main():
    ap = argparse.ArgumentParser(description='Repository invariant scans')
    ap.add_argument('--root', default='.')
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    fail = 0
    for name, cmd in (('U-01 metrics:guard', [sys.executable, os.path.join(HERE, 'metrics_guard.py'),
                                              '--root', root]),
                      ('U-07 lang:check', [sys.executable, os.path.join(HERE, 'lang_check.py'), '--root', root]),
                      ('ADR-0017 spdx:check', [sys.executable, os.path.join(HERE, 'spdx_check.py'), '--root', root]),
                      ('S-07 container:check', [sys.executable, os.path.join(HERE, 'container_check.py'),
                                                '--root', root]),
                      ('D-16 ci:guard', [sys.executable, os.path.join(HERE, 'hosted_ci_guard.py'), '--root', root]),
                      ('V-02 catalog:check', [sys.executable, os.path.join(HERE, 'catalog_check.py'),
                                              '--root', root]),
                      ('ADR-0011 instructions:lint', [sys.executable, os.path.join(HERE, 'instructions_lint.py'),
                                                      '--root', root]),
                      ('R-01 deprecations:check', [sys.executable, os.path.join(HERE, 'deprecations_check.py'),
                                                   '--root', root])):
        rc, out = run(cmd, root)
        print(f"{'PASS' if rc == 0 else 'FAIL'} {name}")
        if rc:
            fail = 1
            print('  ' + out.replace('\n', '\n  '))
    problems = check_triggers(root)
    print(f"{'FAIL' if problems else 'PASS'} D-16 CI triggers")
    for p in problems:
        print(f'  ✗ {p}')
    return 1 if fail or problems else 0


if __name__ == '__main__':
    sys.exit(main())
