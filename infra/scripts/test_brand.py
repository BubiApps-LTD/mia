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
brass-text and its dots brass until the nameplate of P23.01 replaces the drawing.

P23.01 (ADR-0057): the nameplate replaces logo C. Every file is built by brand_build.py from the outlined glyphs
(src/glyphs.json) and the token set: outlines only, absolute path commands, token colours and no brass (the
owner's all-bone pick), the wordmark M.I.A with two stops, the square mark (the M inside the double rule on the
64-unit grid), the avatar inside its inscribed circle, the one-family social card. Run: python3 this file"""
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


SVG_NS = '{http://www.w3.org/2000/svg}'
TITLE = 'MIA (Mobile Intelligence Agent)'
PLATES = ['mia-logo.svg', 'mia-logo-dark.svg', 'mia-logo-ink.svg', 'mia-logo-paper.svg']
SQUARES = ['mia-mark.svg', 'mia-favicon.svg', 'mia-avatar.svg']
# ADR-0057's forbidden elements and words (brand, file names, titles, alt text).
FORBIDDEN_WORDS = ('agency', 'bureau', 'department', 'official', 'seal', 'eagle', 'shield', 'star', 'wreath',
                   'crown', 'globe', 'compass', 'eye', 'crosshair', 'reticle', 'keyhole', 'badge', 'classified',
                   'secret', 'confidential', 'stamp', 'insignia')
BRASS = ('#d2aa55', '#7f5c12')  # the owner's pick (2026-12-21) is all bone: no logo file holds brass
PATH_TOKEN = re.compile(r'[A-Za-z]|-?\d*\.?\d+')


def svg_root(name):
    return ET.fromstring(read(f'{BRAND}/{name}'))


def paths(root, **match):
    return [el for el in root.iter(f'{SVG_NS}path') if all(el.get(k) == v for k, v in match.items())]


def points(d):
    """Every point of an absolute path (end and control points; H and V keep the other coordinate)."""
    out, x, y, cmd, vals = [], 0.0, 0.0, None, []

    def flush():
        nonlocal x, y
        if cmd == 'H':
            for v in vals:
                x = v
                out.append((x, y))
        elif cmd == 'V':
            for v in vals:
                y = v
                out.append((x, y))
        elif cmd == 'A':
            for i in range(0, len(vals), 7):
                x, y = vals[i + 5], vals[i + 6]
                out.append((x, y))
        elif cmd in ('M', 'L', 'Q', 'C'):
            for i in range(0, len(vals), 2):
                x, y = vals[i], vals[i + 1]
                out.append((x, y))
    for tok in PATH_TOKEN.findall(d):
        if tok.isalpha():
            flush()
            cmd, vals = tok, []
        else:
            vals.append(float(tok))
    flush()
    return out


def box(els):
    pts = [p for el in els for p in points(el.get('d'))]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def glyph_set():
    import json
    return json.loads(read(f'{BRAND}/src/glyphs.json'))


def test_nameplate_files_are_outlines_on_the_token_set():
    """P23.01: every nameplate file is outlined paths only, absolute commands, token colours, no brass."""
    colors = palette()
    for name in PLATES + SQUARES + ['mia-favicon-24.svg', 'mia-social.svg']:
        text = read(f'{BRAND}/{name}')
        root = ET.fromstring(text)
        assert root.get('viewBox') and root.get('role') == 'img', f'{name}: needs a viewBox and role="img"'
        title = root.find(f'{SVG_NS}title')
        assert title is not None and title.text == TITLE, f'{name}: the title is {TITLE}'
        assert 'SPDX-License-Identifier: AGPL-3.0-only' in text, f'{name}: no SPDX comment'
        for bad in ('<text', '<font', '<image', 'href', '<filter', 'rotate', 'skew', 'transform=', '<script',
                    'url(', 'gradient', '<style'):
            assert bad not in text, f'{name}: holds {bad} (outlines only, no font, image, filter or transform)'
        for c in HEX.findall(text):
            assert c.lower() in colors, f'{name}: {c} is not a token colour'
            assert c.lower() not in BRASS, f'{name}: holds brass {c} (the logo is all bone)'
        for el in paths(root):
            d = el.get('d')
            assert not re.search(r'[a-z]', d), f'{name}: a relative path command in {d[:30]}'
            kinds = [k for k in ('data-glyph', 'data-rule', 'data-part') if el.get(k) is not None]
            assert len(kinds) == 1, f'{name}: every path is one glyph, one rule or the ground ({kinds})'
        assert [el.tag for el in root if el.tag != f'{SVG_NS}title'] == \
            [f'{SVG_NS}path'] * len(paths(root)), f'{name}: only <title> and <path> elements'


def test_wordmark_is_m_stop_i_stop_a():
    """Two stops on the baseline, none trailing (ADR-0057 spelling), in every plate and on the social card."""
    for name in PLATES + ['mia-social.svg']:
        root = svg_root(name)
        order = [el.get('data-glyph') for el in paths(root, **{'data-set': 'wordmark'})]
        assert order == ['M', '.', 'I', '.', 'A'], f'{name}: wordmark is {order}'
        caption = ''.join(el.get('data-glyph') for el in paths(root, **{'data-set': 'caption'}))
        assert caption == 'MOBILE INTELLIGENCE AGENT'.replace(' ', ''), f'{name}: caption is {caption}'
        assert len(paths(root, **{'data-rule': 'outer'})) == 1 and len(paths(root, **{'data-rule': 'inner'})) == 1
        stops = paths(root, **{'data-set': 'wordmark', 'data-glyph': '.'})
        a = paths(root, **{'data-set': 'wordmark', 'data-glyph': 'A'})[0]
        assert box(stops)[3] <= box([a])[3] + 0.01, f'{name}: the stops sit on the baseline'


def test_plate_keeps_the_draft_proportions():
    """The built plate keeps the owner-approved draft's geometry within 1 % of the cap height
    (docs/research/public-readiness-2026-12/logo-v3/README.md: plate 312.55 x 179.4 for a cap height of 100)."""
    for name in PLATES:
        root = svg_root(name)
        vb = [float(v) for v in root.get('viewBox').split()]
        outer = points(paths(root, **{'data-rule': 'outer'})[0].get('d'))
        inner = points(paths(root, **{'data-rule': 'inner'})[0].get('d'))
        ox, oy = outer[0]
        assert abs(ox - 4.4) <= 1 and abs(oy - 4.4) <= 1 and abs(vb[2] - outer[2][0] - ox) <= 0.01, \
            f'{name}: a margin of one rule gap around the outer rule'
        assert abs(outer[2][0] - ox - 312.55) <= 1 and abs(outer[2][1] - oy - 179.4) <= 1, f'{name}: plate size'
        assert abs(outer[4][0] - ox - 5.3) <= 1 and abs(inner[0][0] - ox - 9.7) <= 1 and \
            abs(inner[4][0] - ox - 15) <= 1, f'{name}: rules of 5.3, 4.4 apart'
        i = box(paths(root, **{'data-set': 'wordmark', 'data-glyph': 'I'}))
        assert abs(i[3] - i[1] - 100) <= 1, f'{name}: cap height {i[3] - i[1]}'
        letters = box(paths(root, **{'data-set': 'wordmark'}))
        assert abs(letters[0] - ox - 30) <= 1 and abs(letters[3] - oy - 128) <= 1, f'{name}: letters at {letters}'
        caption = box(paths(root, **{'data-set': 'caption'}))
        assert abs(caption[0] - letters[0]) <= 0.1 and abs(caption[2] - letters[2]) <= 0.1, \
            f'{name}: the caption is justified to the letters\' width'
        cap_i = box(paths(root, **{'data-set': 'caption', 'data-glyph': 'I'}))
        assert abs(cap_i[3] - cap_i[1] - 14) <= 1 and abs(cap_i[3] - oy - 151.4) <= 1, f'{name}: caption 14, 9.4 below'
    m, stop = (box(paths(root, **{'data-set': 'wordmark', 'data-glyph': g})) for g in ('M', '.'))
    assert abs(stop[0] - m[2] - 7.5) <= 1, 'stem to stop 7.5'
    assert tracking_em(root, 'caption') >= 0.08, 'caption tracking >= 0.08 em'


def tracking_em(root, set_name):
    """The tracking (em) between the first two glyphs of a line, from their ink and glyphs.json's metrics."""
    g = glyph_set()
    els = paths(root, **{'data-set': set_name})
    a, b = els[0], els[1]
    ga, gb = (g['sets'][set_name]['glyphs'][el.get('data-glyph')] for el in (a, b))
    ba, bb = box([a]), box([b])
    s = (ba[2] - ba[0]) / (ga['box'][2] - ga['box'][0])
    gap = bb[0] - ba[2]
    natural = (ga['advance'] - ga['box'][2] + gb['box'][0]) * s
    return (gap - natural) / (g['unitsPerEm'] * s)


def test_square_mark_favicon_and_avatar():
    """The owner's square pick: the M alone inside the double rule, on the 64-unit grid; at 16 px each rule is
    one pixel and each stem two; the avatar keeps every drawn part inside the inscribed circle (J-01)."""
    for name in SQUARES:
        root = svg_root(name)
        assert root.get('viewBox') == '0 0 64 64', f'{name}: the 64-unit grid'
        glyphs = [el.get('data-glyph') for el in paths(root) if el.get('data-glyph')]
        assert glyphs == ['M'], f'{name}: exactly one M and no stop ({glyphs})'
        assert sorted(el.get('data-rule') for el in paths(root) if el.get('data-rule')) == ['inner', 'outer']
    for name in ('mia-mark.svg', 'mia-favicon.svg'):
        root = svg_root(name)
        for el in paths(root):
            for x, y in points(el.get('d')):
                assert x == int(x) and y == int(y), f'{name}: ({x}, {y}) is not on the 64-unit grid'
        outer = points(paths(root, **{'data-rule': 'outer'})[0].get('d'))
        inner = points(paths(root, **{'data-rule': 'inner'})[0].get('d'))
        assert outer[0] == (0, 0) and outer[4] == (4, 4) and inner[0] == (8, 8) and inner[4] == (12, 12), \
            f'{name}: rules of 4 units, 4 apart (1 px each at 16 px)'
        xs = sorted({x for x, _ in points(paths(root, **{'data-glyph': 'M'})[0].get('d'))})
        assert xs[0] == 16 and xs[-1] == 48 and 24 in xs and 40 in xs, f'{name}: M stems are 8 units (2 px)'
    root = svg_root('mia-avatar.svg')
    limit = 32 - 0.04 * 64
    for el in paths(root):
        if el.get('data-part') == 'ground':
            continue
        for x, y in points(el.get('d')):
            r = ((x - 32) ** 2 + (y - 32) ** 2) ** 0.5
            assert r <= limit, f'avatar: ({x}, {y}) is {r:.2f} from the centre, beyond {limit:.2f}'
    m = box(paths(root, **{'data-glyph': 'M'}))
    assert m[3] - m[1] >= 0.3 * 64, 'the avatar M is >= 30 % of the side (>= 6 px in a 20 px circle)'


def segments(d):
    """The straight edges of an absolute M/L/H/V/Z path: ((x0, y0), (x1, y1)) per drawn segment."""
    out, start, cur, cmd, vals = [], None, None, None, []

    def flush():
        nonlocal start, cur
        if cmd == 'Z':
            if cur != start:
                out.append((cur, start))
            cur = start
            return
        step = {'H': 1, 'V': 1}.get(cmd, 2)
        for i in range(0, len(vals), step):
            if cmd == 'H':
                nxt = (vals[i], cur[1])
            elif cmd == 'V':
                nxt = (cur[0], vals[i])
            else:
                nxt = (vals[i], vals[i + 1])
            if cmd == 'M' and i == 0:
                start = nxt
            else:
                out.append((cur, nxt))
            cur = nxt
    for tok in PATH_TOKEN.findall(d):
        if tok.isalpha():
            if cmd:
                flush()
            cmd, vals = tok, []
        else:
            vals.append(float(tok))
    if cmd:
        flush()
    return out


def straight_edges(el):
    """The horizontal edges' y and the vertical edges' x of a path."""
    hs = [a[1] for a, b in segments(el.get('d')) if a[1] == b[1]]
    vs = [a[0] for a, b in segments(el.get('d')) if a[0] == b[0]]
    return hs, vs


def test_the_24px_favicon_frame_is_on_the_pixel_grid():
    """P25.35 (BRAND-03): the 24 px favicon frame is drawn on its own 24-unit grid: rules and gaps of 1 unit,
    the M in the 12-unit box 6-18 with 2-unit stems, every horizontal and vertical edge on a whole unit."""
    root = svg_root('mia-favicon-24.svg')
    assert root.get('viewBox') == '0 0 24 24', 'mia-favicon-24.svg: the 24-unit grid'
    outer = points(paths(root, **{'data-rule': 'outer'})[0].get('d'))
    inner = points(paths(root, **{'data-rule': 'inner'})[0].get('d'))
    assert outer[0] == (0, 0) and outer[4] == (1, 1) and inner[0] == (2, 2) and inner[4] == (3, 3), \
        'rules and gaps of 1 unit (outer 0-1, gap 1-2, inner 2-3)'
    assert outer[2] == (24, 24) and inner[2] == (22, 22), 'the rules mirror on the far sides'
    for el in paths(root):
        hs, vs = straight_edges(el)
        for v in hs + vs:
            assert v == int(v), f'mia-favicon-24.svg: an edge at {v} is off the pixel grid'
    m = paths(root, **{'data-glyph': 'M'})[0]
    assert box([m]) == (6, 6, 18, 18), f'the M fills the 12-unit box 6-18, not {box([m])}'
    _, vs = straight_edges(m)
    assert sorted(set(vs)) == [6, 8, 16, 18], f'M stems of 2 units, not {sorted(set(vs))}'


def png_pixels(data):
    """(width, height, rows of (r, g, b, a)) of an 8-bit RGB or RGBA PNG, stdlib only."""
    import struct
    import zlib
    assert data[:8] == b'\x89PNG\r\n\x1a\n', 'not a PNG'
    pos, idat, w = 8, b'', None
    while pos < len(data):
        n, kind = struct.unpack('>I4s', data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b'IHDR':
            w, h, depth, ctype = struct.unpack('>IIBB', body[:10])
            assert depth == 8 and ctype in (2, 6) and body[12] == 0, f'PNG depth {depth} type {ctype}'
        elif kind == b'IDAT':
            idat += body
        pos += 12 + n
    bpp = 4 if ctype == 6 else 3
    raw, stride, rows, prev = zlib.decompress(idat), w * bpp, [], bytearray(w * bpp)
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b, c = prev[i], prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append([tuple(line[i:i + bpp]) + ((255,) if bpp == 3 else ()) for i in range(0, stride, bpp)])
        prev = line
    return w, h, rows


def ico_frames(data):
    """{size: PNG bytes} of a PNG-in-ICO file, from its directory."""
    import struct
    reserved, kind, count = struct.unpack('<HHH', data[:6])
    assert reserved == 0 and kind == 1, 'not an icon file'
    out = {}
    for i in range(count):
        w, h, _, _, _, _, size, offset = struct.unpack('<BBBBHHII', data[6 + 16 * i:22 + 16 * i])
        out[(w or 256, h or 256)] = data[offset:offset + size]
    return out


def inside(polys, x, y):
    """Even-odd test of the point (x, y) against the edges of some paths."""
    hit = False
    for (x0, y0), (x1, y1) in polys:
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def test_the_ico_holds_16_24_32_frames():
    """P25.35 (BRAND-03, BRAND-09): mia-favicon.ico holds 16, 24 and 32 px PNG frames; the 24 px frame is the
    24-grid drawing: every pixel wholly inside a paper part is paper and every pixel wholly outside is ink."""
    ico = os.path.join(REPO, BRAND, 'mia-favicon.ico')
    assert os.path.isfile(ico), f'{BRAND}/mia-favicon.ico is missing'
    with open(ico, 'rb') as f:
        frames = ico_frames(f.read())
    assert sorted(frames) == [(16, 16), (24, 24), (32, 32)], f'frames {sorted(frames)}'
    for (w, h), png in frames.items():
        pw, ph, _ = png_pixels(png)
        assert (pw, ph) == (w, h), f'the {w} px entry holds a {pw}x{ph} PNG'
    root = svg_root('mia-favicon-24.svg')
    ground = paths(root, **{'data-part': 'ground'})[0].get('fill')
    paper = [el for el in paths(root) if el.get('data-part') != 'ground']
    fill = paper[0].get('fill')
    edges = [s for el in paper for s in segments(el.get('d'))]
    _, _, rows = png_pixels(frames[(24, 24)])

    def rgb(hexv):
        return tuple(int(hexv[i:i + 2], 16) for i in (1, 3, 5))
    checked = 0
    for y in range(24):
        for x in range(24):
            probes = {inside(edges, x + dx, y + dy) for dx in (0.05, 0.5, 0.95) for dy in (0.05, 0.5, 0.95)}
            if len(probes) != 1:
                continue  # a pixel a diagonal crosses is blended
            want = rgb(fill if probes.pop() else ground)
            got = rows[y][x]
            assert got[3] == 255 and all(abs(g - w) <= 2 for g, w in zip(got[:3], want)), \
                f'24 px frame pixel ({x}, {y}) is {got}, the drawing says {want}'
            checked += 1
    assert checked >= 24 * 24 - 40, f'only {checked} pixels are whole'
    with open(os.path.join(REPO, BRAND, 'apple-touch-icon.png'), 'rb') as f:
        assert png_pixels(f.read())[:2] == (180, 180), 'the touch icon is 180 px'


def test_avatar_edges_sit_on_the_40px_grid():
    """P25.35 (BRAND-04): at 40 px (1 px = 1.6 units) every rule, gap and stem edge of the avatar is a whole
    pixel: rules and gaps 1.6 units, stems 3.2; the frame grows toward the inscribed-circle limit."""
    root = svg_root('mia-avatar.svg')

    def on_grid(v):
        return abs(v / 1.6 - round(v / 1.6)) < 1e-6
    for rule in ('outer', 'inner'):
        for x, y in points(paths(root, **{'data-rule': rule})[0].get('d')):
            assert on_grid(x) and on_grid(y), f'avatar {rule} rule: ({x}, {y}) is not a multiple of 1.6'
    outer = points(paths(root, **{'data-rule': 'outer'})[0].get('d'))
    inner = points(paths(root, **{'data-rule': 'inner'})[0].get('d'))
    assert abs(outer[4][0] - outer[0][0] - 1.6) < 1e-6 and abs(inner[0][0] - outer[4][0] - 1.6) < 1e-6 \
        and abs(inner[4][0] - inner[0][0] - 1.6) < 1e-6, 'rules and gaps of 1.6 units (1 px at 40 px)'
    assert outer[2][0] - outer[0][0] >= 40, f'the frame is {outer[2][0] - outer[0][0]} across, it may grow'
    m = paths(root, **{'data-glyph': 'M'})[0]
    hs, vs = straight_edges(m)
    for v in hs + vs:
        assert on_grid(v), f'avatar M: an edge at {v} is not a multiple of 1.6'
    vs = sorted(set(vs))
    assert len(vs) == 4 and abs(vs[1] - vs[0] - 3.2) < 1e-6 and abs(vs[3] - vs[2] - 3.2) < 1e-6, \
        f'avatar M stems of 3.2 units (2 px), edges {vs}'


SQUARE_NOTE = ('<!-- The M is drawn on the pixel grid after Archivo (Omnibus-Type, SIL Open Font License 1.1, see '
               'NOTICE). Built by infra/scripts/brand_build.py; do not edit by hand. -->')


def test_square_files_do_not_claim_archivo_outlines():
    """P25.35 (BRAND-06): the square files' M is drawn on the grid, not outlined from the font; the plate and
    social files keep the outline note."""
    for name in ('mia-mark.svg', 'mia-favicon.svg', 'mia-favicon-24.svg', 'mia-avatar.svg'):
        text = read(f'{BRAND}/{name}')
        assert 'Lettering outlined from Archivo' not in text, f'{name}: claims Archivo outlines'
        assert SQUARE_NOTE in text, f'{name}: lacks the drawn-on-the-grid note'
    for name in PLATES + ['mia-social.svg']:
        assert 'Lettering outlined from Archivo' in read(f'{BRAND}/{name}'), f'{name}: lost its outline note'


def test_tokens_keep_brass_out_of_the_mark():
    """P25.35 (BRAND-07): no token rule puts brass inside the mark (the logo is all bone)."""
    data = load_token_set()
    for rule in data['_meta']['rules']:
        assert 'inside the mark' not in rule, f'tokens.json rule puts brass in the mark: {rule}'


def test_brand_guide_minimums():
    """P25.35 (BRAND-02, BRAND-10): the guide sets the plate minimum at 100 px with the square mark below it,
    names the 24 px favicon frame and the touch icon, and says where the ink tile goes."""
    guide = read('docs/product/brand.md')
    assert 'plate 100 px high' in guide, 'brand.md: the plate minimum is not 100 px'
    assert 'Below 100 px use the square mark, never a smaller plate, except in the panel sidebar' in guide
    assert 'plate 20 px high' not in guide, 'brand.md: the old 20 px plate minimum remains'
    assert '`mia-favicon.ico` (16, 24 and 32 px frames; the 24 px frame is drawn on its own 24-unit grid)' in guide
    assert '| Touch icon 180 px | `apple-touch-icon.png` |' in guide
    assert '- **Grounds:** the square mark is an ink tile for ink or paper grounds' in guide
    launch = read('docs/product/launch.md')
    assert 'each rule one pixel, each stem two' not in launch, 'launch.md keeps the old favicon sentence'
    assert 'mia-favicon-24.svg' in launch, 'launch.md does not name the 24 px frame'


def test_sidebar_keeps_the_nameplate():
    """P25.10 (M43): the owner kept the nameplate in the panel sidebar. The brand page and ADR-0057 name
    `mia-logo-paper.svg` at the 40 px the sidebar draws, the square mark is for the favicon and the avatar, and the
    panel still draws exactly that."""
    guide = read('docs/product/brand.md')
    assert '| Plate in the panel sidebar, 40 px high (paper on the ink sidebar) | `mia-logo-paper.svg` |' in guide
    assert '| Square mark, 32 to 64 px (the drawing behind the favicon and the avatar) | `mia-mark.svg` |' in guide
    assert '(panel sidebar) | `mia-mark.svg`' not in guide, 'brand.md still puts the square mark in the sidebar'
    adr = read('docs/architecture/adr/0057-brand-system-nameplate-and-source-marks.md')
    assert 'for the favicon, the panel sidebar and the avatar' not in adr, 'ADR-0057 still puts the mark in the sidebar'
    assert '**Amended 2026-12-25 (M43, P25.10):** the panel sidebar keeps the nameplate' in adr
    assert '`mia-logo-paper.svg`' in adr and '40 px' in adr
    shell = read('panel/src/shell/app-shell.tsx')
    assert '<BrandLogo variant="plate" ground="dark" className="h-10" />' in shell, 'the sidebar no longer draws the plate at 40 px'
    logo = read('panel/src/components/brand-logo.tsx')
    assert 'plate: { dark: "/brand/mia-logo-paper.svg"' in logo, 'the dark plate is no longer mia-logo-paper.svg'


def test_plate_edge_holds_on_white():
    """J-02 re-read: on white the plate's outermost drawn part reaches >= 3:1 (an ink plate or ink rules)."""
    for name, part in (('mia-logo-dark.svg', {'data-part': 'plate'}), ('mia-logo.svg', {'data-rule': 'outer'}),
                       ('mia-logo-ink.svg', {'data-rule': 'outer'})):
        fill = paths(svg_root(name), **part)[0].get('fill')
        assert contrast(fill, '#ffffff') >= 3, f'{name}: edge {fill} on white below 3:1'
    dark = svg_root('mia-logo-dark.svg')
    vb = [float(v) for v in dark.get('viewBox').split()]
    plate_box = box(paths(dark, **{'data-part': 'plate'}))
    rule_box = box(paths(dark, **{'data-rule': 'outer'}))
    assert plate_box == (0, 0, vb[2], vb[3]) and rule_box[0] > 0 and rule_box[2] < vb[2], \
        'the ink plate reaches past the outer rule, so its outermost pixels are ink, not the paper rule'
    dark = svg_root('mia-logo-dark.svg')
    assert contrast(paths(dark, **{'data-glyph': 'M'})[0].get('fill'), paths(dark, **{'data-part': 'plate'})[0]
                    .get('fill')) >= 4.5, 'paper letters stand out on the ink plate'


def test_social_card_one_family_and_legible_caption():
    """J-03 and J-38: 1280x640, the plate and one line, one type family, caption cap >= 22.4 px (7 px at a
    400 px card), tagline tracking no tighter than the caption's, no trailing stop; PNG <= 1 MB."""
    g = glyph_set()
    assert g['family'] == 'Archivo' and set(g['sets']) == {'wordmark', 'caption', 'tagline'}, 'one family'
    root = svg_root('mia-social.svg')
    assert root.get('viewBox') == '0 0 1280 640'
    sets = {el.get('data-set') for el in paths(root) if el.get('data-glyph')}
    assert sets == {'wordmark', 'caption', 'tagline'}, sets
    cap_i = box(paths(root, **{'data-set': 'caption', 'data-glyph': 'I'}))
    assert cap_i[3] - cap_i[1] >= 22.4, f'caption cap height {cap_i[3] - cap_i[1]:.2f} px'
    tagline = [el.get('data-glyph') for el in paths(root, **{'data-set': 'tagline'})]
    assert ''.join(tagline) == 'Talktoyourappdata' and tagline[-1] != '.', f'tagline {tagline}'
    assert tracking_em(root, 'tagline') >= tracking_em(root, 'caption') - 0.001, 'tagline tracks tighter'
    size = os.path.getsize(os.path.join(REPO, BRAND, 'mia-social.png'))
    assert size <= 1_000_000, f'mia-social.png is {size} bytes'


def test_brand_names_hold_no_forbidden_word():
    """ADR-0057: titles, descriptions, IDs and file names of the brand files hold no forbidden word."""
    names = os.listdir(os.path.join(REPO, BRAND)) + os.listdir(os.path.join(REPO, BRAND, 'src'))
    texts = list(names)
    for name in names:
        if name.endswith('.svg'):
            root = svg_root(name)
            texts += [el.text or '' for el in root.iter() if el.tag in (f'{SVG_NS}title', f'{SVG_NS}desc')]
            texts += [el.get('id') or '' for el in root.iter()]
    for text in texts:
        for word in FORBIDDEN_WORDS:
            assert not re.search(rf'\b{word}s?\b', text, re.I), f'{text!r} holds the forbidden word {word}'


def test_brand_build_check_passes():
    import brand_build
    assert brand_build.problems() == [], brand_build.problems()


def test_brand_build_refuses_malformed_input():
    import copy

    import brand_build
    glyphs, tokens_json = brand_build.load()

    def refused(fn, *args, **kw):
        try:
            fn(*args, **kw)
        except brand_build.BuildError as e:
            return str(e)
        raise AssertionError(f'{fn.__name__} accepted malformed input')
    no_g = copy.deepcopy(glyphs)
    del no_g['sets']['caption']['glyphs']['G']
    assert "'G' (U+0047)" in refused(brand_build.build, no_g, tokens_json)
    assert '#123456' in refused(brand_build.colour, tokens_json, '#123456')
    assert 'U+00C9' in refused(brand_build.build, glyphs, tokens_json, caption='MOBILE INTELLIGENCE AGENT \u00c9')
    assert 'U+30EC' in refused(brand_build.build, glyphs, tokens_json, caption='MIA \u30ec\u30b7\u30d4')
    assert brand_build.colour(tokens_json, 'ink') == '#0b1220'


def test_panel_uses_the_shared_assets():
    for copy in ('panel/public/favicon.svg', 'panel/public/brand/mia-mark.svg', 'panel/public/brand/mia-logo.svg',
                 'panel/public/brand/mia-logo-dark.svg'):
        assert copy in site_check.BRAND_COPIES, f'{copy} is not a checked brand copy'
    assert site_check.BRAND_COPIES['panel/public/favicon.svg'] == f'{BRAND}/mia-favicon.svg'
    assert site_check.BRAND_COPIES['site/public/favicon.svg'] == f'{BRAND}/mia-favicon.svg'
    assert site_check.BRAND_COPIES['panel/public/brand/mia-mark.svg'] == f'{BRAND}/mia-mark.svg'
    index = read('panel/index.html')
    assert '<link rel="icon" type="image/svg+xml" href="/favicon.svg" />' in index, 'panel favicon not linked'


def test_panel_links_the_raster_favicon_and_touch_icon():
    # P25.36 (BRAND-09): browsers that skip SVG icons get the ICO frames and the 180 px touch icon
    index = read('panel/index.html')
    assert '<link rel="icon" href="/favicon.ico" sizes="16x16 24x24 32x32" />' in index, 'panel ICO not linked'
    assert '<link rel="apple-touch-icon" href="/apple-touch-icon.png" />' in index, 'panel touch icon not linked'
    for copy, source in (('panel/public/favicon.ico', 'mia-favicon.ico'),
                         ('panel/public/apple-touch-icon.png', 'apple-touch-icon.png'),
                         ('panel/public/brand/mia-logo-paper.svg', 'mia-logo-paper.svg')):
        assert site_check.BRAND_COPIES.get(copy) == f'{BRAND}/{source}', f'{copy} is not a checked brand copy'
        with open(os.path.join(REPO, copy), 'rb') as a, open(os.path.join(REPO, BRAND, source), 'rb') as b:
            assert a.read() == b.read(), f'{copy} drifted'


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
    size = re.search(r'<img src="[^"]+" alt="MIA" width="(\d+)" height="(\d+)">', head)
    vb = [float(v) for v in svg_root('mia-logo.svg').get('viewBox').split()]
    assert size and abs(int(size.group(1)) / int(size.group(2)) - vb[2] / vb[3]) < 0.01, \
        'the README logo gets the plate\'s width and height'
    # P25.04: the setup figure (docs/assets/readme/setup.svg, from REC-0) replaces readme-install.svg; the
    # README keeps showing the old file until the P25.06 swap, so both are held to the palette meanwhile
    colors = palette()
    figures = ['docs/assets/readme/setup.svg', 'docs/assets/readme/setup-dark.svg']
    if 'docs/assets/readme-install.svg' in text:
        figures.append('docs/assets/readme-install.svg')
    for rel in figures:
        anim = read(rel)
        for c in HEX.findall(anim):
            assert c.lower() in colors, f'{rel}: {c} is not a brand color'
        assert tokens()['--mia-font-mono'] in anim, f'{rel} does not use the brand monospace stack'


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


# P23.03 (ADR-0057): the one source-marks flag, its copies, and the trademark footnote.
SOURCE_MARKS = f'{BRAND}/source-marks.json'
TRADEMARKS = f'{BRAND}/trademarks.md'
CLAIM_WORDS = ('official', 'certified', 'partner', 'powered by')
SITE_FOOTER = 'site/src/components/Footer.astro'


def footnote():
    """The canonical trademark text: the one paragraph between the markers of trademarks.md."""
    m = re.search(r'<!-- footnote:start -->\n(.+?)\n<!-- footnote:end -->', read(TRADEMARKS), flags=re.S)
    assert m, f'{TRADEMARKS} has no footnote between its markers'
    text = m.group(1).strip()
    assert '\n' not in text, 'the footnote is one paragraph on one line, so every surface can carry it verbatim'
    return text


def vendor_names(text):
    """The product and company names the footnote attributes (Apple's, Google's and the others')."""
    names = set()
    for m in re.finditer(r'([A-Z][^.]*?) (?:is a trademark|are trademarks) of', text):
        for part in re.split(r',\s*|\s+and\s+', m.group(1)):
            if part.strip():
                names.add(part.strip())
    return sorted(names, key=len, reverse=True)


def claim_text_files():
    files = ['README.md']
    for top in ('site/src', 'panel/src'):
        for base, _, names in os.walk(os.path.join(REPO, top)):
            for n in names:
                if n.endswith(('.md', '.mdx', '.astro', '.ts', '.tsx')) and '.test.' not in n:
                    files.append(os.path.relpath(os.path.join(base, n), REPO))
    return files


def claim_problems(text, names, rel='text'):
    """A claim word ("official", "certified", "partner", "powered by") within three words of a vendor name. A
    Markdown link target is not visible text (an anchor slug such as `#2b-official-vendor-…`, P25.08)."""
    text = re.sub(r'\]\([^)\s]*\)', ']', text)
    words = re.findall(r"[\w'’.-]+", text)
    lowered = [w.lower().strip('.') for w in words]
    hits = []
    for name in names:
        parts = name.lower().split()
        for i in range(len(lowered) - len(parts) + 1):
            if lowered[i:i + len(parts)] != parts:
                continue
            near = ' '.join(lowered[max(0, i - 3):i]) + ' | ' + ' '.join(lowered[i + len(parts):i + len(parts) + 3])
            for claim in CLAIM_WORDS:
                if re.search(rf'\b{claim}\b', near):
                    hits.append(f'{rel}: "{claim}" next to {name}')
    return hits


def test_source_marks_flag_and_footnote():
    import json
    import brand_build
    # the flag: exactly one key "mode", "logos" or "text"; the validator refuses everything else
    assert brand_build.marks_problems() == [], brand_build.marks_problems()
    assert brand_build.marks_flag_problems(read(SOURCE_MARKS)) == []
    assert json.loads(read(SOURCE_MARKS)) in ({'mode': 'logos'}, {'mode': 'text'})
    for bad in ('{"mode": "Logos"}', '{}', '{"mode": "text", "extra": 1}', '{"mode": ', '["logos"]',
                '{"mode": true}'):
        assert brand_build.marks_flag_problems(bad), f'the flag validator accepted {bad!r}'
    assert brand_build.main(['marks', '--check']) == 0
    # the copies: panel and site read byte-identical copies, held by the brand drift check
    for copy in ('panel/src/sources/source-marks.json', 'site/src/data/source-marks.json'):
        assert site_check.BRAND_COPIES.get(copy) == SOURCE_MARKS, f'{copy} is not a checked copy of the flag'
        assert read(copy) == read(SOURCE_MARKS), f'{copy} differs from {SOURCE_MARKS}'
    # the footnote: verbatim at the end of the README, in the site footer and in NOTICE
    text = footnote()
    assert 'App Store and Apple Ads are trademarks of Apple Inc., registered in the U.S. and other countries ' \
           'and regions.' in text, "Apple's own formula is missing"
    assert 'trademarks of Google LLC' in text, 'the notice naming Google LLC is missing'
    assert 'not affiliated with, endorsed by, or sponsored by' in text
    readme = read('README.md')
    section = readme.rsplit('\n## ', 1)[-1]
    assert section.startswith('Trademarks\n'), 'README does not end with a Trademarks section'
    assert section.rstrip().endswith(text), 'the README Trademarks section does not end with the footnote'
    assert text in read(SITE_FOOTER), 'the site footer does not carry the footnote'
    assert re.search(r'components:\s*{[^}]*Footer:\s*"\./src/components/Footer\.astro"', read('site/astro.config.mjs')), \
        'the site footer override is not registered'
    assert not re.search(r'(?:src|href)=["\'](?:https?:)?//', read(SITE_FOOTER)), 'the footer loads a third-party asset'
    assert text in read('NOTICE'), 'NOTICE does not carry the footnote'
    # no ™ or ® after a product name, and no claim word next to a vendor name
    names = vendor_names(text)
    assert {'App Store', 'Apple Ads', 'Google Ads', 'Google Play', 'Meta', 'GitHub', 'RevenueCat'} <= set(names)
    found = []
    for rel in claim_text_files():
        body = read(rel)
        for name in names:
            if re.search(re.escape(name) + r'\s*[™®]|' + re.escape(name) + r'\s*&(?:trade|reg);', body):
                found.append(f'{rel}: ™ or ® after {name}')
        found += claim_problems(body, names, rel)
    assert found == [], found
    # the scanner catches what it looks for
    assert claim_problems('MIA is an official Google Ads tool', names)
    assert claim_problems('works as a RevenueCat partner today', names)
    assert claim_problems('powered by GitHub', names)
    assert not claim_problems('the official docs say that, and much later on, after more words, Google Ads', names)
    assert not claim_problems('[side by side](https://e.example/a.md#2b-official-vendor-mcp) (Google Ads, Meta)', names)
    assert claim_problems('[the official Google Ads tool](https://e.example/a.md)', names)



SITE_GRID = 'site/src/data/source-grid.json'
SITE_GRID_COMPONENT = 'site/src/components/SourceGrid.astro'


def panel_registry():
    """{provider id: (kind, file or None)} of the panel's mark registry (provider-marks.ts)."""
    text = read('panel/src/sources/provider-marks.ts')
    body = text[text.index('export const PROVIDER_MARKS'):text.index('\n};', text.index('export const PROVIDER_MARKS'))]
    parts = re.split(r'^  (\w+): \{', body, flags=re.M)
    out = {}
    for pid, chunk in zip(parts[1::2], parts[2::2]):
        kind = re.search(r'kind: "(\w+)"', chunk).group(1)
        file = re.search(r'file: "([^"]+)"', chunk)
        out[pid] = (kind, file.group(1) if file else None)
    return out


def test_site_source_grid_follows_the_flag():
    """P23.03 review r1: the site's Sources section is one tile per source and reads the flag copy, so text
    mode turns every tile into a text tile and logos mode shows the vendor files; Apple is always text."""
    import json
    registry = panel_registry()
    assert len(registry) == 18 and registry['apple_ads'] == ('text', None), registry
    index = read('site/src/content/docs/index.mdx')
    sources = index.split('\n## Sources\n', 1)[1].split('\n## ', 1)[0]
    assert '<SourceGrid' in sources and '<Card ' not in sources, 'the Sources section is not the per-source grid'
    assert re.search(r'^import SourceGrid from "\.\./\.\./components/SourceGrid\.astro";$', index, re.M)
    component = read(SITE_GRID_COMPONENT)
    assert '../data/source-marks.json' in component and '../data/source-grid.json' in component, \
        'the site grid does not read the flag copy and its grid file'
    assert not re.search(r'(?:src|href)=["\'](?:https?:)?//', component), 'the grid loads a third-party asset'
    grid = json.loads(read(SITE_GRID))
    entries = [e for c in grid['categories'] for e in c['sources']]
    ids = [e['id'] for e in entries]
    assert len(ids) == len(set(ids)) and {'app_store_connect', 'apple_ads'} <= set(ids), ids
    # P23.07: every source of the panel registry is a tile, ECB and GitHub included, and no source is left as
    # plain text under the grid, where neither the flag nor site:check reaches it
    assert sorted(ids) == sorted(registry), f'{SITE_GRID} misses {sorted(set(registry) - set(ids))}'
    after = sources.split('<SourceGrid', 1)[1]
    for name in ('ECB', 'GitHub'):
        assert name not in after, f'the Sources section names {name} as plain text outside the grid'
    for e in entries:
        kind, file = registry[e['id']]
        assert e.get('file') == file, f'{SITE_GRID}: {e["id"]} file {e.get("file")!r}, the panel registry has {file!r}'
        if file:
            assert os.path.isfile(os.path.join(REPO, 'panel/src/sources/marks', file))
    # the built page check of site:check
    soon = {e['id'] for e in entries if e.get('soon')}
    assert soon == {'meta_ads', 'tiktok_ads', 'adapty', 'bigquery_bridge'}, soon  # P25.23: not connectable yet

    def page(tiles, tag=True):
        return ''.join(f'<li class="mia-source" data-source="{i}" data-tile="{t}"'
                       + (' data-soon="true"><span class="mia-source-soon">soon</span>' if i in soon and tag else '>')
                       + '</li>' for i, t in tiles)
    vendor = [e['id'] for e in entries if e.get('file')]
    text_ids = [e['id'] for e in entries if not e.get('file')]
    logos = page([(i, 'logo') for i in vendor] + [(i, 'text') for i in text_ids])
    text = page([(i, 'text') for i in ids])
    assert site_check.source_grid_problems(logos, 'logos', grid) == []
    assert site_check.source_grid_problems(text, 'text', grid) == []
    assert site_check.source_grid_problems(logos, 'text', grid), 'a logo tile passed in text mode'
    assert site_check.source_grid_problems(text, 'logos', grid), 'logos mode showed no vendor file'
    apple = page([(i, 'logo') for i in vendor + ['apple_ads']] + [(i, 'text') for i in text_ids if i != 'apple_ads'])
    assert site_check.source_grid_problems(apple, 'logos', grid), 'an Apple logo tile passed'
    assert site_check.source_grid_problems(page([(i, 'text') for i in ids[1:]]), 'text', grid), 'a missing tile passed'
    assert site_check.source_grid_problems('', 'logos', grid), 'a page without the grid passed'
    untagged = page([(i, 'text') for i in ids], tag=False)
    assert any('soon' in p for p in site_check.source_grid_problems(untagged, 'text', grid)), 'a soon source untagged'
    stray = text.replace(f'data-source="{ids[0]}" data-tile="text">',
                         f'data-source="{ids[0]}" data-tile="text" data-soon="true"><span>soon</span>', 1)
    if ids[0] not in soon:
        assert any('soon' in p for p in site_check.source_grid_problems(stray, 'text', grid)), 'a stray soon tag'
    assert 'source_grid_problems(' in read('infra/scripts/site_check.py').split('def main')[1], \
        'site:check does not check the built grid'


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
