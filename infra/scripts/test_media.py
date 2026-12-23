#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P25.01 (ADR-0061): the media manifest docs/assets/media.json and the media:check gate.

Every case builds a small repository in a temporary folder (README, one asset, its transcript and input, the
manifest) and breaks one rule; the repository itself must pass. The forbidden-name case uses only P23.04's
fictitious entries, written into a test-local list. Run: python3 this file"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import forbidden_names as fn  # noqa: E402
import media  # noqa: E402

ALT = 'Revenue fell after the paywall change; MIA shows the rows behind it.'
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="100" viewBox="0 0 400 100" role="img">\n'
       '<title>A finding</title>\n'
       '<style>text{font:14px ui-monospace,monospace}</style>\n'
       '<text x="10" y="30">{body}</text>\n'
       '</svg>\n')
BODY = 'Trial starts fell after paywall: preselect the annual trial plan (PR #212)'
TRANSCRIPT = {'format': 'mia-session-recording', 'version': 1, 'client': 'Claude Code 9', 'model': 'm',
              'data': 'MIA demo data', 'steps': [
                  {'t': 0.0, 'kind': 'prompt', 'text': 'Why did trial starts fall?'},
                  {'t': 1.0, 'kind': 'tool', 'name': 'sql_query', 'args': 'project: "prj-saffron-ladder"'},
                  {'t': 2.0, 'kind': 'text', 'text': BODY}]}


def sha(data):
    return 'sha256:' + hashlib.sha256(data.encode()).hexdigest()


def write(root, rel, data):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(data)


def build(root, svg=None, alt=ALT, readme_alt=None, claims=('PR #212',), budget=None, transcript=None):
    """A minimal repository with one README figure; returns the manifest dict written."""
    svg = SVG.replace('{body}', BODY) if svg is None else svg
    write(root, 'docs/assets/fig.svg', svg)
    t = json.dumps(transcript or TRANSCRIPT, ensure_ascii=False)
    write(root, 'docs/assets/recordings/rec-x.json', t)
    write(root, 'README.md', f'# X\n\n<img src="docs/assets/fig.svg" alt="{alt if readme_alt is None else readme_alt}">\n')
    write(root, 'site/src/content/docs/reference/mcp-tools.md', '# Tools\n\n## sql_query\n\nx\n')
    entry = {'id': 'fig', 'files': {'default': 'docs/assets/fig.svg'}, 'generator': None,
             'transcript': 'docs/assets/recordings/rec-x.json',
             'inputs': {'docs/assets/recordings/rec-x.json': sha(t)},
             'demo_hash': None, 'truths_version': None, 'claims': list(claims),
             'budget_bytes': len(svg.encode()) if budget is None else budget,
             'min_font_px': {'desktop': 14, 'phone': 14}, 'alt': alt}
    manifest = {'format': 'mia-media-manifest', 'version': 1, 'assets': [entry]}
    write(root, media.MANIFEST, json.dumps(manifest, indent=1, ensure_ascii=False) + '\n')
    return manifest


def errors(root):
    return '\n'.join(media.problems(root)[0])


def test_a_clean_fixture_passes():
    with tempfile.TemporaryDirectory() as d:
        build(d)
        assert errors(d) == '', errors(d)


def test_a_stale_input_hash_fails_with_the_rebuild_command():
    with tempfile.TemporaryDirectory() as d:
        build(d)
        write(d, 'docs/assets/recordings/rec-x.json', json.dumps(TRANSCRIPT) + ' ')
        found = errors(d)
        assert 'stale' in found and 'python3 infra/scripts/media.py --rebuild fig' in found, found


def test_a_readme_image_not_in_the_manifest_fails():
    with tempfile.TemporaryDirectory() as d:
        build(d)
        write(d, 'docs/assets/other.svg', SVG.replace('{body}', 'x'))
        with open(os.path.join(d, 'README.md'), 'a', encoding='utf-8') as f:
            f.write('\n<img src="docs/assets/other.svg" alt="x">\n')
        found = errors(d)
        assert 'docs/assets/other.svg' in found and 'not in docs/assets/media.json' in found, found


def test_a_svg_with_a_script_or_an_external_link_fails():
    for extra in ('<script>alert(1)</script>', '<a href="https://example.invalid/x"><text>y</text></a>'):
        with tempfile.TemporaryDirectory() as d:
            svg = SVG.replace('{body}', BODY).replace('</svg>', extra + '</svg>')
            build(d, svg=svg)
            found = errors(d)
            assert 'not self-contained' in found, (extra, found)
    with tempfile.TemporaryDirectory() as d:  # an internal reference is allowed
        build(d, svg=SVG.replace('{body}', BODY).replace('</svg>', '<use href="#t"/></svg>'))
        assert errors(d) == '', errors(d)


def test_an_svg_that_is_not_well_formed_fails():
    with tempfile.TemporaryDirectory() as d:  # "--" inside a comment: the browser shows an error page
        build(d, svg=SVG.replace('{body}', BODY).replace('<title>', '<!-- render --name x --><title>'))
        assert 'not well-formed XML' in errors(d), errors(d)


def test_a_claim_missing_from_the_transcript_fails():
    with tempfile.TemporaryDirectory() as d:
        t = json.loads(json.dumps(TRANSCRIPT))
        t['steps'][2]['text'] = 'Trial starts fell after paywall: preselect the annual trial plan'
        build(d, transcript=t)
        found = errors(d)
        assert '"PR #212"' in found and 'transcript' in found, found
    with tempfile.TemporaryDirectory() as d:  # and missing from the asset
        build(d, svg=SVG.replace('{body}', 'Trial starts fell'))
        found = errors(d)
        assert '"PR #212"' in found and 'docs/assets/fig.svg' in found, found


def test_the_byte_budget_is_inclusive():
    size = len(SVG.replace('{body}', BODY).encode())
    with tempfile.TemporaryDirectory() as d:
        build(d, budget=size)
        assert errors(d) == '', errors(d)
    with tempfile.TemporaryDirectory() as d:
        build(d, budget=size - 1)
        found = errors(d)
        assert f'{size} bytes' in found and f'{size - 1} byte budget' in found, found


def test_the_alt_text_must_equal_the_manifest():
    alt = 'Umsatz gefallen \u2014 \u6771\u4eac'
    with tempfile.TemporaryDirectory() as d:
        build(d, alt=alt)
        assert errors(d) == '', errors(d)
    with tempfile.TemporaryDirectory() as d:
        build(d, alt=alt, readme_alt=alt[:-1] + '\u4eba')
        found = errors(d)
        assert 'alt text' in found and 'fig' in found, found


def test_a_malformed_manifest_names_the_entry():
    with tempfile.TemporaryDirectory() as d:
        build(d)
        p = os.path.join(d, media.MANIFEST)
        text = open(p, encoding='utf-8').read()
        write(d, media.MANIFEST, text.replace('"alt": ', '"extra": 1,\n  "alt": ', 1).replace(
            f'"{ALT}"', f'"{ALT}",', 1))
        found = errors(d)
        assert 'not valid JSON' in found and '"fig"' in found, found
    with tempfile.TemporaryDirectory() as d:
        manifest = build(d)
        del manifest['assets'][0]['alt']
        write(d, media.MANIFEST, json.dumps(manifest))
        found = errors(d)
        assert 'fig' in found and 'alt' in found, found


def test_a_forbidden_name_in_visible_text_fails_through_forbidden_names():
    name = 'Office of Example Signals'  # P23.04's fictitious entry, never a real service
    with tempfile.TemporaryDirectory() as d:
        h = hashlib.sha256(f'mia-forbidden-v1:name:{fn.normalise(name)}'.encode()).hexdigest()
        write(d, fn.LIST, f'# test-local list, fictitious entries\nname {h}\n')
        build(d)
        assert errors(d) == '', errors(d)
        build(d, svg=SVG.replace('{body}', f'{BODY} for the {name}'))
        found = errors(d)
        assert 'forbidden-name list entry 1' in found and name not in found, found


def test_hygiene_tokens_home_paths_and_project_names():
    for bad, word in (('mia_' + 'A' * 30, 'token'), ('/home/someone/x', 'home path'),
                      ('prj-real-customer', 'not a demo project')):
        with tempfile.TemporaryDirectory() as d:
            build(d, svg=SVG.replace('{body}', f'{BODY} {bad}'))
            found = errors(d)
            assert word in found, (bad, found)


def test_hygiene_takes_the_portfolio_view_and_names_cut_to_the_window():
    # P25.02: an all-projects query names `project: "portfolio"`; a tool line cut to the window ends in "…"
    ids, names = media.demo_projects()
    ok = ('sql_query (project: "portfolio", sql: "SELECT 1")', 'sql_query (project: "prj-cedar-ritua…',
          'sql_query (project: "portf…', 'project_resolve (text: "Cedar Rit…')
    for text in ok:
        assert media._hygiene('x.svg', text, ids, names) == [], text
    for text in ('sql_query (project: "prj-real-customer")', 'project_resolve (text: "Acme Fit…',
                 'sql_query (project: "Real App", sql: "x")'):
        assert media._hygiene('x.svg', text, ids, names), text


def test_animated_assets_need_a_static_sibling_and_a_reduced_motion_source():
    anim = SVG.replace('{body}', BODY).replace(
        '</style>', '@keyframes k{0%{opacity:0}100%{opacity:1}}.l{animation:k 2s infinite}'
        '@media (prefers-reduced-motion:reduce){.l{animation:none;opacity:1}}</style>')
    with tempfile.TemporaryDirectory() as d:
        build(d, svg=anim, budget=4096)
        found = errors(d)
        assert 'static sibling' in found and 'prefers-reduced-motion' in found, found
        m = json.load(open(os.path.join(d, media.MANIFEST), encoding='utf-8'))
        m['assets'][0]['files']['static-default'] = 'docs/assets/fig-static.svg'
        write(d, media.MANIFEST, json.dumps(m))
        write(d, 'docs/assets/fig-static.svg', media.static_of(anim))
        write(d, 'README.md', '# X\n\n<picture>\n  <source media="(prefers-reduced-motion: reduce)" '
              f'srcset="docs/assets/fig-static.svg">\n  <img src="docs/assets/fig.svg" alt="{ALT}">\n</picture>\n')
        assert errors(d) == '', errors(d)
        write(d, 'docs/assets/fig-static.svg', anim)
        assert 'differs from a fresh render' in errors(d)


def test_the_repository_passes_and_the_gate_is_wired():
    found, _ = media.problems(REPO, strict=True)
    assert not found, found
    gate = open(os.path.join(HERE, 'gate'), encoding='utf-8').read()
    assert 'media:check)' in gate and 'media.py' in gate
    verify = open(os.path.join(HERE, 'verify.sh'), encoding='utf-8').read()
    assert verify.count('media:check') >= 2, 'media:check runs in K1 (routed) and K2'
    for doc in ('docs/development/commands.md', 'docs/development/gates.md'):
        assert '`media:check`' in open(os.path.join(REPO, doc), encoding='utf-8').read(), doc
    r = subprocess.run([sys.executable, os.path.join(HERE, 'media.py'), '--check'], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _demo_entry(d, recorded):
    """The fixture with an entry that shows demo data, built when the demo was `sha256:old`, truths 1;
    `recorded`: the demo header its transcript carries (None: a transcript without one)."""
    t = dict(TRANSCRIPT)
    if recorded is not None:
        t['demo'] = dict(recorded)
    manifest = build(d, transcript=t)
    manifest['assets'][0].update(demo_hash='sha256:old', truths_version=1)
    write(d, media.MANIFEST, json.dumps(manifest, indent=1) + '\n')


def test_a_rebuild_never_marks_an_old_recording_current_with_new_demo_data():
    current = {'hash': media.demo_hash(REPO), 'truths_version': media.truths_version(REPO)}
    for recorded in ({'end': '2026-09-30', 'hash': 'sha256:old', 'truths_version': 1}, None):
        with tempfile.TemporaryDirectory() as d:
            _demo_entry(d, recorded)
            assert 'the demo (backend/mia/demo/**) changed' in errors(d), errors(d)
            media.rebuild(d, 'fig')  # re-renders the same old transcript
            found = errors(d)
            assert 'the demo (backend/mia/demo/**) changed' in found and 'truths version 1' in found, (recorded, found)
            assert 're-record' in found, found
    with tempfile.TemporaryDirectory() as d:
        _demo_entry(d, dict(current, end='2026-09-30'))  # re-recorded on the current demo
        media.rebuild(d, 'fig')
        assert errors(d) == '', errors(d)
        entry = json.load(open(os.path.join(d, media.MANIFEST), encoding='utf-8'))['assets'][0]
        entry['demo_hash'] = 'sha256:other'
        write(d, media.MANIFEST, json.dumps({'format': 'mia-media-manifest', 'version': 1, 'assets': [entry]}))
        assert 'not the demo its transcript was recorded on' in errors(d), errors(d)


def _padded(size):
    """The fixture SVG padded with a comment to exactly `size` bytes."""
    base = SVG.replace('{body}', BODY)
    pad = size - len(base.encode()) - len('<!--  -->\n')
    return base.replace('</svg>\n', '</svg>\n<!-- ' + 'x' * pad + ' -->\n')


def test_the_first_readme_screen_is_held_to_400_kb():
    """P25.04: the fold assets together (the largest variant of each) at most media.FOLD_BYTES."""
    assert media.FOLD_BYTES == 400 * 1024 and media.README_BYTES == 2560 * 1024
    for size, ok in ((media.FOLD_BYTES, True), (media.FOLD_BYTES + 1, False)):
        with tempfile.TemporaryDirectory() as d:
            svg = _padded(size)
            assert len(svg.encode()) == size
            manifest = build(d, svg=svg)
            manifest['assets'][0]['fold'] = True
            write(d, media.MANIFEST, json.dumps(manifest, indent=1) + '\n')
            found = errors(d)
            assert ('first screen' not in found) if ok else ('first screen' in found and str(size) in found), \
                (size, found)


def test_every_readme_medium_together_is_held_to_2_5_mb():
    with tempfile.TemporaryDirectory() as d:
        manifest = build(d)
        big = _padded(media.README_BYTES + 1 - len(SVG.replace('{body}', BODY).encode()))
        write(d, 'docs/assets/big.svg', big)
        manifest['assets'].append({**manifest['assets'][0], 'id': 'big', 'files': {'default': 'docs/assets/big.svg'},
                                   'claims': [], 'transcript': None, 'inputs': {},
                                   'budget_bytes': len(big.encode()), 'readme': True})
        write(d, media.MANIFEST, json.dumps(manifest, indent=1) + '\n')
        assert 'README media are' in errors(d), errors(d)
        manifest['assets'][1]['readme'] = False  # not a README asset: not counted
        write(d, media.MANIFEST, json.dumps(manifest, indent=1) + '\n')
        assert 'README media are' not in errors(d), errors(d)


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
