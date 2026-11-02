#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Release preparation for the `release` workflow (P12.04, docs/product/open-source.md#release-workflow).

Given the tag the maintainer dispatched the workflow on (`refs/tags/v1.2.3` or `v1.2.3`), it checks that:
  - the tag is `v` + SemVer (`v1.2.3`, `v1.2.3-rc.1`); build metadata (`+...`) is refused, OCI tags cannot hold it;
  - the version equals `backend/pyproject.toml`, `backend/mia/__init__.py` and `panel/package.json`;
  - `CHANGELOG.md` has a non-empty `## [<version>]` section.
Then it writes the release notes (the changelog section plus the image, signature and SBOM lines) and prints
`key=value` lines for `$GITHUB_OUTPUT`: version, prerelease, image, tags (comma separated: `<version>`, and for a
stable release also `<major>.<minor>` and `latest`).

Usage: release_prep.py --ref <tag or ref> [--root .] [--notes FILE] [--image ghcr.io/bubiapps-ltd/mia]
Exit: 0 ready · 1 not releasable (reasons on stderr)
"""
import argparse
import json
import os
import re
import sys
import tomllib

IMAGE = 'ghcr.io/bubiapps-ltd/mia'
TAG_RE = re.compile(r'^v(?P<version>(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?:0|[1-9]\d*)'
                    r'(?P<pre>-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)$')


def parse_tag(ref):
    tag = ref.removeprefix('refs/tags/')
    if ref.startswith('refs/') and not ref.startswith('refs/tags/'):
        raise ValueError(f'{ref} is not a tag; dispatch the release workflow on a v* tag')
    m = TAG_RE.match(tag)
    if not m:
        raise ValueError(f'tag {tag!r} is not v<SemVer> (e.g. v1.2.3 or v1.2.3-rc.1)')
    return tag, m


def code_versions(root):
    with open(os.path.join(root, 'backend/pyproject.toml'), 'rb') as f:
        py = tomllib.load(f)['project']['version']
    init = open(os.path.join(root, 'backend/mia/__init__.py'), encoding='utf-8').read()
    m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init, re.M)
    panel = json.load(open(os.path.join(root, 'panel/package.json'), encoding='utf-8'))['version']
    return {'backend/pyproject.toml': py, 'backend/mia/__init__.py': m.group(1) if m else None,
            'panel/package.json': panel}


def changelog_section(root, version):
    text = open(os.path.join(root, 'CHANGELOG.md'), encoding='utf-8').read()
    m = re.search(rf'^## \[{re.escape(version)}\][^\n]*\n(?P<body>.*?)(?=^## \[|^\[[^\]]+\]:|\Z)', text, re.M | re.S)
    if not m:
        return None
    return m.group('body').strip()


def prepare(ref, root, image=IMAGE):
    """Return (outputs dict, notes text); raise ValueError with every reason when not releasable."""
    tag, m = parse_tag(ref)
    version = m.group('version')
    problems = [f'{path} has version {v!r}, the tag says {version!r}'
                for path, v in code_versions(root).items() if v != version]
    body = changelog_section(root, version)
    if not body:
        problems.append(f'CHANGELOG.md has no non-empty "## [{version}]" section; move [Unreleased] under it')
    if problems:
        raise ValueError('; '.join(problems))
    prerelease = m.group('pre') is not None
    tags = [version] if prerelease else [version, f"{m.group('major')}.{m.group('minor')}", 'latest']
    notes = (f'{body}\n\n## Image\n\n'
             f'- `docker pull {image}:{version}` (linux/amd64, linux/arm64)\n'
             f'- Signed with cosign (keyless, GitHub OIDC); verify with\n'
             f'  `cosign verify {image}:{version} --certificate-identity-regexp '
             f'"^https://github.com/BubiApps-LTD/mia/.github/workflows/release.yml@refs/tags/{tag}$" '
             f'--certificate-oidc-issuer https://token.actions.githubusercontent.com`\n'
             f'- SBOM (SPDX JSON) attached to this release and attested to the image\n'
             f'- Install or upgrade: [README](https://github.com/BubiApps-LTD/mia/blob/{tag}/README.md)\n')
    outputs = {'tag': tag, 'version': version, 'prerelease': str(prerelease).lower(), 'image': image,
               'tags': ','.join(f'{image}:{t}' for t in tags)}
    return outputs, notes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--ref', required=True)
    ap.add_argument('--root', default='.')
    ap.add_argument('--notes')
    ap.add_argument('--image', default=IMAGE)
    a = ap.parse_args(argv)
    try:
        outputs, notes = prepare(a.ref, a.root, a.image)
    except ValueError as e:
        print(f'FAIL release:prep: {e}', file=sys.stderr)
        return 1
    if a.notes:
        open(a.notes, 'w', encoding='utf-8').write(notes)
    for k, v in outputs.items():
        print(f'{k}={v}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
