#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Builds the MIA nameplate files in docs/assets/brand/ (P23.01, ADR-0057). Stdlib only.

Every logo file is composed from the outlined glyphs in docs/assets/brand/src/glyphs.json (Archivo, SIL OFL 1.1,
outlined once by brand_glyphs.py) and the colours of docs/assets/brand/tokens.json (P23.02). The geometry keeps
the proportions of the owner-approved draft (docs/research/public-readiness-2026-12/logo-v3/README.md), in units
of the letters' cap height (100): two rules of 5.3, 4.4 apart, 15 of side and 13 of top and bottom padding inside
the inner rule, 7.5 between a stem and a stop and 6 between the second stop and the A, the caption at 14 cap
height 9.4 below the letters' baseline and justified to their width, and a margin of one rule gap outside the
outer rule (the dark file's ink plate fills it). Colour is the owner's pick of 2026-12-21:
all bone (paper on ink, or ink on a light ground); no logo file holds brass.

The files hold absolute path commands only, one data-glyph per glyph path, role="img", the title
"MIA (Mobile Intelligence Agent)" and the SPDX comment. The builder refuses a glyph missing from glyphs.json, a
colour that is not in the token set and a requested character outside the glyph set, each named.

Run: python3 brand_build.py                write the SVG files
     python3 brand_build.py --check        rebuild in memory, fail on any difference (and check the PNG renders)
     python3 brand_build.py marks --check  validate the source-marks flag (P23.03): docs/assets/brand/source-marks.json
                                           is exactly {"mode": "logos"} or {"mode": "text"}; site:check holds its copies
     python3 brand_build.py tokens-table   print the colour tables of docs/product/brand.md (P23.04) from tokens.json
The PNG renders (mia-avatar.png, mia-social.png) come from panel/scripts/brand-png.mjs (Chromium)."""
import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
BRAND = 'docs/assets/brand'
GLYPHS = f'{BRAND}/src/glyphs.json'
TOKENS = f'{BRAND}/tokens.json'
TITLE = 'MIA (Mobile Intelligence Agent)'
SPDX = '<!-- SPDX-License-Identifier: AGPL-3.0-only -->'
SOURCE_NOTE = ('<!-- Lettering outlined from Archivo (Omnibus-Type), SIL Open Font License 1.1 (see NOTICE). '
               'Built by infra/scripts/brand_build.py; do not edit by hand. -->')

# The plate, in units of the letters' cap height (100); the owner-approved draft's proportions.
CAP = 100.0
RULE = 5.3
RULE_GAP = 4.4
PAD_X = 15.0
PAD_Y = 13.0
STEM_STOP = 7.5
STOP_A = 6.0
CAPTION_CAP = 14.0
CAPTION_DROP = 9.4
# Every plate file has a clear margin of one rule gap around the outer rule; the dark file fills it with its
# ink plate, so the plate's outermost pixels are ink and hold >= 3:1 on white grounds too (J-02).
BLEED = RULE_GAP
WORDMARK = 'M.I.A'
CAPTION = 'MOBILE INTELLIGENCE AGENT'
# The square mark on its 64-unit grid: both rules 4 units, 4 apart, so each is one pixel at 16 px.
GRID = 64
MARK_RULE = 4
# The avatar: the mark drawing scaled into the circle inscribed in the square, margin >= 4 % of the side.
AVATAR_SCALE = 0.625
AVATAR_OFFSET = (GRID - GRID * AVATAR_SCALE) / 2
# The social card: 1280 x 640, the plate and one line.
SOCIAL_W, SOCIAL_H = 1280, 640
SOCIAL_PLATE_SCALE = 1.7
TAGLINE = 'Talk to your app data'  # J-38: no trailing stop after the line
TAGLINE_CAP = 40.0
SOCIAL_GAP = 64.0
PNGS = {'mia-avatar.png': (460, 460), 'mia-social.png': (SOCIAL_W, SOCIAL_H)}
PNG_MAX_BYTES = 1_000_000


class BuildError(ValueError):
    """Malformed input: a missing glyph, a colour outside the token set, a character outside the glyph set."""


def num(v):
    s = f'{round(v, 2):.2f}'.rstrip('0').rstrip('.')
    return '0' if s in ('-0', '') else s


def load(root=REPO):
    with open(os.path.join(root, GLYPHS), encoding='utf-8') as f:
        glyphs = json.load(f)
    with open(os.path.join(root, TOKENS), encoding='utf-8') as f:
        tokens = json.load(f)
    return glyphs, tokens


def token_hexes(tokens):
    return {v.lower() for group in ('primitive', 'light', 'dark') for v in tokens.get(group, {}).values()}


def colour(tokens, value):
    """A token name or a hex; refuses any colour that is not in the token set."""
    hexv = tokens.get('primitive', {}).get(value, value)
    if not isinstance(hexv, str) or hexv.lower() not in token_hexes(tokens):
        raise BuildError(f'colour {value} is not in the token set ({TOKENS})')
    return hexv.lower()


def glyph(glyphs, set_name, ch):
    entry = glyphs.get('sets', {}).get(set_name, {}).get('glyphs', {}).get(ch)
    if entry is None:
        raise BuildError(f'glyph {ch!r} (U+{ord(ch):04X}) is missing from the {set_name} set of {GLYPHS}')
    return entry


COMMAND = re.compile(r'([MLHVQCZmlhvqcz])([^MLHVQCZmlhvqczAa]*)')


def transform(d, a, dx, b, dy):
    """Maps an absolute path (M L H V Q C Z) through x' = a*x + dx, y' = b*y + dy; refuses relative commands."""
    if re.search(r'[a-zA]', d.replace('e-', '')):
        raise BuildError(f'path holds a relative or arc command: {d[:40]}')
    out = []
    for cmd, args in COMMAND.findall(d):
        vals = [float(v) for v in re.findall(r'-?\d*\.?\d+(?:e-?\d+)?', args)]
        if cmd == 'H':
            out.append('H' + ' '.join(num(a * v + dx) for v in vals))
        elif cmd == 'V':
            out.append('V' + ' '.join(num(b * v + dy) for v in vals))
        elif cmd == 'Z':
            out.append('Z')
        else:
            pts = [f'{num(a * vals[i] + dx)} {num(b * vals[i + 1] + dy)}' for i in range(0, len(vals), 2)]
            out.append(cmd + ' '.join(pts))
    return ''.join(out)


def compose(part, scale, ox, oy):
    """A part (attrs, d, affine or None) moved by scale and offset into the final file."""
    attrs, d, aff = part
    if aff is None:
        aff = (1.0, 0.0, 1.0, 0.0)
    a, dx, b, dy = aff
    return attrs, transform(d, scale * a, scale * dx + ox, scale * b, scale * dy + oy)


def frame(x0, y0, x1, y1, t):
    """A rule of thickness t along the inside of the rectangle (x0, y0)-(x1, y1), as an even-odd path."""
    return (f'M{num(x0)} {num(y0)}H{num(x1)}V{num(y1)}H{num(x0)}Z'
            f'M{num(x0 + t)} {num(y0 + t)}H{num(x1 - t)}V{num(y1 - t)}H{num(x0 + t)}Z')


def check_text(glyphs, set_name, text):
    for ch in text:
        if ch != ' ':
            glyph(glyphs, set_name, ch)
        elif ' ' not in glyphs.get('sets', {}).get(set_name, {}).get('glyphs', {}):
            glyph(glyphs, set_name, ch)


def line(glyphs, set_name, text, cap, gaps=None, width=None, tracking_em=None):
    """Glyph parts for one line in its own units: ink starts at x 0, baseline at y 0 (y down).

    gaps: fixed ink-to-ink gaps between glyphs (the wordmark); width: justify the line's ink to this width
    (the caption); tracking_em: a fixed tracking in em (the tagline). Returns (parts, ink width, tracking em)."""
    check_text(glyphs, set_name, text)
    s = cap / glyphs['capHeight']
    em = glyphs['unitsPerEm']
    entries = [glyph(glyphs, set_name, ch) for ch in text]
    parts = []
    if gaps is not None:
        x = 0.0
        for i, (ch, g) in enumerate(zip(text, entries)):
            box = g['box']
            parts.append(({'data-set': set_name, 'data-glyph': ch}, g['d'], (s, x - box[0] * s, -s, 0.0)))
            x += (box[2] - box[0]) * s + (gaps[i] if i < len(gaps) else 0.0)
        return parts, x, None
    first, last = entries[0]['box'], entries[-1]['box']
    advances = sum(g['advance'] for g in entries[:-1]) * s
    natural = advances + last[2] * s - first[0] * s
    track = (width - natural) / (len(text) - 1) if width is not None else tracking_em * em * s
    x = -first[0] * s
    for ch, g in zip(text, entries):
        if g.get('d'):
            parts.append(({'data-set': set_name, 'data-glyph': ch}, g['d'], (s, x, -s, 0.0)))
        x += g['advance'] * s + track
    ink = natural + track * (len(text) - 1)
    return parts, ink, track / (em * s)


def shift(parts, ox, oy):
    return [(attrs, d, (a, dx + ox, b, dy + oy)) for attrs, d, (a, dx, b, dy) in parts]


def plate(glyphs, caption=CAPTION):
    """The nameplate in cap-height units, with its margin: (width, height, rule parts, letter parts, caption
    tracking in em)."""
    gaps = [STEM_STOP, STEM_STOP, STEM_STOP, STOP_A]
    letters, width, _ = line(glyphs, 'wordmark', WORDMARK, CAP, gaps=gaps)
    inset = 2 * RULE + RULE_GAP
    left, top = inset + PAD_X, inset + PAD_Y
    baseline = top + CAP
    cap_base = baseline + CAPTION_DROP + CAPTION_CAP
    words, _, track_em = line(glyphs, 'caption', caption, CAPTION_CAP, width=width)
    w, h = width + 2 * left, cap_base + PAD_Y + inset
    b, g = BLEED, BLEED + RULE + RULE_GAP
    rules = [({'data-rule': 'outer'}, frame(b, b, w + b, h + b, RULE), None),
             ({'data-rule': 'inner'}, frame(g, g, w + 2 * b - g, h + 2 * b - g, RULE), None)]
    text = shift(letters, left + b, baseline + b) + shift(words, left + b, cap_base + b)
    return w + 2 * b, h + 2 * b, rules, text, track_em


def mark_parts(glyphs):
    m = glyphs.get('mark', {}).get('M')
    if not m:
        raise BuildError(f"glyph 'M' (U+004D) is missing from the mark of {GLYPHS}")
    g = GRID
    return [({'data-rule': 'outer'}, frame(0, 0, g, g, MARK_RULE), None),
            ({'data-rule': 'inner'}, frame(2 * MARK_RULE, 2 * MARK_RULE, g - 2 * MARK_RULE, g - 2 * MARK_RULE,
                                           MARK_RULE), None),
            ({'data-set': 'mark', 'data-glyph': 'M'}, m, None)]


def svg(width, height, body):
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{num(width)}" height="{num(height)}" '
            f'viewBox="0 0 {num(width)} {num(height)}" role="img" aria-labelledby="t">')
    lines = [head, SPDX, SOURCE_NOTE, f'<title id="t">{TITLE}</title>']
    for attrs, d, fill in body:
        extra = ''.join(f' {k}="{v}"' for k, v in attrs.items())
        rule = ' fill-rule="evenodd"' if 'data-rule' in attrs else ''
        lines.append(f'<path{extra} fill="{fill}"{rule} d="{d}"/>')
    lines.append('</svg>')
    return '\n'.join(lines) + '\n'


def paint(parts, fill, scale=1.0, ox=0.0, oy=0.0):
    return [(*compose(p, scale, ox, oy), fill) for p in parts]


def build(glyphs, tokens, caption=CAPTION, tagline=TAGLINE):
    """Every nameplate SVG file name -> its text."""
    ink, paper = colour(tokens, 'ink'), colour(tokens, 'paper')
    w, h, rules, letters, track_em = plate(glyphs, caption)
    ground = ({'data-part': 'plate'}, f'M0 0H{num(w)}V{num(h)}H0Z', None)
    files = {}
    files['mia-logo-dark.svg'] = svg(w, h, paint([ground], ink) + paint(rules + letters, paper))
    files['mia-logo.svg'] = svg(w, h, paint(rules + letters, ink))
    files['mia-logo-ink.svg'] = svg(w, h, paint(rules + letters, ink))
    files['mia-logo-paper.svg'] = svg(w, h, paint(rules + letters, paper))
    mark = mark_parts(glyphs)
    square = ({'data-part': 'ground'}, f'M0 0H{GRID}V{GRID}H0Z', None)
    files['mia-mark.svg'] = svg(GRID, GRID, paint([square], ink) + paint(mark, paper))
    files['mia-favicon.svg'] = files['mia-mark.svg']
    r = GRID / 2
    # the ink disc is the avatar's ground (an arc path, so it is written as is, not transformed)
    disc = f'M0 {num(r)}A{num(r)} {num(r)} 0 0 1 {GRID} {num(r)}A{num(r)} {num(r)} 0 0 1 0 {num(r)}Z'
    avatar = paint(mark, paper, AVATAR_SCALE, AVATAR_OFFSET, AVATAR_OFFSET)
    files['mia-avatar.svg'] = svg(GRID, GRID, [({'data-part': 'ground'}, disc, ink)] + avatar)
    # Social card: the plate and the one line, centred; the tagline tracks no tighter than the caption (J-38).
    check_text(glyphs, 'tagline', tagline)
    words, tw, _ = line(glyphs, 'tagline', tagline, TAGLINE_CAP, tracking_em=track_em)
    k = SOCIAL_PLATE_SCALE
    block = h * k + SOCIAL_GAP + TAGLINE_CAP
    top = (SOCIAL_H - block) / 2
    px = (SOCIAL_W - w * k) / 2
    tagline_parts = shift(words, (SOCIAL_W - tw) / 2, top + h * k + SOCIAL_GAP + TAGLINE_CAP)
    card = ({'data-part': 'ground'}, f'M0 0H{SOCIAL_W}V{SOCIAL_H}H0Z', None)
    files['mia-social.svg'] = svg(SOCIAL_W, SOCIAL_H, paint([card], ink) + paint([ground], ink, k, px, top)
                                  + paint(rules + letters, paper, k, px, top) + paint(tagline_parts, paper))
    return files


def png_size(path):
    with open(path, 'rb') as f:
        head = f.read(24)
    if head[:8] != b'\x89PNG\r\n\x1a\n' or head[12:16] != b'IHDR':
        return None
    return struct.unpack('>II', head[16:24])


def problems(root=REPO):
    out = []
    for name, text in build(*load(root)).items():
        path = os.path.join(root, BRAND, name)
        if not os.path.isfile(path):
            out.append(f'{BRAND}/{name}: missing (run infra/scripts/brand_build.py)')
        elif open(path, encoding='utf-8').read() != text:
            out.append(f'{BRAND}/{name}: differs from the build (run infra/scripts/brand_build.py)')
    for name, size in PNGS.items():
        path = os.path.join(root, BRAND, name)
        if not os.path.isfile(path):
            out.append(f'{BRAND}/{name}: missing (run panel/scripts/brand-png.mjs)')
        elif png_size(path) != size:
            out.append(f'{BRAND}/{name}: is {png_size(path)}, not {size}')
        elif os.path.getsize(path) > PNG_MAX_BYTES:
            out.append(f'{BRAND}/{name}: larger than 1 MB')
    return out


SOURCE_MARKS = f'{BRAND}/source-marks.json'
SOURCE_MARKS_MODES = ('logos', 'text')


def marks_flag_problems(text):
    """Problems of a source-marks flag file's text: exactly one key "mode", whose value is "logos" or "text"."""
    try:
        data = json.loads(text)
    except ValueError as e:
        return [f'{SOURCE_MARKS}: not valid JSON ({e})']
    if not isinstance(data, dict):
        return [f'{SOURCE_MARKS}: not a JSON object']
    if sorted(data) != ['mode']:
        return [f'{SOURCE_MARKS}: needs exactly one key "mode", has {sorted(data)}']
    if data['mode'] not in SOURCE_MARKS_MODES:
        return [f'{SOURCE_MARKS}: mode is {data["mode"]!r}, not "logos" or "text"']
    return []


def marks_problems(root=REPO):
    path = os.path.join(root, SOURCE_MARKS)
    if not os.path.isfile(path):
        return [f'{SOURCE_MARKS}: missing']
    with open(path, encoding='utf-8') as f:
        return marks_flag_problems(f.read())


def colour_table(tokens):
    """The colour section of docs/product/brand.md (P23.04), generated from tokens.json."""
    out = ['| Primitive | Hex |', '|---|---|']
    out += [f'| `{k}` | `{v}` |' for k, v in tokens['primitive'].items()]
    out += ['', '| Role | Light | Dark |', '|---|---|---|']
    roles = list(tokens['light']) + [k for k in tokens['dark'] if k not in tokens['light']]
    for k in roles:
        light, dark = tokens['light'].get(k), tokens['dark'].get(k)
        out.append(f"| `{k}` | {f'`{light}`' if light else '—'} | {f'`{dark}`' if dark else '—'} |")
    return '\n'.join(out) + '\n'


def main(argv):
    if argv[:1] == ['tokens-table']:
        print(colour_table(load()[1]), end='')
        return 0
    if argv[:1] == ['marks']:
        if argv[1:] != ['--check']:
            print('usage: brand_build.py marks --check', file=sys.stderr)
            return 2
        found = marks_problems()
        for p in found:
            print(p)
        print('brand_build marks: ' + ('FAIL' if found else 'PASS'))
        return 1 if found else 0
    if '--check' in argv:
        found = problems()
        for p in found:
            print(p)
        print('brand_build: ' + ('FAIL' if found else 'PASS'))
        return 1 if found else 0
    for name, text in build(*load()).items():
        with open(os.path.join(REPO, BRAND, name), 'w', encoding='utf-8') as f:
            f.write(text)
        print(f'wrote {BRAND}/{name}')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except BuildError as e:
        print(f'brand_build: {e}', file=sys.stderr)
        sys.exit(1)
