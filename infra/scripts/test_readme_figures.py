#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P25.04 (ADR-0061, ADR-0057): the README section figures, infra/scripts/readme_figures.py.

The ten figure files (questions, memory, setup, sources, how-it-works; light and dark) are built from the
recordings, the connector registry, the README's source groups and the ADR-0057 flag; each case checks one rule
on the built files and proves it fails on a planted copy. Run: python3 this file"""
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import media  # noqa: E402
import readme_figures as rf  # noqa: E402
import readme_hero as rh  # noqa: E402

BUILT = rf.build(REPO)
TOKENS = json.load(open(os.path.join(REPO, rh.TOKENS), encoding='utf-8'))
SOURCES = BUILT[rf.files('sources')['dark']]
QUESTIONS = BUILT[rf.files('questions')['light']]


def _raises(fn):
    try:
        fn()
    except SystemExit as e:
        return str(e)
    return None


def test_the_committed_figures_equal_a_fresh_build_and_pass_every_rule():
    for rel, text in BUILT.items():
        with open(os.path.join(REPO, rel), encoding='utf-8') as f:
            assert f.read() == text, f'{rel} differs from a fresh build (run {rf.GENERATOR})'
    assert rf.problems(REPO) == [], rf.problems(REPO)
    assert len(BUILT) == 2 * len(rf.NAMES)


def test_the_source_map_lists_exactly_the_registry_minus_ecb():
    ids = rf.registry_ids(REPO)
    assert 'ecb_fx' in ids and len(ids) == len(set(ids))
    tiles = sorted(re.findall(r'data-source="([\w-]+)"', SOURCES))
    assert tiles == sorted(i for i in ids if i != 'ecb_fx')
    assert rf.source_problems(SOURCES, REPO) == []
    assert 'ECB' in ' '.join(media.visible_text(SOURCES)), 'ECB appears as text'
    # one source left out of the map, and ECB drawn as a tile, both fail
    first = re.search(r'<g data-source="[\w-]+">.*?</g>', SOURCES, re.S).group()
    assert rf.source_problems(SOURCES.replace(first, '', 1), REPO)
    planted = SOURCES.replace('</svg>\n', '<g data-source="ecb_fx"><text>ECB</text></g></svg>\n')
    assert any('ECB is drawn' in p for p in rf.source_problems(planted, REPO))
    # a README group list that lost a connector is refused at build time
    with tempfile.TemporaryDirectory() as d:
        grid = json.load(open(os.path.join(REPO, rh.GRID), encoding='utf-8'))
        last = rh.readme_categories(grid)[-1]
        last['sources'] = last['sources'][:-1]
        os.makedirs(os.path.join(d, os.path.dirname(rh.GRID)))
        with open(os.path.join(d, rh.GRID), 'w', encoding='utf-8') as f:
            json.dump(grid, f)
        assert 'not the registry' in (_raises(lambda: rf.tile_sources(d)) or '')


def test_a_source_that_cannot_be_connected_yet_is_tagged_soon():
    """P25.23: the grid's `soon` sources (the ones marked schedulable = False) carry a visible "soon" tag."""
    assert rf.soon_ids(REPO) == {'meta_ads', 'tiktok_ads', 'adapty', 'bigquery_bridge'}
    tagged = sorted(re.findall(r'data-source="([\w-]+)" data-soon="true"', SOURCES))
    assert tagged == sorted(rf.soon_ids(REPO))
    assert len(re.findall(r'class="lb">soon</text>', SOURCES)) == 4
    assert 'not connectable in this version' in ' '.join(media.visible_text(SOURCES))
    untagged = SOURCES.replace(' data-soon="true"', '', 1)
    assert any('tagged soon' in p for p in rf.source_problems(untagged, REPO))
    hidden = SOURCES.replace('class="lb">soon</text>', 'class="lb"></text>', 1)
    assert any('visible "soon" tags' in p for p in rf.source_problems(hidden, REPO))


def test_a_line_longer_than_the_phone_allowance_fails():
    for rel, svg in BUILT.items():
        assert rf.line_problems(svg) == [], (rel, rf.line_problems(svg))
    long_line = 'Cedar Ritual kept about $1,133 after ad spend and refunds this week'
    planted = QUESTIONS.replace('</svg>\n', f'<text x="38" y="40" class="tx">{long_line}</text></svg>\n')
    assert any('324 px allowance' in p for p in rf.line_problems(planted))
    # the allowance is the 324 px column: a line that just fits passes, one more word fails
    words, line = long_line.split(), ''
    for w in words:
        if not rf.fits(f'{line} {w}'.strip(), 'tx', 38):
            break
        line = f'{line} {w}'.strip()
    ok = QUESTIONS.replace('</svg>\n', f'<text x="38" y="40" class="tx">{line}</text></svg>\n')
    assert rf.line_problems(ok) == []
    # type that would render under 14 px on the 324 px column fails (a 500 px wide file at 18 px is 11.7 px)
    wide = QUESTIONS.replace(f'viewBox="0 0 {rf.W} ', 'viewBox="0 0 500 ', 1)
    assert any('minimum 14' in p for p in rf.line_problems(wide))


def test_a_figure_that_quotes_a_number_absent_from_its_transcript_fails():
    text = ' '.join(rf.said(rf.transcript(REPO, t)) for t in rf.TRANSCRIPTS['questions'])
    assert rf.number_problems(QUESTIONS, text) == []
    assert '$1,132.92' in QUESTIONS
    planted = QUESTIONS.replace('$1,132.92', '$1,132.93', 1)
    assert any('1,132.93' in p for p in rf.number_problems(planted, text))
    # the build itself refuses a line the transcript does not hold
    tr = rf.transcript(REPO, 'REC-6')
    assert 'not in the REC-6 transcript' in (_raises(lambda: rf.quote(tr, 'Cedar Ritual kept about $9,999')) or '')


def test_vendor_marks_are_byte_equal_still_and_no_larger_than_the_nameplate():
    marks = re.findall(r'data-mark="([\w-]+)"', SOURCES)
    assert marks and not set(marks) & rh.APPLE, marks
    assert rh.mark_problems(SOURCES, REPO) == [], rh.mark_problems(SOURCES, REPO)
    assert '@keyframes' not in SOURCES
    pid = marks[0]
    tag = re.search(rf'<svg\b[^>]*data-mark="{pid}"[^>]*>', SOURCES).group()
    for planted in (SOURCES.replace(tag, tag.replace('<svg ', '<svg transform="scale(2)" '), 1),
                    SOURCES.replace(f'<g data-source="{pid}">', f'<g data-source="{pid}" style="opacity:.5">', 1),
                    SOURCES.replace(tag, re.sub(r'width="[\d.]+"', 'width="400"', tag, count=1), 1)):
        assert rh.mark_problems(planted, REPO), 'a transformed, faded or oversized mark must fail'
    body_start = SOURCES.index(tag) + len(tag)
    changed = SOURCES[:body_start] + SOURCES[body_start:].replace(' d="', ' d="M0 0', 1)
    assert any('byte-equal' in p for p in rh.mark_problems(changed, REPO))


def test_text_mode_draws_no_vendor_file():
    pal = rh.palette(TOKENS, 'light')
    text = rf.sources(REPO, 'light', pal, mode='text')
    assert 'data-mark=' not in text and 'data-marks="text"' in text
    assert rh.mark_problems(text, REPO, mode='text') == []
    assert sorted(re.findall(r'data-source="([\w-]+)"', text)) == sorted(re.findall(r'data-source="([\w-]+)"', SOURCES))


def test_claims_are_quoted_from_the_recordings():
    entries = {a['id']: a for a in media.load(REPO)[0]}
    for name in rf.NAMES:
        entry = entries[f'readme-{name}']
        assert entry['files'] == rf.files(name), name
        for claim in entry['claims']:
            for rel in entry['files'].values():
                assert media._norm(claim) in media._norm(' '.join(media.visible_text(BUILT[rel]))), (rel, claim)
    assert 'Cedar Ritual kept about $1,133' in ' '.join(media.visible_text(QUESTIONS))
    assert 'on 2026-09-28 it knew only 21 September' in media._norm(' '.join(media.visible_text(QUESTIONS)))


def test_wrapping_keeps_non_latin_text_inside_the_column():
    text = 'Umsatz Größe 東京 レシピ アプリ ' * 4
    for line in rf.wrap(text.strip(), 'tx', rf.PAD + 14):
        assert rf.fits(line, 'tx', rf.PAD + 14), line
    assert 'does not fit' in (_raises(lambda: rf.wrap('x' * 80, 'cd', rf.PAD)) or '')


def test_figures_are_still_and_small():
    for rel, svg in BUILT.items():
        assert '@keyframes' not in svg and 'animation' not in svg, rel
        assert len(svg.encode()) <= rf.MAX_BYTES, rel
        assert re.search(rf'viewBox="0 0 {rf.W} ', svg), rel


if __name__ == '__main__':
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
                print(f'PASS {name}')
            except Exception as e:  # noqa: BLE001
                fails += 1
                print(f'FAIL {name}: {type(e).__name__}: {e}')
    sys.exit(1 if fails else 0)
