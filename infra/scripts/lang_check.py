#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""lang:check (U-07): every text in the repo is English.

Scans tracked and new (not ignored) text files for letters that exist only in Turkish
(g-breve, dotless i, dotted capital I, s-cedilla). Exempt paths are listed in EXEMPT with the
reason; a single line can opt out with the marker `lang-check: allow` (used where a doc must quote
a marker that the workflow tooling parses). See ADR-0024.

Panel UI strings are held to a stricter rule: the panel language is English, so a file under
PANEL_UI (panel source, e2e specs, the HTML shell) may not contain any accented or non-English Latin
letter at all (c-cedilla, o/u-umlaut, a-circumflex and the like), since a Turkish UI string can be
written without the four Turkish-only letters.

The same run applies the hashed forbidden-name scan and the brand vocabulary lint of forbidden_names.py
(P23.04, ADR-0057) to the same files, with no path exemption for the name scan: K1 passes the changed files,
K2 (invariants:check) the whole repository.

Usage: lang_check.py [--root .] [paths...]   Exit: 0 clean · 1 violation
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import forbidden_names  # noqa: E402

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
PANEL_UI = ['panel/src/*', 'panel/e2e/*', 'panel/index.html']
# Latin-1 Supplement and Latin Extended-A/B letters (the multiplication and division signs excluded)
NON_ENGLISH_LETTER = re.compile('[\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u024f]')
BINARY_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.pdf', '.zip', '.gz', '.parquet', '.duckdb',
              '.sqlite', '.woff', '.woff2', '.ttf', '.otf', '.mp4', '.p8'}


def repo_files(root):
    r = subprocess.run(['git', '-C', root, 'ls-files', '--cached', '--others', '--exclude-standard'],
                       capture_output=True, text=True)
    return [f for f in r.stdout.splitlines() if f]


def exempt(path):
    return any(fnmatch.fnmatch(path, pat) for pat in EXEMPT)


def panel_ui(path):
    return any(fnmatch.fnmatch(path, pat) for pat in PANEL_UI)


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
        pattern = NON_ENGLISH_LETTER if panel_ui(rel) else TURKISH
        for n, line in enumerate(text.splitlines(), 1):
            if pattern.search(line) and ALLOW not in line:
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
    brand = forbidden_names.check(root, files)
    if hits:
        print(f'lang:check FAIL — {len(hits)} line(s) with Turkish text (U-07):')
        for rel, n, line in hits[:40]:
            print(f'  {rel}:{n}: {line}')
    if brand:
        print('lang:check FAIL — ADR-0057 brand checks:')
        print('\n'.join(brand[:60]))
    if hits or brand:
        return 1
    print(f'lang:check PASS ({len(files)} files; Turkish text, forbidden names, brand vocabulary)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
