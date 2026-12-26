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


def test_dotted_acronym_found_before_a_file_extension():
    # P23.05: the extension's first letter must not be taken into the dotted match
    for text in ('see X.Q.Z.md', 'X.Q.Z.pdf here', '(X.Q.Z.txt)', 'end X.Q.Z.'):
        assert hits_for(text), f'not found in {text!r}'
    for text in ('X.Q.Zmd', 'aX.Q.Z.md', 'X.Q.Z.A'):
        assert not hits_for(text), f'false hit in {text!r}'
    with tempfile.TemporaryDirectory() as d:
        entries = fake_list(d)
        write(d, 'docs/X.Q.Z.md', 'plain text\n')
        hits = fn.scan(d, ['docs/X.Q.Z.md'], entries)
        assert [(h.path, h.line) for h in hits] == [('docs/X.Q.Z.md', 0)], hits


def path_hits(rel):
    with tempfile.TemporaryDirectory() as d:
        entries = fake_list(d)
        write(d, rel, 'plain text\n')
        return [(h.path, h.line) for h in fn.scan(d, [rel], entries)]


def test_file_name_stem_decides_whatever_the_extension():
    # P23.08: a dotted acronym in a file name is matched on the stem as well as on the whole name, so no
    # extension changes the result; `.c` and `.h` used to join the match (`X.Q.Z.c` read as `XQZc`)
    # P23.09: an uppercase one-letter suffix is an extension like its lowercase form (`.C`, `.H`, `.R`, `.S`),
    # so `X.Q.Z.C` hits as `X.Q.Z.c` does; the accepted over-match is that `X.Q.Z.A` hits through its stem
    suffixes = ('.md', '.c', '.h', '.C', '.H', '.R', '.S', '.tar.gz', '.TAR.GZ', '')
    for stem in ('X.Q.Z', 'XQZ', 'XQZ-notes', 'notes-X.Q.Z', 'X.Q.Z.a', 'X.Q.Z.A'):
        for ext in suffixes:
            for rel in (f'docs/{stem}{ext}', f'docs/.{stem}{ext}', f'{stem}{ext}/inner.txt'):
                assert path_hits(rel) == [(rel, 0)], f'not found in path {rel!r}'
    for stem in ('XQZA', 'xqz', 'x.q.z', 'aX.Q.Z', 'X.Q.Zmd', 'X.Q.ZA', 'notes'):
        for ext in suffixes:
            for rel in (f'docs/{stem}{ext}', f'docs/.{stem}{ext}'):
                assert path_hits(rel) == [], f'false hit in path {rel!r}'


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


def test_repo_files_lists_non_ascii_paths_as_real_paths():
    """git quotes a non-ASCII path in ls-files by default ("docs/\\303\\274berblick.md"); the scan must still
    open the file and see a listed name inside it, and lang:check must list the same real paths."""
    import lang_check
    with tempfile.TemporaryDirectory() as d:
        entries = fake_list(d)
        subprocess.run(['git', 'init', '-q', d], check=True, capture_output=True)
        write(d, 'docs/\u00fcberblick.md', f'the {FAKE_NAME}\n')
        write(d, 'docs/plain.md', 'plain\n')
        write(d, 'docs/new \u4f8b.md', 'untracked, not ignored\n')
        subprocess.run(['git', '-C', d, 'add', 'docs/\u00fcberblick.md', 'docs/plain.md'], check=True,
                       capture_output=True)
        want = {'docs/\u00fcberblick.md', 'docs/plain.md', 'docs/new \u4f8b.md', 'list.sha256'}
        assert set(fn.repo_files(d)) == want, fn.repo_files(d)
        assert set(lang_check.repo_files(d)) == want, lang_check.repo_files(d)
        hits = fn.scan(d, fn.repo_files(d), entries)
        assert [(h.path, h.line) for h in hits] == [('docs/\u00fcberblick.md', 1)], hits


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


def git(root, *args):
    return subprocess.run(['git', '-C', root, *args], capture_output=True, text=True)


def frozen_change_problems(root, frozen):
    """The pins (blueprint_check) fix every byte of the frozen files in any checkout. On a full history the
    redaction commit's diff must also be two rewritten lines per file. A shallow checkout (CI and release use
    a depth of one) may lack that commit or its parent; there the pins alone hold, and the diff stays proven
    by every full clone, the merge gate included."""
    problems = list(blueprint_check.check(root))
    shallow = git(root, 'rev-parse', '--is-shallow-repository').stdout.strip() == 'true'
    for rel in frozen:
        log = git(root, 'log', '--format=%H', '--grep=(P23.04)', '--', rel).stdout.split()
        if not log:
            if not shallow:
                problems.append(f'{rel}: no (P23.04) commit in the full history')
            continue
        base = f'{log[-1]}^'
        if git(root, 'rev-parse', '--verify', '--quiet', base).returncode != 0:
            if not shallow:
                problems.append(f'{rel}: {base} is not in the full history')
            continue
        out = git(root, 'diff', '--numstat', base, '--', rel).stdout.split()
        if out[:2] != ['2', '2']:
            problems.append(f'{rel}: numstat against {base} is {out[:2]}, two changed lines expected')
    return problems


def test_frozen_files_changed_in_two_lines_and_pins_hold():
    assert frozen_change_problems(REPO, FROZEN) == [], frozen_change_problems(REPO, FROZEN)


def test_frozen_check_holds_in_a_shallow_checkout():
    """CI and release check out one commit (actions/checkout's default depth). The redaction commit is then
    either cut from the history (a later HEAD) or the checked-out commit itself without its parent; neither
    may turn the check red, while a full clone still proves the two-line diff."""
    files = ('frozen/a.md', 'frozen/b.md')
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, 'src')

        def commit(message, edits):
            for rel, text in edits.items():
                write(src, rel, text)
            pins = ''.join(f'| `{rel}` | `{hashlib.sha256(open(os.path.join(src, rel), "rb").read()).hexdigest()}` |\n'
                           for rel in files)
            write(src, blueprint_check.README, '| File | SHA-256 |\n|---|---|\n' + pins)
            subprocess.run(['git', '-C', src, 'add', '-A'], check=True, capture_output=True)
            subprocess.run(['git', '-C', src, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', message],
                           check=True, capture_output=True)

        subprocess.run(['git', 'init', '-q', src], check=True, capture_output=True)
        commit('frozen', {rel: 'one\ntwo\nthree\n' for rel in files})
        commit('redact (P23.04)', {rel: 'one\nTWO\nTHREE\n' for rel in files})

        def clone(name, depth):
            dst = os.path.join(d, name)
            args = ['git', 'clone', '-q'] + (['--depth', str(depth)] if depth else []) + [f'file://{src}', dst]
            subprocess.run(args, check=True, capture_output=True)
            return dst

        problems = frozen_change_problems(clone('full', 0), files)
        assert problems == [], ('full', problems)
        problems = frozen_change_problems(clone('at-redaction', 1), files)
        assert problems == [], ('at-redaction', problems)
        commit('later', {'other.md': 'x\n'})
        problems = frozen_change_problems(clone('after-redaction', 1), files)
        assert problems == [], ('after-redaction', problems)
        # a full clone still refuses a wider change, and every clone refuses a broken pin
        commit('wider (P23.04)', {files[0]: 'ONE\nTWO\nTHREE\n'})
        assert frozen_change_problems(clone('wider', 0), files), 'a three-line change passed'
        shallow = clone('broken-pin', 1)
        write(shallow, files[1], 'edited\n')
        assert frozen_change_problems(shallow, files), 'a broken pin passed in a shallow checkout'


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
