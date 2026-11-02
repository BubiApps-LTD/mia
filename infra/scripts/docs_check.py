#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""docs:check: the documentation system stays consistent.

  links       every relative Markdown link resolves (frozen blueprint and drafts excluded)
  map         every heading of the frozen blueprint has a row in docs/reference/blueprint-map.md
  adr         ADR files == ADR index in ARCHITECTURE.md; each ADR has the five required sections
  commands    entries of infra/scripts/gate == the table in docs/development/commands.md
  stamps      every living doc under docs/ starts with a "> Last updated:" line
  budget      doc_budget.py (root file budgets) + next_task.py --check-budget (TODO.md)

Usage: docs_check.py [--root .]   Exit: 0 clean · 1 problem
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BLUEPRINT = 'docs/blueprint/mia-blueprint-v1.md'
MAP = 'docs/reference/blueprint-map.md'
ADR_DIR = 'docs/architecture/adr'
ADR_SECTIONS = ('Context', 'Decision', 'Alternatives', 'Consequences', 'Enforcement')
# site pages link by route (/install/), validated by the site build (site:check)
LINK_SKIP = ['docs/blueprint/drafts/*', BLUEPRINT, 'site/*']
STAMP_SKIP = ['docs/blueprint/*', 'docs/run-log/*', 'docs/todo/*']
LINK_RE = re.compile(r'(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)')


def md_files(root):
    r = subprocess.run(['git', '-C', root, 'ls-files', '--cached', '--others', '--exclude-standard', '*.md'],
                       capture_output=True, text=True)
    return sorted(f for f in r.stdout.splitlines() if f and os.path.isfile(os.path.join(root, f)))


def strip_code(text):
    text = re.sub(r'```.*?```', '', text, flags=re.S)
    return re.sub(r'`[^`\n]*`', '', text)


def check_links(root, files):
    problems = []
    for rel in files:
        if any(fnmatch.fnmatch(rel, p) for p in LINK_SKIP):
            continue
        text = strip_code(open(os.path.join(root, rel), encoding='utf-8').read())
        for target in LINK_RE.findall(text):
            if re.match(r'^[a-z][a-z0-9+.-]*:', target) or target.startswith('#'):
                continue
            path = target.split('#')[0]
            full = os.path.normpath(os.path.join(root, os.path.dirname(rel), path))
            if not os.path.exists(full):
                problems.append(f'{rel}: broken link -> {target}')
    return problems


def blueprint_keys(root):
    keys = []
    for line in open(os.path.join(root, BLUEPRINT), encoding='utf-8'):
        m = re.match(r'^## (\d+)\. ', line) or re.match(r'^### (\d+\.\d+) ', line)
        if m:
            keys.append('§' + m.group(1))
            continue
        m = re.match(r'^### (P\d+) — ', line)
        if m:
            keys.append('§24 ' + m.group(1))
    return keys


def check_map(root):
    p = os.path.join(root, MAP)
    if not os.path.isfile(p):
        return [f'{MAP}: missing']
    rows = {}
    for line in open(p, encoding='utf-8'):
        m = re.match(r'^\|\s*(§[^|]+?)\s*\|[^|]*\|([^|]*)\|\s*([^|]*?)\s*\|', line)
        if m:
            rows[m.group(1)] = (m.group(2), m.group(3))
    problems = []
    for k in blueprint_keys(root):
        if k not in rows:
            problems.append(f'{MAP}: no row for blueprint {k}')
        elif 'MISSING' in rows[k][0] or rows[k][1].lower() not in ('yes', 'partial'):
            problems.append(f'{MAP}: {k} has no complete target')
    return problems


def check_adrs(root):
    d = os.path.join(root, ADR_DIR)
    files = sorted(f for f in os.listdir(d) if re.match(r'^\d{4}-.+\.md$', f)) if os.path.isdir(d) else []
    arch = os.path.join(root, 'ARCHITECTURE.md')
    index = set(re.findall(r'adr/(\d{4}-[^)#]+\.md)', open(arch, encoding='utf-8').read())) if os.path.isfile(arch) else set()
    problems = [f'ARCHITECTURE.md: ADR index misses {f}' for f in files if f not in index]
    problems += [f'ARCHITECTURE.md: ADR index lists missing file {f}' for f in sorted(index - set(files))]
    for f in files:
        text = open(os.path.join(d, f), encoding='utf-8').read()
        missing = [s for s in ADR_SECTIONS if not re.search(rf'^## {s}\b', text, re.M)]
        if missing:
            problems.append(f'{ADR_DIR}/{f}: missing sections {missing}')
    return problems


def check_commands(root):
    gate = open(os.path.join(root, 'infra/scripts/gate'), encoding='utf-8').read()
    entries = set(re.findall(r'^  ([a-z][a-z:]*)\)', gate, re.M))
    doc = os.path.join(root, 'docs/development/commands.md')
    if not os.path.isfile(doc):
        return ['docs/development/commands.md: missing']
    documented = set(re.findall(r'^\|\s*`([a-z][a-z:]*)`\s*\|', open(doc, encoding='utf-8').read(), re.M))
    problems = [f'commands.md: `{e}` exists in infra/scripts/gate but is not documented' for e in sorted(entries - documented)]
    problems += [f'commands.md: `{e}` is documented but infra/scripts/gate has no such entry' for e in sorted(documented - entries)]
    return problems


def check_stamps(root, files):
    problems = []
    for rel in files:
        if not rel.startswith('docs/') or any(fnmatch.fnmatch(rel, p) for p in STAMP_SKIP):
            continue
        head = open(os.path.join(root, rel), encoding='utf-8').read().splitlines()[:6]
        if not any(l.startswith('> Last updated:') for l in head):
            problems.append(f'{rel}: no "> Last updated: YYYY-MM-DD — <task ID>" line at the top')
    return problems


def check_budget(root):
    problems = []
    for cmd in ([sys.executable, os.path.join(HERE, 'doc_budget.py'), '--root', root],
                [sys.executable, os.path.join(HERE, 'next_task.py'), '--todo', os.path.join(root, 'TODO.md'),
                 '--check-budget']):
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            problems.append((r.stdout + r.stderr).strip())
    return problems


def main():
    ap = argparse.ArgumentParser(description='Documentation system consistency')
    ap.add_argument('--root', default='.')
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    files = md_files(root)
    checks = [('links', check_links(root, files)), ('map', check_map(root)), ('adr', check_adrs(root)),
              ('commands', check_commands(root)), ('stamps', check_stamps(root, files)),
              ('budget', check_budget(root))]
    fail = False
    for name, problems in checks:
        print(f"{'FAIL' if problems else 'PASS'} {name}")
        for p in problems[:30]:
            print('  ✗ ' + p.replace('\n', '\n    '))
        fail = fail or bool(problems)
    return 1 if fail else 0


if __name__ == '__main__':
    sys.exit(main())
