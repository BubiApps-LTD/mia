#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""deprecations:check (R-01, T-08): `docs/deprecations.yaml` and the connectors' API version constants agree.

T-08 keeps each external API version in one constant inside its connector: a module or class level
string assignment named `API_VERSION` or `<NAME>_API_VERSION` in `backend/mia/connectors/<id>/**.py`
(`base` and `registry` are the framework, not connectors).

`docs/deprecations.yaml` has one entry per (connector, api) under `apis:` with
`connector`, `api`, `version`, `owner`, `checked` (date of the last look at the vendor's notice),
`shutdown` (date, or null when no shutdown is announced) and `source` (https URL of the vendor notice).

Fails when:
  - the file is missing or malformed, an entry lacks a field or has a bad date/URL, or repeats a
    (connector, api) pair, or `checked` lies in the future;
  - a version constant in code has no entry with that connector and version (undocumented version);
  - an entry names a connector that does not exist or a version no constant holds (stale entry);
  - an entry's `shutdown` date is today or earlier: the code still uses a shut-down version.
A shutdown within WARN_DAYS (60, the R-01 maintenance trigger) prints a WARN line but passes.

Usage: deprecations_check.py [--root .] [--today YYYY-MM-DD]   Exit: 0 clean · 1 violation
"""
import argparse
import ast
import datetime as dt
import os
import re
import sys

FILE = 'docs/deprecations.yaml'
CONNECTORS_DIR = 'backend/mia/connectors'
FRAMEWORK = {'base', 'registry'}
FIELDS = ('connector', 'api', 'version', 'owner', 'checked', 'shutdown', 'source')
WARN_DAYS = 60
_CONSTANT = re.compile(r'^(?:[A-Z][A-Z0-9_]*_)?API_VERSION$')


def _assignments(body):
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield from _assignments(node.body)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    yield t.id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            yield node.target.id, node.value


def code_versions(root):
    """{connector id: {(constant name, version), ...}} from the connector packages."""
    out = {}
    base = os.path.join(root, CONNECTORS_DIR)
    if not os.path.isdir(base):
        return out
    for cid in sorted(os.listdir(base)):
        cdir = os.path.join(base, cid)
        if cid in FRAMEWORK or cid.startswith(('_', '.')) or not os.path.isdir(cdir):
            continue
        found = set()
        for d, _dirs, files in os.walk(cdir):
            for f in files:
                if not f.endswith('.py'):
                    continue
                with open(os.path.join(d, f), encoding='utf-8') as fh:
                    tree = ast.parse(fh.read(), filename=f)
                for name, value in _assignments(tree.body):
                    if _CONSTANT.match(name) and isinstance(value, ast.Constant) and isinstance(value.value, str):
                        found.add((name, value.value))
        out[cid] = found
    return out


def _date(value):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    return None


def check(root, today):
    import yaml
    path = os.path.join(root, FILE)
    if not os.path.isfile(path):
        return [f'{FILE} is missing (R-01)'], []
    with open(path, encoding='utf-8') as f:
        try:
            data = yaml.safe_load(f)
        except yaml.YAMLError as e:
            return [f'{FILE}: invalid YAML ({e.__class__.__name__})'], []
    if not isinstance(data, dict) or not isinstance(data.get('apis'), list):
        return [f'{FILE}: top level must be a mapping with an `apis:` list'], []
    problems, warnings = [], []
    code = code_versions(root)
    seen = set()
    documented = set()
    for i, e in enumerate(data['apis'], 1):
        where = f'{FILE}: entry {i}'
        if not isinstance(e, dict):
            problems.append(f'{where} is not a mapping')
            continue
        missing = [k for k in FIELDS if k not in e or (e[k] in (None, '') and k != 'shutdown')]
        if missing:
            problems.append(f'{where} lacks {", ".join(missing)}')
            continue
        cid, api, version = str(e['connector']), str(e['api']), str(e['version'])
        where = f'{FILE}: {cid}/{api}'
        if (cid, api) in seen:
            problems.append(f'{where} appears twice')
        seen.add((cid, api))
        checked = _date(e['checked'])
        if checked is None:
            problems.append(f'{where}: `checked` is not a YYYY-MM-DD date')
        elif checked > today:
            problems.append(f'{where}: `checked` {checked} is in the future')
        if not str(e['source']).startswith('https://'):
            problems.append(f'{where}: `source` must be an https URL of the vendor notice')
        shutdown = None
        if e['shutdown'] is not None:
            shutdown = _date(e['shutdown'])
            if shutdown is None:
                problems.append(f'{where}: `shutdown` is not a YYYY-MM-DD date or null')
        if cid not in code:
            problems.append(f'{where}: connector {cid} does not exist in {CONNECTORS_DIR} (stale entry)')
            continue
        if version not in {v for _n, v in code[cid]}:
            held = sorted(v for _n, v in code[cid]) or ['none']
            problems.append(f'{where}: version {version} is not held by any constant (code: {", ".join(held)})')
            continue
        documented.add((cid, version))
        if shutdown is not None:
            left = (shutdown - today).days
            if left <= 0:
                problems.append(f'{where}: version {version} was shut down on {shutdown} and is still in use')
            elif left <= WARN_DAYS:
                warnings.append(f'{where}: version {version} shuts down on {shutdown} ({left} days)')
    for cid, consts in sorted(code.items()):
        for name, version in sorted(consts):
            if (cid, version) not in documented:
                problems.append(f'{CONNECTORS_DIR}/{cid}: {name} = {version!r} has no {FILE} entry')
    return problems, warnings


def main():
    ap = argparse.ArgumentParser(description='deprecations:check: API version constants vs docs/deprecations.yaml')
    ap.add_argument('--root', default='.')
    ap.add_argument('--today', type=dt.date.fromisoformat, default=dt.datetime.now(dt.UTC).date())
    a = ap.parse_args()
    problems, warnings = check(os.path.abspath(a.root), a.today)
    for w in warnings:
        print(f'WARN {w}')
    for p in problems:
        print(f'✗ {p}')
    if problems:
        print(f'deprecations:check FAIL: {len(problems)} problem(s)')
        return 1
    print('deprecations:check PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())
