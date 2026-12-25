#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Sourced numbers on public pages (P25.05; README.md joins in P25.06): the claims file and its checks.

`docs/assets/readme-claims.json` lists, per page, every number the page writes in prose and where it comes from:

    {"page": "docs/memory.md", "values": ["8,500"], "source": "constant:backend/mia/memory/budget.py:MAX_BRIEF_BYTES"}

Sources (each value must be found in its source, or the claim is stale):
  constant:<path>:<NAME>       a module-level constant, read without importing the module (the AST of literals,
                               names and + - * //); the value with its commas removed equals it
  recording:<ID>               a session recording of docs/assets/media.json; the value appears in its transcript
  file:<path>[:<a>[-<b>]]      a file (or its lines a..b, 1-based); the value appears there
  test:<path>[:<a>[-<b>]]      the same, for a test that pins the value
  count:<name>                 a count of the code (P25.06): `sources` (the connectors of the registry without
                               reference data), `sources-account` and `sources-docs` (their verification split in
                               connector.yaml), counted by readme_truth.connector_counts; since P25.23 also
                               `sources-connectable` (the panel can connect them in this version),
                               `sources-connectable-account`, `sources-connectable-docs` (their split) and
                               `sources-not-connectable` (marked `schedulable = False`, source_status.py)

A "number" is a run of digits (with `,` or `.` groups) or an ISO date, in prose: fenced code, code spans, HTML
comments and tags, link targets, ordered-list markers, the step number of a heading (`### 2. Connect`) and the `> Last updated` / `> Source` header lines are not prose; a run glued to
a letter, `-`, `.` or `/` on either side (`REC-2`, `GA4`, `P25.05`, `AGPL-3.0`) is a name, not a number.
Every number of a checked page must be a value of a claim for that page, and every claim value must appear on
its page.

Sentence claims (P25.24): a claim may carry `"text": ["<exact text as on the page>", ...]` in addition to, or
instead of, `values`, and an optional `"evidence": ["<fragment>", ...]` (without it, each text is its own evidence):

    {"page": "README.md", "text": ["Tested on Linux."], "evidence": ["tested on Linux"], "source": "file:docs/x.md:3-4"}

Each text must be on the page after whitespace is collapsed to single spaces, the `**`, `*` and `_` emphasis markers
are removed and link targets `](...)` are cut to `]` (code spans stay); each evidence fragment must be in the source
(`file:`, `test:` with its line range, or `recording:`) after whitespace is collapsed. A `constant:` or `count:`
source cannot back a text. A number inside a claimed text still needs a `values` entry. Usage: doc_claims.py [--root .]   Exit: 0 clean · 1 problem
"""
import argparse
import ast
import json
import os
import re
import sys

CLAIMS = 'docs/assets/readme-claims.json'
MEDIA = 'docs/assets/media.json'
NUMBER = re.compile(r'(?<![\w\-./])(?:\d{4}-\d{2}-\d{2}|\d+(?:[.,]\d+)*)(?![\w\-]|[.,]\d)')
HEADER = re.compile(r'^> (?:Last updated|Source)\b.*$', re.M)


def prose(text):
    """The prose of a Markdown page: what a reader sees as running text."""
    text = HEADER.sub('', text)
    text = re.sub(r'```.*?```', '', text, flags=re.S)
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
    text = re.sub(r'`[^`\n]*`', '', text)
    text = re.sub(r'\]\([^)\s]*(?:\s+"[^"]*")?\)', ']', text)
    text = re.sub(r'^([>\s]*)\d+\.(?=\s)', r'\1', text, flags=re.M)  # ordered-list markers
    text = re.sub(r'^(#{1,6} )\d+\.(?=\s)', r'\1', text, flags=re.M)  # step numbers of headings
    return re.sub(r'<[^>\n]+>', '', text)


def numbers(text):
    """Every number written in the prose of a Markdown page, in order."""
    return NUMBER.findall(prose(text))


def _flat(text):
    """Text with its whitespace collapsed to single spaces (how a sentence claim and its evidence are matched)."""
    return re.sub(r'\s+', ' ', text).strip()


def page_flat(text):
    """A page as a sentence claim is matched against it: emphasis markers removed, link targets cut, flat."""
    text = re.sub(r'\]\([^)\s]*(?:\s+"[^"]*")?\)', ']', text)
    text = re.sub(r'\*\*|(?<![\w`])[*_]|[*_](?![\w`])', '', text)
    return _flat(text)


def _present(value, text):
    variants = {value, value.replace(',', '')}
    return any(re.search(r'(?<![\d.,])' + re.escape(v) + r'(?![\d]|[.,]\d)', text) for v in variants)


def _eval(node, env):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.BinOp):
        a, b = _eval(node.left, env), _eval(node.right, env)
        ops = {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b, ast.FloorDiv: lambda: a // b}
        if type(node.op) in ops and a is not None and b is not None:
            return ops[type(node.op)]()
    return None


def constants(path):
    """Module-level numeric constants of a Python file, evaluated from its AST (the module is never imported)."""
    env = {}
    for node in ast.parse(open(path, encoding='utf-8').read()).body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            targets, value = [node.target], node.value
        elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
            targets, value = node.targets, node.value
        else:
            continue
        v = _eval(value, env)
        if v is not None:
            for t in targets:
                env[t.id] = v
    return env


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def transcript(root, rec_id):
    """The text of a recording's transcript (every string in it), or None when the manifest has no such entry."""
    if not os.path.isfile(os.path.join(root, MEDIA)):
        return None
    media = json.load(open(os.path.join(root, MEDIA), encoding='utf-8'))
    for asset in media.get('assets', []):
        if asset.get('id') == rec_id and asset.get('transcript'):
            path = os.path.join(root, asset['transcript'])
            if os.path.isfile(path):
                return '\n'.join(_strings(json.load(open(path, encoding='utf-8'))))
    return None


def source_problems(root, claim):
    """Why a claim's values are not backed by its source ([] when they are)."""
    source, values = claim.get('source', ''), claim.get('values', [])
    kind, _, ref = source.partition(':')
    where = f'{claim.get("page")}: claim {values} ({source})'
    texts = claim.get('text') or []
    evidence = claim.get('evidence') or texts
    if texts and kind in ('constant', 'count'):
        return [f'{where}: a text claim needs a file, test or recording source']

    def missing(text, label):
        flat = _flat(text)
        return [f'{where}: evidence {e[:60]!r} is not in {label}' for e in evidence if _flat(e) not in flat]
    if kind == 'constant':
        path, _, name = ref.rpartition(':')
        full = os.path.join(root, path)
        if not os.path.isfile(full):
            return [f'{where}: no file {path}']
        env = constants(full)
        if name not in env:
            return [f'{where}: {path} has no numeric constant {name}']
        return [f'{where}: {v} is not {name} = {env[name]}' for v in values
                if not re.fullmatch(r'\d+(?:,\d{3})*', v) or int(v.replace(',', '')) != env[name]]
    if kind == 'recording':
        text = transcript(root, ref)
        if text is None:
            return [f'{where}: {MEDIA} has no recording {ref} with a transcript']
        return ([f'{where}: {v} is not in the transcript of {ref}' for v in values if not _present(v, text)]
                + missing(text, f'the transcript of {ref}'))
    if kind in ('file', 'test'):
        m = re.fullmatch(r'(.+?)(?::(\d+)(?:-(\d+))?)?', ref)
        path, a, b = m.group(1), m.group(2), m.group(3)
        full = os.path.join(root, path)
        if not os.path.isfile(full):
            return [f'{where}: no file {path}']
        lines = open(full, encoding='utf-8').read().splitlines()
        if a:
            lines = lines[int(a) - 1:int(b or a)]
        text = '\n'.join(lines)
        return [f'{where}: {v} is not in {ref}' for v in values if not _present(v, text)] + missing(text, ref)
    if kind == 'count':
        import readme_truth
        counts = readme_truth.connector_counts(root)
        kinds = {'sources': 'sources', 'sources-account': 'account', 'sources-docs': 'docs',
                 'sources-connectable': 'connectable', 'sources-connectable-account': 'connectable-account',
                 'sources-connectable-docs': 'connectable-docs', 'sources-not-connectable': 'not-connectable'}
        key = kinds.get(ref)
        if key is None:
            return [f'{where}: unknown count {ref!r} ({", ".join(kinds)})']
        return [f'{where}: {v} is not the count {ref} = {counts[key]}' for v in values
                if not v.isdigit() or int(v) != counts[key]]
    return [f'{where}: unknown source kind {kind!r} (constant, recording, file, test, count)']


def load(root):
    path = os.path.join(root, CLAIMS)
    if not os.path.isfile(path):
        return None
    return json.load(open(path, encoding='utf-8'))


def check(root, pages, claims=None, texts=None):
    """Problems of the claims of `pages` ([] when every number is claimed and every claim is sourced).
    `claims` (the parsed file) and `texts` ({page: text}) override the files, for tests."""
    claims = load(root) if claims is None else claims
    if claims is None:
        return [f'{CLAIMS} is missing']
    texts = texts or {}
    problems = []
    for page in pages:
        if page in texts:
            text = texts[page]
        elif os.path.isfile(os.path.join(root, page)):
            text = open(os.path.join(root, page), encoding='utf-8').read()
        else:
            problems.append(f'{page}: missing')
            continue
        mine = [c for c in claims.get('claims', []) if c.get('page') == page]
        claimed = {v for c in mine for v in c.get('values', [])}
        found = numbers(text)
        for n in sorted(set(found) - claimed, key=found.index):
            problems.append(f'{page}: the number {n} has no claims entry in {CLAIMS}')
        seen = set(found)
        for c in mine:
            problems += [f'{page}: claim value {v} is not on the page (stale claim)'
                         for v in c.get('values', []) if v not in seen]
            flat = page_flat(text)
            for t in c.get('text') or []:
                if page_flat(t) not in flat:
                    problems.append(f'{page}: claimed text {t[:60]!r} is not on the page (stale claim)')
                for n in sorted(set(numbers(t)) - set(c.get('values', [])), key=numbers(t).index):
                    problems.append(f'{page}: claimed text {t[:60]!r} holds the number {n} without a values entry')
            problems += source_problems(root, c)
    return problems


def main():
    ap = argparse.ArgumentParser(description='Every number on the public pages is claimed and sourced')
    ap.add_argument('--root', default='.')
    root = os.path.abspath(ap.parse_args().root)
    claims = load(root)
    pages = sorted({c['page'] for c in (claims or {}).get('claims', [])})
    problems = check(root, pages, claims)
    for p in problems:
        print(f'FAIL {p}')
    print('doc claims: PASS' if not problems else f'doc claims: {len(problems)} problem(s)')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
