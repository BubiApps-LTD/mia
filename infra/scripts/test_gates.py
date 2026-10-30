#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for the project gates (lang_check, blueprint_check, docs_check, invariants_check,
spdx_check, container_check, image_size).
Each gate must catch a deliberate violation and pass the clean case. Run: python3 test_gates.py"""
import hashlib
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blueprint_check  # noqa: E402
import container_check  # noqa: E402
import docs_check  # noqa: E402
import image_size  # noqa: E402
import invariants_check  # noqa: E402
import lang_check  # noqa: E402
import spdx_check  # noqa: E402

TR = '\u015fu \u0131\u015f'  # a Turkish phrase, written with escapes so this file stays English
TR_PLAIN = 'G\u00f6nder \u00e7\u00fcnk\u00fc'  # Turkish without the four Turkish-only letters
SPDX = '// SPDX-License-Identifier: AGPL-3.0-only\n'


def write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(text)


def test_lang(root):
    write(root, 'docs/a.md', f'hello {TR}\n')
    write(root, 'docs/b.md', f'quoted marker {TR} <!-- lang-check: allow -->\n')
    write(root, 'TODO.md', f'{TR}\n')
    hits = lang_check.scan(root, ['docs/a.md', 'docs/b.md', 'TODO.md'])
    assert [h[0] for h in hits] == ['docs/a.md'], hits


def test_lang_panel_ui(root):
    # Panel UI strings may not carry any accented letter; elsewhere only Turkish-only letters fail.
    write(root, 'panel/src/routes/x.tsx', f'export const X = () => <p>{TR_PLAIN}</p>;\n')
    write(root, 'panel/src/ok.tsx', 'export const Ok = () => <p>Send \u2014 \u00d7 2</p>;\n')
    write(root, 'panel/index.html', f'<title>{TR_PLAIN}</title>\n')
    write(root, 'docs/name.md', f'{TR_PLAIN}\n')
    files = ['panel/src/routes/x.tsx', 'panel/src/ok.tsx', 'panel/index.html', 'docs/name.md']
    hits = lang_check.scan(root, files)
    assert sorted(h[0] for h in hits) == ['panel/index.html', 'panel/src/routes/x.tsx'], hits


def test_spdx(root):
    write(root, 'backend/a.py', '# SPDX-License-Identifier: AGPL-3.0-only\n"""Doc."""\n')
    write(root, 'backend/b.py', '"""No header."""\n')
    write(root, 'panel/src/a.tsx', SPDX + 'export {};\n')
    write(root, 'panel/src/b.ts', 'export {};\n' * 6 + SPDX)  # header too late
    write(root, 'panel/src/c.css', '/* SPDX-License-Identifier: AGPL-3.0-only */\n')
    write(root, 'infra/scripts/tool', '#!/usr/bin/env bash\necho hi\n')  # shebang, no extension
    write(root, 'infra/scripts/next_task.py', 'vendored\n')  # exempt
    write(root, 'panel/package.json', '{}\n')  # not a source file
    write(root, 'docs/a.md', '# A\n')
    files = ['backend/a.py', 'backend/b.py', 'panel/src/a.tsx', 'panel/src/b.ts', 'panel/src/c.css',
             'infra/scripts/tool', 'infra/scripts/next_task.py', 'panel/package.json', 'docs/a.md']
    missing = spdx_check.check(root, files)
    assert missing == ['backend/b.py', 'panel/src/b.ts', 'infra/scripts/tool'], missing


def test_blueprint(root):
    write(root, 'docs/blueprint/x.md', 'frozen\n')
    digest = hashlib.sha256(b'frozen\n').hexdigest()
    write(root, 'docs/blueprint/README.md', f'| `docs/blueprint/x.md` | `{digest}` |\n')
    assert blueprint_check.check(root) == []
    write(root, 'docs/blueprint/x.md', 'edited\n')
    assert len(blueprint_check.check(root)) == 1


def test_links(root):
    write(root, 'docs/a.md', '# A\n')
    write(root, 'docs/c.md', '[ok](a.md) [bad](missing.md) `[code](nope.md)` [web](https://x.y)\n')
    problems = docs_check.check_links(root, ['docs/c.md'])
    assert problems == ['docs/c.md: broken link -> missing.md'], problems


def test_commands(root):
    write(root, 'infra/scripts/gate', 'case "$1" in\n  next) x ;;\n  docs:check) y ;;\nesac\n')
    write(root, 'docs/development/commands.md', '| `next` | a |\n| `verify:batch` | b |\n')
    problems = docs_check.check_commands(root)
    assert len(problems) == 2 and any('docs:check' in p for p in problems) and any('verify:batch' in p for p in problems), problems


def test_triggers(root):
    write(root, '.github/workflows/ok.yml', 'on:\n  workflow_dispatch:\njobs: {}\n')
    assert invariants_check.check_triggers(root) == []
    write(root, '.github/workflows/bad.yml', 'on:\n  push:\n  workflow_dispatch:\njobs: {}\n')
    problems = invariants_check.check_triggers(root)
    assert len(problems) == 1 and 'bad.yml' in problems[0], problems


GOOD_COMPOSE = """\
services:
  mia:
    image: mia:dev
    user: "10001:10001"
    read_only: true
    tmpfs:
      - /tmp
    security_opt:
      - no-new-privileges:true
    cap_drop: [ALL]
    ports:
      - "127.0.0.1:8790:8790"
    volumes:
      - mia-data:/data
    secrets:
      - mia_master_key
volumes:
  mia-data: {}
secrets:
  mia_master_key:
    file: ./mia_master_key
"""
GOOD_DOCKERFILE = 'FROM python:3.13-slim AS build\nRUN true\nFROM python:3.13-slim\nUSER 10001:10001\nEXPOSE 8790\n'


def test_container(root):
    # S-07: the clean compose file and Dockerfile pass; each single deviation is reported.
    write(root, 'deploy/compose.yaml', GOOD_COMPOSE)
    write(root, 'Dockerfile', GOOD_DOCKERFILE)
    assert container_check.check(root) == [], container_check.check(root)
    bad = {
        'user': GOOD_COMPOSE.replace('"10001:10001"', '"0"'),
        'read_only': GOOD_COMPOSE.replace('read_only: true', 'read_only: false'),
        '/tmp': GOOD_COMPOSE.replace('      - /tmp\n', '      - /run\n'),
        'no-new-privileges': GOOD_COMPOSE.replace('no-new-privileges:true', 'seccomp:unconfined'),
        '127.0.0.1': GOOD_COMPOSE.replace('"127.0.0.1:8790:8790"', '"8790:8790"'),
        'mia_master_key': GOOD_COMPOSE.replace('    secrets:\n      - mia_master_key\n', ''),
        'writable mount': GOOD_COMPOSE.replace('      - mia-data:/data\n',
                                               '      - mia-data:/data\n      - ./x:/app\n'),
        'privileged': GOOD_COMPOSE.replace('read_only: true', 'read_only: true\n    privileged: true'),
    }
    for needle, text in bad.items():
        write(root, 'deploy/compose.yaml', text)
        problems = container_check.check(root)
        assert len(problems) == 1 and needle in problems[0], (needle, problems)
    write(root, 'deploy/compose.yaml', GOOD_COMPOSE)
    for needle, text in {'USER': GOOD_DOCKERFILE.replace('USER 10001:10001', 'USER root'),
                         'multi-stage': 'FROM python:3.13-slim\nUSER 10001\nEXPOSE 8790\n',
                         'EXPOSE': GOOD_DOCKERFILE.replace('EXPOSE 8790', 'EXPOSE 80')}.items():
        write(root, 'Dockerfile', text)
        problems = container_check.check(root)
        assert len(problems) == 1 and needle in problems[0], (needle, problems)


def test_image_size(_root):
    limit = image_size.LIMIT_BYTES
    assert limit == 400 * 1000 * 1000
    assert image_size.verdict(limit - 1) is None
    assert 'exceeds' in image_size.verdict(limit)
    assert 'exceeds' in image_size.verdict(limit + 1)
    assert image_size.parse_human('234MB') == 234_000_000
    assert image_size.parse_human('1.2GB') == 1_200_000_000
    assert image_size.parse_human('512kB') == 512_000
    try:
        image_size.parse_human('N/A')
    except ValueError:
        pass
    else:
        raise AssertionError('parse_human accepted N/A')


def main():
    for test in (test_lang, test_lang_panel_ui, test_spdx, test_blueprint, test_links, test_commands, test_triggers,
                 test_container, test_image_size):
        with tempfile.TemporaryDirectory() as root:
            test(root)
    print('gate tests passed')


if __name__ == '__main__':
    main()
