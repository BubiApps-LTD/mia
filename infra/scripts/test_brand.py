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
and the lockups its logo component shows).

P23.02 (ADR-0057): one token set, docs/assets/brand/tokens.json (primitives, light and dark roles, contrast
pairs), drives brand.css, the panel's theme tokens and the site; violet is retired, so the mark's keyline is
brass-text and its dots brass until the nameplate of P23.01 replaces the drawing. Run: python3 this file"""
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
TOKENS_JSON = f'{BRAND}/tokens.json'
# P23.02: the retired violet accent scale (--mia-accent-100...950 until P23.02, ADR-0057). History keeps it.
RETIRED_VIOLET = ['#e6e3ff', '#b4abff', '#6d5efc', '#4c3fe0', '#241a7a', '#1c1650']
VIOLET_EXEMPT = (
    'docs/architecture/adr/',  # decision records name what they retire
    'docs/research/',  # research history
    'docs/run-log/',  # run history
    'RUNLOG.md',  # run history
    'docs/todo/',  # archived task history
    'docs/blueprint/',  # frozen blueprint
    'docs/product/public-readiness-demo-brand-tasks.md',  # the P23.02 spec names what the check looks for
    'infra/scripts/test_brand.py',  # this check names the retired values
)
# The panel's brand-bound theme tokens (panel/src/index.css) -> the tokens.json role they draw (P23.02).
PANEL_TOKENS = {
    'light': {
        'background': 'ground', 'foreground': 'text', 'card-foreground': 'text', 'popover-foreground': 'text',
        'primary': 'action', 'primary-foreground': 'on-action', 'muted-foreground': 'muted', 'input': 'control',
        'ring': 'signal-line', 'brand': 'signal-line', 'destructive': 'danger', 'destructive-soft': 'danger-wash',
        'success': 'success', 'success-soft': 'success-wash', 'warning': 'warning', 'warning-soft': 'warning-wash',
        'info': 'info', 'sidebar': 'sidebar', 'sidebar-foreground': 'bone', 'sidebar-primary': 'brass',
        'sidebar-primary-foreground': 'ink', 'sidebar-accent': 'ink-raised', 'sidebar-accent-foreground': 'paper',
        'sidebar-border': 'ink-rule', 'sidebar-ring': 'brass',
    },
    'dark': {
        'background': 'ground', 'foreground': 'text', 'card': 'raised', 'card-foreground': 'text',
        'popover-foreground': 'text', 'primary': 'action', 'primary-foreground': 'on-action',
        'muted-foreground': 'muted', 'accent': 'rule', 'segment-active': 'rule', 'input': 'control',
        'ring': 'signal-line', 'brand': 'signal',
        'destructive': 'danger', 'destructive-soft': 'danger-wash', 'success': 'success',
        'success-soft': 'success-wash', 'warning': 'warning', 'warning-soft': 'warning-wash', 'info': 'info',
        'sidebar': 'sidebar', 'sidebar-foreground': 'text-soft', 'sidebar-primary': 'signal',
        'sidebar-primary-foreground': 'on-action', 'sidebar-accent': 'raised', 'sidebar-accent-foreground': 'text',
        'sidebar-border': 'rule', 'sidebar-ring': 'signal',
    },
}
HEX = re.compile(r'#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b')


def read(rel):
    p = os.path.join(REPO, rel)
    assert os.path.isfile(p), f'{rel} is missing'
    return open(p, encoding='utf-8').read()


def tokens():
    """Every --mia-* custom property of brand.css (primitives, fonts and both theme blocks) by name; a theme
    role defined in both blocks keeps its last (dark) value, so use css_blocks() for per-theme values."""
    css = read(f'{BRAND}/brand.css')
    return {m.group(1): m.group(2).strip() for m in re.finditer(r'(--mia-[a-z0-9-]+):\s*([^;]+);', css)}


def css_blocks(css):
    """{selector: {custom property: value}} of every rule in a stylesheet without nested blocks."""
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    return {' '.join(sel.rsplit(';', 1)[-1].split()): {m.group(1): m.group(2).strip()
                                    for m in re.finditer(r'(--[a-z0-9-]+):\s*([^;]+);', body)}
            for sel, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css)}


BRAND_SELECTORS = {'primitive': ':root', 'light': ':root, :root[data-theme="light"]',
                   'dark': ':root[data-theme="dark"]'}
SIX_HEX = re.compile(r'#[0-9a-f]{6}')


def load_token_set(rel=TOKENS_JSON):
    import json
    return json.loads(read(rel))


def token_value(data, theme, name):
    """A pair's token: the theme's semantic role, else the primitive of that name; None when unknown."""
    return data.get(theme, {}).get(name, data['primitive'].get(name))


def token_set_problems(data):
    """Malformed token set: a value that is not a six-digit lowercase hex, a pair naming an unknown theme or
    token, or a minimum below 3 (WCAG 1.4.11 non-text; text needs 4.5)."""
    problems = []
    for group in ('primitive', 'light', 'dark'):
        for name, value in data.get(group, {}).items():
            if not SIX_HEX.fullmatch(str(value)):
                problems.append(f'{group}.{name}: {value!r} is not a #rrggbb hex')
    for i, pair in enumerate(data.get('pairs', [])):
        theme = pair.get('theme')
        if theme not in ('light', 'dark'):
            problems.append(f'pairs[{i}]: unknown theme {theme!r}')
            continue
        for side in ('fg', 'bg'):
            if token_value(data, theme, pair.get(side)) is None:
                problems.append(f'pairs[{i}]: unknown token {theme}.{pair.get(side)}')
        if not isinstance(pair.get('min'), (int, float)) or pair['min'] < 3:
            problems.append(f'pairs[{i}]: minimum {pair.get("min")!r} is below 3')
    return problems


def pair_failures(data):
    out = []
    for p in data['pairs']:
        ratio = contrast(token_value(data, p['theme'], p['fg']), token_value(data, p['theme'], p['bg']))
        if ratio < p['min']:
            out.append(f"{p['theme']} {p['fg']} on {p['bg']}: {ratio:.2f} < {p['min']}")
    return out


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


OKLCH = re.compile(r'oklch\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*\)')


def oklch_to_linear(value):
    import math
    m = OKLCH.fullmatch(value.strip())
    assert m, f'{value} is not an opaque oklch() colour'
    lightness, chroma, hue = float(m.group(1)), float(m.group(2)), math.radians(float(m.group(3)))
    a, b = chroma * math.cos(hue), chroma * math.sin(hue)
    l_ = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (lightness - 0.0894841775 * a - 1.291485548 * b) ** 3
    return (4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
            -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
            -0.0041960863 * l_ - 0.7034186147 * m_ + 1.707614701 * s_)


def hex_to_linear(hexcolor):
    h = hexcolor.lstrip('#')
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


def lab(linear):
    """CIELAB (D65) of a linear sRGB triple, clamped to the gamut as a screen draws it."""
    r, g, b = (min(1.0, max(0.0, x)) for x in linear)
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883
    f = [t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116 for t in (x, y, z)]
    return 116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])


def delta_e76(oklch_value, hexcolor):
    return sum((p - q) ** 2 for p, q in zip(lab(oklch_to_linear(oklch_value)), lab(hex_to_linear(hexcolor)))) ** 0.5


def violet_problems(root, files):
    """Retired violet hexes in any non-exempt tracked file, and violet oklch values (hue 270-295, chroma > 0.1)
    in panel and site CSS."""
    problems = []
    for rel in files:
        if rel.startswith(VIOLET_EXEMPT) or rel in VIOLET_EXEMPT:
            continue
        path = os.path.join(root, rel)
        try:
            text = open(path, encoding='utf-8').read().lower()
        except (OSError, UnicodeDecodeError):
            continue
        for hexcolor in RETIRED_VIOLET:
            if hexcolor in text:
                problems.append(f'{rel}: retired violet {hexcolor}')
        if rel.endswith('.css') and rel.startswith(('panel/', 'site/')):
            for m in re.finditer(r'oklch\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)', text):
                if float(m.group(2)) > 0.1 and 270 <= float(m.group(3)) <= 295:
                    problems.append(f'{rel}: violet {m.group(0)})')
    return problems


def tracked_files():
    import subprocess
    out = subprocess.run(['git', 'ls-files', '-z'], cwd=REPO, capture_output=True, check=True).stdout
    return [f for f in out.decode().split('\0') if f]


def test_tokens_define_color_and_typography():
    data = load_token_set()
    assert token_set_problems(data) == [], token_set_problems(data)
    blocks = css_blocks(read(f'{BRAND}/brand.css'))
    for group, selector in BRAND_SELECTORS.items():
        block = blocks.get(selector)
        assert block is not None, f'brand.css has no {selector} block for the {group} tokens'
        for name, value in data[group].items():
            assert block.get(f'--mia-{name}') == value, f'brand.css {selector} --mia-{name} is not {value}'
    for name in ('--mia-ink', '--mia-ink-raised', '--mia-paper', '--mia-bone', '--mia-slate', '--mia-brass',
                 '--mia-brass-text'):
        assert name in blocks[':root'], f'brand.css lacks {name}'
    t = tokens()
    assert not [k for k in t if k.startswith('--mia-accent-')] and '--mia-signal-amber' not in t, \
        'the violet accent scale and the amber signal are retired (ADR-0057)'
    # every foreground/background pair of the token set meets its minimum: 4.5 text, 3 non-text
    assert len(data['pairs']) >= 60, 'the pair list covers the brand board'
    assert pair_failures(data) == [], pair_failures(data)
    named = {(p['theme'], p['fg'], p['bg']): p['min'] for p in data['pairs']}
    assert named[('dark', 'control', 'raised')] == 3 and \
        round(contrast(data['dark']['control'], data['dark']['raised']), 2) == 4.38, 'tightest non-text pair'
    assert named[('light', 'warning', 'warning-wash')] == 4.5 and \
        round(contrast(data['light']['warning'], data['light']['warning-wash']), 2) == 4.82, 'tightest text pair'
    assert 'monospace' in t['--mia-font-mono'] and 'sans-serif' in t['--mia-font-sans']
    css = read(f'{BRAND}/brand.css')
    assert '@font-face' not in css and 'url(' not in css and '@import' not in css, \
        'fonts come from the system stack; brand.css loads nothing (no third-party font, U-05)'


def test_token_set_refuses_malformed_input():
    import copy
    data = load_token_set()
    unknown = copy.deepcopy(data)
    unknown['pairs'].append({'theme': 'light', 'fg': 'violet', 'bg': 'ground', 'min': 4.5})
    assert token_set_problems(unknown) == ['pairs[%d]: unknown token light.violet' % (len(unknown['pairs']) - 1)]
    short = copy.deepcopy(data)
    short['primitive']['ink'] = '#12345'
    assert token_set_problems(short) == ["primitive.ink: '#12345' is not a #rrggbb hex"]
    low = copy.deepcopy(data)
    low['pairs'][0]['min'] = 2.5
    assert token_set_problems(low) == ['pairs[0]: minimum 2.5 is below 3']
    failing = copy.deepcopy(data)
    failing['pairs'].append({'theme': 'light', 'fg': 'brass', 'bg': 'ground', 'min': 3})
    assert pair_failures(failing) == ['light brass on ground: 2.00 < 3'], 'brass on paper is no line colour'


def test_panel_tokens_match_brand():
    data = load_token_set()
    css = read('panel/src/index.css')
    blocks = css_blocks(css)
    panel = {'light': blocks[':root, :root[data-theme="light"]'], 'dark': blocks[':root[data-theme="dark"]']}
    for theme, mapping in PANEL_TOKENS.items():
        for var, role in mapping.items():
            hexcolor = token_value(data, theme, role)
            assert hexcolor, f'{theme} {role} is not a token'
            value = panel[theme].get(f'--{var}')
            assert value, f'panel {theme} theme lacks --{var}'
            de = delta_e76(value, hexcolor)
            assert de <= 1.0, f'panel {theme} --{var} {value} is {de:.2f} from {role} {hexcolor} (dE76 > 1)'
    # the converter itself: a token in its exact oklch form matches; a near miss does not
    assert delta_e76('oklch(0.183 0.031 263.4)', '#0b1220') <= 1.0
    assert delta_e76('oklch(0.494 0.232 277.3)', '#0b1220') > 1.0


def test_no_violet_remains():
    assert violet_problems(REPO, tracked_files()) == [], violet_problems(REPO, tracked_files())
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, 'panel/src'))
        os.makedirs(os.path.join(d, 'docs/research'))
        open(os.path.join(d, 'panel/src/planted.css'), 'w').write('a{color:#6D5EFC;b:oklch(0.588 0.226 281.2)}')
        open(os.path.join(d, 'docs/research/old.md'), 'w').write('violet #6d5efc')
        open(os.path.join(d, 'panel/src/ok.css'), 'w').write('a{color:oklch(0.749 0.11 82.6)}')
        found = violet_problems(d, ['panel/src/planted.css', 'docs/research/old.md', 'panel/src/ok.css'])
        assert found == ['panel/src/planted.css: retired violet #6d5efc',
                         'panel/src/planted.css: violet oklch(0.588 0.226 281.2)'], found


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
    assert edge == t['--mia-brass-text'], 'the keyline is brass-text (P23.02; violet retired)'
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
    assert dot is not None and dot.get('fill') == t['--mia-brass'], 'the dot is brass'
    assert 'polyline' not in mark_text, 'the P12.06 placeholder (uppercase M on a violet tile) is gone'
    # The lockups draw the very same mark (no dark-ground variant) and only the wordmark changes.
    for name, word, i_dot in (('mia-logo.svg', ink, t['--mia-brass-text']),
                              ('mia-logo-dark.svg', paper, t['--mia-brass'])):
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
