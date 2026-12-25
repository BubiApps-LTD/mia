#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The README truth gate `readme:truth` (P25.06, ADR-0061 G-TRUTH): README.md states only what is true today.

Every number in the README's prose has an entry in docs/assets/readme-claims.json whose source backs it
(infra/scripts/doc_claims.py). On top of that the README:
  - holds no `TARGET` or `ASSET` marker;
  - writes one connector count, the registry's sources (backend/mia/connectors/registry.py, ECB exchange rates are
    reference data, not a source), and "<n> of <N>" only as the account or the docs split of connector.yaml (J-25);
  - has "What can I ask?" followed directly by "## Install", "Who is it for" once and "Not for you if" before
    Install, and at most WORD_SHARE of the round-2 draft's words (DRAFT_WORDS, J-30);
  - carries the trust-boundary sentence and its link (J-27), the `tools/list` size of docs/mcp/tool-schemas.md
    and its `analyst` row (what that token hands a model, P25.22) in the paragraph that names a client other
    than Claude Code (J-28), the client line
    `docker exec mia agent-header` and never `docker exec mia mia agent-header` (J-33);
  - shows every `docker run` line in a code block, backslash-wrapped and pinned (infra/scripts/test_install_paths.py),
    a persistent line and the hardened compose line (J-34); while CHANGELOG.md has no released version: no release
    badge, "Build from source (today)" before any "After the first release" label, every pinned line under that
    label and a status line that says pre-release (J-23);
  - says "Set up MIA with the demo data." only after the `--rm` throwaway line (J-24);
  - names in its "these five:" list exactly its comparison table's columns, with each competitor row sourced or at
    most four of them (J-26);
  - names in "## Where does my data go?" the two volumes, the opt-in update check to api.github.com (off by
    default), "only reads" and "never pushes" for repositories and the memory pruning values of the claims file (J-29);
  - links the no-terminal path for a growth lead (docs/quickstart.md#ask-without-a-terminal, J-32);
  - shows REC-6 as its first recording and, as its second, one whose transcript ends on the approval card (J-37);
  - ends with the trademark footnote (ADR-0057); links no tracking file (TODO.md, RUNLOG.md: CONTRIBUTING does, S9);
    asks "Why do they differ?", never "Who is right?" (J-31); keeps code lines within MAX_CODE_LINE characters for
    the 324 px phone column (J-35); every Markdown link and HTML src, srcset and href resolves.

Usage: readme_truth.py [--root .]   Exit: 0 clean · 1 problem
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import doc_claims  # noqa: E402
import test_install_paths as install  # noqa: E402

README = 'README.md'
DRAFT = 'docs/research/public-readiness-2026-12/readme-draft.md'
DRAFT_WORDS = 3610          # words(DRAFT): the round-2 draft without its header, comments and tags
WORD_SHARE = 0.70           # the README keeps at most 70% of the draft's words (J-30)
MAX_CODE_LINE = 80          # characters per code line (J-35; the docker run wrap of test_install_paths)
TOOL_SCHEMAS = 'docs/mcp/tool-schemas.md'
TRADEMARKS = 'docs/assets/brand/trademarks.md'
MEDIA = 'docs/assets/media.json'
TRUST_SENTENCE = 'an agent with docker access is an administrator'
TRUST_LINK = 'docs/security/threat-model.md#trust-boundary'
GROWTH_LINK = 'docs/quickstart.md#ask-without-a-terminal'
DEMO_PHRASE = 'Set up MIA with the demo data.'
CLIENT_LINE = 'docker exec mia agent-header'
OTHER_CLIENTS = ('Codex', 'Cursor', 'Gemini CLI', 'VS Code')
BUDGET = 'backend/mia/memory/budget.py'
PRUNING = ('REVISION_KEEP_DAYS', 'REVISION_KEEP_NEWEST')
TRACKING = ('TODO.md', 'RUNLOG.md')
LINK_RE = re.compile(r'\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)|\b(?:src|href|srcset)="([^"]+)"')
COUNT_RE = re.compile(r'(?<![\w.,])(\d+)(?: of (\d+))? (?:data )?(?:sources|connectors)\b')


def read(root, rel):
    path = os.path.join(root, rel)
    return open(path, encoding='utf-8').read() if os.path.isfile(path) else ''


def words(text):
    """The words a reader sees: no `> ` header lines at the top, no HTML comment and no tag."""
    lines = text.splitlines()
    while lines and (lines[0].startswith('> ') or not lines[0].strip()):
        lines.pop(0)
    body = re.sub(r'<!--.*?-->', '', '\n'.join(lines), flags=re.S)
    return len(re.sub(r'<[^>]+>', ' ', body).split())


def _sections(text):
    """[(heading, body)] of the `## ` sections, in order."""
    parts = re.split(r'^## (.+)$', text, flags=re.M)
    return [(parts[i].strip(), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


def _section(text, title):
    return next((body for head, body in _sections(text) if head == title), None)


def _flat(text):
    return ' '.join(text.split())


def _code_blocks(text):
    return re.findall(r'```[^\n]*\n(.*?)```', text, flags=re.S)


def _strip_code(text):
    return re.sub(r'`[^`\n]*`', '', re.sub(r'```.*?```', '', text, flags=re.S))


def _paragraphs(text):
    return [p for p in re.split(r'\n\s*\n', text) if p.strip()]


# --- the rules (pure: text in, problems out) ---------------------------------------------------------------

def marker_problems(text):
    return [f'{README}: holds a {m} marker (nothing unbuilt is shown as built)'
            for m in ('TARGET', 'ASSET') if re.search(rf'\b{m}\b', text)]


def count_problems(text, counts):
    """counts: {'sources': N, 'account': A, 'docs': D}."""
    p = []
    for m in COUNT_RE.finditer(_strip_code(re.sub(r'<!--.*?-->', '', text, flags=re.S))):
        part, whole = int(m.group(1)), m.group(2)
        if whole is None and part != counts['sources']:
            p.append(f'{README}: "{m.group(0)}": MIA has {counts["sources"]} sources (the registry, ECB not counted)')
        if whole is not None:
            if int(whole) != counts['sources']:
                p.append(f'{README}: "{m.group(0)}": MIA has {counts["sources"]} sources, not {whole}')
            if part not in (counts['account'], counts['docs']):
                p.append(f'{README}: "{m.group(0)}": {part} is neither the account ({counts["account"]}) nor the '
                         f'docs ({counts["docs"]}) split of connector.yaml')
    return p


def order_problems(text):
    p = []
    heads = [h for h, _ in _sections(text)]
    if 'What can I ask?' not in heads:
        p.append(f'{README}: no "## What can I ask?" section')
    elif heads.index('What can I ask?') + 1 >= len(heads) or heads[heads.index('What can I ask?') + 1] != 'Install':
        p.append(f'{README}: "## Install" must follow "## What can I ask?" directly')
    who = len(re.findall(r'who is it for', text, flags=re.I))
    if who != 1:
        p.append(f'{README}: "Who is it for" appears {who} times (once)')
    install_at = text.find('\n## Install')
    nfy = text.find('Not for you if')
    if nfy < 0 or install_at < 0 or nfy > install_at:
        p.append(f'{README}: "Not for you if" must come before "## Install"')
    return p


def length_problems(text, draft_words=DRAFT_WORDS):
    n = words(text)
    if n > WORD_SHARE * draft_words:
        return [f'{README}: {n} words, {n / draft_words:.0%} of the draft\'s {draft_words} (at most '
                f'{WORD_SHARE:.0%})']
    return []


def trust_problems(text):
    p = []
    if TRUST_SENTENCE not in _flat(text).lower():
        p.append(f'{README}: the trust-boundary sentence "{TRUST_SENTENCE}" is missing')
    if f'({TRUST_LINK})' not in text:
        p.append(f'{README}: must link the trust boundary ({TRUST_LINK})')
    return p


CONTEXT_PRESET = 'analyst'  # the token preset whose model-facing size the README quotes (P25.22)
PRESET_ROW = re.compile(r'^\| `(?P<preset>[^`]+)` \| [^|]+ \| (?P<tools>[\d,]+) \| (?P<full>[\d,]+) bytes, about '
                        r'(?P<full_tokens>[\d,]+) tokens \| (?P<model>[\d,]+) bytes, about (?P<model_tokens>[\d,]+) '
                        r'tokens \|$', re.M)


def context_problems(text, schemas):
    """The context cost of tool-schemas.md, quoted next to a client other than Claude Code (J-28): the full
    `tools/list` size and, since P25.22, what an `analyst` token's list hands a model (its table row), each
    with its bytes and tokens."""
    m = re.search(r'`tools/list`: ([\d,]+) bytes, about ([\d,]+) tokens', schemas)
    if not m:
        return [f'{TOOL_SCHEMAS}: no "`tools/list`: <bytes> bytes, about <tokens> tokens" line']
    row = next((r for r in PRESET_ROW.finditer(schemas) if r.group('preset') == CONTEXT_PRESET), None)
    if row is None:
        return [f'{TOOL_SCHEMAS}: no `{CONTEXT_PRESET}` row in the per-token table (P25.22)']
    paras = [para for para in _paragraphs(text) if 'tools/list' in para]
    if not paras:
        return [f'{README}: does not state the size of `tools/list` (J-28)']
    wanted = (m.group(1), m.group(2), row.group('tools'), row.group('model'), row.group('model_tokens'))
    good = [para for para in paras if all(_quoted(v, para) for v in wanted)
            and CONTEXT_PRESET in para and any(c in para for c in OTHER_CLIENTS)]
    if not good:
        return [f'{README}: the `tools/list` paragraph must quote the full list ({m.group(1)} bytes, about '
                f'{m.group(2)} tokens) and what an `{CONTEXT_PRESET}` token gives a model ({row.group("tools")} '
                f'tools, {row.group("model")} bytes, about {row.group("model_tokens")} tokens) and name a client '
                f'other than Claude Code ({", ".join(OTHER_CLIENTS)})']
    return []


def _quoted(value, para):
    return re.search(r'(?<![\d,])' + re.escape(value) + r'(?![\d]|,\d)', para) is not None


def client_problems(text):
    p = []
    if CLIENT_LINE not in text:
        p.append(f'{README}: lacks the client line `{CLIENT_LINE}` (J-33)')
    if 'docker exec mia mia agent-header' in text:
        p.append(f'{README}: the client line is `{CLIENT_LINE}`, not `docker exec mia mia agent-header` (J-33)')
    return p


def install_problems(text, version, is_released):
    p = []
    runs = list(install.docker_runs(text))
    for lines, heading, inline in runs:
        p += [f'{README}: {x}' for x in install.check_run(lines, heading, inline, version=version,
                                                        is_released=is_released)]
    kinds = {'--rm' in ' '.join(lines).split() and 'throwaway' or 'persistent' for lines, _, _ in runs}
    if 'persistent' not in kinds:
        p.append(f'{README}: needs the pinned `docker run` one-liner (J-34)')
    if 'docker compose up -d --wait' not in text:
        p.append(f'{README}: needs the hardened compose line `docker compose up -d --wait` (J-34)')
    if not is_released:
        if re.search(r'<img\b[^>]*(?:src="[^"]*(?:/v/release|release[^"]*badge|badge[^"]*release)|'
                     r'alt="(?:latest )?release\b)', text, flags=re.I):
            p.append(f'{README}: a release badge while CHANGELOG.md has no released version (J-23)')
        src, label = text.find(install.SOURCE_LABEL), text.find(install.LABEL)
        first_run = min([text.find('docker run ')] if 'docker run ' in text else [len(text)])
        if src < 0 or (label >= 0 and src > label) or src > first_run:
            p.append(f'{README}: "{install.SOURCE_LABEL}" must come first, before "{install.LABEL}" and any '
                     '`docker run` (J-23)')
        compose = text.find('docker compose up -d --wait')
        if compose >= 0 and (label < 0 or compose < label):
            p.append(f'{README}: the pinned compose line belongs under "{install.LABEL}" (J-23)')
        status = re.search(r'^(?:> )?\**Status:?\**:?.*$', text, flags=re.M)
        if not status or 'pre-release' not in status.group(0).lower():
            p.append(f'{README}: the status line must say pre-release while no version is released (J-23)')
    return p


def demo_problems(text):
    """Each "Set up MIA with the demo data." follows the `--rm` throwaway line, never a named-volume one-liner."""
    p, last, fence, buf = [], None, False, []
    for line in text.splitlines():
        if line.lstrip().startswith('```'):
            if fence and buf and buf[0].strip().startswith('docker run '):
                last = 'throwaway' if '--rm' in ' '.join(buf).split() else 'persistent'
            fence, buf = not fence, []
            continue
        if fence:
            buf.append(line)
            continue
        if DEMO_PHRASE in line and last != 'throwaway':
            p.append(f'{README}: "{DEMO_PHRASE}" only after the `--rm` throwaway line (J-24; got {last or "none"})')
    return p


def _norm(cell):
    return re.sub(r'\s+', ' ', re.sub(r'[*_`]', '', cell)).strip().rstrip('.;,').strip().lower()


def five_problems(text):
    """"these five:" lists exactly the comparison table's columns; competitor rows sourced or at most four."""
    m = re.search(r'these five:\s*\n((?:\s*- .+\n?)+)', text)
    table = re.search(r'^\|\s*\|(.+)\|\s*\n\|[-| :]+\|\s*\n((?:\|.*\|\s*\n?)+)', text, flags=re.M)
    if not m and not table:
        return []
    if not m:
        return [f'{README}: a comparison table without a "these five:" list']
    five = [_norm(x) for x in re.findall(r'^\s*- (.+)$', m.group(1), flags=re.M)]
    if not table:
        return [f'{README}: "these five" without a comparison table']
    p = []
    columns = [_norm(c) for c in table.group(1).split('|')]
    if five != columns:
        p.append(f'{README}: "these five" names {five}, the table columns are {columns} (J-26)')
    if len(five) != 5:
        p.append(f'{README}: "these five" names {len(five)} things (J-26)')
    rows = [r for r in table.group(2).splitlines() if r.strip()]
    competitors = [r for r in rows if not r.split('|')[1].strip().strip('*').startswith('MIA')]
    unsourced = [r for r in competitors if not re.search(r'\]\([^)]+\)', r)]
    if unsourced and len(competitors) > 4:
        p.append(f'{README}: {len(competitors)} competitor rows, {len(unsourced)} without a source (source each '
                 'row or cut to four, J-26)')
    return p


def data_problems(text, claims, constants):
    sec = _section(text, 'Where does my data go?')
    if sec is None:
        return [f'{README}: no "## Where does my data go?" section (J-29)']
    p = [f'{README}: "Where does my data go?" lacks {needle!r} (J-29)'
         for needle in ('mia-data', 'mia-keys', 'api.github.com', 'off by default', 'only reads', 'never pushes')
         if needle not in sec]
    mine = [c for c in claims.get('claims', []) if c.get('page') == README]
    for name in PRUNING:
        got = [v for c in mine if c.get('source') == f'constant:{BUDGET}:{name}' for v in c.get('values', [])]
        if not got:
            p.append(f'{README}: no claim sourced from {BUDGET}:{name} (the memory pruning rule, J-29)')
        for v in got:
            if v not in doc_claims.numbers(sec):
                p.append(f'{README}: "Where does my data go?" lacks the pruning value {v} ({name})')
            if int(v.replace(',', '')) != constants.get(name):
                p.append(f'{README}: {v} is not {name} = {constants.get(name)}')
    return p


def growth_problems(text):
    return [] if f'({GROWTH_LINK})' in text else \
        [f'{README}: must link the no-terminal path for a growth lead ({GROWTH_LINK}, J-32)']


def proof_problems(text, media):
    """The README's recordings (manifest entries REC-n): REC-6 first, then one ending on the approval card."""
    by_file = {rel: a for a in media.get('assets', []) for rel in a.get('files', {}).values()}
    recs = []
    for m in re.finditer(r'<img\b[^>]*\bsrc="([^"]+)"', text):
        a = by_file.get(os.path.normpath(m.group(1)))
        if a and re.fullmatch(r'REC-\d+', a['id']) and a['id'] not in recs:
            recs.append(a['id'])
    p = []
    if not recs or recs[0] != 'REC-6':
        p.append(f'{README}: the first recording shown must be REC-6, the weekly question (J-37; got {recs[:1]})')
    if len(recs) < 2:
        p.append(f'{README}: a second recording, ending on the approval card, must follow (J-37)')
    else:
        second = next(a for a in media['assets'] if a['id'] == recs[1])
        steps = second.get('_steps')
        if steps is None or not steps or steps[-1].get('kind') != 'card':
            p.append(f'{README}: the second recording ({recs[1]}) does not end on the approval card (J-37)')
    return p


def footer_problems(text, footnote):
    p = []
    section = text.rsplit('\n## ', 1)[-1]
    if not section.startswith('Trademarks\n') or not section.rstrip().endswith(footnote):
        p.append(f'{README}: must end with a "## Trademarks" section ending with the footnote of {TRADEMARKS}')
    for rel in TRACKING:
        if re.search(rf'\]\({re.escape(rel)}\)|href="{re.escape(rel)}"', text):
            p.append(f'{README}: links the tracking file {rel} (CONTRIBUTING.md links it, S9)')
    if 'Who is right?' in text:
        p.append(f'{README}: ask "Why do they differ?", not "Who is right?" (J-31)')
    for block in _code_blocks(text):
        for line in block.splitlines():
            if len(line) > MAX_CODE_LINE:
                p.append(f'{README}: a code line of {len(line)} characters (at most {MAX_CODE_LINE}, J-35): '
                         f'{line[:40]!r}')
    return p


def link_problems(text, root):
    p = []
    body = re.sub(r'```.*?```', '', text, flags=re.S)
    body = re.sub(r'`[^`\n]*`', '', body)
    for md, attr in LINK_RE.findall(body):
        for target in ([md] if md else [t.strip().split(' ')[0] for t in attr.split(',')]):
            if not target or re.match(r'^[a-z][a-z0-9+.-]*:', target) or target.startswith('#'):
                continue
            if not os.path.exists(os.path.join(root, target.split('#')[0])):
                p.append(f'{README}: broken link -> {target}')
    return p


# --- the repository ----------------------------------------------------------------------------------------

def connector_counts(root):
    """{'sources', 'account', 'docs'}: the registry's connectors without reference data, split by verification."""
    import yaml
    reg = read(root, 'backend/mia/connectors/registry.py')
    modules = dict((cls, mod) for mod, cls in re.findall(r'^from mia\.connectors\.(\w+) import (\w+Connector)$',
                                                          reg, flags=re.M))
    block = re.search(r'^CONNECTORS[^=]*= \((.*?)^\)', reg, flags=re.M | re.S)
    names = re.findall(r'(\w+Connector)\b', block.group(1)) if block else []
    out = {'sources': 0, 'account': 0, 'docs': 0}
    for cls in names:
        spec = yaml.safe_load(read(root, f'backend/mia/connectors/{modules[cls]}/connector.yaml'))
        if spec.get('category') == 'reference':
            continue
        out['sources'] += 1
        out[spec.get('verification')] = out.get(spec.get('verification'), 0) + 1
    return out


def media_with_steps(root):
    media = json.loads(read(root, MEDIA) or '{}')
    for a in media.get('assets', []):
        if a.get('transcript') and os.path.isfile(os.path.join(root, a['transcript'])):
            a['_steps'] = json.loads(read(root, a['transcript'])).get('steps')
    return media


def footnote(root):
    m = re.search(r'<!-- footnote:start -->\n(.+?)\n<!-- footnote:end -->', read(root, TRADEMARKS), flags=re.S)
    return m.group(1).strip() if m else '<the footnote of trademarks.md>'


def problems(root=REPO, text=None, draft_words=DRAFT_WORDS):
    """Every problem of README.md (or of `text`, read as the README of `root`)."""
    text = read(root, README) if text is None else text
    if not text:
        return [f'{README}: missing']
    claims = doc_claims.load(root) or {}
    constants = doc_claims.constants(os.path.join(root, BUDGET)) if os.path.isfile(os.path.join(root, BUDGET)) else {}
    p = marker_problems(text)
    p += doc_claims.check(root, [README], claims, {README: text})
    p += count_problems(text, connector_counts(root))
    p += order_problems(text) + length_problems(text, draft_words) + trust_problems(text)
    p += context_problems(text, read(root, TOOL_SCHEMAS)) + client_problems(text)
    p += install_problems(text, install.project_version(root), install.released(root))
    p += demo_problems(text) + five_problems(text) + data_problems(text, claims, constants)
    p += growth_problems(text) + proof_problems(text, media_with_steps(root))
    p += footer_problems(text, footnote(root)) + link_problems(text, root)
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(description='README.md states only sourced, checked facts (P25.06)')
    ap.add_argument('--root', default=REPO)
    root = os.path.abspath(ap.parse_args(argv).root)
    found = problems(root)
    for x in found:
        print(f'FAIL {x}')
    print('readme:truth: PASS' if not found else f'readme:truth: {len(found)} problem(s)')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
