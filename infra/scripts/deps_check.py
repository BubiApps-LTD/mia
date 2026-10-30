#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""deps:check (T-06, ADR-0003, ADR-0007, ADR-0017): locked, approved and AGPL-compatible dependencies.

1. Lock files (T-06)
   - `backend/pyproject.toml` has `backend/uv.lock`, and `uv lock --check --offline` agrees with it.
   - `panel/package.json` has `panel/pnpm-lock.yaml` (lockfile 9.x) whose root importer lists exactly the
     package.json dependencies with the same specifiers; `packageManager` pins an exact `pnpm@x.y.z`;
     no foreign lock file (`package-lock.json`, `yarn.lock`, `bun.lockb`, `bun.lock`, `poetry.lock`,
     `Pipfile.lock`) sits next to them.
   - The `Dockerfile` installs only from the locks (`pnpm install --frozen-lockfile`,
     `uv sync --frozen`/`--locked`).
2. Approved versions
   - DuckDB: when `duckdb` is in `uv.lock`, its version is in the "Approved versions" list of ADR-0003
     and `pyproject.toml` pins it with `==`.
   - MCP Python SDK 2.x (T-06): when `mcp` is in `uv.lock`, its major version is 2.
3. No LLM SDK (ADR-0007): no package in either lock file is a model-provider or agent-framework SDK.
4. Licenses (ADR-0017): every installed package of both lock files has a license compatible with
   AGPL-3.0 (ALLOWED). SPDX expressions are evaluated (`OR`: one side suffices, `AND`/`WITH`: all
   parts); free-text license fields and trove classifiers are mapped to SPDX ids. An unknown or
   incompatible license fails. Python metadata is read from the backend environment (`uv run --frozen`),
   npm metadata from `panel/node_modules/.pnpm`. Lock packages that are not installed on this platform
   are listed as NOTE when the lock marks them platform-specific (pnpm `os`/`cpu`), else they fail.

Usage: deps_check.py [--root .]   Exit: 0 clean · 1 violation (an inventory that cannot be read fails)
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
import tomllib

ADR = 'docs/architecture/adr/0003-duckdb-parquet-sqlite-storage.md'
FOREIGN_LOCKS = ('package-lock.json', 'yarn.lock', 'bun.lockb', 'bun.lock', 'poetry.lock', 'Pipfile.lock')

ALLOWED = {
    '0BSD', 'AGPL-3.0', 'AGPL-3.0-only', 'AGPL-3.0-or-later', 'Apache-2.0', 'Artistic-2.0', 'BlueOak-1.0.0',
    'BSD-2-Clause', 'BSD-3-Clause', 'BSL-1.0', 'CC-BY-4.0', 'CC0-1.0', 'GPL-2.0-or-later', 'GPL-3.0',
    'GPL-3.0-only', 'GPL-3.0-or-later', 'HPND', 'ISC', 'LGPL-2.1-only', 'LGPL-2.1-or-later', 'LGPL-3.0',
    'LGPL-3.0-only', 'LGPL-3.0-or-later', 'MIT', 'MIT-0', 'MPL-2.0', 'PSF-2.0', 'Python-2.0', 'Unicode-3.0',
    'Unicode-DFS-2016', 'Unlicense', 'X11', 'Zlib',
}
# Free-text `License:` values and trove classifiers seen in the wild -> SPDX id.
ALIASES = {
    'mit license': 'MIT', 'the mit license': 'MIT', 'mit': 'MIT', 'expat': 'MIT',
    'bsd': 'BSD-3-Clause', 'bsd license': 'BSD-3-Clause', 'new bsd license': 'BSD-3-Clause',
    'bsd 3-clause license': 'BSD-3-Clause', '3-clause bsd license': 'BSD-3-Clause',
    'bsd-3-clause license': 'BSD-3-Clause', 'bsd 2-clause license': 'BSD-2-Clause',
    'simplified bsd license': 'BSD-2-Clause', 'apache 2.0': 'Apache-2.0', 'apache-2.0 license': 'Apache-2.0',
    'apache license 2.0': 'Apache-2.0', 'apache license, version 2.0': 'Apache-2.0', 'apache 2': 'Apache-2.0',
    'apache software license': 'Apache-2.0', 'isc license': 'ISC', 'isc license (iscl)': 'ISC',
    'mozilla public license 2.0 (mpl 2.0)': 'MPL-2.0', 'mpl 2.0': 'MPL-2.0', 'psf': 'PSF-2.0',
    'python software foundation license': 'PSF-2.0', 'the unlicense (unlicense)': 'Unlicense',
    'zlib/libpng license': 'Zlib', 'gnu lesser general public license v3 (lgplv3)': 'LGPL-3.0-only',
    'gnu lesser general public license v3 or later (lgplv3+)': 'LGPL-3.0-or-later',
    'gnu general public license v3 (gplv3)': 'GPL-3.0-only',
    'gnu general public license v3 or later (gplv3+)': 'GPL-3.0-or-later',
    'gnu general public license v2 (gplv2)': 'GPL-2.0-only',
    'gnu affero general public license v3': 'AGPL-3.0-only',
}
LLM_SDKS_PY = re.compile(r'^(openai|anthropic|google-generativeai|google-genai|google-cloud-aiplatform|vertexai|'
                         r'langchain(-.*)?|langgraph(-.*)?|llama-index(-.*)?|litellm|mistralai|cohere|ollama|'
                         r'groq|together|replicate|transformers|instructor|dspy(-ai)?)$')
LLM_SDKS_NPM = re.compile(r'^(openai|ai|@ai-sdk/.*|@anthropic-ai/.*|@google/generative-ai|@google/genai|'
                          r'langchain|@langchain/.*|@mistralai/.*|cohere-ai|ollama|groq-sdk|@huggingface/.*|'
                          r'llamaindex|@llamaindex/.*)$')


def pep503(name):
    return re.sub(r'[-_.]+', '-', name).lower()


# ---------- license expressions ----------

def _canon(token):
    t = token.strip()
    if t.lower() in ALIASES:
        return ALIASES[t.lower()]
    t = t.strip('()').strip()
    low = t.lower()
    if low in ALIASES:
        return ALIASES[low]
    for spdx in ALLOWED:
        if spdx.lower() == low:
            return spdx
    return t


def license_ok(expr):
    """True when the SPDX expression (or alias) admits an AGPL-3.0-compatible use."""
    if not expr or not str(expr).strip():
        return False
    expr = str(expr).strip()
    if _canon(expr) in ALLOWED:
        return True
    tokens = re.findall(r'\(|\)|[^\s()]+', expr)
    pos = 0

    def parse_or():
        nonlocal pos
        val = parse_and()
        while pos < len(tokens) and tokens[pos].upper() == 'OR':
            pos += 1
            right = parse_and()
            val = val or right
        return val

    def parse_and():
        nonlocal pos
        val = parse_atom()
        while pos < len(tokens) and tokens[pos].upper() == 'AND':
            pos += 1
            right = parse_atom()
            val = val and right
        return val

    def parse_atom():
        nonlocal pos
        if pos >= len(tokens) or tokens[pos] == ')' or tokens[pos].upper() in ('AND', 'OR', 'WITH'):
            raise IndexError('incomplete license expression')
        tok = tokens[pos]
        pos += 1
        if tok == '(':
            val = parse_or()
            if pos < len(tokens) and tokens[pos] == ')':
                pos += 1
            return val
        ok = _canon(tok) in ALLOWED
        if pos < len(tokens) and tokens[pos].upper() == 'WITH':  # an exception only relaxes the license
            pos += 2
        return ok

    try:
        result = parse_or()
    except IndexError:
        return False
    return result and pos == len(tokens)


def python_license(meta):
    """SPDX-ish license string of a Python distribution from its metadata dict."""
    if meta.get('license_expression'):
        return meta['license_expression']
    text = (meta.get('license') or '').strip()
    if text and '\n' not in text and len(text) < 80 and (license_ok(text) or _canon(text) != text):
        return _canon(text)
    ids = []
    for c in meta.get('classifiers', []):
        if c.startswith('License :: '):
            leaf = c.split(' :: ')[-1]
            ids.append(_canon(leaf))
    if ids:
        return ' OR '.join(dict.fromkeys(ids))
    return text.splitlines()[0] if text else ''


# ---------- lock files ----------

def uv_lock_packages(root):
    path = os.path.join(root, 'backend/uv.lock')
    with open(path, 'rb') as f:
        data = tomllib.load(f)
    return {pep503(p['name']): p.get('version', '') for p in data.get('package', [])}


def check_python_lock(root, run_uv=True):
    problems = []
    if not os.path.isfile(os.path.join(root, 'backend/pyproject.toml')):
        return problems
    if not os.path.isfile(os.path.join(root, 'backend/uv.lock')):
        return ['backend/uv.lock is missing (T-06)']
    if run_uv:
        r = subprocess.run(['uv', 'lock', '--check', '--offline'], cwd=os.path.join(root, 'backend'),
                           capture_output=True, text=True)
        if r.returncode:
            problems.append('backend/uv.lock does not match pyproject.toml (`uv lock --check`): '
                            + (r.stderr or r.stdout).strip().splitlines()[-1])
    for f in FOREIGN_LOCKS:
        if os.path.exists(os.path.join(root, 'backend', f)):
            problems.append(f'backend/{f}: foreign lock file (uv.lock is the only Python lock)')
    return problems


def check_pnpm_lock(root):
    import yaml
    problems = []
    pkg_path = os.path.join(root, 'panel/package.json')
    if not os.path.isfile(pkg_path):
        return problems
    lock_path = os.path.join(root, 'panel/pnpm-lock.yaml')
    if not os.path.isfile(lock_path):
        return ['panel/pnpm-lock.yaml is missing (T-06)']
    with open(pkg_path, encoding='utf-8') as f:
        pkg = json.load(f)
    with open(lock_path, encoding='utf-8') as f:
        lock = yaml.safe_load(f) or {}
    if not re.fullmatch(r'pnpm@\d+\.\d+\.\d+', str(pkg.get('packageManager', ''))):
        problems.append('panel/package.json: `packageManager` must pin an exact pnpm@x.y.z')
    if not str(lock.get('lockfileVersion', '')).startswith('9.'):
        problems.append(f'panel/pnpm-lock.yaml: lockfileVersion {lock.get("lockfileVersion")!r} is not 9.x')
    importer = (lock.get('importers') or {}).get('.', {})
    for section in ('dependencies', 'devDependencies', 'optionalDependencies'):
        want = pkg.get(section) or {}
        have = {k: (v or {}).get('specifier') for k, v in (importer.get(section) or {}).items()}
        for name in sorted(set(want) | set(have)):
            if want.get(name) != have.get(name):
                problems.append(f'panel/pnpm-lock.yaml: {section}.{name} is {have.get(name)!r} in the lock but '
                                f'{want.get(name)!r} in package.json (run pnpm install)')
    for f in FOREIGN_LOCKS:
        if os.path.exists(os.path.join(root, 'panel', f)):
            problems.append(f'panel/{f}: foreign lock file (pnpm-lock.yaml is the only npm lock)')
    return problems


def check_dockerfile(root):
    path = os.path.join(root, 'Dockerfile')
    if not os.path.isfile(path):
        return []
    with open(path, encoding='utf-8') as f:
        text = f.read()
    problems = []
    for line in text.splitlines():
        if re.search(r'\bpnpm\s+(install|i)\b', line) and '--frozen-lockfile' not in line:
            problems.append(f'Dockerfile: `{line.strip()}` installs without --frozen-lockfile')
        if re.search(r'\buv\s+sync\b', line) and not re.search(r'--frozen\b|--locked\b', line):
            problems.append(f'Dockerfile: `{line.strip()}` syncs without --frozen/--locked')
        if re.search(r'\bnpm\s+(install|i|ci)\b|\byarn\b|\bpip\s+install\b', line):
            problems.append(f'Dockerfile: `{line.strip()}` bypasses the lock files')
    return problems


# ---------- approved versions ----------

def adr_versions(root):
    """{package: {versions}} from the 'Approved versions' section of ADR-0003."""
    path = os.path.join(root, ADR)
    out = {}
    if not os.path.isfile(path):
        return out
    with open(path, encoding='utf-8') as f:
        text = f.read()
    m = re.search(r'^## Approved versions\n(.*?)(?=^## |\Z)', text, re.M | re.S)
    if not m:
        return out
    for line in m.group(1).splitlines():
        lm = re.match(r'^\s*[-*]\s*`([^`]+)`\s*:\s*(.+)$', line)
        if lm:
            out[pep503(lm.group(1))] = set(re.findall(r'`([^`]+)`', lm.group(2)))
    return out


def check_versions(root, lock_pkgs, pyproject_deps):
    problems = []
    approved = adr_versions(root)
    if 'duckdb' not in approved or not approved['duckdb']:
        problems.append(f'{ADR}: no "Approved versions" entry for `duckdb`')
    elif 'duckdb' in lock_pkgs:
        if lock_pkgs['duckdb'] not in approved['duckdb']:
            problems.append(f'backend/uv.lock: duckdb {lock_pkgs["duckdb"]} is not approved in {ADR} '
                            f'({", ".join(sorted(approved["duckdb"]))})')
        spec = next((d for d in pyproject_deps if pep503(re.split(r'[\s\[<>=!~;]', d, 1)[0]) == 'duckdb'), None)
        if spec is None or not re.search(r'==\s*[\w.]+', spec):
            problems.append(f'backend/pyproject.toml: duckdb must be pinned with == ({spec or "not declared"})')
    if 'mcp' in lock_pkgs and not lock_pkgs['mcp'].startswith('2.'):
        problems.append(f'backend/uv.lock: mcp {lock_pkgs["mcp"]} is not the MCP Python SDK 2.x (T-06)')
    return problems


def pyproject_deps(root):
    path = os.path.join(root, 'backend/pyproject.toml')
    if not os.path.isfile(path):
        return []
    with open(path, 'rb') as f:
        data = tomllib.load(f)
    deps = list(data.get('project', {}).get('dependencies', []))
    for group in (data.get('dependency-groups') or {}).values():
        deps += [d for d in group if isinstance(d, str)]
    return deps


def pnpm_packages(root):
    """{lock key: lock entry} of panel/pnpm-lock.yaml."""
    import yaml
    path = os.path.join(root, 'panel/pnpm-lock.yaml')
    if not os.path.isfile(path):
        return {}
    with open(path, encoding='utf-8') as f:
        return (yaml.safe_load(f) or {}).get('packages') or {}


def check_llm(py_names, npm_names):
    problems = [f'backend/uv.lock: {n} is an LLM SDK (ADR-0007: no model in MIA)'
                for n in sorted(py_names) if LLM_SDKS_PY.match(n)]
    problems += [f'panel/pnpm-lock.yaml: {n} is an LLM SDK (ADR-0007: no model in MIA)'
                 for n in sorted(npm_names) if LLM_SDKS_NPM.match(n)]
    return problems


# ---------- license inventories ----------

_PY_INVENTORY = r'''
import importlib.metadata as m, json
out = []
for d in m.distributions():
    md = d.metadata
    out.append({"name": md["Name"], "version": d.version, "license_expression": md.get("License-Expression"),
                "license": md.get("License"), "classifiers": md.get_all("Classifier") or []})
print(json.dumps(out))
'''


def python_inventory(root):
    """[{name, version, license_expression, license, classifiers}] of the backend environment."""
    r = subprocess.run(['uv', 'run', '--frozen', 'python', '-c', _PY_INVENTORY], cwd=os.path.join(root, 'backend'), capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError('cannot read the backend environment: ' + (r.stderr or r.stdout).strip()[-300:])
    return json.loads(r.stdout)


def npm_inventory(root, packages):
    """({lock key: license}, [missing keys]) from panel/node_modules/.pnpm."""
    found, missing = {}, []
    store = os.path.join(root, 'panel/node_modules/.pnpm')
    for key in packages:
        name = key.rsplit('@', 1)[0] if not key.startswith('@') else '@' + key[1:].rsplit('@', 1)[0]
        hits = glob.glob(os.path.join(glob.escape(store), glob.escape(key.replace('/', '+')) + '*',
                                      'node_modules', name, 'package.json'))
        if not hits:
            missing.append(key)
            continue
        with open(hits[0], encoding='utf-8') as f:
            pj = json.load(f)
        lic = pj.get('license') or pj.get('licenses') or ''
        if isinstance(lic, dict):
            lic = lic.get('type', '')
        if isinstance(lic, list):
            lic = ' OR '.join(x.get('type', '') if isinstance(x, dict) else str(x) for x in lic)
        found[key] = str(lic)
    return found, missing


def check_licenses(py_inventory, lock_pkgs, npm_found, npm_missing, packages):
    problems, notes = [], []
    installed = set()
    for meta in py_inventory:
        name = pep503(meta['name'])
        installed.add(name)
        if name == 'mia':
            continue
        lic = python_license(meta)
        if not license_ok(lic):
            problems.append(f'python {meta["name"]} {meta["version"]}: license {lic or "unknown"!r} '
                            f'is not AGPL-3.0 compatible or not recognised')
    for name in sorted(set(lock_pkgs) - installed):
        notes.append(f'python {name} {lock_pkgs[name]}: in uv.lock but not installed on this platform')
    for key, lic in sorted(npm_found.items()):
        if not license_ok(lic):
            problems.append(f'npm {key}: license {lic or "unknown"!r} is not AGPL-3.0 compatible or not recognised')
    skipped = 0
    for key in sorted(npm_missing):
        entry = packages.get(key) or {}
        if entry.get('os') or entry.get('cpu') or entry.get('libc'):
            skipped += 1
        else:
            problems.append(f'npm {key}: in pnpm-lock.yaml but not installed (run pnpm install --frozen-lockfile)')
    if skipped:
        notes.append(f'npm: {skipped} platform-specific lock package(s) are not installed here (os/cpu)')
    return problems, notes


def check(root):
    problems, notes = [], []
    problems += check_python_lock(root)
    problems += check_pnpm_lock(root)
    problems += check_dockerfile(root)
    has_py = os.path.isfile(os.path.join(root, 'backend/uv.lock'))
    lock_pkgs = uv_lock_packages(root) if has_py else {}
    problems += check_versions(root, lock_pkgs, pyproject_deps(root))
    packages = pnpm_packages(root)
    npm_names = {k.rsplit('@', 1)[0] if not k.startswith('@') else '@' + k[1:].rsplit('@', 1)[0] for k in packages}
    problems += check_llm(set(lock_pkgs), npm_names)
    py_inv = []
    if has_py:
        try:
            py_inv = python_inventory(root)
        except RuntimeError as e:
            problems.append(str(e))
    npm_found, npm_missing = ({}, [])
    if packages:
        if not os.path.isdir(os.path.join(root, 'panel/node_modules/.pnpm')):
            problems.append('panel/node_modules is not installed; licenses cannot be read '
                            '(run pnpm install --frozen-lockfile)')
        else:
            npm_found, npm_missing = npm_inventory(root, packages)
    p, n = check_licenses(py_inv, lock_pkgs if py_inv else {}, npm_found, npm_missing, packages)
    return problems + p, notes + n


def main():
    ap = argparse.ArgumentParser(description='deps:check: lock files, approved versions, licenses')
    ap.add_argument('--root', default='.')
    a = ap.parse_args()
    problems, notes = check(os.path.abspath(a.root))
    for n in notes:
        print(f'NOTE {n}')
    for p in problems:
        print(f'✗ {p}')
    if problems:
        print(f'deps:check FAIL: {len(problems)} problem(s)')
        return 1
    print('deps:check PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())
