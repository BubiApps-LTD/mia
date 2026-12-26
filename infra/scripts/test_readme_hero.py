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
    empty_start = DESKTOP.replace('</style>', '@keyframes zz{0%{opacity:0}100%{opacity:0}}'
                                  '#story{animation:zz 15s linear 1 forwards}</style>', 1)
    assert empty_start != DESKTOP
    assert any('starts hidden' in p or 'seam' in p for p in rh.frame0_problems(empty_start))
    hidden_class = DESKTOP.replace('.cl{', '.cl{opacity:0;', 1)
    assert any('not at full opacity' in p for p in rh.frame0_problems(hidden_class))


def test_the_static_sibling_is_frame_zero_and_the_final_state():
    """P25.30: the static sibling is frame 0, and the pass ends where it started (nothing moved stays moved)."""
    style = re.search(r'<style>(.*?)</style>', DESKTOP, re.S).group(1)
    assert '@media (prefers-reduced-motion: reduce) {*{animation:none!important}}' in style
    still = media.static_of(DESKTOP)
    assert 'prefers-reduced-motion' not in still and '*{animation:none!important}' in still
    for rel, svg in BUILT.items():
        tl = rh.timelines(svg)
        assert tl, rel
        for eid, props in tl.items():
            for prop, seq in props.items():
                assert rh._value_at(seq, 0) == rh._value_at(seq, rh.T), (rel, eid, prop)
                # the complete frame holds for the first HOLD seconds
                assert rh._value_at(seq, rh.HOLD - 0.01) == rh._value_at(seq, 0), (rel, eid, prop)
    assert 'id="scan"' not in DESKTOP, 'no always-moving scan ring'


def test_the_hero_plays_once_and_holds_the_complete_frame():
    """P25.30 (HERO-02): every animation runs one pass and holds (iteration count 1, fill-mode forwards)."""
    for rel, svg in BUILT.items():
        style = re.search(r'<style>(.*?)</style>', svg, re.S).group(1)
        decls = [d.strip() for d in re.findall(r'animation:\s*([^;}]+)', style)]
        moving = [d for d in decls if d != 'none!important']
        assert moving, rel
        for d in moving:
            assert re.fullmatch(r'[\w-]+ [\d.]+s linear 1 forwards', d), (rel, d)
        assert 'infinite' not in style, rel
        assert rh.once_problems(svg) == [], (rel, rh.once_problems(svg))
        assert len(rh.timelines(svg)) == len(moving), rel
    looping = DESKTOP.replace('linear 1 forwards', 'linear infinite', 1)
    assert any('infinite' in p or 'once' in p for p in rh.once_problems(looping)), rh.once_problems(looping)
    assert any('infinite' in p or 'once' in p for p in rh.problems_of(looping, 'desktop'))


def _text_holders(svg):
    import xml.etree.ElementTree as ET
    root = ET.fromstring(svg)
    return {el.get('id') for el in root.iter() if el.get('id') and any(ch.tag.endswith('}text') for ch in el.iter())}


def test_no_text_is_hidden_at_any_time():
    """P25.30 (HERO-03): no element that holds a <text> ever goes below full opacity."""
    for rel, svg in BUILT.items():
        holders = _text_holders(svg)
        assert {'story', 'e0', 'fd', 'cl'} <= holders, (rel, holders)
        tl = rh.timelines(svg)
        for eid in holders:
            for t, v in tl.get(eid, {}).get('opacity', []):
                assert float(v) == 1, (rel, eid, t, v)
        assert rh.hidden_text_problems(svg) == [], rel
    # the old loop faded the answer out at 3.4 s
    faded = DESKTOP.replace('</style>', '@keyframes zz{0%{opacity:1}20%{opacity:1}22%{opacity:0}100%{opacity:1}}'
                            '#story{animation:zz 15s linear 1 forwards}</style>', 1)
    assert any('story' in p for p in rh.hidden_text_problems(faded)), rh.hidden_text_problems(faded)


def test_the_repository_is_a_lit_code_source():
    """P25.30 (HERO-06): the answer joined code and data, so the app's repository is a lit CODE source."""
    github = rh.delivered(open(os.path.join(REPO, rh.MARKS, 'github.svg'), encoding='utf-8').read())
    cfg = rh.load(REPO, mode='logos')
    assert 'github' in cfg['read_ids'], cfg['read_ids']
    tools = [s['name'] for s in json.load(open(os.path.join(REPO, cfg['copy']['transcript']), encoding='utf-8'))
             ['steps'] if s.get('kind') == 'tool' and (s['name'] == 'sql_query' or s['name'].startswith('repo_'))]
    assert len(cfg['read_from']) == len(tools)
    for name, src in zip(tools, cfg['read_from']):
        if name.startswith('repo_'):
            assert src == 'github', (name, src)
    logos = rh.build(REPO, mode='logos')
    for variant in ('dark', 'light'):
        svg = logos[rh.FILES[variant]]
        assert 'CODE' in media.visible_text(svg) or 'CODE' in ' '.join(media.visible_text(svg))
        i = svg.index('data-mark="github"')
        assert svg.startswith(github, svg.index('>', i) + 1), 'github.svg nested byte for byte'
        x, y, w = rh.chip_of(svg, 'github')
        frames = [tuple(float(v) for v in m) for m in
                  re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="[\d.]+" rx="10" '
                             r'class="hl"/>', svg)]
        assert any(abs(fx + 3.5 - x) < .2 and abs(fy + 3.5 - y) < .2 for fx, fy, _ in frames), (x, y, frames)
        starts = [tuple(float(v) for v in m) for m in
                  re.findall(r'<path d="M([\d.]+) ([\d.]+)[^"]*" class="lit"/>', svg)]
        assert any(abs(sy - (y + 20)) < .2 and sx >= x + w for sx, sy in starts), (x, y, w, starts)
        assert rh.mark_problems(svg, REPO, mode='logos') == []
    for variant in ('phone-dark', 'phone-light'):
        svg = BUILT[rh.FILES[variant]]
        assert re.search(r'<tspan class="gph">CODE ?</tspan>', svg), variant
        assert re.search(r'<tspan class="evv">GitHub[^<]*</tspan>', svg), variant
    # a read source naming a tool the transcript never calls is refused at build time
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, os.path.dirname(rh.HERO_JSON)))
        planted = json.load(open(os.path.join(REPO, rh.HERO_JSON), encoding='utf-8'))
        gh = next(r for r in planted['read_sources'] if r['id'] == 'github')
        gh['tools'] = gh['tools'] + ['repo_blame']
        with open(os.path.join(d, rh.HERO_JSON), 'w', encoding='utf-8') as f:
            json.dump(planted, f)
        msg = _raises(lambda: rh.load(d))
        assert msg and 'repo_blame' in msg, msg


def test_lines_and_pulses_keep_out_of_the_plate():
    """P25.30 (HERO-07): no line or pulse enters the nameplate box grown by its inner-rule gap."""
    gap = rh.rule_gap(REPO)
    assert abs(gap - 4.4) < 1e-6, gap
    for rel, svg in BUILT.items():
        x0, y0, x1, y1 = rh.plate_box(svg, REPO)
        assert x1 - x0 > 0 and y1 - y0 > 0
        paths = re.findall(r'<path\b[^>]*\bd="([^"]+)"[^>]*class="(ln|lit|mcpl|pul)"', svg)
        paths += [(d, c) for c, d in re.findall(r'<path\b[^>]*class="(ln|lit|mcpl|pul)"[^>]*\bd="([^"]+)"', svg)]
        assert len(paths) > 10, rel
        for d, cls in paths:
            for px, py in rh.path_points(d):
                assert not (x0 < px < x1 and y0 < py < y1), (rel, cls, d[:60], px, py)
        assert rh.clearance_problems(svg, REPO) == [], rel
    # the old route ran the pulse through the plate centre
    x0, y0, x1, y1 = rh.plate_box(DESKTOP, REPO)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    through = DESKTOP.replace('</svg>\n', f'<path d="M100 {cy:.1f}H{cx:.1f}" class="pul"/></svg>\n')
    assert rh.clearance_problems(through, REPO), 'a pulse through the plate fails'
    assert rh.path_points('M0 0C10 0 10 10 20 10')[-1] == (20, 10)


def test_the_dark_pulse_is_brass_pulse():
    tokens = json.load(open(os.path.join(REPO, rh.TOKENS), encoding='utf-8'))['primitive']
    assert rh.palette({'primitive': tokens}, 'dark')['pulse'] == tokens['brass-pulse'] == '#ecd9a8'
    assert rh.palette({'primitive': tokens}, 'light')['pulse'] == tokens['brass-text']
    for variant in ('dark', 'phone-dark'):
        assert re.search(r'\.pul\{[^}]*stroke:#ecd9a8', BUILT[rh.FILES[variant]]), variant


def test_the_server_label_is_a_caps_label():
    for rel, svg in BUILT.items():
        assert re.search(r'<text [^>]*class="agl">YOUR SERVER</text>', svg), rel


def test_phone_trunks_carry_arrowheads():
    """The phone's source trunk and MCP line each end in a filled arrowhead pointing up, toward the agent."""
    for variant in ('phone-dark', 'phone-light'):
        svg = BUILT[rh.FILES[variant]]
        heads = re.findall(r'<path d="M([\d.]+) ([\d.]+)L([\d.]+) ([\d.]+)L([\d.]+) ([\d.]+)Z" '
                           r'class="(ah|ahm)"/>', svg)
        assert {h[6] for h in heads} == {'ah', 'ahm'}, heads
        for h in heads:
            tip_y, base_y = float(h[1]), float(h[3])
            assert tip_y < base_y and float(h[3]) == float(h[5]), h
        assert re.search(r'\.ah\{fill:', svg) and re.search(r'\.ahm\{fill:', svg)
    assert 'class="ah' not in DESKTOP


def test_a_soon_source_has_a_tag_and_no_feed_line():
    """P25.23 fills hero.json soon_ids with the sources that cannot be connected in this version: each has a
    'soon' tag and no feed line or pulse; with soon_ids emptied, the same row feeds MIA again."""
    cfg = rh.load(REPO)
    assert sorted(cfg['copy'].get('soon_ids')) == ['adapty', 'bigquery_bridge', 'meta_ads', 'tiktok_ads']
    assert rh.source_state(cfg, 'revenuecat') == 'read' and rh.source_state(cfg, 'superwall') == 'feed'
    assert rh.source_state(cfg, 'tiktok_ads') == 'soon'
    svg = rh.desktop(cfg, 'dark')
    for pid in cfg['copy']['soon_ids']:
        x, y, w = rh.chip_of(svg, pid)
        chip = svg.split(f'<g data-source="{pid}">', 1)[1].split('<g data-source=', 1)[0]  # nested marks hold <g>
        assert re.search(r'class="sn">soon</text>', chip), (pid, 'a soon tag inside the chip')
        for d in re.findall(r'<path d="([^"]+)" class="(?:ln|lit|pul)"', svg) + \
                re.findall(r'<path id="[^"]+" d="([^"]+)" class="pul"', svg):
            sx, sy = rh.path_points(d)[0]
            # a row's feed line leaves from its right edge; the group's joint (x 386) may cross the same height
            assert not (abs(sy - (y + 20)) < .5 and x - 1 <= sx <= x + w + 1), (pid, 'a line leaves the chip', d[:60])
    assert 'not connectable in this version' in rh.describe(cfg)
    fed = copy.deepcopy(cfg)
    fed['copy']['soon_ids'] = []
    base = rh.desktop(fed, 'dark')
    assert 'class="sn"' not in base, 'no soon tag without soon_ids'
    x, y, w = rh.chip_of(base, 'tiktok_ads')
    assert any(abs(rh.path_points(d)[0][1] - (y + 20)) < .5
               for d in re.findall(r'<path d="([^"]+)" class="ln"', base)), 'without soon_ids its row feeds'
    ph = rh.phone(cfg, 'dark')
    assert 'TikTok Ads (soon)' in ' '.join(media.visible_text(ph)), 'the phone names it with its tag'
    bad = copy.deepcopy(cfg)
    bad['copy']['soon_ids'] = ['revenuecat']
    assert _raises(lambda: rh.desktop(bad, 'dark')), 'a read source cannot be soon'


def test_at_most_two_things_move_at_once():
    for rel, svg in BUILT.items():
        assert rh.motion_problems(svg) == [], rel
    # three fades planted at the same time
    crowded = DESKTOP.replace('</style>', '@keyframes zz{0%{opacity:1}30%{opacity:1}40%{opacity:0}100%{opacity:0}}'
                              '#e0{animation:zz 15s linear 1 forwards}#e1{animation:zz 15s linear 1 forwards}'
                              '#e2{animation:zz 15s linear 1 forwards}</style>', 1)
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
    assert cfg['read_ids'] == ['revenuecat', 'google_play', 'app_store_connect', 'github'], cfg['read_ids']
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
        planted['read_sources'][1] = {'id': 'ecb_fx', 'tables': []}
        with open(os.path.join(d, rh.HERO_JSON), 'w', encoding='utf-8') as f:
            json.dump(planted, f)
        msg = _raises(lambda: rh.load(d))
        assert msg and "not one of the hero's sources" in msg, msg


def test_source_groups_are_the_readmes_and_the_phone_names_every_source():
    grid = json.load(open(os.path.join(REPO, rh.GRID), encoding='utf-8'))
    titles = [c['title'] for c in rh.readme_categories(grid)]
    readme = open(os.path.join(REPO, 'README.md'), encoding='utf-8').read()
    listed = re.findall(r'^- \*\*([^*:]+):\*\* ', readme, re.M)
    assert [t for t in listed if t in titles] == titles, (listed, titles)
    # P25.30: the hero adds the grid's Code group (the app's repository) after the README's groups; ECB stays text
    hero = [c['title'] for c in rh.hero_categories(grid)]
    assert hero == titles + ['Code'], hero
    for rel in (rh.FILES['phone-dark'], rh.FILES['phone-light']):
        visible = ' '.join(media.visible_text(BUILT[rel]))
        for c in rh.hero_categories(grid):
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


INFERRED = 'the link to #212 is inferred from timing and the code'
NOTE = ('It looks for the product ID saffron_premium_annual; on Play that ID is saffron_premium_annual:annual-p1y, '
        'so no plan gets selected')


def _shown(svg):
    return ' '.join(' '.join(media.visible_text(svg)).split())


def test_the_close_keeps_the_inferred_link_caveat():
    """P25.31 (RINDIE-02): REC-1 says the link to #212 is inferred from timing and the code; the close keeps
    that limit, backed by its transcript line, and a close without it is refused at build time."""
    cfg = rh.load(REPO)
    assert INFERRED in cfg['copy']['close'], cfg['copy']['close']
    assert cfg['copy']['close_from'].get(INFERRED) == 'The link to #212 is inferred from timing and the code'
    for rel, svg in BUILT.items():
        assert INFERRED in _shown(svg), (rel, 'the hero hides the inferred-link caveat')
    bad = copy.deepcopy(cfg['copy'])
    bad['close'] = ('Caveats: the data stops at the Oct 1 pull; revenue counts only events with an exchange rate')
    assert any('inferred from timing and the code' in p for p in rh.copy_source_problems(bad, cfg['said']))
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.dirname(os.path.join(d, rh.HERO_JSON)), exist_ok=True)
        planted = json.load(open(os.path.join(REPO, rh.HERO_JSON), encoding='utf-8'))
        planted['close'] = bad['close']
        with open(os.path.join(d, rh.HERO_JSON), 'w', encoding='utf-8') as f:
            json.dump(planted, f)
        msg = _raises(lambda: rh.load(d))
        assert msg and 'inferred from timing and the code' in msg, msg


def test_the_finding_note_explains_the_play_product_id():
    """P25.31 (RGROWTH-02): under the finding, the hero says why no plan is selected on Google Play, in REC-1's
    words (its first clause verbatim, the second backed by finding_note_from); other wording is refused."""
    cfg = rh.load(REPO)
    assert cfg['copy']['finding_note'] == NOTE
    for rel, svg in BUILT.items():
        assert NOTE in _shown(svg), (rel, 'the hero does not draw the finding note')
        assert re.search(r'<text [^>]*class="rd">[^<]*saffron_premium_annual:annual-p1y', svg), rel
    assert rh.copy_source_problems(cfg['copy'], cfg['said']) == []
    bad = copy.deepcopy(cfg['copy'])
    bad['finding_note'] = 'It looks for the product ID saffron_premium_annual; Google Play spells it differently'
    assert any('Google Play spells it differently' in p for p in rh.copy_source_problems(bad, cfg['said']))
    bad = copy.deepcopy(cfg['copy'])
    bad['finding_note_from'] = {k: 'On Play the ID differs' for k in bad['finding_note_from']}
    assert any('not in the transcript' in p for p in rh.copy_source_problems(bad, cfg['said']))
    bad = copy.deepcopy(cfg['copy'])
    bad['finding_note'] = 'It looks for the product ID saffron_annual; ' + NOTE.split('; ', 1)[1]
    assert any('finding note' in p for p in rh.copy_source_problems(bad, cfg['said']))


def test_the_ios_row_says_kept_and_the_first_row_is_saffrons_revenue():
    """P25.31 (HERO-09): row 1 is Saffron's revenue drop, row 4 the iOS control 'kept about 60'; the
    'Plan preselected on Play' row is gone (the finding note carries it)."""
    ev = rh.load(REPO)['copy']['evidence']
    assert [e['label'] for e in ev] == ['Saffron revenue, EUR', 'Play revenue, EUR', 'Android trial starts',
                                        'iOS trial starts a week', 'Google Play release'], ev
    assert ev[0]['glyph'] == 'revenue' and ev[0]['value'] == '3,290 to 2,446 (−26%)'
    assert ev[0]['value_phone'] == '3,290 to 2,446'
    assert ev[3]['glyph'] == 'convert' and ev[3]['value'] == 'kept about 60'
    for rel, svg in BUILT.items():
        shown = _shown(svg)
        assert 'Saffron revenue, EUR' in shown and 'kept about 60' in shown, rel
        assert 'Plan preselected' not in shown, rel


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



def _text_rows(svg):
    """(y, text) of every <text> in an SVG, its tspans joined."""
    import html as h
    return [(float(y), h.unescape(re.sub(r'<[^>]+>', '', body)))
            for y, body in re.findall(r'<text x="[^"]*" y="([^"]+)"[^>]*>(.*?)</text>', svg, re.S)]


def test_phone_shows_the_question_and_the_answer_on_the_first_screen():
    """P25.39: the phone hero is taller than a 390 x 844 screen and put the cause below the five evidence rows. The
    question and the answer (the cause and its note) now come first, above the evidence, inside the top half of
    a 390 x 844 screen at the width the phone file is shown."""
    cfg = rh.load(REPO)
    c = cfg['copy']
    for variant in ('phone-dark', 'phone-light'):
        svg = BUILT[rh.FILES[variant]]
        width = float(re.search(r'<svg[^>]*width="([\d.]+)"', svg).group(1))
        rows = _text_rows(svg)
        joined = lambda ys: ' '.join(t for _, t in ys)  # noqa: E731

        def last_y(text):
            words = text.split()
            hits = [y for y, t in rows if t.strip() and t.strip() in text]
            assert hits and all(w in joined(rows) for w in words), (variant, text)
            return max(hits)

        question = min(y for y, t in rows if t.strip() and t.strip() in c['question'])
        answer = max(last_y(c['finding']), last_y(c['finding_note']))
        evidence = min(y for y, t in rows if c['evidence'][0]['label'].startswith(t.strip()) and t.strip())
        assert question < answer < evidence, (variant, question, answer, evidence)
        assert answer * 390 / width <= 844 / 2, (variant, answer * 390 / width)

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
