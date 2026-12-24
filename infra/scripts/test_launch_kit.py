#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P25.09: the launch kit docs/product/launch-kit.md (nothing is sent or published).

The repository description (the first fenced `text` block under "## Repository description") is at most
DESCRIPTION_LIMIT characters; the topics (the fenced `text` block under "## Topics", one per line) are exactly
TOPIC_COUNT, unique, each matching TOPIC_RE; every row of the directory and registry table is marked owner-only;
every number in the page's prose has a sourced entry in docs/assets/readme-claims.json (infra/scripts/doc_claims.py);
the page has no hit of infra/scripts/forbidden_names.py; docs/README.md links the page and TODO's manual row M16
names it, so each submission stays an owner action. The checkers also run, red first, on synthetic pages; the
only names they use are P23.04's fictitious list entries. Run: python3 this file"""
import hashlib
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import doc_claims  # noqa: E402
import forbidden_names  # noqa: E402

PAGE = 'docs/product/launch-kit.md'
DESCRIPTION_LIMIT = 350
TOPIC_COUNT = 20
TOPIC_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,49}$')
OWNER_ONLY = '**Owner only**'
FAKE_NAME = 'Office of Example Signals'
FAKE_ACRONYM = 'XQZ'


def read(rel):
    with open(os.path.join(REPO, rel), encoding='utf-8') as f:
        return f.read()


def section(text, heading):
    """The body of a `## heading` section, up to the next `## ` heading ('' when absent)."""
    m = re.search(r'^## ' + re.escape(heading) + r'\s*$(.*?)(?=^## |\Z)', text, re.M | re.S)
    return m.group(1) if m else ''


def text_block(body):
    """The first fenced `text` block of a section, or None."""
    m = re.search(r'^```text\n(.*?)\n```', body, re.M | re.S)
    return m.group(1) if m else None


def description_problems(text):
    d = text_block(section(text, 'Repository description'))
    if d is None:
        return ['no description block under "## Repository description"']
    if '\n' in d.strip():
        return ['the description is more than one line']
    if len(d.strip()) > DESCRIPTION_LIMIT:
        return [f'the description has {len(d.strip())} characters > {DESCRIPTION_LIMIT}']
    return []


def topic_problems(text):
    block = text_block(section(text, 'Topics'))
    if block is None:
        return ['no topics block under "## Topics"']
    topics = [t for t in block.split('\n') if t.strip()]
    problems = []
    if len(topics) != TOPIC_COUNT:
        problems.append(f'{len(topics)} topics, not {TOPIC_COUNT}')
    problems += [f'topic {t!r} does not match {TOPIC_RE.pattern}' for t in topics if not TOPIC_RE.match(t)]
    seen = set()
    for t in topics:
        if t in seen:
            problems.append(f'topic {t!r} appears twice')
        seen.add(t)
    return problems


def directory_problems(text):
    body = section(text, 'Directory and registry checklist')
    rows = [line for line in body.split('\n') if line.startswith('|')][2:]  # header and separator dropped
    if not rows:
        return ['no directory table under "## Directory and registry checklist"']
    return [f'directory row not marked owner-only: {r[:60]}' for r in rows
            if OWNER_ONLY not in r.split('|')[-2]]


def problems(text):
    return description_problems(text) + topic_problems(text) + directory_problems(text)


# --- the real page --------------------------------------------------------------------------------------------

def test_page_passes():
    assert problems(read(PAGE)) == [], problems(read(PAGE))


def test_every_number_is_claimed_and_sourced():
    assert doc_claims.check(REPO, [PAGE]) == [], doc_claims.check(REPO, [PAGE])


def test_no_forbidden_name():
    hits = forbidden_names.scan(REPO, [PAGE], forbidden_names.load(os.path.join(REPO, forbidden_names.LIST)))
    assert hits == [], forbidden_names.report(hits)


def test_linked_and_owner_action():
    assert '(product/launch-kit.md)' in read('docs/README.md')
    m16 = [line for line in read('TODO.md').split('\n') if line.startswith('| M16 |')]
    assert len(m16) == 1 and 'docs/product/launch-kit.md' in m16[0] and m16[0].rstrip().endswith('| OPEN |'), m16


# --- the checkers, red first on synthetic pages ---------------------------------------------------------------

def _page(description='A short description.', topics=None, rows=None):
    topics = [f'topic-{i}' for i in range(TOPIC_COUNT)] if topics is None else topics
    rows = ['| Publish | Registry | — | **Owner only** |'] if rows is None else rows
    return ('# Kit\n\n## Repository description\n\n```text\n' + description + '\n```\n\n## Topics\n\n```text\n'
            + '\n'.join(topics) + '\n```\n\n## Directory and registry checklist\n\n'
            '| Step | Directory | Before it | Who |\n|---|---|---|---|\n' + '\n'.join(rows) + '\n\n## Next\n')


def test_description_limit():
    assert problems(_page('x' * DESCRIPTION_LIMIT)) == []
    assert any('351 characters' in p for p in problems(_page('x' * (DESCRIPTION_LIMIT + 1))))
    assert any('no description' in p for p in problems(_page().replace('```text\nA short', '```\nA short')))


def test_topics_rules():
    base = [f'topic-{i}' for i in range(TOPIC_COUNT)]
    assert any('appears twice' in p for p in problems(_page(topics=base[:-1] + [base[0]])))
    assert any('does not match' in p for p in problems(_page(topics=base[:-1] + ['Topic-upper'])))
    assert any('does not match' in p for p in problems(_page(topics=base[:-1] + ['-leading'])))
    assert any(f'{TOPIC_COUNT - 1} topics' in p for p in problems(_page(topics=base[:-1])))
    assert any('does not match' in p for p in problems(_page(topics=base[:-1] + ['x' * 51])))


def test_directory_rows_owner_only():
    bad = _page(rows=['| Publish | Registry | — | **Owner only** |', '| Draft a line | A list | — | Agent |'])
    assert [p for p in problems(bad) if 'owner-only' in p] == ['directory row not marked owner-only: | Draft a line | A list | — | Agent |']
    assert any('no directory table' in p for p in problems(_page(rows=[])))


def test_unclaimed_number_fails():
    page = read(PAGE).replace('### Show HN\n', '### Show HN\n\n- The studio runs 42 apps.\n')
    found = doc_claims.check(REPO, [PAGE], texts={PAGE: page})
    assert found == [f'{PAGE}: the number 42 has no claims entry in {doc_claims.CLAIMS}'], found


def test_forbidden_fixture_is_caught():
    def digest(kind, text):
        return hashlib.sha256(f'mia-forbidden-v1:{kind}:{text}'.encode()).hexdigest()

    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
        lst = os.path.join(d, 'list.sha256')
        with open(lst, 'w', encoding='utf-8') as f:
            f.write(f'name {digest("name", forbidden_names.normalise(FAKE_NAME))}\n'
                    f'acronym {digest("acronym", FAKE_ACRONYM)}\n')
        with open(os.path.join(d, 'kit.md'), 'w', encoding='utf-8') as f:
            f.write(f'# Kit\nPosted near the {FAKE_NAME}.\nNot {FAKE_ACRONYM} either.\n')
        hits = forbidden_names.scan(d, ['kit.md'], forbidden_names.load(lst))
    assert [(h.path, h.line) for h in hits] == [('kit.md', 2), ('kit.md', 3)], hits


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
