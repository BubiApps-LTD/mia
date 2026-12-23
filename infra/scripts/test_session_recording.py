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
