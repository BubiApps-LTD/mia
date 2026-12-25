#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P25.06 (J-23…J-35, J-37; ADR-0061 G-TRUTH): the README truth gate `readme:truth`.

README.md passes infra/scripts/readme_truth.py; DRAFT_WORDS is the word count of the round-2 draft; and each rule
fails, red first, on a README broken in that one way (the repository README with one change, or a short
synthetic text). Run: python3 this file"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import doc_claims  # noqa: E402
import readme_truth as rt  # noqa: E402

COUNTS = {'sources': 16, 'account': 7, 'docs': 9}


def readme():
    return open(os.path.join(REPO, rt.README), encoding='utf-8').read()


def problems_of(text):
    return rt.problems(REPO, text=text)


def changed(old, new):
    text = readme()
    assert old in text, f'the README no longer holds {old!r}; update this test'
    return problems_of(text.replace(old, new, 1))


def has(found, needle):
    return any(needle in x for x in found)


def test_the_readme_passes():
    found = rt.problems(REPO)
    assert found == [], '\n'.join(found)
    assert subprocess.run([sys.executable, os.path.join(HERE, 'readme_truth.py')], capture_output=True).returncode == 0


def test_draft_words_is_the_drafts_count():
    draft = open(os.path.join(REPO, rt.DRAFT), encoding='utf-8').read()
    assert rt.words(draft) == rt.DRAFT_WORDS, f'the draft has {rt.words(draft)} words; DRAFT_WORDS is {rt.DRAFT_WORDS}'


def test_the_counts_follow_the_registry():
    counts = rt.connector_counts(REPO)
    assert counts['sources'] == counts['account'] + counts['docs'], counts
    for kind, key in (('sources', 'sources'), ('sources-account', 'account'), ('sources-docs', 'docs')):
        claim = {'page': 'README.md', 'values': [str(counts[key])], 'source': f'count:{kind}'}
        assert doc_claims.source_problems(REPO, claim) == []
        wrong = dict(claim, values=[str(counts[key] + 1)])
        assert doc_claims.source_problems(REPO, wrong), wrong


def test_a_target_marker_fails():
    assert has(changed('## Who is it for?', 'TARGET(P25.03)\n\n## Who is it for?'), 'TARGET marker')
    assert has(changed('## Who is it for?', '<!-- ASSET A02 -->\n\n## Who is it for?'), 'ASSET marker')


def test_one_connector_count():
    assert has(rt.count_problems('8 of 17 connectors are checked.', COUNTS), 'MIA has 16 sources, not 17')
    assert has(rt.count_problems('8 of 16 connectors are checked.', COUNTS), 'neither the account')
    assert has(rt.count_problems('It reads 17 data sources.', COUNTS), 'MIA has 16 sources')
    assert rt.count_problems('It reads 16 sources; 7 of 16 sources are checked.', COUNTS) == []


def test_a_number_without_a_claim_fails():
    assert has(changed('No change has been sent', 'About 3 changes have been sent'), 'the number 3 has no claims')


def test_install_follows_what_can_i_ask():
    found = changed('## Install\n', '## Interlude\n\nText.\n\n## Install\n')
    assert has(found, '"## Install" must follow "## What can I ask?" directly'), found


def test_word_share():
    assert rt.length_problems(' '.join(['w'] * 70), draft_words=100) == []
    assert has(rt.length_problems(' '.join(['w'] * 71), draft_words=100), '71% of the draft')
    assert rt.words('> Last updated: x\n\nOne <b>two</b> <!-- three four --> five') == 3


def test_a_release_badge_fails_before_the_first_release():
    badge = '<img alt="Latest release" src="https://img.shields.io/github/v/release/BubiApps-LTD/mia">\n\n'
    assert has(changed('## Who is it for?', badge + '## Who is it for?'), 'a release badge')


def test_the_client_line():
    assert has(changed('docker exec mia agent-header"}', 'docker exec mia mia agent-header"}'),
               'not `docker exec mia mia agent-header`')


def test_a_srcset_to_a_missing_file_fails():
    found = changed('srcset="docs/assets/readme/memory-dark.svg"', 'srcset="docs/assets/readme/no-such.svg"')
    assert has(found, 'broken link -> docs/assets/readme/no-such.svg'), found
    assert rt.link_problems('[gone](docs/no-such.md) <a href="CHANGELOG.md">c</a>', REPO) == [
        'README.md: broken link -> docs/no-such.md']


def test_who_is_it_for_once_and_not_for_you_before_install():
    assert has(changed('## FAQ\n', '## FAQ\n\nWho is it for? Everyone.\n'), '"Who is it for" appears 2 times')
    text = readme()
    nfy = text[text.index('**Not for you if**'):text.index('\n\n', text.index('**Not for you if**'))]
    moved = text.replace(nfy + '\n', '', 1).replace('## FAQ\n', '## FAQ\n\n' + nfy + '\n', 1)
    assert has(problems_of(moved), '"Not for you if" must come before "## Install"')


PINNED = ('```bash\ndocker run -d --name mia --restart unless-stopped \\\n  -p 127.0.0.1:8790:8790 \\\n'
          '  -v mia-data:/data -v mia-keys:/keys \\\n  ghcr.io/bubiapps-ltd/mia:1.2.3\n```\n')
THROWAWAY = ('```bash\ndocker run --rm --name mia-demo -p 127.0.0.1:8790:8790 \\\n'
             '  -v /data -v /keys -e MIA_TRY=demo \\\n  ghcr.io/bubiapps-ltd/mia:1.2.3\n```\n')


def install_text(label_heading):
    return ('**Status: pre-release.**\n\n## Install\n\n**Build from source (today).**\n\n'
            f'{label_heading}\n\n{PINNED}\n#### Hardened compose (After the first release)\n\n'
            '```bash\ndocker compose up -d --wait\n```\n')


def test_a_pinned_line_sits_under_the_label_before_the_first_release():
    assert rt.install_problems(install_text('#### One line (After the first release)'), '1.2.3', False) == []
    found = rt.install_problems(install_text('#### One line'), '1.2.3', False)
    assert has(found, 'sits under an "After the first release" heading'), found
    assert rt.install_problems(install_text('#### One line'), '1.2.3', True) == []
    late = install_text('#### One line (After the first release)').replace('**Build from source (today).**\n\n', '')
    assert has(rt.install_problems(late + '\n**Build from source (today).**\n', '1.2.3', False), 'must come first')
    nostatus = install_text('#### One line (After the first release)').replace('pre-release', 'beta')
    assert has(rt.install_problems(nostatus, '1.2.3', False), 'must say pre-release')


def test_the_demo_phrase_only_after_the_throwaway_line():
    phrase = f'Then tell your agent *"{rt.DEMO_PHRASE}"*\n'
    assert rt.demo_problems(THROWAWAY + '\n' + phrase) == []
    assert has(rt.demo_problems(PINNED + '\n' + phrase), 'only after the `--rm` throwaway line')
    assert has(rt.demo_problems(THROWAWAY + '\n' + PINNED + '\n' + phrase), 'got persistent')
    assert has(rt.demo_problems(phrase), 'got none')


def test_these_five_equal_the_table_columns():
    found = changed('- Per-project agent memory\n', '- Per-project agent memory\n- Live dashboards\n')
    assert has(found, '"these five" names'), found
    rows = ''.join(f'| Tool {i} | — | — | — | — | — |\n' for i in range(5))
    text = ('| | A | B | C | D | E |\n|---|---|---|---|---|---|\n| **MIA** | ✓ | ✓ | ✓ | ✓ | ✓ |\n' + rows +
            '\nthese five:\n\n- A\n- B\n- C\n- D\n- E\n')
    assert has(rt.five_problems(text), '5 competitor rows, 5 without a source')


def test_the_data_location_section():
    assert has(changed('One update check to `api.github.com` is opt-in and off by default.', ''),
               "lacks 'api.github.com'")
    assert has(changed('the newest 50 of each note', 'the newest 40 of each note'), 'lacks the pruning value 50')
    claims = {'claims': [{'page': 'README.md', 'values': ['40'],
                          'source': 'constant:backend/mia/memory/budget.py:REVISION_KEEP_NEWEST'},
                         {'page': 'README.md', 'values': ['365'],
                          'source': 'constant:backend/mia/memory/budget.py:REVISION_KEEP_DAYS'}]}
    sec = ('## Where does my data go?\n\nmia-data, mia-keys, api.github.com, off by default, only reads, never '
           'pushes, the last 365 days and the newest 40.\n')
    env = doc_claims.constants(os.path.join(REPO, rt.BUDGET))
    assert has(rt.data_problems(sec, claims, env), '40 is not REVISION_KEEP_NEWEST = 50')


def test_trust_context_growth_proofs_and_footer():
    assert has(changed('An agent with Docker access is an administrator:', 'An agent:'), 'trust-boundary sentence')
    assert has(changed('Codex, Cursor, Gemini CLI or VS Code among them, ', ''), 'name a client other than')
    assert has(changed('(docs/quickstart.md#ask-without-a-terminal)', '(docs/quickstart.md)'), 'growth lead')
    swapped = readme().replace('REC-6-light.svg"', 'REC-X"').replace('REC-4-light.svg"', 'REC-6-light.svg"') \
        .replace('REC-X"', 'REC-4-light.svg"')
    found = problems_of(swapped)
    assert has(found, 'the first recording shown must be REC-6') and has(found, 'does not end on the approval card')
    assert has(changed('Documentation map:', 'Plan: [TODO.md](TODO.md). Documentation map:'), 'tracking file TODO.md')
    assert has(changed('All other names are the property of their respective owners.', ''), 'footnote')
    assert has(changed('## FAQ\n', '## FAQ\n\nWho is right?\n'), 'not "Who is right?"')
    assert has(changed('docker compose up -d --build --wait\n', 'docker compose up -d --build --wait' + ' ' * 60 + '\n'),
               'a code line of')



def test_context_cost_quotes_the_analyst_row_of_the_per_token_table():
    """P25.22: the README's context-cost paragraph quotes the full list and the `analyst` row of tool-schemas.md
    (what that token's tools/list hands a model); a figure that differs from the table fails."""
    schemas = open(os.path.join(REPO, rt.TOOL_SCHEMAS), encoding='utf-8').read()
    row = next(r for r in rt.PRESET_ROW.finditer(schemas) if r.group('preset') == 'analyst')
    text = readme()
    assert rt.context_problems(text, schemas) == []
    stale = text.replace(row.group('model_tokens'), '17,000', 1)
    assert has(rt.context_problems(stale, schemas), 'what an `analyst` token gives a model')
    grown = schemas.replace(row.group(0), row.group(0).replace(row.group('model'), '60,001'), 1)
    assert has(rt.context_problems(text, grown), '60,001 bytes')
    assert has(rt.context_problems(text, schemas.replace('| `analyst` |', '| `analysts` |')), 'no `analyst` row')


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except (AssertionError, OSError, KeyError) as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e!r}')
    sys.exit(1 if failed else 0)
