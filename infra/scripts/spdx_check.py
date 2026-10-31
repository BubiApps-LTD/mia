#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""spdx:check (ADR-0017): every source file carries `SPDX-License-Identifier: AGPL-3.0-only`.

A source file is a tracked or new (not ignored) file with a code extension in SOURCE_EXT, or an
extensionless file that starts with a shebang. The identifier must appear within the first
HEADER_LINES lines (after a shebang, a doctype or a triple-slash directive). Exempt paths are listed in
EXEMPT with the reason.

Usage: spdx_check.py [--root .] [paths...]   Exit: 0 clean · 1 violation
"""
import argparse
import fnmatch
import os
import subprocess
import sys

IDENTIFIER = 'SPDX-License-Identifier: AGPL-3.0-only'
HEADER_LINES = 5
SOURCE_EXT = {'.py', '.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.sh', '.bash', '.css', '.html', '.sql'}
EXEMPT = [
    # vendored verbatim from the blueprint-system skill; upgraded by re-copying, never edited (ADR-0024)
    'infra/scripts/next_task.py', 'infra/scripts/doc_budget.py', 'infra/scripts/ci_guard.py',
    'infra/scripts/test_next_task.py', 'infra/scripts/test_doc_budget.py', 'infra/scripts/test_ci_guard.py',
]


def repo_files(root):
    r = subprocess.run(['git', '-C', root, 'ls-files', '--cached', '--others', '--exclude-standard'],
                       capture_output=True, text=True)
    return [f for f in r.stdout.splitlines() if f]


def is_source(root, rel):
    if any(fnmatch.fnmatch(rel, pat) for pat in EXEMPT):
        return False
    ext = os.path.splitext(rel)[1].lower()
    if ext in SOURCE_EXT:
        return True
    if ext:
        return False
    try:
        with open(os.path.join(root, rel), 'rb') as f:
            return f.read(2) == b'#!'
    except OSError:
        return False


def check(root, files):
    """Return the source files among `files` that lack the SPDX identifier in their header."""
    missing = []
    for rel in files:
        p = os.path.join(root, rel)
        if not os.path.isfile(p) or not is_source(root, rel):
            continue
        try:
            with open(p, encoding='utf-8') as f:
                head = [next(f, '') for _ in range(HEADER_LINES)]
        except (UnicodeDecodeError, OSError):
            continue
        if not any(IDENTIFIER in line for line in head):
            missing.append(rel)
    return missing


def main():
    ap = argparse.ArgumentParser(description='Every source file carries the AGPL-3.0-only SPDX identifier')
    ap.add_argument('--root', default='.')
    ap.add_argument('paths', nargs='*')
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    files = a.paths or repo_files(root)
    missing = check(root, files)
    if missing:
        print(f'spdx:check FAIL — {len(missing)} source file(s) without `{IDENTIFIER}` in the first '
              f'{HEADER_LINES} lines:')
        for rel in missing[:60]:
            print(f'  {rel}')
        return 1
    print(f'spdx:check PASS ({len(files)} files)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
