#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""catalog:check (blueprint §8.10, V-02): no undocumented table or column; grain/keys headers agree.

Warehouse models are `warehouse/sql/<layer>/<model>.sql` (table `<layer>.<model>`); the data dictionary
is `warehouse/catalog/**/*.y*ml`, one file per table, named by its `table:` key or by its path
(`catalog/<layer>/<t>.yaml` or `catalog/<layer>.<t>.yaml`), the same resolution as metrics:guard.

Every model:
  - starts with a header comment block carrying `-- grain: <text>` and `-- keys: <col>, <col>`;
  - selects an explicit column list in its outermost SELECT (no `*`, every expression has `AS name`).
Every model in a documented layer (core, hist, link, meta) has a catalog file, and that file:
  - has a non-empty `description`, `grain`, `keys` (list or comma string; `key` is accepted) and `columns`;
  - documents every column with a non-empty `description` (columns as a list of mappings or a mapping);
  - has the same grain text as the SQL header (case and whitespace ignored) and the same key set;
  - lists exactly the columns the model selects (no undocumented column, no stale one);
  - names only keys that are columns;
  - uses only the known table and column keys (a misspelt `pii_class` must not fall back to a default),
    and the closed value sets of `meta.columns` (S-10): `additivity` sum_safe | not_additive |
    overlaps_with:<column or table>, `pii_class` none | pseudonymous_id | ad_id | direct, `mcp_exposure`
    show | hash | hide, `vendor_computed` true | false. The backend's catalog loader
    (`mia.warehouse.catalog`, P1.07) applies the same rules and loads the files into `meta.datasets` and
    `meta.columns`; at build time it also refuses a built table or column the catalog does not document.
A catalog file without a model (a table the builder writes from Python) is checked on its own.
A raw file (`catalog/raw/<source>__<stream>.yaml`, P14.19) may omit `columns` (the backend fills them from
the `catalog/raw/_columns/` glossary) and may list `json_fields` (`key`, `description` required, plus
`type`, `format`, `unit`, `additivity`, `vendor_computed`, `example`); `_`-prefixed folders are not tables.
Every `sources` entry `<source>/<stream>` (P14.17) is a stream a shipped connector declares
(`backend/mia/connectors/<source>/connector.yaml`), `demo/` + a stream only the demo writes (`DEMO_STREAMS`,
P14.23: the prefix tells an agent that no connector fills it; the bare name is refused) or one of
MIA's own inputs (`INTERNAL_SOURCES`, the `/` prefixes of the reader's `STATE_SOURCES`): provenance reads
any other entry as a pulled stream that never has a pull and says 'no pull yet'. Entries without `/` name
tables (`core.apps`).
Every core, hist or link catalog with a `pull_id` column (P14.23, V-08) ends that column's description with
`PULL_ID_LINEAGE` and lists `PULL_ID_RECIPE` for its table: the pull_id names the winning pull, and when that
pull is unchanged its raw rows carry meta.pulls.same_as.
Every core catalog whose grain names an event, a day or a review (P14.27, V-03) documents source_date and
source_tz (`day_problems`); a source_date described as a UTC day needs no source_tz.
A column may list `aliases` (P15.17): lower-case identifiers, never a column of the same table and never
declared by two of its columns.
Every join recipe (P7.07, U-01, V-07) names keys only:
  - every `<layer>.<table>[.<column>]` it names (layer core, hist, link or meta) is a documented table and
    column, and it names its own table;
  - it compares keys with `=` (validity intervals may use `<=`, `<`, `>`; `IS NOT DISTINCT FROM`; the
    only functions are `list_contains` and `coalesce`); no arithmetic, no other function call, no pattern or fuzzy match
    (`LIKE`, `ILIKE`, `SIMILAR`, `GLOB`, `~`, regexp). `<placeholder>` and quoted literals are not checked.

Usage: catalog_check.py [--root .]   Exit: 0 clean · 1 violation
"""
import argparse
import os
import re
import sys

from metrics_guard import CATALOG_DIR, SQL_DIR, _walk, catalog_columns, catalog_table, sql_table

DOCUMENTED_LAYERS = {'core', 'hist', 'link', 'meta'}
_IDENT_RE = re.compile(r'[a-z_][a-z0-9_]*')
# Keep in step with backend/mia/warehouse/catalog.py (a backend test compares them).
ADDITIVITY = ('sum_safe', 'not_additive')
OVERLAPS_PREFIX = 'overlaps_with:'
PII_CLASSES = ('none', 'pseudonymous_id', 'ad_id', 'direct')
MCP_EXPOSURES = ('show', 'hash', 'hide')
TABLE_KEYS = {'table', 'title', 'description', 'grain', 'keys', 'key', 'columns', 'sources', 'join_recipes',
              'pitfalls', 'restatement_window', 'json_fields'}
JSON_FIELD_KEYS = {'key', 'type', 'format', 'unit', 'additivity', 'vendor_computed', 'description', 'example'}
COLUMN_KEYS = {'name', 'description', 'type', 'unit', 'example', 'vendor_computed', 'source_field', 'additivity',
               'pii_class', 'mcp_exposure', 'aliases'}
# Keep in step with backend/mia/mcp/reader.py STATE_SOURCES and the demo's raw streams (a backend test
# compares them).
INTERNAL_SOURCES = ('state/', 'lake/', 'warehouse/', 'connectors/')
DEMO_STREAMS = ('app_store_connect/installs_daily', 'google_play/installs_daily', 'revenuecat/events')
DEMO_PREFIX = 'demo/'
# P14.23 (V-08): a core/hist/link pull_id names the winning pull, often an unchanged one whose raw rows sit under
# meta.pulls.same_as; every catalog with a pull_id column says so and carries the shared raw recipe.
PULL_ID_LINEAGE = "If that pull is unchanged (meta.pulls.status = 'unchanged'), its raw rows carry meta.pulls.same_as."
PULL_ID_DESCRIPTION = 'The newest complete pull that delivered this row (meta.pulls.pull_id). ' + PULL_ID_LINEAGE
PULL_ID_RECIPE = ('<table>.pull_id = meta.pulls.pull_id; '
                  'raw.<source>__<stream>.pull_id = coalesce(meta.pulls.same_as, meta.pulls.pull_id)')
PULL_ID_RECIPES = (PULL_ID_RECIPE,)
LINEAGE_LAYERS = ('core.', 'hist.', 'link.')
CONNECTORS_DIR = os.path.join('backend', 'mia', 'connectors')
_TARGET = re.compile(r'[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*){0,2}')
_RECIPE_PLACEHOLDER = re.compile(r'<[A-Za-z][^<>=]*>')
_RECIPE_LITERAL = re.compile(r"'(?:[^']|'')*'")
_RECIPE_REF = re.compile(r'(?<![\w.])(core|hist|link|meta|raw)\.([a-z_][a-z0-9_]*)(?:\.([a-z_][a-z0-9_]*))?')
_RECIPE_ARITHMETIC = re.compile(r'[+*/%]|\|\||(?<=\s)-(?=\s)')
_RECIPE_CALL = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)\(')
_RECIPE_FUNCTIONS = {'list_contains', 'coalesce'}
_RECIPE_FUZZY = re.compile(r'\b(like|ilike|similar|glob|regexp\w*|levenshtein|jaro\w*|soundex)\b|~', re.I)
_HEADER = re.compile(r'^\s*--\s*(grain|keys)\s*:\s*(.*?)\s*$', re.I)
_SCAN = re.compile(r"""
    (?P<comment>--[^\n]*|/\*.*?\*/)
  | (?P<string>'(?:[^']|'')*')
  | (?P<quoted>"(?:[^"]|"")*")
  | (?P<word>[A-Za-z_][A-Za-z0-9_$]*)
  | (?P<open>\()
  | (?P<close>\))
  | (?P<comma>,)
  | (?P<other>\S)
""", re.S | re.X)
_END_OF_LIST = {'from', 'where', 'group', 'order', 'limit', 'union', 'except', 'intersect', 'qualify',
                'window', 'having'}
_SELECT_MODIFIERS = {'distinct', 'all'}


def norm(text):
    return ' '.join(str(text).lower().split())


def split_keys(value):
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [v.strip() for v in value.split(',') if v.strip()]
    return []


def sql_header(sql):
    """{'grain': text, 'keys': text} from the leading comment block of a model."""
    found = {}
    for line in sql.splitlines():
        if not line.strip():
            continue
        if not line.lstrip().startswith('--'):
            break
        m = _HEADER.match(line)
        if m:
            found[m.group(1).lower()] = m.group(2)
    return found


def select_columns(sql):
    """Output column names of the outermost SELECT, or raise ValueError with the reason."""
    toks = []
    depth = 0
    for m in _SCAN.finditer(sql):
        kind = m.lastgroup
        if kind == 'comment':
            continue
        if kind == 'open':
            depth += 1
        elif kind == 'close':
            depth -= 1
        toks.append((kind, m.group(), depth if kind != 'close' else depth + 1))
    start = next((i for i, (k, v, d) in enumerate(toks) if k == 'word' and v.lower() == 'select' and d == 0),
                 None)
    if start is None:
        raise ValueError('no top-level SELECT')
    items, cur = [], []
    i = start + 1
    while i < len(toks) and toks[i][0] == 'word' and toks[i][1].lower() in _SELECT_MODIFIERS and not cur:
        i += 1
    for kind, value, d in toks[i:]:
        if d == 0 and (kind == 'word' and value.lower() in _END_OF_LIST or value == ';'):
            break
        if d == 0 and kind == 'comma':
            items.append(cur)
            cur = []
            continue
        cur.append((kind, value))
    items.append(cur)
    names = []
    for item in items:
        if not item:
            raise ValueError('empty select item')
        text = ' '.join(v for _k, v in item)
        if item[0][1] == '*' or any(item[j][1] == '*' and item[j - 1][1] == '.' for j in range(1, len(item))):
            raise ValueError(f'`{text}`: SELECT * is not allowed; list the columns explicitly')
        if len(item) >= 3 and item[-2][0] == 'word' and item[-2][1].lower() == 'as':
            names.append(_ident(item[-1]))
        elif all(k in ('word', 'quoted') or v == '.' for k, v in item) and item[-1][0] in ('word', 'quoted'):
            names.append(_ident(item[-1]))  # plain or qualified column reference
        else:
            raise ValueError(f'`{text}`: an expression needs an `AS name` alias')
    return names


def _ident(tok):
    kind, value = tok
    return value[1:-1].replace('""', '"').lower() if kind == 'quoted' else value.lower()


PITFALL_KEYS = {'text', 'columns', 'always'}


def pitfall_problems(table, pitfalls, documented):
    """A pitfall is {text, columns: [documented columns]} or {text, always: true} (P14.22); a plain text is
    refused: sql_query's text footer quotes only those two kinds and would only count it."""
    if pitfalls is None:
        return []
    if not isinstance(pitfalls, list):
        return [f'pitfalls of {table} must be a list']
    out = []
    for i, entry in enumerate(pitfalls, start=1):
        at = f'pitfall {i} of {table}'
        if isinstance(entry, (str, int, float)):
            # an untagged text is never quoted in sql_query's text footer, so every pitfall is tagged
            out.append(f'{at} is not tagged: give it `columns: [...]` or `always: true`')
            continue
        if not isinstance(entry, dict):
            out.append(f'{at} must be a text or a mapping with text and columns or always')
            continue
        out += [f'{at}: unknown key `{k}`' for k in sorted(set(entry) - PITFALL_KEYS)]
        if not str(entry.get('text') or '').strip():
            out.append(f'{at} has no `text`')
        cols, always = entry.get('columns'), entry.get('always', False)
        if not isinstance(always, bool):
            out.append(f'{at}: always must be true or false')
        names_ok = isinstance(cols, list) and bool(cols) and all(isinstance(c, str) for c in cols)
        if cols is not None and not names_ok:
            out.append(f'{at}: columns must be a non-empty list of column names')
            continue
        if bool(always) == bool(cols):
            out.append(f'{at} needs exactly one of `columns` or `always: true`')
        for col in cols or ():
            if documented and col.lower() not in documented:
                out.append(f'{at}: column `{col}` is not a documented column of {table}')
    return out


def lineage_problems(table, cols, recipes):
    """A core/hist/link pull_id column (P14.23): its description ends with PULL_ID_LINEAGE and the table carries
    PULL_ID_RECIPE, so an agent can reach the raw rows of an unchanged winning pull."""
    spec = dict(cols).get('pull_id')
    if spec is None or not table.startswith(LINEAGE_LAYERS):
        return []
    out = []
    if not ' '.join(str(spec.get('description') or '').split()).endswith(PULL_ID_LINEAGE):
        out.append(f'column {table}.pull_id must end with the lineage sentence "{PULL_ID_LINEAGE}" '
                   '(an unchanged pull has its raw rows under meta.pulls.same_as)')
    want = PULL_ID_RECIPE.replace('<table>', table)
    if want not in (recipes if isinstance(recipes, list) else []):
        out.append(f'join recipe from {table}.pull_id to raw through meta.pulls is missing: "{want}"')
    return out


EVENT_GRAIN = re.compile(r'\b(?:events?|days?|daily|reviews?)\b', re.I)
"""A core grain naming one of these words is an event or day table (P14.27, V-03)."""
UTC_DAY = re.compile(r'\bUTC day\b', re.I)


def day_problems(table, cols, grain):
    """V-03 (P14.27): a core catalog whose grain names an event, a day or a review documents source_date and
    source_tz; a source_date whose description states a UTC day needs no source_tz. Entity tables (customers,
    subscriptions) name none of these words and need neither."""
    if not table.startswith('core.') or not EVENT_GRAIN.search(str(grain or '')):
        return []
    specs = {n.lower(): spec for n, spec in cols}
    if 'source_date' not in specs:
        return [f'{table} has no source_date: its grain names an event, a day or a review (V-03)']
    if 'source_tz' not in specs and not UTC_DAY.search(str(specs['source_date'].get('description') or '')):
        return [f'{table} has no source_tz and its source_date is not stated as a UTC day (V-03)']
    return []


def column_attribute_problems(spec):
    """Unknown keys and values outside the closed sets of one column's documentation properties."""
    out = [f'unknown key `{k}`' for k in sorted(set(spec) - COLUMN_KEYS)]
    if 'vendor_computed' in spec and not isinstance(spec['vendor_computed'], bool):
        out.append('`vendor_computed` must be true or false')
    add = spec.get('additivity')
    if add is not None and str(add) not in ADDITIVITY and not (
            str(add).startswith(OVERLAPS_PREFIX) and _TARGET.fullmatch(str(add)[len(OVERLAPS_PREFIX):])):
        out.append(f'additivity `{add}` is not one of {", ".join(ADDITIVITY)}, {OVERLAPS_PREFIX}<column>')
    for key, allowed in (('pii_class', PII_CLASSES), ('mcp_exposure', MCP_EXPOSURES)):
        if spec.get(key) is not None and str(spec[key]) not in allowed:
            out.append(f'{key} `{spec[key]}` is not one of {", ".join(allowed)}')
    aliases = spec.get('aliases', [])
    if not isinstance(aliases, list) or not all(isinstance(a, str) and _IDENT_RE.fullmatch(a) for a in aliases):
        out.append('aliases must be a list of lower-case identifiers')
    return out


def alias_problems(table, cols):
    """P15.17: an alias is never a column of the same table and never declared by two of its columns."""
    names = {n.lower() for n, _ in cols}
    owners = {}
    out = []
    for name, spec in cols:
        aliases = spec.get('aliases') or []
        for alias in aliases if isinstance(aliases, list) else []:
            if alias in names:
                out.append(f'alias `{alias}` of {table}.{name} is a column of {table}')
            owners.setdefault(alias, []).append(name)
    for alias, owner in sorted(owners.items()):
        if len(owner) > 1:
            out.append(f'alias `{alias}` of {table} is declared by more than one column: {", ".join(owner)}')
    return out


def recipe_problems(table, recipe, documented):
    """Why one join recipe of `table` is not a keys-only join; `documented` maps table -> column names."""
    text = _RECIPE_LITERAL.sub("''", _RECIPE_PLACEHOLDER.sub('<>', recipe))
    out = []
    named = set()
    for m in _RECIPE_REF.finditer(text):
        ref, column = f'{m.group(1)}.{m.group(2)}', m.group(3)
        named.add(ref)
        if m.group(1) == 'raw' and not documented.get(ref):
            continue  # a raw view without a column file is documented by its connector (raw_catalog, P14.09)
        if ref not in documented:
            out.append(f'names the undocumented table {ref}')
        elif column and column not in documented[ref]:
            out.append(f'names {ref}.{column}, which is not a documented column')
    if table not in named:
        out.append(f'does not name its own table {table}')
    if '=' not in text:
        out.append('compares no key with `=`')
    if _RECIPE_ARITHMETIC.search(text):
        out.append('contains arithmetic; a join recipe names keys, never a formula (U-01)')
    for m in _RECIPE_CALL.finditer(text):
        if m.group(1).lower() not in _RECIPE_FUNCTIONS:
            out.append(f'calls `{m.group(1)}`; a join recipe names keys, never a formula (U-01)')
    if _RECIPE_FUZZY.search(text):
        out.append('uses a pattern or fuzzy match; joins are exact key equality (V-07)')
    return out


def declared_streams(root):
    """`<source>/<stream>` of every stream a shipped `connector.yaml` declares, plus `demo/` + `DEMO_STREAMS`."""
    import yaml
    out = {DEMO_PREFIX + s for s in DEMO_STREAMS}
    base = os.path.join(root, CONNECTORS_DIR)
    for name in sorted(os.listdir(base)) if os.path.isdir(base) else ():
        path = os.path.join(base, name, 'connector.yaml')
        if not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as f:
            spec = yaml.safe_load(f) or {}
        for stream in spec.get('streams') or []:
            if isinstance(stream, dict) and stream.get('name'):
                out.add(f'{spec.get("id", name)}/{stream["name"]}')
    return out


def source_problems(root, catalog=None, extra_sources=None):
    """`sources` entries that name no declared stream and no internal input (P14.17)."""
    import yaml
    if catalog is None:
        catalog = {}
        for rel in _walk(root, CATALOG_DIR, ('.yaml', '.yml')):
            with open(os.path.join(root, rel), encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
            if isinstance(data, dict):
                catalog[catalog_table(rel, data)] = (rel, data)
    declared = declared_streams(root)
    problems = []
    entries = [(rel, table, data.get('sources')) for table, (rel, data) in sorted(catalog.items())]
    entries += [('(extra)', t, v) for t, v in sorted((extra_sources or {}).items())]
    for rel, table, sources in entries:
        if sources is None:
            continue
        if not isinstance(sources, list) or not all(isinstance(x, str) for x in sources):
            problems.append(f'{rel}: sources of {table} must be a list of strings')
            continue
        for item in sources:
            if '/' not in item or item.startswith(INTERNAL_SOURCES) or item in declared:
                continue
            problems.append(f'{rel}: source `{item}` of {table} is no stream a connector declares')
    return problems


def json_field_problems(rel, table, fields):
    """`json_fields` (P14.19): only on a raw view; each entry has key, type and description, known keys only."""
    if fields is None:
        return []
    if not table.startswith('raw.') or not isinstance(fields, list):
        return [f'{rel}: `json_fields` is a list and only a raw view has it']
    problems, seen = [], set()
    for entry in fields:
        if not isinstance(entry, dict):
            problems.append(f'{rel}: a json_fields entry must be a mapping')
            continue
        key = str(entry.get('key') or '').strip()
        for name in ('key', 'type', 'description'):
            if not str(entry.get(name) or '').strip():
                problems.append(f'{rel}: json field {table}[{key or "?"}] has no `{name}`')
        for unknown in sorted(set(entry) - JSON_FIELD_KEYS):
            problems.append(f'{rel}: json field {table}[{key}]: unknown key `{unknown}`')
        if key in seen:
            problems.append(f'{rel}: json field {key} is documented twice')
        seen.add(key)
    return problems


def check(root):
    import yaml
    problems = []
    catalog = {}
    for rel in _walk(root, CATALOG_DIR, ('.yaml', '.yml')):
        with open(os.path.join(root, rel), encoding='utf-8') as f:
            try:
                data = yaml.safe_load(f) or {}
            except yaml.YAMLError as e:
                problems.append(f'{rel}: invalid YAML ({e.__class__.__name__})')
                continue
        if not isinstance(data, dict):
            problems.append(f'{rel}: a catalog file must be a mapping')
            continue
        table = catalog_table(rel, data)
        if table in catalog:
            problems.append(f'{rel}: table {table} is already documented in {catalog[table][0]}')
            continue
        catalog[table] = (rel, data)

    for table, (rel, data) in sorted(catalog.items()):
        for key in ('description', 'grain'):
            if not str(data.get(key) or '').strip():
                problems.append(f'{rel}: {table} has no `{key}`')
        keys = split_keys(data.get('keys', data.get('key')))
        if not keys:
            problems.append(f'{rel}: {table} has no `keys`')
        cols = catalog_columns(data)
        raw = table.startswith('raw.')
        if not cols and not (raw and data.get('columns') is None):
            problems.append(f'{rel}: {table} documents no `columns`')
        problems += json_field_problems(rel, table, data.get('json_fields'))
        names = [n.lower() for n, _ in cols]
        for dup in sorted({n for n in names if names.count(n) > 1}):
            problems.append(f'{rel}: column {dup} is documented twice')
        for key in sorted(set(data) - TABLE_KEYS):
            problems.append(f'{rel}: unknown key `{key}`')
        for name, spec in cols:
            if not str(spec.get('description') or '').strip():
                problems.append(f'{rel}: column {table}.{name} has no description')
            problems += [f'{rel}: column {table}.{name}: {p}' for p in column_attribute_problems(spec)]
        for k in keys:
            if cols and k.lower() not in names:
                problems.append(f'{rel}: key `{k}` is not a documented column of {table}')
        problems += [f'{rel}: {p}' for p in pitfall_problems(table, data.get('pitfalls'), set(names))]
        problems += [f'{rel}: {p}' for p in lineage_problems(table, cols, data.get('join_recipes'))]
        problems += [f'{rel}: {p}' for p in day_problems(table, cols, data.get('grain'))]
        problems += [f'{rel}: {p}' for p in alias_problems(table, cols)]

    problems += source_problems(root, catalog)
    documented = {t: {n.lower() for n, _ in catalog_columns(d)} for t, (_r, d) in catalog.items()}
    for table, (rel, data) in sorted(catalog.items()):
        recipes = data.get('join_recipes') or []
        if not isinstance(recipes, list) or not all(isinstance(r, str) for r in recipes):
            problems.append(f'{rel}: join_recipes must be a list of strings')
            continue
        for recipe in recipes:
            problems += [f'{rel}: join recipe `{recipe}` {p}' for p in recipe_problems(table, recipe, documented)]

    for rel in _walk(root, SQL_DIR, ('.sql',)):
        table = sql_table(rel)
        with open(os.path.join(root, rel), encoding='utf-8') as f:
            sql = f.read()
        header = sql_header(sql)
        for key in ('grain', 'keys'):
            if not header.get(key):
                problems.append(f'{rel}: header comment `-- {key}:` is missing')
        try:
            out = select_columns(sql)
        except ValueError as e:
            problems.append(f'{rel}: {e}')
            out = None
        if out is not None:
            for dup in sorted({n for n in out if out.count(n) > 1}):
                problems.append(f'{rel}: column {dup} is selected twice')
        layer = table.split('.', 1)[0]
        if table not in catalog:
            if layer in DOCUMENTED_LAYERS:
                problems.append(f'{rel}: table {table} is not documented in {CATALOG_DIR}')
            continue
        crel, data = catalog[table]
        if header.get('grain') and data.get('grain') and norm(header['grain']) != norm(data['grain']):
            problems.append(f'{rel}: grain `{header["grain"]}` differs from {crel} (`{data["grain"]}`)')
        cat_keys = {k.lower() for k in split_keys(data.get('keys', data.get('key')))}
        sql_keys = {k.lower() for k in split_keys(header.get('keys', ''))}
        if header.get('keys') and cat_keys and sql_keys != cat_keys:
            problems.append(f'{rel}: keys {sorted(sql_keys)} differ from {crel} ({sorted(cat_keys)})')
        if out is not None:
            documented = {n.lower() for n, _ in catalog_columns(data)}
            for name in sorted(set(out) - documented):
                problems.append(f'{rel}: column {table}.{name} is not documented in {crel}')
            for name in sorted(documented - set(out)):
                problems.append(f'{crel}: column {table}.{name} is documented but {rel} does not select it')
            for k in sorted(sql_keys - set(out)):
                problems.append(f'{rel}: key `{k}` is not a selected column')
    return problems


def main():
    ap = argparse.ArgumentParser(description='catalog:check: every table and column is documented')
    ap.add_argument('--root', default='.')
    a = ap.parse_args()
    problems = check(os.path.abspath(a.root))
    for p in problems:
        print(f'✗ {p}')
    if problems:
        print(f'catalog:check FAIL: {len(problems)} problem(s)')
        return 1
    print('catalog:check PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())
