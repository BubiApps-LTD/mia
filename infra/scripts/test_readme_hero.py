#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P25.03 (ADR-0061, ADR-0057): the README hero, infra/scripts/readme_hero.py.

The four hero files (desktop and phone, dark and light) are built from docs/assets/readme/hero.json and REC-1;
each case checks one rule on the built files and proves it fails on a planted copy. The three-engine frame
comparison itself needs browsers (`readme_hero.py --engines DIR`, recorded in RUNLOG); its pixel comparison is
tested here. Run: python3 this file"""
import copy
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import media  # noqa: E402
import readme_hero as rh  # noqa: E402

BUILT = rh.build(REPO)
DESKTOP = BUILT[rh.FILES['dark']]


def _raises(fn):
    try:
        fn()
    except SystemExit as e:
        return str(e)
    return None


def test_frame_zero_shows_every_text_at_full_opacity():
    for rel, svg in BUILT.items():
        assert rh.frame0_problems(svg) == [], (rel, rh.frame0_problems(svg))
    # the round-2 hero built up from an empty frame: the answer starting hidden fails
    empty_start = DESKTOP.replace('0.00%{opacity:1}', '0.00%{opacity:0}', 1)
    assert empty_start != DESKTOP
    assert any('starts hidden' in p or 'seam' in p for p in rh.frame0_problems(empty_start))
    hidden_class = DESKTOP.replace('.cl{', '.cl{opacity:0;', 1)
    assert any('not at full opacity' in p for p in rh.frame0_problems(hidden_class))


def test_the_static_sibling_is_frame_zero_and_the_loop_rests_on_it():
    style = re.search(r'<style>(.*?)</style>', DESKTOP, re.S).group(1)
    assert '@media (prefers-reduced-motion: reduce) {*{animation:none!important}}' in style
    still = media.static_of(DESKTOP)
    assert 'prefers-reduced-motion' not in still and '*{animation:none!important}' in still
    for eid, props in rh.timelines(DESKTOP).items():
        if 'opacity' in props and eid in ('story', 'fd', 'cl', 'e0'):
            # complete for the first HOLD seconds and again at the end of the loop
            assert float(rh._value_at(props['opacity'], 0)) == 1, eid
            assert float(rh._value_at(props['opacity'], rh.HOLD - 0.01)) == 1, eid
            assert float(rh._value_at(props['opacity'], rh.T)) == 1, eid
    assert 'id="scan"' not in DESKTOP, 'no always-moving scan ring'


def test_at_most_two_things_move_at_once():
    for rel, svg in BUILT.items():
        assert rh.motion_problems(svg) == [], rel
    # three fades planted at the same time
    crowded = DESKTOP.replace('</style>', '@keyframes zz{0%{opacity:1}30%{opacity:1}40%{opacity:0}100%{opacity:0}}'
                              '#e0{animation:zz 18s linear infinite}#e1{animation:zz 18s linear infinite}'
                              '#e2{animation:zz 18s linear infinite}</style>', 1)
    assert rh.motion_problems(crowded), 'three simultaneous fades must fail'


def _svg_with_font(px):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="100" viewBox="0 0 1280 100">'
            f'<style>.a{{font-size:{px}px}}</style><text class="a">x</text></svg>')


def test_labels_render_at_eleven_css_pixels_or_more():
    for rel, svg in BUILT.items():
        kind = 'phone' if 'phone' in rel else 'desktop'
        assert rh.label_problems(svg, kind) == [], (rel, rh.label_problems(svg, kind))
    at = lambda css: round(css * 1280 / 838, 4)  # noqa: E731  SVG px that render at `css` px at 838 px
    assert rh.label_problems(_svg_with_font(at(10.9)), 'desktop'), '10.9 px at 838 px must fail'
    assert rh.label_problems(_svg_with_font(at(11.0)), 'desktop') == [], '11.0 px at 838 px passes'
    phone = BUILT[rh.FILES['phone-dark']]
    assert rh.rendered_min_px(phone, 324) >= 11.0, 'the phone file at 324 px'


def test_a_file_over_120_kb_fails():
    for rel, svg in BUILT.items():
        assert rh.size_problems(svg.encode()) == [], rel
    assert rh.size_problems(b'x' * (120 * 1024)) == []
    assert rh.size_problems(b'x' * (120 * 1024 + 1))
    entry = next(a for a in json.load(open(os.path.join(REPO, media.MANIFEST), encoding='utf-8'))['assets']
                 if a['id'] == 'hero')
    assert entry['budget_bytes'] == 120 * 1024
    assert entry['min_font_px'] == {'desktop': 11, 'phone': 11}


def test_a_label_without_fifteen_percent_headroom_fails():
    box = 200.0
    assert not rh.fits(box, box), 'a label as wide as its box has no headroom'
    assert not rh.fits(box * 1.15, box), 'a label 15 % wider than its box fails'
    assert rh.fits(box / 1.15, box), 'exactly 15 % headroom passes'
    cfg = rh.load(REPO)
    # a one-line label (the close wraps since P25.19, so the agent line carries the planted overflow)
    cfg['copy']['agent'] = 'Claude Code, recorded on demo data ' + 'and many more words ' * 6
    msg = _raises(lambda: rh.desktop(cfg, 'dark'))
    assert msg and '15 % headroom' in msg, msg


def test_refused_wording_and_apple_marks_fail():
    for rel, svg in BUILT.items():
        assert rh.copy_problems(svg) == [], (rel, rh.copy_problems(svg))
    for word in ('Commit #212', 'per install', 'ECB'):
        planted = DESKTOP.replace('>YOUR AGENT<', f'>YOUR AGENT {word}<', 1)
        assert any(word in p for p in rh.copy_problems(planted)), word
    apple = DESKTOP.replace('data-mark="revenuecat"', 'data-mark="apple_ads"', 1)
    assert any('Apple' in p for p in rh.copy_problems(apple))
    assert 'data-mark="apple_ads"' not in DESKTOP and 'data-mark="app_store_connect"' not in DESKTOP


def test_text_mode_draws_no_vendor_file_and_the_other_mode_fails_the_check():
    text = rh.build(REPO, mode='text')
    marks = os.path.join(REPO, rh.MARKS)
    for rel, svg in text.items():
        assert 'data-mark=' not in svg and 'data-marks="text"' in svg, rel
        assert rh.mark_problems(svg, REPO, mode='text') == [], rel
        for f in os.listdir(marks):
            if f.endswith('.svg'):
                body = rh.delivered(open(os.path.join(marks, f), encoding='utf-8').read())
                for d in re.findall(r'\sd="([^"]{24,})"', body):
                    assert d not in svg, (rel, f)
    flag = json.load(open(os.path.join(REPO, rh.FLAG), encoding='utf-8'))['mode']
    other = rh.build(REPO, mode='text' if flag == 'logos' else 'logos')[rh.FILES['dark']]
    assert any('the flag says' in p for p in rh.mark_problems(other, REPO)), 'a hero in the other mode fails'


def test_vendor_files_are_nested_byte_for_byte_and_never_moved():
    nested = re.findall(r'data-mark="([\w-]+)"', DESKTOP)
    assert len(nested) >= 10 and 'tiktok_ads' not in nested, nested  # TikTok is a PNG: a text tile here
    for rel, svg in BUILT.items():
        assert rh.mark_problems(svg, REPO) == [], (rel, rh.mark_problems(svg, REPO))
    i = DESKTOP.index('data-mark="appsflyer"')
    body_at = DESKTOP.index('<path', i)
    edited = DESKTOP[:body_at + 9] + 'X' + DESKTOP[body_at + 9:]
    assert any('not byte-equal' in p for p in rh.mark_problems(edited, REPO))
    start = DESKTOP.rfind('<svg', 0, i)
    tagged = DESKTOP[:start] + DESKTOP[start:].replace('data-mark="appsflyer"', 'data-mark="appsflyer" opacity=".5"', 1)
    assert any('opacity' in p for p in rh.mark_problems(tagged, REPO))
    faded = DESKTOP[:start] + '<g style="opacity:.5">' + DESKTOP[start:]
    end = faded.index('</svg>', faded.index('data-mark="appsflyer"'))
    end = faded.index('</svg>', end + 6) + 6
    faded = faded[:end] + '</g>' + faded[end:]
    assert any('inside an animated' in p for p in rh.mark_problems(faded, REPO)), rh.mark_problems(faded, REPO)
    big = re.sub(r'(<svg x="[\d.]+" y="[\d.]+" )width="[\d.]+" height="[\d.]+"( viewBox="[^"]+" data-mark="appsflyer")',
                 r'\1width="400" height="400"\2', DESKTOP, count=1)
    assert any('larger than the nameplate' in p for p in rh.mark_problems(big, REPO))


def test_a_non_ascii_source_name_stays_inside_its_tile():
    cfg = rh.load(REPO)
    cfg = copy.deepcopy(cfg)
    cfg['grid']['categories'][1]['sources'][1]['name'] = 'Größe 東京'
    svg = rh.desktop(cfg, 'dark')
    m = re.search(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="40" rx="8" class="chip"/>'
                  r'(?:(?!class="chip").)*?<text x="([\d.]+)" y="[\d.]+" class="chipt">Größe 東京</text>',
                  svg, re.S)
    assert m, 'the chip of the renamed source'
    x, w, tx = float(m.group(1)), float(m.group(3)), float(m.group(4))
    width = rh.measure('Größe 東京', 17)
    assert rh.measure('東京', 17) >= 2 * 17, 'a character DejaVu lacks counts one em'
    assert tx + width * 1.15 <= x + w, (tx, width, x, w)
    assert rh.phone(cfg, 'light')


def test_lines_and_numbers_come_only_from_rec1():
    cfg = rh.load(REPO)
    assert rh.copy_source_problems(cfg['copy'], cfg['said']) == []
    for key, value in (('question', 'Why is Saffron Ladder earning less than all my apps?'),
                       ('finding', 'The cause is the paywall.')):
        bad = copy.deepcopy(cfg['copy'])
        bad[key] = value
        assert rh.copy_source_problems(bad, cfg['said']), key
    bad = copy.deepcopy(cfg['copy'])
    bad['evidence'][0]['value'] = '141 to 45 (−69%)'
    assert any('45' in p for p in rh.copy_source_problems(bad, cfg['said']))
    bad = copy.deepcopy(cfg['copy'])
    bad['evidence'][0]['value'] = ''
    assert any('no value' in p for p in rh.copy_source_problems(bad, cfg['said'])), 'J-39: every row has its value'
    for rel, svg in BUILT.items():
        visible = ' '.join(' '.join(media.visible_text(svg)).split())
        for claim in (cfg['copy']['question'], cfg['copy']['finding'], 'the data stops at the Oct 1 pull'):
            assert claim in visible, (rel, claim)
        numbers = set(rh.NUM.findall(cfg['said']))
        # source names come from the README's groups, not from the transcript ("Firebase / GA4")
        names = [n for _, ss in rh.sources(cfg) for _, n in ss]
        shown = ' '.join(t for t in media.visible_text(svg))
        for name in sorted(names, key=len, reverse=True):
            shown = shown.replace(name, '')
        for n in rh.NUM.findall(shown):
            assert n in numbers, (rel, n)


def test_the_hero_shows_the_pr_212_finding_from_rec1():
    """P25.12 (J-06): the hero's finding names the planted pull request as "PR #212", and REC-1 itself says
    so (the agent read repo_log and repo_read in that session); a hero without it fails."""
    tr = json.load(open(os.path.join(REPO, 'docs/assets/recordings/REC-1.json'), encoding='utf-8'))
    tools = [s['name'] for s in tr['steps'] if s['kind'] == 'tool']
    assert 'repo_log' in tools and 'repo_read' in tools, tools
    cfg = rh.load(REPO)
    assert 'PR #212' in cfg['copy']['finding'], cfg['copy']['finding']
    assert 'PR #212' in ' '.join(rh.MARKUP.sub('', cfg['said']).split()), 'REC-1 itself names PR #212'
    # the answer's Markdown marks are not wording, but a word the answer does not hold still fails
    bad = copy.deepcopy(cfg['copy'])
    bad['finding'] = 'The cause is PR #213, "paywall: preselect the annual trial plan"'
    assert rh.copy_source_problems(bad, cfg['said']), 'a pull request REC-1 does not name fails'
    for rel, svg in BUILT.items():
        assert rh.copy_problems(svg) == [], (rel, rh.copy_problems(svg))
        assert 'PR #212' in ' '.join(media.visible_text(svg)), rel
    gone = DESKTOP.replace('PR #212', '#212')
    assert gone != DESKTOP
    assert any('PR #212' in p for p in rh.copy_problems(gone)), rh.copy_problems(gone)
    # the agent read RevenueCat and both stores: each is framed, and a pulse leaves from the stores for the
    # release query
    assert cfg['read_ids'] == ['revenuecat', 'google_play', 'app_store_connect'], cfg['read_ids']
    assert 'google_play' in cfg['read_from'] and cfg['read_from'][0] == 'revenuecat', cfg['read_from']
    for rel, svg in BUILT.items():
        assert svg.count('class="lit"') >= 2, rel
    with tempfile.TemporaryDirectory() as d:
        for rel in (rh.HERO_JSON,):
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
        planted = copy.deepcopy(json.load(open(os.path.join(REPO, rh.HERO_JSON), encoding='utf-8')))
        planted['read_sources'][1]['tables'] = ['core.store_installs_daily']
        with open(os.path.join(d, rh.HERO_JSON), 'w', encoding='utf-8') as f:
            json.dump(planted, f)
        msg = _raises(lambda: rh.load(d))
        assert msg and 'no sql_query' in msg, msg
        planted['read_sources'][1] = {'id': 'github', 'tables': []}
        with open(os.path.join(d, rh.HERO_JSON), 'w', encoding='utf-8') as f:
            json.dump(planted, f)
        msg = _raises(lambda: rh.load(d))
        assert msg and "not one of the README's sources" in msg, msg


def test_source_groups_are_the_readmes_and_the_phone_names_every_source():
    grid = json.load(open(os.path.join(REPO, rh.GRID), encoding='utf-8'))
    titles = [c['title'] for c in rh.readme_categories(grid)]
    readme = open(os.path.join(REPO, 'README.md'), encoding='utf-8').read()
    listed = re.findall(r'^- \*\*([^*:]+):\*\* ', readme, re.M)
    assert [t for t in listed if t in titles] == titles, (listed, titles)
    for rel in (rh.FILES['phone-dark'], rh.FILES['phone-light']):
        visible = ' '.join(media.visible_text(BUILT[rel]))
        for c in rh.readme_categories(grid):
            assert rh.group_label(c['title']) in visible, (rel, c['title'])
            for s in c['sources']:
                assert s['name'] in visible, (rel, s['name'])
    assert rh.group_label('Attribution (MMPs)') == 'ATTRIBUTION (MMPs)'
    for rel, svg in BUILT.items():
        assert 'ECB' not in ' '.join(media.visible_text(svg)) and 'FX rates built in' in svg, rel


def test_frames_are_compared_beyond_anti_aliasing():
    from PIL import Image
    with tempfile.TemporaryDirectory() as d:
        a, b, c = (os.path.join(d, f'{n}.png') for n in 'abc')
        Image.new('RGB', (100, 100), (246, 245, 240)).save(a)
        img = Image.new('RGB', (100, 100), (246, 245, 240))
        for x in range(40, 60):
            for y in range(40, 60):
                img.putpixel((x, y), (11, 18, 32))  # an ink block: content the still lacks
        img.save(b)
        edge = Image.new('RGB', (100, 100), (246, 245, 240))
        for x in range(100):
            edge.putpixel((x, 10), (186, 185, 180))  # an anti-aliasing shift of 60 levels
        edge.save(c)
        assert rh.frame_diff(a, a) == 0
        assert rh.frame_diff(a, b) > rh.MAX_DIFF
        assert rh.frame_diff(a, c) == 0
        Image.new('RGB', (100, 90)).save(c)
        assert rh.frame_diff(a, c) == 1.0


RATE_LIMIT = 'revenue counts only events with an exchange rate'
RATE_LINE = "Events in currencies the ECB doesn't publish are left out"


def test_the_close_says_revenue_counts_only_events_with_an_exchange_rate():
    """P25.19: REC-1's revenue query leaves out events without a rate and the answer says so; every hero file
    says it next to the pull date, backed by that transcript line, never by a line REC-1 does not hold."""
    cfg = rh.load(REPO)
    for rel, svg in BUILT.items():
        visible = ' '.join(' '.join(media.visible_text(svg)).split())
        assert 'the data stops at the Oct 1 pull' in visible, rel
        assert RATE_LIMIT in visible, (rel, 'the hero hides the exchange-rate limit')
    assert cfg['copy']['close_from'].get(RATE_LIMIT) == RATE_LINE
    assert rh.copy_source_problems(cfg['copy'], cfg['said']) == []
    # a limit backed by a line REC-1 does not hold fails, and so does a close clause with no backing at all
    bad = copy.deepcopy(cfg['copy'])
    bad['close_from'][RATE_LIMIT] = 'Events without a rate are counted at par'
    assert any('not in the transcript' in p for p in rh.copy_source_problems(bad, cfg['said']))
    bad = copy.deepcopy(cfg['copy'])
    del bad['close_from'][RATE_LIMIT]
    assert any('close line' in p for p in rh.copy_source_problems(bad, cfg['said']))
    # the pull date alone (the hero before P25.19) no longer passes
    bad = copy.deepcopy(cfg['copy'])
    bad['close'] = 'Caveat: the data stops at the Oct 1 pull'
    assert any('exchange rate' in p for p in rh.copy_source_problems(bad, cfg['said']))


def test_the_repository_hero_passes_and_is_fresh():
    assert rh.problems(REPO) == [], rh.problems(REPO)
    for rel, text in BUILT.items():
        assert open(os.path.join(REPO, rel), encoding='utf-8').read() == text, f'{rel} is stale'
        still = open(os.path.join(REPO, rh.static_path(rel)), encoding='utf-8').read()
        assert still == media.static_of(text), rh.static_path(rel)
    found, _ = media.problems(REPO, strict=True)
    assert not found, found
    verify = open(os.path.join(HERE, 'verify.sh'), encoding='utf-8').read()
    assert 'readme_hero' in verify, 'K1 routes the generator to media:check'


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
