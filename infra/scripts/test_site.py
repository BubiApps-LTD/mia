#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P12.05: the getmia.download site in site/ follows docs/product/launch.md.

Landing: the eight blocks in order (hero with one sentence, the self-hosted/open source/MCP badges and the
install command; problem; how it works; talk to your agent; sources; security; three-step install; GitHub
star). Docs: a page for every documentation item, the generated pages (data dictionary, MCP tool reference,
source guides, client snippets) marked generated. Privacy: no analytics or third-party script anywhere in the
site sources (the counter is M-02, never product telemetry, U-05), Astro's build telemetry off. Build: exact
dependency pins, pnpm pinned, the link validator on, install.sh copied from deploy/ and site:check wired into
the gate. dist_problems() is the post-build check site_check.py runs.
P25.08: the landing shows the README hero and the 15 s loop from site/public/media/, byte-equal copies of the
manifest's files (site_pages.py); no external <iframe>, video or poster URL; site/public/llms.txt and the
comparison page are fresh generations from the docs. P25.15: the caption over the loop names the loop's own
question and never calls it the recording's question when the two ask about different demo apps.
Run: python3 this file"""
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
DOCS = 'site/src/content/docs'
sys.path.insert(0, HERE)

import media  # noqa: E402
import site_check  # noqa: E402
import site_pages  # noqa: E402

LANDING_BLOCKS = ['## The problem', '## How it works', '## Talk to your agent', '## Sources', '## Security',
                  '## Install in three steps']
DOC_PAGES = {
    'Installation (Docker, VPS, macOS, Windows)': ['install/index.md', 'install/vps.md', 'install/macos.md',
                                                   'install/windows.md'],
    'Remote access (Caddy, Cloudflare Tunnel, Tailscale)': ['remote-access.md'],
    'Credential guide for each source': ['sources/index.md'],
    'Connecting agents': ['connect-agents.md'],
    'Data dictionary': ['reference/data-dictionary/index.md'],
    'MCP tool reference': ['reference/mcp-tools.md'],
    'Write actions and guardrails': ['writes.md'],
    'Backup and upgrade': ['backup-upgrade.md'],
    'Connector development': ['connector-development.md'],
    'FAQ': ['faq.md'],
}
GENERATED = ['connect-agents.md', 'reference/mcp-tools.md', 'reference/data-dictionary/index.md',
             'sources/index.md']
TRACKERS = re.compile(r'plausible|googletagmanager|google-analytics|gtag\(|cloudflareinsights|beacon\.min\.js|'
                      r'umami|posthog|segment\.com|hotjar|mixpanel', re.I)


def read(rel):
    p = os.path.join(REPO, rel)
    assert os.path.isfile(p), f'{rel} is missing'
    return open(p, encoding='utf-8').read()


def site_files():
    out = []
    for base, dirs, files in os.walk(os.path.join(REPO, 'site')):
        dirs[:] = [d for d in dirs if d not in ('node_modules', 'dist', '.astro')]
        out += [os.path.relpath(os.path.join(base, f), REPO) for f in files]
    return out


def test_landing_has_the_launch_blocks_in_order():
    text = read(f'{DOCS}/index.mdx')
    front = text.split('---')[1]
    assert 'template: splash' in front
    assert re.search(r'^  tagline: .+', front, flags=re.M), 'hero sentence missing'
    for badge in ('self-hosted', 'open source', 'MCP'):
        assert f'<Badge text="{badge}' in text, f'badge {badge} missing'
    # until the first release publishes an image, the hero shows the README's build path; install.sh pulls an image
    build = 'docker build -t mia:local .'
    assert build in text.split('## The problem')[0] and build in read('README.md'), 'install command missing from the hero'
    positions = [text.find(h) for h in LANDING_BLOCKS]
    assert -1 not in positions, f'missing blocks: {[h for h, p in zip(LANDING_BLOCKS, positions) if p < 0]}'
    assert positions == sorted(positions), 'landing blocks out of order'
    assert 'https://github.com/BubiApps-LTD/mia' in text.split('## Install in three steps')[1], 'no GitHub star link'
    assert text.count('github.com/BubiApps-LTD/mia') >= 2, 'the hero needs the GitHub star action too'
    steps = text.split('## Install in three steps')[1]
    assert len(re.findall(r'^\d\. \*\*', steps, flags=re.M)) == 3, 'install must be three steps'
    assert 'MIA **does not compute metrics**' in text


def test_every_documentation_item_has_a_page():
    for item, pages in DOC_PAGES.items():
        for page in pages:
            text = read(f'{DOCS}/{page}')
            assert re.match(r'---\ntitle: .+', text), f'{page} ({item}) has no title'
    remote = read(f'{DOCS}/remote-access.md')
    for path in ('## Caddy', '## Cloudflare Tunnel', '## Tailscale'):
        assert path in remote, f'remote access lacks {path}'
    assert '## Why doesn\'t MIA compute metrics?' in read(f'{DOCS}/faq.md')


def test_generated_pages_are_marked_and_cover_their_sources():
    for page in GENERATED:
        assert 'Generated by `mia dev site-reference`' in read(f'{DOCS}/{page}'), f'{page} is not marked generated'
    connectors = sorted(d for d in os.listdir(os.path.join(REPO, 'backend/mia/connectors'))
                        if os.path.isfile(os.path.join(REPO, 'backend/mia/connectors', d, 'connector.yaml')))
    for c in connectors:
        assert os.path.isfile(os.path.join(REPO, DOCS, 'sources', c.replace('_', '-') + '.md')), f'no guide for {c}'
    layers = sorted(d for d in os.listdir(os.path.join(REPO, 'warehouse/catalog'))
                    if os.path.isdir(os.path.join(REPO, 'warehouse/catalog', d)))
    for layer in layers:
        text = read(f'{DOCS}/reference/data-dictionary/{layer}.md')
        for f in os.listdir(os.path.join(REPO, 'warehouse/catalog', layer)):
            if f.startswith('_'):
                continue  # raw/_columns: the column glossary (P14.19), not a table
            assert f'## {layer}.{f.rsplit(".", 1)[0]}' in text, f'{layer}/{f} missing from the data dictionary'


def test_no_analytics_or_third_party_script():
    for rel in site_files():
        if rel.endswith(('.lock', 'pnpm-lock.yaml', '.mp4', '.png')):
            continue  # lockfiles and the binary media copies (site_pages.copy_problems compares those)
        text = read(rel)
        # the comparison page and llms.txt name PostHog as an alternative product (from docs/alternatives.md);
        # a script tag there is still refused below and by dist_problems() after the build
        if rel not in (site_pages.COMPARE, site_pages.LLMS):
            assert not TRACKERS.search(text), f'{rel}: analytics or tracker reference'
        assert not re.search(r'<script[^>]+src=["\']https?:', text), f'{rel}: third-party script'
    config = read('site/astro.config.mjs')
    assert 'head:' not in config, 'no extra head tags (scripts, trackers) in the Starlight config'
    scripts = json.loads(read('site/package.json'))['scripts']
    for name in ('dev', 'build', 'preview'):
        assert scripts[name].startswith('ASTRO_TELEMETRY_DISABLED=1 '), f'astro {name} must run with telemetry off'


def test_build_setup():
    pkg = json.loads(read('site/package.json'))
    assert pkg['packageManager'].startswith('pnpm@'), 'pnpm not pinned'
    assert pkg['license'] == 'AGPL-3.0-only'
    for name, version in pkg['dependencies'].items():
        assert re.fullmatch(r'\d+\.\d+\.\d+', version), f'{name} must be pinned exactly, got {version}'
    assert {'astro', '@astrojs/starlight', 'starlight-links-validator'} <= set(pkg['dependencies'])
    assert os.path.isfile(os.path.join(REPO, 'site/pnpm-lock.yaml')), 'pnpm-lock.yaml is not committed'
    config = read('site/astro.config.mjs')
    assert 'site: "https://getmia.download"' in config
    assert 'starlightLinksValidator()' in config, 'internal links are not validated at build time'
    assert '../deploy/install.sh' in config, 'install.sh must come from deploy/, not a copy'
    ignore = read('site/.gitignore').split()
    assert {'node_modules/', 'dist/', '.astro/'} <= set(ignore)
    gate = read('infra/scripts/gate')
    assert re.search(r'^  site:check\)', gate, flags=re.M), 'site:check is not a gate command'
    verify = read('infra/scripts/verify.sh')
    assert 'site:check' in verify.split('\n  batch)\n')[0], 'verify:task does not run site:check'
    assert 'site:check' in verify.split('\n  batch)\n')[1], 'verify:batch does not run site:check'


def test_dist_check_catches_drift():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, 'faq'))
        open(os.path.join(d, 'index.html'), 'w').write(
            '<html><script src="https://plausible.io/js/script.js"></script></html>')
        open(os.path.join(d, 'install.sh'), 'w').write('#!/bin/sh\necho old\n')
        problems = '\n'.join(site_check.dist_problems(d))
        assert 'third-party' in problems, problems
        assert 'install.sh' in problems, problems
        assert 'connect-agents' in problems, problems  # a required page that was not built


def _tmp():
    return tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))


DEMO_APPS = ('Mossy Riddle', 'Cedar Ritual', 'Saffron Ladder')


def _apps(text):
    return {a for a in DEMO_APPS if a in text}


def test_loop_caption_names_the_question_the_loop_asks():
    """P25.15: the caption over the 15 s loop names the loop's own question; it calls it "the same question"
    as the session recording above only when both figures ask about the same demo app."""
    landing = read(f'{DOCS}/index.mdx')
    session = re.search(r'<figure class="session">.*?alt="([^"]+)"', landing, flags=re.S)
    loop = re.search(r'\n\n([^\n]+)\n\n<figure class="mia-loop">.*?aria-label="([^"]+)"', landing, flags=re.S)
    assert session and loop, 'the landing needs the session figure and the captioned loop figure'
    caption, loop_label = loop.group(1), loop.group(2)
    session_apps, loop_apps = _apps(session.group(1)), _apps(loop_label)
    assert loop_apps, f'the loop label names no demo app: {loop_label}'
    assert loop_apps <= _apps(caption), f'the caption {caption!r} does not name the loop app {sorted(loop_apps)}'
    if 'same question' in caption.lower():
        assert session_apps == loop_apps, (
            f'the caption {caption!r} says "same question", but the recording asks about {sorted(session_apps)} '
            f'and the loop about {sorted(loop_apps)}')


def test_landing_media_are_byte_equal_copies_of_the_readme_assets():
    copies = site_pages.site_copies(REPO)
    hero = [c for c, src in copies.items() if src.startswith('docs/assets/readme/hero-')]
    assert len(hero) == 8, f'the landing needs the eight hero files, found {sorted(hero)}'
    assert 'site/public/media/loop15.mp4' in copies and 'site/public/media/loop15-poster.png' in copies
    assert site_pages.copy_problems(REPO) == [], site_pages.copy_problems(REPO)
    landing = read(f'{DOCS}/index.mdx')
    for copy in copies:
        assert copy.startswith('site/public/media/'), copy
        assert copy[len('site/public'):] in landing, f'the landing does not use {copy}'
    with _tmp() as d:
        for copy, src in copies.items():
            for rel in (copy, src):
                os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            with open(os.path.join(REPO, src if os.path.isfile(os.path.join(REPO, src)) else copy), 'rb') as f:
                data = f.read()
            open(os.path.join(d, src), 'wb').write(data)
            open(os.path.join(d, copy), 'wb').write(data)
        os.makedirs(os.path.join(d, 'docs/assets'), exist_ok=True)
        shutil.copy(os.path.join(REPO, media.MANIFEST), os.path.join(d, media.MANIFEST))
        assert site_pages.copy_problems(d) == [], site_pages.copy_problems(d)
        # one byte off in a hero copy fails
        rel = 'site/public/media/hero-dark.svg'
        with open(os.path.join(d, rel), 'ab') as f:
            f.write(b' ')
        problems = '\n'.join(site_pages.copy_problems(d))
        assert rel in problems and 'not byte-equal' in problems, problems
        # a missing copy fails
        os.remove(os.path.join(d, rel))
        assert rel in '\n'.join(site_pages.copy_problems(d))
        # a git-ignored render that is not built here (CI) is not compared, the committed copy stays
        os.remove(os.path.join(d, copies['site/public/media/loop15.mp4']))
        assert not any('loop15.mp4' in p for p in site_pages.copy_problems(d))
        # a site file under media/ that no manifest entry names fails (an untracked visual)
        open(os.path.join(d, 'site/public/media/extra.png'), 'wb').write(b'x')
        assert 'extra.png' in '\n'.join(site_pages.copy_problems(d))


def test_site_media_budget():
    assert site_pages.SITE_MEDIA_BYTES == 3 * 1024 * 1024
    total = sum(os.path.getsize(os.path.join(REPO, c)) for c in site_pages.site_copies(REPO))
    assert total <= site_pages.SITE_MEDIA_BYTES, total


def test_external_iframe_video_or_poster_fails():
    for tag in ('<iframe src="https://www.youtube.com/embed/x"></iframe>',
                '<video src="https://cdn.example.com/loop.mp4" muted></video>',
                '<video src="/media/loop15.mp4" poster="//cdn.example.com/p.png" muted></video>',
                '<video muted><source src="https://cdn.example.com/loop.webm"></video>',
                '<embed src="https://cdn.example.com/x.swf">'):
        with _tmp() as d:
            open(os.path.join(d, 'index.html'), 'w').write(f'<html>{tag}</html>')
            problems = '\n'.join(site_check.dist_problems(d))
            assert 'third-party' in problems, (tag, problems)
    with _tmp() as d:
        open(os.path.join(d, 'index.html'), 'w').write(
            '<html><video src="/media/loop15.mp4" poster="/media/loop15-poster.png" muted></video></html>')
        assert not any('third-party' in p for p in site_check.dist_problems(d))


def test_landing_video_rules_in_media_check():
    entries, _ = media.load(REPO)
    by_file = media.files_by_path(entries)
    alt = next(a['alt'] for a in entries if a['id'] == 'video-loop')
    ok = ('<video class="mia-loop" src="/media/loop15.mp4" poster="/media/loop15-poster.png" autoplay muted loop '
          f'playsinline aria-label="{alt}"></video>')
    cases = {
        ok: None,
        ok.replace('/media/loop15.mp4', 'https://cdn.example.com/loop15.mp4'): 'external',
        ok.replace(' muted', ''): 'muted',
        ok.replace(' poster="/media/loop15-poster.png"', ''): 'poster',
        ok.replace('/media/loop15.mp4', '/media/other.mp4'): 'not in',
        '<iframe src="https://www.youtube.com/embed/x"></iframe>': 'iframe',
    }
    for markup, needle in cases.items():
        with _tmp() as d:
            os.makedirs(os.path.join(d, os.path.dirname(media.LANDING)))
            open(os.path.join(d, media.LANDING), 'w').write(markup + '\n')
            problems = '\n'.join(media._markup(d, by_file, set()))
            if needle is None:
                assert problems == '', problems
            else:
                assert needle in problems, (needle, problems)
    # the README keeps its rule: a <video> tag never autoplays there
    with _tmp() as d:
        open(os.path.join(d, media.README), 'w').write(ok + '\n')
        assert '<video>' in '\n'.join(media._markup(d, by_file, set()))


def test_llms_txt_equals_a_fresh_generation():
    expected = site_pages.expected(REPO)
    text = read(site_pages.LLMS)
    assert text == expected[site_pages.LLMS], 'site/public/llms.txt is stale (python3 infra/scripts/site_pages.py)'
    lines = text.splitlines()
    assert lines[0] == '# MIA (Mobile Intelligence Agent)'
    assert lines[2].startswith('> ') and 'does not compute metrics' in text
    for h in ('## Start', '## Sources', '## MCP reference', '## Trust', '## Compare', '## Optional'):
        assert h in lines, f'llms.txt lacks {h}'
    assert 'Not to be confused with other projects named MIA' in text
    # every source guide is listed with its verification, read from the generated source pages
    guides = sorted(f[:-3] for f in os.listdir(os.path.join(REPO, DOCS, 'sources'))
                    if f.endswith('.md') and f != 'index.md')
    for g in guides:
        assert f'(https://getmia.download/sources/{g}/)' in text, f'llms.txt lacks the {g} guide'
    assert re.search(r'\[App Store Connect\]\(https://getmia\.download/sources/app-store-connect/\): .*real account', text)
    assert re.search(r'\[AdMob\]\(https://getmia\.download/sources/admob/\): .*documentation', text)
    for link in re.findall(r'\]\((https://getmia\.download/[^)]*)\)', text):
        page = link[len('https://getmia.download/'):].strip('/')
        assert (os.path.isfile(os.path.join(REPO, DOCS, page + '.md')) or
                os.path.isfile(os.path.join(REPO, DOCS, page, 'index.md')) or
                os.path.isfile(os.path.join(REPO, DOCS, page + '.mdx')) or page == ''), f'llms.txt links {link}'
    # a drifted page title shows up as a stale llms.txt
    with _tmp() as d:
        shutil.copytree(os.path.join(REPO, DOCS), os.path.join(d, DOCS))
        shutil.copy(os.path.join(REPO, 'docs/alternatives.md'), d)
        os.makedirs(os.path.join(d, 'docs'), exist_ok=True)
        shutil.move(os.path.join(d, 'alternatives.md'), os.path.join(d, 'docs/alternatives.md'))
        os.makedirs(os.path.join(d, 'site/public'))
        shutil.copy(os.path.join(REPO, site_pages.LLMS), os.path.join(d, site_pages.LLMS))
        assert site_pages.generated_problems(d) == [], site_pages.generated_problems(d)
        p = os.path.join(d, DOCS, 'writes.md')
        text = open(p).read()
        open(p, 'w').write(text.replace('title: ', 'title: Changed ', 1))
        assert any("llms.txt" in x for x in site_pages.generated_problems(d))


def test_comparison_page_is_generated_from_alternatives():
    expected = site_pages.expected(REPO)
    text = read(site_pages.COMPARE)
    assert text == expected[site_pages.COMPARE], 'compare.md is stale (python3 infra/scripts/site_pages.py)'
    assert 'Generated by `infra/scripts/site_pages.py` from `docs/alternatives.md`' in text
    source = read('docs/alternatives.md')
    assert '## Comparison' in text and source.split('## Comparison')[1].split('\n## ')[0].count('|') == \
        text.split('## Comparison')[1].split('\n## ')[0].count('|'), 'the comparison table changed on the way'
    # links that leave the docs tree go to the repository, never to a missing site page
    for link in re.findall(r'\]\(([^)]+)\)', text):
        assert link.startswith(('https://', '/')), f'compare.md keeps a relative link {link}'
    assert 'compare' in read('site/astro.config.mjs'), 'the comparison page is not in the sidebar'
    assert 'compare/index.html' in site_check.REQUIRED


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
