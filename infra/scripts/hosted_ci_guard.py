#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""ci:guard (D-16, ADR-0066): workflows run only on GitHub's standard hosted Linux runner, free for a public repo.

Checks every .github/workflows/*.yml|yaml:
  H1  each job's `runs-on` is the literal `ubuntu-24.04` or `ubuntu-24.04-arm`: no expression, no larger (billed) runner, no self-hosted
      machine (fork code must never reach one of the maintainers' machines);
  H2  no reusable workflow of another repository; a local `./.github/workflows/x.yml` is scanned itself;
  H3  an action outside this repository comes from an allowed owner and is pinned to a full commit SHA;
  H4  each workflow sets top-level `permissions` with no write scope; a job asks for what it needs;
  H5  `actions/upload-artifact` keeps artifacts at most 3 days.
The triggers (never push, pull_request or pull_request_target) are checked in invariants_check.py.

Usage: hosted_ci_guard.py [--root .]   Exit: 0 clean · 6 violation · 1 unreadable workflow
"""
import argparse
import glob
import os
import re
import sys

import yaml

RUNNERS = ('ubuntu-24.04', 'ubuntu-24.04-arm')
OWNERS = ('actions', 'astral-sh', 'docker', 'sigstore', 'anchore')
PINNED = re.compile(r'^(?P<owner>[\w.-]+)/[\w./-]+@[0-9a-f]{40}$')


def check(data, rel):
    out = []
    perms = data.get('permissions')
    if not isinstance(perms, dict) or 'write' in perms.values():
        out.append(f'{rel}: top-level permissions must be set, read only (H4)')
    for name, job in (data.get('jobs') or {}).items():
        uses = job.get('uses')
        if uses is not None:
            if not str(uses).startswith('./'):
                out.append(f'{rel}: job {name} calls a workflow of another repository: {uses} (H2)')
            continue
        if job.get('runs-on') not in RUNNERS:
            out.append(f'{rel}: job {name} runs on {job.get("runs-on")!r}, not one of the literals {RUNNERS} (H1)')
        for step in job.get('steps') or []:
            action = step.get('uses')
            if action is None or action.startswith('./'):
                continue
            m = PINNED.match(action)
            if not m or m['owner'] not in OWNERS:
                out.append(f'{rel}: job {name} uses {action}: allowed owner and full commit SHA needed (H3)')
            if action.startswith('actions/upload-artifact@'):
                days = (step.get('with') or {}).get('retention-days')
                if not isinstance(days, int) or not 1 <= days <= 3:
                    out.append(f'{rel}: job {name}: upload-artifact needs retention-days 1 to 3 (H5)')
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--root', default='.')
    root = ap.parse_args().root
    files = sorted(glob.glob(os.path.join(root, '.github/workflows/*.y*ml')))
    problems = []
    for path in files:
        try:
            data = yaml.safe_load(open(path, encoding='utf-8'))
        except (OSError, yaml.YAMLError) as e:
            print(f'ci:guard: {path}: {e}', file=sys.stderr)
            return 1
        problems += check(data if isinstance(data, dict) else {}, os.path.relpath(path, root))
    for p in problems:
        print(f'FAIL {p}')
    if not problems:
        print(f'ci:guard PASS ({len(files)} workflows on {', '.join(RUNNERS)})')
    return 6 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
