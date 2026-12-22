#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The landing's session recording (P12.13, docs/product/launch.md block 4).

A real Claude Code session against the demo data is captured once with `claude -p ... --output-format
stream-json --verbose`, each line wrapped by the capture shell as {"t": seconds since start, "e": event}.
`capture` keeps only what the viewer sees (the prompt, every MIA tool call with its provenance line, the
agent's text) with the real timing, in a small transcript file that is committed. `render` turns that
transcript into one self-contained animated SVG: CSS keyframes only, no script, no font or image from
another host, no third-party player; under `prefers-reduced-motion` every line is shown at once.
Client-internal steps (Claude Code's own tool lookups) are left out; MIA's answers are cut to their
provenance line. The display paces the answer lines (LINE_STEP); every other time is the recorded one.

Usage:
  session_recording.py capture STREAM.jsonl --prompt TEXT   writes TRANSCRIPT from a captured stream
  session_recording.py render                                writes SVG from TRANSCRIPT
  session_recording.py --check                               SVG current, small, self-contained; landing uses it
Exit: 0 clean · 1 problem
"""
import argparse
import json
import os
import re
import sys
import textwrap
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
TRANSCRIPT = 'site/recordings/demo-session.json'
SVG = 'site/public/recordings/demo-session.svg'
SVG_URL = '/recordings/demo-session.svg'
LANDING = 'site/src/content/docs/index.mdx'
TOOL_REFERENCE = 'site/src/content/docs/reference/mcp-tools.md'
MAX_BYTES = 48 * 1024
COLS = 100
LINE_H = 18
CHAR_W = 7.8
PAD = 16
TOP = 36
LEAD = 1.0  # seconds before the prompt appears
LINE_STEP = 0.08  # display pacing of the answer's lines
HOLD = 8.0  # seconds the finished session stays on screen before the loop restarts
TOKEN = re.compile(r'mia_[A-Za-z0-9_-]{20,}')
MCP_PREFIX = 'mcp__mia__'
# Dark-theme roles of docs/assets/brand/tokens.json (P23.02): ink ground, soft paper text, brass prompt.
COLORS = {'bg': '#0b1220', 'bar': '#18233a', 'fg': '#dcd9cf', 'dim': '#97a2b4', 'accent': '#d2aa55',
          'ok': '#5bc58f'}


def _args_summary(args):
    parts = []
    for k, v in args.items():
        v = ' '.join(str(v).split())
        parts.append(f'{k}: "{v}"' if isinstance(args[k], str) else f'{k}: {v}')
    return ', '.join(parts)


def _provenance(content):
    if not isinstance(content, str):
        return None
    try:
        body = json.loads(content)
    except ValueError:
        return None
    prov = body.get('provenance') if isinstance(body, dict) else None
    if isinstance(prov, dict):
        prov = prov.get('summary')
    return prov if isinstance(prov, str) else None


def transcript_from_stream(lines, prompt):
    """The viewer-facing steps of a captured stream-json session (see the module docstring)."""
    records = [json.loads(line) for line in lines if line.strip()]
    init = next((r for r in records if r['e'].get('type') == 'system' and r['e'].get('subtype') == 'init'), None)
    if init is None:
        raise ValueError('no init event: not a Claude Code stream-json capture')
    t0 = init['t']
    mia_calls = set()
    steps = [{'t': 0.0, 'kind': 'prompt', 'text': prompt}]
    for r in records:
        e, t = r['e'], round(max(r['t'] - t0, 0.0), 2)
        if e.get('type') == 'assistant':
            for c in e['message']['content']:
                if c['type'] == 'tool_use' and c['name'].startswith(MCP_PREFIX):
                    mia_calls.add(c['id'])
                    steps.append({'t': t, 'kind': 'tool', 'name': c['name'][len(MCP_PREFIX):],
                                  'args': _args_summary(c['input'])})
                elif c['type'] == 'text' and c['text'].strip():
                    steps.append({'t': t, 'kind': 'text', 'text': c['text'].strip()})
        elif e.get('type') == 'user':
            for c in e['message']['content']:
                if isinstance(c, dict) and c.get('type') == 'tool_result' and c.get('tool_use_id') in mia_calls:
                    steps.append({'t': t, 'kind': 'result', 'error': bool(c.get('is_error')),
                                  'text': _provenance(c.get('content')) or 'answer without provenance'})
    return {
        'format': 'mia-session-recording',
        'version': 1,
        'client': f"Claude Code {init['e'].get('claude_code_version', '?')}",
        'model': init['e'].get('model', '?'),
        'data': 'MIA demo data (3 synthetic projects, 12 months)',
        'steps': steps,
    }


def _clean(text):
    return text.replace('**', '').replace('`', '').replace('\\*', '*')


def _table(rows):
    cells = [[_clean(c.strip()) for c in r.strip().strip('|').split('|')] for r in rows
             if not re.fullmatch(r'\|?[\s|:-]+\|?', r.strip())]
    widths = [max(len(r[i]) if i < len(r) else 0 for r in cells) for i in range(len(cells[0]))]
    out = []
    for n, r in enumerate(cells):
        out.append('│ ' + ' │ '.join(r[i].ljust(w) if i < len(r) else ' ' * w for i, w in enumerate(widths)) + ' │')
        if n == 0:
            out.append('├─' + '─┼─'.join('─' * w for w in widths) + '─┤')
    return out


def _answer_lines(text):
    out, table = [], []
    for raw in text.splitlines() + ['']:
        if raw.lstrip().startswith('|'):
            table.append(raw)
            continue
        if table:
            out += _table(table)
            table = []
        line = _clean(raw)
        bullet = re.match(r'(\s*[-*] )', line)
        indent = ' ' * len(bullet.group(1)) if bullet else ''
        out += textwrap.wrap(line, COLS - 2, subsequent_indent=indent) or ['']
    while out and not out[-1]:
        out.pop()
    return out


def _cut(text, width):
    return text if len(text) <= width else text[:width - 1] + '…'


def screen_lines(transcript):
    """(appear-at seconds, css class, text) per screen line."""
    lines = []
    for s in transcript['steps']:
        t = round(s['t'] + LEAD, 2)
        if s['kind'] == 'prompt':
            for i, part in enumerate(textwrap.wrap(s['text'], COLS - 2)):
                lines.append((t, 'p', ('> ' if i == 0 else '  ') + part))
            lines.append((t, 'n', ''))
        elif s['kind'] == 'tool':
            lines.append((t, 't', _cut(f"● mia - {s['name']} ({s['args']})", COLS)))
        elif s['kind'] == 'result':
            lines.append((t, 'e' if s['error'] else 'r', _cut(f"  ⎿  {s['text']}", COLS)))
        else:
            if lines and lines[-1][2]:
                lines.append((t, 'n', ''))
            for i, part in enumerate(_answer_lines(s['text'])):
                lines.append((round(t + i * LINE_STEP, 2), 'a', ('● ' if i == 0 else '  ') + part))
            lines.append((t, 'n', ''))
    while lines and not lines[-1][2]:
        lines.pop()
    return lines


def render(transcript):
    lines = screen_lines(transcript)
    total = round(lines[-1][0] + HOLD, 2)
    width = round(PAD * 2 + COLS * CHAR_W)
    height = TOP + PAD + LINE_H * len(lines) + PAD
    times = sorted({t for t, _, _ in lines})
    frames = []
    for n, t in enumerate(times):
        p = round(t / total * 100, 3)
        frames.append(f'@keyframes k{n}{{0%,{p}%{{opacity:0}}{round(p + 0.01, 3)}%,99.9%{{opacity:1}}'
                      f'100%{{opacity:0}}}}.g{n}{{animation:k{n} {total}s step-end infinite}}')
    c = COLORS
    style = (f'text{{font:13px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre;fill:{c["fg"]}}}'
             f'.l{{opacity:0}}.p{{fill:{c["accent"]}}}.t{{fill:{c["fg"]};font-weight:600}}.r{{fill:{c["dim"]}}}'
             f'.e{{fill:#f87171}}.h{{fill:{c["dim"]};font-size:12px}}' + ''.join(frames) +
             '@media (prefers-reduced-motion:reduce){.l{animation:none;opacity:1}}')
    title = 'A Claude Code session against the MIA demo data'
    desc = ' / '.join(text for _, _, text in lines if text)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
           f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">',
           '<!-- SPDX-License-Identifier: AGPL-3.0-only -->',
           f'<!-- Generated by infra/scripts/session_recording.py from {TRANSCRIPT}; do not edit. -->',
           f'<title id="title">{escape(title)}</title>',
           f'<desc id="desc">{escape(desc)}</desc>',
           f'<style>{style}</style>',
           f'<rect width="{width}" height="{height}" rx="10" fill="{c["bg"]}"/>',
           f'<path d="M0 10a10 10 0 0 1 10-10h{width - 20}a10 10 0 0 1 10 10v16h-{width}z" fill="{c["bar"]}"/>']
    for i, color in enumerate(('#f87171', '#fbbf24', c['ok'])):
        out.append(f'<circle cx="{18 + i * 18}" cy="13" r="5" fill="{color}"/>')
    header = f"{transcript['client']} · {transcript['model']} · {transcript['data']}"
    out.append(f'<text class="h" x="{PAD + 60}" y="17">{escape(header)}</text>')
    for i, (t, cls, text) in enumerate(lines):
        if not text:
            continue
        y = TOP + PAD + LINE_H * i
        out.append(f'<text class="l {cls} g{times.index(t)}" x="{PAD}" y="{y}">{escape(text)}</text>')
    out.append('</svg>')
    return '\n'.join(out) + '\n'


def read(rel):
    with open(os.path.join(REPO, rel), encoding='utf-8') as f:
        return f.read()


def problems(root=REPO):
    def at(rel):
        return os.path.join(root, rel)
    if not os.path.isfile(at(TRANSCRIPT)) or not os.path.isfile(at(SVG)):
        return [f'{TRANSCRIPT} or {SVG} is missing']
    with open(at(TRANSCRIPT), encoding='utf-8') as f:
        transcript = json.load(f)
    with open(at(SVG), encoding='utf-8') as f:
        svg = f.read()
    found = []
    if svg != render(transcript):
        found.append(f'{SVG}: differs from a render of {TRANSCRIPT} (run session_recording.py render)')
    if len(svg.encode()) > MAX_BYTES:
        found.append(f'{SVG}: {len(svg.encode())} bytes, over the {MAX_BYTES} byte budget')
    if re.search(r'<script|<foreignObject|<image|<use\b|@import|url\(|href=|on\w+=', svg, re.I):
        found.append(f'{SVG}: not self-contained (script, embed, link or external resource)')
    for rel, text in ((TRANSCRIPT, json.dumps(transcript)), (SVG, svg)):
        if TOKEN.search(text):
            found.append(f'{rel}: contains an MCP token')
    kinds = [s['kind'] for s in transcript.get('steps', [])]
    if kinds[:1] != ['prompt'] or 'tool' not in kinds or kinds[-1] != 'text':
        found.append(f'{TRANSCRIPT}: needs a prompt, at least one MIA tool call and the agent\'s answer')
    if not transcript.get('client', '').startswith('Claude Code '):
        found.append(f'{TRANSCRIPT}: not a Claude Code session')
    with open(at(TOOL_REFERENCE), encoding='utf-8') as f:
        tools = set(re.findall(r'^## (\w+)$', f.read(), re.M))
    for s in transcript.get('steps', []):
        if s['kind'] == 'tool' and s['name'] not in tools:
            found.append(f'{TRANSCRIPT}: {s["name"]} is not a MIA tool')
    with open(at(LANDING), encoding='utf-8') as f:
        landing = f.read()
    block = landing.split('## Talk to your agent')[1].split('\n## ')[0] if '## Talk to your agent' in landing else ''
    if SVG_URL not in block:
        found.append(f'{LANDING}: "Talk to your agent" does not show {SVG_URL}')
    if '```' in block:
        found.append(f'{LANDING}: "Talk to your agent" still carries a text transcript')
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('command', nargs='?', choices=['capture', 'render'])
    ap.add_argument('stream', nargs='?')
    ap.add_argument('--prompt')
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    if args.command == 'capture':
        if not args.stream or not args.prompt:
            ap.error('capture needs STREAM and --prompt')
        with open(args.stream, encoding='utf-8') as f:
            transcript = transcript_from_stream(f, args.prompt)
        os.makedirs(os.path.dirname(os.path.join(REPO, TRANSCRIPT)), exist_ok=True)
        with open(os.path.join(REPO, TRANSCRIPT), 'w', encoding='utf-8') as f:
            json.dump(transcript, f, indent=1, ensure_ascii=False)
            f.write('\n')
        print(f'wrote {TRANSCRIPT}: {len(transcript["steps"])} steps')
        return 0
    if args.command == 'render':
        with open(os.path.join(REPO, TRANSCRIPT), encoding='utf-8') as f:
            svg = render(json.load(f))
        os.makedirs(os.path.dirname(os.path.join(REPO, SVG)), exist_ok=True)
        with open(os.path.join(REPO, SVG), 'w', encoding='utf-8') as f:
            f.write(svg)
        print(f'wrote {SVG}: {len(svg.encode())} bytes')
        return 0
    found = problems()
    for p in found:
        print(f'FAIL {p}')
    if not found:
        print('OK session recording: current, self-contained, under budget, shown on the landing')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
