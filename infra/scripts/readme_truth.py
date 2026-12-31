#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The README truth gate `readme:truth` (P25.06, ADR-0061 G-TRUTH): README.md states only what is true today.

Every number in the README's prose has an entry in docs/assets/readme-claims.json whose source backs it
(infra/scripts/doc_claims.py). On top of that the README:
  - holds no `TARGET` or `ASSET` marker;
  - writes one connector count, the registry's sources (backend/mia/connectors/registry.py, ECB exchange rates are
    reference data, not a source), and "<n> of <N>" only as the account or the docs split of connector.yaml or
    as the sources that can be connected today (J-25, P25.23);
  - says which sources can be connected in this version (P25.23, infra/scripts/source_status.py over the
    registry and the `schedulable = False` mark): the status line holds "<k> of <N> sources can be connected
    today" and names the others; the source list of "What does it connect to?" marks each of them with
    source_status.NOT_YET; "Can my agent change my ads?" names the ad platforms that can be connected and the
    others only in its sentence about the demo's sandbox; every page of the claims file's `source_lists`
    (README.md included) says so on each line that names one of them, each one's docs/connectors page says so
    before its first section, and the landing grid's `soon` flags and the hero's `soon_ids` name exactly them;
  - has "What can I ask?" followed directly by "## Install", "Who is it for" once and "Not for you if" before
    Install, and at most WORD_SHARE of the round-2 draft's words (DRAFT_WORDS, J-30);
  - says in its Install requirements "Tested on Linux" and that macOS with Docker Desktop or OrbStack and Windows
    with WSL2 are not tested yet, with a text claim backed by the "Not tested yet" line of
    docs/operations/deployment.md, and one line "Each source needs its own credential" that links the source
    catalog docs/connectors/README.md (P25.26);
  - carries the trust-boundary sentence and its link (J-27) in a paragraph that names both halves of the fix, a
    scoped token and a shell kept from the Docker socket (P25.27); in "Can my agent change my ads?" the paragraph
    of "Only after you approve" states its condition (an agent shell that cannot run `docker` on the MIA host),
    links the trust boundary and holds the engine's re-authentication sentence (reauthentication_sentence of
    backend/mia/actions/guardrails.py, read without importing the backend), and "with your password" appears
    nowhere (P25.27); the `tools/list` size of docs/mcp/tool-schemas.md
    and its `analyst` row (what that token hands a model, P25.22) in the paragraph that names a client other
    than Claude Code (J-28), the client line
    `docker exec mia agent-header` and never `docker exec mia mia agent-header` (J-33); in "## Install" each of
    Cursor, Gemini CLI and VS Code in a paragraph that says "no model has called", Claude Code with a version a
    recording claims, and in "Who is it for?" the growth lead's sentence with HTTPS, a read-only token and the
    no-terminal link (P25.28);
  - shows every `docker run` line in a code block, backslash-wrapped and pinned (infra/scripts/test_install_paths.py),
    a persistent line and the hardened compose line (J-34); while CHANGELOG.md has no released version: no release
    badge, "Build from source (today)" before any "After the first release" label, every pinned line and the
    compose code line under that label (a heading or the `<summary>` of a `<details>` block) and a status line
    that says pre-release (J-23); today's step 1 runs `mia:local` after `docker build -t mia:local .` (P25.25);
  - says "Set up MIA with the demo data." only after the `--rm` throwaway line (J-24);
  - names in its "these five:" list exactly its comparison table's columns, with each competitor row sourced or at
    most four of them (J-26);
  - names in "## Where does my data go?" the two volumes, the opt-in update check to api.github.com (off by
    default), "only reads" and "never pushes" for repositories and the memory pruning values of the claims file (J-29);
  - links the no-terminal path for a growth lead (docs/quickstart.md#ask-without-a-terminal, J-32);
  - shows REC-6 as its first recording and, as its second, one whose transcript ends on the approval card (J-37,
    found through any file of the entry, its static still included); every sentence of the caption under a
    recording shown as a still, but its 'Watch the session' link, is the text of a README claim (P25.34, ADR-0061);
  - links its hero (the `<a href>` and the caption's first link) to the REC-1 section of the use-case page and the
    caption's second link to its REC-2 section, both headings of that page; the caption states the demo end the
    hero transcript is pinned to (its `demo.end`) and the command `mia demo --end <that day>` (P25.32);
  - ends with the trademark footnote (ADR-0057); links no tracking file (TODO.md, RUNLOG.md: CONTRIBUTING does, S9);
    asks "Why do they differ?", never "Who is right?" (J-31); keeps code lines within MAX_CODE_LINE characters for
    the 324 px phone column (J-35); every Markdown link and HTML src, srcset and href resolves.

Usage: readme_truth.py [--root .]   Exit: 0 clean · 1 problem
"""
import argparse
import ast
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import doc_claims  # noqa: E402
import source_status  # noqa: E402
import test_install_paths as install  # noqa: E402

README = 'README.md'
DRAFT = 'docs/research/public-readiness-2026-12/readme-draft.md'
DRAFT_WORDS = 3610          # words(DRAFT): the round-2 draft without its header, comments and tags
WORD_SHARE = 0.72           # at most this share of the draft's words (J-30: 70%; owner's Why note 2026-12-31: 72%)
MAX_CODE_LINE = 80          # characters per code line (J-35; the docker run wrap of test_install_paths)
TOOL_SCHEMAS = 'docs/mcp/tool-schemas.md'
TRADEMARKS = 'docs/assets/brand/trademarks.md'
MEDIA = 'docs/assets/media.json'
ALTERNATIVES = 'docs/alternatives.md'
VENDOR_MCP_SENTENCE = "If you ask one question about one source, use that vendor's own MCP server."
BUILD_LINK = 'docs/alternatives.md#build-it-yourself'
TRUST_SENTENCE = 'an agent with docker access is an administrator'
TRUST_LINK = 'docs/security/threat-model.md#trust-boundary'
GROWTH_LINK = 'docs/quickstart.md#ask-without-a-terminal'
DEMO_PHRASE = 'Set up MIA with the demo data.'
USE_CASE = 'docs/use-cases/why-revenue-dropped.md'
HERO_SHORT = USE_CASE + '#the-short-session-rec-1'         # REC-1, the short session the hero comes from
HERO_LONG = USE_CASE + '#the-longer-investigation-rec-2'   # REC-2, the longer investigation of the question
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
            if part not in (counts['account'], counts['docs'], counts.get('connectable')):
                p.append(f'{README}: "{m.group(0)}": {part} is neither the account ({counts["account"]}) nor the '
                         f'docs ({counts["docs"]}) split of connector.yaml, nor the sources that can be connected '
                         f'today ({counts.get("connectable")})')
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


TRUST_FIXES = ('scoped token', 'Docker socket')   # both halves of the fix (P25.27)


def trust_problems(text):
    p = []
    if TRUST_SENTENCE not in _flat(text).lower():
        p.append(f'{README}: the trust-boundary sentence "{TRUST_SENTENCE}" is missing')
    if f'({TRUST_LINK})' not in text:
        p.append(f'{README}: must link the trust boundary ({TRUST_LINK})')
    para = next((_flat(x) for x in _paragraphs(text) if TRUST_SENTENCE in _flat(x).lower()), None)
    for fix in TRUST_FIXES if para is not None else ():
        if fix not in para:
            p.append(f'{README}: the trust-boundary paragraph must name "{fix}" (both halves of the fix, P25.27)')
    return p


GUARDRAILS = 'backend/mia/actions/guardrails.py'
APPROVE = 'Only after you approve'
CONDITION = 'cannot run `docker` on the MIA host'
OLD_REAUTH = 'with your password'


def reauthentication_sentence(root=REPO):
    """The engine's sentence for when MIA asks again: REAUTH_RULES and reauthentication_sentence() taken out of
    guardrails.py with ast and run on their own, so the backend's imports are not needed (P25.27)."""
    tree = ast.parse(read(root, GUARDRAILS) or '\n')
    keep = [n for n in tree.body
            if (isinstance(n, ast.AnnAssign) and getattr(n.target, 'id', '') == 'REAUTH_RULES')
            or (isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == 'REAUTH_RULES' for t in n.targets))
            or (isinstance(n, ast.FunctionDef) and n.name == 'reauthentication_sentence')]
    env = {'Final': object}
    exec(compile(ast.Module(body=keep, type_ignores=[]), GUARDRAILS, 'exec'), env)  # noqa: S102 (repo file)
    fn = env.get('reauthentication_sentence')
    return fn() if fn else ''


def approval_problems(text, sentence):
    """P25.27: the ad-change promise holds for the setup the README recommends. In "Can my agent change my ads?"
    the paragraph of APPROVE also states its condition and links the trust boundary, and holds the engine's
    re-authentication sentence; the old "with your password" wording appears nowhere."""
    p = []
    if OLD_REAUTH in _flat(text):
        p.append(f'{README}: says "{OLD_REAUTH}"; write the engine\'s re-authentication sentence instead (P25.27)')
    sec = _section(text, WRITES_SECTION)
    para = next((_flat(x) for x in _paragraphs(sec or '') if APPROVE in x), None)
    if para is None:
        return p + [f'{README}: "{WRITES_SECTION}" has no paragraph with "{APPROVE}"']
    if CONDITION not in para:
        p.append(f'{README}: "{APPROVE}" must state its condition: "{CONDITION}" (P25.27)')
    if f'({TRUST_LINK})' not in para:
        p.append(f'{README}: the "{APPROVE}" paragraph must link the trust boundary ({TRUST_LINK})')
    if not sentence or sentence not in para:
        p.append(f'{README}: the "{APPROVE}" paragraph must hold the engine\'s re-authentication sentence '
                 f'({GUARDRAILS}): "{sentence}"')
    return p


AD_PERMISSION_STEPS = ('Suggest ad changes', 'Allow ad account changes', 'agent-header')
ASK_STEP = '### 3. Ask'
COUNT_WORDS = r'(?:two|three|four|five)\s+things'
KEY_BACKUP = 'key backup'
KEY_BACKUP_CONDITION = 'when MIA made the key'


def ad_permission_problems(text):
    """P25.37: "Can my agent change my ads?" names what the human confirms before a first proposal: a token with
    the propose label, the Guardrails master switch, and that the token-less helper never gets the permission."""
    sec = _flat(_section(text, WRITES_SECTION) or '')
    return [f'{README}: "{WRITES_SECTION}" must name "{w}" (the steps before a first ad proposal, P25.37)'
            for w in AD_PERMISSION_STEPS if w not in sec]


def _step(text, head):
    at = text.find(f'\n{head}\n')
    if at < 0:
        return None
    rest = text[at + len(head) + 2:]
    end = re.search(r'^#{2,3} ', rest, flags=re.M)
    return rest[:end.start()] if end else rest


def ask_count_problems(text):
    """P25.37: step 3 names what the human does on MIA's pages without a count word that has no ledger source,
    and offers the key backup only with its condition (a compose user brings their own key and never gets one)."""
    step = _step(text, ASK_STEP)
    if step is None:
        return []
    p = []
    for para in _paragraphs(_strip_code(step)):
        flat = _flat(para)
        m = re.search(COUNT_WORDS, flat, flags=re.I)
        if m:
            p.append(f'{README}: "{ASK_STEP}" says "{m.group(0)}", a count without a ledger source (P25.37)')
        if KEY_BACKUP in flat and KEY_BACKUP_CONDITION not in flat:
            p.append(f'{README}: "{ASK_STEP}" offers the {KEY_BACKUP} without "{KEY_BACKUP_CONDITION}" (P25.37)')
    return p


DEPLOYMENT = 'docs/operations/deployment.md'
TESTED = 'Tested on Linux'
UNTESTED = 'Not tested yet'
REQUIREMENTS = ('Tested on Linux', 'macOS with Docker Desktop or OrbStack', 'Windows with WSL2', 'not tested yet')
CREDENTIALS = 'Each source needs its own credential'
CATALOG_LINK = 'docs/connectors/README.md'


def requirements_problems(text, claims):
    """P25.26: the Install requirements say what was tested and what was not, backed by deployment.md's tested
    environments line, and one line says each source needs its own credential and links the source catalog."""
    sec = _section(text, 'Install')
    if sec is None:
        return []  # order_problems names the missing section
    flat = _flat(sec.split('\n### ', 1)[0])
    p = [f'{README}: the Install requirements lack {n!r} (what was tested, P25.26)' for n in REQUIREMENTS
         if n not in flat]
    if CREDENTIALS not in flat:
        p.append(f'{README}: the Install requirements lack {CREDENTIALS!r} (one credentials line, P25.26)')
    elif f'({CATALOG_LINK})' not in flat:
        p.append(f'{README}: the line {CREDENTIALS!r} must link the source catalog ({CATALOG_LINK})')
    mine = [c for c in claims.get('claims', []) if c.get('page') == README
            and any(TESTED in t for t in c.get('text') or [])]
    if TESTED in flat and not any(c.get('source', '').startswith(f'file:{DEPLOYMENT}')
                                  and any(UNTESTED in e for e in c.get('evidence') or []) for c in mine):
        p.append(f'{README}: "{TESTED}" needs a text claim sourced from {DEPLOYMENT} whose evidence holds '
                 f'"{UNTESTED}" (P25.26)')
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


GENERATED_ONLY = ('Cursor', 'Gemini CLI', 'VS Code')  # MIA prints their lines; no model has called through them
NO_CALL = 'no model has called'
TESTED_CLIENT = 'Claude Code'
VERSION_RE = re.compile(r'(?<![\w.])\d+\.\d+\.\d+(?![\w]|\.\d)')
GROWTH = ('HTTPS', 'read-only token')


def client_claim_problems(text, claims):
    """P25.28: the client lines say what was run and what was only generated. Each of GENERATED_ONLY that
    "## Install" names is named in one of its paragraphs that says NO_CALL; Claude Code is named there with a
    version claimed from a recording (`recording:REC-n`); the growth-lead sentence of "Who is it for?" says what
    their developer sets up (HTTPS, a read-only token) and links the no-terminal path."""
    p = []
    sec = _section(text, 'Install')
    if sec is not None:
        paras = [_flat(x) for x in _paragraphs(_strip_code(sec))]
        for name in GENERATED_ONLY:
            named = [x for x in paras if name in x]
            if named and not any(NO_CALL in x for x in named):
                p.append(f'{README}: "## Install" names {name} but no paragraph naming it says {NO_CALL!r} '
                         '(only the line is generated, P25.28)')
        recorded = {v for c in claims.get('claims', []) if c.get('page') == README
                    and c.get('source', '').startswith('recording:') for v in c.get('values', [])}
        if any(TESTED_CLIENT in x for x in paras) and not any(
                TESTED_CLIENT in x and set(VERSION_RE.findall(x)) & recorded for x in paras):
            p.append(f'{README}: "## Install" names {TESTED_CLIENT} without a paragraph that gives the version a '
                     'recording claims (recording:REC-n, P25.28)')
    who = _section(text, 'Who is it for?')
    if who is not None:
        lead = [s for s in _sentences(_flat(who)) if 'growth lead' in s]
        if not lead:
            p.append(f'{README}: "Who is it for?" has no sentence for the growth lead (P25.28)')
        elif not any(all(n in s for n in GROWTH) and f'({GROWTH_LINK})' in s for s in lead):
            p.append(f'{README}: the sentence for the growth lead in "Who is it for?" must say {GROWTH[0]!r} and '
                     f'{GROWTH[1]!r} and link {GROWTH_LINK} (P25.28)')
    return p


def install_problems(text, version, is_released):
    p = []
    runs = list(install.install_runs(text))
    for lines, heading, inline, built in runs:
        p += [f'{README}: {x}' for x in install.check_run(lines, heading, inline, version=version,
                                                        is_released=is_released, local_built=built)]
    kinds = {'--rm' in ' '.join(lines).split() and 'throwaway' or 'persistent' for lines, _, _, _ in runs}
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
        if any(fence and 'docker compose up -d --wait' in line and install.LABEL not in heading
               for line, heading, fence in install.walk(text)):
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


def _table_rows(text):
    """The body rows of the first Markdown table that has an empty first header cell, as lists of cells."""
    table = re.search(r'^\|\s*\|(.+)\|\s*\n\|[-| :]+\|\s*\n((?:\|.*\|\s*\n?)+)', text, flags=re.M)
    if not table:
        return []
    return [[c.strip() for c in r.strip().strip('|').split('|')] for r in table.group(2).splitlines() if r.strip()]


def _products(label):
    """The products a row label names: its parenthesized list, without a trailing ellipsis."""
    m = re.search(r'\)?\s*\(([^()]+)\)\s*$', re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', label))
    return [x.strip().rstrip('…').strip() for x in m.group(1).split(',')] if m else []


def _slug(heading):
    return re.sub(r'\s+', '-', re.sub(r'[^\w\s-]', '', heading.strip().lower()))


def alternatives_problems(text, alt):
    """P25.29: each competitor row names two or three products of the same row of docs/alternatives.md and links a
    section of it; the section says when a vendor's own MCP server is enough and links the build-it-yourself path."""
    sec = _section(text, 'Alternatives')
    if sec is None:
        return []
    p = []
    mine = [r for r in _table_rows(sec) if not r[0].strip('*').startswith('MIA')]
    theirs = [r for r in _table_rows(alt) if not r[0].strip('*').startswith('MIA')]
    anchors = {_slug(h) for h in re.findall(r'^#{1,6} (.+)$', alt, flags=re.M)}
    if len(mine) != len(theirs):
        p.append(f'{README}: {len(mine)} competitor rows, {ALTERNATIVES} has {len(theirs)}')
    for row, other in zip(mine, theirs):
        label = row[0]
        name = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', label)
        link = re.search(r'\]\((docs/alternatives\.md)(#[^)]*)?\)', label)
        if not link or not link.group(2):
            p.append(f'{README}: the row {name!r} links no section of {ALTERNATIVES}')
        elif link.group(2)[1:] not in anchors:
            p.append(f'{README}: the row {name!r} links {link.group(2)}, which is no heading of {ALTERNATIVES}')
        listed = _products(other[0])
        if not listed:  # a single-product row: the product is the first word of its label
            listed = [re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', other[0]).split()[0]]
        named = _products(label) or [w for w in listed if w in name.split()]
        need = min(2, len(listed))
        if not named:
            p.append(f'{README}: the row {name!r} names no product (name {need} of {listed})')
            continue
        if len(named) < need:
            p.append(f'{README}: the row {name!r} names {len(named)} product, {ALTERNATIVES} names {listed}')
        for prod in named:
            if prod not in listed:
                p.append(f'{README}: in the row {name!r}, {prod!r} is not in the same row of {ALTERNATIVES} ({listed})')
    flat = _flat(sec)
    if VENDOR_MCP_SENTENCE not in flat:
        p.append(f'{README}: "## Alternatives" lacks the vendor-MCP sentence {VENDOR_MCP_SENTENCE!r}')
    if f']({BUILD_LINK})' not in flat:
        p.append(f'{README}: "## Alternatives" does not link the build-it-yourself path {BUILD_LINK}')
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


def still_caption_problems(text, claims):
    """P25.34 (ADR-0061): the <sub> caption under a recording shown as a still (the one holding its
    '[Watch the session](...)' link): each sentence but the link is the text of a README claim."""
    claimed = [doc_claims.page_flat(t) for c in (claims or {}).get('claims', []) if c.get('page') == README
               for t in c.get('text') or []]
    p = []
    for m in re.finditer(r'</picture>\s*(?:</p>\s*)?<sub>(.*?)</sub>', text, re.S):
        caption = m.group(1)
        if '[Watch the session](' not in caption:
            continue
        for sentence in _sentences(doc_claims.page_flat(caption)):
            if sentence.startswith('[Watch the session]'):
                continue
            if not any(sentence in t for t in claimed):
                p.append(f'{README}: the recording caption sentence {sentence!r} is the text of no README claim '
                         f'in {doc_claims.CLAIMS} (ADR-0061)')
    return p


def _hero_block(text):
    """The `<a href>` that wraps the hero picture and the `<sub>` caption under it: (href, caption) or (None, '')."""
    m = re.search(r'<a href="([^"]+)">\s*<picture>(?:(?!</picture>).)*?readme/hero-.*?</a>\s*<sub>(.*?)</sub>',
                  text, flags=re.S)
    return (m.group(1), m.group(2)) if m else (None, '')


def hero_caption(text):
    return _hero_block(text)[1]


def hero_pin(root):
    """The demo end the hero's transcript was recorded on (its `demo.end`), or None."""
    hero = json.loads(read(root, HERO) or '{}')
    rec = json.loads(read(root, hero.get('transcript', '')) or '{}') if hero.get('transcript') else {}
    return (rec.get('demo') or {}).get('end')


def hero_link_problems(text, page):
    """P25.32: the hero links REC-1's section, the caption REC-1's and then REC-2's; both are headings of `page`."""
    href, caption = _hero_block(text)
    p = []
    if href != HERO_SHORT:
        p.append(f'{README}: the hero links {href}, not the short session {HERO_SHORT} (P25.32)')
    links = re.findall(r'\]\(([^)\s]+)\)', caption)
    if (links[:1] or [None])[0] != HERO_SHORT:
        p.append(f"{README}: the hero caption's first link is {links[:1]}, not the short session {HERO_SHORT}")
    if (links[1:2] or [None])[0] != HERO_LONG:
        p.append(f"{README}: the hero caption's second link is {links[1:2]}, not the longer investigation "
                 f'{HERO_LONG}')
    heads = {_slug(h) for h in re.findall(r'^#{1,6} (.+)$', page, flags=re.M)}
    for target in (HERO_SHORT, HERO_LONG):
        anchor = target.split('#', 1)[1]
        if anchor not in heads:
            p.append(f'{USE_CASE}: no heading #{anchor} for the hero caption (P25.32)')
    return p


def pin_problems(text, end):
    """P25.32: the hero caption states the pinned demo end of the hero transcript and the command that loads it."""
    caption = hero_caption(text)
    p = []
    if not end or f'pinned to end on {end}' not in ' '.join(caption.split()):
        p.append(f"{README}: the hero caption does not say the demo data is pinned to end on {end} (the hero "
                 f"transcript's demo.end)")
    if not end or f'`mia demo --end {end}`' not in caption:
        p.append(f'{README}: the hero caption does not give the command `mia demo --end {end}`')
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


# --- which sources can be connected today (P25.23) -------------------------------------------------------

CONNECT_SECTION = 'What does it connect to?'
WRITES_SECTION = 'Can my agent change my ads?'
EXEMPT = '<!-- not a MIA source -->'  # a line that names a vendor for another reason (its own MCP server, a mark)


def _names(src):
    return (src['name'],) + source_status.ALIASES.get(src['id'], ())


def _mentions(line, src):
    return any(re.search(r'(?<![\w])' + re.escape(n) + r'(?![\w])', line) for n in _names(src))


def _marked(line):
    low = line.lower()
    return any(m in low for m in source_status.MARKERS) or ('demo' in low and 'sandbox' in low)


def _sentences(text):
    return [x for x in re.split(r'(?<=[.!?])\s+', _flat(text)) if x]


def status_source_problems(text, srcs):
    """The status line says how many of the sources can be connected today and names the ones that cannot."""
    status = re.search(r'^(?:> )?\**Status:?\**:?.*$', text, flags=re.M)
    line = status.group(0) if status else ''
    k, n = sum(s['connectable'] for s in srcs), len(srcs)
    p = []
    if f'{k} of {n} sources can be connected today' not in line:
        p.append(f'{README}: the status line must say "{k} of {n} sources can be connected today" (P25.23)')
    for s in srcs:
        if not s['connectable'] and not _mentions(line, s):
            p.append(f'{README}: the status line must name {s["name"]}, which cannot be connected yet (P25.23)')
    return p


def connect_list_problems(text, srcs):
    """In "What does it connect to?", each bullet name of a source that cannot be connected yet carries NOT_YET
    right after it, and a source that can be connected never does."""
    sec = _section(text, CONNECT_SECTION)
    if sec is None:
        return [f'{README}: no "## {CONNECT_SECTION}" section']
    bullets = '\n'.join(x for x in sec.splitlines() if x.startswith('- '))
    p = []
    for s in srcs:
        if not _mentions(bullets, s):
            p.append(f'{README}: the source list of "{CONNECT_SECTION}" does not name {s["name"]}')
            continue
        marked = re.search(re.escape(s['name']) + r' ' + re.escape(source_status.NOT_YET), bullets) is not None
        if not s['connectable'] and not marked:
            p.append(f'{README}: "{s["name"]}" in the source list lacks "{source_status.NOT_YET}" (P25.23)')
        if s['connectable'] and marked:
            p.append(f'{README}: "{s["name"]}" can be connected today; drop "{source_status.NOT_YET}"')
    return p


def writes_source_problems(text, srcs):
    """"Can my agent change my ads?" names the ad platforms an owner can connect today, and an ad platform that
    cannot be connected yet only in a sentence about the demo's sandbox, where nothing is sent, or in one that says
    it cannot be connected (a MARKERS phrase, P25.34)."""
    sec = _section(text, WRITES_SECTION)
    if sec is None:
        return [f'{README}: no "## {WRITES_SECTION}" section']
    prose = re.sub(r'<picture>.*?</picture>', '', re.sub(r'<!--.*?-->', '', sec, flags=re.S), flags=re.S)
    plain = [x for x in _sentences(prose) if not _marked(x)]  # the demo-sandbox sentence, or one saying it cannot
    p = []
    for s in srcs:
        if s['category'] != 'ads':
            continue
        named = any(_mentions(x, s) for x in plain)
        if s['connectable'] and not named:
            p.append(f'{README}: "{WRITES_SECTION}" must name {s["name"]}, an ad platform you can connect today')
        if not s['connectable'] and named:
            p.append(f'{README}: "{WRITES_SECTION}" names {s["name"]} outside the demo sentence; it cannot be '
                     'connected in this version (P25.23)')
    return p


def line_source_problems(page, text, srcs):
    """Every line of a page that names a source that cannot be connected yet says so on that line (a MARKERS
    phrase, or a sentence about the demo's sandbox); a line ending in EXEMPT names the vendor for another reason.
    README.md: its Trademarks section is not a source list."""
    if page == README:
        text = text.split('\n## Trademarks\n', 1)[0]
    p = []
    for n, line in enumerate(text.splitlines(), start=1):
        if EXEMPT in line or _marked(line):
            continue
        for s in srcs:
            if not s['connectable'] and _mentions(line, s):
                p.append(f'{page}:{n}: names {s["name"]} without saying it cannot be connected in this version '
                         f'(e.g. "{source_status.NOT_YET}", P25.23)')
    return p


def connector_page_problems(root, srcs):
    """The source page of a connector that cannot be connected yet says so before its first section."""
    p = []
    for s in srcs:
        if s['connectable']:
            continue
        rel = f'docs/connectors/{s["id"].replace("_", "-")}.md'
        head = read(root, rel).split('\n## ', 1)[0]
        if not head:
            p.append(f'{rel}: missing')
        elif not _marked(head):
            p.append(f'{rel}: must say before its first section that {s["name"]} cannot be connected in this '
                     'version (P25.23)')
    return p


GRID = 'site/src/data/source-grid.json'
HERO = 'docs/assets/readme/hero.json'


def media_source_problems(root, srcs):
    """The landing grid's `soon` flags and the hero's `soon_ids` are the sources that cannot be connected yet."""
    want = sorted(s['id'] for s in srcs if not s['connectable'])
    p = []
    grid = json.loads(read(root, GRID) or '{}')
    flagged = sorted(e['id'] for c in grid.get('categories', []) for e in c.get('sources', []) if e.get('soon'))
    if flagged != want:
        p.append(f'{GRID}: the sources flagged "soon" are {flagged}, the ones that cannot be connected yet {want}')
    hero = json.loads(read(root, HERO) or '{}')
    if sorted(hero.get('soon_ids', [])) != want:
        p.append(f'{HERO}: soon_ids are {sorted(hero.get("soon_ids", []))}, the sources that cannot be connected '
                 f'yet {want}')
    return p


def source_list_problems(root, claims, readme_text=None):
    """Every page of the claims file's `source_lists` agrees with the registry (README.md included)."""
    srcs = source_status.data_sources(root)
    pages = (claims.get('source_lists') or {}).get('pages', [])
    p = []
    for page in pages:
        text = readme_text if page == README and readme_text is not None else read(root, page)
        if not text:
            p.append(f'{page}: missing (a page of source_lists in {doc_claims.CLAIMS})')
            continue
        p += line_source_problems(page, text, srcs)
    if README not in pages:
        p.append(f'{doc_claims.CLAIMS}: source_lists must hold {README}')
    return p + connector_page_problems(root, srcs) + media_source_problems(root, srcs)


# --- the repository ----------------------------------------------------------------------------------------

def connector_counts(root):
    """{'sources', 'account', 'docs', 'connectable', 'connectable-account', 'connectable-docs', 'not-connectable'}:
    the registry's connectors without reference data, split by verification and by whether the panel can connect
    them in this version (source_status.py, P25.23)."""
    out = {'sources': 0, 'account': 0, 'docs': 0, 'connectable': 0, 'connectable-account': 0,
           'connectable-docs': 0, 'not-connectable': 0}
    for s in source_status.data_sources(root):
        out['sources'] += 1
        out[s['verification']] = out.get(s['verification'], 0) + 1
        if s['connectable']:
            out['connectable'] += 1
            out[f'connectable-{s["verification"]}'] = out.get(f'connectable-{s["verification"]}', 0) + 1
        else:
            out['not-connectable'] += 1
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
    p += requirements_problems(text, claims) + approval_problems(text, reauthentication_sentence(root))
    p += ad_permission_problems(text) + ask_count_problems(text)
    p += context_problems(text, read(root, TOOL_SCHEMAS)) + client_problems(text) + client_claim_problems(text, claims)
    p += install_problems(text, install.project_version(root), install.released(root))
    p += demo_problems(text) + five_problems(text) + data_problems(text, claims, constants)
    p += alternatives_problems(text, read(root, ALTERNATIVES))
    p += growth_problems(text) + proof_problems(text, media_with_steps(root)) + still_caption_problems(text, claims)
    p += hero_link_problems(text, read(root, USE_CASE)) + pin_problems(text, hero_pin(root))
    p += footer_problems(text, footnote(root)) + link_problems(text, root)
    srcs = source_status.data_sources(root)
    p += status_source_problems(text, srcs) + connect_list_problems(text, srcs) + writes_source_problems(text, srcs)
    p += source_list_problems(root, claims, text)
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
