#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Session recordings: the landing's recording (P12.13) and the named README recordings REC-n (P25.01, ADR-0061).

A real Claude Code session against the demo data is captured once with `claude -p ... --output-format
stream-json --verbose`, each line wrapped by the capture shell as {"t": seconds since start, "e": event}.
`capture` keeps only what the viewer sees (the prompt, every MIA tool call with its provenance line, the
agent's text) with the real timing, in a small transcript file that is committed. `render` turns that
transcript into self-contained animated SVGs: CSS keyframes only, no script, no font or image from another
host, no third-party player. Each recording has a name; its files are listed by its docs/assets/media.json entry
(id = the name), else `docs/assets/recordings/<name>-<variant>.svg`. Variants: `dark` and `light` (a fixed
838 x 524 window, the README column) and `phone-dark` and `phone-light` (a 324-wide card), each with a
`static-<variant>` sibling (media.py static_of: the reduced-motion state). Colours are the roles of
docs/assets/brand/tokens.json; lines fade in, and the window scrolls once the text passes its last row. In the
reduced-motion state nothing moves: a session that fits shows every line, a longer one shows its last turn in
one frame (still_lines: the prompt, the MIA calls and the answer), never a frame scrolled past the question.
Client-internal steps (Claude Code's own tool lookups) are left out; MIA's answers are cut to their
provenance line. The display paces the answer lines (LINE_STEP); every other time is the recorded one.
The byte cap of a recording is its manifest entry's `budget_bytes`.
The title bar names the client and, for a recording on the pinned demo (`demo.end`), the demo end, shortened
until it fits uncut (P25.33). An applied approval card of a demo recording is followed by the dim line "demo
sandbox: nothing was sent to <source>": the change went to MIA's in-process demo platform (ADR-0059).

Usage:
  session_recording.py capture STREAM.jsonl --prompt TEXT [--name N]   writes N's transcript from a stream
  session_recording.py render [--name N]                               writes N's SVG files from its transcript
  session_recording.py --check [--name N]                              N current, under budget, self-contained
The default name is `demo-session`, the landing's recording (transcript site/recordings/demo-session.json).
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
DEFAULT_NAME = 'demo-session'
TRANSCRIPT = 'site/recordings/demo-session.json'
SVG = 'site/public/recordings/demo-session.svg'
SVG_STATIC = 'site/public/recordings/demo-session-static.svg'
SVG_URL = '/recordings/demo-session.svg'
LANDING = 'site/src/content/docs/index.mdx'
TOOL_REFERENCE = 'site/src/content/docs/reference/mcp-tools.md'
SOURCE_GRID = 'site/src/data/source-grid.json'  # display names of the sources (the sandbox line, P25.33)
TOKENS = 'docs/assets/brand/tokens.json'
MANIFEST = 'docs/assets/media.json'
RECORDINGS = 'docs/assets/recordings'
VARIANTS = ('dark', 'light', 'phone-dark', 'phone-light')
# (width, height, font px, char width, padding, columns) per layout; the font is the brand mono stack's size
LAYOUTS = {'window': (838, 524, 14, 8.4, 16, 95), 'phone': (324, 576, 14, 8.4, 12, 35)}
LINE_H = 19
TOP = 36
LEAD = 1.0  # seconds before the prompt appears
LINE_STEP = 0.08  # display pacing of the answer's lines
FADE = 0.3  # seconds a line takes to fade in and the window to scroll one step
HOLD = 8.0  # seconds the finished session stays on screen before the loop restarts
TOKEN = re.compile(r'mia_[A-Za-z0-9_-]{20,}')
MCP_PREFIX = 'mcp__mia__'
IDLE_CAP = 1.5  # seconds: a longer wait is shown this long, labelled with its real duration
# The README recordings (P25.02, J-37): real Claude Code sessions on the demo data, recorded by
# infra/scripts/record_sessions.py and held to the rules of recording_problems.
RECS = tuple(f'REC-{n}' for n in range(7))
TOOLS_FILE = 'backend/mia/mcp/tools.py'
FIXED_CLIENT = 'Claude Code'
FIXED_MODEL = 'claude-opus-5-5'
HELPER = 'docker exec mia agent-header'
MCP_URL = '<MIA_LOCAL_URL>/mcp'
WEEKLY_QUESTION = 'How much is left this week after ad spend and refunds?'
REC4_HUMAN_STEPS = ('admin setup page', 'token reveal page (P17.21, the token shown once)',
                    'write master switch and action type enabled for the demo sandbox (System & security)',
                    'approval page with re-authentication')
REC4_TOKEN_SOURCE = 'reveal page'  # P25.02: the propose token is made on P17.21's single-use reveal page
IPV4 = re.compile(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])')
LOOPBACK = '127.0.0.1'  # the documented install address (README, deployment guide); no other address may appear
REFUSAL = re.compile(r"\b(?:I can(?:no|')t (?:access|help|do|see|read)|I(?:'m| am) (?:unable|not able)|I don't have "
                     r"access|permission denied|tool (?:call )?failed|returned an error)\b", re.I)
# The roles of docs/assets/brand/tokens.json each theme draws (P23.02): ground, title bar, text, dim text,
# prompt (brass), success, warning and danger.
ROLES = {
    'dark': {'bg': 'ground', 'bar': 'raised', 'fg': 'text-soft', 'dim': 'muted', 'accent': 'signal-text',
             'ok': 'success', 'warn': 'warning', 'err': 'danger'},
    'light': {'bg': 'ground', 'bar': 'rule', 'fg': 'text', 'dim': 'muted', 'accent': 'signal-text',
              'ok': 'success', 'warn': 'warning', 'err': 'danger'},
}


def media():
    """infra/scripts/media.py (imported late: it imports this module for its re-render check)."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import media as m
    return m


def colours(theme, root=REPO):
    with open(os.path.join(root, TOKENS), encoding='utf-8') as f:
        tokens = json.load(f)
    return {k: tokens[theme][role] for k, role in ROLES[theme].items()}


def recording(root, name=DEFAULT_NAME):
    """{'transcript', 'files', 'budget'} of a named recording: its manifest entry, else the default paths."""
    entry = None
    path = os.path.join(root, MANIFEST)
    if os.path.isfile(path):
        try:
            with open(path, encoding='utf-8') as f:
                entry = next((a for a in json.load(f).get('assets', []) if a.get('id') == name), None)
        except (ValueError, AttributeError):
            entry = None
    if entry:
        return {'transcript': entry.get('transcript') or f'{RECORDINGS}/{name}.json', 'files': dict(entry['files']),
                'budget': entry.get('budget_bytes'), 'claims': list(entry.get('claims') or [])}
    files = {}
    for v in VARIANTS:
        files[v] = f'{RECORDINGS}/{name}-{v}.svg'
        files[f'static-{v}'] = f'{RECORDINGS}/{name}-{v}-static.svg'
    return {'transcript': TRANSCRIPT if name == DEFAULT_NAME else f'{RECORDINGS}/{name}.json', 'files': files,
            'budget': None, 'claims': []}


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


def transcript_from_stream(lines, prompt, *, start=None, events=()):
    """The viewer-facing steps of a captured stream-json session (see the module docstring).

    `prompt` is one prompt or a list with one prompt per turn: each `init` event of the stream starts the next
    turn (`claude -p --resume`). `start` is the recording's zero on the capture clock (default: the first
    `init`); `events` are steps the recorder made beside the client (a `shell` line, a `human` page, the
    approval `card`), each with its `t` on the same clock. They are merged in time order."""
    prompts = [prompt] if isinstance(prompt, str) else list(prompt)
    records = [json.loads(line) for line in lines if line.strip()]
    inits = [r for r in records if r['e'].get('type') == 'system' and r['e'].get('subtype') == 'init']
    if not inits:
        raise ValueError('no init event: not a Claude Code stream-json capture')
    if len(inits) != len(prompts):
        raise ValueError(f'{len(inits)} turns in the stream, {len(prompts)} prompts')
    init = inits[0]
    t0 = init['t'] if start is None else start

    def at(t):
        return round(max(t - t0, 0.0), 2)
    mia_calls = set()
    steps, turn = [], 0
    for r in records:
        e, t = r['e'], at(r['t'])
        if e.get('type') == 'system' and e.get('subtype') == 'init':
            steps.append({'t': t, 'kind': 'prompt', 'text': prompts[turn]})
            turn += 1
        elif e.get('type') == 'assistant':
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
    for ev in events:
        steps.append(dict(ev, t=at(ev['t'])))
    steps.sort(key=lambda s: s['t'])  # stable: a stream step keeps its order within one instant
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


def _table(rows, width=None):
    """A markdown table as a terminal table; one wider than `width` columns (a five-column answer on the phone)
    is shown row by row instead: the row's first cell, then one "header: value" line per other column, so no
    cell runs past the right edge."""
    cells = _cells(rows)
    widths = [max(len(r[i]) if i < len(r) else 0 for r in cells) for i in range(len(cells[0]))]
    if width is not None and sum(widths) + 3 * len(widths) + 1 > width:
        head, out = cells[0], []
        for r in cells[1:]:
            if out:
                out.append('')
            label = r[0] if r else ''
            if label:
                out += textwrap.wrap(label, width) or ['']
            for i in range(1, len(head)):
                value = r[i] if i < len(r) else ''
                name = head[i] or f'column {i + 1}'
                out += textwrap.wrap(f'{name}: {value}', width, initial_indent='  ' if label else '',
                                     subsequent_indent='    ' if label else '  ') or ['']
        return out
    out = []
    for n, r in enumerate(cells):
        out.append('│ ' + ' │ '.join(r[i].ljust(w) if i < len(r) else ' ' * w for i, w in enumerate(widths)) + ' │')
        if n == 0:
            out.append('├─' + '─┼─'.join('─' * w for w in widths) + '─┤')
    return out


def _cells(rows):
    """The cells of a markdown table, the separator row left out and a cell's emphasis markers removed."""
    return [[re.sub(r'^\*(.+)\*$', r'\1', _clean(c.strip())) for c in r.strip().strip('|').split('|')] for r in rows
            if not re.fullmatch(r'\|?[\s|:-]+\|?', r.strip())]


def _grid(rows, width):
    """A compact form of a markdown table for the reduced-motion frame (P25.13): the value columns in slots, as
    many per line as fit, the headers once above a rule, then each row's first cell and its values in the same
    slots, so a five-column table takes three lines a row on the phone instead of six."""
    cells = _cells(rows)
    head, body = cells[0], cells[1:]
    n = len(head) - 1
    if n < 1:
        return _table(rows, width)
    longest = max(len(r[i]) if i < len(r) else 0 for r in body for i in range(1, len(head)))
    per = max(1, min(n, (width + 2) // (longest + 2)))
    per = -(-n // -(-n // per))  # the same number of lines, the slots spread evenly over them
    slot = (width - 2 * (per - 1)) // per

    def lay(values):
        out = []
        for g in range(0, n, per):
            parts = [textwrap.wrap(v, slot) or [''] for v in values[g:g + per]]
            for k in range(max(len(x) for x in parts)):
                out.append('  '.join((x[k] if k < len(x) else '').ljust(slot) for x in parts).rstrip())
        return out
    out = lay([head[i] or f'column {i + 1}' for i in range(1, len(head))]) + ['─' * width]
    for r in body:
        out += textwrap.wrap(r[0] if r else '', width) or ['']
        out += lay([r[i] if i < len(r) else '' for i in range(1, len(head))])
    return out


def _answer_lines(text, cols):
    out, table = [], []
    for raw in text.splitlines() + ['']:
        if raw.lstrip().startswith('|'):
            table.append(raw)
            continue
        if table:
            out += _table(table, cols - 2)
            table = []
        line = _clean(raw)
        bullet = re.match(r'(\s*[-*] )', line)
        indent = ' ' * len(bullet.group(1)) if bullet else ''
        out += textwrap.wrap(line, cols - 2, subsequent_indent=indent) or ['']
    while out and not out[-1]:
        out.pop()
    return out


def _cut(text, width):
    return text if len(text) <= width else text[:width - 1] + '…'


def _source_name(source_id, root=REPO):
    """A source's display name from the landing's source grid (tiktok_ads -> TikTok Ads); None when unknown."""
    path = os.path.join(root, SOURCE_GRID)
    if not os.path.isfile(path):
        return None
    with open(path, encoding='utf-8') as f:
        grid = json.load(f)
    return next((src['name'] for cat in grid.get('categories', []) for src in cat.get('sources', [])
                 if src.get('id') == source_id), None)


def _sandbox_lines(transcript, cols):
    """The dim-warn line under an applied approval card of a demo recording (P25.33): the change went to MIA's
    in-process demo platform (ADR-0059, docs/connectors/testing.md#demo-sandbox-p2206), not to the vendor.
    Only when the transcript ran on the pinned demo (`demo`) and its last card holds a line with 'applied' and
    a line `<source_id>: ...` naming a known source; wrapped to the window."""
    card = next((s for s in reversed(transcript.get('steps', [])) if s['kind'] == 'card'), None)
    if not transcript.get('demo') or card is None or not any('applied' in x for x in card['lines']):
        return []
    name = None
    for x in card['lines']:
        m = re.match(r'([a-z][a-z0-9_]*):', x)
        name = name or (m and _source_name(m.group(1)))
    if not name:
        return []
    return textwrap.wrap(f'demo sandbox: nothing was sent to {name}', cols - 2)


def _header(transcript, width):
    """The title bar: the client, the model and the pinned demo end, shortened step by step until it fits
    `width` uncut (P25.33). A transcript without `demo` (the landing's) keeps its data label, cut to fit."""
    client, model = transcript['client'], transcript['model']
    end = (transcript.get('demo') or {}).get('end')
    if not end:
        return _cut(f"{client} · {model} · {transcript['data']}", width)
    bare = re.sub(r'\s+v?\d[\w.-]*$', '', client)
    for text in (f'{client} · {model} · MIA demo data to {end}', f'{client} · MIA demo data to {end}',
                 f'{bare} · demo to {end}', f'demo to {end}'):
        if len(text) <= width:
            return text
    return _cut(f'demo to {end}', width)


def _gap(seconds):
    return f'{seconds:.0f} s' if seconds >= 10 else f'{seconds:.1f} s'


def _box(lines, cols):
    """The approval card: a framed block, each line cut to the window."""
    inner = min(max(len(x) for x in lines), cols - 4)
    out = ['┌' + '─' * (inner + 2) + '┐']
    out += ['│ ' + _cut(x, inner).ljust(inner) + ' │' for x in lines]
    return out + ['└' + '─' * (inner + 2) + '┘']


def screen_lines(transcript, cols=LAYOUTS['window'][5]):
    """(appear-at seconds, css class, text) per screen line.

    A wait longer than IDLE_CAP between two steps is shown IDLE_CAP long, and a dim line gives its real
    duration ("· 9.9 s"), so a shortened span is always labelled."""
    lines = []
    sandbox = _sandbox_lines(transcript, cols)
    last_card = next((s for s in reversed(transcript['steps']) if s['kind'] == 'card'), None)
    shown, last = LEAD, None
    for s in transcript['steps']:
        gap = 0.0 if last is None else max(s['t'] - last, 0.0)
        last = s['t']
        if gap > IDLE_CAP:
            shown += IDLE_CAP
            lines.append((round(shown - IDLE_CAP / 2, 2), 'w', f'  · {_gap(gap)}'))
        else:
            shown += gap
        t = round(shown, 2)
        if s['kind'] == 'prompt':
            if lines and lines[-1][2]:
                lines.append((t, 'n', ''))
            for i, part in enumerate(textwrap.wrap(s['text'], cols - 2)):
                lines.append((t, 'p', ('> ' if i == 0 else '  ') + part))
            lines.append((t, 'n', ''))
        elif s['kind'] == 'shell':
            lines.append((t, 'p', _cut(f"$ {s['cmd']}", cols)))
            for out in s.get('out', []):
                lines.append((t, 'r', _cut(f'  {out}', cols)))
        elif s['kind'] == 'human':
            lines.append((t, 'u', _cut(f"◆ you: {s['text']}", cols)))
        elif s['kind'] == 'card':
            for part in _box(s['lines'], cols):
                lines.append((t, 'c', part))
            if s is last_card:
                lines += [(t, 'u', part) for part in sandbox]
        elif s['kind'] == 'tool':
            lines.append((t, 't', _cut(f"● mia - {s['name']} ({s['args']})", cols)))
        elif s['kind'] == 'result':
            lines.append((t, 'e' if s['error'] else 'r', _cut(f"  ⎿  {s['text']}", cols)))
        else:
            if lines and lines[-1][2]:
                lines.append((t, 'n', ''))
            for i, part in enumerate(_answer_lines(s['text'], cols)):
                lines.append((round(t + i * LINE_STEP, 2), 'a', ('● ' if i == 0 else '  ') + part))
            lines.append((t, 'n', ''))
    while lines and not lines[-1][2]:
        lines.pop()
    return lines


STILL_CALLS = 6  # the reduced-motion frame lists up to this many tool calls one per line, else one summary line


def still_lines(transcript, cols, rows):
    """(css class, text) of the reduced-motion frame of a session longer than the window: its last turn in one
    frame, at the same type size: the prompt, the MIA tool calls (one per line, or one summary line when
    there are more than STILL_CALLS, wrapped and never cut) and the answer (or the approval card). An answer that
    does not fit shows as many of its whole blocks as fit (P25.39), else its opening table whole (P25.13), and
    only an answer whose first block alone overflows is cut with a dim "…" line."""
    steps = transcript['steps']
    start = max((i for i, s in enumerate(steps) if s['kind'] == 'prompt'), default=0)
    turn = steps[start:]
    head = []
    if turn and turn[0]['kind'] == 'prompt':
        for i, part in enumerate(textwrap.wrap(turn[0]['text'], cols - 2)):
            head.append(('p', ('> ' if i == 0 else '  ') + part))
        head.append(('n', ''))
    calls = [s for s in turn if s['kind'] == 'tool']
    if len(calls) <= STILL_CALLS:
        head += [('t', _cut(f"● mia - {s['name']} ({s['args']})", cols)) for s in calls]
    else:
        # wrapped inside the frame, never cut (P25.39: REC-4's line ended at "sql_quer…")
        names = list(dict.fromkeys(s['name'] for s in calls))
        summary = textwrap.wrap(f"● mia - {len(calls)} tool calls: {', '.join(names)}", cols,
                                subsequent_indent='  ', break_long_words=False, break_on_hyphens=False)
        head += [('t', x) for x in summary]
    last = next((s for s in reversed(turn) if s['kind'] in ('text', 'card')), None)
    body = []
    if last is not None and last['kind'] == 'card':
        body = [('c', x) for x in _box(last['lines'], cols)]
        if last is next((s for s in reversed(steps) if s['kind'] == 'card'), None):
            body += [('u', x) for x in _sandbox_lines(transcript, cols)]
    elif last is not None:
        body = [('a', ('● ' if i == 0 else '  ') + x) for i, x in enumerate(_answer_lines(last['text'], cols))]
    if body:
        head.append(('n', ''))
    room = rows - len(head)
    if len(body) > room and last['kind'] == 'text':
        body = _still_blocks(last['text'], cols, room) or _still_table(last['text'], cols, room) or body
    if len(body) > room:
        body = body[:max(room - 1, 0)] + [('w', '  …')]
    return (head + body)[:rows]


def _blocks(lines):
    """The answer's blocks as runs of source lines: a paragraph, one bullet (with its wrapped lines) or a table;
    each blank line between two blocks stays with the block after it, and a lead-in ending with ":" stays with
    the block after it."""
    blocks, cur, kind = [], [], None
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            if cur:
                blocks.append(cur)
            cur, kind = [raw], None
            continue
        now = 'table' if stripped.startswith('|') else 'bullet' if re.match(r'[-*] ', stripped) else 'text'
        starts = kind is not None and (now != kind if 'table' in (now, kind) else now == 'bullet')
        if starts:
            blocks.append(cur)
            cur = []
        cur.append(raw)
        kind = now if kind is None or starts or now == 'table' else kind
    if cur and any(x.strip() for x in cur):
        blocks.append(cur)
    # a lead-in that ends with ":" (a bold "What these numbers cover:") is shown only with the block it opens
    merged = []
    for b in blocks:
        text = [x for x in (merged[-1] if merged else []) if x.strip()]
        if text and _clean(text[-1]).rstrip().endswith(':'):
            merged[-1] = merged[-1] + b
        else:
            merged.append(b)
    return merged


def _still_blocks(text, cols, room):
    """The answer of a still frame that does not fit (P25.39): its first blocks, as many whole ones as fit, so the
    frame ends on the answer, not on a cut line. Blocks after an opening table follow the table in the form
    _still_table picks. None when not even the first block fits."""
    blocks = _blocks(text.splitlines())
    if any(len(_cells([x for x in b if x.strip()])) < 2 for b in blocks if any(x.lstrip().startswith('|') for x in b)):
        return None  # a table without data rows (P25.17): the answer's text, cut, is the frame
    best, fit = None, 0
    for k in range(1, len(blocks) + 1):
        shown = _answer_lines('\n'.join(x for b in blocks[:k] for x in b), cols)
        if len(shown) > room:
            break
        best, fit = shown, k
    opening = next((i for i, b in enumerate(blocks) if any(x.lstrip().startswith('|') for x in b)), None)
    table = _still_table(text, cols, room) if opening is not None and fit <= opening else None
    if table is None and best is None:
        return None
    if table is not None:  # an opening table is never left out for the paragraph before it (P25.13)
        lines = text.splitlines()
        first = next(i for i, x in enumerate(lines) if x.lstrip().startswith('|'))
        end = next((i for i in range(first, len(lines)) if not lines[i].lstrip().startswith('|')), len(lines))
        best = [x[2:] for _, x in table]
        for b in _blocks(lines[end:]):
            more = _answer_lines('\n'.join(b), cols)
            if len(best) + len(more) > room:
                break
            best += more
    return [('a', ('● ' if i == 0 else '  ') + x) for i, x in enumerate(best)]


def _still_table(text, cols, room):
    """The answer of a still frame that does not fit but opens with a table (P25.13): that table whole, after the
    paragraph before it when that fits too, in the table's usual form or else its compact grid (P25.39: no dim
    "…" line after it; _still_blocks adds the whole blocks that still fit). None when even the grid does not
    fit, or when the table has no data rows."""
    lines = text.splitlines()
    first = next((i for i, x in enumerate(lines) if x.lstrip().startswith('|')), None)
    # only a table that is the answer's head: at its start or right after its first paragraph (REC-6's
    # weekly table); a table further down stays behind the answer's own opening lines
    paragraphs = sum(1 for i, x in enumerate(lines[:first or 0]) if x.strip() and (i == 0 or not lines[i - 1].strip()))
    if first is None or paragraphs > 1:
        return None
    end = next((i for i in range(first, len(lines)) if not lines[i].lstrip().startswith('|')), len(lines))
    before = _answer_lines('\n'.join(lines[:first]), cols)
    table = lines[first:end]
    if len(_cells(table)) < 2:
        return None  # a table without data rows (P25.17): the answer's text, cut, is the frame
    lead = before + [''] if before else []
    for shown in (lead + _table(table, cols - 2), lead + _grid(table, cols - 2), _grid(table, cols - 2)):
        if len(shown) <= room:
            return [('a', ('● ' if i == 0 else '  ') + x) for i, x in enumerate(shown)]
    return None


def _pct(t, total):
    return round(min(t / total * 100, 99.9), 3)


def _scroll_frames(lines, rows, total):
    """Keyframes of the content group: it moves up one line height each time a line lands below the last row."""
    shown, steps = -1, []
    for i, (t, _, _) in enumerate(lines):
        if i > shown:
            shown = i
            off = max(0, i - rows + 1) * LINE_H
            if off and (not steps or off > steps[-1][1]):
                steps.append((t, off))
    if not steps:
        return '', 0
    points, prev = [(0.0, 0)], 0
    for n, (t, off) in enumerate(steps):
        end = t + FADE if n + 1 == len(steps) else min(t + FADE, steps[n + 1][0])
        if _pct(t, total) > points[-1][0]:
            points.append((_pct(t, total), prev))
        points.append((max(_pct(end, total), points[-1][0] + 0.001), off))
        prev = off
    points.append((99.9, prev))
    frames = ''.join(f'{round(p, 3)}%{{transform:translateY(-{o}px)}}' for p, o in points)
    return f'@keyframes sc{{{frames}100%{{transform:translateY(0)}}}}.s{{animation:sc {total}s linear infinite}}', prev


def render(transcript, theme='dark', layout='window', root=REPO):
    """One SVG of a transcript: `layout` window (838 x 524) or phone (324-wide card), `theme` dark or light."""
    width, height, font, _char_w, pad, cols = LAYOUTS[layout]
    lines = screen_lines(transcript, cols)
    total = round(lines[-1][0] + HOLD, 2)
    first = TOP + pad + font
    rows = (height - pad - first) // LINE_H + 1
    times = sorted({t for t, _, _ in lines})
    frames = []
    for n, t in enumerate(times):
        p, q = _pct(t, total), _pct(t + FADE, total)
        q = max(q, round(p + 0.001, 3))
        frames.append(f'@keyframes k{n}{{0%,{p}%{{opacity:0}}{q}%,99.9%{{opacity:1}}'
                      f'100%{{opacity:0}}}}.g{n}{{animation:k{n} {total}s linear infinite}}')
    scroll, _final = _scroll_frames(lines, rows, total)
    still = still_lines(transcript, cols, rows) if len(lines) > rows else []
    c = colours(theme, root)
    style = (f'text{{font:{font}px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre;'
             f'fill:{c["fg"]}}}.l{{opacity:0}}.p{{fill:{c["accent"]}}}.t{{fill:{c["fg"]};font-weight:600}}'
             f'.r{{fill:{c["dim"]}}}.e{{fill:{c["err"]}}}.h{{fill:{c["dim"]}}}.w{{fill:{c["dim"]}}}'
             f'.u{{fill:{c["warn"]}}}.c{{fill:{c["ok"]}}}' + ''.join(frames) + scroll +
             ('.z{display:none}' if still else '') +
             '@media (prefers-reduced-motion:reduce){.l{animation:none;opacity:1}' +
             # a session longer than the window shows its last turn whole (the still group), never a frame
             # scrolled past the question
             ('.s{display:none}.z{display:inline}' if still else '.s{animation:none}') + '}')
    title = 'A Claude Code session against the MIA demo data'
    desc = ' / '.join(text for _, _, text in lines if text)
    name = transcript.get('name', DEFAULT_NAME)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
           f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">',
           '<!-- SPDX-License-Identifier: AGPL-3.0-only -->',
           # an XML comment may not hold "--": the command's option is spelled out instead
           f'<!-- Generated by infra/scripts/session_recording.py render (name {escape(name)}, {theme}, {layout}) '
           f'from {escape(transcript.get("source", "its transcript"))}; do not edit. -->',
           f'<title id="title">{escape(title)}</title>',
           f'<desc id="desc">{escape(desc)}</desc>',
           f'<style>{style}</style>',
           f'<rect width="{width}" height="{height}" rx="10" fill="{c["bg"]}"/>',
           '<g class="s">']
    for i, (t, cls, text) in enumerate(lines):
        if not text:
            continue
        y = first + LINE_H * i
        out.append(f'<text class="l {cls} g{times.index(t)}" x="{pad}" y="{y}">{escape(text)}</text>')
    out.append('</g>')
    if still:
        out.append('<g class="z">')
        for i, (cls, text) in enumerate(still):
            if text:
                out.append(f'<text class="{cls}" x="{pad}" y="{first + LINE_H * i}">{escape(text)}</text>')
        out.append('</g>')
    # the title bar is drawn over the content, so lines scrolled past the top row disappear under it
    out.append(f'<rect y="10" width="{width}" height="{first - font - 1 - 10}" fill="{c["bg"]}"/>')
    out.append(f'<path d="M0 10a10 10 0 0 1 10-10h{width - 20}a10 10 0 0 1 10 10v16h-{width}z" fill="{c["bar"]}"/>')
    if layout == 'window':
        for i, dot in enumerate(('err', 'warn', 'ok')):
            out.append(f'<circle cx="{18 + i * 18}" cy="13" r="5" fill="{c[dot]}"/>')
        out.append(f'<text class="h" x="{pad + 60}" y="18">{escape(_header(transcript, cols - 8))}</text>')
    else:
        out.append(f'<text class="h" x="{pad}" y="18">{escape(_header(transcript, cols))}</text>')
    out.append('</svg>')
    return '\n'.join(out) + '\n'


def expected(root=REPO, name=DEFAULT_NAME):
    """{path: text} of every file a recording's render writes (static siblings included)."""
    rec = recording(root, name)
    with open(os.path.join(root, rec['transcript']), encoding='utf-8') as f:
        transcript = json.load(f)
    transcript.setdefault('name', name)
    transcript.setdefault('source', rec['transcript'])
    out = {}
    for variant, rel in rec['files'].items():
        if variant.startswith('static-'):
            continue
        layout = 'phone' if variant.startswith('phone') else 'window'
        out[rel] = render(transcript, variant.rsplit('-', 1)[-1], layout, root)
    for variant, rel in rec['files'].items():
        if variant.startswith('static-'):
            out[rel] = media().static_of(out[rec['files'][variant[len('static-'):]]])
    return out


def read(rel):
    with open(os.path.join(REPO, rel), encoding='utf-8') as f:
        return f.read()


def problems(root=REPO, name=DEFAULT_NAME):
    def at(rel):
        return os.path.join(root, rel)
    rec = recording(root, name)
    missing = [rel for rel in [rec['transcript'], *rec['files'].values()] if not os.path.isfile(at(rel))]
    if missing:
        return [f'{rel} is missing' for rel in missing]
    with open(at(rec['transcript']), encoding='utf-8') as f:
        transcript = json.load(f)
    found = []
    try:
        fresh = expected(root, name)
    except (KeyError, ValueError) as e:
        return [f'{rec["transcript"]}: cannot be rendered ({e})']
    if rec['budget'] is None:
        found.append(f'{name}: no {MANIFEST} entry with this id (its byte budget)')
    for rel, text in fresh.items():
        with open(at(rel), encoding='utf-8') as f:
            svg = f.read()
        if svg != text:
            found.append(f'{rel}: differs from a render of {rec["transcript"]} '
                         f'(run session_recording.py render --name {name})')
        if rec['budget'] is not None and len(svg.encode()) > rec['budget']:
            found.append(f'{rel}: {len(svg.encode())} bytes, over the {rec["budget"]} byte budget')
        if re.search(r'<script|<foreignObject|<image|<use\b|@import|url\(|href=|on\w+=', svg, re.I):
            found.append(f'{rel}: not self-contained (script, embed, link or external resource)')
        if TOKEN.search(svg):
            found.append(f'{rel}: contains an MCP token')
    if TOKEN.search(json.dumps(transcript)):
        found.append(f'{rec["transcript"]}: contains an MCP token')
    for layout, (*_, cols) in LAYOUTS.items():
        over = [text for _, _, text in screen_lines(transcript, cols) if len(text) > cols]
        if over:
            found.append(f'{rec["transcript"]}: {len(over)} line(s) run past the right edge of the {layout} '
                         f'({cols} columns), e.g. "{over[0][:40]}…"')
    kinds = [s['kind'] for s in transcript.get('steps', [])]
    if kinds[:1] not in (['prompt'], ['shell'], ['human']) or 'tool' not in kinds or kinds[-1:] not in (['text'], ['card']):
        found.append(f'{rec["transcript"]}: needs a prompt, at least one MIA tool call and the agent\'s answer')
    if not transcript.get('client', '').startswith('Claude Code '):
        found.append(f'{rec["transcript"]}: not a Claude Code session')
    with open(at(TOOL_REFERENCE), encoding='utf-8') as f:
        tools = set(re.findall(r'^## (\w+)$', f.read(), re.M))
    for s in transcript.get('steps', []):
        if s['kind'] == 'tool' and s['name'] not in tools:
            found.append(f'{rec["transcript"]}: {s["name"]} is not a MIA tool')
    if name in RECS:
        found += recording_problems(transcript, name, rec['claims'], root, rec['transcript'])
    if name == DEFAULT_NAME:
        with open(at(LANDING), encoding='utf-8') as f:
            landing = f.read()
        block = landing.split('## Talk to your agent')[1].split('\n## ')[0] if '## Talk to your agent' in landing else ''
        if SVG_URL not in block:
            found.append(f'{LANDING}: "Talk to your agent" does not show {SVG_URL}')
        if '```' in block:
            found.append(f'{LANDING}: "Talk to your agent" still carries a text transcript')
    return found


def registered_tools(root=REPO):
    """The tool names of `TOOLS` in backend/mia/mcp/tools.py (read as text: this script never imports mia)."""
    path = os.path.join(root, TOOLS_FILE)
    if not os.path.isfile(path):
        path = os.path.join(REPO, TOOLS_FILE)
    with open(path, encoding='utf-8') as f:
        m = re.search(r'^TOOLS: tuple\[str, \.\.\.\] = \((.*?)^\)', f.read(), re.M | re.S)
    return set(re.findall(r'"(\w+)"', m.group(1))) if m else set()


def _norm(text):
    return ' '.join(text.split())


def recording_problems(t, name, claims=(), root=REPO, rel=None):
    """The rules of a README recording REC-n (P25.02): a real, whole session of the fixed client on the demo."""
    rel = rel or f'{RECORDINGS}/{name}.json'
    found = []
    steps = t.get('steps', [])
    raw = json.dumps(t, ensure_ascii=False)
    if TOKEN.search(raw):
        found.append(f'{rel}: contains a token')
    if any(ip != LOOPBACK for ip in IPV4.findall(raw)):
        found.append(f'{rel}: contains an IP address')
    if '/home/' in raw or '/Users/' in raw:
        found.append(f'{rel}: contains a home path')
    if not t.get('client', '').startswith(FIXED_CLIENT + ' ') or t.get('model') != FIXED_MODEL:
        found.append(f'{rel}: not the fixed client ({FIXED_CLIENT}, model {FIXED_MODEL})')
    cfg, token = t.get('mcp_config') or {}, t.get('token') or {}
    if cfg.get('type') != 'http' or cfg.get('url') != MCP_URL:
        found.append(f'{rel}: the MCP config is not the fixed one (http, {MCP_URL})')
    if name == 'REC-4':
        if cfg.get('headersHelper') or token.get('source') == 'agent-header' or 'propose' not in token.get(
                'scopes', []) or token.get('source') != REC4_TOKEN_SOURCE:
            found.append(f'{rel}: REC-4 runs with a propose token from the single-use {REC4_TOKEN_SOURCE} '
                         '(mcp_token_create, P17.21) as a static bearer header, never a helper token or one '
                         'minted by the panel API')
        if [h for h in REC4_HUMAN_STEPS if h not in t.get('human_steps', [])]:
            found.append(f'{rel}: the header does not list the four human steps of REC-4')
        if not steps or steps[-1]['kind'] != 'card':
            found.append(f'{rel}: REC-4 does not end on the approval card')
    elif cfg.get('headersHelper') != HELPER or token.get('source') != 'agent-header':
        found.append(f'{rel}: the client does not take its token from `{HELPER}`')
    if not t.get('demo', {}).get('end'):
        found.append(f'{rel}: the header does not name the pinned demo end')
    if 'human_steps' not in t:
        found.append(f'{rel}: the header does not list the human steps')
    prompts = [s['text'] for s in steps if s['kind'] == 'prompt']
    if name == 'REC-6' and not (prompts and prompts[0].startswith(WEEKLY_QUESTION)):
        found.append(f'{rel}: REC-6 does not ask the weekly question "{WEEKLY_QUESTION}"')
    tools = registered_tools(root)
    last, open_calls, results_in_turn = -1.0, 0, 0
    for i, s in enumerate(steps):
        if s['t'] < last:
            found.append(f'{rel}: step {i} goes back in time')
        last = s['t']
        kind = s['kind']
        if kind == 'prompt':
            if open_calls:
                found.append(f'{rel}: a tool call before step {i} has no result (cut by hand?)')
            open_calls, results_in_turn = 0, 0
        elif kind == 'tool':
            open_calls += 1
            if s['name'] not in tools:
                found.append(f'{rel}: {s["name"]} is not in TOOLS ({TOOLS_FILE})')
        elif kind == 'result':
            if s.get('error') or s['text'].lower().startswith('error'):
                found.append(f'{rel}: step {i} is an error result')
            if not open_calls:
                found.append(f'{rel}: step {i} is a result without its tool call (cut by hand?)')
            open_calls, results_in_turn = max(open_calls - 1, 0), results_in_turn + 1
        elif kind == 'text':
            if REFUSAL.search(s['text']):
                found.append(f'{rel}: step {i} is a refusal or error line')
            # the turn's answer: the last text before the next prompt, page or the end
            nxt = steps[i + 1]['kind'] if i + 1 < len(steps) else None
            answer = nxt not in ('tool', 'result', 'text')
            if answer and not results_in_turn:
                found.append(f'{rel}: the answer at step {i} has no tool result before it (cut by hand?)')
    # REC-4 stops on MIA's page while the call that opened it waits for the human: that one call stays open
    opened_card = steps and steps[-1]['kind'] == 'card' and [
        s['name'] for s in steps if s['kind'] == 'tool'][-1:] == ['actions_review_link']
    if open_calls > (1 if opened_card else 0):
        found.append(f'{rel}: a tool call has no result (cut by hand?)')
    text = _norm(' '.join(str(v) for s in steps for v in s.values() if isinstance(v, str)) + ' ' +
                 ' '.join(x for s in steps for x in s.get('lines', []) + s.get('out', [])))
    for claim in claims:
        if _norm(claim) not in text:
            found.append(f'{rel}: claim "{claim}" is not in the transcript')
    return found


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('command', nargs='?', choices=['capture', 'render'])
    ap.add_argument('stream', nargs='?')
    ap.add_argument('--prompt')
    ap.add_argument('--name', default=DEFAULT_NAME, help='the recording, e.g. REC-1 (default: demo-session)')
    ap.add_argument('--root', default=REPO, help=argparse.SUPPRESS)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args(argv)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', args.name):
        ap.error('--name takes letters, digits, "-" and "_"')
    root = os.path.abspath(args.root)
    rec = recording(root, args.name)
    if args.command == 'capture':
        if not args.stream or not args.prompt:
            ap.error('capture needs STREAM and --prompt')
        with open(args.stream, encoding='utf-8') as f:
            transcript = transcript_from_stream(f, args.prompt)
        path = os.path.join(root, rec['transcript'])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(transcript, f, indent=1, ensure_ascii=False)
            f.write('\n')
        print(f'wrote {rec["transcript"]}: {len(transcript["steps"])} steps')
        return 0
    if args.command == 'render':
        for rel, text in expected(root, args.name).items():
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(text)
            print(f'wrote {rel}: {len(text.encode())} bytes')
        return 0
    found = problems(root, args.name)
    for p in found:
        print(f'FAIL {p}')
    if not found:
        print(f'OK session recording {args.name}: current, self-contained, under budget')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
