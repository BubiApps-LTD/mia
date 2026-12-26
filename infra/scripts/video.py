#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The product video and its 15 s loop (P25.07, ADR-0061, ADR-0057; storyboard: the media plan, section 8).

Writes a HyperFrames project (pinned at HYPERFRAMES, telemetry off) from the committed recordings and the
README panel stills, and renders it on the dev box:

  docs/assets/video/demo/index.html     the film, 1920 x 1080, FILM_SECONDS long, dark only
  docs/assets/video/loop15/index.html   the loop, 1280 x 720, LOOP_SECONDS long; its first and last frames are
                                        the complete finding (question, reads and answer on screen)
  docs/assets/video/captions.json       every caption and window line with the recording it comes from
  docs/assets/video/demo/assets/        copies of the images the film shows (git-ignored; HyperFrames reads
                                        nothing above a project folder)
  docs/assets/video/build/              the renders (git-ignored): demo.mp4, loop15.mp4, loop15-poster.png and
                                        renders.json (sizes, durations, SHA-256, the composition hashes)

Every caption and every agent-window line is quoted from a transcript (docs/assets/recordings/REC-n.json); the
build refuses a line it cannot find there. The only other words on screen are the opening note, the end card
(CARDS) and a shortened span's label, whose real duration is read from the transcript. The client is named as
text from the transcript header; no vendor chat interface is drawn. The source map is the README's
sources figure (it reads the ADR-0057 flag), placed as one still layer: no tween, transition or transform
reaches it or a parent. No audio track; no music. Renders upload as a release asset only by the owner.

Usage: video.py                 write the project files (the composition is a pure function of its inputs)
       video.py --check         exit 1 when a file differs from a fresh build, a rule here breaks, or a render
                                in docs/assets/video/build/ breaks its rules (duration, audio, size, loop seam)
       video.py render          check with HyperFrames, render both compositions, encode, write the poster
"""
import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import readme_hero as rh  # noqa: E402

HYPERFRAMES = 'hyperframes@0.10.46'
VIDEO = 'docs/assets/video'
PROJECT = f'{VIDEO}/demo'
LOOP_PROJECT = f'{VIDEO}/loop15'
BUILD = f'{VIDEO}/build'
RECORDINGS = 'docs/assets/recordings'
FILES = {'film': f'{PROJECT}/index.html', 'loop': f'{LOOP_PROJECT}/index.html', 'captions': f'{VIDEO}/captions.json'}
RENDERS = {'film': f'{BUILD}/demo.mp4', 'loop': f'{BUILD}/loop15.mp4', 'poster': f'{BUILD}/loop15-poster.png',
           'record': f'{BUILD}/renders.json'}
GENERATOR = 'python3 infra/scripts/video.py'
STILLS = {'memory': 'docs/assets/readme/panel-memory-dark.png',
          'approvals': 'docs/assets/readme/panel-approvals-dark.png'}
SOURCES_FIGURE = 'docs/assets/readme/sources-dark.svg'
NAMEPLATE = 'docs/assets/brand/mia-logo-dark.svg'
FLAG = rh.FLAG
GSAP = 'https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js'  # served from HyperFrames' own vendored copy

FILM_SECONDS = 80
FILM_RANGE = (60.0, 90.0)
LOOP_SECONDS = 15
FPS = 30
FILM_MAX_BYTES = 10 * 1024 * 1024
LOOP_MAX_BYTES = 3 * 1024 * 1024
POSTER_MAX_BYTES = 512 * 1024
SEAM_TOLERANCE = 1.0            # mean absolute difference (0-255, grey 160 x 90) between the loop's two ends
FILM_W, FILM_H = 1920, 1080
LOOP_W, LOOP_H = 1280, 720
MIN_UI_PX = 26                  # at 1080 p (the HyperFrames launch reference); scaled to the frame height
MIN_CAPTION_PX = 42
SANS = "'Inter', sans-serif"
MONO = "'JetBrains Mono', monospace"

CARDS = {
    'open': "Recorded on MIA's demo data: three fictional apps.",
    'repo': 'github.com/BubiApps-LTD/mia',
    'trust': 'Self-hosted · Open source (AGPL-3.0) · No telemetry · Any MCP client',
}


# ------------------------------------------------------------------------------------------------ transcripts
def _read(root, rel):
    with open(os.path.join(rh._base(root, rel), rel), encoding='utf-8') as f:
        return f.read()


def plain(text):
    """Transcript text as shown: markdown emphasis and code marks dropped, whitespace collapsed."""
    return ' '.join(re.sub(r'\*\*|`', '', text).split())


def transcript(root, rec):
    return json.loads(_read(root, f'{RECORDINGS}/{rec}.json'))


def corpus(tr):
    """Every string a viewer may be shown from one transcript, as plain text."""
    out = []
    for s in tr.get('steps', []):
        k = s.get('kind')
        if k == 'tool':
            out.append(f'{s.get("name", "")} {s.get("args", "")}')
        for key in ('text', 'cmd'):
            if isinstance(s.get(key), str):
                out.append(s[key])
        for key in ('lines', 'out'):
            v = s.get(key)
            if isinstance(v, str) and v.startswith('['):
                try:
                    import ast
                    v = ast.literal_eval(v)
                except (ValueError, SyntaxError):
                    v = [v]
            if isinstance(v, list):
                out += [x for x in v if isinstance(x, str)]
    return [plain(x) for x in out]


def found_in(text, rec_corpus):
    """A shown line is in its transcript: verbatim (as plain text), or its start when it ends in an ellipsis."""
    want = plain(text)
    if want.endswith('…'):
        want = want[:-1].rstrip()
    return bool(want) and any(want in line for line in rec_corpus)


def real_seconds(tr):
    ts = [float(s['t']) for s in tr.get('steps', []) if s.get('t') not in (None, '')]
    return round(max(ts) - min(ts)) if ts else 0


class Quote:
    """Lines quoted from the recordings; a line that is not in its transcript stops the build."""

    def __init__(self, root):
        self.root, self.cache = root, {}

    def tr(self, rec):
        if rec not in self.cache:
            t = transcript(self.root, rec)
            self.cache[rec] = (t, corpus(t))
        return self.cache[rec]

    def __call__(self, rec, text):
        if not found_in(text, self.tr(rec)[1]):
            raise SystemExit(f'video.py: "{text}" is not in {RECORDINGS}/{rec}.json')
        return {'source': rec, 'text': plain(text)}

    def tool(self, rec, name, contains='', width=64):
        """`name args` of the first call of `name` whose arguments hold `contains`, cut to `width` characters."""
        for s in self.tr(rec)[0].get('steps', []):
            if s.get('kind') == 'tool' and s.get('name') == name and contains in s.get('args', ''):
                line = plain(f'{name} {s.get("args", "")}')
                if len(line) > width:
                    line = line[:width - 1].rstrip() + '…'
                return self(rec, line)
        raise SystemExit(f'video.py: no {name} call holding {contains!r} in {rec}')


# ------------------------------------------------------------------------------------------------ the story
def story(root):
    """The scenes of the film and the loop: times in seconds, lines and captions quoted from the recordings."""
    q = Quote(root)
    rec0, rec2, rec1 = q.tr('REC-0')[0], q.tr('REC-2')[0], q.tr('REC-1')[0]
    film = [
        {'id': 'open', 'kind': 'card', 'start': 0, 'dur': 6, 'card': CARDS['open'],
         'captions': [dict(q('REC-2', 'Release 4.12.0 broke the trial button on Android.'), at=0.6)]},
        {'id': 'sources', 'kind': 'sources', 'start': 6, 'dur': 7,
         'lines': [q('REC-2', 'walk me through the evidence: revenue, installs, trials, the store release, '
                              'analytics and the code.')],
         'captions': [dict(q('REC-2', 'Why is Saffron Ladder earning less than my other apps?'), at=0.3)]},
        {'id': 'setup', 'kind': 'session', 'start': 13, 'dur': 12, 'rec': 'REC-0', 'client': rec0['client'],
         'span': real_seconds(rec0),
         'lines': [
             dict(q('REC-0', 'Set up MIA with the demo data, with the demo window pinned to end on 2026-09-30.'),
                  cls='prompt'),
             dict(q.tool('REC-0', 'setup_step'), cls='tool'),
             dict(q.tool('REC-0', 'setup_admin_link'), cls='tool'),
             dict(q('REC-0', "opened MIA's setup page: set the password, saved the key backup, allowed this agent"),
                  cls='human'),
             dict(q.tool('REC-0', 'setup_status'), cls='tool'),
             dict(q('REC-0', 'The demo load is running, and MIA shows nothing left for you to do on its page.'),
                  cls='answer'),
         ],
         'captions': [dict(q('REC-0', "opened MIA's setup page: set the password, saved the key backup, "
                                      "allowed this agent"), at=4.2)]},
        {'id': 'question', 'kind': 'session', 'start': 25, 'dur': 24, 'rec': 'REC-2', 'client': rec2['client'],
         'span': real_seconds(rec2),
         'lines': [
             dict(q('REC-2', 'Why is Saffron Ladder earning less than my other apps? Compare July with September '
                             '2026 and walk me through the evidence: revenue, installs, trials, the store release, '
                             'analytics and the code.'), cls='prompt'),
             dict(q.tool('REC-2', 'project_resolve'), cls='tool'),
             dict(q.tool('REC-2', 'project_overview'), cls='tool'),
             dict(q.tool('REC-2', 'sql_query', 'fx_rates'), cls='tool'),
             dict(q('REC-2', 'Saffron runs at ~€4.2k/month vs €10–12k for the other two, and fell 21% Jul→Sep.'),
                  cls='answer'),
             dict(q.tool('REC-2', 'sql_query', 'first_ti'), cls='tool'),
             dict(q('REC-2', 'The break is Android-only: Play installs are flat (2,015 → 2,169) but Play trial '
                             'starts fell 141 → 44.'), cls='answer'),
             dict(q.tool('REC-2', 'sql_query', 'release_state'), cls='tool'),
             dict(q.tool('REC-2', 'repo_log'), cls='tool'),
             dict(q('REC-2', 'Prime suspect: commit 3c5d1e40 "paywall: preselect the annual trial plan (#212)", '
                             'shipped in 4.12.0.'), cls='answer'),
             dict(q.tool('REC-2', 'repo_read', 'usePaywallPack'), cls='tool'),
         ],
         'captions': [
             dict(q('REC-2', 'Why is Saffron Ladder earning less than my other apps?'), at=0.3),
             dict(q('REC-2', 'The break is Android-only: Play installs are flat (2,015 → 2,169) but Play trial '
                             'starts fell 141 → 44.'), at=13.9),
             dict(q('REC-2', 'Prime suspect: commit 3c5d1e40 "paywall: preselect the annual trial plan (#212)", '
                             'shipped in 4.12.0.'), at=20.7)]},
        {'id': 'answer', 'kind': 'session', 'start': 49, 'dur': 8, 'rec': 'REC-2', 'client': rec2['client'],
         'lines': [
             dict(q('REC-2', 'Saffron Ladder has two problems, and the second one is a bug you can fix.'),
                  cls='answer'),
             dict(q('REC-2', 'Since mid-August, Android users can\'t start the free trial. Release 4.12.0 broke the '
                             'trial button on Android. That accounts for about 92% of Saffron\'s drop from July to '
                             'September.'), cls='answer'),
         ],
         'captions': [dict(q('REC-2', "Since mid-August, Android users can't start the free trial."), at=3.0)]},
        {'id': 'memory', 'kind': 'still', 'start': 57, 'dur': 8, 'still': 'memory',
         'captions': [dict(q('REC-3', "approved the decision note on MIA's Memory page"), at=0.4),
                      dict(q('REC-3', 'Pause both Android campaigns this week and leave the three iOS campaigns as '
                                      'they are.'), at=4.2)]},
        {'id': 'approval', 'kind': 'still', 'start': 65, 'dur': 8, 'still': 'approvals',
         'lines': [dict(q('REC-4', 'tiktok_ads: set_status campaign/1675261267476625535'), cls='card'),
                   dict(q('REC-4', 'status: ENABLE → DISABLE'), cls='card'),
                   dict(q('REC-4', 'Approve (password asked again)'), cls='card'),
                   dict(q('REC-4', 'Approved · applied'), cls='card')],
         'captions': [dict(q('REC-4', "opened MIA's review page and approved with the password again"), at=0.4)]},
        {'id': 'end', 'kind': 'end', 'start': 73, 'dur': 7, 'captions': []},
    ]
    loop = {'id': 'loop', 'rec': 'REC-1', 'client': rec1['client'],
            'lines': [
                dict(q('REC-1', 'Why is Saffron Ladder earning less than my other apps? Compare July with September '
                                '2026.'), cls='prompt'),
                dict(q.tool('REC-1', 'project_overview', width=56), cls='tool'),
                dict(q.tool('REC-1', 'sql_query', 'fx_r', width=56), cls='tool'),
                dict(q.tool('REC-1', 'repo_log', width=56), cls='tool'),
                dict(q.tool('REC-1', 'sql_query', 'app_builds', width=56), cls='tool'),
                dict(q.tool('REC-1', 'repo_read', 'usePaywallPack', width=56), cls='tool'),
                dict(q('REC-1', 'Google Play revenue fell 59% (€1,127 → €466) and trial starts fell 69% (141 → 44).'),
                     cls='answer'),
                dict(q('REC-1', 'The cause is PR #212, "paywall: preselect the annual trial plan"'), cls='answer'),
            ],
            # P25.19: the revenue line counts only events with an ECB rate; the answer's caveat says so
            'captions': [dict(q('REC-1', 'The cause is PR #212, "paywall: preselect the annual trial plan"'), at=0),
                         dict(q('REC-1', "Events in currencies the ECB doesn't publish are left out."), at=0)]}
    end = film[-1]['start'] + film[-1]['dur']
    if end != FILM_SECONDS:
        raise SystemExit(f'video.py: the scenes run {end} s, not {FILM_SECONDS} s')
    return film, loop


# ------------------------------------------------------------------------------------------------ composition
def esc(s):
    return html.escape(s, quote=True)


def _pal(root):
    return rh.palette(json.loads(_read(root, rh.TOKENS)), 'dark')


def _rel(path):
    """An input as the film sees it: a copy under the project's git-ignored assets/ (HyperFrames reads no file
    above the project folder); stage() makes the copies."""
    return f'assets/{os.path.basename(path)}'


def stage(root=REPO):
    """Copy the film's images (nameplate, source map, panel stills) into its assets/ folder."""
    out = os.path.join(root, PROJECT, 'assets')
    os.makedirs(out, exist_ok=True)
    for rel in (NAMEPLATE, SOURCES_FIGURE, *STILLS.values()):
        shutil.copyfile(os.path.join(root, rel), os.path.join(out, os.path.basename(rel)))


def _wrap(text, size, bold, box, mono=False):
    if mono:  # a monospace run: DejaVu Sans Mono advance is 0.602 em
        per = max(1, int(box / (size * 0.602 * (1 + rh.HEADROOM))))
        words, rows, cur = text.split(' '), [], ''
        for w in words:
            nxt = (cur + ' ' + w).strip()
            if len(nxt) <= per:
                cur = nxt
            else:
                rows.append(cur)
                cur = w
        rows.append(cur)
        return [r for r in rows if r]
    return rh.wrap(text, size, bold, box)


class Tl:
    def __init__(self):
        self.lines = []

    def fade(self, target, t, d=0.3, y=0, again=False):
        """Fade in at t; `again` for a second tween on the element (it must not paint its start at frame 0)."""
        a = '{opacity:0' + (f',y:{y}' if y else '') + '}'
        b = ('{opacity:1' + (',y:0' if y else '') + f',duration:{d},ease:"power2.out"'
             + (',immediateRender:false' if again else '') + '}')
        self.lines.append(f'tl.fromTo("#{target}",{a},{b},{t:.2f});')

    def out(self, target, t, d=0.3):
        self.lines.append(f'tl.fromTo("#{target}",{{opacity:1}},{{opacity:0,duration:{d},ease:"power2.in"}},{t:.2f});')

    def to(self, target, props, t):
        self.lines.append(f'tl.to("#{target}",{props},{t:.2f});')


def _style(pal, w, h, scale):
    px = lambda v: f'{round(v * scale)}px'  # noqa: E731
    return f'''<style>
html,body{{margin:0;width:{w}px;height:{h}px;overflow:hidden;background:{pal['bg']}}}
#root{{position:relative;width:{w}px;height:{h}px;overflow:hidden;background:{pal['bg']};font-family:{SANS};color:{pal['text']}}}
.scene{{position:absolute;inset:0}}
.win{{position:absolute;left:{px(160)};top:{px(70)};width:{px(1600)};height:{px(760)};background:{pal['card']};border:{px(2)} solid {pal['card_edge']};border-radius:{px(18)};overflow:hidden}}
.bar{{position:absolute;left:0;right:0;top:0;height:{px(64)};border-bottom:{px(2)} solid {pal['rule']};display:flex;align-items:center;justify-content:space-between;padding:0 {px(32)};font-size:{px(26)};color:{pal['muted']}}}
.bar b{{color:{pal['text']};font-weight:700}}
.body{{position:absolute;left:{px(40)};top:{px(96)};width:{px(1520)}}}
.view{{position:absolute;left:0;right:0;top:{px(66)};bottom:0;overflow:hidden}}
.ln{{margin:0 0 {px(16)};font-size:{px(30)};line-height:1.3}}
.ln.prompt{{font-weight:700}}
.ln.tool{{font-family:{MONO};font-size:{px(26)};color:{pal['brass']}}}
.ln.human{{font-size:{px(28)};color:{pal['soft']};font-style:italic}}
.ln.answer{{color:{pal['text']}}}
.ln.card{{font-size:{px(30)};margin:0 0 {px(12)}}}
.cap{{position:absolute;left:{px(192)};width:{px(1536)};top:{px(868)};text-align:center;font-size:{px(44)};font-weight:700;line-height:1.25;color:{pal['text']}}}
.note{{position:absolute;left:{px(192)};width:{px(1536)};text-align:center;font-size:{px(30)};color:{pal['muted']}}}
.caveat{{display:block;margin-top:{px(6)};font-weight:400;color:{pal['muted']}}}
.plate{{position:absolute;left:50%;top:{px(300)};width:{px(480)};margin-left:{px(-240)}}}
.still{{position:absolute;left:{px(320)};top:{px(40)};width:{px(1280)};height:{px(800)};overflow:hidden;border-radius:{px(14)};border:{px(2)} solid {pal['card_edge']}}}
.still img{{position:absolute;left:0;top:0;width:{px(1280)};height:{px(800)}}}
.side{{position:absolute;left:{px(1180)};top:{px(420)};width:{px(660)};padding:{px(24)} {px(28)};background:{pal['card']};border:{px(2)} solid {pal['brass']};border-radius:{px(14)}}}
.map{{position:absolute;left:{px(300)};top:{px(24)};height:{px(820)};width:auto}}
.ask{{position:absolute;left:{px(760)};top:{px(300)};width:{px(920)};font-size:{px(44)};font-weight:700;line-height:1.3}}
.url{{position:absolute;left:{px(192)};width:{px(1536)};top:{px(560)};text-align:center;font-family:{MONO};font-size:{px(44)};color:{pal['brass']}}}
</style>'''


def _caption_clip(sid, k, cap, start, end, tl, box_w, size):
    rows = _wrap(cap['text'], size, True, box_w)
    if len(rows) > 2:
        raise SystemExit(f'video.py: caption "{cap["text"]}" needs {len(rows)} lines; at most 2')
    cid = f'{sid}-cap{k}'
    tl.fade(f'{cid}-t', start + 0.05, 0.24)
    return (f'<div id="{cid}" class="clip" data-start="{start:.2f}" data-duration="{end - start:.2f}" '
            f'data-track-index="9" data-caption="{cap["source"]}"><p id="{cid}-t" class="cap">'
            f'{esc(cap["text"])}</p></div>')


def _captions(scene, tl, box_w=1536, size=MIN_CAPTION_PX + 2):
    out, caps = [], scene['captions']
    for k, cap in enumerate(caps):
        start = scene['start'] + cap['at']
        end = scene['start'] + caps[k + 1]['at'] if k + 1 < len(caps) else scene['start'] + scene['dur']
        out.append(_caption_clip(scene['id'], k, cap, start, end, tl, box_w, size))
    return out


def _session(scene, tl, scale=1.0, body_w=1520, view_h=694, client=None, span=None):
    """An agent window: lines appear in order and scroll up once they pass the window's height."""
    sid, n = scene['id'], len(scene['lines'])
    first, last = 0.4, scene['dur'] - 1.2
    step = min(2.5, (last - first) / max(1, n - 1))
    rows_y, y, lines = [], 0.0, []
    for k, ln in enumerate(scene['lines']):
        mono = ln['cls'] == 'tool'
        size = {'tool': 26, 'human': 28}.get(ln['cls'], 30)
        rows = _wrap(ln['text'], size, ln['cls'] == 'prompt', body_w, mono)
        h = len(rows) * size * 1.3 + 16
        rows_y.append((y, h))
        y += h
        lid = f'{sid}-l{k}'
        lines.append(f'<p id="{lid}" class="ln {ln["cls"]}" data-source="{ln["source"]}">{esc(ln["text"])}</p>')
        tl.fade(lid, scene['start'] + first + k * step, 0.12 if mono else 0.3)
    # scroll: keep the newest line inside the view
    for k, (top, h) in enumerate(rows_y):
        over = top + h - (view_h - 40)
        if over > 0:
            tl.to(f'{sid}-body', f'{{y:{-round(over * scale)},duration:0.4,ease:"power2.out"}}',
                  scene['start'] + first + k * step - 0.05)
    label = f'Real time {span} s, shown in {scene["dur"]} s' if span else 'Agent session'
    who = esc(client or scene['client'])
    return (f'<div class="win"><div class="bar"><span><b>{who}</b> · MIA over MCP</span>'
            f'<span data-span="{span or ""}">{esc(label)}</span></div>'
            f'<div class="view"><div id="{sid}-body" class="body">{"".join(lines)}</div></div></div>')


def film_html(root, film, mode):
    pal = _pal(root)
    tl = Tl()
    parts = []
    for sc in film:
        sid, t0 = sc['id'], sc['start']
        inner = ''
        if sc['kind'] == 'card':
            inner = (f'<img id="{sid}-plate" class="plate" src="{_rel(NAMEPLATE)}" alt="MIA">'
                     f'<p id="{sid}-note" class="note" style="top:{560}px">{esc(sc["card"])}</p>')
            tl.fade(f'{sid}-plate', t0 + 0.1, 0.4, 24)
            tl.fade(f'{sid}-note', t0 + 0.4, 0.3)
        elif sc['kind'] == 'sources':
            # the vendor marks: one still layer, never animated (ADR-0057)
            inner = (f'<img id="{sid}-map" class="map" data-marks="{mode}" src="{_rel(SOURCES_FIGURE)}" '
                     f'alt="Sources MIA reads">'
                     f'<p id="{sid}-ask" class="ask" data-source="{sc["lines"][0]["source"]}">'
                     f'{esc(sc["lines"][0]["text"])}</p>')
            tl.fade(f'{sid}-ask', t0 + 0.4, 0.3, 16)
        elif sc['kind'] == 'session':
            inner = f'<div id="{sid}-in">{_session(sc, tl, span=sc.get("span"))}</div>'
        elif sc['kind'] == 'still':
            img = f'<div class="still"><img id="{sid}-img" src="{_rel(STILLS[sc["still"]])}" alt=""></div>'
            tl.lines.append(f'tl.fromTo("#{sid}-img",{{scale:1}},{{scale:1.18,duration:{sc["dur"] - 0.5},'
                            f'ease:"none",transformOrigin:"30% 30%"}},{t0:.2f});')
            side = ''
            if sc.get('lines'):
                rows = ''.join(f'<p id="{sid}-c{k}" class="ln card" data-source="{ln["source"]}">'
                               f'{esc(ln["text"])}</p>' for k, ln in enumerate(sc['lines']))
                side = f'<div id="{sid}-side" class="side">{rows}</div>'
                for k in range(len(sc['lines'])):
                    tl.fade(f'{sid}-c{k}', t0 + 1.0 + 1.1 * k, 0.3)
            inner = img + side
        elif sc['kind'] == 'end':
            inner = (f'<img id="{sid}-plate" class="plate" src="{_rel(NAMEPLATE)}" alt="MIA" style="top:200px">'
                     f'<p id="{sid}-url" class="url">{esc(CARDS["repo"])}</p>'
                     f'<p id="{sid}-trust" class="note" style="top:680px">{esc(CARDS["trust"])}</p>')
            tl.fade(f'{sid}-plate', t0 + 0.1, 0.5, 24)
            tl.fade(f'{sid}-url', t0 + 0.8, 0.3)
            tl.fade(f'{sid}-trust', t0 + 1.4, 0.3)
        parts.append(f'<div id="{sid}" class="clip scene" data-start="{t0}" data-duration="{sc["dur"]}" '
                     f'data-track-index="1" data-track-kind="graphics">{inner}</div>')
    caps = [c for sc in film for c in _captions(sc, tl)]
    return _doc(root, 'main', FILM_W, FILM_H, FILM_SECONDS, 1.0, mode, parts + caps, tl,
                'MIA: the product film (P25.07)')


def loop_html(root, loop, mode):
    """The loop: frame 0 and the last frame are the complete finding; the middle replays how it was found."""
    pal = _pal(root)
    s = LOOP_H / FILM_H
    tl = Tl()
    sid = loop['id']
    lines = []
    for k, ln in enumerate(loop['lines']):
        lines.append(f'<p id="{sid}-l{k}" class="ln {ln["cls"]}" data-source="{ln["source"]}">'
                     f'{esc(ln["text"])}</p>')
    # hold the complete frame, take the reads and the answer out, bring them back one by one, rest complete
    hold, gone = 2.0, 2.5
    for k in range(1, len(loop['lines'])):
        tl.out(f'{sid}-l{k}', hold, 0.4)
    reads = [k for k, ln in enumerate(loop['lines']) if ln['cls'] == 'tool']
    answers = [k for k, ln in enumerate(loop['lines']) if ln['cls'] == 'answer']
    for j, k in enumerate(reads):
        tl.fade(f'{sid}-l{k}', gone + 0.6 + 1.3 * j, 0.12, again=True)
    for j, k in enumerate(answers):
        tl.fade(f'{sid}-l{k}', 9.0 + 0.9 * j, 0.4, again=True)
    tl.out(f'{sid}-cap', hold, 0.4)
    tl.fade(f'{sid}-cap', 10.2, 0.4, again=True)
    cap, limits = loop['captions'][0], loop['captions'][1:]
    rows = _wrap(cap['text'], 30, True, 1024)
    if len(rows) > 2:
        raise SystemExit(f'video.py: loop caption "{cap["text"]}" needs {len(rows)} lines; at most 2')
    # the caveat under the finding: its own line in the same caption block, so it leaves and returns with it
    notes = []
    for lim in limits:
        if len(_wrap(lim['text'], 29, False, 1024)) > 1:
            raise SystemExit(f'video.py: loop caveat "{lim["text"]}" needs more than one line')
        notes.append(f'<span class="caveat">{esc(lim["text"])}</span>')
    win = (f'<div class="win"><div class="bar"><span><b>{esc(loop["client"])}</b> · MIA over MCP</span>'
           f'<span>Recorded on demo data</span></div><div class="view"><div id="{sid}-body" class="body">'
           f'{"".join(lines)}</div></div></div>')
    parts = [f'<div id="{sid}" class="clip scene" data-start="0" data-duration="{LOOP_SECONDS}" '
             f'data-track-index="1" data-track-kind="graphics">{win}</div>',
             f'<div id="{sid}-c" class="clip" data-start="0" data-duration="{LOOP_SECONDS}" data-track-index="9" '
             f'data-caption="{cap["source"]}"><p id="{sid}-cap" class="cap">{esc(cap["text"])}{"".join(notes)}</p></div>']
    del pal
    return _doc(root, 'loop15', LOOP_W, LOOP_H, LOOP_SECONDS, s, mode, parts, tl, 'MIA: the 15 s loop (P25.07)')


def _doc(root, cid, w, h, seconds, scale, mode, parts, tl, title):
    pal = _pal(root)
    script = '\n'.join(tl.lines)
    return (f'<!doctype html>\n<!-- SPDX-License-Identifier: AGPL-3.0-only -->\n'
            f'<!-- Built by {GENERATOR} from {RECORDINGS}/REC-*.json and the README stills; do not edit by hand. -->\n'
            f'<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width={w}, height={h}">'
            f'<title>{esc(title)}</title>\n<script src="{GSAP}"></script>\n{_style(pal, w, h, scale)}</head>\n'
            f'<body><div id="root" data-composition-id="{cid}" data-start="0" data-duration="{seconds}" '
            f'data-width="{w}" data-height="{h}" data-fps="{FPS}" data-marks-mode="{mode}">\n'
            + '\n'.join(parts) +
            f'\n</div>\n<script>\nconst tl = gsap.timeline({{ paused: true }});\n{script}\n'
            f'window.__timelines["{cid}"] = tl;\n</script>\n</body></html>\n')


def build(root=REPO):
    """{path: text} of the project files."""
    mode = json.loads(_read(root, FLAG))['mode']
    if mode not in ('logos', 'text'):
        raise SystemExit(f'video.py: flag mode {mode!r} is neither logos nor text')
    film, loop = story(root)
    caps = {'format': 'mia-video-captions', 'version': 1,
            'film': [{'scene': sc['id'], 'start': round(sc['start'] + c['at'], 2), 'source': c['source'],
                      'text': c['text']} for sc in film for c in sc['captions']],
            'loop': [{'scene': 'loop', 'start': 0, 'source': c['source'], 'text': c['text']}
                     for c in loop['captions']],
            'lines': [{'scene': sc['id'], 'source': ln['source'], 'text': ln['text']}
                      for sc in film for ln in sc.get('lines', [])] +
                     [{'scene': 'loop', 'source': ln['source'], 'text': ln['text']} for ln in loop['lines']],
            'cards': [CARDS[k] for k in ('open', 'repo', 'trust')],
            'spans': [{'scene': sc['id'], 'source': sc['rec'], 'real_seconds': sc['span'], 'shown_seconds': sc['dur']}
                      for sc in film if sc.get('span')]}
    return {FILES['film']: film_html(root, film, mode), FILES['loop']: loop_html(root, loop, mode),
            FILES['captions']: json.dumps(caps, indent=1, ensure_ascii=False) + '\n'}


def expected(root=REPO):
    return build(root)


# ------------------------------------------------------------------------------------------------ rules
class _Tree(HTMLParser):
    """Each element's id, attributes and the ids of its ancestors."""

    VOID = {'img', 'meta', 'br', 'hr', 'input', 'link', 'source'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.nodes, self.text, self.script = [], [], [], []
        self._in = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.nodes.append((tag, a, [x[1].get('id') for x in self.stack if x[1].get('id')]))
        if tag in ('script', 'style', 'title'):
            self._in = tag
        if tag not in self.VOID:
            self.stack.append((tag, a))

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'title'):
            self._in = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self._in == 'script':
            self.script.append(data)
        elif self._in is None and data.strip():
            self.text.append((tuple(x[1].get('id') for x in self.stack), data.strip()))


def parse(text):
    t = _Tree()
    t.feed(text)
    return t


def mark_problems(rel, text):
    """ADR-0057: the vendor-mark layer and every element around it carry no tween, transition or transform."""
    tree = parse(text)
    out = []
    targets = set(re.findall(r'tl\.\w+\(\s*"#([\w-]+)"', '\n'.join(tree.script)))
    styles = '\n'.join(re.findall(r'<style>(.*?)</style>', text, re.S))
    moving = re.compile(r'transform|transition|animation|@keyframes', re.I)
    for tag, attrs, ancestors in tree.nodes:
        if 'data-marks' not in attrs:
            continue
        chain = [attrs.get('id')] + ancestors
        for eid in filter(None, chain):
            if eid in targets:
                out.append(f'{rel}: the vendor-mark layer #{attrs.get("id")} moves: a tween targets #{eid}')
        if moving.search(attrs.get('style', '')):
            out.append(f'{rel}: the vendor-mark layer #{attrs.get("id")} has a transform, transition or animation')
        for cls in attrs.get('class', '').split():
            for rule in re.findall(r'\.' + re.escape(cls) + r'\b[^{]*\{([^}]*)\}', styles):
                if moving.search(rule):
                    out.append(f'{rel}: the vendor-mark layer class .{cls} has a transform, transition or animation')
        for eid in filter(None, chain):
            for rule in re.findall(r'#' + re.escape(eid) + r'\b[^{]*\{([^}]*)\}', styles):
                if moving.search(rule):
                    out.append(f'{rel}: #{eid} around the vendor-mark layer has a transform, transition or animation')
    return out


def caption_problems(root, rel, text):
    """Every caption and window line is in the transcript it names."""
    tree = parse(text)
    sources = {}
    for tag, attrs, _ in tree.nodes:
        src = attrs.get('data-caption') or attrs.get('data-source')
        if src and attrs.get('id'):
            sources[attrs['id']] = src
    out, cache = [], {}
    for ancestors, data in tree.text:
        src = next((sources[i] for i in reversed(ancestors) if i in sources), None)
        if src is None:
            continue
        if src not in cache:
            try:
                cache[src] = corpus(transcript(root, src))
            except OSError:
                out.append(f'{rel}: names {src}, which is not a recording')
                cache[src] = []
        if not found_in(data, cache[src]):
            out.append(f'{rel}: "{data}" is not in {RECORDINGS}/{src}.json')
    return out


def captions_json_problems(root, data):
    out = []
    for key in ('film', 'loop', 'lines'):
        for c in data.get(key, []):
            try:
                said = corpus(transcript(root, c['source']))
            except OSError:
                out.append(f'{FILES["captions"]}: {c["source"]} is not a recording')
                continue
            if not found_in(c['text'], said):
                out.append(f'{FILES["captions"]}: "{c["text"]}" is not in {RECORDINGS}/{c["source"]}.json')
    for sp in data.get('spans', []):
        real = real_seconds(transcript(root, sp['source']))
        if sp['real_seconds'] != real:
            out.append(f'{FILES["captions"]}: the {sp["scene"]} span says {sp["real_seconds"]} s; '
                       f'{sp["source"]} ran {real} s')
    return out


def type_problems(rel, text, height):
    """No text under MIN_UI_PX (captions under MIN_CAPTION_PX) at 1080 p, scaled to the frame height."""
    out = []
    scale = height / FILM_H
    styles = '\n'.join(re.findall(r'<style>(.*?)</style>', text, re.S))
    for sel, body in re.findall(r'([^{}]+)\{([^}]*)\}', styles):
        for v in re.findall(r'font-size:(\d+(?:\.\d+)?)px', body):
            need = (MIN_CAPTION_PX if '.cap' in sel else MIN_UI_PX) * scale
            if float(v) + 0.5 < need:
                out.append(f'{rel}: {sel.strip()} is {v} px, under {need:.0f} px for a {height} p frame')
    return out


def problems(root=REPO):
    """The project files equal a fresh build and keep the rules; renders that exist keep theirs."""
    import media
    out = []
    try:
        built = build(root)
    except SystemExit as e:
        return [str(e)]
    ids, names = media.demo_projects(root)
    for rel, text in built.items():
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            out.append(f'{rel}: missing (run {GENERATOR})')
            continue
        with open(path, encoding='utf-8') as f:
            have = f.read()
        if have != text:
            out.append(f'{rel}: differs from a fresh build (run {GENERATOR})')
        out += media._hygiene(rel, have, ids, names)
        if rel.endswith('.html'):
            visible = '\n'.join(d for _, d in parse(have).text)
            out += media._forbidden(root, rel, visible)
            out += mark_problems(rel, have)
            out += caption_problems(root, rel, have)
            out += type_problems(rel, have, LOOP_H if rel == FILES['loop'] else FILM_H)
            if 'audio' in have.lower() and re.search(r'<audio\b', have, re.I):
                out.append(f'{rel}: has an audio element (the video carries no sound)')
        else:
            out += captions_json_problems(root, json.loads(have))
    out += render_problems(root)
    return out


# ------------------------------------------------------------------------------------------------ renders
def ffprobe(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', path],
                       capture_output=True, text=True)
    if r.returncode:
        raise ValueError(f'ffprobe cannot read {path}: {r.stderr.strip()}')
    return json.loads(r.stdout)


def probe_problems(rel, probe, size, kind):
    """Rules on one render's ffprobe output: duration, no audio stream, byte budget."""
    out = []
    dur = float(probe.get('format', {}).get('duration', 0) or 0)
    if kind == 'film':
        lo, hi = FILM_RANGE
        if not lo - 1e-6 <= dur <= hi + 1e-6:
            out.append(f'{rel}: {dur:.2f} s, outside {lo:.0f}–{hi:.0f} s')
        budget = FILM_MAX_BYTES
    else:
        if abs(dur - LOOP_SECONDS) > 1.0 / FPS + 1e-6:
            out.append(f'{rel}: {dur:.2f} s, not a {LOOP_SECONDS} s loop')
        budget = LOOP_MAX_BYTES
    if any(s.get('codec_type') == 'audio' for s in probe.get('streams', [])):
        out.append(f'{rel}: has an audio stream (the video carries no sound)')
    if not any(s.get('codec_type') == 'video' for s in probe.get('streams', [])):
        out.append(f'{rel}: has no video stream')
    if size > budget:
        out.append(f'{rel}: {size} bytes, over the {budget} byte budget')
    return out


def _grey_frames(path, w=160, h=90):
    r = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-vf', f'scale={w}:{h},format=gray', '-f', 'rawvideo',
                        '-'], capture_output=True)
    if r.returncode:
        raise ValueError(f'ffmpeg cannot decode {path}: {r.stderr.decode(errors="replace").strip()}')
    n = w * h
    data = r.stdout
    return [data[i:i + n] for i in range(0, len(data) - n + 1, n)]


def seam(path):
    """Mean absolute difference between the first and the last decoded frame."""
    frames = _grey_frames(path)
    if len(frames) < 2:
        raise ValueError(f'{path}: fewer than two frames')
    a, b = frames[0], frames[-1]
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return 'sha256:' + h.hexdigest()


def render_problems(root=REPO):
    """The renders on this machine: none is fine (they are built on the dev box); a render keeps every rule."""
    out = []
    have = {k: os.path.join(root, v) for k, v in RENDERS.items() if os.path.isfile(os.path.join(root, v))}
    if not have:
        return out
    for kind in ('film', 'loop'):
        if kind not in have:
            out.append(f'{RENDERS[kind]}: missing beside the other renders (run {GENERATOR} render)')
            continue
        try:
            out += probe_problems(RENDERS[kind], ffprobe(have[kind]), os.path.getsize(have[kind]), kind)
        except ValueError as e:
            out.append(str(e))
    if 'loop' in have:
        try:
            d = seam(have['loop'])
            if d > SEAM_TOLERANCE:
                out.append(f'{RENDERS["loop"]}: the first and last frames differ (mean {d:.2f} > {SEAM_TOLERANCE})')
        except ValueError as e:
            out.append(str(e))
    if 'poster' not in have:
        out.append(f'{RENDERS["poster"]}: missing (run {GENERATOR} render)')
    elif os.path.getsize(have['poster']) > POSTER_MAX_BYTES:
        out.append(f'{RENDERS["poster"]}: over {POSTER_MAX_BYTES} bytes')
    if 'record' in have:
        with open(have['record'], encoding='utf-8') as f:
            rec = json.load(f)
        for rel, want in rec.get('compositions', {}).items():
            p = os.path.join(root, rel)
            if os.path.isfile(p) and _sha(p) != want:
                out.append(f'{RENDERS["record"]}: rendered from an older {rel} (run {GENERATOR} render)')
    else:
        out.append(f'{RENDERS["record"]}: missing (run {GENERATOR} render)')
    return out


def write(root=REPO):
    for rel, text in build(root).items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        print(f'wrote {rel}')
    stage(root)


def _run(cmd, root):
    env = dict(os.environ, HYPERFRAMES_NO_TELEMETRY='1')
    print('+ ' + ' '.join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=root, env=env)
    if r.returncode:
        raise SystemExit(f'video.py: {cmd[0]} exited {r.returncode}')


def render(root=REPO):
    """HyperFrames check, both renders, the delivery encode (H.264, no audio, faststart) and the poster."""
    write(root)
    build_dir = os.path.join(root, BUILD)
    os.makedirs(build_dir, exist_ok=True)
    npx = ['npx', '--yes', HYPERFRAMES]
    _run(npx + ['lint', PROJECT], root)
    _run(npx + ['lint', LOOP_PROJECT], root)
    masters = {'film': f'{BUILD}/demo-master.mp4', 'loop': f'{BUILD}/loop15-master.mp4'}
    _run(npx + ['render', PROJECT, '--quality', 'delivery', '--strict', '-o', masters['film']], root)
    _run(npx + ['render', LOOP_PROJECT, '--quality', 'delivery', '--strict', '-o', masters['loop']], root)
    for kind in ('film', 'loop'):
        _run(['ffmpeg', '-y', '-v', 'error', '-i', masters[kind], '-c:v', 'libx264', '-preset', 'slow', '-crf', '20',
              '-profile:v', 'high', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', '-an', RENDERS[kind]], root)
        os.remove(os.path.join(root, masters[kind]))
    _run(['ffmpeg', '-y', '-v', 'error', '-i', RENDERS['loop'], '-frames:v', '1', RENDERS['poster']], root)
    rec = {'renderer': HYPERFRAMES, 'telemetry': 'off (HYPERFRAMES_NO_TELEMETRY=1)',
           'compositions': {rel: _sha(os.path.join(root, rel)) for rel in FILES.values()},
           'files': {}}
    for kind in ('film', 'loop', 'poster'):
        p = os.path.join(root, RENDERS[kind])
        entry = {'bytes': os.path.getsize(p), 'sha256': _sha(p)}
        if kind != 'poster':
            entry['seconds'] = round(float(ffprobe(p)['format']['duration']), 3)
        rec['files'][RENDERS[kind]] = entry
    with open(os.path.join(root, RENDERS['record']), 'w', encoding='utf-8') as f:
        json.dump(rec, f, indent=1)
        f.write('\n')
    for proj in (PROJECT, LOOP_PROJECT):
        shutil.rmtree(os.path.join(root, proj, 'renders'), ignore_errors=True)
    print(json.dumps(rec['files'], indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(description='P25.07: the product video and the 15 s loop')
    ap.add_argument('action', nargs='?', choices=('build', 'render'), default='build')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--root', default=REPO, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    if a.check:
        found = problems(root)
        for p in found:
            print(f'FAIL {p}')
        if not found:
            print('video PASS')
        return 1 if found else 0
    if a.action == 'render':
        render(root)
    else:
        write(root)
    return 0


if __name__ == '__main__':
    sys.exit(main())
