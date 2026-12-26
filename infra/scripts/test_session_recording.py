#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P12.13: the landing's "Talk to your agent" block shows a short recording of a real
Claude Code session against the demo data instead of a text transcript; the recording is one small,
self-contained SVG (no script, no third-party player) rendered from a committed transcript, and site:check
fails when either drifts. P25.01: recordings are named (`--name`), take their colours from the brand token
file, render in a fixed 838 x 524 window (and a phone card) and take their byte cap from docs/assets/media.json.
Run: python3 this file"""
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import session_recording as sr  # noqa: E402


def _stream():
    def rec(t, e):
        return json.dumps({'t': t, 'e': e})
    prov = json.dumps({'provenance': {'summary': 'provenance: core.x (pulled 2026-10-01T19:00Z)'}, 'rows': []})
    return [
        rec(1.0, {'type': 'system', 'subtype': 'init', 'claude_code_version': '9.9.9', 'model': 'm'}),
        rec(2.0, {'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'id': 'a', 'name': 'ToolSearch', 'input': {'query': 'x'}}]}}),
        rec(2.1, {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'a',
                                                            'content': [{'type': 'tool_reference'}]}]}}),
        rec(3.0, {'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'id': 'b', 'name': 'mcp__mia__sql_query',
             'input': {'project': 'prj-x', 'sql': 'SELECT 1\nFROM t'}}]}}),
        rec(3.5, {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'b',
                                                            'content': prov}]}}),
        rec(6.0, {'type': 'assistant', 'message': {'content': [
            {'type': 'text', 'text': '**Answer**\n\n| a | b |\n|---|---|\n| 1 | 2 |'}]}}),
    ]


def test_capture_keeps_the_viewer_steps_with_real_timing():
    t = sr.transcript_from_stream(_stream(), 'Which campaigns lost installs?')
    assert t['client'] == 'Claude Code 9.9.9'
    assert [s['kind'] for s in t['steps']] == ['prompt', 'tool', 'result', 'text'], t['steps']
    tool, result = t['steps'][1], t['steps'][2]
    assert tool == {'t': 2.0, 'kind': 'tool', 'name': 'sql_query', 'args': 'project: "prj-x", sql: "SELECT 1 FROM t"'}
    assert result['text'].startswith('provenance: core.x') and result['t'] == 2.5
    svg = sr.render(t)
    assert '│ a │ b │' in svg and '**' not in svg, 'markdown table not rendered as a terminal table'
    assert 'ToolSearch' not in svg, 'client-internal steps are left out'


def test_committed_recording_is_current_and_shown_on_the_landing():
    found = sr.problems()
    assert not found, found
    transcript = json.load(open(os.path.join(sr.REPO, sr.TRANSCRIPT), encoding='utf-8'))
    assert transcript['client'].startswith('Claude Code ') and 'demo data' in transcript['data']
    names = [s['name'] for s in transcript['steps'] if s['kind'] == 'tool']
    assert 'sql_query' in names and 'project_resolve' in names, names
    assert all(s['kind'] != 'result' or s['text'].startswith('provenance:') for s in transcript['steps'])
    svg = open(os.path.join(sr.REPO, sr.SVG), encoding='utf-8').read()
    assert 'prefers-reduced-motion' in svg and '<title' in svg and '<desc' in svg


def test_check_catches_drift_scripts_tokens_and_the_old_transcript():
    with tempfile.TemporaryDirectory() as d:
        for rel in (sr.TRANSCRIPT, sr.SVG, sr.SVG_STATIC, sr.LANDING, sr.TOOL_REFERENCE, sr.TOKENS, sr.MANIFEST):
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            shutil.copy(os.path.join(sr.REPO, rel), os.path.join(d, rel))
        assert sr.problems(d) == []
        svg_path = os.path.join(d, sr.SVG)
        svg = open(svg_path, encoding='utf-8').read()
        open(svg_path, 'w', encoding='utf-8').write(svg.replace('</svg>', '<script>x()</script></svg>'))
        found = '\n'.join(sr.problems(d))
        assert 'differs' in found and 'self-contained' in found, found
        t_path = os.path.join(d, sr.TRANSCRIPT)
        t = json.load(open(t_path, encoding='utf-8'))
        t['steps'][0]['text'] += ' mia_' + 'A' * 40
        t['steps'].insert(1, {'t': 0.5, 'kind': 'tool', 'name': 'approve_everything', 'args': ''})
        json.dump(t, open(t_path, 'w', encoding='utf-8'))
        open(svg_path, 'w', encoding='utf-8').write(sr.render(t))
        found = '\n'.join(sr.problems(d))
        assert 'MCP token' in found and 'not a MIA tool' in found, found
        landing = os.path.join(d, sr.LANDING)
        text = open(landing, encoding='utf-8').read()
        old = text.replace('## Sources', '```text title="claude"\n> hi\n```\n\n## Sources')
        open(landing, 'w', encoding='utf-8').write(old.replace(sr.SVG_URL, '/x.svg'))
        found = '\n'.join(sr.problems(d))
        assert 'does not show' in found and 'text transcript' in found, found


def _recording_root(d):
    os.makedirs(os.path.join(d, os.path.dirname(sr.TOKENS)), exist_ok=True)
    shutil.copy(os.path.join(sr.REPO, sr.TOKENS), os.path.join(d, sr.TOKENS))
    t = sr.transcript_from_stream(_stream(), 'Which campaigns lost installs?')
    for name, extra in (('REC-1', 'first'), ('REC-2', 'second')):
        t['steps'][-1]['text'] = f'The {extra} recording.'
        rel = os.path.join(d, sr.RECORDINGS, f'{name}.json')
        os.makedirs(os.path.dirname(rel), exist_ok=True)
        json.dump(t, open(rel, 'w', encoding='utf-8'))


def test_named_recordings_write_their_own_files():
    with tempfile.TemporaryDirectory() as d:
        _recording_root(d)
        assert sr.main(['render', '--name', 'REC-1', '--root', d]) == 0
        files1 = sr.recording(d, 'REC-1')['files']
        before = {v: open(os.path.join(d, p), encoding='utf-8').read() for v, p in files1.items()}
        assert set(before) >= {'dark', 'light', 'phone-dark', 'phone-light'}, before.keys()
        assert sr.main(['render', '--name', 'REC-2', '--root', d]) == 0
        files2 = sr.recording(d, 'REC-2')['files']
        assert not set(files1.values()) & set(files2.values()), (files1, files2)
        after = {v: open(os.path.join(d, p), encoding='utf-8').read() for v, p in files1.items()}
        assert after == before, 'rendering REC-2 changed REC-1'
        assert 'The first recording.' in after['dark']
        assert 'The second recording.' in open(os.path.join(d, files2['dark']), encoding='utf-8').read()
        dark = after['dark']
        assert 'viewBox="0 0 838 524"' in dark, 'the desktop window is a fixed 838 x 524'
        assert 'viewBox="0 0 324 ' in after['phone-dark'], 'the phone card is 324 wide'
        assert 'opacity:0' in dark and 'linear' in dark, 'lines fade in'
        static = open(os.path.join(d, files1['static-dark']), encoding='utf-8').read()
        assert '@media' not in static and static == sr.media().static_of(dark)


def test_colours_come_from_the_token_file():
    source = open(os.path.join(HERE, 'session_recording.py'), encoding='utf-8').read()
    assert not re.search(r'#[0-9a-fA-F]{6}\b', source), 'session_recording.py hard-codes a colour'
    with tempfile.TemporaryDirectory() as d:
        _recording_root(d)
        tokens = json.load(open(os.path.join(d, sr.TOKENS), encoding='utf-8'))
        tokens['dark']['ground'] = '#010203'
        tokens['light']['ground'] = '#fdfcfb'
        tokens['dark']['signal-text'] = '#a1b2c3'
        json.dump(tokens, open(os.path.join(d, sr.TOKENS), 'w', encoding='utf-8'))
        sr.main(['render', '--name', 'REC-1', '--root', d])
        files = sr.recording(d, 'REC-1')['files']
        dark = open(os.path.join(d, files['dark']), encoding='utf-8').read()
        light = open(os.path.join(d, files['light']), encoding='utf-8').read()
        assert '#010203' in dark and '#a1b2c3' in dark and '#fdfcfb' not in dark
        assert '#fdfcfb' in light and '#010203' not in light


def test_the_byte_cap_comes_from_the_manifest():
    source = open(os.path.join(HERE, 'session_recording.py'), encoding='utf-8').read()
    assert 'MAX_BYTES' not in source, 'the fixed byte cap is replaced by the manifest budget'
    with tempfile.TemporaryDirectory() as d:
        for rel in (sr.TRANSCRIPT, sr.SVG, sr.SVG_STATIC, sr.LANDING, sr.TOOL_REFERENCE, sr.TOKENS, sr.MANIFEST):
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            shutil.copy(os.path.join(sr.REPO, rel), os.path.join(d, rel))
        m = json.load(open(os.path.join(d, sr.MANIFEST), encoding='utf-8'))
        entry = next(a for a in m['assets'] if a['id'] == sr.DEFAULT_NAME)
        size = os.path.getsize(os.path.join(d, sr.SVG))
        entry['budget_bytes'] = size - 1
        json.dump(m, open(os.path.join(d, sr.MANIFEST), 'w', encoding='utf-8'))
        found = '\n'.join(sr.problems(d))
        assert f'over the {size - 1} byte budget' in found, found


def test_site_check_runs_the_recording_check():
    assert 'session_recording' in open(os.path.join(HERE, 'site_check.py'), encoding='utf-8').read()


# --- P25.02: the README recordings REC-0...REC-6 ----------------------------------------------------------


def _rec(name='REC-1'):
    """A transcript of a README recording that holds every rule (built from a synthetic stream)."""
    t = sr.transcript_from_stream(_stream(), sr.WEEKLY_QUESTION + ' This week is 2026-09-24 to 2026-09-30.')
    t['steps'][1]['args'] = 'project: "Mossy Riddle", sql: "SELECT 1"'
    t['steps'][1]['name'] = 'sql_query'
    t['model'] = sr.FIXED_MODEL
    t.update(name=name, demo={'end': '2026-09-30'}, human_steps=[],
             mcp_config={'type': 'http', 'url': sr.MCP_URL, 'headersHelper': sr.HELPER},
             token={'source': 'agent-header', 'scopes': ['read']})
    if name == 'REC-4':
        t['mcp_config'] = {'type': 'http', 'url': sr.MCP_URL, 'headers': {'Authorization': 'Bearer <token>'}}
        t['token'] = {'source': 'reveal page', 'scopes': ['read', 'propose']}
        t['human_steps'] = list(sr.REC4_HUMAN_STEPS)
        t['steps'].append({'t': 9.0, 'kind': 'card', 'lines': ['MIA · Review · Mossy Riddle', 'Approved · applied']})
    return t


def _found(t, name='REC-1', claims=()):
    return '\n'.join(sr.recording_problems(t, name, claims))


def test_every_readme_recording_is_a_clean_real_session():
    manifest = json.load(open(os.path.join(sr.REPO, sr.MANIFEST), encoding='utf-8'))
    ids = {a['id'] for a in manifest['assets']}
    for name in sr.RECS:
        assert name in ids, f'{name} has no media.json entry'
        found = sr.problems(sr.REPO, name)
        assert not found, found
        t = json.load(open(os.path.join(sr.REPO, sr.recording(sr.REPO, name)['transcript']), encoding='utf-8'))
        assert t['demo']['end'] == '2026-09-30' and t['client'].startswith('Claude Code ')
    rec4 = json.load(open(os.path.join(sr.REPO, sr.recording(sr.REPO, 'REC-4')['transcript']), encoding='utf-8'))
    assert rec4['steps'][-1]['kind'] == 'card', 'REC-4 ends on the approval card'
    rec6 = json.load(open(os.path.join(sr.REPO, sr.recording(sr.REPO, 'REC-6')['transcript']), encoding='utf-8'))
    assert rec6['steps'][0]['text'].startswith(sr.WEEKLY_QUESTION)


def test_a_clean_recording_passes_every_rule():
    assert _found(_rec()) == ''
    assert _found(_rec('REC-4'), 'REC-4') == ''
    assert _found(_rec('REC-6'), 'REC-6', ['provenance: core.x']) == ''


def test_refusals_errors_and_unknown_tools_fail():
    t = _rec()
    t['steps'][-1]['text'] = "I can't access the revenue table from here."
    assert 'refusal' in _found(t)
    t = _rec()
    t['steps'][2]['error'] = True
    assert 'error result' in _found(t)
    t = _rec()
    t['steps'][1]['name'] = 'actions_approve'
    assert 'is not in TOOLS' in _found(t)


def test_tokens_addresses_and_home_paths_fail():
    for leak, why in (('mia_' + 'Q' * 30, 'token'), ('10.20.30.40', 'IP address'), ('/home/dev/mia', 'home path')):
        t = _rec()
        t['steps'][-1]['text'] += ' ' + leak
        assert why in _found(t), leak
    t = _rec()
    t['steps'][-1]['text'] += ' panel on 127.0.0.1:8790'  # the documented loopback install address
    assert _found(t) == ''


def test_only_the_fixed_client_counts():
    t = _rec()
    t['client'] = 'Cursor 1.0'
    assert 'fixed client' in _found(t)
    t = _rec()
    t['model'] = 'another-model'
    assert 'fixed client' in _found(t)
    t = _rec()
    t['mcp_config'] = {'type': 'http', 'url': sr.MCP_URL, 'headers': {'Authorization': 'Bearer x'}}
    assert sr.HELPER in _found(t)


def test_claims_must_appear_verbatim():
    assert 'claim "Saffron Ladder lost 42%"' in _found(_rec(), claims=['Saffron Ladder lost 42%'])


def test_rec4_ends_on_the_card_with_its_four_human_steps_and_a_token_page_token():
    t = _rec('REC-4')
    t['steps'].pop()
    assert 'does not end on the approval card' in _found(t, 'REC-4')
    t = _rec('REC-4')
    t['human_steps'] = t['human_steps'][:2]
    assert 'four human steps' in _found(t, 'REC-4')
    t = _rec('REC-4')
    t['mcp_config'] = {'type': 'http', 'url': sr.MCP_URL, 'headersHelper': sr.HELPER}
    t['token'] = {'source': 'agent-header', 'scopes': ['read', 'propose']}
    assert 'never a helper token' in _found(t, 'REC-4')


def test_rec6_asks_the_weekly_question():
    t = _rec('REC-6')
    t['steps'][0]['text'] = "What's my ROAS by country for Mossy Riddle?"
    assert 'weekly question' in _found(t, 'REC-6')


def test_a_transcript_cut_by_hand_fails():
    t = _rec()
    del t['steps'][2]  # the tool result: the answer now follows a call without its result
    found = _found(t)
    assert 'cut by hand' in found, found
    t = _rec()
    del t['steps'][1:3]  # the call and its result: an answer with no tool result before it
    assert 'no tool result before it' in _found(t)


def test_capture_merges_turns_and_the_recorders_steps():
    stream = _stream()
    again = [json.dumps({'t': 20.0 + json.loads(x)['t'], 'e': json.loads(x)['e']}) for x in stream]
    events = [{'t': 12.0, 'kind': 'human', 'text': 'opened the page'},
              {'t': 30.0, 'kind': 'card', 'lines': ['MIA · Review', 'Approved']}]
    t = sr.transcript_from_stream(stream + again, ['first?', 'second?'], start=0.0, events=events)
    kinds = [s['kind'] for s in t['steps']]
    assert kinds == ['prompt', 'tool', 'result', 'text', 'human', 'prompt', 'tool', 'result', 'text', 'card'], kinds
    assert t['steps'][0]['t'] == 1.0 and t['steps'][5]['text'] == 'second?'
    svg = sr.render(t)
    assert '◆ you: opened the page' in svg and '│ MIA · Review │' in svg


def test_a_long_wait_is_shortened_and_labelled_with_its_real_duration():
    t = _rec()
    t['steps'][2]['t'] = 42.5  # the tool ran 39.5 s
    t['steps'][3]['t'] = 44.0
    lines = sr.screen_lines(t)
    assert any(text == '  · 39.5 s'.replace('39.5 s', '40 s') for _, _, text in lines), lines
    assert lines[-1][0] < 15, 'the wait is shown at most IDLE_CAP long'


def _docker(labels, cid='0f3c9a7d1e2b'):
    """A fake `docker`: `inspect` answers with the container's id and labels (None: no such container)."""
    calls = []

    class Done:
        def __init__(self, code, out=''):
            self.returncode, self.stdout, self.stderr = code, out, ''

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[:2] == ['docker', 'inspect']:
            return Done(1) if labels is None else Done(0, json.dumps([{'Id': cid, 'Config': {'Labels': labels}}]))
        return Done(0)
    return calls, run


def test_the_recorder_never_removes_a_mia_container_it_did_not_start():
    import record_sessions as rs
    keep = rs.subprocess.run
    try:
        for labels in ({}, {'t3.project': 'mia'}, {rs.OWNER_LABEL: 'someone else'}):
            calls, rs.subprocess.run = _docker(labels)
            try:
                rs.stop()
                raise AssertionError(f'removed a container with labels {labels}')
            except SystemExit as e:
                assert 'not started by record_sessions' in str(e), e
            assert not [c for c in calls if c[:2] == ['docker', 'rm']], calls
        calls, rs.subprocess.run = _docker({rs.OWNER_LABEL: rs.OWNER_VALUE})
        rs.stop()
        # by the id of the container whose label was checked: a `mia` started by someone else in between is
        # another id, so `docker rm` misses it instead of removing it and its volumes
        assert [c for c in calls if c[:2] == ['docker', 'rm']] == [['docker', 'rm', '-fv', '0f3c9a7d1e2b']], calls
        calls, rs.subprocess.run = _docker(None)
        rs.stop()
        assert not [c for c in calls if c[:2] == ['docker', 'rm']], calls
    finally:
        rs.subprocess.run = keep
    assert f'{rs.OWNER_LABEL}={rs.OWNER_VALUE}' in rs.DOCKER_RUN, 'the recorder marks the container it starts'


def test_a_table_wider_than_the_phone_is_shown_row_by_row_and_nothing_runs_past_the_edge():
    t = {'client': 'Claude Code 9', 'model': 'm', 'data': 'd', 'steps': [
        {'t': 0.0, 'kind': 'prompt', 'text': 'How much is left?'},
        {'t': 1.0, 'kind': 'text', 'text': '| App | Revenue (before refunds) | Refunds | Ad spend | **Left** |\n'
                                           '|---|---:|---:|---:|---:|\n'
                                           '| Cedar Ritual | $2,831.25 | −$363.67 | $1,334.66 | **$1,132.92** |\n'
                                           '| | – | – | $543.87 | −$543.87 |'}]}
    cols = sr.LAYOUTS['phone'][5]
    lines = [text for _, _, text in sr.screen_lines(t, cols)]
    assert all(len(x) <= cols for x in lines), [x for x in lines if len(x) > cols]
    assert any('Left: $1,132.92' in x for x in lines), lines
    assert any('Cedar Ritual' in x for x in lines) and any('Ad spend: $543.87' in x for x in lines), lines
    wide = [text for _, _, text in sr.screen_lines(t, sr.LAYOUTS['window'][5])]
    assert any('│ Cedar Ritual │' in x for x in wide), 'a table that fits stays a table'
    for name in sr.RECS + (sr.DEFAULT_NAME,):
        rec = sr.recording(sr.REPO, name)
        with open(os.path.join(sr.REPO, rec['transcript']), encoding='utf-8') as f:
            transcript = json.load(f)
        for layout, (*_, cols) in sr.LAYOUTS.items():
            over = [x for _, _, x in sr.screen_lines(transcript, cols) if len(x) > cols]
            assert not over, (name, layout, over[:2])


def _reduced_view(svg):
    """(height, [(y, text)]) of what a reduced-motion viewer sees: the still with its reduced block applied,
    the group it shows and the group's scroll offset."""
    import html as h
    still = sr.media().static_of(svg)
    height = int(re.search(r'height="(\d+)"', still).group(1))
    hidden = set(re.findall(r'\.([a-z])\{display:none\}', still.split('<style>')[1].split('</style>')[0]))
    shown = set(re.findall(r'\.([a-z])\{display:inline\}', still))
    hidden -= shown
    offsets = {c: int(o) for c, o in re.findall(r'\.([a-z])\{animation:none;transform:translateY\(-(\d+)px\)\}',
                                                still)}
    out = []
    for group, body in re.findall(r'<g class="([a-z])">(.*?)</g>', still, re.S):
        if group in hidden:
            continue
        for y, text in re.findall(r'<text class="[^"]*" x="\d+" y="(\d+)">([^<]*)</text>', body):
            out.append((int(y) - offsets.get(group, 0), h.unescape(text)))
    return height, out


def test_reduced_motion_shows_the_question_the_calls_and_the_answer_in_one_frame():
    with open(os.path.join(sr.REPO, sr.TRANSCRIPT), encoding='utf-8') as f:
        t = json.load(f)
    for layout in sr.LAYOUTS:
        width, height, font, _, pad, cols = sr.LAYOUTS[layout]
        top = sr.TOP + pad + font
        _, seen = _reduced_view(sr.render(t, 'dark', layout))
        inside = [text for y, text in seen if top <= y <= height - pad]
        joined = ' '.join(inside)
        assert inside and inside[0].startswith('> Which Mossy Riddle'), (layout, inside[:3])
        for call in ('project_resolve', 'catalog_list', 'sql_query'):
            assert call in joined, (layout, call, inside)
        assert "I can't answer for last month" in ' '.join(joined.split()), (layout, inside)
        assert len(inside) == len(seen), (layout, 'a line of the reduced-motion frame is off the window')


def _capture_rec1(rs, d, image_demo, served_by='5e1f0a2b3c4d'):
    keep = rs.REPO, rs.RAW, rs.image_demo
    rs.REPO, rs.RAW, rs.image_demo = d, os.path.join(d, 'raw'), image_demo
    try:
        os.makedirs(rs.RAW, exist_ok=True)
        with open(rs.raw('REC-1', 'jsonl'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(_stream()) + '\n')
        if served_by:
            with open(rs.raw('REC-1', rs.SERVED_BY), 'w', encoding='utf-8') as f:
                f.write(served_by)
        rs.capture('REC-1', ['Which campaigns lost installs?'], dict(rs.SHOWN_CONFIG, headersHelper=sr.HELPER),
                   {'source': 'agent-header', 'scopes': ['read']})
        with open(os.path.join(d, sr.RECORDINGS, 'REC-1.json'), encoding='utf-8') as f:
            return json.load(f)['demo']
    finally:
        rs.REPO, rs.RAW, rs.image_demo = keep


def test_a_capture_records_the_demo_it_was_recorded_on():
    import record_sessions as rs
    media = sr.media()
    current = (media.demo_hash(sr.REPO), media.truths_version(sr.REPO))
    with tempfile.TemporaryDirectory() as d:
        demo = _capture_rec1(rs, d, lambda cid: current)
    assert (demo['hash'], demo['truths_version']) == current, demo


def test_a_recording_made_on_an_unrecorded_setup_says_so():
    """P25.12: `record_sessions.py instance` sets an instance up as REC-0 does without recording REC-0 again; a
    session captured on it names that in its header instead of "the container REC-0 set up"."""
    import record_sessions as rs
    media = sr.media()
    current = (media.demo_hash(sr.REPO), media.truths_version(sr.REPO))
    for by, says in ((None, 'the container REC-0 set up'), (rs.UNRECORDED_SETUP, 'not recorded'),
                     ('REC-0', 'the container REC-0 set up')):
        with tempfile.TemporaryDirectory() as d:
            keep = rs.RAW
            rs.RAW = os.path.join(d, 'raw')
            try:
                os.makedirs(rs.RAW, exist_ok=True)
                if by:
                    rs.write_setup_by(by)
            finally:
                rs.RAW = keep
            _capture_rec1(rs, d, lambda cid: current)
            with open(os.path.join(d, sr.RECORDINGS, 'REC-1.json'), encoding='utf-8') as f:
                head = json.load(f)
            assert says in head['instance'], (by, head['instance'])
            assert (by == rs.UNRECORDED_SETUP) == ('not recorded' in head['human_steps'][0]), head['human_steps']
    assert 'pull request' in rs.PLANS['REC-1'][0], 'J-06: the short session goes down to the pull request'


def test_a_capture_on_an_image_with_an_older_demo_is_refused():
    """The session ran on the demo inside the container's image: an image built before the demo changed in the
    work tree must not be captured under the work tree's demo hash (media.py would count it as current)."""
    import record_sessions as rs
    media = sr.media()
    current = media.truths_version(sr.REPO)
    for stale in (('sha256:' + '0' * 64, current), (media.demo_hash(sr.REPO), (current or 0) + 1)):
        with tempfile.TemporaryDirectory() as d:
            try:
                _capture_rec1(rs, d, lambda cid: stale)
                raise AssertionError(f'captured a session run on demo {stale}')
            except SystemExit as e:
                assert 'rebuild' in str(e), e
            assert not os.path.exists(os.path.join(d, sr.RECORDINGS, 'REC-1.json')), 'nothing is written'


def test_the_demo_check_is_bound_to_the_container_that_served_the_session():
    """P25.14: the demo check looked `mia` up by name, so a recording that replaced the container between
    run_turns() and the check passed the old session on the new container's demo. run_turns() binds the session
    to the id of the container serving it; the check reads that id and refuses when that container is gone."""
    import record_sessions as rs
    media = sr.media()
    current = (media.demo_hash(sr.REPO), media.truths_version(sr.REPO))
    asked = []
    with tempfile.TemporaryDirectory() as d:
        _capture_rec1(rs, d, lambda cid: asked.append(cid) or current, served_by='5e1f0a2b3c4d')
    assert asked == ['5e1f0a2b3c4d'], asked
    with tempfile.TemporaryDirectory() as d:
        try:
            _capture_rec1(rs, d, lambda cid: current, served_by=None)
            raise AssertionError('captured a session bound to no container')
        except SystemExit as e:
            assert 'no container' in str(e), e
        assert not os.path.exists(os.path.join(d, sr.RECORDINGS, 'REC-1.json')), 'nothing is written'

    calls = []

    class Done:
        def __init__(self, code, out=''):
            self.returncode, self.stdout, self.stderr = code, out, 'No such container'

    def gone(cmd, **kw):  # the session's container was replaced: only the new `mia` answers
        calls.append(cmd)
        if cmd[:2] == ['docker', 'exec'] and cmd[2] == 'mia':
            return Done(0, '/app/mia/demo\n')
        return Done(1)
    keep = rs.subprocess.run
    try:
        rs.subprocess.run = gone
        try:
            rs.image_demo('5e1f0a2b3c4d')
            raise AssertionError('checked the demo of a container that no longer exists')
        except SystemExit as e:
            assert 'gone' in str(e), e
        assert all('mia' not in c[2:3] for c in calls if c[:2] in (['docker', 'exec'], ['docker', 'cp'])), calls
        assert not [c for c in calls if c[:2] == ['docker', 'cp']], calls
        # run_turns() binds the session to the id `mia` has when the session starts
        calls, rs.subprocess.run = _docker({rs.OWNER_LABEL: rs.OWNER_VALUE}, cid='77aa88bb99cc')
        with tempfile.TemporaryDirectory() as d:
            raw_dir, rs.RAW = rs.RAW, d
            try:
                assert rs.bind_container('REC-2') == '77aa88bb99cc'
                with open(rs.raw('REC-2', rs.SERVED_BY), encoding='utf-8') as f:
                    assert f.read().strip() == '77aa88bb99cc'
                calls, rs.subprocess.run = _docker(None)
                try:
                    rs.bind_container('REC-2')
                    raise AssertionError('bound a session to no container')
                except SystemExit as e:
                    assert 'no container' in str(e), e
                assert not os.path.exists(rs.raw('REC-2', rs.SERVED_BY)), 'an old binding is not left behind'
            finally:
                rs.RAW = raw_dir
    finally:
        rs.subprocess.run = keep
    source = open(rs.__file__, encoding='utf-8').read()
    run_turns = source.split('def run_turns(')[1].split('\ndef ')[0]
    assert 'bind_container(name)' in run_turns, 'run_turns binds the session to its container'


def test_a_capture_refuses_a_binding_that_changed_after_its_stream_was_read():
    """P25 review r1: two recorders at once. A reads REC-1's stream, then B records REC-1 again on a fresh
    container and writes its id to the same raw binding; A must not check its old stream against B's container
    (that would pass old answers under the current demo). The binding is read with the stream and must be the
    same after the demo check; a second recorder of the same name is refused while one runs."""
    import record_sessions as rs
    media = sr.media()
    current = (media.demo_hash(sr.REPO), media.truths_version(sr.REPO))
    old, new = '0123456789ab', 'fedcba987654'
    keep = sr.transcript_from_stream

    def b_records_again(*args, **kw):  # A has read its stream; B now binds REC-1 to its fresh container
        with open(rs.raw('REC-1', rs.SERVED_BY), 'w', encoding='utf-8') as f:
            f.write(new)
        return keep(*args, **kw)
    asked = []
    with tempfile.TemporaryDirectory() as d:
        sr.transcript_from_stream = b_records_again
        try:
            _capture_rec1(rs, d, lambda cid: asked.append(cid) or (current if cid == new else ('stale', 0)),
                          served_by=old)
            raise AssertionError(f'captured an old stream on the container {asked} bound after it was read')
        except SystemExit as e:
            assert 'record' in str(e) and 'again' in str(e), e
        finally:
            sr.transcript_from_stream = keep
        assert not os.path.exists(os.path.join(d, sr.RECORDINGS, 'REC-1.json')), 'nothing is written'
        assert new not in asked, asked

    with tempfile.TemporaryDirectory() as d:
        raw_dir, rs.RAW = rs.RAW, d
        try:
            with rs.recording_lock('REC-1'):
                try:
                    with rs.recording_lock('REC-1'):
                        raise AssertionError('two recorders hold REC-1 at once')
                except SystemExit as e:
                    assert 'already' in str(e), e
                with rs.recording_lock('REC-2'):
                    pass  # another recording is not blocked
            with rs.recording_lock('REC-1'):
                pass  # released when the first recorder ends
        finally:
            rs.RAW = raw_dir
    source = open(rs.__file__, encoding='utf-8').read()
    main = source.split('def main(')[1]
    assert 'recording_lock(name)' in main, 'record runs under the per-recording lock'


def test_rec4_takes_its_token_from_the_single_use_reveal_page():
    t = _rec('REC-4')
    assert 'never a helper token' not in _found(t, 'REC-4'), _found(t, 'REC-4')
    t['token'] = {'source': 'token page', 'scopes': ['read', 'propose']}  # minted by the panel API directly
    assert 'reveal page' in _found(t, 'REC-4'), _found(t, 'REC-4')
    assert any('reveal page' in h for h in sr.REC4_HUMAN_STEPS), sr.REC4_HUMAN_STEPS
    import record_sessions as rs
    assert 'mcp_token_create' in ' '.join(rs.PLANS['REC-4-setup']), 'the setup session asks for the token'
    source = open(rs.__file__, encoding='utf-8').read()
    assert "'/api/mcp/tokens'" not in source, 'the recorder must not mint the REC-4 token through the panel API'
    assert "reveal_token('REC-4-setup'" in source, 'the kept link is opened on the reveal page'
    calls = []
    keep = rs.keep_reveal_link
    try:
        rs.keep_reveal_link = lambda name, url: calls.append((name, url))
        import io
        stdin, stdout = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(json.dumps({'url': 'http://127.0.0.1:8797/reveal/abcdefghijklmnop'})), \
            io.StringIO()
        os.environ['MIA_REC_NAME'], pause = 'REC-4-setup', rs.HUMAN_PAUSE
        rs.HUMAN_PAUSE = 0
        try:
            rs.human_hook()
            answer = sys.stdout.getvalue()
        finally:
            sys.stdin, sys.stdout, rs.HUMAN_PAUSE = stdin, stdout, pause
    finally:
        rs.keep_reveal_link = keep
    assert calls == [('REC-4-setup', 'http://127.0.0.1:8797/reveal/abcdefghijklmnop')], calls
    assert '"accept"' in answer, answer


def test_rec6_still_phone_frame_shows_the_whole_weekly_table():
    """P25.13: at 324 px with reduced motion, REC-6's still frame showed the weekly table cut before Mossy Riddle's
    "Left", Saffron Ladder's amounts and the unassigned spend. The frame now holds the question and every row and
    column of the table, each line inside the card."""
    rec = sr.recording(sr.REPO, 'REC-6')
    with open(os.path.join(sr.REPO, rec['transcript']), encoding='utf-8') as f:
        t = json.load(f)
    width, height, font, _, pad, cols = sr.LAYOUTS['phone']
    top = sr.TOP + pad + font
    for theme in ('dark', 'light'):
        _, seen = _reduced_view(sr.render(t, theme, 'phone'))
        inside = [text for y, text in seen if top <= y <= height - pad]
        assert len(inside) == len(seen), 'a line of the reduced-motion frame is off the card'
        assert all(len(x) <= cols for x in inside), [x for x in inside if len(x) > cols]
        assert inside[0].startswith('> How much is left this week'), inside[:2]
        joined = ' '.join(' '.join(inside).split())
        for header in ('Revenue (before', 'refunds)', 'Refunds', 'Ad spend', 'Left'):
            assert header in joined, (header, inside)
        for app, values in (('Cedar Ritual', ('$2,831.25', '−$363.67', '$1,334.66', '$1,132.92')),
                            ('Mossy Riddle', ('$2,644.07', '−$185.91', '$2,202.70', '$255.47')),
                            ('Saffron Ladder', ('$965.84', '−$28.55', '$506.96', '$430.33')),
                            ('Not assigned to an app', ('$543.87', '−$543.87'))):
            row = next((i for i, x in enumerate(inside) if x.strip(' ●') == app), None)
            assert row is not None, (app, inside)
            after = ' '.join(inside[row + 1:row + 3])
            for v in values:
                assert v in after, (app, v, inside[row:row + 3])


def test_an_answer_whose_table_has_no_data_rows_still_gets_its_reduced_motion_frame():
    """P25.17: a still frame whose answer opens with a table that has only its header (and separator) row raised
    ValueError in the compact grid; the frame now falls back to the answer's text cut with a dim "…" line."""
    answer = '| App | Revenue | Refunds | Ad spend | Left |\n|---|---|---|---|---|\n' + '\n'.join(
        f'Line {i} of a long note after the empty table.' for i in range(40))
    t = {'steps': [{'t': 0.0, 'kind': 'prompt', 'text': 'How much is left this week?'},
                   {'t': 1.0, 'kind': 'tool', 'name': 'sql_query', 'args': 'prj-x'},
                   {'t': 2.0, 'kind': 'text', 'text': answer}]}
    width, height, font, _, pad, cols = sr.LAYOUTS['phone']
    rows = 12
    frame = sr.still_lines(t, cols, rows)
    assert len(frame) == rows, frame
    assert frame[0] == ('p', '> How much is left this week?'), frame[:2]
    assert ('t', '● mia - sql_query (prj-x)') in frame, frame
    assert frame[-1] == ('w', '  …'), frame[-2:]
    text = [('a', ('● ' if i == 0 else '  ') + x) for i, x in enumerate(sr._answer_lines(answer, cols))]
    assert frame[4:-1] == text[:rows - 5], frame  # the answer's text frame, cut before its dim "…" line
    assert all(len(text) <= cols for _, text in frame), frame
    for layout in sr.LAYOUTS:
        assert sr.render(t | {'format': 'mia-session-recording', 'version': 1, 'client': 'c', 'model': 'm',
                              'data': 'd'}, 'dark', layout)


def test_rec3_runs_conversation_one_again_on_a_fresh_instance():
    """P25.18: `record REC-3` skipped conversation one whenever a raw REC-3a.jsonl existed, so after `instance`
    (or a new REC-0) the fresh container had no note for turn two to approve. Conversation one is reused only
    when it was served by the container running now; otherwise it runs again on it."""
    import record_sessions as rs
    keep = (rs.subprocess.run, rs.run_turns, rs.approve_notes, rs.capture, rs.RAW)
    try:
        for bound, now, reruns in (('0ld0c0nta1ner', 'fre5hc0nta1n', True), (None, 'fre5hc0nta1n', True),
                                   ('fre5hc0nta1n', 'fre5hc0nta1n', False)):
            with tempfile.TemporaryDirectory() as d:
                rs.RAW = d
                with open(rs.raw('REC-3a', 'jsonl'), 'w', encoding='utf-8') as f:
                    f.write('{"t": 1.0, "e": {}}\n')
                if bound:
                    with open(rs.raw('REC-3a', rs.SERVED_BY), 'w', encoding='utf-8') as f:
                        f.write(bound)
                ran = []
                _, rs.subprocess.run = _docker({rs.OWNER_LABEL: rs.OWNER_VALUE}, cid=now)
                rs.run_turns = lambda name, server, prompts, between=None: ran.append(name)
                rs.approve_notes = lambda name, project: ran.append('approve')
                rs.capture = lambda name, *a, **kw: ran.append('capture')
                rs.record('REC-3')
                want = (['REC-3a'] if reruns else []) + ['approve', 'REC-3', 'capture']
                assert ran == want, (bound, now, ran)
    finally:
        rs.subprocess.run, rs.run_turns, rs.approve_notes, rs.capture, rs.RAW = keep



# --- P25.33: the title bar names the client and the pinned demo end; REC-4 says demo sandbox ---------------


def _load_rec(name):
    with open(os.path.join(sr.REPO, sr.recording(sr.REPO, name)['transcript']), encoding='utf-8') as f:
        return json.load(f)


def _header(svg):
    import html as h
    return h.unescape(re.search(r'<text class="h" x="\d+" y="18">([^<]*)</text>', svg).group(1))


def _animated_texts(svg):
    """The text lines of the animated content group, in screen order."""
    import html as h
    body = re.search(r'<g class="s">(.*?)</g>', svg, re.S).group(1)
    return [h.unescape(x) for x in re.findall(r'<text class="[^"]*" x="\d+" y="\d+">([^<]*)</text>', body)]


SANDBOX = 'demo sandbox: nothing was sent to TikTok Ads'


def _after_card(texts):
    """The words of the lines after the last card box's bottom edge, joined."""
    end = max(i for i, x in enumerate(texts) if x.startswith('└'))
    return ' '.join(' '.join(texts[end + 1:]).split())


def test_no_title_bar_is_cut():
    for name in sr.RECS:
        t = _load_rec(name)
        for layout in sr.LAYOUTS:
            for theme in ('dark', 'light'):
                header = _header(sr.render(t, theme, layout))
                assert not header.endswith('…'), (name, layout, theme, header)


def test_the_title_bar_names_the_pinned_end():
    for name in sr.RECS:
        t = _load_rec(name)
        assert t['demo']['end'] == '2026-09-30'
        for layout in sr.LAYOUTS:
            header = _header(sr.render(t, 'dark', layout))
            assert '2026-09-30' in header and header.startswith('Claude Code'), (name, layout, header)
    window = _header(sr.render(_load_rec('REC-1'), 'dark', 'window'))
    assert window == 'Claude Code 2.1.354 · claude-opus-5-5 · MIA demo data to 2026-09-30', window
    phone = _header(sr.render(_load_rec('REC-1'), 'dark', 'phone'))
    assert phone == 'Claude Code · demo to 2026-09-30', phone


def test_the_landing_session_keeps_its_header():
    with open(os.path.join(sr.REPO, sr.TRANSCRIPT), encoding='utf-8') as f:
        t = json.load(f)
    assert 'demo' not in t
    header = _header(sr.render(t, 'dark', 'window'))
    assert header == f"{t['client']} · {t['model']} · {t['data']}", header


def test_rec4_says_demo_sandbox_nothing_sent():
    t = _load_rec('REC-4')
    for layout in sr.LAYOUTS:
        cols = sr.LAYOUTS[layout][5]
        for theme in ('dark', 'light'):
            svg = sr.render(t, theme, layout)
            animated = _animated_texts(svg)
            assert SANDBOX in _after_card(animated), (layout, theme, animated[-6:])
            assert all(len(x) <= cols for x in animated), layout
            _, seen = _reduced_view(svg)
            still = [text for _, text in sorted(seen)]
            assert SANDBOX in _after_card(still), (layout, theme, still[-6:])
            # the line is drawn in the dim-warn class
            assert re.search(r'<text class="l u g\d+" x="\d+" y="\d+">demo sandbox', svg), layout
    # the committed files (animated and -static) show it too
    for variant, rel in sr.recording(sr.REPO, 'REC-4')['files'].items():
        with open(os.path.join(sr.REPO, rel), encoding='utf-8') as f:
            svg = f.read()
        assert 'demo sandbox: nothing was' in svg, variant


def test_no_sandbox_line_without_demo_or_applied_card():
    rec4 = _rec('REC-4')
    rec4['steps'][-1]['lines'] = ['MIA · Review · Mossy Riddle', 'tiktok_ads: set_status campaign/1',
                                  'Approved · applied']
    assert any('demo sandbox' in x for _, _, x in sr.screen_lines(rec4, 95)), 'the fixture itself gets the line'
    no_demo = json.loads(json.dumps(rec4))
    del no_demo['demo']
    not_applied = json.loads(json.dumps(rec4))
    not_applied['steps'][-1]['lines'] = ['MIA · Review · Mossy Riddle', 'tiktok_ads: set_status campaign/1',
                                         'Waiting for approval']
    no_source = json.loads(json.dumps(rec4))
    no_source['steps'][-1]['lines'] = ['MIA · Review · Mossy Riddle', 'Approved · applied']
    for t in (no_demo, not_applied, no_source, _load_rec('REC-6')):
        for layout in sr.LAYOUTS:
            svg = sr.render(t, 'dark', layout)
            assert 'demo sandbox' not in svg, layout


def _still_of(name, layout, theme='light'):
    rec = sr.recording(sr.REPO, name)
    with open(os.path.join(sr.REPO, rec['transcript']), encoding='utf-8') as f:
        t = json.load(f)
    width, height, font, _, pad, cols = sr.LAYOUTS[layout]
    top = sr.TOP + pad + font
    rows = (height - pad - top) // sr.LINE_H + 1
    _, seen = _reduced_view(sr.render(t, theme, layout))
    inside = [text for y, text in sorted(seen) if top <= y <= height - pad]
    assert len(inside) == len(seen), (name, layout, 'a line of the reduced-motion frame is off the card')
    return t, inside, rows, cols


def test_rec6_still_ends_on_the_answer_not_on_a_cut_line():
    """P25.39: REC-6's final window frame ended on a dim "…" line under the weekly table with a third of the card
    empty. The still now ends on whole blocks of the answer (its table and the bullets that fit), never on "…"."""
    for layout in sr.LAYOUTS:
        for theme in ('dark', 'light'):
            _, inside, rows, cols = _still_of('REC-6', layout, theme)
            assert all(x.strip() != '…' for x in inside), (layout, theme, inside[-3:])
            assert all(len(x) <= cols for x in inside), (layout, [x for x in inside if len(x) > cols])
            assert '$430.33' in ' '.join(inside), (layout, inside)
    _, window, rows, _ = _still_of('REC-6', 'window')
    joined = ' '.join(' '.join(window).split())
    for bullet in ('Mossy Riddle has the thinnest margin.', 'Cedar Ritual has the most refunds',
                   "$544 of spend isn't linked to any app yet."):
        assert bullet in joined, (bullet, window)  # the room under the table holds the bullets that fit
    assert window[-1].endswith('if you like.'), window[-2:]  # the last line closes a sentence


def test_rec4_still_names_every_tool_whole():
    """P25.39: REC-4's still cut its tool summary at "sql_quer…". The summary wraps inside the card and names
    each tool the turn called whole."""
    for layout in sr.LAYOUTS:
        t, inside, rows, cols = _still_of('REC-4', layout)
        start = max(i for i, s in enumerate(t['steps']) if s['kind'] == 'prompt')
        names = list(dict.fromkeys(s['name'] for s in t['steps'][start:] if s['kind'] == 'tool'))
        first = next(i for i, x in enumerate(inside) if x.startswith('● mia - '))
        end = next(i for i in range(first + 1, len(inside)) if not inside[i].startswith('  '))
        summary = ' '.join(x.strip() for x in inside[first:end])
        assert '…' not in summary, (layout, summary)
        listed = summary.split(': ', 1)[1].split(', ')
        assert listed == names, (layout, listed, names)
        assert all(len(x) <= cols for x in inside), (layout, [x for x in inside if len(x) > cols])


def test_a_still_fills_its_room_with_whole_answer_blocks():
    """P25.39: an answer longer than the frame shows as many of its whole paragraphs and bullets as fit, and no dim
    "…" line; a bullet that does not fit whole is left out, not cut."""
    answer = ('First paragraph of the answer.\n\n- Bullet one is short.\n- Bullet two is short too.\n'
              '- Bullet three runs long: ' + 'word ' * 40 + 'end.\n\nClosing paragraph.')
    t = {'steps': [{'t': 0.0, 'kind': 'prompt', 'text': 'What changed?'},
                   {'t': 1.0, 'kind': 'tool', 'name': 'sql_query', 'args': 'prj-x'},
                   {'t': 2.0, 'kind': 'text', 'text': answer}]}
    cols = 40
    rows = 10  # prompt, blank, call, blank: six rows for the answer
    frame = sr.still_lines(t, cols, rows)
    assert [x for _, x in frame[4:]] == ['● First paragraph of the answer.', '  ', '  - Bullet one is short.',
                                         '  - Bullet two is short too.'], frame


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
