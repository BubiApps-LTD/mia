#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P21.07 (J-24, J-27, J-34) and P25.25: every documented install line is true and safe.

Every `docker run` command in docs/operations/*.md sits in a code block, backslash-wrapped into lines of at most
80 characters, and names `--name`. A persistent line mounts both named volumes (`-v mia-data:/data -v
mia-keys:/keys`) and never sets MIA_TRY; the throwaway demo line is `--rm -v /data -v /keys -e MIA_TRY=demo`
with no named volume. The image is ghcr.io/bubiapps-ltd/mia pinned to `[project].version` of
backend/pyproject.toml, never `latest`. While CHANGELOG.md has no released version heading, every pinned line
sits under an "After the first release" heading (a `<summary>` line counts as the heading of its `<details>`
block) and deployment.md shows "Build from source (today)" first. P25.25: before the first release a line may
run the image built from the checkout, `mia:local` as its last token, when `docker build -t mia:local .` stands in
a code block above it and the line is not under "After the first release"; after a release the page shows the
published image. A `-p` host port other than 8790 carries `-e MIA_LOCAL_URL=http://127.0.0.1:<that port>`.
docs/security/threat-model.md holds the trust-boundary paragraph under `## Trust boundary`, and deployment.md
links it. P25.27: the **Trust boundary** paragraph of remote-access.md and quickstart.md names both halves of the
fix, a scoped token and a shell kept from the Docker socket of the MIA host, and links that paragraph.
remote-access.md names the SSH tunnel and the helper over SSH.
The checker runs on the repo and, red first, on synthetic docs that break each rule. Run: python3 this file"""
import os
import re
import shlex
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
IMAGE_REPO = 'ghcr.io/bubiapps-ltd/mia'
LABEL = 'After the first release'
SOURCE_LABEL = 'Build from source (today)'
LOCAL_IMAGE = 'mia:local'
BUILD_LINE = 'docker build -t mia:local .'
PORT = '8790'
MAX_LINE = 80
TRUST_BOUNDARY = (
    'An agent whose shell can run `docker` on the MIA host is an administrator of MIA: it can mint tokens and '
    'reset the password. The `agent-header` helper relies on that. If ad writes are on, or MIA is reached '
    'remotely, give the agent a scoped token and do not give its shell access to the Docker socket of the MIA '
    'host.'
)
TRUST_LINK = 'security/threat-model.md#trust-boundary'


def read(root, rel):
    path = os.path.join(root, rel)
    return open(path, encoding='utf-8').read() if os.path.isfile(path) else ''


def project_version(root):
    m = re.search(r'^version = "([^"]+)"', read(root, 'backend/pyproject.toml'), flags=re.M)
    return m.group(1) if m else None


def released(root):
    return re.search(r'^## \[\d', read(root, 'CHANGELOG.md'), flags=re.M) is not None


def walk(text):
    """Yield (line, heading above, in a code block) for every line of a Markdown text. A `<summary>` line is the
    heading of its `<details>` block; after `</details>` the heading above the block applies again."""
    heading, outer, fence = '', None, False
    for line in text.splitlines():
        if line.lstrip().startswith('```'):
            fence = not fence
            continue
        if not fence:
            if line.startswith('#'):
                heading = line
            if '<details' in line and outer is None:
                outer = heading
            m = re.search(r'<summary>(.*?)</summary>', line)
            if m:
                heading = m.group(1)
            if '</details>' in line and outer is not None:
                heading, outer = outer, None
        yield line, heading, fence


def install_runs(text):
    """Yield (physical lines, heading above, inline, local_built) for every `docker run` command of a Markdown
    text; local_built is true when `docker build -t mia:local .` stands in a code block above the command."""
    buf, built = [], False
    for line, heading, fence in walk(text):
        if not fence:
            buf = []
            for span in re.findall(r'`(docker run [^`]+)`', line):
                yield [span], heading, True, built
            continue
        if line.strip() == BUILD_LINE:
            built = True
        buf.append(line)
        if line.rstrip().endswith('\\'):
            continue
        if buf[0].strip().startswith('docker run '):
            yield list(buf), heading, False, built
        buf = []


def docker_runs(text):
    """Yield (physical lines, heading above, inline) for every `docker run` command of a Markdown text."""
    for lines, heading, inline, _ in install_runs(text):
        yield lines, heading, inline


def _pairs(tokens):
    return {(a, b) for a, b in zip(tokens, tokens[1:])}


def check_run(lines, heading, inline, *, version, is_released, local_built=False):
    text = ' '.join(ln.rstrip().rstrip('\\').strip() for ln in lines)
    where = f'`{text[:60]}…`'
    if inline:
        return [f'{where}: a docker run command goes in a code block, wrapped into short lines']
    p = []
    long = [ln for ln in lines if len(ln) > MAX_LINE]
    if long:
        p.append(f'{where}: wrapped lines must be at most {MAX_LINE} characters (got {len(long[0])})')
    tokens = shlex.split(text)
    pairs = _pairs(tokens)
    if '--name' not in tokens[:-1]:
        p.append(f'{where}: must name the container with --name')
    images = [t for t in tokens if t.startswith(IMAGE_REPO)]
    local = tokens[-1] == LOCAL_IMAGE and not images
    if local:
        if is_released:
            p.append(f'{where}: after the first release the page shows the published image {IMAGE_REPO}:{version}, '
                     f'not {LOCAL_IMAGE}')
        elif not local_built:
            p.append(f'{where}: a {LOCAL_IMAGE} line needs `{BUILD_LINE}` in a code block above it')
        elif LABEL in heading:
            p.append(f'{where}: a {LOCAL_IMAGE} line is today\'s path, not under "{LABEL}" (got {heading!r})')
    elif any(t.endswith(':latest') for t in tokens) or images != [f'{IMAGE_REPO}:{version}']:
        p.append(f'{where}: the image must be {IMAGE_REPO}:{version} (pyproject version), never latest '
                 f'(got {images})')
    if '--rm' in tokens:
        want = {('-v', '/data'), ('-v', '/keys'), ('-e', 'MIA_TRY=demo')}
        named = [b for a, b in pairs if a == '-v' and ':' in b]
        if not want <= pairs or named:
            p.append(f'{where}: the throwaway line is `--rm -v /data -v /keys -e MIA_TRY=demo` without named '
                     'volumes')
    else:
        if not {('-v', 'mia-data:/data'), ('-v', 'mia-keys:/keys')} <= pairs:
            p.append(f'{where}: a persistent line mounts -v mia-data:/data and -v mia-keys:/keys')
        if 'MIA_TRY' in text:
            p.append(f'{where}: MIA_TRY belongs only on the throwaway --rm line')
    for a, b in pairs:
        parts = b.split(':')
        if a == '-p' and len(parts) >= 2 and parts[-2] != PORT:
            url = f'MIA_LOCAL_URL=http://127.0.0.1:{parts[-2]}'
            if ('-e', url) not in pairs:
                p.append(f'{where}: host port {parts[-2]} needs -e {url}, so the printed lines name that port')
    if not is_released and not local and LABEL not in heading:
        p.append(f'{where}: before the first release a pinned line sits under an "{LABEL}" heading '
                 f'(got {heading!r})')
    return p


def trust_paragraph_problems(rel, text):
    """P25.27: the page's **Trust boundary** paragraph names both halves of the fix (a scoped token, and a shell
    kept from the Docker socket of the MIA host) and links the threat model's trust boundary."""
    para = next((x for x in re.split(r'\n\s*\n', text) if x.lstrip().startswith('**Trust boundary')), None)
    if para is None:
        return [f'{rel}: no **Trust boundary** paragraph']
    flat, p = ' '.join(para.split()), []
    for needle, what in (('scoped token', 'a scoped token'), ('Docker socket', 'the Docker socket')):
        if needle not in flat:
            p.append(f'{rel}: the trust paragraph must name {what} (both halves of the fix, P25.27)')
    if TRUST_LINK + ')' not in flat:
        p.append(f'{rel}: must link the trust boundary ({TRUST_LINK})')
    return p


def check(root):
    version = project_version(root)
    if not version:
        return ['backend/pyproject.toml: no version']
    is_released = released(root)
    ops = os.path.join(root, 'docs', 'operations')
    p, kinds = [], set()
    for name in sorted(os.listdir(ops)) if os.path.isdir(ops) else []:
        if not name.endswith('.md'):
            continue
        for lines, heading, inline, built in install_runs(read(ops, name)):
            p += [f'docs/operations/{name}: {x}' for x in check_run(lines, heading, inline, version=version,
                                                                    is_released=is_released, local_built=built)]
            kinds.add('--rm' in ' '.join(lines).split() and 'throwaway' or 'persistent')
    deploy = read(root, 'docs/operations/deployment.md')
    if kinds != {'persistent', 'throwaway'}:
        p.append(f'docs/operations: needs the pinned one-liner and the throwaway demo line (got {sorted(kinds)})')
    if 'docker compose up -d --wait' not in deploy:
        p.append('docs/operations/deployment.md: the compose path `docker compose up -d --wait` is missing')
    if not is_released:
        src, label = deploy.find(SOURCE_LABEL), deploy.find(LABEL)
        if src < 0 or label < 0 or src > label:
            p.append(f'docs/operations/deployment.md: "{SOURCE_LABEL}" comes first, before "{LABEL}"')
    threat = ' '.join(read(root, 'docs/security/threat-model.md').split())
    if '## Trust boundary' not in threat or TRUST_BOUNDARY not in threat:
        p.append('docs/security/threat-model.md: the trust-boundary paragraph under `## Trust boundary` is missing')
    if f'../{TRUST_LINK}' not in deploy:
        p.append(f'docs/operations/deployment.md: must link the trust boundary (../{TRUST_LINK})')
    for rel in ('docs/operations/remote-access.md', 'docs/quickstart.md'):
        p += trust_paragraph_problems(rel, read(root, rel))
    remote = read(root, 'docs/operations/remote-access.md')
    for needle in ('ssh -L 8790:127.0.0.1:8790 <server>', 'ssh -o BatchMode=yes <server> docker exec mia agent-header'):
        if needle not in remote:
            p.append(f'docs/operations/remote-access.md: the SSH path lacks `{needle}`')
    return p


def test_repo_install_paths():
    problems = check(REPO)
    assert problems == [], '\n'.join(problems)


GOOD_DEPLOY = """\
# Deployment

## Build from source (today)

Trust: [boundary](../security/threat-model.md#trust-boundary).

## After the first release

```bash
docker run -d --name mia --restart unless-stopped \\
  -p 127.0.0.1:8790:8790 -v mia-data:/data -v mia-keys:/keys \\
  ghcr.io/bubiapps-ltd/mia:1.2.3
```

`docker compose up -d --wait`

### Throwaway demo (After the first release)

```bash
docker run --rm --name mia-demo -p 127.0.0.1:8790:8790 \\
  -v /data -v /keys -e MIA_TRY=demo ghcr.io/bubiapps-ltd/mia:1.2.3
```
"""
GOOD_REMOTE = ('**Trust boundary:** with ad writes on, give the agent a scoped token, and keep its shell from '
               'reaching the Docker socket of the MIA host '
               '([boundary](../security/threat-model.md#trust-boundary)).\n\n`ssh -L 8790:127.0.0.1:8790 <server>` '
               '`ssh -o BatchMode=yes <server> docker exec mia agent-header`\n')
GOOD_THREAT = '# Threat model\n\n## Trust boundary\n\n' + TRUST_BOUNDARY + '\n'
GOOD_QUICK = ('# Quick start\n\n**Trust boundary.** An agent whose shell can run `docker` on the MIA host is an '
              'administrator of MIA. With ad writes on, or MIA on another machine, do both: give the agent a scoped '
              'token, and keep its shell from reaching the Docker socket of the MIA host '
              '([threat model](security/threat-model.md#trust-boundary)).\n')


def _root(tmp, deploy=GOOD_DEPLOY, remote=GOOD_REMOTE, threat=GOOD_THREAT, changelog='## [Unreleased]\n',
          quick=GOOD_QUICK):
    files = {'docs/quickstart.md': quick, 'backend/pyproject.toml': '[project]\nversion = "1.2.3"\n', 'CHANGELOG.md': changelog,
             'docs/operations/deployment.md': deploy, 'docs/operations/remote-access.md': remote,
             'docs/security/threat-model.md': threat}
    for rel, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
        with open(os.path.join(tmp, rel), 'w', encoding='utf-8') as f:
            f.write(text)
    return tmp


def test_each_rule_fails_on_its_own():
    with tempfile.TemporaryDirectory() as tmp:
        assert check(_root(tmp)) == [], check(_root(tmp))
    one = 'mia-data:/data -v mia-keys:/keys'
    bad = {
        'never latest': GOOD_DEPLOY.replace('mia:1.2.3\n```\n\n`docker', 'mia:latest\n```\n\n`docker'),
        'pyproject version': GOOD_DEPLOY.replace('mia:1.2.3\n```\n\n`docker', 'mia:1.2.2\n```\n\n`docker'),
        'with --name': GOOD_DEPLOY.replace('docker run -d --name mia ', 'docker run -d '),
        'persistent line mounts': GOOD_DEPLOY.replace(one, 'mia-data:/data'),
        'MIA_TRY belongs only': GOOD_DEPLOY.replace(one, one + ' -e MIA_TRY=demo'),
        'throwaway line is': GOOD_DEPLOY.replace('-v /data -v /keys -e MIA_TRY=demo', '-v /data -v /keys'),
        'throwaway line is ': GOOD_DEPLOY.replace('-v /data -v /keys -e', '-v mia-data:/data -v /keys -e'),
        'at most 80': GOOD_DEPLOY.replace('--restart unless-stopped \\\n  -p', '--restart unless-stopped -p'),
        '"After the first release" heading': GOOD_DEPLOY.replace('### Throwaway demo (After the first release)',
                                                                 '### Throwaway demo'),
        'goes in a code block': GOOD_DEPLOY + '\nOr `docker run -d --name mia -v mia-data:/data image`.\n',
        'comes first': GOOD_DEPLOY.replace('## Build from source (today)\n', '') + '\n## Build from source (today)\n',
        'compose path': GOOD_DEPLOY.replace('`docker compose up -d --wait`', ''),
        'must link the trust boundary': GOOD_DEPLOY.replace('#trust-boundary', ''),
    }
    for needle, deploy in bad.items():
        with tempfile.TemporaryDirectory() as tmp:
            problems = check(_root(tmp, deploy=deploy))
            assert len(problems) == 1 and needle.strip() in problems[0], (needle, problems)
    with tempfile.TemporaryDirectory() as tmp:  # after the first release the label is no longer needed
        released_deploy = GOOD_DEPLOY.replace('(After the first release)', '')
        assert check(_root(tmp, deploy=released_deploy, changelog='## [Unreleased]\n\n## [1.2.3] - 2027-01-01\n')) == []
    # P25.25: today's path builds `mia:local` from the checkout; the pinned lines fold into one <details> block
    build = ('```bash\ngit clone https://github.com/BubiApps-LTD/mia.git && cd mia\n'
             'docker build -t mia:local .\n```\n\n')
    local = ('```bash\ndocker run -d --name mia --restart unless-stopped \\\n  -p 127.0.0.1:8790:8790 \\\n'
             '  -v mia-data:/data -v mia-keys:/keys \\\n  mia:local\n```\n')
    today = '## Build from source (today)\n'
    with_local = GOOD_DEPLOY.replace(today, today + '\n' + build + local)
    pinned = GOOD_DEPLOY[GOOD_DEPLOY.index('```bash\ndocker run -d'):GOOD_DEPLOY.index('`docker compose')]
    folded = GOOD_DEPLOY.replace(pinned, '<details>\n<summary>After the first release: the published image'
                                 '</summary>\n\n' + pinned + '</details>\n\n').replace('## After the first release\n',
                                                                                      '## Later\n')
    one_line = GOOD_DEPLOY.replace(pinned, '<details><summary>After the first release: one line</summary>\n\n'
                                   + pinned + '</details>\n\n').replace('## After the first release\n', '## Later\n')
    for name, deploy in {'a mia:local line after the build line': with_local, 'a pinned line in <details>': folded,
                         'the same on one line': one_line}.items():
        with tempfile.TemporaryDirectory() as tmp:
            assert check(_root(tmp, deploy=deploy)) == [], (name, check(_root(tmp, deploy=deploy)))
    for needle, kw in {
        'needs `docker build -t mia:local .` in a code block above it': {
            'deploy': GOOD_DEPLOY.replace(today, today + '\n' + local)},
        'is today\'s path, not under': {'deploy': GOOD_DEPLOY.replace('`docker compose up -d --wait`\n',
                                                                       '`docker compose up -d --wait`\n\n'
                                                                       + build + local)},
        'after the first release the page shows the published image': {
            'deploy': with_local.replace('(After the first release)', ''),
            'changelog': '## [Unreleased]\n\n## [1.2.3] - 2027-01-01\n'},
        '"After the first release" heading': {'deploy': folded.replace('</details>\n\n', '', 1).replace(
            '<details>\n<summary>After the first release: the published image</summary>\n\n',
            '<details>\n<summary>After the first release: the published image</summary>\n\n</details>\n\n')},
        'needs -e MIA_LOCAL_URL=http://127.0.0.1:8791': {'deploy': GOOD_DEPLOY.replace(
            '--name mia-demo -p 127.0.0.1:8790:8790', '--name mia-demo -p 127.0.0.1:8791:8790')},
    }.items():
        with tempfile.TemporaryDirectory() as tmp:
            problems = check(_root(tmp, **kw))
            assert len(problems) == 1 and needle in problems[0], (needle, problems)
    with tempfile.TemporaryDirectory() as tmp:  # a moved port that carries its MIA_LOCAL_URL passes
        moved = GOOD_DEPLOY.replace('--name mia-demo -p 127.0.0.1:8790:8790 \\\n',
                                    '--name mia-demo -p 127.0.0.1:8791:8790 \\\n'
                                    '  -e MIA_LOCAL_URL=http://127.0.0.1:8791 \\\n')
        assert moved != GOOD_DEPLOY and check(_root(tmp, deploy=moved)) == [], check(_root(tmp, deploy=moved))
    for needle, kw in {
        'trust-boundary paragraph': {'threat': GOOD_THREAT.replace('reset the password', 'reset passwords')},
        'trust-boundary paragraph ': {'threat': GOOD_THREAT.replace('## Trust boundary', '## Trust')},
        'remote-access.md: must link': {'remote': GOOD_REMOTE.replace('#trust-boundary', '')},
        'BatchMode': {'remote': GOOD_REMOTE.replace('-o BatchMode=yes ', '')},
        # P25.27: the trust paragraph of remote-access.md and quickstart.md names both halves of the fix
        'remote-access.md: the trust paragraph must name the Docker socket': {
            'remote': GOOD_REMOTE.replace(', and keep its shell from reaching the Docker socket of the MIA host', '')},
        'quickstart.md: the trust paragraph must name a scoped token': {
            'quick': GOOD_QUICK.replace('a scoped token', 'a token')},
        'quickstart.md: the trust paragraph must name the Docker socket': {
            'quick': GOOD_QUICK.replace('Docker socket', 'Docker')},
        'quickstart.md: must link the trust boundary': {'quick': GOOD_QUICK.replace('#trust-boundary', '')},
        'quickstart.md: no **Trust boundary** paragraph': {'quick': '# Quick start\n'},
        'pinned one-liner and the throwaway': {'deploy': GOOD_DEPLOY.split('### Throwaway')[0]},
    }.items():
        with tempfile.TemporaryDirectory() as tmp:
            problems = check(_root(tmp, **kw))
            assert len(problems) == 1 and needle.strip() in problems[0], (needle, problems)


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except (AssertionError, OSError, ValueError) as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e}')
    sys.exit(1 if failed else 0)
