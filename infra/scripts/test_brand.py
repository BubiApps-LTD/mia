#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P12.06 and P13.03: one set of brand assets (logo, color, typography) shared by site/,
the panel and README.

The canonical assets live in docs/assets/brand/ (docs/product/launch.md, Brand): the mark, the logo for light
and dark backgrounds and brand.css with the color and font tokens. The logos draw the wordmark as paths (no
font dependency) and load nothing. Text color pairs meet WCAG AA. The site uses byte-identical copies (logo,
favicon, tokens) and maps Starlight's accent and font variables to the tokens only; the README shows the logo
for both color schemes and its animation uses only palette colors and the token monospace stack.
site_check.brand_problems() is the drift check the site:check gate runs.

P13.03 (ADR-0036): the logo is C "Precise monogram", a paper monoline m with an accent-300 dot on an ink tile,
with one tile treatment for light and dark grounds: an accent-500 keyline frames the ink tile so the mark
holds 3:1 against paper and ink alike (no separate dark-ground mark). The panel serves the same files (favicon
and the lockups its logo component shows). Run: python3 this file"""
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
BRAND = 'docs/assets/brand'
sys.path.insert(0, HERE)

import site_check  # noqa: E402

LOGOS = ['mia-mark.svg', 'mia-logo.svg', 'mia-logo-dark.svg']
TOKENS = ['--mia-ink', '--mia-paper', '--mia-muted', '--mia-accent-100', '--mia-accent-300', '--mia-accent-500',
          '--mia-accent-600', '--mia-accent-900', '--mia-accent-950', '--mia-font-sans', '--mia-font-mono']
# (foreground, background) pairs used for text: WCAG AA needs 4.5:1.
TEXT_PAIRS = [('--mia-ink', '--mia-paper'), ('--mia-muted', '--mia-paper'), ('--mia-accent-600', '--mia-paper'),
              ('--mia-accent-300', '--mia-ink'), ('--mia-accent-900', '--mia-accent-100')]
HEX = re.compile(r'#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b')


def read(rel):
    p = os.path.join(REPO, rel)
    assert os.path.isfile(p), f'{rel} is missing'
    return open(p, encoding='utf-8').read()


def tokens():
    css = read(f'{BRAND}/brand.css')
    return {m.group(1): m.group(2).strip() for m in re.finditer(r'(--mia-[a-z0-9-]+):\s*([^;]+);', css)}


def luminance(hexcolor):
    h = hexcolor.lstrip('#')
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def palette():
    return {v.lower() for v in tokens().values() if HEX.fullmatch(v)}


def test_tokens_define_color_and_typography():
    t = tokens()
    for name in TOKENS:
        assert name in t, f'brand.css lacks {name}'
    for fg, bg in TEXT_PAIRS:
        ratio = contrast(t[fg], t[bg])
        assert ratio >= 4.5, f'{fg} on {bg} is {ratio:.2f}:1, below WCAG AA 4.5:1'
    assert 'monospace' in t['--mia-font-mono'] and 'sans-serif' in t['--mia-font-sans']
    css = read(f'{BRAND}/brand.css')
    assert '@font-face' not in css and 'url(' not in css and '@import' not in css, \
        'fonts come from the system stack; brand.css loads nothing (no third-party font, U-05)'


def test_logos_are_self_contained_and_on_palette():
    colors = palette()
    for name in LOGOS:
        text = read(f'{BRAND}/{name}')
        root = ET.fromstring(text)
        assert root.tag.endswith('svg') and root.get('viewBox'), f'{name}: no viewBox'
        assert root.get('role') == 'img' and root.find('{http://www.w3.org/2000/svg}title') is not None, \
            f'{name}: needs role="img" and a <title>'
        assert '<text' not in text, f'{name}: the wordmark must be paths, not font-dependent <text>'
        assert not re.search(r'<script|href=|url\(', text), f'{name}: loads or runs something'
        for c in HEX.findall(text):
            assert c.lower() in colors, f'{name}: {c} is not a brand color'
    dark = read(f'{BRAND}/mia-logo-dark.svg')
    assert tokens()['--mia-paper'] in dark, 'the dark-background logo draws the wordmark in paper'


def attr_of(root, tag, **match):
    for el in root.iter(f'{{http://www.w3.org/2000/svg}}{tag}'):
        if all(el.get(k) == v for k, v in match.items()):
            return el
    return None


def drawing(text):
    """The mark's drawing: every element line between the <title> and the wordmark group."""
    body = text.split('</title>', 1)[1]
    return body.split('<g ', 1)[0].replace('</svg>', '').strip()


def test_logo_c_one_tile_for_light_and_dark_grounds():
    t = tokens()
    ink, paper = t['--mia-ink'], t['--mia-paper']
    mark_text = read(f'{BRAND}/mia-mark.svg')
    mark = ET.fromstring(mark_text)
    assert mark.get('viewBox') == '0 0 64 64', 'the mark is the 64-unit square of ADR-0036'
    tile = attr_of(mark, 'rect', width='64', height='64')
    assert tile is not None and tile.get('rx') == '14' and tile.get('fill') == ink, 'ink tile, 14-unit radius'
    keyline = attr_of(mark, 'rect', fill='none')
    assert keyline is not None, 'one tile treatment: a keyline frames the ink tile on dark grounds'
    edge = keyline.get('stroke')
    assert edge == t['--mia-accent-500'], 'the keyline is accent-500'
    # The keyline is the tile's outer edge: it starts at 0 and is at least 1 px wide at 16 px (4 units of 64).
    width = float(keyline.get('stroke-width'))
    assert width >= 4 and float(keyline.get('x')) - width / 2 == 0, 'keyline must be >= 1 px at 16 px, flush'
    for ground in (paper, ink):
        ratio = contrast(edge, ground)
        assert ratio >= 3, f'mark edge on {ground} is {ratio:.2f}:1, below 3:1 (WCAG 1.4.11)'
    glyph = attr_of(mark, 'path')
    assert glyph is not None and glyph.get('stroke') == paper and glyph.get('stroke-width') == '6'
    assert contrast(paper, ink) >= 4.5, 'the paper m must stand out on the ink tile'
    dot = attr_of(mark, 'circle')
    assert dot is not None and dot.get('fill') == t['--mia-accent-300'], 'the dot is accent-300'
    assert 'polyline' not in mark_text, 'the P12.06 placeholder (uppercase M on a violet tile) is gone'
    # The lockups draw the very same mark (no dark-ground variant) and only the wordmark changes.
    for name, word, i_dot in (('mia-logo.svg', ink, t['--mia-accent-500']),
                              ('mia-logo-dark.svg', paper, t['--mia-accent-300'])):
        text = read(f'{BRAND}/{name}')
        assert drawing(text) == drawing(mark_text), f'{name}: draws a different mark than mia-mark.svg'
        root = ET.fromstring(text)
        group = root.find('{http://www.w3.org/2000/svg}g')
        assert group is not None, f'{name}: no wordmark group'
        assert {el.get('stroke') for el in group if el.get('stroke')} == {word}, f'{name}: wordmark colour'
        assert attr_of(group, 'circle', fill=i_dot) is not None, f'{name}: the i-dot colour'
    for name in LOGOS:
        assert 'SPDX-License-Identifier: AGPL-3.0-only' in read(f'{BRAND}/{name}'), f'{name}: no SPDX comment'


def test_panel_uses_the_shared_assets():
    for copy in ('panel/public/favicon.svg', 'panel/public/brand/mia-logo.svg',
                 'panel/public/brand/mia-logo-dark.svg'):
        assert copy in site_check.BRAND_COPIES, f'{copy} is not a checked brand copy'
    assert site_check.BRAND_COPIES['panel/public/favicon.svg'] == f'{BRAND}/mia-mark.svg'
    index = read('panel/index.html')
    assert '<link rel="icon" type="image/svg+xml" href="/favicon.svg" />' in index, 'panel favicon not linked'


def test_site_uses_the_shared_assets():
    assert site_check.brand_problems(REPO) == [], site_check.brand_problems(REPO)
    config = read('site/astro.config.mjs')
    assert re.search(r'logo:\s*{[^}]*light:\s*"\./src/assets/mia-logo\.svg"[^}]*dark:\s*"\./src/assets/'
                     r'mia-logo-dark\.svg"[^}]*replacesTitle:\s*true', config, flags=re.S), 'Starlight logo not set'
    assert 'favicon: "/favicon.svg"' in config
    css_list = re.search(r'customCss:\s*\[([^\]]*)\]', config).group(1)
    assert css_list.find('./src/styles/brand.css') != -1, 'the site does not load the brand tokens'
    assert css_list.find('./src/styles/brand.css') < css_list.find('./src/styles/custom.css')
    custom = read('site/src/styles/custom.css')
    for var in ('--sl-color-accent-low', '--sl-color-accent', '--sl-color-accent-high', '--sl-font',
                '--sl-font-mono'):
        assert re.search(rf'{var}:\s*var\(--mia-', custom), f'custom.css does not map {var} to a brand token'
    assert not HEX.search(custom), 'custom.css uses a raw color; every color comes from brand.css'
    assert 'data-theme="light"' in custom, 'light theme accents not set'


def test_readme_shows_the_logo_and_uses_the_palette():
    text = read('README.md')
    head = text.split('\n# ', 1)[0]
    assert '<picture>' in head, 'README starts with the logo'
    assert f'media="(prefers-color-scheme: dark)" srcset="{BRAND}/mia-logo-dark.svg"' in head
    assert f'src="{BRAND}/mia-logo.svg"' in head and 'alt="MIA"' in head
    anim = read('docs/assets/readme-install.svg')
    colors = palette()
    for c in HEX.findall(anim):
        assert c.lower() in colors, f'readme-install.svg: {c} is not a brand color'
    assert tokens()['--mia-font-mono'] in anim, 'readme-install.svg does not use the brand monospace stack'


def test_brand_check_catches_drift():
    with tempfile.TemporaryDirectory() as d:
        for rel, src in site_check.BRAND_COPIES.items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            os.makedirs(os.path.dirname(os.path.join(d, src)), exist_ok=True)
            open(os.path.join(d, src), 'w').write('<svg/>')
            open(os.path.join(d, rel), 'w').write('<svg/>')
        first = next(iter(site_check.BRAND_COPIES))
        open(os.path.join(d, first), 'w').write('<svg>edited</svg>')
        problems = site_check.brand_problems(d)
        assert len(problems) == 1 and first in problems[0], problems
        os.remove(os.path.join(d, first))
        assert 'missing' in site_check.brand_problems(d)[0]
    verify = read('infra/scripts/site_check.py')
    assert 'brand_problems(REPO)' in verify, 'site:check does not run the brand drift check'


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
