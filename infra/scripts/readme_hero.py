#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The README hero (P25.03, ADR-0061, ADR-0057): desktop and phone animated SVGs, dark and light.

Reads docs/assets/readme/hero.json (copy), the transcript it names (REC-1: every line and number must be in it),
site/src/data/source-grid.json (the README's source groups and names), the flag docs/assets/brand/source-marks.json
(`logos`: a source with a vendor file shows that file, byte for byte, on a paper tile; `text`: every source is a
text tile), the vendor files in panel/src/sources/marks/, the nameplate files and docs/assets/brand/tokens.json.
Writes docs/assets/readme/hero-{dark,light}.svg and hero-phone-{dark,light}.svg; media.py --rebuild hero writes
the static siblings (media.static_of: the reduced-motion block applied, which is frame 0).

Rules (hero design, J-05…J-10, J-39):
  * frame 0 is the complete still: every default style is the complete frame. The loop holds it for HOLD
    seconds, fades the answer out as one group, plays one pulse per sql_query of the transcript, then the rows
    one at a time, and rests on the complete frame until the loop ends, so t = T equals t = 0;
  * at most two things change at once; no scan ring; the nameplate never moves;
  * vendor marks are the delivered files nested verbatim (only an XML declaration dropped), never inside an
    animated, transformed, faded or filtered element, never larger than the nameplate; Apple sources are text
    tiles; a PNG-only vendor file (TikTok) is a text tile too, because the hero carries no raster;
  * every text run has 15 % width headroom over DejaVu Sans (Bold for weight >= 600; a character DejaVu lacks
    counts one em); every label renders at >= 11 CSS px (desktop at 838 px, phone at 324 px); <= 120 KB a file.

Usage: readme_hero.py                  write the four files (media.py --rebuild hero also writes the stills)
       readme_hero.py --check          exit 1 when a file differs from a fresh build or breaks a rule here
       readme_hero.py --engines DIR    Chromium, Firefox and WebKit frames at t = 0 against the static siblings
                                       (node, Playwright from panel/; MIA_WEBKIT_PRELOAD for missing WebKit libs)
"""
import argparse
import html
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))

HERO_JSON = 'docs/assets/readme/hero.json'
GRID = 'site/src/data/source-grid.json'
FLAG = 'docs/assets/brand/source-marks.json'
TOKENS = 'docs/assets/brand/tokens.json'
MARKS = 'panel/src/sources/marks'
NAMEPLATE = {'dark': 'docs/assets/brand/mia-logo-dark.svg', 'light': 'docs/assets/brand/mia-logo.svg'}
OUT = 'docs/assets/readme'
FILES = {'dark': f'{OUT}/hero-dark.svg', 'light': f'{OUT}/hero-light.svg',
         'phone-dark': f'{OUT}/hero-phone-dark.svg', 'phone-light': f'{OUT}/hero-phone-light.svg'}
GENERATOR = 'python3 infra/scripts/readme_hero.py'


def readme_categories(grid):
    """The README's source groups: the site grid's categories without the `site_only` ones (P23.07: the
    landing also tiles ECB exchange rates and GitHub, which the README media show as built-ins or not at all)."""
    return [c for c in grid['categories'] if not c.get('site_only')]
CX0_MCP = 664  # desktop: the left edge of the agent card, where the MCP channel ends

MAX_BYTES = 120 * 1024
MIN_CSS_PX = 11.0
DISPLAY = {'desktop': 838, 'phone': 324}
HEADROOM = 0.15
APPLE = {'app_store_connect', 'apple_ads'}
# the panel registry's short forms (panel/src/sources/provider-marks.ts) for text tiles
SHORT = {'google_ads': 'GA', 'meta_ads': 'MA', 'apple_ads': 'AA', 'tiktok_ads': 'TT', 'revenuecat': 'RC',
         'adapty': 'AP', 'superwall': 'SW', 'app_store_connect': 'AS', 'google_play': 'GP', 'ga4': 'G4',
         'bigquery_bridge': 'BQ', 'admob': 'AM', 'applovin_max': 'AL', 'appsflyer': 'AF', 'adjust': 'AD',
         'tenjin': 'TJ'}
FILL_TILE = {'applovin_max', 'superwall'}  # files with their own clear space fill the tile (provider-marks.ts)

# timeline (seconds); every animation lasts T with no delay
T = 18.0
HOLD = 3.0              # frame 0 holds the complete still
OUT_T = (3.0, 0.4)      # the answer fades out as one group
REQ = (3.5, 0.5)        # request pulse: card -> MIA
READ0, READ_STEP, PULSE, FADE = 4.1, 0.8, 0.6, 0.3
ROW_STEP = 0.35         # the evidence rows fade in one after another once the reads are back
FIND_T = 8.3
CLOSE_T = 8.8

DJ = {False: '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
      True: '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'}
SANS = 'ui-sans-serif,system-ui,-apple-system,&quot;Segoe UI&quot;,Roboto,&quot;Helvetica Neue&quot;,Arial,sans-serif'

GLYPHS = {  # MIA-drawn pictograms, 24 box, stroke only, each a different shape (J-39)
    'revenue': '<circle cx="12" cy="12" r="8.5"/><path d="M14.8 8.6c-.7-.9-1.7-1.3-2.9-1.3-1.6 0-2.8.8-2.8 2.1 '
               '0 3 5.9 1.6 5.9 4.8 0 1.4-1.3 2.3-3 2.3-1.3 0-2.5-.5-3.2-1.4M12 5.6v1.7M12 16.6v1.8"/>',
    'trials': '<rect x="4" y="5.5" width="16" height="14" rx="2"/><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4"/>'
              '<path d="M9 14.5l2 2 4-4"/>',
    'convert': '<path d="M4 7h12l-3-3M20 17H8l3 3"/>',
    'refund': '<path d="M9 5L4.5 9.5 9 14"/><path d="M4.5 9.5H14a5.5 5.5 0 0 1 0 11h-3"/>',
    'market': '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.6 2.4 3.6 5.3 3.6 8.5s-1 6.1-3.6 '
              '8.5M12 3.5c-2.6 2.4-3.6 5.3-3.6 8.5s1 6.1 3.6 8.5"/>',
    'memory': '<rect x="5" y="3.5" width="14" height="17" rx="2"/><path d="M8.5 8.5h7M8.5 12h7M8.5 15.5h4"/>',
    'fx': '<path d="M5 9h13M15 6l3 3-3 3"/><path d="M19 15H6M9 12l-3 3 3 3"/>',
    'install': '<path d="M12 4v10M8 10.5l4 4 4-4"/><path d="M5 16.5v3h14v-3"/>',
    'release': '<path d="M4 12.5V5h7.5l8 8-7.5 7.5z"/><circle cx="8.5" cy="9" r="1.5"/>',
    'code': '<path d="M8.5 7.5L4 12l4.5 4.5M15.5 7.5L20 12l-4.5 4.5M13.5 5l-3 14"/>',
}

_fonts = {}


def _font(size, bold):
    from PIL import ImageFont
    k = (size, bold)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(DJ[bold], size)
    return _fonts[k]


def measure(s, size, bold=False, ls=0.0):
    """DejaVu Sans width of `s` at `size` px; a character DejaVu has no glyph for (CJK and beyond) counts one em."""
    wide = sum(1 for c in s if ord(c) >= 0x2E80)
    rest = ''.join(c for c in s if ord(c) < 0x2E80)
    return (_font(size, bold).getlength(rest) if rest else 0) + wide * size + ls * max(0, len(s) - 1)


def fits(width, box):
    """A run fits its box with HEADROOM to spare (the wide-font case)."""
    return width * (1 + HEADROOM) <= box + 1e-6


def esc(s):
    return html.escape(s, quote=True)


def wrap(text, size, bold, box, ls=0.0):
    """Balanced wrap: the fewest lines that fit `box` with headroom, then the smallest longest line."""
    words = text.split(' ')
    n = len(words)
    for lines in range(1, n + 1):
        best = None

        def rec(i, left, acc):
            nonlocal best
            if left == 1:
                w = measure(' '.join(words[i:]), size, bold, ls)
                if fits(w, box):
                    cand = acc + [(i, n)]
                    worst = max(measure(' '.join(words[a:b]), size, bold, ls) for a, b in cand)
                    if best is None or worst < best[0]:
                        best = (worst, cand)
                return
            for j in range(i + 1, n - left + 2):
                if not fits(measure(' '.join(words[i:j]), size, bold, ls), box):
                    break
                rec(j, left - 1, acc + [(i, j)])
        rec(0, lines, [])
        if best:
            return [' '.join(words[a:b]) for a, b in best[1]]
    raise SystemExit(f'readme_hero: cannot wrap {text!r} into {box:.0f} px at {size} px')


# ------------------------------------------------------------------------------------------------ inputs
def _read(root, rel):
    with open(os.path.join(root, rel), encoding='utf-8') as f:
        return f.read()


def _base(root, rel):
    return root if os.path.exists(os.path.join(root, rel)) else REPO


def load(root=REPO, mode=None):
    """The build inputs: copy, transcript text, groups, flag mode, tokens, vendor files and nameplates."""
    copy = json.loads(_read(_base(root, HERO_JSON), HERO_JSON))
    tr = json.loads(_read(_base(root, copy['transcript']), copy['transcript']))
    said = ' '.join(str(v) for s in tr.get('steps', []) for v in s.values() if isinstance(v, str))
    said += ' ' + ' '.join(str(tr.get(k, '')) for k in ('client', 'data'))
    grid = json.loads(_read(_base(root, GRID), GRID))
    flag = json.loads(_read(_base(root, FLAG), FLAG))['mode'] if mode is None else mode
    if flag not in ('logos', 'text'):
        raise SystemExit(f'readme_hero: flag mode {flag!r} is neither logos nor text')
    tokens = json.loads(_read(_base(root, TOKENS), TOKENS))
    marks = {}
    for cat in readme_categories(grid):
        for s in cat['sources']:
            f = s.get('file')
            if f and f.endswith('.svg') and s['id'] not in APPLE:
                marks[s['id']] = delivered(_read(_base(root, f'{MARKS}/{f}'), f'{MARKS}/{f}'))
    plates = {k: _read(_base(root, v), v) for k, v in NAMEPLATE.items()}
    problems = copy_source_problems(copy, said)
    if problems:
        raise SystemExit('readme_hero: ' + '; '.join(problems))
    queries = [s for s in tr.get('steps', []) if s.get('kind') == 'tool' and s.get('name') == 'sql_query']
    reads = len(queries)
    fx_reads = {k for k, q in enumerate(queries) if 'fx_rates' in q.get('args', '')}
    known = {s['id'] for cat in readme_categories(grid) for s in cat['sources']}
    read = copy['read_sources']
    for r in read:
        if r['id'] not in known:
            raise SystemExit(f'readme_hero: read source {r["id"]!r} is not one of the README\'s sources')
        for table in r.get('tables', []):
            if not any(table in q.get('args', '') for q in queries):
                raise SystemExit(f'readme_hero: read source {r["id"]!r} names table {table!r}, which no '
                                 'sql_query of the transcript reads')
    # each read pulse leaves from the source whose table the query reads (the first read source by default)
    read_from = [next((r['id'] for r in read if any(t in q.get('args', '') for t in r.get('tables', []))),
                      read[0]['id']) for q in queries] or [read[0]['id']]
    return {'copy': copy, 'said': said, 'reads': max(1, reads), 'fx_reads': fx_reads, 'read_from': read_from,
            'read_ids': [r['id'] for r in read], 'grid': grid, 'mode': flag, 'tokens': tokens,
            'marks': marks,
            'plates': plates}


def delivered(text):
    """A vendor file as nested in the hero: the delivered bytes without an XML declaration."""
    return re.sub(r'^\s*<\?xml[^>]*\?>\s*', '', text).strip()


RATE_LIMIT = 'only events with an exchange rate'
NUM = re.compile(r'\d[\d,.]*\d|\d')
MARKUP = re.compile(r'\*\*|`')


def copy_source_problems(copy, said):
    """Lines and numbers of the hero that the transcript does not hold (J-05: only REC-1's lines)."""
    out = []
    # the answer's Markdown emphasis and code marks are not wording: "**PR #212**" says "PR #212"
    norm = ' '.join(MARKUP.sub('', said).split())
    numbers = set(NUM.findall(said))
    for key in ('question', 'question_note', 'finding'):
        if copy[key] not in norm:
            out.append(f'{key} {copy[key]!r} is not in the transcript')
    for s in copy.get('agent_from', []):
        if s not in norm:
            out.append(f'agent source {s!r} is not in the transcript')
    # the close is the answer's caveats: each clause verbatim, or a short form backed by its own transcript line
    backing = copy.get('close_from', {})
    for clause in copy['close'].split(': ', 1)[-1].split('; '):
        line = backing.get(clause)
        if line is None and clause not in norm:
            out.append(f'close line {clause!r} is not in the transcript')
        elif line is not None and line not in norm:
            out.append(f'close line {clause!r} cites {line!r}, which is not in the transcript')
    # P25.19: REC-1's revenue query leaves out events without a rate; the hero says so beside the pull date
    if not any(RATE_LIMIT in clause for clause in copy['close'].split('; ')):
        out.append(f'the close does not say that revenue counts only events with an exchange rate ({RATE_LIMIT!r})')
    for s in copy.get('read_from', []):
        if s not in norm:
            out.append(f'read line source {s!r} is not in the transcript')
    for ev in copy['evidence']:
        if not ev.get('value'):
            out.append(f'evidence row {ev["label"]!r} has no value (J-39)')
        if not ev.get('from'):
            out.append(f'evidence row {ev["label"]!r} names no transcript line')
        for s in ev.get('from', []):
            if s not in norm:
                out.append(f'evidence source line {s!r} is not in the transcript')
        cited = set(NUM.findall(' '.join(ev.get('from', []))))
        for n in NUM.findall(' '.join((ev['label'], ev['value'], ev.get('value_phone', '')))):
            if n not in cited:
                out.append(f'number {n} of {ev["label"]!r} is not in its transcript line')
    texts = [copy[k] for k in ('agent', 'question', 'question_note', 'read_line', 'finding', 'close', 'server')]
    texts += copy['builtins']
    for n in NUM.findall(' '.join(texts)):
        if n not in numbers:
            out.append(f'number {n} is not in the transcript')
    return out


def palette(tokens, theme):
    p = tokens['primitive']
    if theme == 'dark':
        return {'bg': p['ink'], 'edge': p['ink-rule'], 'card': p['ink-raised'], 'card_edge': p['ink-rule'],
                'text': p['paper'], 'soft': p['bone'], 'muted': p['slate-light'], 'brass': p['brass'],
                'line': p['slate'], 'lit': p['brass'], 'chip': p['ink-raised'], 'chip_edge': p['ink-rule'],
                'ev': p['ink'], 'wash': p['brass-wash-dark'], 'tile': p['paper-raised'], 'tile_edge': p['bone'],
                'tile_text': p['ink'], 'pulse': p['paper'], 'rule': p['ink-rule']}
    return {'bg': p['paper'], 'edge': p['bone'], 'card': p['paper-raised'], 'card_edge': p['bone'],
            'text': p['ink'], 'soft': p['ink'], 'muted': p['slate'], 'brass': p['brass-text'],
            'line': p['slate-light'], 'lit': p['brass-text'], 'chip': p['paper-raised'], 'chip_edge': p['bone'],
            'ev': p['paper'], 'wash': p['brass-wash-light'], 'tile': p['paper-raised'], 'tile_edge': p['bone'],
            'tile_text': p['ink'], 'pulse': p['brass-text'], 'rule': p['bone']}


# ------------------------------------------------------------------------------------------------ document
class Doc:
    def __init__(self, w, h, size):
        self.W, self.H, self.size = w, h, size
        self.body, self.css, self.rules, self.runs = [], [], [], []
        self.n = 0

    def text(self, x, y, runs, box, cls, anchor='start', ls=0.0):
        """runs: [(string, tspan class or '', bold)]; every run is checked for headroom against `box`."""
        size = self.size[cls]
        width = sum(measure(s, size, b, ls) for s, _, b in runs)
        label = ''.join(s for s, _, _ in runs)
        self.runs.append((label, width, box))
        spans = ''.join(f'<tspan class="{c}">{esc(s)}</tspan>' if c else esc(s) for s, c, _ in runs)
        a = f' text-anchor="{anchor}"' if anchor != 'start' else ''
        return f'<text x="{x:.1f}" y="{y:.1f}"{a} class="{cls}">{spans}</text>'

    def kf(self, frames):
        self.n += 1
        name = f'h{self.n}'
        parts = ''.join(f'{max(0.0, min(100.0, t / T * 100)):.2f}%{{{d}}}' for t, d in frames)
        self.css.append(f'@keyframes {name}{{{parts}}}')
        return name

    def animate(self, eid, frames):
        self.rules.append(f'#{eid}{{animation:{self.kf(frames)} {T:g}s linear infinite}}')


def story_frames():
    """The answer group: complete at 0, fades out once, snaps back while its parts are hidden."""
    a, d = OUT_T
    return [(0, 'opacity:1'), (a, 'opacity:1'), (a + d, 'opacity:0'), (a + d + 0.05, 'opacity:0'),
            (a + d + 0.06, 'opacity:1'), (T, 'opacity:1')]


def part_frames(on):
    """One part of the answer: visible at 0, hidden under the faded group, fades in at its beat."""
    a, d = OUT_T
    return [(0, 'opacity:1'), (a + d, 'opacity:1'), (a + d + 0.01, 'opacity:0'), (on, 'opacity:0'),
            (on + FADE, 'opacity:1'), (T, 'opacity:1')]


def row_time(cfg, k):
    """When evidence row k fades in: after the last read pulse (one pulse per sql_query of the transcript)."""
    return READ0 + (cfg['reads'] - 1) * READ_STEP + PULSE + 0.1 + k * ROW_STEP


def pulse(doc, eid, d, length, start, dash=34):
    doc.body.append(f'<path id="{eid}" d="{d}" class="pul" style="stroke-dasharray:{dash} {length + 80:.0f};'
                    f'stroke-dashoffset:{dash}"/>')
    doc.animate(eid, [(0, f'stroke-dashoffset:{dash};opacity:0'), (start, f'stroke-dashoffset:{dash};opacity:0'),
                      (start + 0.01, 'opacity:1'), (start + PULSE - 0.01, 'opacity:1'),
                      (start + PULSE, f'stroke-dashoffset:{-length:.0f};opacity:0'),
                      (T, f'stroke-dashoffset:{-length:.0f};opacity:0')])


def _dims(file_text):
    """(width, height) a nested file asks for: its width/height, else its viewBox size."""
    root = re.search(r'<svg\b[^>]*>', file_text).group()
    w = re.search(r'\swidth="([\d.]+)(?:px)?"', root)
    h = re.search(r'\sheight="([\d.]+)(?:px)?"', root)
    if w and h:
        return float(w.group(1)), float(h.group(1))
    vb = re.search(r'viewBox="([^"]+)"', root).group(1).replace(',', ' ').split()
    return float(vb[2]), float(vb[3])


def bezier(p0, p1, p2, p3, n=40):
    return [tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d
                  for a, b, c, d in zip(p0, p1, p2, p3)) for t in (i / n for i in range(n + 1))]


def nested(file_text, x, y, w, h, attr):
    fw, fh = _dims(file_text)
    return (f'<svg x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" viewBox="0 0 {fw:g} {fh:g}" {attr}>'
            f'{file_text}</svg>')


def tile(doc, cfg, pid, x, y, s):
    """A source tile: the vendor file on the paper tile (logos mode), else the short form (text tile)."""
    out = f'<rect x="{x:.1f}" y="{y:.1f}" width="{s}" height="{s}" rx="{s * .22:.1f}" class="tl"/>'
    if cfg['mode'] == 'logos' and pid in cfg['marks']:
        inset = 0 if pid in FILL_TILE else s * 0.17
        return out + nested(cfg['marks'][pid], x + inset, y + inset, s - 2 * inset, s - 2 * inset,
                            f'data-mark="{pid}"')
    return out + doc.text(x + s / 2, y + s * .5 + doc.size['tt'] * .36, [(SHORT.get(pid, pid[:2].upper()), '', False)],
                          s, 'tt', anchor='middle')


def glyph(name, x, y, s, cls):
    return f'<use href="#g-{name}" x="{x:.1f}" y="{y:.1f}" width="{s:.1f}" height="{s:.1f}" class="{cls}"/>'


def style(doc, pal):
    s = doc.size
    css = [
        f'text{{font-family:{SANS}}}',
        f'.grp{{font-size:{s["grp"]}px;font-weight:700;fill:{pal["brass"]};letter-spacing:1px}}',
        f'.chipt{{font-size:{s["chipt"]}px;fill:{pal["soft"]}}}',
        f'.gph{{font-weight:700;fill:{pal["brass"]};letter-spacing:1px}}',
        f'.tt{{font-size:{s["tt"]}px;font-weight:500;fill:{pal["tile_text"]}}}',
        f'.srv{{font-size:{s["srv"]}px;fill:{pal["muted"]}}}',
        f'.bi{{font-size:{s["bi"]}px;fill:{pal["soft"]}}}',
        f'.agl{{font-size:{s["agl"]}px;font-weight:700;fill:{pal["brass"]};letter-spacing:2px}}',
        f'.agn{{font-size:{s["agn"]}px;fill:{pal["soft"]}}}',
        f'.mcpt{{font-size:{s["mcpt"]}px;font-weight:700;fill:{pal["brass"]};letter-spacing:2px}}',
        f'.q{{font-size:{s["q"]}px;fill:{pal["text"]}}}',
        f'.rd{{font-size:{s["rd"]}px;fill:{pal["muted"]}}}',
        f'.ev{{font-size:{s["ev"]}px;fill:{pal["muted"]}}}',
        f'.evn{{font-weight:700;fill:{pal["text"]}}}',
        f'.evv{{font-size:{s["evv"]}px;font-weight:700;fill:{pal["brass"]}}}',
        f'.fd{{font-size:{s["fd"]}px;font-weight:700;fill:{pal["text"]}}}',
        f'.cl{{font-size:{s["cl"]}px;fill:{pal["muted"]}}}',
        f'.ln{{fill:none;stroke:{pal["line"]};stroke-width:1.5}}',
        f'.lit{{fill:none;stroke:{pal["lit"]};stroke-width:2.5}}',
        f'.mcpl{{fill:none;stroke:{pal["brass"]};stroke-width:3}}',
        f'.box{{fill:none;stroke:{pal["line"]};stroke-dasharray:6 6}}',
        f'.chip{{fill:{pal["chip"]};stroke:{pal["chip_edge"]}}}',
        f'.evc{{fill:{pal["ev"]};stroke:{pal["chip_edge"]}}}',
        f'.tl{{fill:{pal["tile"]};stroke:{pal["tile_edge"]}}}',
        f'.gw{{fill:{pal["wash"]}}}',
        f'.gl{{fill:none;stroke:{pal["brass"]};stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}}',
        f'.hl{{fill:none;stroke:{pal["lit"]};stroke-width:2.5}}',
        f'.pul{{fill:none;stroke:{pal["pulse"]};stroke-width:7;stroke-linecap:round;opacity:0}}',
    ]
    still = '@media (prefers-reduced-motion: reduce) {*{animation:none!important}}'
    return '\n'.join(css + doc.css + doc.rules + [still])


def finish(doc, cfg, theme, kind, title, desc):
    pal = palette(cfg['tokens'], theme)
    used = sorted({g for g in GLYPHS})
    symbols = ''.join(f'<symbol id="g-{g}" viewBox="0 0 24 24">{GLYPHS[g]}</symbol>' for g in used)
    bad = [(label, w, box) for label, w, box in doc.runs if not fits(w, box)]
    if bad:
        raise SystemExit('readme_hero: text without 15 % headroom: ' +
                         '; '.join(f'{label!r} {w:.0f} px in {box:.0f}' for label, w, box in bad))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{doc.W}" height="{doc.H}" viewBox="0 0 {doc.W} {doc.H}" '
           f'role="img" aria-labelledby="hero-t hero-d" data-marks="{cfg["mode"]}" data-layout="{kind}">\n'
           f'<!-- SPDX-License-Identifier: AGPL-3.0-only -->\n'
           f'<!-- Generated by infra/scripts/readme_hero.py ({kind}, {theme}, marks: {cfg["mode"]}) from '
           f'{HERO_JSON} and {cfg["copy"]["transcript"]}; do not edit. Vendor files are nested as delivered '
           f'(panel/src/sources/marks/, provenance in panel/NOTICE); trademarks stay with their owners. -->\n'
           f'<title id="hero-t">{esc(title)}</title>\n<desc id="hero-d">{esc(desc)}</desc>\n'
           f'<defs><style>\n{style(doc, pal)}\n</style>{symbols}</defs>\n'
           + '\n'.join(doc.body) + '\n</svg>\n')
    if len(svg.encode()) > MAX_BYTES:
        raise SystemExit(f'readme_hero: {kind} {theme} is {len(svg.encode())} bytes, over {MAX_BYTES}')
    return svg


def sources(cfg):
    return [(c['title'], [(s['id'], s['name']) for s in c['sources']]) for c in readme_categories(cfg['grid'])]


def group_label(title):
    """A README group title in capitals, its parenthesised short form as written ("ATTRIBUTION (MMPs)")."""
    return re.sub(r'[^()]+(?![^(]*\))', lambda m: m.group().upper(), title)


def describe(cfg):
    c = cfg['copy']
    names = ', '.join(n for _, ss in sources(cfg) for _, n in ss)
    ev = '; '.join(f'{e["label"]}: {e["value"]}' for e in c['evidence'])
    return (f'Data sources ({names}) feed MIA on your server, with {" and ".join(c["builtins"])}. One MCP channel '
            f'leads to your agent ({c["agent"]}). Asked "{c["question"]}", it read {ev}. {c["finding"]} '
            f'{c["close"]}.')


TITLE = 'MIA: your app data on your server, one MCP channel, and the answer your agent found'


# ================================================================================================ desktop
def desktop(cfg, theme):
    c = cfg['copy']
    size = dict(grp=17, chipt=17, tt=17, srv=17, bi=17, agl=17, agn=18, mcpt=18, q=30, rd=17, ev=18, evv=18,
                fd=26, cl=17)
    doc = Doc(1280, 720, size)
    pal = palette(cfg['tokens'], theme)
    W, H = doc.W, doc.H
    b = doc.body
    b.append(f'<rect width="{W}" height="{H}" rx="20" fill="{pal["bg"]}"/>')
    b.append(f'<rect x=".75" y=".75" width="{W - 1.5}" height="{H - 1.5}" rx="19.25" fill="none" '
             f'stroke="{pal["edge"]}" stroke-width="1.5"/>')

    # ---- sources: one labelled group per README group, chips packed in rows
    SX0, SX1, SPINE = 28, 380, 396
    CH, TS, GAP = 40, 34, 8
    y = 24
    geo, rows_of = {}, []
    for title, ss in sources(cfg):
        b.append(doc.text(SX0, y + 15, [(group_label(title), '', True)], SX1 - SX0, 'grp', ls=1))
        y += 24
        rows, cur, cx = [], [], SX0
        for pid, name in ss:
            w = 4 + TS + 8 + measure(name, size['chipt']) * (1 + HEADROOM) + 8
            if cur and (cx + w > SX1 or cur[-1][0] in cfg['read_ids']):
                # a source the agent read ends its row, so its lit line leaves from its own edge
                rows.append(cur)
                cur, cx = [], SX0
            cur.append((pid, name, cx, w))
            cx += w + GAP
        rows.append(cur)
        ends = []
        for row in rows:
            for pid, name, x, w in row:
                tb = w - (4 + TS + 8 + 8)
                b.append(f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="{CH}" rx="8" class="chip"/>'
                         + tile(doc, cfg, pid, x + 3, y + 3, TS)
                         + doc.text(x + 3 + TS + 8, y + 26, [(name, '', False)], tb, 'chipt'))
                geo[pid] = (x, y, w, len(rows_of), len(ends))
            ends.append((row[-1][2] + row[-1][3], y + CH / 2))
            y += CH + 5
        rows_of.append(ends)
        y += 6
    if y > H - 14:
        raise SystemExit(f'readme_hero: the source column runs to {y}, past {H - 14}')

    # ---- server box with the nameplate and the built-ins
    BX0, BX1, BY0, BY1 = 410, 576, 140, 670
    NX, NY = (BX0 + BX1) / 2, 340
    PW = 150
    PH = PW * 188.2 / 321.52
    b.append(f'<rect x="{BX0}" y="{BY0}" width="{BX1 - BX0}" height="{BY1 - BY0}" rx="16" class="box"/>')
    b.append(doc.text(NX, BY0 + 30, [(c['server'], '', False)], BX1 - BX0 - 20, 'srv', anchor='middle'))
    entry_y = {}
    for gi, ends in enumerate(rows_of):
        ymid = (ends[0][1] + ends[-1][1]) / 2
        for xe, ym in ends:
            b.append(f'<path d="M{xe + 4:.1f} {ym:.1f}H{SPINE}" class="ln"/>')
        if len(ends) > 1:
            b.append(f'<path d="M{SPINE} {ends[0][1]:.1f}V{ends[-1][1]:.1f}" class="ln"/>')
        ey = NY - 40 + gi * 16
        b.append(f'<path d="M{SPINE} {ymid:.1f}C{SPINE + 20} {ymid:.1f} {NX - PW / 2 - 30:.1f} {ey:.1f} '
                 f'{NX - PW / 2:.1f} {ey:.1f}" class="ln"/>')
        entry_y[gi] = (ymid, ey)
    bi_y = NY + PH / 2 + 40
    fx_at = None
    for k, label in enumerate(c['builtins']):
        yy = bi_y + k * 62
        if k == 1:
            fx_at = (BX0 + 16, yy + 15)
        lines = wrap(label, size['bi'], False, BX1 - BX0 - 66)
        b.append(f'<rect x="{BX0 + 16}" y="{yy:.1f}" width="30" height="30" rx="7" class="gw"/>'
                 + glyph(('memory', 'fx')[k % 2], BX0 + 19, yy + 3, 24, 'gl')
                 + ''.join(doc.text(BX0 + 56, yy + 21 + (i - (len(lines) - 1) / 2) * 21, [(ln, '', False)],
                                    BX1 - BX0 - 66, 'bi') for i, ln in enumerate(lines)))
    plate = nested(cfg['plates'][theme], NX - PW / 2, NY - PH / 2, PW, PH, 'data-nameplate="mia"')

    # ---- the sources the agent read: a frame around each chip and its lit line, part of the still
    routes = {}
    for rid in cfg['read_ids']:
        rx, ry, rw, rgi, rr = geo[rid]
        ymid, ey = entry_y[rgi]
        rxe, rym = rows_of[rgi][rr]
        lit = (f'M{rxe + 4:.1f} {rym:.1f}H{SPINE}V{ymid:.1f}C{SPINE + 20} {ymid:.1f} {NX - PW / 2 - 30:.1f} '
               f'{ey:.1f} {NX - PW / 2:.1f} {ey:.1f}')
        b.append(f'<path d="{lit}" class="lit"/>')
        b.append(f'<rect x="{rx - 3.5:.1f}" y="{ry - 3.5:.1f}" width="{rw + 7:.1f}" height="{CH + 7}" rx="10" '
                 f'class="hl"/>')
        curve = bezier((SPINE, ymid), (SPINE + 20, ymid), (NX - PW / 2 - 30, ey), (NX - PW / 2, ey))
        pts = [(rxe + 4, rym), (SPINE, rym), (SPINE, ymid)] + curve + [(NX, NY), (CX0_MCP, NY)]
        routes[rid] = (f'{lit}L{NX} {NY}H{CX0_MCP}', sum(math.dist(a, p) for a, p in zip(pts, pts[1:])))

    # ---- MCP channel
    CX0, CY0, CX1, CY1 = CX0_MCP, 24, 1256, 696
    b.append(f'<path d="M{BX1} {NY}H{CX0}" class="mcpl"/>')
    pw = measure(c['mcp'], size['mcpt'], True, 2) * (1 + HEADROOM) + 18
    b.append(f'<rect x="{(BX1 + CX0) / 2 - pw / 2:.1f}" y="{NY - 46}" width="{pw:.1f}" height="30" rx="15" '
             f'fill="{pal["bg"]}" stroke="{pal["brass"]}" stroke-width="2"/>')
    b.append(doc.text((BX1 + CX0) / 2 + 1, NY - 25, [(c['mcp'], '', True)], pw - 16, 'mcpt', anchor='middle', ls=2))

    # ---- the agent card
    PAD = 24
    IX, IW = CX0 + PAD, CX1 - CX0 - 2 * PAD
    b.append(f'<rect x="{CX0}" y="{CY0}" width="{CX1 - CX0}" height="{CY1 - CY0}" rx="16" fill="{pal["card"]}" '
             f'stroke="{pal["card_edge"]}"/>')
    b.append(doc.text(IX, CY0 + 34, [(c['agent_label'], '', True)], IW, 'agl', ls=2))
    b.append(doc.text(IX, CY0 + 60, [(c['agent'], '', False)], IW, 'agn'))
    b.append(f'<path d="M{CX0} {CY0 + 76}H{CX1}" stroke="{pal["rule"]}" stroke-width="1.5"/>')
    q = wrap(c['question'], size['q'], False, IW)
    y = CY0 + 118
    for i, ln in enumerate(q):
        b.append(doc.text(IX, y + i * 38, [(ln, '', False)], IW, 'q'))
    y += (len(q) - 1) * 38 + 30
    b.append(doc.text(IX, y, [(c['question_note'], '', False)], IW, 'rd'))
    y += 25
    rl = wrap(c['read_line'], size['rd'], False, IW)
    for i, ln in enumerate(rl):
        b.append(doc.text(IX, y + i * 24, [(ln, '', False)], IW, 'rd'))
    y += (len(rl) - 1) * 24 + 16
    parts = []
    EH, EP = 38, 47  # P25.19: three px less between rows makes room for the two-clause close
    for k, e in enumerate(c['evidence']):
        yy = y + k * EP
        vbox = measure(e['value'], size['evv'], True) * (1 + HEADROOM)
        lbox = IW - 44 - 12 - vbox - 10
        el = (f'<rect x="{IX}" y="{yy}" width="{IW}" height="{EH}" rx="8" class="evc"/>'
              f'<rect x="{IX + 5}" y="{yy + 6}" width="26" height="26" rx="6" class="gw"/>'
              + glyph(e['glyph'], IX + 7, yy + 8, 22, 'gl')
              + doc.text(IX + 42, yy + 25, [(e['label'], '', False)], lbox, 'ev')
              + doc.text(IX + IW - 12, yy + 25, [(e['value'], '', True)], vbox, 'evv', anchor='end'))
        parts.append((f'e{k}', el, row_time(cfg, k)))
    y += len(c["evidence"]) * EP + 14
    fl = wrap(c['finding'], size['fd'], True, IW - 20)
    fd = [f'<rect x="{IX}" y="{y + 4}" width="5" height="{len(fl) * 34 - 6}" rx="2.5" fill="{pal["brass"]}"/>']
    for i, ln in enumerate(fl):
        fd.append(doc.text(IX + 20, y + 28 + i * 34, [(ln, '', True)], IW - 20, 'fd'))
    parts.append(('fd', ''.join(fd), FIND_T))
    y += len(fl) * 34 + 26
    cls = wrap(c['close'], size['cl'], False, IW)
    parts.append(('cl', ''.join(doc.text(IX, y + i * 22, [(ln, '', False)], IW, 'cl') for i, ln in enumerate(cls)),
                  CLOSE_T))
    y += (len(cls) - 1) * 22
    if y + 18 > CY1:
        raise SystemExit(f'readme_hero: the card overflows at {y}')

    # ---- the answer group: complete at rest
    b.append('<g id="story">')
    for eid, svg, on in parts:
        b.append(f'<g id="{eid}">{svg}</g>')
        doc.animate(eid, part_frames(on))
    b.append('</g>')
    doc.animate('story', story_frames())

    # ---- pulses (one at a time): request, then one per sql_query of the transcript, from the read source to the card
    pulse(doc, 'preq', f'M{CX0} {NY}H{NX}', CX0 - NX, REQ[0])
    for k in range(cfg['reads']):
        route, length = routes[cfg['read_from'][k]]
        pulse(doc, f'p{k}', route, length, READ0 + k * READ_STEP)
        if k in cfg['fx_reads'] and fx_at:
            # this query also read the FX rates MIA keeps built in: a second pulse, the second moving thing
            fx = f'M{fx_at[0]:.1f} {fx_at[1]:.1f}H{BX0 + 6}V{NY}H{CX0}'
            pulse(doc, f'x{k}', fx, 10 + (fx_at[1] - NY) + (CX0 - BX0 - 6), READ0 + k * READ_STEP)
    b.append(plate)  # above the pulses: a pulse passes under the nameplate, which never moves
    return finish(doc, cfg, theme, 'desktop', TITLE, describe(cfg))


# ================================================================================================ phone
def phone(cfg, theme):
    """The phone file: the agent card first (the answer is the first thing a phone shows), then the MCP
    channel, the nameplate on your server, and every source named in text on a spine into MIA (J-09)."""
    c = cfg['copy']
    size = dict(grp=28, chipt=28, tt=28, srv=28, bi=28, agl=28, agn=28, mcpt=28, q=36, rd=28, ev=28, evv=28,
                fd=34, cl=28)
    doc = Doc(760, 0, size)
    pal = palette(cfg['tokens'], theme)
    W = doc.W
    b = doc.body
    PADX = 28
    # ---- the agent card
    CX0, CX1, CY0 = PADX - 4, W - PADX + 4, 24
    PAD = 24
    IX, IW = CX0 + PAD, CX1 - CX0 - 2 * PAD
    card = []
    y = CY0 + 46
    card.append(doc.text(IX, y, [(c['agent_label'], '', True)], IW, 'agl', ls=2))
    al = wrap(c['agent'], size['agn'], False, IW)
    for i, ln in enumerate(al):
        card.append(doc.text(IX, y + 40 + i * 36, [(ln, '', False)], IW, 'agn'))
    y += 40 + (len(al) - 1) * 36 + 24
    rule_y = y
    q = wrap(c['question'], size['q'], False, IW)
    y += 54
    for i, ln in enumerate(q):
        card.append(doc.text(IX, y + i * 46, [(ln, '', False)], IW, 'q'))
    y += (len(q) - 1) * 46 + 42
    note = wrap(c['question_note'], size['rd'], False, IW)
    for i, ln in enumerate(note):
        card.append(doc.text(IX, y + i * 36, [(ln, '', False)], IW, 'rd'))
    y += len(note) * 36
    rl = wrap(c['read_line'], size['rd'], False, IW)
    for i, ln in enumerate(rl):
        card.append(doc.text(IX, y + i * 36, [(ln, '', False)], IW, 'rd'))
    y += (len(rl) - 1) * 36 + 22
    parts = []
    EH, EP = 54, 62
    for k, e in enumerate(c['evidence']):
        yy = y + k * EP
        value = e.get('value_phone', e['value'])
        vbox = measure(value, size['evv'], True) * (1 + HEADROOM)
        lbox = IW - 56 - 12 - vbox - 8
        el = (f'<rect x="{IX}" y="{yy}" width="{IW}" height="{EH}" rx="10" class="evc"/>'
              f'<rect x="{IX + 7}" y="{yy + 8}" width="38" height="38" rx="8" class="gw"/>'
              + glyph(e['glyph'], IX + 10, yy + 11, 32, 'gl')
              + doc.text(IX + 56, yy + 37, [(e['label'], '', False)], lbox, 'ev')
              + doc.text(IX + IW - 12, yy + 37, [(value, '', True)], vbox, 'evv', anchor='end'))
        parts.append((f'e{k}', el, row_time(cfg, k)))
    y += len(c['evidence']) * EP + 16
    fl = wrap(c['finding'], size['fd'], True, IW - 22)
    fd = [f'<rect x="{IX}" y="{y + 4}" width="6" height="{len(fl) * 44 - 8}" rx="3" fill="{pal["brass"]}"/>']
    for i, ln in enumerate(fl):
        fd.append(doc.text(IX + 22, y + 34 + i * 44, [(ln, '', True)], IW - 22, 'fd'))
    parts.append(('fd', ''.join(fd), FIND_T))
    y += len(fl) * 44 + 38
    cls = wrap(c['close'], size['cl'], False, IW)
    cl = ''.join(doc.text(IX, y + i * 36, [(ln, '', False)], IW, 'cl') for i, ln in enumerate(cls))
    parts.append(('cl', cl, CLOSE_T))
    CY1 = y + (len(cls) - 1) * 36 + 30
    # ---- MCP channel down to MIA, the nameplate, your server
    NX = W / 2
    m0, m1 = CY1, CY1 + 80
    pw = measure(c['mcp'], size['mcpt'], True, 2) * (1 + HEADROOM) + 28
    pm = (m0 + m1) / 2
    door = (f'<rect x="{NX + 22:.1f}" y="{pm - 23:.1f}" width="{pw:.1f}" height="46" rx="23" fill="{pal["bg"]}" '
            f'stroke="{pal["brass"]}" stroke-width="2.5"/>'
            + doc.text(NX + 22 + pw / 2 + 1, pm + 10, [(c['mcp'], '', True)], pw - 24, 'mcpt', anchor='middle', ls=2))
    PW = 240
    PH = PW * 188.2 / 321.52
    py = m1
    plate = nested(cfg['plates'][theme], NX - PW / 2, py, PW, PH, 'data-nameplate="mia"')
    y = py + PH + 44
    box = W - 2 * PADX
    srv = []
    for ln in wrap(c['server'] + ': ' + ', '.join(c['builtins']), size['srv'], False, box - 60):
        srv.append(doc.text(NX, y, [(ln, '', False)], box - 60, 'srv', anchor='middle'))
        y += 36
    # ---- the sources, named in text, on a spine into MIA
    SX = PADX + 6
    y += 22
    rids = set(cfg['read_ids'])
    src_lines, ticks, read_y = [], [], {}
    TX = SX + 22
    for title, ss in sources(cfg):
        head = group_label(title)
        # whole names per line, measured bold (the wide case); the first line starts with the brass group label
        lines, cur = [], [head]
        for i, (pid, n) in enumerate(ss):
            word = n + (',' if i < len(ss) - 1 else '')
            wbox = W - PADX - TX - 24 * bool(lines)
            if len(cur) > 1 and not fits(measure(' '.join(cur + [word]), size['chipt'], True), wbox):
                lines.append(cur)
                cur = []
            cur.append(word)
        lines.append(cur)
        ticks.append(y - 10)
        for k, words in enumerate(lines):
            runs = []
            for j, w in enumerate(words):
                sep = ' ' if j < len(words) - 1 else ''
                if k == 0 and j == 0:
                    runs.append((w + sep, 'gph', True))
                    continue
                hit = next((p for p, n in ss if p in rids and n == w.rstrip(',')), None)
                if hit:
                    read_y[hit] = ticks[-1]
                runs.append((w + sep, 'evv' if hit else '', True))
            src_lines.append(doc.text(TX + 24 * (k > 0), y, runs, W - PADX - TX - 24 * (k > 0), 'chipt'))
            y += 38
        y += 6
    last = ticks[-1]
    mid = py + PH / 2
    net = [f'<path d="M{NX - PW / 2:.1f} {mid:.1f}H{SX}V{last:.1f}" class="ln"/>']
    net += [f'<path d="M{SX} {t:.1f}H{TX - 6}" class="ln"/>' for t in ticks]
    lits = {}
    for rid in cfg['read_ids']:
        lits[rid] = f'M{TX - 6} {read_y[rid]:.1f}H{SX}V{mid:.1f}H{NX - PW / 2:.1f}'
    for d in dict.fromkeys(lits.values()):
        net.append(f'<path d="{d}" class="lit"/>')
    doc.H = H = int(y + 6)
    b.append(f'<rect width="{W}" height="{H}" rx="20" fill="{pal["bg"]}"/>')
    b.append(f'<rect x=".75" y=".75" width="{W - 1.5}" height="{H - 1.5}" rx="19.25" fill="none" '
             f'stroke="{pal["edge"]}" stroke-width="1.5"/>')
    b.append(f'<path d="M{NX} {m0}V{m1}" class="mcpl"/>')
    b.extend(net)
    b.extend(srv)
    b.extend(src_lines)
    b.append(f'<rect x="{CX0}" y="{CY0}" width="{CX1 - CX0}" height="{CY1 - CY0}" rx="18" fill="{pal["card"]}" '
             f'stroke="{pal["card_edge"]}"/>')
    b.append(door)
    b.append(f'<path d="M{CX0} {rule_y}H{CX1}" stroke="{pal["rule"]}" stroke-width="1.5"/>')
    b.extend(card)
    b.append('<g id="story">')
    for eid, svg, on in parts:
        b.append(f'<g id="{eid}">{svg}</g>')
        doc.animate(eid, part_frames(on))
    b.append('</g>')
    doc.animate('story', story_frames())
    pulse(doc, 'preq', f'M{NX} {m0}V{py + PH / 2:.1f}', py + PH / 2 - m0, REQ[0])
    for k in range(cfg['reads']):
        rid = cfg['read_from'][k]
        length = (TX - 6 - SX) + (read_y[rid] - mid) + (NX - SX) + (mid - m0)
        pulse(doc, f'p{k}', f'{lits[rid]}H{NX}V{m0}', length, READ0 + k * READ_STEP)
    b.append(plate)  # above the pulses: a pulse passes under the nameplate, which never moves
    return finish(doc, cfg, theme, 'phone', TITLE + ' (phone layout)', describe(cfg))


def build(root=REPO, mode=None):
    """{repo path: svg text} of the four hero files."""
    cfg = load(root, mode)
    return {FILES['dark']: desktop(cfg, 'dark'), FILES['light']: desktop(cfg, 'light'),
            FILES['phone-dark']: phone(cfg, 'dark'), FILES['phone-light']: phone(cfg, 'light')}


def expected(root=REPO):
    """media.py's re-render check: the files a fresh build writes."""
    return build(root)


# ------------------------------------------------------------------------------------------------ checks
KEYFRAMES = re.compile(r'@keyframes\s+([\w-]+)\s*\{((?:[^{}]*\{[^{}]*\})*)\s*\}')
RULE = re.compile(r'#([\w-]+)\s*\{\s*animation:\s*([\w-]+)\s+([\d.]+)s\s+linear\s+infinite\s*\}')
STOP = re.compile(r'([\d.]+)%\s*\{([^{}]*)\}')


def timelines(svg):
    """{element id: {property: [(t, value), ...]}} of every CSS animation in a hero file."""
    style = re.search(r'<style>(.*?)</style>', svg, re.S).group(1)
    kfs = {m.group(1): m.group(2) for m in KEYFRAMES.finditer(style)}
    out = {}
    for eid, name, dur in RULE.findall(style):
        props = {}
        for m in STOP.finditer(kfs.get(name, '')):
            t = float(m.group(1)) / 100 * float(dur)
            for decl in m.group(2).split(';'):
                if ':' in decl:
                    k, v = decl.split(':', 1)
                    props.setdefault(k.strip(), []).append((t, v.strip()))
        out[eid] = props
    return out


def _value_at(seq, t):
    seq = sorted(seq)
    for (t0, v0), (t1, v1) in zip(seq, seq[1:]):
        if t0 <= t <= t1:
            if v0 == v1 or t1 == t0:
                return v0
            try:
                a, b = float(v0), float(v1)
            except ValueError:
                return v0
            return a + (b - a) * (t - t0) / (t1 - t0)
    return seq[-1][1] if seq else None


def frame0_problems(svg):
    """J-05: at t = 0 every text element is at full opacity (no animated or styled ancestor hides it)."""
    import xml.etree.ElementTree as ET
    tl = timelines(svg)
    root = ET.fromstring(svg)
    style = re.search(r'<style>(.*?)</style>', svg, re.S).group(1)
    hidden_classes = {m.group(1) for m in re.finditer(r'\.([\w-]+)\s*\{[^}]*opacity:\s*0(?:\.\d+)?\s*[;}]', style)}
    out = []

    def walk(el, chain):
        chain = chain + [el]
        if el.tag.endswith('}text'):
            for a in chain:
                eid, cls = a.get('id'), set((a.get('class') or '').split())
                op = tl.get(eid, {}).get('opacity') if eid else None
                if op is not None and float(_value_at(op, 0.0)) < 1:
                    out.append(f'text "{"".join(el.itertext())}" starts hidden under #{eid}')
                if cls & hidden_classes or (a.get('opacity') and float(a.get('opacity')) < 1) or \
                        re.search(r'opacity:\s*0(?:\.\d+)?\s*(?:;|$)', a.get('style') or ''):
                    out.append(f'text "{"".join(el.itertext())}" is not at full opacity at rest')
        for ch in el:
            walk(ch, chain)
    walk(root, [])
    for eid, props in tl.items():
        if 'opacity' in props:
            last = float(_value_at(props['opacity'], T))
            first = float(_value_at(props['opacity'], 0.0))
            if first != last:
                out.append(f'#{eid} does not end the loop as it starts (seam)')
    return out


def motion_problems(svg, limit=2):
    """At most `limit` elements change at once (a jump shorter than 0.05 s is a switch, not motion)."""
    iv = []
    for eid, props in timelines(svg).items():
        for seq in props.values():
            seq = sorted(seq)
            for (t0, v0), (t1, v1) in zip(seq, seq[1:]):
                if v0 != v1 and t1 - t0 > 0.05:
                    iv.append((eid, t0, t1))
    worst = 0
    for i in range(int(T * 100)):
        t = i / 100 + 0.005
        moving = {e for e, a, b in iv if a < t < b}
        worst = max(worst, len(moving))
    return [f'{worst} elements move at once (at most {limit})'] if worst > limit else []


FONT_CLASS = re.compile(r'\.([\w-]+)\s*\{[^}]*font-size:\s*([\d.]+)px')


def rendered_min_px(svg, display):
    """The smallest font size of the file in CSS px when it is shown `display` px wide."""
    width = float(re.search(r'viewBox="0 0 ([\d.]+) ', svg).group(1))
    sizes = [float(v) for _, v in FONT_CLASS.findall(svg)]
    sizes += [float(v) for v in re.findall(r'font-size="([\d.]+)', svg)]
    return min(sizes) * min(display, width) / width if sizes else None


def label_problems(svg, kind):
    px = rendered_min_px(svg, DISPLAY[kind])
    if px is not None and round(px, 2) < MIN_CSS_PX:
        return [f'smallest label renders at {px:.2f} CSS px at {DISPLAY[kind]} px (minimum {MIN_CSS_PX})']
    return []


BANNED = ('Commit #212', 'per install', 'ECB')
REQUIRED = ('PR #212',)  # J-06, P25.12: the hero names the pull request REC-1 found behind the drop


def copy_problems(svg):
    """J-06, J-08, J-10: wording the judges refused, the wording J-06 asks for, and no Apple mark."""
    import media
    visible = ' '.join(media.visible_text(svg))
    out = [f'visible text holds "{w}"' for w in BANNED if w in visible]
    out += [f'visible text lacks "{w}" (J-06)' for w in REQUIRED if w not in visible]
    for pid in APPLE:
        if re.search(rf'data-mark="{pid}"|id="m-{pid}"', svg):
            out.append(f'an Apple mark ({pid}) is drawn; Apple sources are text tiles')
    return out


def size_problems(data):
    return [f'{len(data)} bytes, over {MAX_BYTES}'] if len(data) > MAX_BYTES else []


MARK_OPEN = re.compile(r'<svg\b[^>]*\bdata-mark="([\w-]+)"[^>]*>')
PLATE_OPEN = re.compile(r'<svg\b[^>]*\bdata-nameplate="mia"[^>]*>')


def _box(tag):
    return float(re.search(r'\swidth="([\d.]+)"', tag).group(1)), float(re.search(r'\sheight="([\d.]+)"', tag).group(1))


def mark_problems(svg, root=REPO, mode=None):
    """ADR-0057: every vendor file nested byte for byte, never animated, transformed, faded or filtered, never
    larger than the nameplate; in text mode no vendor file at all; the file says which mode built it."""
    import xml.etree.ElementTree as ET
    out = []
    grid = json.loads(_read(_base(root, GRID), GRID))
    files = {s['id']: s['file'] for cat in readme_categories(grid) for s in cat['sources'] if s.get('file')}
    flag = json.loads(_read(_base(root, FLAG), FLAG))['mode'] if mode is None else mode
    built = re.search(r'data-marks="(\w+)"', svg)
    if not built or built.group(1) != flag:
        out.append(f'built with marks "{built.group(1) if built else "?"}", the flag says "{flag}" (ADR-0057)')
    plate = PLATE_OPEN.search(svg)
    pw, ph = _box(plate.group()) if plate else (0, 0)
    found = list(MARK_OPEN.finditer(svg))
    if flag == 'text' and found:
        out.append(f'text mode, yet {len(found)} vendor files are drawn')
    if flag == 'text':
        for pid, f in files.items():
            if f.endswith('.svg'):
                body = delivered(_read(_base(root, f'{MARKS}/{f}'), f'{MARKS}/{f}'))
                for d in re.findall(r'\sd="([^"]{24,})"', body):
                    if d in svg:
                        out.append(f'text mode, yet a path of {pid} is drawn')
                        break
    style = re.search(r'<style>(.*?)</style>', svg, re.S)
    animated = set(timelines(svg)) if style else set()
    tree = ET.fromstring(svg)
    parents = {ch: p for p in tree.iter() for ch in p}
    for m in found:
        pid = m.group(1)
        if pid not in files or not files[pid].endswith('.svg'):
            out.append(f'mark {pid} has no delivered SVG file')
            continue
        want = delivered(_read(_base(root, f'{MARKS}/{files[pid]}'), f'{MARKS}/{files[pid]}'))
        if not svg.startswith(want, m.end()) or not svg.startswith('</svg>', m.end() + len(want)):
            out.append(f'mark {pid} is not byte-equal to {MARKS}/{files[pid]}')
        w, h = _box(m.group())
        if w > pw or h > ph:
            out.append(f'mark {pid} ({w:g}x{h:g}) is larger than the nameplate ({pw:g}x{ph:g})')
        if re.search(r'\s(?:transform|opacity|filter|style|class|id)=', m.group()):
            out.append(f'mark {pid} carries a transform, opacity, filter, style, class or id')
        el = next((e for e in tree.iter() if e.get('data-mark') == pid), None)
        while el is not None:
            el = parents.get(el)
            if el is None:
                break
            bad = [a for a in ('transform', 'opacity', 'filter') if el.get(a)]
            styled = re.search(r'opacity|transform|filter|animation', el.get('style') or '')
            if el.get('id') in animated or bad or styled:
                out.append(f'mark {pid} sits inside an animated, transformed, faded or filtered element')
                break
    return out


AA_LEVELS = 96


def frame_diff(png_a, png_b):
    """Share of pixels (0..1) whose luminance differs by more than AA_LEVELS; a size mismatch is 1. Chromium
    rasterises text in an animated (composited) group with other anti-aliasing than in a still one, which moves
    edge pixels by up to about 70 levels; missing or moved content moves them by far more."""
    from PIL import Image, ImageChops
    a, b = Image.open(png_a).convert('RGB'), Image.open(png_b).convert('RGB')
    if a.size != b.size:
        return 1.0
    diff = ImageChops.difference(a, b).convert('L').point(lambda v: 255 if v > AA_LEVELS else 0)
    return sum(diff.histogram()[255:]) / (a.size[0] * a.size[1])


ENGINES = ('chromium', 'firefox', 'webkit')
MAX_DIFF = 0.005


def engines(root, out):
    """Chromium, Firefox and WebKit frames of every hero file at t = 0 against its static sibling.
    Returns (rows, problems); rows are (engine, file, share of differing pixels)."""
    import subprocess
    widths = {'desktop': 1280, 'phone': 760}
    jobs = []
    for variant, rel in FILES.items():
        w = widths['phone' if variant.startswith('phone') else 'desktop']
        jobs += [f'{os.path.join(root, rel)}:{w}', f'{os.path.join(root, static_path(rel))}:{w}']
    r = subprocess.run(['node', os.path.join(HERE, 'hero_frames.mjs'), out, '0'] + jobs, capture_output=True,
                       text=True, cwd=root)
    rows, found = [], []
    if r.returncode:
        found.append(f'hero_frames.mjs exited {r.returncode}: {(r.stderr or r.stdout).strip()[-400:]}')
    for eng in ENGINES:
        for rel in FILES.values():
            name = os.path.basename(rel)[:-4]
            a = os.path.join(out, f'{eng}-{name}-t0.png')
            b = os.path.join(out, f'{eng}-{name}-static-t0.png')
            if not (os.path.isfile(a) and os.path.isfile(b)):
                found.append(f'{eng}: no frame for {rel}')
                continue
            d = frame_diff(a, b)
            rows.append((eng, rel, d))
            if d > MAX_DIFF:
                found.append(f'{eng}: {rel} at t = 0 differs from its static sibling in {d:.2%} of pixels')
    return rows, found


def static_path(rel):
    return rel[:-4] + '-static.svg'


def problems(root=REPO):
    """Everything this file holds the four hero files to."""
    out = []
    for variant, rel in FILES.items():
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            out.append(f'{rel}: missing (run {GENERATOR})')
            continue
        with open(path, 'rb') as f:
            data = f.read()
        svg = data.decode('utf-8')
        kind = 'phone' if variant.startswith('phone') else 'desktop'
        out += [f'{rel}: {p}' for p in frame0_problems(svg) + motion_problems(svg) + label_problems(svg, kind)
                + copy_problems(svg) + size_problems(data) + mark_problems(svg, root)]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='P25.03: the README hero')
    ap.add_argument('--check', action='store_true', help='fail when a file differs from a fresh build')
    ap.add_argument('--engines', metavar='DIR', help='write and compare three-engine frames at t = 0 in DIR')
    ap.add_argument('--root', default=REPO, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    if a.engines:
        rows, found = engines(root, os.path.abspath(a.engines))
        for eng, rel, d in rows:
            print(f'{eng:9} {rel}: {d:.3%} of pixels differ from the static sibling at t = 0')
        for p in found:
            print(f'FAIL {p}')
        return 1 if found else 0
    built = build(root)
    if a.check:
        stale = []
        for rel, text in built.items():
            path = os.path.join(root, rel)
            if not os.path.isfile(path) or open(path, encoding='utf-8').read() != text:
                stale.append(rel)
        found = [f'{r}: differs from a fresh build (run {GENERATOR})' for r in stale] + problems(root)
        for p in found:
            print(f'FAIL {p}')
        if not found:
            print('readme_hero PASS')
        return 1 if found else 0
    for rel, text in built.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        print(f'wrote {rel} ({len(text.encode())} bytes)')
    return 0


if __name__ == '__main__':
    sys.path.insert(0, HERE)
    sys.exit(main())
