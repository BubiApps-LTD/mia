#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P12.06: one set of brand assets (logo, color, typography) shared by site/ and README.

The canonical assets live in docs/assets/brand/ (docs/product/launch.md, Brand): the mark, the logo for light
and dark backgrounds and brand.css with the color and font tokens. The logos draw the wordmark as paths (no
font dependency) and load nothing. Text color pairs meet WCAG AA. The site uses byte-identical copies (logo,
favicon, tokens) and maps Starlight's accent and font variables to the tokens only; the README shows the logo
for both color schemes and its animation uses only palette colors and the token monospace stack.
site_check.brand_problems() is the drift check the site:check gate runs. Run: python3 this file"""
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
