#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The README section figures (P25.04, ADR-0061, ADR-0057): questions, memory, setup, sources, how it works.

Each figure is one narrow column, dark and light, with no animation, so it reads the same on a phone: the
file is W px wide (shown at that width in the 838 px column) and every text line fits the 324 px phone column
when the file is scaled down to it, with 15 % width headroom over DejaVu (J-35); the smallest type is
MIN_PX at full size and at least PHONE_MIN_PX once scaled to 324 px.

Sources of every line:
  questions     REC-6 (the weekly question and its "Left" column) and REC-5 (what changed, read with as_of)
  memory        REC-3 (the decision note saved in conversation one, read back in conversation two)
  setup         REC-0 (docker run, the demo prompt, the human step on MIA's page, the tool calls, the answer)
  sources       the connector registry (backend/mia/connectors/registry.py, ECB shown as text, not a tile),
                the README's source groups (site/src/data/source-grid.json; a `soon` source, which cannot be
                connected in this version, carries a "soon" tag, P25.23) and the ADR-0057 flag
                (docs/assets/brand/source-marks.json): vendor files nested byte for byte in `logos` mode
  how-it-works  the product sentence (AGENTS.md); it quotes no number
A line taken from a recording must be in its transcript (the build refuses it otherwise), and problems()
refuses a figure that shows a number its transcripts do not hold.

Usage: readme_figures.py [--name NAME]   write NAME's two files (default: every figure)
       readme_figures.py --check         exit 1 when a file differs from a fresh build or breaks a rule here
"""
import argparse
import html
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import readme_hero as rh  # noqa: E402

OUT = 'docs/assets/readme'
REGISTRY = 'backend/mia/connectors/registry.py'
CONNECTORS_DIR = 'backend/mia/connectors'
RECORDINGS = 'docs/assets/recordings'
NAMES = ('questions', 'memory', 'setup', 'sources', 'how-it-works')
TRANSCRIPTS = {'questions': ('REC-6', 'REC-5'), 'memory': ('REC-3',), 'setup': ('REC-0',), 'sources': (),
               'how-it-works': ()}
GENERATOR = 'python3 infra/scripts/readme_figures.py'
NOT_A_TILE = {'ecb_fx'}  # built in: shown as a line of text, never as a source tile

W = 400                  # file width = display width on the desktop column
PAD = 24
PHONE = 324              # the phone column the figure is scaled into
MIN_PX = 18              # smallest type at full size
PHONE_MIN_PX = 14        # smallest type once scaled to PHONE
MAX_BYTES = 64 * 1024
TILE = 30
PLATE_W = 120
DJ_MONO = '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf'
MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace'  # --mia-font-mono (brand.css)

# class: (font size, bold, mono); every <text> of a figure carries one of these classes
CLASSES = {'lb': (18, True, False), 'tx': (18, False, False), 'em': (19, True, False), 'cd': (18, False, True),
           'rw': (18, False, False), 'rv': (18, True, False), 'nm': (18, False, False), 'tt': (18, True, False)}

_mono = {}


def measure(s, cls):
    size, bold, mono = CLASSES[cls]
    if not mono:
        return rh.measure(s, size, bold)
    from PIL import ImageFont
    if size not in _mono:
        _mono[size] = ImageFont.truetype(DJ_MONO, size)
    wide = sum(1 for c in s if ord(c) >= 0x2E80)
    rest = ''.join(c for c in s if ord(c) < 0x2E80)
    return (_mono[size].getlength(rest) if rest else 0) + wide * size


def allowance(x):
    """Width a line starting at x may take: it must end inside the 324 px column's padding once scaled."""
    return W - PAD - x


def fits(s, cls, x):
    return measure(s, cls) * (1 + rh.HEADROOM) <= allowance(x) + 1e-6


def wrap(text, cls, x):
    """Greedy wrap at spaces into lines that fit allowance(x); a word too long on its own is refused."""
    out, cur = [], ''
    for word in text.split(' '):
        cand = f'{cur} {word}' if cur else word
        if fits(cand, cls, x):
            cur = cand
            continue
        if not cur:
            raise SystemExit(f'readme_figures: {word!r} does not fit {allowance(x):.0f} px at {cls}')
        out.append(cur)
        cur = word
        if not fits(cur, cls, x):
            raise SystemExit(f'readme_figures: {word!r} does not fit {allowance(x):.0f} px at {cls}')
    if cur:
        out.append(cur)
    return out


def esc(s):
    return html.escape(s, quote=True)


# ------------------------------------------------------------------------------------------------ inputs
def _read(root, rel):
    with open(os.path.join(rh._base(root, rel), rel), encoding='utf-8') as f:
        return f.read()


def transcript(root, name):
    return json.loads(_read(root, f'{RECORDINGS}/{name}.json'))


def said(tr):
    """Every string a transcript holds (prompts, tool args, results, answers, human steps, header)."""
    parts = [str(v) for s in tr.get('steps', []) for v in s.values() if isinstance(v, str)]
    parts += [x for s in tr.get('steps', []) for v in s.values() if isinstance(v, list) for x in v
              if isinstance(x, str)]
    parts += [str(tr.get(k, '')) for k in ('client', 'data')]
    parts += [h for h in tr.get('human_steps', []) if isinstance(h, str)]
    return ' '.join(' '.join(p.split()) for p in parts)


def registry_ids(root=REPO):
    """Connector ids in the registry's order: each CONNECTORS class, its module, that module's SOURCE."""
    text = _read(root, REGISTRY)
    modules = dict((cls, mod) for mod, cls in re.findall(r'^from mia\.connectors\.(\w+) import (\w+)$', text, re.M))
    body = re.search(r'^CONNECTORS:[^=]*=\s*\((.*?)^\)', text, re.M | re.S).group(1)
    out = []
    for cls in re.findall(r'(\w+),', body):
        mod = modules[cls]
        src = _read(root, f'{CONNECTORS_DIR}/{mod}/connector.py')
        m = re.search(r'^SOURCE: Final = "([a-z0-9_]+)"', src, re.M)
        out.append(m.group(1) if m else mod)
    return out


def tile_sources(root=REPO):
    """[(group title, [(id, name)])] of the source map: the README groups, which must hold exactly the
    registry's connectors minus the built-in ones."""
    grid = json.loads(_read(root, rh.GRID))
    groups = [(c['title'], [(s['id'], s['name']) for s in c['sources']]) for c in rh.readme_categories(grid)]
    want = [i for i in registry_ids(root) if i not in NOT_A_TILE]
    have = [i for _, ss in groups for i, _ in ss]
    if sorted(want) != sorted(have):
        raise SystemExit(f'readme_figures: the source groups ({", ".join(sorted(have))}) are not the registry\'s '
                         f'connectors minus {", ".join(sorted(NOT_A_TILE))} ({", ".join(sorted(want))})')
    return groups


# ------------------------------------------------------------------------------------------------ layout
class Fig:
    """A one-column figure: blocks of a label and lines, stacked top to bottom."""

    def __init__(self, name, theme, pal):
        self.name, self.theme, self.pal = name, theme, pal
        self.body, self.y = [], PAD

    def text(self, x, y, s, cls, extra=''):
        if not fits(s, cls, x):
            raise SystemExit(f'readme_figures: {self.name}: {s!r} is wider than the {PHONE} px column allows')
        self.body.append(f'<text x="{x:.1f}" y="{y:.1f}" class="{cls}"{extra}>{esc(s)}</text>')

    def lines(self, text, cls, x=PAD + 14, gap=6):
        size = CLASSES[cls][0]
        for line in wrap(text, cls, x):
            self.y += size
            self.text(x, self.y, line, cls)
            self.y += gap

    def block(self, label, parts):
        """A card: a brass label, then (kind, text) parts: 'tx' prose, 'em' the finding, 'cd' code."""
        top = self.y
        start = len(self.body)
        self.y += 14
        self.lines(label, 'lb', gap=8)
        for cls, s in parts:
            self.lines(s, cls)
        self.y += 8
        card = (f'<rect x="{PAD - 2}" y="{top:.1f}" width="{W - 2 * PAD + 4}" height="{self.y - top:.1f}" '
                f'rx="10" class="card"/>')
        self.body.insert(start, card)
        self.y += 14

    def rows(self, label, rows):
        """A card with a label and right-aligned values: rows of (name, value)."""
        top = self.y
        start = len(self.body)
        self.y += 14
        self.lines(label, 'lb', gap=8)
        for name, value in rows:
            self.y += CLASSES['rw'][0]
            vx = W - PAD - 14 - measure(value, 'rv') * (1 + rh.HEADROOM)
            if measure(name, 'rw') * (1 + rh.HEADROOM) > vx - (PAD + 14) - 8:
                self.text(PAD + 14, self.y, name, 'rw')  # a long name: its value goes on the next line
                self.y += CLASSES['rw'][0] + 4
            else:
                self.text(PAD + 14, self.y, name, 'rw')
            self.text(vx, self.y, value, 'rv')
            self.y += 8
        self.y += 8
        self.body.insert(start, f'<rect x="{PAD - 2}" y="{top:.1f}" width="{W - 2 * PAD + 4}" '
                                f'height="{self.y - top:.1f}" rx="10" class="card"/>')
        self.y += 14

    def arrow(self):
        x = W / 2
        self.body.append(f'<path d="M{x:.1f} {self.y - 12:.1f}V{self.y + 2:.1f}M{x - 5:.1f} {self.y - 3:.1f}'
                         f'L{x:.1f} {self.y + 2:.1f}L{x + 5:.1f} {self.y - 3:.1f}" class="ar"/>')
        self.y += 6

    def finish(self, title, desc, root_attr=''):
        p = self.pal
        size = {c: v[0] for c, v in CLASSES.items()}
        css = [f'text{{font-family:{rh.SANS}}}',
               f'.lb{{font-size:{size["lb"]}px;font-weight:700;fill:{p["brass"]};letter-spacing:.5px}}',
               f'.tx{{font-size:{size["tx"]}px;fill:{p["soft"]}}}',
               f'.em{{font-size:{size["em"]}px;font-weight:700;fill:{p["text"]}}}',
               f'.cd{{font-size:{size["cd"]}px;font-family:{MONO};fill:{p["text"]}}}',
               f'.rw{{font-size:{size["rw"]}px;fill:{p["soft"]}}}',
               f'.rv{{font-size:{size["rv"]}px;font-weight:700;fill:{p["brass"]}}}',
               f'.nm{{font-size:{size["nm"]}px;fill:{p["text"]}}}',
               f'.tt{{font-size:{size["tt"]}px;font-weight:700;fill:{p["tile_text"]}}}',
               f'.card{{fill:{p["card"]};stroke:{p["card_edge"]}}}',
               f'.tl{{fill:{p["tile"]};stroke:{p["tile_edge"]}}}',
               f'.ar{{fill:none;stroke:{p["brass"]};stroke-width:2;stroke-linecap:round;stroke-linejoin:round}}']
        h = round(self.y + PAD - 14)
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{h}" viewBox="0 0 {W} {h}" role="img" '
               f'aria-labelledby="f-t f-d" data-figure="{self.name}"{root_attr}>\n'
               f'<!-- SPDX-License-Identifier: AGPL-3.0-only -->\n'
               f'<!-- Generated by infra/scripts/readme_figures.py ({self.name}, {self.theme}); do not edit. -->\n'
               f'<title id="f-t">{esc(title)}</title>\n<desc id="f-d">{esc(desc)}</desc>\n'
               f'<defs><style>\n' + '\n'.join(css) + '\n</style></defs>\n'
               f'<rect width="{W}" height="{h}" rx="12" fill="{p["bg"]}"/>\n' + '\n'.join(self.body) + '\n</svg>\n')
        if len(svg.encode()) > MAX_BYTES:
            raise SystemExit(f'readme_figures: {self.name} {self.theme} is {len(svg.encode())} bytes, over {MAX_BYTES}')
        return svg


def quote(tr, text):
    """`text` as the transcript says it (whitespace aside), else the build stops (J-05: only recorded lines)."""
    if ' '.join(text.split()) not in said(tr):
        raise SystemExit(f'readme_figures: {text!r} is not in the {tr.get("name")} transcript')
    return text


def _answer(tr):
    return [s for s in tr['steps'] if s.get('kind') == 'text'][-1]['text']


def _prompt(tr):
    return next(s['text'] for s in tr['steps'] if s.get('kind') == 'prompt')


def _first_sentence(s):
    return re.match(r'[^?.]*[?.]', s).group()


def _tools(tr):
    return [s for s in tr['steps'] if s.get('kind') == 'tool']


# ------------------------------------------------------------------------------------------------ figures
def questions(root, theme, pal):
    weekly, changed = transcript(root, 'REC-6'), transcript(root, 'REC-5')
    f = Fig('questions', theme, pal)
    f.block('YOU ASK', [('em', quote(weekly, _first_sentence(_prompt(weekly))))])
    table = r'^\| \*?(\w[\w ]*\w)\*? \| [^|]+ \| [^|]+ \| [^|]+ \| (?:\*\*)?([^|*]+?)(?:\*\*)? \|$'
    rows = [(n, v) for n, v in re.findall(table, _answer(weekly), re.M) if n != 'App']
    if not rows:
        raise SystemExit('readme_figures: REC-6 has no "Left" column')
    period = re.search(r'This week is (\d{4}-\d\d-\d\d to \d{4}-\d\d-\d\d)', _prompt(weekly)).group(1)
    f.rows(f'LEFT, {period}, USD', [(quote(weekly, n), quote(weekly, v)) for n, v in rows])
    claim = re.search(r'Cedar Ritual kept about [^.]*?Mossy Riddle about \$[\d,]+', _answer(weekly)).group()
    f.block('YOUR AGENT ANSWERS', [('tx', quote(weekly, claim))])
    f.y += 10
    f.block('YOU ASK', [('em', quote(changed, _first_sentence(_prompt(changed))))])
    as_of = next(re.search(r'as_of: "([^"]+)"', t['args']).group(1) for t in _tools(changed) if 'as_of' in t['args'])
    f.block('IT READS MIA AS OF', [('cd', quote(changed, f'as_of: "{as_of}"'))])
    knew = re.search(r'MIA learned almost nothing [^.]*\. It pulled data on [^.]*\.', _answer(changed)).group()
    shipped = re.match(r'Last week, [^.]*\.\d+\.\d+\.', _answer(changed)).group()
    f.block('YOUR AGENT ANSWERS', [('tx', quote(changed, shipped)), ('tx', quote(changed, knew))])
    title = 'Two questions your agent answered from MIA'
    desc = (f'Asked "{_first_sentence(_prompt(weekly))}", the agent lists what each app kept after ad spend and '
            f'refunds for {period}: ' + ', '.join(f'{n} {v}' for n, v in rows) + f'. {claim}. Asked '
            f'"{_first_sentence(_prompt(changed))}", it reads MIA as of {as_of}: {shipped} {knew}')
    return f.finish(title, desc)


def memory(root, theme, pal):
    tr = transcript(root, 'REC-3')
    f = Fig('memory', theme, pal)
    answer = _answer(tr)
    decision = re.search(r'A team decision saved in MIA\'s project notes already says this: ([^.]*)\.', answer)
    f.block('CONVERSATION ONE', [('tx', quote(tr, 'asked why the revenue dropped and saved the decision as a note'))])
    f.arrow()
    f.block('YOU', [('tx', quote(tr, "approved the note on MIA's Memory page"))])
    f.arrow()
    f.block('NEXT CONVERSATION', [('em', quote(tr, _first_sentence(_prompt(tr))))])
    read = next(t for t in _tools(tr) if t['name'] == 'memory_read')
    slug = re.search(r"slugs: \['(\w+)'\]", read['args']).group(1)
    f.block('IT READS THE NOTE', [('cd', quote(tr, 'memory_read')), ('cd', f"slugs: ['{quote(tr, slug)}']"),
                                          ('tx', quote(tr, decision.group(1)))])
    headline = re.match(r'\*\*([^*]+)\*\*', answer).group(1)
    f.block('IT ANSWERS', [('em', quote(tr, headline))])
    title = 'Project memory carries a decision into the next conversation'
    desc = (f'Conversation one saved a decision as a note, approved on MIA\'s Memory page. In conversation two, '
            f'asked "{_first_sentence(_prompt(tr))}", the agent reads the {slug} note ("{decision.group(1)}") '
            f'and answers: {headline}')
    return f.finish(title, desc)


def setup(root, theme, pal):
    tr = transcript(root, 'REC-0')
    f = Fig('setup', theme, pal)
    cmd = next(s['cmd'] for s in tr['steps'] if s.get('kind') == 'shell')
    first = ' '.join(cmd.split()[:5])  # docker run -d --name mia
    f.block('YOU START MIA', [('cd', quote(tr, first) + ' …')])
    f.arrow()
    f.block('YOU ASK YOUR AGENT', [('em', quote(tr, 'Set up MIA with the demo data'))])
    f.arrow()
    human = re.search(r"opened MIA's setup page: (.*)", next(s['text'] for s in tr['steps']
                                                          if s.get('kind') == 'human')).group(1)
    f.block("YOU, ON MIA'S OWN PAGE", [('tx', quote(tr, human))])
    f.arrow()
    names = []
    for t in _tools(tr):
        if t['name'] not in names:
            names.append(t['name'])
    f.block('YOUR AGENT CALLS MIA', [('cd', ', '.join(names[:3])), ('cd', ', '.join(names[3:]))])
    f.arrow()
    first_answer = re.search(r'\*\*(Cedar Ritual earned the most in September 2026: about \S+ net of refunds)', _answer(tr)).group(1)
    f.block('THE FIRST ANSWER', [('em', quote(tr, first_answer))])
    title = 'From docker run to the first answer'
    desc = (f'You start MIA with docker run and ask your agent to set it up with the demo data. On MIA\'s own page '
            f'you {human}. The agent calls {", ".join(names)}, then answers: {first_answer}.')
    return f.finish(title, desc)


SOON = 'soon'  # the tag after a source that cannot be connected in this version (P25.23)


def soon_ids(root=REPO):
    """The sources the grid flags `soon`: built, no scheduled sync in this version (readme:truth holds them equal
    to infra/scripts/source_status.py)."""
    grid = json.loads(_read(root, rh.GRID))
    return {s['id'] for c in rh.readme_categories(grid) for s in c['sources'] if s.get('soon')}


def sources(root, theme, pal, mode=None):
    cfg = rh.load(root, mode)
    groups = tile_sources(root)
    soon = soon_ids(root)
    f = Fig('sources', theme, pal)
    ph = PLATE_W * 188.2 / 321.52
    f.body.append(rh.nested(cfg['plates'][theme], (W - PLATE_W) / 2, f.y, PLATE_W, ph, 'data-nameplate="mia"'))
    f.y += ph + 10
    f.lines('MIA reads these sources into your own server:', 'tx', x=PAD)
    f.y += 6
    for title, items in groups:
        f.y += 12
        f.lines(rh.group_label(title), 'lb', x=PAD, gap=8)
        for pid, name in items:
            ty = f.y
            tile = rh.tile(_TileDoc(), cfg, pid, PAD, ty, TILE)
            f.body.append(f'<g data-source="{pid}"' + (' data-soon="true"' if pid in soon else '') + f'>{tile}')
            f.text(PAD + TILE + 12, ty + TILE / 2 + 6.5, name, 'nm')
            extra = 0
            if pid in soon:
                tx = PAD + TILE + 12 + measure(name, 'nm') * (1 + rh.HEADROOM) + 8
                if fits(SOON, 'lb', tx):
                    f.text(tx, ty + TILE / 2 + 6.5, SOON, 'lb')
                else:  # a long name: the tag goes under it
                    extra = CLASSES['lb'][0] + 6
                    f.text(PAD + TILE + 12, ty + TILE / 2 + 6.5 + extra, SOON, 'lb')
            f.body.append('</g>')
            f.y += extra
            f.y += TILE + 8
    f.y += 12
    f.lines('Exchange rates: ECB reference rates, built in.', 'tx', x=PAD)
    if soon:
        f.y += 6
        f.lines(f'{SOON.capitalize()}: built, but not connectable in this version (no scheduled sync yet).', 'tx',
                x=PAD)
    f.y += 14
    names = ', '.join(n for _, ss in groups for i, n in ss if i not in soon)
    later = ', '.join(n for _, ss in groups for i, n in ss if i in soon)
    desc = f'MIA reads {names} into your own server; ECB exchange rates are built in.'
    if later:
        desc += f' Soon, built but not connectable in this version: {later}.'
    return f.finish('The sources MIA reads', desc, f' data-marks="{cfg["mode"]}"')


class _TileDoc:
    """The hero's tile() text hook with the figure's type size (a text tile reads its short form)."""
    size = {'tt': CLASSES['tt'][0]}

    def text(self, x, y, runs, box, cls, anchor='start', ls=0.0):
        s = ''.join(r[0] for r in runs)
        a = f' text-anchor="{anchor}"' if anchor != 'start' else ''
        return f'<text x="{x:.1f}" y="{y - 1:.1f}"{a} class="tt">{esc(s)}</text>'


HOW = (
    ('YOUR SOURCES', 'Ads, revenue, stores, analytics, ad revenue and attribution, read with your own keys.'),
    ('MIA, ON YOUR SERVER', 'Keeps every version in DuckDB and Parquet. MIA does not compute metrics.'),
    ('ONE MCP SERVER', 'Your agent reads the rows, each result with its provenance.'),
    ('YOUR AGENT', 'Does the analysis and may propose an ad change.'),
    ('YOU', "Approve each change on MIA's own page. MIA applies it and reads it back."),
)


def how_it_works(root, theme, pal):
    f = Fig('how-it-works', theme, pal)
    for n, (label, text) in enumerate(HOW):
        if n:
            f.arrow()
        f.block(label, [('tx', text)])
    desc = ' '.join(f'{label.capitalize()}: {text}' for label, text in HOW)
    return f.finish('How MIA works', desc)


BUILDERS = {'questions': questions, 'memory': memory, 'setup': setup, 'sources': sources,
            'how-it-works': how_it_works}


def files(name):
    return {'light': f'{OUT}/{name}.svg', 'dark': f'{OUT}/{name}-dark.svg'}


def build(root=REPO, names=NAMES):
    """{repo path: svg text} of the named figures, light and dark."""
    tokens = json.loads(_read(root, rh.TOKENS))
    out = {}
    for name in names:
        for theme, rel in files(name).items():
            out[rel] = BUILDERS[name](root, theme, rh.palette(tokens, theme))
    return out


def expected(root=REPO, name=None):
    """media.py's re-render check: the files a fresh build of `name` (or of every figure) writes."""
    return build(root, (name,) if name else NAMES)


# ------------------------------------------------------------------------------------------------ checks
def _texts(svg):
    tree = ET.fromstring(svg)
    for el in tree.iter():
        if el.tag.endswith('}text') and el.get('class') in CLASSES:
            yield el, ''.join(el.itertext())


def line_problems(svg):
    """J-35: every line fits the 324 px column (with headroom) once the figure is scaled to it, and the
    smallest type stays readable there."""
    out = []
    vb =float(re.search(r'viewBox="0 0 ([\d.]+) ', svg).group(1))
    for el, s in _texts(svg):
        x = float(el.get('x'))
        cls = el.get('class')
        if el.get('text-anchor') == 'middle':
            continue  # a tile's short form, centred in its tile
        if measure(s, cls) * (1 + rh.HEADROOM) > (vb - PAD - x) + 1e-6:
            out.append(f'line "{s}" is longer than the {PHONE} px allowance')
    sizes = [CLASSES[c][0] for c in {el.get('class') for el, _ in _texts(svg)}]
    if sizes:
        phone = min(sizes) * PHONE / vb
        if min(sizes) < MIN_PX or phone + 1e-9 < PHONE_MIN_PX:
            out.append(f'smallest type {min(sizes)} px renders at {phone:.1f} px at {PHONE} px '
                       f'(minimum {PHONE_MIN_PX})')
    return out


def number_problems(svg, sources_text):
    """A number in the figure that none of its transcripts holds."""
    import media
    have = set(rh.NUM.findall(sources_text))
    shown = ' '.join(media.visible_text(svg))
    return [f'the number {n} is not in its transcript' for n in sorted(set(rh.NUM.findall(shown)) - have)]


def source_problems(svg, root=REPO):
    """The source map lists exactly the registry's connectors minus the built-in ones; ECB is text."""
    want = sorted(i for i in registry_ids(root) if i not in NOT_A_TILE)
    have = sorted(re.findall(r'data-source="([\w-]+)"', svg))
    out = []
    if have != want:
        out.append(f'source tiles {have} are not the registry\'s connectors minus ECB {want}')
    if 'data-source="ecb_fx"' in svg or 'data-mark="ecb_fx"' in svg:
        out.append('ECB is drawn as a source tile; it is built in and shown as text')
    import media
    if 'ECB' not in ' '.join(media.visible_text(svg)):
        out.append('the built-in ECB rates are not named in text')
    tagged = sorted(re.findall(r'data-source="([\w-]+)" data-soon="true"', svg))
    if tagged != sorted(soon_ids(root)):
        out.append(f'sources tagged soon {tagged} are not the grid\'s soon sources {sorted(soon_ids(root))}')
    shown = len(re.findall(rf'class="lb">{SOON}</text>', svg))
    if shown != len(tagged):
        out.append(f'{len(tagged)} sources tagged soon, {shown} visible "{SOON}" tags')
    return out


def problems(root=REPO, names=NAMES):
    """Everything this file holds the figures to."""
    out = []
    for name in names:
        text = ' '.join(said(transcript(root, t)) for t in TRANSCRIPTS[name])
        for rel in files(name).values():
            path = os.path.join(root, rel)
            if not os.path.isfile(path):
                out.append(f'{rel}: missing (run {GENERATOR} --name {name})')
                continue
            with open(path, 'rb') as fh:
                data = fh.read()
            svg = data.decode('utf-8')
            found = line_problems(svg)
            if len(data) > MAX_BYTES:
                found.append(f'{len(data)} bytes, over {MAX_BYTES}')
            if '@keyframes' in svg:
                found.append('animated; the section figures are still')
            if TRANSCRIPTS[name]:
                found += number_problems(svg, text)
            if name == 'sources':
                found += source_problems(svg, root) + rh.mark_problems(svg, root)
            out += [f'{rel}: {p}' for p in found]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='P25.04: the README section figures')
    ap.add_argument('--name', choices=NAMES, help='build one figure (default: every figure)')
    ap.add_argument('--check', action='store_true', help='fail when a file differs from a fresh build')
    ap.add_argument('--root', default=REPO, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    names = (a.name,) if a.name else NAMES
    built = build(root, names)
    if a.check:
        found = [f'{rel}: differs from a fresh build (run {GENERATOR})' for rel, text in built.items()
                 if not os.path.isfile(os.path.join(root, rel))
                 or open(os.path.join(root, rel), encoding='utf-8').read() != text] + problems(root, names)
        for p in found:
            print(f'FAIL {p}')
        if not found:
            print('readme_figures PASS')
        return 1 if found else 0
    for rel, text in built.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
        print(f'wrote {rel} ({len(text.encode())} bytes)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
