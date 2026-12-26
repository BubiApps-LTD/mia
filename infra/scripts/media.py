#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The media manifest and its gate `media:check` (P25.01, ADR-0061; rules: the media plan, section 7.3).

docs/assets/media.json lists every README and site landing asset:
  {"format": "mia-media-manifest", "version": 1, "assets": [entry, ...]}
An entry holds `id`; `files` ({variant: path}; a `static-<v>` variant is the reduced-motion still of `<v>`,
derived by static_of); `generator` (the command that writes the files, or null for a hand-made asset);
`transcript` (optional: the recording its text comes from); `inputs` ({path or glob: "sha256:<hex>"});
`demo_hash` and `truths_version` (null for an asset that shows no demo data); `claims` (strings that must
appear verbatim in the transcript or an input, and in every file of the asset); `budget_bytes` (per file);
`min_font_px` ({"desktop": px, "phone": px}: smallest font-size x display width / viewBox width); `alt`; and
optionally `display_px` ({"desktop": 838, "phone": 324} by default), `kind` ("screenshot": an input drift
is a warning unless --strict, so a CSS fix does not wait for a capture run; K2 runs --strict; a screenshot has no
re-render check, its capture spec asserts the state; "video": a HyperFrames project from video.py, P25.07, whose
renders are git-ignored and named under `renders`), `fold` (true: the asset loads on the README's first screen)
and `readme` (true: a README asset, counted in the README total before the README references it; P25.04), and
`site` ({site/public/media/ copy: file of this entry or of its renders}: the landing's byte-equal copies, P25.08;
site:check compares the bytes, site_pages.py writes them; the landing names a copy and it counts as its file).

The check fails on: an image the README or the landing references that is not in the manifest, or a manifest
file that is missing (coverage); a generated file that differs from a fresh render; an input, the demo
(backend/mia/demo/**) or the truths version that changed since the asset was built (the message names the
rebuild command); a claim missing from its source or its asset; a file over its byte budget, an SVG without a
viewBox or below its minimum type size, a PNG whose header cannot be read; an SVG that is not self-contained
(script, foreignObject, image, @import, @font-face, url(), an event handler or a non-internal href) or not
well-formed XML; an animated SVG without a reduced-motion block or a static sibling; README markup where one of
the 8 environments (phone/desktop x dark/light x reduced motion or not) does not get its own variant from the first
matching <source> (only max-width: 600px, prefers-reduced-motion: reduce and prefers-color-scheme: dark may be
tested), a recording shown as a still without a 'Watch the session' link to its animated file (P25.34), alt text
not equal to the manifest, or with a <video> or an external image host (the landing may hold a <video> of a site copy: muted,
with a site-copy poster and the entry's alt as its aria-label; never an <iframe>, P25.08); an MCP token, a home-directory path or a project that
is not a demo project; a name on the forbidden-name list or a banned brand word in visible text
(forbidden_names.py, P23.04); a transcript tool that is not in the MCP tool reference; the first README screen
(the `fold` assets, the largest file an environment selects for each) over FOLD_BYTES
or every README asset together (referenced by the README or marked `readme`) over README_BYTES (P25.04).

Usage: media.py [--check] [--strict]      the gate (default)
       media.py --rebuild ID              run ID's generator, write its static siblings, refresh its hashes
                                          (an asset with a transcript takes its demo hash and truths version
                                          from the transcript's `demo` header: only a new recording refreshes them)
Exit: 0 clean · 1 problem
"""
import argparse
import glob
import hashlib
import html
import json
import os
import re
import shlex
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import forbidden_names  # noqa: E402

MANIFEST = 'docs/assets/media.json'
README = 'README.md'
LANDING = 'site/src/content/docs/index.mdx'
SITE_PUBLIC = 'site/public'
TOOL_REFERENCE = 'site/src/content/docs/reference/mcp-tools.md'
DEMO = 'backend/mia/demo'
TRUTHS = 'backend/mia/demo/truths.py'
IDENTITY = 'backend/mia/demo/identity.py'
REQUIRED = ('id', 'files', 'generator', 'inputs', 'demo_hash', 'truths_version', 'claims', 'budget_bytes',
            'min_font_px', 'alt')
DISPLAY = {'desktop': 838, 'phone': 324}
FOLD_BYTES = 400 * 1024              # the README's first screen: the hero and what loads above the fold
README_BYTES = 2560 * 1024           # every README medium together (2.5 MB)
TOKEN = re.compile(r'mia_[A-Za-z0-9_-]{20,}')
HOME = re.compile(r'(?:/home/|/Users/|[A-Za-z]:\\\\?Users\\\\?)[A-Za-z0-9._-]+')
PORTFOLIO = 'portfolio'  # MIA's all-projects view (an all-projects token), not a project
PROJECT_ID = re.compile(r'\bprj-[a-z0-9][a-z0-9-]*')
# url(#id) points inside the file (a vendor file's own gradient or clip path, nested as delivered, P25.03)
NOT_SELF_CONTAINED = re.compile(r'<script|<foreignObject|<image\b|@import|@font-face|url\((?!\s*["\']?#)|'
                                r'\son\w+\s*=|href\s*=\s*["\'](?!#)', re.I)
REDUCED = re.compile(r'@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)\s*\{')
FONT = re.compile(r'font(?:-size)?\s*[:=]\s*["\']?\s*(?:[a-z-]+\s+)*?(\d+(?:\.\d+)?)px', re.I)
FONT_ATTR = re.compile(r'font-size\s*=\s*"(\d+(?:\.\d+)?)(?:px)?"')
TEXT = re.compile(r'<(text|tspan|title|desc)\b[^>]*>(.*?)</\1>', re.S)


def rebuild_command(asset_id):
    return f'python3 infra/scripts/media.py --rebuild {asset_id}'


def sha256_bytes(data):
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def input_hash(root, pattern):
    """The hash of one input: a file's bytes, or for a glob each matched path and its bytes in path order."""
    if any(c in pattern for c in '*?['):
        h = hashlib.sha256()
        for p in sorted(glob.glob(os.path.join(root, pattern), recursive=True)):
            if os.path.isfile(p):
                h.update(os.path.relpath(p, root).encode() + b'\0')
                with open(p, 'rb') as f:
                    h.update(f.read() + b'\0')
        return 'sha256:' + h.hexdigest()
    path = os.path.join(root, pattern)
    if not os.path.isfile(path):
        return None
    with open(path, 'rb') as f:
        return sha256_bytes(f.read())


def _demo_root(root, rel):
    """The demo, truths and identity sources of `root`, else of this repository (a test root has none)."""
    return root if os.path.exists(os.path.join(root, rel)) else REPO


def demo_hash(root=REPO):
    """sha256 over backend/mia/demo/** (paths and bytes, caches left out)."""
    base = _demo_root(root, DEMO)
    h = hashlib.sha256()
    top = os.path.join(base, DEMO)
    for dirpath, dirs, files in os.walk(top):
        dirs[:] = sorted(d for d in dirs if d != '__pycache__')
        for name in sorted(files):
            if name.endswith('.pyc'):
                continue
            p = os.path.join(dirpath, name)
            h.update(os.path.relpath(p, base).encode() + b'\0')
            with open(p, 'rb') as f:
                h.update(f.read() + b'\0')
    return 'sha256:' + h.hexdigest()


def truths_version(root=REPO):
    with open(os.path.join(_demo_root(root, TRUTHS), TRUTHS), encoding='utf-8') as f:
        m = re.search(r'^VERSION\s*=\s*(\d+)', f.read(), re.M)
    return int(m.group(1)) if m else None


def recorded_demo(root, entry):
    """(demo hash, truths version) the entry's transcript was recorded on (its `demo` header, written by
    record_sessions.py), else None: a transcript without one, or an entry without a transcript."""
    rel = entry.get('transcript')
    path = os.path.join(root, rel) if rel else None
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding='utf-8') as f:
            demo = json.load(f).get('demo')
    except (ValueError, AttributeError):
        return None
    if not isinstance(demo, dict) or not demo.get('hash'):
        return None
    return demo['hash'], demo.get('truths_version')


def demo_projects(root=REPO):
    """(project ids, display names) of the fixed demo projects (backend/mia/demo/identity.py `_PROJECTS`)."""
    with open(os.path.join(_demo_root(root, IDENTITY), IDENTITY), encoding='utf-8') as f:
        rows = re.findall(r'^\s*\("([a-z0-9-]+)", "([^"]+)", "[a-z0-9_]+", "[A-Z]{3}", "[^"]+"\),', f.read(), re.M)
    return {f'prj-{slug}' for slug, _ in rows}, {name for _, name in rows}


def static_of(svg):
    """The reduced-motion still of an animated SVG: its prefers-reduced-motion block applied unconditionally."""
    m = REDUCED.search(svg)
    if not m:
        return svg
    depth, i = 1, m.end()
    while i < len(svg) and depth:
        depth += {'{': 1, '}': -1}.get(svg[i], 0)
        i += 1
    return svg[:m.start()] + svg[m.end():i - 1] + svg[i:]


def visible_text(svg):
    """The text a viewer can see or a screen reader reads: text, tspan, title and desc contents."""
    return [html.unescape(re.sub(r'<[^>]+>', '', m.group(2))) for m in TEXT.finditer(svg)]


def _norm(text):
    return ' '.join(text.split())


def load(root):
    """(entries, problems) of the manifest; a JSON error names the entry it sits in."""
    path = os.path.join(root, MANIFEST)
    if not os.path.isfile(path):
        return [], [f'{MANIFEST}: missing']
    with open(path, encoding='utf-8') as f:
        text = f.read()
    try:
        data = json.loads(text)
    except ValueError as e:
        pos = getattr(e, 'pos', 0) or 0
        ids = re.findall(r'"id"\s*:\s*"([^"]*)"', text[:pos])
        where = f'entry "{ids[-1]}"' if ids else 'before the first entry'
        return [], [f'{MANIFEST}: not valid JSON in {where} ({e})']
    if not isinstance(data, dict) or data.get('format') != 'mia-media-manifest' or \
            not isinstance(data.get('assets'), list):
        return [], [f'{MANIFEST}: not a mia-media-manifest with an "assets" list']
    found, entries, seen = [], [], set()
    for n, a in enumerate(data['assets']):
        aid = a.get('id') if isinstance(a, dict) else None
        label = f'entry "{aid}"' if aid else f'entry {n + 1}'
        if not isinstance(a, dict):
            found.append(f'{MANIFEST}: {label} is not an object')
            continue
        missing = [k for k in REQUIRED if k not in a]
        if missing:
            found.append(f'{MANIFEST}: {label} misses {", ".join(missing)}')
            continue
        if aid in seen:
            found.append(f'{MANIFEST}: {label} is listed twice')
        seen.add(aid)
        if not isinstance(a['alt'], str) or not a['alt'].strip():
            found.append(f'{MANIFEST}: {label} has an empty alt text')
        if not isinstance(a['files'], dict) or not a['files']:
            found.append(f'{MANIFEST}: {label} lists no files')
            continue
        if not isinstance(a['budget_bytes'], int) or a['budget_bytes'] <= 0:
            found.append(f'{MANIFEST}: {label} needs a positive integer budget_bytes')
            continue
        entries.append(a)
    return entries, found


def _renderers(root, entry):
    """{path: expected text} for an entry's generated files, or None when its generator has no re-render."""
    gen = entry['generator']
    if gen is None:
        return {}
    words = shlex.split(gen)
    script = next((w for w in words if w.endswith('.py')), '')
    if script.endswith('session_recording.py'):
        import session_recording
        name = words[words.index('--name') + 1] if '--name' in words else session_recording.DEFAULT_NAME
        return session_recording.expected(root, name)
    if script.endswith('readme_hero.py'):
        import readme_hero
        return readme_hero.expected(root)
    if script.endswith('readme_figures.py'):
        import readme_figures
        name = words[words.index('--name') + 1] if '--name' in words else None
        return readme_figures.expected(root, name)
    if script.endswith('video.py'):
        import video
        return {rel: text for rel, text in video.expected(root).items() if rel in entry['files'].values()}
    if entry.get('kind') == 'screenshot':
        return {}  # a browser capture: its spec asserts the state; the input hashes say when it is stale
    if script.endswith('brand_build.py'):
        import brand_build
        built = brand_build.build(*brand_build.load(root if os.path.isdir(os.path.join(root, brand_build.BRAND))
                                                    else REPO))
        return {rel: built[os.path.basename(rel)] for rel in entry['files'].values()
                if rel.startswith(brand_build.BRAND + '/') and os.path.basename(rel) in built}
    return None


def _svg_size(svg):
    m = re.search(r'<svg\b[^>]*\bviewBox\s*=\s*"([^"]+)"', svg)
    if not m:
        return None
    parts = m.group(1).replace(',', ' ').split()
    return float(parts[2]) if len(parts) == 4 else None


def _min_font(svg):
    sizes = [float(v) for v in FONT.findall(svg)] + [float(v) for v in FONT_ATTR.findall(svg)]
    return min(sizes) if sizes else None


def _png_size(data):
    if data[:8] != b'\x89PNG\r\n\x1a\n' or data[12:16] != b'IHDR':
        return None
    return struct.unpack('>II', data[16:24])


def _forbidden(root, rel, text):
    """forbidden_names.py on visible text: the hashed name list and the brand vocabulary."""
    lst = os.path.join(root, forbidden_names.LIST)
    entries = forbidden_names.load(lst if os.path.isfile(lst) else os.path.join(HERE, os.path.basename(
        forbidden_names.LIST)))
    out = [f'{rel}: visible text holds forbidden-name list entry {e} (ADR-0057)'
           for _, e in forbidden_names._scan_text(text, entries, {k for k, _ in entries})]
    for rx in (forbidden_names.COSPLAY_RE, forbidden_names.HYPE_RE):
        out += [f'{rel}: visible text holds the banned brand word "{w.group()}" (docs/product/brand.md, Voice)'
                for w in rx.finditer(text)]
    return out


def _hygiene(rel, text, ids, names):
    out = []
    if TOKEN.search(text):
        out.append(f'{rel}: contains an MCP token')
    if HOME.search(text):
        out.append(f'{rel}: contains a home path')
    # an ID cut to the window ("prj-cedar-ritua…") is the start of a demo ID, not another project
    found_ids = {m.group() for m in PROJECT_ID.finditer(text) if text[m.end():m.end() + 1] != '…'}
    for pid in sorted(found_ids - ids):
        out.append(f'{rel}: names {pid}, not a demo project')
    known = ids | names | {PORTFOLIO}
    for m in re.finditer(r'\b(?:project: |project_resolve \(text: )"([^"\n<…]*)(…?)', text):
        value, cut = m.group(1), m.group(2)
        if cut and any(k.startswith(value) for k in known):
            continue  # a tool line cut to the window: the start of a known name
        if value not in known:
            out.append(f'{rel}: names the project "{value}", not a demo project')
    return out


def _images(text):
    """[(src, alt, picture sources {media: srcset})] of a README or landing: <picture>, <img> and ![alt](src)."""
    out = []
    pictures = list(re.finditer(r'<picture\b.*?</picture>', text, re.S | re.I))
    for p in pictures:
        sources = {html.unescape(m.group(1)).strip(): m.group(2) for m in re.finditer(
            r'<source\b[^>]*\bmedia="([^"]*)"[^>]*\bsrcset="([^"]*)"', p.group(), re.I)}
        for img in re.finditer(r'<img\b[^>]*>', p.group(), re.I):
            out.append(_img(img.group(), sources))
    rest = text
    for p in reversed(pictures):
        rest = rest[:p.start()] + rest[p.end():]
    out += [_img(m.group(), None) for m in re.finditer(r'<img\b[^>]*>', rest, re.I)]
    out += [(m.group(2), m.group(1), None) for m in re.finditer(r'!\[([^\]]*)\]\(([^)\s]+)\)', rest)]
    return out


def _img(tag, sources):
    src = re.search(r'\bsrc="([^"]*)"', tag)
    alt = re.search(r'\balt="([^"]*)"', tag)
    return (src.group(1) if src else '', html.unescape(alt.group(1)) if alt else None, sources)


def _resolve(doc, src):
    if doc == LANDING and src.startswith('/'):
        return SITE_PUBLIC + src
    return os.path.normpath(os.path.join(os.path.dirname(doc), src)).lstrip('./') if not src.startswith('/') \
        else src.lstrip('/')


def files_by_path(entries):
    """{path: (entry, variant)} of every manifest file and every site copy (a copy counts as its file, P25.08)."""
    by_file = {}
    for a in entries:
        for variant, rel in a['files'].items():
            by_file[rel] = (a, variant)
        variants = {rel: v for v, rel in a['files'].items()}
        renders = {rel: k for k, rel in (a.get('renders') or {}).items() if isinstance(rel, str)}
        for copy, src in (a.get('site') or {}).items():
            by_file[copy] = (a, variants.get(src) or renders.get(src) or src)
    return by_file


def _attr(tag, name):
    m = re.search(rf'\b{name}="([^"]*)"', tag, re.I)
    return html.unescape(m.group(1)) if m else None


def _landing_video(doc, text, by_file):
    """P25.08 (media plan A13): the landing's <video> plays a site copy, muted, with a site-copy poster; no
    external source and no <iframe> (U-05: no third-party load)."""
    found = [f'{doc}: has an <iframe> (no third-party embed; use a self-hosted <video>)'
             for _ in re.finditer(r'<iframe\b', text, re.I)]
    for m in re.finditer(r'<video\b[^>]*>(.*?)</video>', text, re.I | re.S):
        tag = m.group(0)[:m.group(0).index('>') + 1]
        srcs = [s for s in [_attr(tag, 'src')] if s] + re.findall(r'<source\b[^>]*\bsrc="([^"]*)"', m.group(1), re.I)
        if not srcs:
            found.append(f'{doc}: a <video> without a source')
        entry = None
        for src in srcs:
            if re.match(r'(?:[a-z]+:)?//', src, re.I):
                found.append(f'{doc}: video from an external host: {src}')
                continue
            hit = by_file.get(_resolve(doc, src))
            if not hit:
                found.append(f'{doc}: video {_resolve(doc, src)} is not in {MANIFEST} (a `site` copy)')
            else:
                entry = hit[0]
        if not re.search(r'\bmuted\b', tag, re.I):
            found.append(f'{doc}: a <video> must be muted')
        poster = _attr(tag, 'poster')
        if not poster:
            found.append(f'{doc}: a <video> needs a poster (the reduced-motion still)')
        elif re.match(r'(?:[a-z]+:)?//', poster, re.I):
            found.append(f'{doc}: video poster from an external host: {poster}')
        elif not by_file.get(_resolve(doc, poster)):
            found.append(f'{doc}: video poster {_resolve(doc, poster)} is not in {MANIFEST} (a `site` copy)')
        if entry is not None and _attr(tag, 'aria-label') != entry['alt']:
            found.append(f'{doc}: the aria-label of the video differs from the manifest entry "{entry["id"]}"')
    return found


FEATURES = {'max-width': '600px', 'prefers-reduced-motion': 'reduce', 'prefers-color-scheme': 'dark'}
"""The only media features a README <source> may test (P25.34): a phone, reduced motion, a dark theme."""
ENVIRONMENTS = tuple((phone, dark, reduce) for phone in (True, False) for dark in (True, False)
                     for reduce in (True, False))
"""(phone, dark, reduce): the 8 environments a README picture is checked in."""
WATCH = re.compile(r'\[Watch the session\]\(([^)\s]+)\)')


def env_name(env):
    phone, dark, reduce = env
    return (f'{"phone" if phone else "desktop"}, {"dark" if dark else "light"}, '
            f'{"prefers-reduced-motion: reduce" if reduce else "motion allowed"}')


def media_features(query):
    """The features of a <source media> query of `(feature: value)` terms joined by ` and `; ValueError names
    the first term that is not an allowed feature."""
    out = []
    for term in query.split(' and '):
        m = re.fullmatch(r'\(\s*([a-z-]+)\s*:\s*([^()]*?)\s*\)', term.strip())
        if not m or FEATURES.get(m.group(1)) != m.group(2):
            raise ValueError(term.strip())
        out.append(m.group(1))
    return out


def _matches(query, env):
    phone, dark, reduce = env
    have = {'max-width': phone, 'prefers-color-scheme': dark, 'prefers-reduced-motion': reduce}
    return all(have[f] for f in media_features(query))


def _readme_pictures(text):
    """[(img src, [(media, srcset)] in order, the text after the picture)] of every image of a README."""
    out, spans = [], []
    for p in re.finditer(r'<picture\b.*?</picture>', text, re.S | re.I):
        sources = [(html.unescape(m.group(1)).strip(), m.group(2)) for m in re.finditer(
            r'<source\b[^>]*\bmedia="([^"]*)"[^>]*\bsrcset="([^"]*)"', p.group(), re.I)]
        for img in re.finditer(r'<img\b[^>]*>', p.group(), re.I):
            out.append((_img(img.group(), None)[0], sources, text[p.end():]))
        spans.append(p.span())
    rest = text
    for a, b in reversed(spans):
        rest = rest[:a] + rest[b:]
    out += [(_img(m.group(), None)[0], [], '') for m in re.finditer(r'<img\b[^>]*>', rest, re.I)]
    out += [(m.group(2), [], '') for m in re.finditer(r'!\[[^\]]*\]\(([^)\s]+)\)', rest)]
    return out


def expected_variant(entry, env, shown, moving=False):
    """The variant of `entry` that environment `env` must get, when the README <img> shows variant `shown`:
    `phone-` on a phone when the entry has phone files, the theme when it has both, and `static-` when the
    environment reduces motion or the <img> is the entry's still (`moving`: the <img> file is animated, so a
    reduced-motion reader needs a still even when the entry lists none)."""
    phone, dark, reduce = env
    names = set(entry['files'])
    base = shown[len('static-'):] if shown.startswith('static-') else shown
    base = base[len('phone-'):] if base.startswith('phone-') else base
    themed = any(v.endswith('dark') for v in names) and any(v.endswith('light') for v in names)
    theme = ('dark' if dark else 'light') if themed else base
    on_phone = phone and any('phone-' in v for v in names)
    still = (reduce or shown.startswith('static-')) and (moving or any(v.startswith('static-') for v in names))
    return ('static-' if still else '') + ('phone-' if on_phone else '') + theme


def _pictures(doc, text, by_file):
    """[(entry, shown variant, {env: picked path}, after, problems)] of the README images in the manifest."""
    out = []
    for src, sources, after in _readme_pictures(text):
        if re.match(r'(?:https?:)?//', src) or _resolve(doc, src) not in by_file:
            continue  # the coverage check reports it
        entry, shown = by_file[_resolve(doc, src)]
        bad = []
        for query, _ in sources:
            try:
                media_features(query)
            except ValueError as e:
                bad.append(f'{doc}: unknown media feature {e} in a <source> of "{entry["id"]}" (allowed: '
                           + ', '.join(f'({k}: {v})' for k, v in FEATURES.items()) + ')')
        picks = {}
        if not bad:
            for env in ENVIRONMENTS:
                hit = next((s for q, s in sources if _matches(q, env)), src)
                picks[env] = _resolve(doc, hit)
        out.append((entry, shown, picks, after, bad))
    return out


def selections(doc, text, by_file):
    """{entry id: {env: the file the browser picks}} of the README pictures."""
    return {entry['id']: picks for entry, _, picks, _, bad in _pictures(doc, text, by_file) if not bad}


def environment_problems(doc, text, by_file, animated=frozenset()):
    """P25.34 (media-plan rule 14): in each environment the README picture gives the entry's own variant, and
    a recording shown as a still is followed by a 'Watch the session' link to its animated light file."""
    found = []
    for entry, shown, picks, after, bad in _pictures(doc, text, by_file):
        found += bad
        files = entry['files']
        for env, picked in picks.items():
            want = expected_variant(entry, env, shown, files.get(shown) in animated)
            if want not in files:
                found.append(f'{doc}: "{entry["id"]}" in {env_name(env)}: the browser picks {picked}, and the '
                             f'entry has no {want} variant')
            elif picked != files[want]:
                found.append(f'{doc}: "{entry["id"]}" in {env_name(env)}: the browser picks {picked}, not '
                             f'{files[want]} (a <source> for it must come before the ones that also match)')
        moving = shown[len('static-'):] if shown.startswith('static-') else None
        if moving and moving in files:
            animated = files.get('light') if 'light' in files else files[moving]
            para = re.split(r'\n\s*\n', after.lstrip(), maxsplit=1)[0] if after else ''
            link = WATCH.search(para)
            if not link or _resolve(doc, link.group(1)) != animated:
                found.append(f'{doc}: "{entry["id"]}" is shown as a still; its <picture> must be followed by a '
                             f'[Watch the session]({_rel_to(doc, animated)}) link to its animated file')
    return found


def _markup(root, by_file, animated):
    found = []
    for doc in (README, LANDING):
        path = os.path.join(root, doc)
        if not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as f:
            text = f.read()
        if doc == LANDING:
            found += _landing_video(doc, text, by_file)
        elif re.search(r'<video\b', text, re.I):
            found.append(f'{doc}: has a <video> tag (video never autoplays; link the release asset)')
        if doc == README:
            found += environment_problems(doc, text, by_file, animated)
        for src, alt, sources in _images(text):
            if re.match(r'(?:https?:)?//', src):
                found.append(f'{doc}: image from an external host: {src}')
                continue
            rel = _resolve(doc, src)
            hit = by_file.get(rel)
            if not hit:
                found.append(f'{doc}: image {rel} is not in {MANIFEST}')
                continue
            entry, variant = hit
            if alt != entry['alt']:
                found.append(f'{doc}: the alt text of {rel} differs from the manifest entry "{entry["id"]}"')
    return found


def _rel_to(doc, rel):
    return rel if os.path.dirname(doc) == '' else os.path.relpath(rel, os.path.dirname(doc))


def problems(root=REPO, strict=False):
    """(errors, warnings) of the manifest and every asset it lists."""
    entries, found = load(root)
    warnings = []
    ids, names = demo_projects(root)
    tool_ref = os.path.join(root, TOOL_REFERENCE)
    tools = None
    if os.path.isfile(tool_ref):
        with open(tool_ref, encoding='utf-8') as f:
            tools = set(re.findall(r'^## (\w+)$', f.read(), re.M))
    by_file, animated = files_by_path(entries), set()
    current_demo, current_truths = None, None
    for a in entries:
        aid, files = a['id'], a['files']
        rebuild = rebuild_command(aid)
        # input, demo and truths drift
        drift = []
        for pattern, want in sorted(a['inputs'].items()):
            have = input_hash(root, pattern)
            if have is None:
                drift.append(f'{MANIFEST}: "{aid}" input {pattern} is missing')
            elif have != want:
                drift.append(f'{MANIFEST}: "{aid}" is stale: input {pattern} changed since it was built '
                             f'(run {rebuild})')
        recorded = recorded_demo(root, a)
        if recorded and (a['demo_hash'], a['truths_version']) != recorded:
            drift.append(f'{MANIFEST}: "{aid}" demo hash and truths version are not the demo its transcript was '
                         f'recorded on ({a["transcript"]}: {recorded[0]}, truths {recorded[1]}; run {rebuild})')
        if a['demo_hash'] is not None:
            current_demo = current_demo or demo_hash(root)
            if a['demo_hash'] != current_demo:
                drift.append(f'{MANIFEST}: "{aid}" is stale: the demo (backend/mia/demo/**) changed since it was '
                             f'recorded (re-record it, then run {rebuild})')
        if a['truths_version'] is not None:
            current_truths = current_truths or truths_version(root)
            if a['truths_version'] != current_truths:
                drift.append(f'{MANIFEST}: "{aid}" is stale: truths version {a["truths_version"]} is now '
                             f'{current_truths} (re-record it, then run {rebuild})')
        if a.get('kind') == 'screenshot' and not strict:
            warnings += drift
        else:
            found += drift
        # the files
        texts = {}
        for variant, rel in files.items():
            path = os.path.join(root, rel)
            if not os.path.isfile(path):
                found.append(f'{MANIFEST}: "{aid}" file {rel} is missing')
                continue
            with open(path, 'rb') as f:
                data = f.read()
            if len(data) > a['budget_bytes']:
                found.append(f'{rel}: {len(data)} bytes, over the {a["budget_bytes"]} byte budget of "{aid}"')
            if rel.endswith('.png'):
                if _png_size(data) is None:
                    found.append(f'{rel}: not a readable PNG')
                continue
            if not rel.endswith('.svg'):
                continue
            svg = data.decode('utf-8', 'replace')
            texts[variant] = svg
            try:
                ET.fromstring(data)
            except ET.ParseError as e:
                found.append(f'{rel}: not well-formed XML ({e}); browsers show an error page instead')
            if NOT_SELF_CONTAINED.search(svg):
                found.append(f'{rel}: not self-contained (script, embed, web font, url() or external href)')
            width = _svg_size(svg)
            if width is None:
                found.append(f'{rel}: no viewBox')
            size = _min_font(svg)
            if width and size:
                kind = 'phone' if variant.startswith('phone') or variant.startswith('static-phone') else 'desktop'
                shown = min(a.get('display_px', DISPLAY).get(kind, DISPLAY[kind]), width)
                rendered = size * shown / width
                need = a['min_font_px'].get(kind, 0)
                if rendered + 1e-9 < need:
                    found.append(f'{rel}: smallest text renders at {rendered:.1f} px at {shown:.0f} px wide, '
                                 f'under the {need} px minimum of "{aid}"')
            if not variant.startswith('static-') and '@keyframes' in svg:
                animated.add(rel)
                if not REDUCED.search(svg):
                    found.append(f'{rel}: animated without a prefers-reduced-motion block')
                if f'static-{variant}' not in files:
                    found.append(f'{MANIFEST}: animated "{aid}" {variant} has no static sibling (static-{variant})')
            visible = '\n'.join(visible_text(svg))
            found += _hygiene(rel, svg, ids, names)
            found += _forbidden(root, rel, visible)
        found += _forbidden(root, f'{MANIFEST} "{aid}" alt', a['alt'])
        # re-render equality
        expected = None
        try:
            expected = _renderers(root, a)
        except (OSError, KeyError, ValueError) as e:
            found.append(f'{MANIFEST}: "{aid}" cannot be re-rendered ({e})')
        if expected is None and a['generator'] is not None:
            found.append(f'{MANIFEST}: "{aid}" generator {a["generator"]!r} has no re-render check in media.py')
        expected = dict(expected or {})
        for variant, rel in files.items():
            if variant.startswith('static-') and rel not in expected and variant[len('static-'):] in texts:
                expected[rel] = static_of(texts[variant[len('static-'):]])
        for rel, text in expected.items():
            path = os.path.join(root, rel)
            if os.path.isfile(path):
                with open(path, encoding='utf-8') as f:
                    if f.read() != text:
                        found.append(f'{rel}: differs from a fresh render (run {rebuild})')
        # the README hero's own rules: frame 0, motion, labels, wording, vendor files and the ADR-0057 flag
        if 'readme_hero.py' in (a['generator'] or ''):
            import readme_hero
            try:
                found += readme_hero.problems(root)
            except (OSError, KeyError, ValueError, SystemExit) as e:
                found.append(f'{MANIFEST}: "{aid}" cannot be checked ({e})')
        # the section figures' own rules: the 324 px column, recorded numbers only, the source map (P25.04)
        if 'readme_figures.py' in (a['generator'] or ''):
            import readme_figures
            words = shlex.split(a['generator'])
            figures = (words[words.index('--name') + 1],) if '--name' in words else readme_figures.NAMES
            try:
                found += readme_figures.problems(root, figures)
            except (OSError, KeyError, ValueError, SystemExit) as e:
                found.append(f'{MANIFEST}: "{aid}" cannot be checked ({e})')
        # the video's own rules: quoted captions, still vendor marks, no audio, and the renders that exist (P25.07)
        if 'video.py' in (a['generator'] or '') and 'captions' in a['files']:
            import video
            try:
                found += video.problems(root)
            except (OSError, KeyError, ValueError, SystemExit) as e:
                found.append(f'{MANIFEST}: "{aid}" cannot be checked ({e})')
        # claims, transcript tools and hygiene
        sources = []
        if a.get('transcript'):
            tpath = os.path.join(root, a['transcript'])
            if not os.path.isfile(tpath):
                found.append(f'{MANIFEST}: "{aid}" transcript {a["transcript"]} is missing')
            else:
                with open(tpath, encoding='utf-8') as f:
                    raw = f.read()
                try:
                    transcript = json.loads(raw)
                except ValueError as e:
                    found.append(f'{a["transcript"]}: not valid JSON ({e})')
                    transcript = {}
                steps = transcript.get('steps', []) if isinstance(transcript, dict) else []
                calls = '\n'.join(f'{s.get("name")} ({s.get("args", "")})' for s in steps if s.get('kind') == 'tool')
                found += _hygiene(a['transcript'], raw + '\n' + calls, ids, names)
                sources.append(' '.join(str(v) for s in steps for v in s.values() if isinstance(v, str)))
                # a recorder step's lines (a shell command's output, the approval card, P25.02)
                sources.append(' '.join(x for s in steps for v in s.values() if isinstance(v, list)
                                        for x in v if isinstance(x, str)))
                if tools is not None:
                    for s in steps:
                        if s.get('kind') == 'tool' and s.get('name') not in tools:
                            found.append(f'{a["transcript"]}: {s.get("name")} is not a MIA tool')
        for pattern in a['inputs']:
            path = os.path.join(root, pattern)
            if os.path.isfile(path) and pattern != a.get('transcript'):
                with open(path, encoding='utf-8', errors='replace') as f:
                    sources.append(f.read())
        source = _norm(' '.join(sources))
        for claim in a['claims']:
            if _norm(claim) not in source:
                where = a.get('transcript') or 'its inputs'
                found.append(f'{MANIFEST}: "{aid}" claim "{claim}" is not in its transcript or truths ({where})')
            for variant, svg in texts.items():
                if _norm(claim) not in _norm(' '.join(visible_text(svg))):
                    found.append(f'{files[variant]}: claim "{claim}" of "{aid}" is not in the asset')
    found += _markup(root, by_file, animated)
    found += budget_problems(root, entries)
    return found, warnings


def _largest(root, entry):
    sizes = [os.path.getsize(os.path.join(root, rel)) for rel in entry['files'].values()
             if os.path.isfile(os.path.join(root, rel))]
    return max(sizes) if sizes else 0


def _shown(root, entry, picks):
    """The bytes a README reader loads for `entry`: the largest file an environment selects (P25.34), or the
    largest variant when no README picture shows it."""
    files = set((picks.get(entry['id']) or {}).values())
    sizes = [os.path.getsize(os.path.join(root, rel)) for rel in files if os.path.isfile(os.path.join(root, rel))]
    return max(sizes) if sizes else _largest(root, entry)


def budget_problems(root, entries):
    """P25.04: the first README screen and all README media within their budgets. A <picture> loads one of its
    sources, so an asset counts with the largest file an environment selects (P25.34)."""
    found, picks, referenced = [], {}, set()
    path = os.path.join(root, README)
    if os.path.isfile(path):
        with open(path, encoding='utf-8') as f:
            text = f.read()
        refs = {_resolve(README, src) for src, _, _ in _images(text)}
        refs |= {_resolve(README, s) for s in re.findall(r'\bsrcset="([^"]*)"', text)}
        referenced = {a['id'] for a in entries if refs & set(a['files'].values())}
        picks = selections(README, text, files_by_path(entries))
    fold = sum(_shown(root, a, picks) for a in entries if a.get('fold'))
    if fold > FOLD_BYTES:
        names = ', '.join(a['id'] for a in entries if a.get('fold'))
        found.append(f'{MANIFEST}: the README first screen ({names}) is {fold} bytes, over {FOLD_BYTES}')
    total = sum(_shown(root, a, picks) for a in entries
                if a.get('readme') or a.get('fold') or a['id'] in referenced)
    if total > README_BYTES:
        found.append(f'{MANIFEST}: the README media are {total} bytes together, over {README_BYTES}')
    return found


def rebuild(root, asset_id):
    path = os.path.join(root, MANIFEST)
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    entry = next((a for a in data['assets'] if a.get('id') == asset_id), None)
    if entry is None:
        raise SystemExit(f'media.py: no entry "{asset_id}" in {MANIFEST}')
    if entry['generator']:
        r = subprocess.run(shlex.split(entry['generator']), cwd=root)
        if r.returncode:
            raise SystemExit(f'media.py: {entry["generator"]!r} exited {r.returncode}')
    for variant, rel in entry['files'].items():
        base = entry['files'].get(variant[len('static-'):]) if variant.startswith('static-') else None
        if base and base.endswith('.svg'):
            with open(os.path.join(root, base), encoding='utf-8') as f:
                still = static_of(f.read())
            with open(os.path.join(root, rel), 'w', encoding='utf-8') as f:
                f.write(still)
    entry['inputs'] = {p: input_hash(root, p) for p in entry['inputs']}
    # the demo an asset shows is the demo its transcript was recorded on, never the demo of today: a re-render
    # of an old recording stays stale until the session is recorded again (record_sessions.py)
    recorded = recorded_demo(root, entry)
    if recorded:
        if entry['demo_hash'] is not None:
            entry['demo_hash'] = recorded[0]
        if entry['truths_version'] is not None:
            entry['truths_version'] = recorded[1]
    elif entry.get('transcript'):
        if entry['demo_hash'] is not None or entry['truths_version'] is not None:
            print(f'media.py: {entry["transcript"]} names no demo it was recorded on; "{asset_id}" keeps its '
                  'demo hash and truths version (re-record it to refresh them)')
    else:
        if entry['demo_hash'] is not None:
            entry['demo_hash'] = demo_hash(root)
        if entry['truths_version'] is not None:
            entry['truths_version'] = truths_version(root)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.write('\n')
    print(f'rebuilt "{asset_id}": {", ".join(entry["files"].values())}')


def main(argv=None):
    ap = argparse.ArgumentParser(description='ADR-0061: the media manifest and its gate')
    ap.add_argument('--check', action='store_true', help='the gate (default)')
    ap.add_argument('--strict', action='store_true', help='screenshot input drift is an error (K2, release)')
    ap.add_argument('--rebuild', metavar='ID')
    ap.add_argument('--root', default=REPO, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    if a.rebuild:
        rebuild(root, a.rebuild)
    found, warnings = problems(root, a.strict)
    for w in warnings:
        print(f'WARN {w}')
    for p in found:
        print(f'FAIL {p}')
    if not found:
        print(f'media:check PASS ({len(load(root)[0])} assets)')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
