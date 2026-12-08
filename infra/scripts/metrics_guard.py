#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""metrics:guard (U-01, ADR-0002, ADR-0010): MIA does not compute business metrics.

Scans `warehouse/sql/**/*.sql` (models) and `warehouse/catalog/**/*.y*ml` (data dictionary):

1. Forbidden names. Every SQL identifier (comments and string literals stripped, quoted identifiers
   included) and every catalog table/column name is split into word tokens (`_`, camelCase and
   letter/digit boundaries). A token in FORBIDDEN (or its plural) is a violation: `roas`, `d7_ltv`,
   `daily_roas`, `ltv30`, `churnScore`.
2. Ratio expressions. A division (`/`, `//`, `divide(...)`, `fdiv(...)`) whose divisor is not a numeric
   literal is a cross-column ratio. Unit conversion such as `amount_micros / 1000000` stays allowed.
   Catalog keys that hold an expression (EXPRESSION_KEYS) are scanned the same way.

Exception (ADR-0010): a name is allowed in table T when `warehouse/catalog` marks column T.name with
`vendor_computed: true`, i.e. the value is the source's own computation stored raw. The model for
table T is `warehouse/sql/<layer>/<model>.sql` (T = `<layer>.<model>`); a catalog file names its table
with a `table:` key, else by its path (`catalog/<layer>/<t>.yaml` or `catalog/<layer>.<t>.yaml`).
Ratio expressions have no exception.

Usage: metrics_guard.py [--root .] [paths...]   Exit: 0 clean · 1 violation
Paths limit which files are reported; the whole catalog is always read for the exceptions.
"""
import argparse
import os
import re
import sys

SQL_DIR = 'warehouse/sql'
CATALOG_DIR = 'warehouse/catalog'
FORBIDDEN = {
    'roas', 'roi', 'ltv', 'arpu', 'arppu', 'arpdau', 'cpi', 'cpa', 'ctr', 'cvr', 'retention', 'churn',
    'score', 'signal', 'forecast', 'predicted', 'prediction', 'projected', 'projection', 'anomaly',
}
# Operational names that contain a forbidden word but are not business metrics (data retention policy;
# `meta.retention_log` is the V-01 deletion log, P1.15).
ALLOWED_IDENTIFIERS = {'retention_days', 'retention_policy', 'retention_until', 'retention_log', 'retention_id'}
EXPRESSION_KEYS = {'expression', 'formula', 'sql', 'derivation'}
DIVIDE_FUNCS = {'divide', 'fdiv', 'fdivide'}

_TOKEN = re.compile(r"""
    (?P<comment>--[^\n]*|/\*.*?\*/)
  | (?P<string>'(?:[^']|'')*')
  | (?P<quoted>"(?:[^"]|"")*")
  | (?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<ident>[A-Za-z_][A-Za-z0-9_$]*)
  | (?P<div>//|/)
  | (?P<op>[(),])
""", re.S | re.X)


def tokens(sql):
    """Yield (kind, value, line) for the significant SQL tokens; comments and strings are dropped."""
    for m in _TOKEN.finditer(sql):
        kind = m.lastgroup
        line = sql.count('\n', 0, m.start()) + 1
        if kind in ('comment', 'string'):
            continue
        if kind == 'quoted':
            yield 'ident', m.group()[1:-1].replace('""', '"'), line
        else:
            yield kind, m.group(), line


def words(name):
    """`d7RoasScore_v2` -> ['d', '7', 'roas', 'score', 'v', '2']."""
    spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', name)
    return [w.lower() for w in re.findall(r'[A-Za-z]+|\d+', spaced)]


def forbidden_word(name):
    if name.lower() in ALLOWED_IDENTIFIERS:
        return None
    for w in words(name):
        if w in FORBIDDEN or (w.endswith('s') and w[:-1] in FORBIDDEN):
            return w
    return None


def ratio_lines(sql):
    """Lines that divide by something other than a numeric literal."""
    toks = list(tokens(sql))
    hits = []
    for i, (kind, value, line) in enumerate(toks):
        if kind == 'div':
            j = i + 1
            while j < len(toks) and toks[j][1] in ('(', '+', '-'):
                j += 1
            if j >= len(toks) or toks[j][0] != 'number':
                hits.append((line, f'division `{value}` by a non-literal (cross-column ratio)'))
        elif kind == 'ident' and value.lower() in DIVIDE_FUNCS and i + 1 < len(toks) and toks[i + 1][1] == '(':
            hits.append((line, f'`{value}(...)` (ratio function)'))
    return hits


def _rel(root, path):
    return os.path.relpath(path, root).replace(os.sep, '/')


def _walk(root, sub, exts):
    out = []
    for d, dirs, files in os.walk(os.path.join(root, sub)):
        dirs[:] = [x for x in dirs if not x.startswith('_')]  # `_` folders hold no table files (raw/_columns)
        out += [_rel(root, os.path.join(d, f)) for f in files if f.endswith(exts)]
    return sorted(out)


def sql_table(rel):
    parts = rel[len(SQL_DIR) + 1:].rsplit('.', 1)[0].split('/')
    return '.'.join(parts[-2:]).lower()


def catalog_table(rel, data):
    if isinstance(data, dict) and isinstance(data.get('table'), str):
        return data['table'].lower()
    parts = rel[len(CATALOG_DIR) + 1:].rsplit('.', 1)[0].split('/')
    return '.'.join(parts[-2:]).lower()


def catalog_columns(data):
    """[(name, spec dict)] from `columns:` as a list of mappings or a name -> spec mapping."""
    cols = data.get('columns') if isinstance(data, dict) else None
    if isinstance(cols, dict):
        return [(str(k), v if isinstance(v, dict) else {}) for k, v in cols.items()]
    if isinstance(cols, list):
        return [(str(c['name']), c) for c in cols if isinstance(c, dict) and 'name' in c]
    return []


def _expressions(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if str(k).lower() in EXPRESSION_KEYS and isinstance(v, str):
                yield str(k), v
            else:
                yield from _expressions(v)
    elif isinstance(node, list):
        for v in node:
            yield from _expressions(v)


def load_catalog(root):
    """{rel: (table, data)} plus the vendor_computed exception set {(table, column)}."""
    import yaml
    catalog, exempt = {}, set()
    for rel in _walk(root, CATALOG_DIR, ('.yaml', '.yml')):
        with open(os.path.join(root, rel), encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
        table = catalog_table(rel, data)
        catalog[rel] = (table, data)
        for name, spec in catalog_columns(data):
            if spec.get('vendor_computed') is True:
                exempt.add((table, name.lower()))
    return catalog, exempt


def check(root, only=None):
    """Return ['path:line: message'] for every violation (in `only` when given)."""
    catalog, exempt = load_catalog(root)
    wanted = None if only is None else {p.replace(os.sep, '/') for p in only}
    problems = []
    for rel in _walk(root, SQL_DIR, ('.sql',)):
        if wanted is not None and rel not in wanted:
            continue
        table = sql_table(rel)
        sql = open(os.path.join(root, rel), encoding='utf-8').read()
        model = table.rsplit('.', 1)[-1]
        if forbidden_word(model):
            problems.append(f'{rel}:1: model name `{model}` contains forbidden `{forbidden_word(model)}`')
        seen = set()
        for kind, value, line in tokens(sql):
            w = forbidden_word(value) if kind == 'ident' else None
            if w and (table, value.lower()) not in exempt and (value.lower(), line) not in seen:
                seen.add((value.lower(), line))
                problems.append(f'{rel}:{line}: identifier `{value}` contains forbidden `{w}` '
                                f'(not vendor_computed in the catalog for {table})')
        problems += [f'{rel}:{line}: {msg}' for line, msg in ratio_lines(sql)]
    for rel, (table, data) in catalog.items():
        if wanted is not None and rel not in wanted:
            continue
        w = forbidden_word(table.rsplit('.', 1)[-1])
        if w:
            problems.append(f'{rel}: table `{table}` contains forbidden `{w}`')
        for name, spec in catalog_columns(data):
            w = forbidden_word(name)
            if w and spec.get('vendor_computed') is not True:
                problems.append(f'{rel}: column `{table}.{name}` contains forbidden `{w}` '
                                f'without `vendor_computed: true`')
        for key, expr in _expressions(data):
            problems += [f'{rel}: `{key}` {msg}' for _line, msg in ratio_lines(expr)]
    return problems


def main():
    ap = argparse.ArgumentParser(description='U-01: no business metric names or ratio expressions in the warehouse')
    ap.add_argument('--root', default='.')
    ap.add_argument('paths', nargs='*')
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    problems = check(root, a.paths or None)
    if problems:
        print(f'metrics:guard FAIL — {len(problems)} U-01 violation(s) (MIA does not compute; ADR-0002):')
        for p in problems[:80]:
            print(f'  {p}')
        return 1
    print('metrics:guard PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())
