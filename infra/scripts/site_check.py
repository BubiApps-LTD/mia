#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""site:check (P12.05): the getmia.download site builds and its generated pages match the code.

1. `mia dev site-reference --check` (backend): the data dictionary, MCP tool reference, source guides and
   client snippets under site/src/content/docs equal what the catalog, the tool schemas and connector.yaml
   give today, and the MCP tool reference lists every tool of the live registry (P16.24).
2. `pnpm build` in site/ (installs from the lockfile first when node_modules is missing). The build fails on
   a broken internal link or anchor (starlight-links-validator).
3. The brand assets (P12.06, P13.03): the site's and the panel's logo, favicon and token copies equal
   docs/assets/brand/.
4. The generated pages and media copies (P25.08, site_pages.py): the comparison page and llms.txt equal a fresh
   generation, site/public/media/ holds byte-equal copies of the manifest's hero, loop and poster files.
5. The session recording (P12.13): the landing's SVG equals a render of its committed transcript, is small and
   self-contained (session_recording.py).
6. The built site: every required page exists (dist/llms.txt included), the landing's source grid follows the
   source-marks flag (P23.03), no script, stylesheet, frame, video or poster is loaded from another host (no
   analytics, U-05; the site counter is M-02) and dist/install.sh equals deploy/install.sh.

Usage: site_check.py [--no-build]   Exit: 0 clean · 1 problem
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
SITE = os.path.join(REPO, 'site')
sys.path.insert(0, HERE)

import session_recording  # noqa: E402
import site_pages  # noqa: E402

REQUIRED = ['index.html', 'install/index.html', 'install/vps/index.html', 'install/macos/index.html',
            'install/windows/index.html', 'remote-access/index.html', 'connect-agents/index.html',
            'sources/index.html', 'reference/data-dictionary/index.html', 'reference/mcp-tools/index.html',
            'writes/index.html', 'backup-upgrade/index.html', 'connector-development/index.html',
            'faq/index.html', 'compare/index.html']
# Site and panel copy -> canonical brand asset (docs/product/launch.md, Brand). Edit the canonical file, then copy.
BRAND_COPIES = {
    'site/src/assets/mia-logo.svg': 'docs/assets/brand/mia-logo.svg',
    'site/src/assets/mia-logo-dark.svg': 'docs/assets/brand/mia-logo-dark.svg',
    'site/public/favicon.svg': 'docs/assets/brand/mia-favicon.svg',
    'site/src/styles/brand.css': 'docs/assets/brand/brand.css',
    'panel/public/favicon.svg': 'docs/assets/brand/mia-favicon.svg',
    'panel/public/brand/mia-mark.svg': 'docs/assets/brand/mia-mark.svg',
    'panel/public/brand/mia-logo.svg': 'docs/assets/brand/mia-logo.svg',
    'panel/public/brand/mia-logo-dark.svg': 'docs/assets/brand/mia-logo-dark.svg',
    # P25.36: the transparent paper plate for the panel's dark grounds, the raster favicon and the touch icon
    'panel/public/brand/mia-logo-paper.svg': 'docs/assets/brand/mia-logo-paper.svg',
    'panel/public/favicon.ico': 'docs/assets/brand/mia-favicon.ico',
    'panel/public/apple-touch-icon.png': 'docs/assets/brand/apple-touch-icon.png',
    # P23.03: the one source-marks flag (logos | text), read by the panel and site builds
    'panel/src/sources/source-marks.json': 'docs/assets/brand/source-marks.json',
    'site/src/data/source-marks.json': 'docs/assets/brand/source-marks.json',
}
# P25.08: video, its sources and poster, embeds and frames are self-hosted too (no YouTube embed, media plan A13)
EXTERNAL = re.compile(r'<(?:script|link|iframe|img|video|audio|source|track|embed|object)\b[^>]*'
                      r'\b(?:src|href|poster|data)=["\'](?:https?:)?//', re.I)


def brand_problems(root):
    problems = []
    for copy, source in BRAND_COPIES.items():
        a, b = os.path.join(root, copy), os.path.join(root, source)
        if not os.path.isfile(a) or not os.path.isfile(b):
            problems.append(f'{copy}: missing (or its source {source})')
        elif open(a, 'rb').read() != open(b, 'rb').read():
            problems.append(f'{copy}: differs from {source} (copy the canonical brand asset)')
    return problems


def dist_problems(dist):
    problems = [f'{page}: not built' for page in REQUIRED if not os.path.isfile(os.path.join(dist, page))]
    for base, _, files in os.walk(dist):
        for f in files:
            if not f.endswith('.html'):
                continue
            path = os.path.join(base, f)
            for tag in EXTERNAL.findall(open(path, encoding='utf-8').read()):
                if 'rel="sitemap"' in tag or 'rel="canonical"' in tag or 'rel="alternate"' in tag:
                    continue
                problems.append(f'{os.path.relpath(path, dist)}: loads a third-party resource ({tag[:60]})')
    llms = os.path.join(dist, 'llms.txt')
    source = os.path.join(REPO, site_pages.LLMS)
    if not os.path.isfile(llms) or not os.path.isfile(source) or open(llms, 'rb').read() != open(source, 'rb').read():
        problems.append('llms.txt: missing or different from site/public/llms.txt')
    script = os.path.join(dist, 'install.sh')
    expected = open(os.path.join(REPO, 'deploy/install.sh'), 'rb').read()
    if not os.path.isfile(script) or open(script, 'rb').read() != expected:
        problems.append('install.sh: missing or different from deploy/install.sh')
    return problems


SOURCE_TILE = re.compile(r'<li\b[^>]*\bdata-source="(\w+)"[^>]*\bdata-tile="(logo|text)"')
SOON_TILE = re.compile(r'<li\b[^>]*\bdata-source="(\w+)"[^>]*\bdata-soon="true"[^>]*>(.*?)</li>', re.S)


def source_grid_problems(html, mode, grid):
    """P23.03 (ADR-0057): the landing's source grid follows the source-marks flag. One tile per source of
    src/data/source-grid.json; in text mode every tile is a text tile; in logos mode a source with a vendor
    file shows it and a source without one (always App Store Connect and Apple Ads) is a text tile. A `soon`
    source (it cannot be connected in this version, P25.23) carries data-soon and a visible "soon" tag."""
    files = {e['id']: e.get('file') for c in grid['categories'] for e in c['sources']}
    tiles = SOURCE_TILE.findall(html)
    if not tiles:
        return ['index.html: no source grid tile (site/src/components/SourceGrid.astro)']
    problems = []
    seen = [pid for pid, _ in tiles]
    if sorted(seen) != sorted(files):
        problems.append(f'index.html: source tiles {sorted(seen)} differ from the grid {sorted(files)}')
    for pid, tile in tiles:
        want = 'logo' if mode == 'logos' and files.get(pid) else 'text'
        if tile != want:
            problems.append(f'index.html: {pid} is a {tile} tile, the flag ({mode}) asks for a {want} tile')
    soon = sorted(e['id'] for c in grid['categories'] for e in c['sources'] if e.get('soon'))
    tagged = sorted(pid for pid, body in SOON_TILE.findall(html) if re.search(r'>\s*soon\s*<', body))
    if tagged != soon:
        problems.append(f'index.html: tiles tagged soon {tagged}, the grid\'s soon sources (not connectable in this '
                        f'version, P25.23) {soon}')
    return problems


def run(cmd, cwd, env=None):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-4000:], r.stderr[-4000:], sep='\n', file=sys.stderr)
    return r.returncode == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--no-build', action='store_true', help='only the generated-pages check')
    args = ap.parse_args()
    if not run(['uv', 'run', 'mia', 'dev', 'site-reference', '--check'], os.path.join(REPO, 'backend')):
        print('FAIL site reference pages out of date (run `uv run mia dev site-reference` in backend/)')
        return 1
    brand = brand_problems(REPO)
    for p in brand:
        print(f'FAIL {p}')
    if brand:
        return 1
    pages = site_pages.problems(REPO)
    for p in pages:
        print(f'FAIL {p}')
    if pages:
        return 1
    recording = session_recording.problems(REPO)
    for p in recording:
        print(f'FAIL {p}')
    if recording:
        return 1
    if args.no_build:
        print('OK site reference pages (build skipped)')
        return 0
    pnpm = ['pnpm'] if shutil.which('pnpm') else ['corepack', 'pnpm']
    env = dict(os.environ, COREPACK_ENABLE_DOWNLOAD_PROMPT='0', ASTRO_TELEMETRY_DISABLED='1')
    if not os.path.isdir(os.path.join(SITE, 'node_modules')) and not run(
            pnpm + ['install', '--frozen-lockfile'], SITE, env):
        print('FAIL site install')
        return 1
    if not run(pnpm + ['-s', 'build'], SITE, env):
        print('FAIL site build')
        return 1
    problems = dist_problems(os.path.join(SITE, 'dist'))
    with open(os.path.join(SITE, 'src/data/source-marks.json'), encoding='utf-8') as f:
        mode = json.load(f)['mode']
    with open(os.path.join(SITE, 'src/data/source-grid.json'), encoding='utf-8') as f:
        grid = json.load(f)
    index = os.path.join(SITE, 'dist', 'index.html')
    if os.path.isfile(index):
        with open(index, encoding='utf-8') as f:
            problems += source_grid_problems(f.read(), mode, grid)
    for p in problems:
        print(f'FAIL {p}')
    if not problems:
        print(f'OK site: reference pages current, brand assets shared, build clean, {len(REQUIRED)} required pages, '
              'no third-party load')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
