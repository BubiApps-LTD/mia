#!/usr/bin/env python3
"""Regression tests for the project gates (lang_check, blueprint_check, docs_check, invariants_check).
Each gate must catch a deliberate violation and pass the clean case. Run: python3 test_gates.py"""
import hashlib
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blueprint_check  # noqa: E402
import docs_check  # noqa: E402
import invariants_check  # noqa: E402
import lang_check  # noqa: E402

TR = '\u015fu \u0131\u015f'  # a Turkish phrase, written with escapes so this file stays English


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


def main():
    for test in (test_lang, test_blueprint, test_links, test_commands, test_triggers):
        with tempfile.TemporaryDirectory() as root:
            test(root)
    print('gate tests passed')


if __name__ == '__main__':
    main()
