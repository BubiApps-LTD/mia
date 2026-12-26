#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P25.05 (J-24, J-26, J-27, J-29, J-31, J-32, J-33, J-36): the linked public pages.

Each page exists with a `> Last updated` stamp; every number in their prose has an entry in
docs/assets/readme-claims.json whose source backs it (infra/scripts/doc_claims.py); the trust-boundary sentence
and its link are in docs/security-model.md; the five names after "these five" in docs/alternatives.md equal the
comparison table's columns, and its competitor rows are sourced or at most four; the brief and pruning numbers of
docs/memory.md equal the constants of backend/mia/memory/budget.py; no link points to a missing file; no hit of
infra/scripts/forbidden_names.py. docs/quickstart.md holds its `docker run` lines to infra/scripts/test_install_paths.py
(P25.25: a `mia:local` line after `docker build -t mia:local .` is today's path). The checkers also run, red first, on synthetic pages that break each rule
(names in them are fictitious). Run: python3 this file"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import doc_claims  # noqa: E402
import forbidden_names  # noqa: E402
import test_install_paths  # noqa: E402

PAGES = (
    'docs/quickstart.md',
    'docs/questions.md',
    'docs/memory.md',
    'docs/alternatives.md',
    'docs/security-model.md',
    'docs/faq.md',
    'docs/use-cases/why-revenue-dropped.md',
)
BUDGET = 'backend/mia/memory/budget.py'
MEMORY_CONSTANTS = ('MAX_BRIEF_BYTES', 'REVISION_KEEP_DAYS', 'REVISION_KEEP_NEWEST')
TRUST_SENTENCE = 'an agent with docker access is an administrator'
TRUST_LINK = 'security/threat-model.md#trust-boundary'
LINK_RE = re.compile(r'\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)|\b(?:src|href|srcset)="([^"]+)"')


def read(rel):
    path = os.path.join(REPO, rel)
    return open(path, encoding='utf-8').read() if os.path.isfile(path) else ''


# --- checkers (pure: text in, problems out) ---------------------------------------------------------------

def stamp_problems(rel, text):
    head = text.splitlines()[:6]
    return [] if any(re.match(r'> Last updated: \d{4}-\d{2}-\d{2} — ', l) for l in head) else \
        [f'{rel}: no "> Last updated: YYYY-MM-DD — <task>" stamp at the top']


def link_problems(rel, text, root=REPO):
    p = []
    body = re.sub(r'```.*?```', '', text, flags=re.S)
    body = re.sub(r'`[^`\n]*`', '', body)
    for md, html in LINK_RE.findall(body):
        for target in ([md] if md else [t.strip().split(' ')[0] for t in html.split(',')]):
            if not target or re.match(r'^[a-z][a-z0-9+.-]*:', target) or target.startswith('#'):
                continue
            full = os.path.normpath(os.path.join(root, os.path.dirname(rel), target.split('#')[0]))
            if not os.path.exists(full):
                p.append(f'{rel}: broken link -> {target}')
    return p


def _norm(cell):
    return re.sub(r'\s+', ' ', re.sub(r'[*_`]', '', cell)).strip().rstrip('.;,').strip().lower()


def five_problems(text):
    """"these five:" is followed by a list of exactly the comparison table's column headers, in order; the
    competitor rows (after MIA's) are each sourced by a link, or there are at most four."""
    p = []
    m = re.search(r'these five:\s*\n((?:\s*- .+\n?)+)', text)
    if not m:
        return ['docs/alternatives.md: no "these five:" list']
    five = [_norm(x) for x in re.findall(r'^\s*- (.+)$', m.group(1), flags=re.M)]
    table = re.search(r'^\|\s*\|(.+)\|\s*\n\|[-| :]+\|\s*\n((?:\|.*\|\s*\n?)+)', text, flags=re.M)
    if not table:
        return p + ['docs/alternatives.md: no comparison table (a header row starting with an empty cell)']
    columns = [_norm(c) for c in table.group(1).split('|')]
    if five != columns:
        p.append(f'docs/alternatives.md: "these five" names {five}, the table columns are {columns}')
    if len(five) != 5:
        p.append(f'docs/alternatives.md: "these five" names {len(five)} things')
    rows = [r for r in table.group(2).splitlines() if r.strip()]
    competitors = [r for r in rows if not r.split('|')[1].strip().strip('*').startswith('MIA')]
    unsourced = [r for r in competitors if not re.search(r'\]\([^)]+\)', r)]
    if unsourced and len(competitors) > 4:
        p.append(f'docs/alternatives.md: {len(competitors)} competitor rows, {len(unsourced)} without a source '
                 '(source each row or cut to four)')
    return p


def trust_problems(text):
    p = []
    if TRUST_SENTENCE not in ' '.join(text.lower().split()):
        p.append(f'docs/security-model.md: the trust-boundary sentence "{TRUST_SENTENCE}" is missing')
    if f'../docs/{TRUST_LINK}' not in text and f'({TRUST_LINK})' not in text and f'(./{TRUST_LINK})' not in text:
        p.append(f'docs/security-model.md: must link the trust-boundary paragraph ({TRUST_LINK})')
    return p


def data_location_problems(text):
    """J-29: "Where does my data go?" names the two volumes, the opt-in update check, read-only repos, pruning."""
    m = re.search(r'^## Where does my data go\?\n(.*?)(?=^## |\Z)', text, flags=re.M | re.S)
    if not m:
        return ['docs/security-model.md: no "## Where does my data go?" section']
    sec = m.group(1)
    p = []
    for needle in ('mia-data', 'mia-keys', 'api.github.com', 'off by default', 'only reads the repository, never '
                   'pushes', 'memory.md#revisions'):
        if needle not in sec:
            p.append(f'docs/security-model.md: "Where does my data go?" lacks {needle!r}')
    return p


def faq_problems(text):
    p = []
    if 'Who is right?' in text:
        p.append('docs/faq.md: ask "Why do they differ?", not "Who is right?" (J-31)')
    for needle, why in (('Why do they differ?', 'J-31'), ('days MIA recorded', 'J-31 history'),
                        ('(../LICENSE)', 'AGPL answers link the licence')):
        if needle not in text:
            p.append(f'docs/faq.md: lacks {needle!r} ({why})')
    # AGPL-3.0 section 13 covers every user who interacts with a modified version over a network, staff included
    if re.search(r'outside (?:your|the) (?:organi[sz]ation|company|team)', text, re.I):
        p.append('docs/faq.md: the licence answer limits section 13 to users outside the organization; the '
                 'licence covers all users interacting with a modified MIA over a network')
    if 'section 13' not in text:
        p.append('docs/faq.md: the licence answer does not name section 13 of the licence')
    return p


def quickstart_problems(text, version, is_released):
    p = []
    runs = list(test_install_paths.install_runs(text))
    kinds = {'--rm' in ' '.join(lines).split() and 'throwaway' or 'persistent' for lines, _, _, _ in runs}
    if kinds != {'persistent', 'throwaway'}:
        p.append(f'docs/quickstart.md: needs the pinned one-liner and the --rm throwaway demo (got {sorted(kinds)})')
    for lines, heading, inline, built in runs:
        p += [f'docs/quickstart.md: {x}' for x in test_install_paths.check_run(
            lines, heading, inline, version=version, is_released=is_released, local_built=built)]
    for needle in ('docker compose up -d --wait', 'docker exec mia agent-header', 'claude.ai', 'ChatGPT',
                   'operations/remote-access.md', 'MMP', 'SKAN'):
        if needle not in text:
            p.append(f'docs/quickstart.md: lacks {needle!r}')
    if 'docker exec mia mia agent-header' in text:
        p.append('docs/quickstart.md: the client line is `docker exec mia agent-header` (J-33)')
    demo = text.find('Set up MIA with the demo data.')
    rm = text.find('--rm')
    if demo >= 0 and (rm < 0 or demo < rm):
        p.append('docs/quickstart.md: "Set up MIA with the demo data." only after the --rm throwaway line (J-24)')
    return p


def memory_problems(claims, budget_constants):
    """docs/memory.md claims the three budget constants, and each claimed value equals the constant."""
    p = []
    mine = [c for c in claims.get('claims', []) if c.get('page') == 'docs/memory.md']
    for name in MEMORY_CONSTANTS:
        got = [c for c in mine if c.get('source') == f'constant:{BUDGET}:{name}']
        if not got:
            p.append(f'docs/memory.md: no claim sourced from {BUDGET}:{name}')
        for c in got:
            for v in c.get('values', []):
                if int(v.replace(',', '')) != budget_constants.get(name):
                    p.append(f'docs/memory.md: {v} is not {name} = {budget_constants.get(name)}')
    return p


USE_CASE = 'docs/use-cases/why-revenue-dropped.md'
SHORT = '## The short session (REC-1)'
LONG = '## The longer investigation (REC-2)'
DIFFER = '## Why the two sessions differ'
MONTH_DAY = re.compile(r'\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{1,2}\b')


def doc_claims_slug(heading):
    """The GitHub anchor of a heading: lower case, punctuation other than `-` dropped, spaces to `-`."""
    return re.sub(r'\s+', '-', re.sub(r'[^\w\s-]', '', heading.strip().lower()))


def _unquote(text):
    """A page as a quoted answer is matched against it: the `> ` quote marks gone, whitespace collapsed."""
    return ' '.join(text.replace('\n> ', '\n').replace('\n>\n', '\n').split())


def section(text, heading):
    """The body of a `## ` section (its heading line given whole), up to the next `## ` heading; '' if absent."""
    m = re.search(rf'^{re.escape(heading)}\n(.*?)(?=^## |\Z)', text, flags=re.M | re.S)
    return m.group(1) if m else ''


def pin_problems(rel, text, end):
    """P25.32: the page says in one sentence that the recordings ran on a demo pinned to `end`, and how to get it."""
    p = []
    sentence = next((s for s in re.split(r'(?<=[.!?])\s+', ' '.join(text.split())) if f'pinned to end on {end}' in s),
                    None)
    if sentence is None:
        p.append(f'{rel}: no sentence says the demo data is pinned to end on {end}')
    if f'`mia demo --end {end}`' not in text:
        p.append(f'{rel}: does not give the command that pins the demo (`mia demo --end {end}`)')
    return p


def use_case_problems(text, answer, steps=None, rec1_answer=None, end=None):
    """REC-1 and REC-2 in full: their recordings, every line of REC-2's session block a recorded step, both
    answers quoted whole, the pinned demo end with its command, and why the two sessions differ (P25.32)."""
    p = []
    m = re.search(rf'^{re.escape(LONG)}\n.*?```text\n(.*?)```', text, flags=re.M | re.S)
    if steps is not None:
        recorded = {(s['kind'], s.get('text') or s.get('name', '') + ('  ' + s['args'] if s.get('args') else ''))
                    for s in steps}
        prefixes = {'you    ': 'prompt', 'agent  ': 'text', 'call   ': 'tool', '       ': 'result'}
        lines = m.group(1).splitlines() if m else []
        if len(lines) != len(steps) - 1:
            p.append(f'{USE_CASE}: the session block has {len(lines)} lines, REC-2 has '
                     f'{len(steps) - 1} steps before the answer')
        for line in lines:
            kind = next((k for pre, k in prefixes.items() if line.startswith(pre)), None)
            if (kind, line[7:]) not in recorded:
                p.append(f'{USE_CASE}: not a recorded REC-2 step: {line[:60]!r}')
    if 'REC-2' not in text or 'recordings/REC-2' not in text:
        p.append(f'{USE_CASE}: must show REC-2 (its recording)')
    if ' '.join(answer.split()) not in _unquote(text):
        p.append(f'{USE_CASE}: REC-2\'s final answer is not quoted in full')
    if rec1_answer is not None:
        short = section(text, SHORT)
        if not short:
            p.append(f'{USE_CASE}: no section "{SHORT}"')
        if 'recordings/REC-1' not in short:
            p.append(f'{USE_CASE}: the REC-1 section must show REC-1 (its recording)')
        if ' '.join(rec1_answer.split()) not in _unquote('\n' + short):
            p.append(f'{USE_CASE}: REC-1\'s final answer is not quoted in full in its section')
        if not m:
            p.append(f'{USE_CASE}: no section "{LONG}" with REC-2\'s session block')
    if end is not None:
        p += pin_problems(USE_CASE, text, end)
        differ = section(text, DIFFER)
        if len(re.findall(r'^- ', differ, flags=re.M)) != 2:
            p.append(f'{USE_CASE}: "{DIFFER}" must hold two bullets (revenue and Play releases)')
    return p


def visible_numbers(hero):
    """Every number a reader sees on the hero: digit runs (doc_claims.NUMBER) and month-day dates (`Aug 21`)."""
    strings = [e[k] for e in hero.get('evidence', []) for k in ('label', 'value', 'value_phone') if e.get(k)]
    strings += [hero[k] for k in ('finding', 'finding_note', 'close') if hero.get(k)]
    out = []
    for s in strings:
        for n in MONTH_DAY.findall(s) + doc_claims.NUMBER.findall(MONTH_DAY.sub('', s)):
            if n not in out:
                out.append(n)
    return out


def hero_target():
    """The page and the section the README hero links (its `<a href>` around the hero picture)."""
    m = re.search(r'<a href="([^"]+)">\s*<picture>(?:(?!</picture>).)*?readme/hero-', read('README.md'), flags=re.S)
    assert m, 'README.md: no <a href> around the hero picture'
    page, _, anchor = m.group(1).partition('#')
    return page, anchor


def rec_json(rec):
    import json
    return json.load(open(os.path.join(REPO, f'docs/assets/recordings/{rec}.json'), encoding='utf-8'))


def rec2_steps():
    return rec_json('REC-2')['steps']


# --- the pages in the repo --------------------------------------------------------------------------------

def test_pages_exist_with_a_stamp():
    for rel in PAGES:
        text = read(rel)
        assert text, f'{rel} is missing'
        assert not stamp_problems(rel, text), stamp_problems(rel, text)


def test_every_number_is_claimed_and_sourced():
    problems = doc_claims.check(REPO, PAGES)
    assert not problems, '\n'.join(problems)


def test_trust_boundary_and_data_location():
    text = read('docs/security-model.md')
    problems = trust_problems(text) + data_location_problems(text)
    assert not problems, problems


def test_these_five_equal_the_table_columns():
    problems = five_problems(read('docs/alternatives.md'))
    assert not problems, problems


def test_memory_numbers_equal_the_budget_constants():
    env = doc_claims.constants(os.path.join(REPO, BUDGET))
    assert all(isinstance(env.get(n), int) for n in MEMORY_CONSTANTS), env
    problems = memory_problems(doc_claims.load(REPO) or {}, env)
    assert not problems, problems


def test_faq_quickstart_and_use_case():
    version = test_install_paths.project_version(REPO)
    released = test_install_paths.released(REPO)
    problems = faq_problems(read('docs/faq.md')) + quickstart_problems(read('docs/quickstart.md'), version, released)
    steps = rec2_steps()
    rec1 = rec_json('REC-1')
    problems += use_case_problems(read(USE_CASE), steps[-1]['text'], steps, rec1_answer=rec1['steps'][-1]['text'],
                                  end=rec1['demo']['end'])
    assert rec1['steps'][-1]['kind'] == 'text' and len(rec1['steps']) == 31, 'REC-1 steps[30] is its answer'
    assert not problems, problems


def test_every_hero_number_is_on_the_page_it_links():
    import json
    hero = json.load(open(os.path.join(REPO, 'docs/assets/readme/hero.json'), encoding='utf-8'))
    page, anchor = hero_target()
    text = read(page)
    heads = {doc_claims_slug(h): h for h in re.findall(r'^## (.+)$', text, flags=re.M)}
    assert anchor in heads, f'{page} has no heading #{anchor}'
    body = section(text, '## ' + heads[anchor])
    numbers = visible_numbers(hero)
    assert {'3,290', '1,127', 'Aug 21', '4.12.0', '212'} <= set(numbers), numbers
    missing = [n for n in numbers if n not in body and not (re.fullmatch(r'[\d,.]+', n) and
                                                             doc_claims._present(n, body))]
    assert not missing, f'{page}#{anchor} lacks the hero numbers {missing}'


def test_links_resolve():
    problems = [x for rel in PAGES for x in link_problems(rel, read(rel))]
    assert not problems, problems


def test_questions_link_recordings():
    text = read('docs/questions.md')
    recs = set(re.findall(r'assets/recordings/(REC-\d)-', text))
    # P25.32: REC-1 is linked through its section of the use-case page, which shows its recording
    if 'use-cases/why-revenue-dropped.md#the-short-session-rec-1' in text:
        recs.add('REC-1')
    assert 'assets/recordings/REC-1-' not in text, 'docs/questions.md: link REC-1 to its use-case section'
    assert {f'REC-{n}' for n in range(7)} <= recs, f'docs/questions.md links recordings {sorted(recs)}'
    assert not pin_problems('docs/questions.md', text, rec_json('REC-1')['demo']['end'])


def test_no_forbidden_name():
    problems = forbidden_names.check(REPO, list(PAGES))
    assert not problems, problems


def test_site_faq_links_here():
    assert 'docs/faq.md' in read('site/src/content/docs/faq.md'), 'the site FAQ must link docs/faq.md'


# --- red first: synthetic pages that break each rule ------------------------------------------------------

SYN_CLAIMS = {'claims': [
    {'page': 'p.md', 'values': ['50'], 'source': f'constant:{BUDGET}:REVISION_KEEP_NEWEST'},
]}


def test_checkers_catch_breaks():
    good = '# P\n\n> Last updated: 2026-12-23 — P25.05\n\nKept: the newest 50 revisions.\n'
    assert doc_claims.check(REPO, ['p.md'], SYN_CLAIMS, {'p.md': good}) == []
    # a number without a claim
    bad = doc_claims.check(REPO, ['p.md'], SYN_CLAIMS, {'p.md': good + 'And 7 more.\n'})
    assert any('the number 7 has no claims entry' in x for x in bad), bad
    # a claimed value that its source does not back
    wrong = {'claims': [dict(SYN_CLAIMS['claims'][0], values=['51'])]}
    bad = doc_claims.check(REPO, ['p.md'], wrong, {'p.md': good.replace('50', '51')})
    assert any('51 is not REVISION_KEEP_NEWEST = 50' in x for x in bad), bad
    # a stale claim, and a recording that does not say the value
    stale = {'claims': SYN_CLAIMS['claims'] + [{'page': 'p.md', 'values': ['9,999'], 'source': 'recording:REC-2'}]}
    bad = doc_claims.check(REPO, ['p.md'], stale, {'p.md': good})
    assert any('stale claim' in x for x in bad) and any('not in the transcript of REC-2' in x for x in bad), bad
    # names, code, link targets and the stamp are not numbers; an ISO date and a version are
    assert doc_claims.numbers('> Last updated: 2026-12-23 — P25.05\n\nREC-2, GA4, AGPL-3.0, `8790`, '
                              '[x](a/b-3.md) <img width="838">') == []
    assert doc_claims.numbers('1. First\n> 2. Second\n- 3 apps') == ['3']
    assert doc_claims.numbers('On 2026-08-17 release 4.12.0 cost €811 (92%).') == \
        ['2026-08-17', '4.12.0', '811', '92']
    # stamp, link, trust, data location, FAQ
    assert stamp_problems('p.md', '# P\n\nNo stamp.\n')
    assert link_problems('docs/p.md', '[gone](no-such-file.md) <img src="no-such.svg">') == [
        'docs/p.md: broken link -> no-such-file.md', 'docs/p.md: broken link -> no-such.svg']
    assert trust_problems('An agent with shell access is fine. [b](security/threat-model.md#trust-boundary)')
    assert trust_problems('An agent with Docker access is an administrator.')
    assert len(data_location_problems('## Where does my data go?\n\nmia-data, mia-keys.\n')) == 4
    assert faq_problems('Who is right? days MIA recorded (../LICENSE) Why do they differ?')
    assert faq_problems('Why do they differ? days MIA recorded (../LICENSE) section 13 only if people outside '
                        'your organization use it')
    # memory constants
    env = doc_claims.constants(os.path.join(REPO, BUDGET))
    claims = {'claims': [{'page': 'docs/memory.md', 'values': ['8,400'],
                          'source': f'constant:{BUDGET}:MAX_BRIEF_BYTES'}]}
    bad = memory_problems(claims, env)
    assert any('8,400 is not MAX_BRIEF_BYTES' in x for x in bad) and any('REVISION_KEEP_DAYS' in x for x in bad), bad


def test_five_checker_catches_breaks():
    table = ('| | Runs on your server | Reads your repo |\n|---|---|---|\n| **MIA** | ✓ | ✓ |\n'
             '| Tool A | — | — |\n')
    good = 'It combines these five:\n\n- Runs on your server\n- Reads your repo\n\n' + table
    assert five_problems(good) == ['docs/alternatives.md: "these five" names 2 things']
    sixth = good.replace('- Reads your repo\n', '- Reads your repo\n- Office of Example Signals\n')
    assert any('the table columns are' in x for x in five_problems(sixth)), five_problems(sixth)
    many = good + ''.join(f'| Tool {c} | — | — |\n' for c in 'BCDE')
    assert any('5 competitor rows' in x for x in five_problems(many)), five_problems(many)
    sourced = good.replace('| Tool A |', '| [Tool A](x.md) |') + ''.join(f'| [Tool {c}](x.md) | — | — |\n'
                                                                        for c in 'BCDE')
    assert not any('competitor rows' in x for x in five_problems(sourced)), five_problems(sourced)


def test_use_case_checker_catches_breaks():
    steps = [{'kind': 'prompt', 't': 0, 'text': 'Why?'}, {'kind': 'tool', 'name': 'sql_query', 'args': 'sql: \"1\"'},
             {'kind': 'text', 'text': 'Because.'}]
    good = ('REC-2 assets/recordings/REC-2-dark.svg\n## The longer investigation (REC-2)\n\n```text\nyou    Why?\n'
            'call   sql_query  sql: \"1\"\n```\n\n> Because.\n')
    assert use_case_problems(good, 'Because.', steps) == []
    edited = good.replace('you    Why?', 'you    Why not?')
    assert any('not a recorded REC-2 step' in x for x in use_case_problems(edited, 'Because.', steps))
    assert any('not quoted in full' in x for x in use_case_problems(good, 'Because, and more.', steps))
    # P25.32: REC-1's section with its answer, the pinned end with its command, two bullets on why they differ
    full = ('Demo data pinned to end on 2026-09-30, so September is the newest month (`mia demo --end 2026-09-30`).\n'
            '## The short session (REC-1)\n\n<img src="../assets/recordings/REC-1-light-static.svg">\n\n'
            '> Short.\n>\n> **Two** lines.\n\n' + good + '\n## Why the two sessions differ\n\n- Revenue.\n- Play.\n')
    rec1 = 'Short.\n**Two** lines.'
    assert use_case_problems(full, 'Because.', steps, rec1_answer=rec1, end='2026-09-30') == []
    found = use_case_problems(full.replace('**Two** lines', 'Two lines'), 'Because.', steps, rec1_answer=rec1)
    assert any("REC-1's final answer is not quoted" in x for x in found), found
    found = use_case_problems(full.replace('## The short session (REC-1)', '## Short'), 'Because.', steps,
                              rec1_answer=rec1)
    assert any('no section "## The short session (REC-1)"' in x for x in found), found
    found = use_case_problems(full, 'Because.', steps, end='2026-08-31')
    assert any('pinned to end on 2026-08-31' in x for x in found), found
    assert any('mia demo --end 2026-08-31' in x for x in found), found
    found = use_case_problems(full.replace('- Play.\n', ''), 'Because.', steps, end='2026-09-30')
    assert any('two bullets' in x for x in found), found
    # the hero's visible numbers: digit runs and month-day dates
    hero = {'evidence': [{'label': 'Play revenue, EUR', 'value': '1,127 to 466'},
                         {'label': 'Google Play release', 'value': '4.12.0, Aug 21'}],
            'finding': 'The cause is PR #212', 'close': 'the data stops at the Oct 1 pull'}
    assert visible_numbers(hero) == ['1,127', '466', 'Aug 21', '4.12.0', '212', 'Oct 1']


def test_quickstart_checker_catches_breaks():
    p = quickstart_problems('docker exec mia mia agent-header\nSet up MIA with the demo data.\n', '0.0.0', False)
    assert any('J-33' in x for x in p) and any('J-24' in x for x in p) and any('throwaway' in x for x in p), p


def test_forbidden_fixture_is_caught():
    """The scan this test runs on the pages catches a name, with only P23.04's fictitious list entries."""
    import hashlib
    import tempfile

    def digest(kind, text):
        return hashlib.sha256(f'mia-forbidden-v1:{kind}:{text}'.encode()).hexdigest()

    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
        lst = os.path.join(d, 'list.sha256')
        with open(lst, 'w', encoding='utf-8') as f:
            f.write(f'name {digest("name", forbidden_names.normalise("Office of Example Signals"))}\n'
                    f'acronym {digest("acronym", "XQZ")}\n')
        with open(os.path.join(d, 'p.md'), 'w', encoding='utf-8') as f:
            f.write('Clean line.\nRun by the Office of Example Signals.\nSee XQZ.\n')
        hits = forbidden_names.scan(d, ['p.md'], forbidden_names.load(lst))
    assert [(h.path, h.line) for h in hits] == [('p.md', 2), ('p.md', 3)], hits


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except AssertionError as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e}')
    sys.exit(1 if failed else 0)
