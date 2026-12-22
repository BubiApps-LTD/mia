#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P23.04 (ADR-0057): the hashed forbidden-name scan and the brand vocabulary lint.

The scan (forbidden_names.py) holds the closed list of national intelligence and security service names as
SHA-256 hashes only, so neither the list nor this test writes a real name: every case below uses a test-local
list built from fictitious names. The real list is checked for form only, and the whole repository, the
frozen blueprint included, must have zero hits. Run: python3 this file"""
import hashlib
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import blueprint_check  # noqa: E402
import forbidden_names as fn  # noqa: E402

FROZEN = ('docs/blueprint/mia-blueprint-v1.md', 'docs/blueprint/drafts/mia-blueprint-v1.1.tr.md')
# Fictitious entries only (never a real service).
FAKE_NAME = 'Office of Example Signals'
FAKE_ACRONYM = 'XQZ'
FAKE_CJK = '\u4f8b\u793a\u4fe1\u53f7\u5c40'


def digest(kind, text):
    return hashlib.sha256(f'mia-forbidden-v1:{kind}:{text}'.encode()).hexdigest()


def fake_list(root):
    lines = ['# test-local list, fictitious entries',
             f'name {digest("name", fn.normalise(FAKE_NAME))}',
             f'acronym {digest("acronym", FAKE_ACRONYM)}',
             f'cjk {digest("cjk", FAKE_CJK)}']
    p = os.path.join(root, 'list.sha256')
    with open(p, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return fn.load(p)


def write(root, rel, data):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    mode = 'wb' if isinstance(data, bytes) else 'w'
    with open(p, mode, **({} if isinstance(data, bytes) else {'encoding': 'utf-8'})) as f:
        f.write(data)


def hits_for(text, rel='notes/a.md'):
    with tempfile.TemporaryDirectory() as d:
        entries = fake_list(d)
        write(d, rel, text)
        return fn.scan(d, [rel], entries)


def test_name_found_in_every_written_form():
    for text in (f'See the {FAKE_NAME} report.',
                 'see the office of example signals report',
                 'the Office of Example\nSignals report',
                 'Office-of-Example-Signals',
                 'Off\u00edce of Ex\u00e4mple Signals',
                 'Office of Example S\u0130GNALS',
                 '\u0130NTRO: the Office of Example Signals'):
        assert hits_for(text), f'not found in {text!r}'
    # the dotted capital I in place of I
    assert hits_for('OFF\u0130CE OF EXAMPLE SIGNALS')
    assert hits_for('the Office of Example\nSignals')[0].line == 1, 'a window across a line break reports its start'
    assert not hits_for('Office of Sample Signals'), 'one word differs'
    assert not hits_for('Office of Example'), 'a part is not the name'


def test_acronym_is_case_sensitive_and_whole_token():
    for text in ('the XQZ file', 'by X.Q.Z. staff', 'see (XQZ).', 'XQZ_notes'):
        assert hits_for(text), f'not found in {text!r}'
    for text in ('XQZA', 'xqz', 'abcXQZdef', 'Xqz', 'XQZ9'):
        assert not hits_for(text), f'false hit in {text!r}'
    # a file name is scanned too, case-sensitively
    with tempfile.TemporaryDirectory() as d:
        entries = fake_list(d)
        write(d, 'docs/XQZ-notes.md', 'plain text\n')
        write(d, 'docs/xqz-notes.md', 'plain text\n')
        hits = fn.scan(d, ['docs/XQZ-notes.md', 'docs/xqz-notes.md'], entries)
        assert [(h.path, h.line) for h in hits] == [('docs/XQZ-notes.md', 0)], hits


def test_cjk_found_inside_a_sentence_without_spaces():
    assert hits_for(f'\u3053\u308c\u306f{FAKE_CJK}\u306e\u5831\u544a\u3067\u3059\u3002')
    assert not hits_for('\u3053\u308c\u306f\u4f8b\u793a\u4fe1\u53f7\u306e\u5831\u544a\u3067\u3059\u3002')


def test_binary_and_empty_files_are_skipped_and_reports_hold_no_text():
    with tempfile.TemporaryDirectory() as d:
        entries = fake_list(d)
        write(d, 'a.bin', b'\x00\x01' + FAKE_NAME.encode() + b'\x00')
        write(d, 'b.txt', '')
        write(d, 'c.md', f'line one\nthe {FAKE_NAME}\n')
        hits = fn.scan(d, ['a.bin', 'b.txt', 'c.md', 'missing.md'], entries)
        assert [(h.path, h.line, h.entry) for h in hits] == [('c.md', 2, 1)], hits
        report = fn.report(hits)
        assert 'c.md:2' in report and 'entry 1' in report
        assert 'example' not in report.lower() and 'signals' not in report.lower(), report


def test_real_list_is_well_formed():
    path = os.path.join(REPO, fn.LIST)
    text = open(path, encoding='utf-8').read()
    seen = set()
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith('#'):
            continue
        m = re.fullmatch(r'(name|acronym|cjk) ([0-9a-f]{64})', line)
        assert m, f'{fn.LIST}:{n} is not "<kind> <64 hex>"'
        assert m.group(2) not in seen, f'{fn.LIST}:{n} duplicate'
        seen.add(m.group(2))
    assert len(seen) >= 60, f'{len(seen)} entries, at least 60 needed'
    entries = fn.load(path)
    assert len(entries) == len(seen)
    # the comments hold no plain name: hash every capitalised word sequence in them
    comments = '\n'.join(line for line in text.splitlines() if line.startswith('#'))
    with tempfile.TemporaryDirectory() as d:
        write(d, 'comments.txt', comments)
        assert fn.scan(d, ['comments.txt'], entries) == [], 'a list comment holds a listed name'
    for seq in re.findall(r'[A-Z][\w.]*(?:\s+[A-Za-z][\w.]*){0,5}', comments):
        assert digest('name', fn.normalise(seq)) not in seen and digest('acronym', seq) not in seen, seq


def test_repository_has_no_hit():
    hits = fn.scan(REPO, fn.repo_files(REPO), fn.load(os.path.join(REPO, fn.LIST)))
    assert hits == [], fn.report(hits)


def test_frozen_files_changed_in_two_lines_and_pins_hold():
    assert blueprint_check.check(REPO) == [], blueprint_check.check(REPO)
    for rel in FROZEN:
        log = subprocess.run(['git', '-C', REPO, 'log', '--format=%H', '--grep=(P23.04)', '--', rel],
                             capture_output=True, text=True).stdout.split()
        base = f'{log[-1]}^' if log else 'HEAD'
        out = subprocess.run(['git', '-C', REPO, 'diff', '--numstat', base, '--', rel],
                             capture_output=True, text=True).stdout.split()
        assert out[:2] == ['2', '2'], f'{rel}: numstat against {base} is {out[:2]}, two changed lines expected'


def test_vocabulary_lint():
    with tempfile.TemporaryDirectory() as d:
        for text in ('MIA keeps classified data.', 'AI-powered magic for apps.', 'A SEAMLESS setup.'):
            write(d, 'README.md', text + '\n')
            assert fn.vocabulary(d, ['README.md']), f'not refused: {text!r}'
        write(d, 'README.md', 'MIA clearly classifies sources. Magical thinking is not a product.\n')
        assert fn.vocabulary(d, ['README.md']) == []
        # brand.md lists the words and is exempt; other docs are not brand surfaces
        write(d, 'docs/product/brand.md', 'Banned: classified, spy, seamless.\n')
        write(d, 'docs/other.md', 'a spy novel\n')
        assert fn.vocabulary(d, ['docs/product/brand.md', 'docs/other.md']) == []
        # panel copy gets the cosplay words, not the hype words
        write(d, 'panel/src/a.tsx', 'const t = "seamless"\n')
        assert fn.vocabulary(d, ['panel/src/a.tsx']) == []
        write(d, 'panel/src/a.tsx', 'const t = "Top secret"\n')
        assert fn.vocabulary(d, ['panel/src/a.tsx'])
        # code comments and tests are not copy; generated reference pages hold vendor field names
        write(d, 'panel/src/a.tsx', '/** The classified reason */\nconst u = "https://x.example/a" // spy\n')
        write(d, 'panel/src/a.test.tsx', 'it("Meta (Agency)")\n')
        write(d, 'site/src/content/docs/reference/core.md', '| agency | The agency that ran the campaign |\n')
        assert fn.vocabulary(d, ['panel/src/a.tsx', 'panel/src/a.test.tsx',
                                 'site/src/content/docs/reference/core.md']) == []
        write(d, 'site/src/content/docs/index.mdx', 'An agency-grade tool.\n')
        assert fn.vocabulary(d, ['site/src/content/docs/index.mdx'])
        # brand asset text: only titles and alt texts count
        write(d, 'docs/assets/x.svg', '<svg><title>Covert mark</title><path id="spy"/></svg>\n')
        assert len(fn.vocabulary(d, ['docs/assets/x.svg'])) == 1


def test_lang_check_runs_both_scans():
    with tempfile.TemporaryDirectory() as d:
        write(d, 'README.md', 'A seamless tool.\n')
        r = subprocess.run([sys.executable, os.path.join(HERE, 'lang_check.py'), '--root', d, 'README.md'],
                           capture_output=True, text=True)
        assert r.returncode == 1 and 'vocabulary' in r.stdout, r.stdout


def test_brand_page_exists_and_is_linked():
    page = os.path.join(REPO, 'docs/product/brand.md')
    assert os.path.isfile(page)
    text = open(page, encoding='utf-8').read()
    assert '0057-brand-system-nameplate-and-source-marks.md' in text
    for heading in ('Name', 'Nameplate', 'Colour', 'Type', 'Forbidden', 'Voice', 'Source marks', 'Trademark'):
        assert re.search(rf'^## .*{heading}', text, re.M | re.I), f'brand page lacks a {heading} section'
    import brand_build
    block = re.search(r'<!-- tokens:start -->\n(.*?)<!-- tokens:end -->', text, re.S)
    assert block and block.group(1).strip() == brand_build.colour_table(brand_build.load()[1]).strip(), \
        'the colour tables differ from tokens.json (python3 infra/scripts/brand_build.py tokens-table)'
    assert 'product/brand.md' in open(os.path.join(REPO, 'docs/README.md'), encoding='utf-8').read()
    assert 'brand.md' in open(os.path.join(REPO, 'docs/product/launch.md'), encoding='utf-8').read()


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
