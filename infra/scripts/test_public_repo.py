#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P12.01: the public repo files exist and say what docs/product/open-source.md promises.

README: a demo animation, a three-step install whose commands match deploy/compose.yaml and the MCP client
snippet, links that resolve. CONTRIBUTING: the connector guide (contract, fixture recording, contract test,
catalog file) pointing at paths that exist, the CLA and the gates. CODE_OF_CONDUCT, SECURITY (private
vulnerability reporting), issue templates (bug, connector request, docs) as valid issue forms, a PR template
and a Keep a Changelog CHANGELOG. Run: python3 this file"""
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
LINK_RE = re.compile(r'!?\[[^\]]*\]\(([^)\s]+)\)')


def read(rel):
    p = os.path.join(REPO, rel)
    assert os.path.isfile(p), f'{rel} is missing'
    return open(p, encoding='utf-8').read()


def local_links(rel):
    text = re.sub(r'```.*?```', '', read(rel), flags=re.S)
    out = []
    for target in LINK_RE.findall(text):
        if re.match(r'^[a-z][a-z0-9+.-]*:', target) or target.startswith('#'):
            continue
        out.append(target.split('#')[0])
    return out


def assert_links_resolve(rel):
    for target in local_links(rel):
        full = os.path.normpath(os.path.join(REPO, os.path.dirname(rel), target))
        assert os.path.exists(full), f'{rel}: broken link -> {target}'


def test_readme():
    text = read('README.md')
    # a Markdown image, or (P25.01, ADR-0061) the <img> of a <picture> with a reduced-motion source
    m = re.search(r'(?:!\[[^\]]+\]\(|<img src=")((?!docs/assets/brand/)[^)"\s]+\.(?:gif|svg|webp|mp4))[)"]', text)
    assert m, 'README has no demo animation'
    anim = read(m.group(1))
    assert '<animate' in anim or '@keyframes' in anim, f'{m.group(1)} is not animated'
    section = text.split('## Install', 1)
    assert len(section) == 2, 'README has no "## Install" section'
    install = section[1].split('\n## ', 1)[0]
    steps = re.findall(r'^### (\d)\. ', install, flags=re.M)
    assert steps == ['1', '2', '3'], f'install must have exactly three numbered steps, got {steps}'
    compose = yaml.safe_load(read('deploy/compose.yaml'))
    # P21.09: compose keeps the file secret (the README makes the key file by hand); the key volume mia-keys
    # is the one-line `docker run` path, and the README says how to back that key up
    assert compose['services']['mia'].get('secrets') == ['mia_master_key'], 'compose lost the key secret'
    assert compose['secrets']['mia_master_key']['file'] == '${MIA_MASTER_KEY_FILE:-./mia_master_key}'
    assert 'mia-keys:/keys' not in compose['services']['mia']['volumes'], 'compose mounts the key volume'
    assert 'head -c 32 /dev/urandom > mia_master_key' in install, 'install section does not make the key file'
    assert '/keys/mia_master_key' in install and 'mia-keys' in install, 'install section lacks the key backup line'
    # P25.06: the client line holds no token; Claude Code runs the header helper (`claude mcp add-json` with
    # `headersHelper`), which replaced the bearer-token `claude mcp add --transport http` line of the old README
    for needle in ('mia_master_key', 'docker compose up', '127.0.0.1:8790', 'claude mcp add-json mia',
                   'docker exec mia agent-header'):
        assert needle in install, f'install section lacks {needle!r}'
    # P20.03: MIA_PORT moves the host port; its default is the 8790 the README documents
    assert '127.0.0.1:${MIA_PORT:-8790}:8790' in compose['services']['mia']['ports'], \
        'compose port moved; update the README'
    # P25.29: the README says why contributors sign a CLA and links the FAQ answer
    cla = re.search(r'[^.]*\bCLA\b[^\n]*', text)
    assert cla and 'docs/faq.md#why-do-contributors-sign-a-cla' in cla.group(0), 'the CLA line does not say why'
    tokens = read('backend/mia/mcp/tokens.py')
    assert 'claude mcp add-json mia' in tokens and '"headersHelper"' in tokens, \
        'the client snippet changed; update the README'
    for rel in ('CONTRIBUTING.md', 'SECURITY.md', 'CODE_OF_CONDUCT.md', 'CHANGELOG.md', 'LICENSE'):
        assert rel in text, f'README does not link {rel}'
    assert 'does not compute metrics' in text.lower(), 'README lost the core promise'
    assert_links_resolve('README.md')


def test_contributing():
    text = read('CONTRIBUTING.md')
    for needle in ('CLA', 'connector.yaml', 'mia dev record', 'connector:contract', 'warehouse/catalog',
                   'API_VERSION', 'egress_domains', 'infra/scripts/gate verify:task', 'SPDX-License-Identifier',
                   'AGPL-3.0-only', 'does not compute'):
        assert needle in text, f'CONTRIBUTING lacks {needle!r}'
    for path in ('backend/mia/connectors/registry.py', 'backend/mia/connectors/base', 'backend/tests/fixtures',
                 'backend/tests/gates/test_connector_contract.py', 'warehouse/catalog', 'docs/connectors/README.md'):
        assert path in text, f'CONTRIBUTING does not point at {path}'
        assert os.path.exists(os.path.join(REPO, path)), f'{path} named in CONTRIBUTING does not exist'
    assert_links_resolve('CONTRIBUTING.md')


def test_conduct_and_security():
    coc = read('CODE_OF_CONDUCT.md')
    assert 'Contributor Covenant' in coc and 'Enforcement' in coc
    sec = read('SECURITY.md')
    for needle in ('Report a vulnerability', 'security/advisories/new', 'Supported versions', 'Do not open a public issue'):
        assert needle in sec, f'SECURITY.md lacks {needle!r}'
    assert_links_resolve('SECURITY.md')
    assert_links_resolve('CODE_OF_CONDUCT.md')


def test_issue_and_pr_templates():
    d = os.path.join(REPO, '.github/ISSUE_TEMPLATE')
    forms = {}
    for name in sorted(os.listdir(d)):
        data = yaml.safe_load(open(os.path.join(d, name), encoding='utf-8'))
        if name == 'config.yml':
            assert data['blank_issues_enabled'] is False, 'blank issues must be off'
            for link in data['contact_links']:
                assert link['url'].startswith('https://'), link
            continue
        for key in ('name', 'description', 'body'):
            assert key in data, f'{name}: issue form lacks {key}'
        ids = [item['id'] for item in data['body'] if 'id' in item]
        assert len(ids) == len(set(ids)), f'{name}: duplicate field ids'
        for item in data['body']:
            assert item['type'] in ('markdown', 'textarea', 'input', 'dropdown', 'checkboxes'), (name, item['type'])
        forms[name] = data
    assert {'bug.yml', 'connector-request.yml', 'docs.yml'} <= set(forms), sorted(forms)
    bug = yaml.safe_dump(forms['bug.yml'])
    assert 'mia doctor' in bug, 'bug form must ask for the redacted doctor report'
    assert 'secret' in bug.lower(), 'bug form must warn against pasting secrets'
    pr = read('.github/pull_request_template.md')
    for needle in ('verify:task', 'RUNLOG', 'CLA', 'metric'):
        assert needle in pr, f'PR template lacks {needle!r}'


def test_changelog():
    text = read('CHANGELOG.md')
    assert 'keepachangelog.com' in text and 'semver.org' in text
    assert re.search(r'^## \[Unreleased\]$', text, flags=re.M), 'no [Unreleased] section'
    allowed = {'Added', 'Changed', 'Deprecated', 'Removed', 'Fixed', 'Security', 'Connector API versions'}
    for h in re.findall(r'^### (.+)$', text, flags=re.M):
        assert h in allowed, f'unknown changelog heading {h!r}'
    assert re.search(r'^\[Unreleased\]: https://', text, flags=re.M), 'no compare link for [Unreleased]'


def test_the_catalog_names_every_real_account_source():
    """P25.26: the catalog's "Real-account verification" paragraph names exactly the sources whose connector.yaml
    says `verification: account` (plus ECB FX, reference data), and none of them as still to come in the pilot."""
    sys.path.insert(0, HERE)
    import source_status
    text = read('docs/connectors/README.md')
    para = text.split('## Real-account verification', 1)[1].split('\n## ', 1)[0]
    flat = ' '.join(para.split())
    assert 'follow in the pilot' not in flat, 'the catalog still says some sources follow in the pilot'
    m = re.search(r'Checked on a real BubiApps account(.*?)The rest ship', flat)
    assert m, 'the paragraph lacks the "Checked on a real BubiApps account ... The rest ship" sentences'
    checked = m.group(1)
    for src in source_status.data_sources(REPO):
        names = {src['name'], src['name'].split(' (')[0]}
        named = any(re.search(r'(?<!\w)' + re.escape(n) + r'(?!\w)', checked) for n in names)
        assert named == (src['verification'] == 'account'), \
            f'{src["name"]} ({src["verification"]}) is {"" if named else "not "}named as checked on a real account'
    assert 'ECB FX' in checked, 'ECB FX is checked on a real account'


def test_the_catalog_has_a_later_line_for_the_sources_not_connectable_yet():
    """P25.10 (M43): the four sources that cannot be connected go public marked "not yet"; the catalog carries one
    "Later" line that names exactly the registry's not-connectable sources and calls them roadmap work."""
    sys.path.insert(0, HERE)
    import source_status
    text = read('docs/connectors/README.md')
    lines = [ln for ln in text.splitlines() if ln.startswith('**Later:**')]
    assert len(lines) == 1, 'the catalog needs exactly one "**Later:**" line'
    line = lines[0]
    for src in source_status.data_sources(REPO):
        short = src['name'].split(' (')[0]
        named = short in line
        assert named == (not src['connectable']), \
            f'{src["name"]} is {"" if named else "not "}named on the Later line (connectable: {src["connectable"]})'
    assert 'roadmap' in line, 'the Later line does not say that connecting them is roadmap work'
    assert 'owner-decisions.md' in line, 'the Later line does not link the owner decision (M43)'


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
