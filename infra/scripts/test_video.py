#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P25.07 (ADR-0061, ADR-0057): the product video and the 15 s loop, infra/scripts/video.py.

The composition rules run everywhere: the committed HyperFrames project equals a fresh build, every caption and
window line is in the transcript it names, the vendor-mark layer never moves, and no audio element exists. The
render rules run on ffprobe output: duration in range (59.9 s fails, 60 s passes), no audio stream, size within
10 MB, the loop's first and last frames equal. They are proved on small clips made here with ffmpeg, and checked
on the real renders when docs/assets/video/build/ holds them; without them that part prints
"NOT RUN: renderer on the dev box". Run: python3 this file"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import video  # noqa: E402

BUILT = video.build(REPO)
FILM = BUILT[video.FILES['film']]
LOOP = BUILT[video.FILES['loop']]
CAPTIONS = json.loads(BUILT[video.FILES['captions']])
FFMPEG = shutil.which('ffmpeg') and shutil.which('ffprobe')


def _probe(duration, streams=('video',)):
    return {'format': {'duration': str(duration)}, 'streams': [{'codec_type': s} for s in streams]}


def test_the_committed_project_equals_a_fresh_build_and_keeps_every_rule():
    for rel, text in BUILT.items():
        with open(os.path.join(REPO, rel), encoding='utf-8') as f:
            assert f.read() == text, f'{rel} differs from a fresh build (run {video.GENERATOR})'
    assert video.problems(REPO) == [], video.problems(REPO)


def test_film_duration_range_59_9_fails_60_and_90_pass_90_1_fails():
    def bad(d):
        return video.probe_problems('demo.mp4', _probe(d), 1000, 'film')
    assert bad(59.9) and bad(90.1)
    assert bad(60) == [] and bad(60.0) == [] and bad(90) == []
    assert f'data-duration="{video.FILM_SECONDS}"' in FILM
    assert video.FILM_RANGE[0] <= video.FILM_SECONDS <= video.FILM_RANGE[1]


def test_loop_is_fifteen_seconds_to_one_frame():
    def bad(d):
        return video.probe_problems('loop15.mp4', _probe(d), 1000, 'loop')
    assert bad(15) == [] and bad(15 + 1 / 30) == []
    assert bad(14.9) and bad(16)
    assert f'data-duration="{video.LOOP_SECONDS}"' in LOOP


def test_no_audio_stream_and_no_audio_element():
    assert any('audio stream' in p for p in
               video.probe_problems('demo.mp4', _probe(70, ('video', 'audio')), 1000, 'film'))
    for text in (FILM, LOOP):
        assert '<audio' not in text.lower()
    with tempfile.TemporaryDirectory() as d:
        _copy_inputs(d)
        path = os.path.join(d, video.FILES['film'])
        with open(path, encoding='utf-8') as f:
            planted = f.read().replace('</body>', '<audio id="music" src="assets/music.mp3"></audio></body>')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(planted)
        assert any('audio element' in p for p in video.problems(d))


def test_size_budget_exactly_ten_megabytes_passes_one_byte_more_fails():
    cap = video.FILM_MAX_BYTES
    assert cap == 10 * 1024 * 1024
    assert video.probe_problems('demo.mp4', _probe(70), cap, 'film') == []
    assert any('budget' in p for p in video.probe_problems('demo.mp4', _probe(70), cap + 1, 'film'))


def _clip(d, name, args):
    path = os.path.join(d, name)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', *args, path], check=True)
    return path


def test_ffprobe_reads_a_real_clip_with_audio_and_the_loop_seam_on_real_clips():
    if not FFMPEG:
        print('NOT RUN: ffmpeg/ffprobe absent (renderer on the dev box)')
        return
    with tempfile.TemporaryDirectory() as d:
        noisy = _clip(d, 'noisy.mp4', ['-f', 'lavfi', '-i', 'color=c=0x0b1220:s=320x180:d=1:r=30', '-f', 'lavfi',
                                       '-i', 'anullsrc=r=48000:cl=mono', '-t', '1', '-c:v', 'libx264', '-c:a', 'aac'])
        probe = video.ffprobe(noisy)
        found = video.probe_problems('noisy.mp4', probe, os.path.getsize(noisy), 'film')
        assert any('audio stream' in p for p in found) and any('outside 60–90 s' in p for p in found)
        # a still clip: the first and last frames are equal
        still = _clip(d, 'still.mp4', ['-f', 'lavfi', '-i', 'color=c=0x0b1220:s=320x180:d=1:r=30', '-c:v', 'libx264'])
        assert video.seam(still) <= video.SEAM_TOLERANCE
        # black to white: the seam differs
        ramp = _clip(d, 'ramp.mp4', ['-f', 'lavfi', '-i', 'color=c=black:s=320x180:d=1:r=30', '-vf',
                                     "geq=lum='255*N/29':cb=128:cr=128", '-c:v', 'libx264', '-pix_fmt', 'yuv420p'])
        assert video.seam(ramp) > video.SEAM_TOLERANCE


def test_every_caption_and_line_is_in_its_transcript():
    assert CAPTIONS['film'] and CAPTIONS['loop'] and CAPTIONS['lines']
    assert video.captions_json_problems(REPO, CAPTIONS) == []
    assert video.caption_problems(REPO, video.FILES['film'], FILM) == []
    assert video.caption_problems(REPO, video.FILES['loop'], LOOP) == []
    # a number the transcript does not hold, a line with non-Latin text, and a wrong source all fail
    for planted in ('Saffron Ladder made about 5,000 EUR net in July', 'Umsatz gefallen 東京',
                    "opened MIA's setup page: set the password"):
        bad = dict(CAPTIONS, film=[{'scene': 'x', 'start': 0, 'source': 'REC-1', 'text': planted}])
        assert video.captions_json_problems(REPO, bad), planted
    first = CAPTIONS['film'][0]['text']
    planted = FILM.replace(f'>{first}</p>', '>Release 4.13.0 broke the trial button on Android.</p>', 1)
    assert planted != FILM and video.caption_problems(REPO, video.FILES['film'], planted)


def test_the_build_refuses_a_line_absent_from_its_transcript():
    q = video.Quote(REPO)
    assert q('REC-2', 'Release 4.12.0 broke the trial button on Android.')['source'] == 'REC-2'
    try:
        q('REC-2', 'Release 4.12.0 broke the trial button on iOS.')
    except SystemExit as e:
        assert 'not in' in str(e)
    else:
        raise AssertionError('a line absent from REC-2 was accepted')
    # a cut tool line is the start of the recorded call
    assert video.found_in('sql_query project: "portfolio", sql: "WITH fx AS (SELECT source…',
                          video.corpus(video.transcript(REPO, 'REC-2')))


def test_a_shortened_span_names_its_real_duration():
    spans = CAPTIONS['spans']
    assert {s['scene'] for s in spans} == {'setup', 'question'}
    for s in spans:
        assert s['real_seconds'] == video.real_seconds(video.transcript(REPO, s['source'])) > s['shown_seconds']
        assert f'Real time {s["real_seconds"]} s, shown in {s["shown_seconds"]} s' in FILM
    bad = dict(CAPTIONS, spans=[dict(spans[0], real_seconds=spans[0]['real_seconds'] + 1)])
    assert video.captions_json_problems(REPO, bad)


def test_the_vendor_mark_layer_never_moves():
    assert 'data-marks="' in FILM
    assert video.mark_problems('f', FILM) == []
    # a tween on the layer, on the scene around it, an inline transform and a transition in its class all fail
    planted = FILM.replace('const tl = gsap.timeline({ paused: true });',
                           'const tl = gsap.timeline({ paused: true });\ntl.to("#sources-map",{x:20},1);')
    assert video.mark_problems('f', planted)
    planted = FILM.replace('const tl = gsap.timeline({ paused: true });',
                           'const tl = gsap.timeline({ paused: true });\ntl.fromTo("#sources",{opacity:0},{opacity:1},6);')
    assert video.mark_problems('f', planted)
    planted = FILM.replace('id="sources-map" class="map"', 'id="sources-map" class="map" style="transform:scale(1.2)"')
    assert video.mark_problems('f', planted)
    planted = FILM.replace('.map{position:absolute;', '.map{transition:opacity .3s;position:absolute;')
    assert planted != FILM and video.mark_problems('f', planted)


def test_the_mark_flag_reaches_the_composition():
    flag = json.load(open(os.path.join(REPO, video.FLAG), encoding='utf-8'))['mode']
    assert f'data-marks-mode="{flag}"' in FILM and f'data-marks="{flag}"' in FILM
    with tempfile.TemporaryDirectory() as d:
        _copy_inputs(d)
        with open(os.path.join(d, video.FLAG), 'w', encoding='utf-8') as f:
            json.dump({'mode': 'text' if flag == 'logos' else 'logos'}, f)
        assert any('differs from a fresh build' in p for p in video.problems(d))


def test_type_sizes_and_client_named_as_text():
    assert video.type_problems('f', FILM, video.FILM_H) == []
    assert video.type_problems('l', LOOP, video.LOOP_H) == []
    assert video.type_problems('f', FILM.replace('font-size:26px', 'font-size:20px'), video.FILM_H)
    client = video.transcript(REPO, 'REC-2')['client']
    assert f'<b>{client}</b>' in FILM
    assert '<img' not in LOOP  # the loop draws no vendor interface or mark


def test_loop_frame_zero_is_the_complete_finding():
    # every line and the caption are on screen before any tween: the first tween of each is a fade out
    import re
    script = LOOP.split('const tl = gsap.timeline({ paused: true });')[1]
    first = {}
    for m in re.finditer(r'tl\.fromTo\("#([\w-]+)",\{opacity:(\d)', script):
        first.setdefault(m.group(1), m.group(2))
    assert first and all(v == '1' for v in first.values()), first
    assert 'immediateRender:false' in script


def test_the_loop_caption_says_revenue_leaves_out_events_without_a_rate():
    """P25.19: the loop shows Google Play revenue from REC-1's query, which leaves out events without an ECB
    rate; its caption carries the answer's own sentence on that, at rest on frame 0 and back before the seam."""
    import re
    limit = "Events in currencies the ECB doesn't publish are left out."
    texts = [c['text'] for c in CAPTIONS['loop']]
    assert limit in texts, texts
    assert all(c['source'] == 'REC-1' for c in CAPTIONS['loop'])
    cap = re.search(r'<div id="loop-c" class="clip"[^>]*data-caption="REC-1"><p id="([\w-]+)" class="cap">(.*?)</p>',
                    LOOP, re.S)
    assert cap and f'>{video.esc(limit)}</span>' in cap.group(2), 'the limit is not in the loop caption block'
    script = LOOP.split('const tl = gsap.timeline({ paused: true });')[1]
    tweens = re.findall(rf'tl\.fromTo\("#{cap.group(1)}",\{{opacity:(\d)', script)
    assert tweens == ['1', '0'], tweens  # on screen at frame 0, out, and back again before the seam
    assert video.caption_problems(REPO, video.FILES['loop'], LOOP) == []
    planted = LOOP.replace(video.esc(limit), 'Events without a rate are counted at par.', 1)
    assert planted != LOOP and video.caption_problems(REPO, video.FILES['loop'], planted)


def test_the_renders_keep_their_rules():
    have = [k for k in ('film', 'loop') if os.path.isfile(os.path.join(REPO, video.RENDERS[k]))]
    if not have:
        print('NOT RUN: renderer on the dev box (no render in docs/assets/video/build/)')
        return
    assert video.render_problems(REPO) == [], video.render_problems(REPO)
    probe = video.ffprobe(os.path.join(REPO, video.RENDERS['film']))
    assert video.FILM_RANGE[0] <= float(probe['format']['duration']) <= video.FILM_RANGE[1]


def _copy_inputs(d):
    for rel in list(video.FILES.values()) + [video.FLAG, video.NAMEPLATE, video.SOURCES_FIGURE,
                                             *video.STILLS.values()]:
        os.makedirs(os.path.join(d, os.path.dirname(rel)), exist_ok=True)
        shutil.copyfile(os.path.join(REPO, rel), os.path.join(d, rel))


if __name__ == '__main__':
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
                print(f'PASS {name}')
            except Exception as e:  # noqa: BLE001
                fails += 1
                print(f'FAIL {name}: {type(e).__name__}: {e}')
    sys.exit(1 if fails else 0)
