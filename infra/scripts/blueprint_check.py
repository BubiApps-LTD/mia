#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""blueprint:check: the frozen blueprint and its Turkish provenance draft are byte-identical to the
SHA-256 values recorded in docs/blueprint/README.md. Changing either needs an ADR, not an edit.

Usage: blueprint_check.py [--root .]   Exit: 0 unchanged · 1 changed or missing
"""
import argparse
import hashlib
import os
import re
import sys

README = 'docs/blueprint/README.md'
ROW = re.compile(r'^\|\s*`([^`]+)`\s*\|\s*`([0-9a-f]{64})`\s*\|')


def recorded(root):
    out = {}
    for line in open(os.path.join(root, README), encoding='utf-8'):
        m = ROW.match(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def check(root):
    rows = recorded(root)
    if not rows:
        return [f'{README}: no "| `path` | `sha256` |" rows found']
    problems = []
    for rel, want in rows.items():
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            problems.append(f'{rel}: missing')
            continue
        got = hashlib.sha256(open(p, 'rb').read()).hexdigest()
        if got != want:
            problems.append(f'{rel}: sha256 {got[:12]}… != recorded {want[:12]}… (frozen file changed; deviations go to an ADR)')
    return problems


def main():
    ap = argparse.ArgumentParser(description='Frozen blueprint integrity')
    ap.add_argument('--root', default='.')
    a = ap.parse_args()
    problems = check(os.path.abspath(a.root))
    if problems:
        print('blueprint:check FAIL')
        for p in problems:
            print(f'  ✗ {p}')
        return 1
    print('blueprint:check PASS (frozen files unchanged)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
