#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The site's generated files and media copies (P25.08; media plan, A13; discoverability research, section 7).

1. site/src/content/docs/compare.md: docs/alternatives.md as a site page; a link that leaves the docs tree
   (research, the approval engine, memory, the FAQ of the repository) points to the file on GitHub.
2. site/public/llms.txt (served as https://getmia.download/llms.txt): the llmstxt.org index, from the front matter of
   the site pages it lists and the category and verification line of every generated source guide (and, P25.23,
   "not connectable yet" for a guide that carries the not-syncing note: no scheduled sync in this version).
3. site/public/media/: byte-equal copies of manifest files (the README hero, the 15 s loop and its poster),
   named by the `site` map ({copy: canonical file}) of their docs/assets/media.json entry. A canonical file that
   is a git-ignored render (the entry's `renders`) and is not built here is not compared; every other copy must
   equal its file, every file under media/ must be a named copy, and all of them together stay within
   SITE_MEDIA_BYTES.
site:check runs problems(); this script with no argument writes 1 and 2 and refreshes the copies of 3.

Usage: site_pages.py [--check]   Exit: 0 clean · 1 stale or different
"""
import argparse
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))

DOCS = 'site/src/content/docs'
ALTERNATIVES = 'docs/alternatives.md'
COMPARE = f'{DOCS}/compare.md'
LLMS = 'site/public/llms.txt'
MEDIA_DIR = 'site/public/media'
MANIFEST = 'docs/assets/media.json'
SITE = 'https://getmia.download'
REPO_URL = 'https://github.com/BubiApps-LTD/mia'
SITE_MEDIA_BYTES = 3 * 1024 * 1024  # the media plan's site budget (loop, poster and the hero copies)

SUMMARY = ('MIA is a self-hosted, open-source (AGPL-3.0) MCP server for mobile app developers. It pulls ad, '
           'revenue, store, analytics, ad-revenue and attribution data into a versioned DuckDB + Parquet store on '
           "the developer's own server, links each project to its GitHub repositories, keeps a per-project memory "
           'for the agent, and serves it all to any AI agent over one MCP endpoint. MIA does not compute metrics; '
           'the agent does. Ad-account changes need per-action human approval in the panel. No telemetry.')
NOTE = ('Not to be confused with other projects named MIA: here MIA means Mobile Intelligence Agent, a data layer '
        'for mobile apps. MCP endpoint on a default install: http://127.0.0.1:8790/mcp (bearer token).')
# (heading, [(site page, link text) or (None, (link text, url, description))])
SECTIONS = [
    ('Start', [('install/index.md', None), ('connect-agents.md', None), ('remote-access.md', None)]),
    ('Sources', 'sources'),
    ('MCP reference', [('reference/mcp-tools.md', None), ('reference/data-dictionary/index.md', None)]),
    ('Trust', [('writes.md', None),
               (None, ('Security model', f'{REPO_URL}/blob/main/docs/security-model.md',
                       'the trust boundary, where your data goes, no telemetry, secrets never shown again'))]),
    ('Compare', [('compare.md', None)]),
    ('Optional', [('faq.md', None), ('backup-upgrade.md', None), ('connector-development.md', None),
                  (None, ('GitHub', REPO_URL, 'source code, issues and releases'))]),
]
VERIFIED = {'real account': 'checked on a real account',
            'docs-verified': "checked against the vendor's API documentation, not yet on a real account"}


NOT_SYNCING = ':::caution[Not syncing in this version]'  # the note of a guide the panel cannot connect (P25.23)


def _read(root, rel):
    with open(os.path.join(root, rel), encoding='utf-8') as f:
        return f.read()


def front_matter(text):
    m = re.match(r'---\n(.*?)\n---\n', text, re.S)
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        k = re.match(r'(title|description):\s*(.*)$', line)
        if k:
            v = k.group(2).strip()
            out[k.group(1)] = json.loads(v) if v.startswith('"') else v
    return out


def page_url(rel):
    slug = re.sub(r'(?:/?index)?\.mdx?$', '', rel)
    return f'{SITE}/{slug}/' if slug else f'{SITE}/'


def _page_line(root, rel):
    # the comparison page is generated here too: read its front matter from the generation, not the file
    fm = front_matter(compare_md(root) if f'{DOCS}/{rel}' == COMPARE else _read(root, f'{DOCS}/{rel}'))
    desc = fm.get('description', '').rstrip('.')
    return f'- [{fm["title"]}]({page_url(rel)}): {desc[:1].lower() + desc[1:]}'


def _source_lines(root):
    lines = []
    base = os.path.join(root, DOCS, 'sources')
    for f in sorted(os.listdir(base)):
        if not f.endswith('.md') or f == 'index.md':
            continue
        text = _read(root, f'{DOCS}/sources/{f}')
        fm = front_matter(text)
        cat = re.search(r'\*\*Category:\*\* ([^·\n]+?) ·', text)
        ver = re.search(r'\*\*Verified:\*\* ([^·\n]+?)\s*$', text, re.M)
        parts = [cat.group(1).strip() if cat else None, VERIFIED.get(ver.group(1).strip()) if ver else None]
        if NOT_SYNCING in text:
            parts.append('not connectable yet: no scheduled sync in this version')
        lines.append(f'- [{fm["title"]}]({page_url("sources/" + f)}): ' + '; '.join(p for p in parts if p))
    return lines


def llms_txt(root):
    out = ['# MIA (Mobile Intelligence Agent)', '', f'> {SUMMARY}', '', NOTE, '']
    for heading, items in SECTIONS:
        out.append(f'## {heading}')
        if items == 'sources':
            out += _source_lines(root)
        else:
            for rel, link in items:
                if rel:
                    out.append(_page_line(root, rel))
                else:
                    out.append(f'- [{link[0]}]({link[1]}): {link[2]}')
        out.append('')
    return '\n'.join(out)


def _link(target):
    if re.match(r'[a-z]+:|#|/', target):
        return target
    path, _, anchor = target.partition('#')
    url = f'{REPO_URL}/blob/main/' + os.path.normpath(os.path.join('docs', path))
    return url + (f'#{anchor}' if anchor else '')


def compare_md(root):
    text = _read(root, ALTERNATIVES)
    body = text.split('\n', 1)[1]
    body = re.sub(r'\A\s*> Last updated:[^\n]*\n', '', body).lstrip('\n')
    body = re.sub(r'\]\(([^)\s]+)\)', lambda m: f']({_link(m.group(1))})', body)
    head = ('---\n'
            'title: "MIA and its alternatives"\n'
            'description: "How MIA compares with vendor MCP servers, hosted marketing-data and app-data MCPs, '
            'PostHog and building it yourself."\n'
            '---\n\n'
            '<!-- Generated by `infra/scripts/site_pages.py` from `docs/alternatives.md`. Do not edit; edit the '
            'source and run the script again. -->\n\n')
    return head + body


def expected(root=REPO):
    return {COMPARE: compare_md(root), LLMS: llms_txt(root)}


def generated_problems(root=REPO):
    found = []
    for rel, text in expected(root).items():
        path = os.path.join(root, rel)
        if not os.path.isfile(path) or _read(root, rel) != text:
            found.append(f'{rel}: missing or stale (run python3 infra/scripts/site_pages.py)')
    return found


def _entries(root):
    path = os.path.join(root, MANIFEST)
    if not os.path.isfile(path):
        return []
    with open(path, encoding='utf-8') as f:
        return json.load(f).get('assets', [])


def site_copies(root=REPO):
    """{site copy: canonical file} of every manifest entry's `site` map."""
    return {copy: src for a in _entries(root) for copy, src in (a.get('site') or {}).items()}


def _renders(root):
    return {v for a in _entries(root) for v in (a.get('renders') or {}).values() if isinstance(v, str)}


def copy_problems(root=REPO):
    copies, renders = site_copies(root), _renders(root)
    found, total = [], 0
    for copy, src in sorted(copies.items()):
        if not copy.startswith(MEDIA_DIR + '/'):
            found.append(f'{MANIFEST}: site copy {copy} must live in {MEDIA_DIR}/')
        cpath, spath = os.path.join(root, copy), os.path.join(root, src)
        if not os.path.isfile(cpath):
            found.append(f'{copy}: missing (run python3 infra/scripts/site_pages.py)')
            continue
        total += os.path.getsize(cpath)
        if not os.path.isfile(spath):
            if src not in renders:
                found.append(f'{copy}: its source {src} is missing')
            continue  # a git-ignored render that is not built on this machine: the committed copy stays
        with open(cpath, 'rb') as a, open(spath, 'rb') as b:
            if a.read() != b.read():
                found.append(f'{copy}: not byte-equal to {src} (run python3 infra/scripts/site_pages.py)')
    media = os.path.join(root, MEDIA_DIR)
    if os.path.isdir(media):
        for base, _, files in os.walk(media):
            for f in files:
                rel = os.path.relpath(os.path.join(base, f), root)
                if rel not in copies:
                    found.append(f'{rel}: not a site copy named in {MANIFEST} (add it to an entry\'s `site` map)')
    if total > SITE_MEDIA_BYTES:
        found.append(f'{MEDIA_DIR}: {total} bytes, over the site budget of {SITE_MEDIA_BYTES}')
    return found


def problems(root=REPO):
    return generated_problems(root) + copy_problems(root)


def write(root=REPO):
    for rel, text in expected(root).items():
        with open(os.path.join(root, rel), 'w', encoding='utf-8') as f:
            f.write(text)
        print(f'wrote {rel}')
    for copy, src in sorted(site_copies(root).items()):
        if os.path.isfile(os.path.join(root, src)):
            os.makedirs(os.path.dirname(os.path.join(root, copy)), exist_ok=True)
            shutil.copyfile(os.path.join(root, src), os.path.join(root, copy))
            print(f'copied {src} -> {copy}')
        else:
            print(f'kept {copy} ({src} is not built here)')


def main():
    ap = argparse.ArgumentParser(description='P25.08: the comparison page, llms.txt and the site media copies')
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    if not a.check:
        write(REPO)
    found = problems(REPO)
    for p in found:
        print(f'FAIL {p}')
    if not found:
        print('site pages PASS (compare.md, llms.txt and the media copies are current)')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
