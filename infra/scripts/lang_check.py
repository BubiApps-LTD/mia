#!/usr/bin/env python3
"""lang:check (U-07): every text in the repo is English.

Scans tracked and new (not ignored) text files for letters that exist only in Turkish
(g-breve, dotless i, dotted capital I, s-cedilla). Exempt paths are listed in EXEMPT with the
reason; a single line can opt out with the marker `lang-check: allow` (used where a doc must quote
a marker that the workflow tooling parses). See ADR-0024.

Usage: lang_check.py [--root .] [paths...]   Exit: 0 clean · 1 violation
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys

TURKISH = re.compile('[\u011f\u011e\u0131\u0130\u015f\u015e]')
ALLOW = 'lang-check: allow'
EXEMPT = [
    # blueprint-system tracking files: the /faz workflow writes its Turkish markers here (ADR-0024)
    'TODO.md', 'RUNLOG.md', 'docs/todo/*', 'docs/run-log/*',
    # provenance: the Turkish drafts and reviews the frozen English blueprint was translated from
    'docs/blueprint/drafts/*',
    # vendored verbatim from the blueprint-system skill; upgraded by re-copying (ADR-0024)
    'infra/scripts/next_task.py', 'infra/scripts/doc_budget.py', 'infra/scripts/ci_guard.py',
    'infra/scripts/test_next_task.py', 'infra/scripts/test_doc_budget.py', 'infra/scripts/test_ci_guard.py',
]
BINARY_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.pdf', '.zip', '.gz', '.parquet', '.duckdb',
              '.sqlite', '.woff', '.woff2', '.ttf', '.otf', '.mp4', '.p8'}


def repo_files(root):
    r = subprocess.run(['git', '-C', root, 'ls-files', '--cached', '--others', '--exclude-standard'],
                       capture_output=True, text=True)
    return [f for f in r.stdout.splitlines() if f]


def exempt(path):
    return any(fnmatch.fnmatch(path, pat) for pat in EXEMPT)


def scan(root, files):
    hits = []
    for rel in files:
        if exempt(rel) or os.path.splitext(rel)[1].lower() in BINARY_EXT:
            continue
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            continue
        try:
            text = open(p, encoding='utf-8').read()
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if TURKISH.search(line) and ALLOW not in line:
                hits.append((rel, n, line.strip()[:100]))
    return hits


def main():
    ap = argparse.ArgumentParser(description='U-07: no Turkish text in the repo')
    ap.add_argument('--root', default='.')
    ap.add_argument('paths', nargs='*')
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    files = a.paths or repo_files(root)
    hits = scan(root, files)
    if hits:
        print(f'lang:check FAIL — {len(hits)} line(s) with Turkish text (U-07):')
        for rel, n, line in hits[:40]:
            print(f'  {rel}:{n}: {line}')
        return 1
    print(f'lang:check PASS ({len(files)} files)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
