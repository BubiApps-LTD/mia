#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P25.06 (J-23…J-35, J-37; ADR-0061 G-TRUTH): the README truth gate `readme:truth`.

README.md passes infra/scripts/readme_truth.py; DRAFT_WORDS is the word count of the round-2 draft; and each rule
fails, red first, on a README broken in that one way (the repository README with one change, or a short
synthetic text). Run: python3 this file"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import doc_claims  # noqa: E402
import readme_truth as rt  # noqa: E402
import source_status  # noqa: E402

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
    # P25.25 claims 3 (the step number in "step 3"); 37 has no claim
    assert has(changed('No change has been sent', 'About 37 changes have been sent'), 'the number 37 has no claims')


def test_install_follows_what_can_i_ask():
    found = changed('## Install\n', '## Interlude\n\nText.\n\n## Install\n')
    assert has(found, '"## Install" must follow "## What can I ask?" directly'), found


def test_word_share():
    assert rt.length_problems(' '.join(['w'] * 72), draft_words=100) == []
    assert has(rt.length_problems(' '.join(['w'] * 73), draft_words=100), '73% of the draft')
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


LOCAL_STEP = ('**Status: pre-release.**\n\n## Install\n\n### 1. Start MIA\n\n**Build from source (today).** No release '
              'image is published yet, so you build it.\n\n```bash\ngit clone https://github.com/BubiApps-LTD/mia.git'
              ' && cd mia\ndocker build -t mia:local .\ndocker run -d --name mia --restart unless-stopped \\\n'
              '  -p 127.0.0.1:8790:8790 \\\n  -v mia-data:/data -v mia-keys:/keys \\\n  mia:local\ndocker logs mia\n'
              '```\n\n<details>\n<summary>After the first release: the published image, hardened compose and '
              'install.sh</summary>\n\n' + PINNED + '\n```bash\ndocker compose up -d --wait\n```\n\n</details>\n')
LOCAL_THROWAWAY = ('```bash\ndocker run --rm --name mia-demo -p 127.0.0.1:8791:8790 \\\n'
                   '  -e MIA_LOCAL_URL=http://127.0.0.1:8791 \\\n  -v /data -v /keys -e MIA_TRY=demo mia:local\n```\n')


def test_step_one_builds_from_the_checkout_and_folds_the_release_paths():
    """P25.25: step 1 builds `mia:local` and runs it on the key volume; the published image, the hardened compose
    and install.sh sit in one <details> block labelled "After the first release"."""
    assert rt.install_problems(LOCAL_STEP, '1.2.3', False) == [], rt.install_problems(LOCAL_STEP, '1.2.3', False)
    unbuilt = LOCAL_STEP.replace('docker build -t mia:local .\n', '')
    assert has(rt.install_problems(unbuilt, '1.2.3', False), 'needs `docker build -t mia:local .`')
    assert has(rt.install_problems(LOCAL_STEP, '1.2.3', True), 'after the first release the page shows the published')
    compose = '```bash\ndocker compose up -d --wait\n```\n\n</details>\n'
    outside = LOCAL_STEP.replace(compose, '</details>\n\n```bash\ndocker compose up -d --wait\n```\n')
    assert has(rt.install_problems(outside, '1.2.3', False), 'belongs under "After the first release"')
    # the repository README: step 1 is the local build, and moving the compose line out of the block fails
    text = readme()
    step1 = text[text.index('### 1. Start MIA'):text.index('### 2. ')]
    assert 'docker build -t mia:local .' in step1 and '  mia:local\n' in step1, step1
    assert '<summary>After the first release' in step1 and step1.count('<details>') == 1, step1
    assert '\nsudo ' not in step1[:step1.index('<details>')], 'the build-from-source path needs no sudo'
    moved = changed_text('docker compose up -d --wait\n', '').replace(
        '</details>\n', '</details>\n\n```bash\ndocker compose up -d --wait\n```\n', 1)
    assert has(problems_of(moved), 'belongs under "After the first release"'), problems_of(moved)
    # the demo sentence only after the `mia:local --rm` line
    phrase = f'Then tell it *"{rt.DEMO_PHRASE}"*\n'
    assert rt.demo_problems(LOCAL_STEP + '\n' + LOCAL_THROWAWAY + '\n' + phrase) == []
    assert has(rt.demo_problems(LOCAL_STEP + '\n' + phrase + '\n' + LOCAL_THROWAWAY), 'got persistent')
    early = changed_text('**Try the demo first', phrase + '\n**Try the demo first')
    assert has(problems_of(early), 'only after the `--rm` throwaway line'), problems_of(early)
    # a code line over 80 characters in the new block fails
    wide = changed_text('docker build -t mia:local .\n', 'docker build -t mia:local . ' + '#' * 60 + '\n')
    assert has(problems_of(wide), 'a code line of'), problems_of(wide)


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
    # P25.34: the README shows both recordings as stills; J-37 finds them through their static files
    assert 'src="docs/assets/recordings/REC-6-light-static.svg"' in readme()
    swapped = readme().replace('REC-6-light-static.svg"', 'REC-X"') \
        .replace('REC-4-light-static.svg"', 'REC-6-light-static.svg"').replace('REC-X"', 'REC-4-light-static.svg"')
    found = problems_of(swapped)
    assert has(found, 'the first recording shown must be REC-6') and has(found, 'does not end on the approval card')
    assert has(changed('Documentation map:', 'Plan: [TODO.md](TODO.md). Documentation map:'), 'tracking file TODO.md')
    assert has(changed('All other names are the property of their respective owners.', ''), 'footnote')
    assert has(changed('## FAQ\n', '## FAQ\n\nWho is right?\n'), 'not "Who is right?"')
    assert has(changed('docker build -t mia:local .\n', 'docker build -t mia:local .' + ' ' * 60 + '\n'),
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



# --- P25.23: which sources can be connected in this version ------------------------------------------------

def _src(sid, name, category='ads', verification='docs', connectable=True):
    return {'id': sid, 'module': sid, 'name': name, 'category': category, 'verification': verification,
            'connectable': connectable}


STUB = [_src('google_ads', 'Google Ads', verification='account'), _src('meta_ads', 'Meta Ads', connectable=False),
        _src('adapty', 'Adapty', category='revenue', connectable=False), _src('admob', 'AdMob', 'ad_revenue')]


def test_the_lists_follow_the_schedulable_mark():
    """Meta Ads, TikTok Ads, Adapty and the BigQuery bridge are marked `schedulable = False` (P14.08); the rest
    of the 16 connect today: 7 checked on a real account, 5 against the documentation."""
    srcs = source_status.data_sources(REPO)
    assert {s['id'] for s in srcs if not s['connectable']} == {'meta_ads', 'tiktok_ads', 'adapty', 'bigquery_bridge'}
    counts = rt.connector_counts(REPO)
    assert (counts['connectable'], counts['connectable-account'], counts['connectable-docs'],
            counts['not-connectable']) == (12, 7, 5, 4), counts
    for kind, key in (('sources-connectable', 'connectable'), ('sources-connectable-account', 'connectable-account'),
                      ('sources-connectable-docs', 'connectable-docs'), ('sources-not-connectable', 'not-connectable')):
        claim = {'page': 'README.md', 'values': [str(counts[key])], 'source': f'count:{kind}'}
        assert doc_claims.source_problems(REPO, claim) == [], kind
        assert doc_claims.source_problems(REPO, dict(claim, values=[str(counts[key] + 1)])), kind


def test_flipping_a_connectors_schedulable_mark_changes_the_lists():
    import shutil
    import tempfile
    root = tempfile.mkdtemp(prefix='p2523-', dir=os.environ.get('TMPDIR'))
    try:
        base = os.path.join(REPO, source_status.CONNECTORS_DIR)
        os.makedirs(os.path.join(root, source_status.CONNECTORS_DIR))
        shutil.copy(os.path.join(REPO, source_status.REGISTRY), os.path.join(root, source_status.REGISTRY))
        for mod in os.listdir(base):
            if os.path.isfile(os.path.join(base, mod, 'connector.yaml')):
                os.makedirs(os.path.join(root, source_status.CONNECTORS_DIR, mod))
                for f in os.listdir(os.path.join(base, mod)):
                    if f.endswith(('.py', '.yaml')):
                        shutil.copy(os.path.join(base, mod, f), os.path.join(root, source_status.CONNECTORS_DIR, mod))
        assert 'tiktok_ads' in source_status.not_connectable_ids(root)
        path = os.path.join(root, source_status.CONNECTORS_DIR, 'tiktok_ads', 'connector.py')
        text = open(path, encoding='utf-8').read()
        assert '    schedulable: bool = False\n' in text
        open(path, 'w', encoding='utf-8').write(text.replace('    schedulable: bool = False\n', '', 1))
        assert 'tiktok_ads' not in source_status.not_connectable_ids(root)
        assert rt.connector_counts(root)['connectable'] == rt.connector_counts(REPO)['connectable'] + 1
        flipped = source_status.data_sources(root)
        assert has(rt.status_source_problems(readme(), flipped), '"13 of 16 sources can be connected today"')
        assert has(rt.connect_list_problems(readme(), flipped), '"TikTok Ads" can be connected today')
        assert has(rt.writes_source_problems(readme(), flipped), 'must name TikTok Ads')
        path = os.path.join(root, source_status.CONNECTORS_DIR, 'revenuecat', 'connector.py')
        text = open(path, encoding='utf-8').read()
        cls = re.search(r'^class (RevenueCatConnector)\b[^\n]*:\n', text, flags=re.M)
        assert cls, 'RevenueCatConnector not found'
        open(path, 'w', encoding='utf-8').write(text.replace(cls.group(0), cls.group(0) + '    schedulable = False\n', 1))
        assert 'revenuecat' in source_status.not_connectable_ids(root)
    finally:
        shutil.rmtree(root)


def test_the_status_line_counts_the_sources_that_connect_today():
    assert rt.status_source_problems(readme(), source_status.data_sources(REPO)) == []
    old = '**Status: pre-release.** 3 of 4 sources can be connected today; Adapty cannot be connected yet.'
    found = rt.status_source_problems(old, STUB)
    assert has(found, '"2 of 4 sources can be connected today"') and has(found, 'must name Meta Ads'), found
    good = '**Status: pre-release.** 2 of 4 sources can be connected today; Meta Ads and Adapty cannot yet.'
    assert rt.status_source_problems(good, STUB) == []


def test_a_listed_source_that_cannot_connect_needs_the_mark():
    assert rt.connect_list_problems(readme(), source_status.data_sources(REPO)) == []
    mark = source_status.NOT_YET
    sec = ('## What does it connect to?\n\n- **Ads:** Google Ads, Meta Ads\n- **Revenue:** Adapty ' + mark +
           '\n- **Ad revenue:** AdMob ' + mark + '\n\n## Next\n')
    found = rt.connect_list_problems(sec, STUB)
    assert has(found, '"Meta Ads" in the source list lacks') and has(found, '"AdMob" can be connected today')
    assert not has(found, '"Adapty"'), found
    assert has(rt.connect_list_problems(sec.replace(', Meta Ads', ''), STUB), 'does not name Meta Ads')


def test_the_ad_change_section_names_only_what_connects_outside_the_demo():
    assert rt.writes_source_problems(readme(), source_status.data_sources(REPO)) == []
    sec = ('## Can my agent change my ads?\n\nYour agent can propose a pause on Google Ads or Meta Ads. '
           'The demo shows Meta Ads on a sandbox where nothing is sent.\n\n## Next\n')
    assert has(rt.writes_source_problems(sec, STUB), 'names Meta Ads outside the demo sentence')
    ok = sec.replace('Google Ads or Meta Ads', 'Google Ads')
    assert rt.writes_source_problems(ok, STUB) == []
    assert has(rt.writes_source_problems(ok.replace('on Google Ads', 'on a platform'), STUB), 'must name Google Ads')


def test_every_listed_page_says_which_sources_cannot_connect():
    claims = doc_claims.load(REPO)
    pages = claims['source_lists']['pages']
    for page in ('README.md', 'docs/connectors/README.md', 'docs/quickstart.md', 'docs/questions.md', 'docs/faq.md',
                 'docs/alternatives.md', 'site/src/content/docs/index.mdx', 'site/src/content/docs/compare.md',
                 'site/public/llms.txt', 'docs/product/launch-kit.md', 'site/src/content/docs/writes.md'):
        assert page in pages, page
    assert rt.source_list_problems(REPO, claims) == []
    found = rt.line_source_problems('x.md', 'Connect Meta Ads, Google Ads.\nAdapty (not connectable yet).\n', STUB)
    assert found == ['x.md:1: names Meta Ads without saying it cannot be connected in this version '
                     f'(e.g. "{source_status.NOT_YET}", P25.23)'], found
    assert rt.line_source_problems('x.md', 'Meta Ads publishes its own MCP server. ' + rt.EXEMPT, STUB) == []
    found = rt.line_source_problems('README.md', changed_text('Licence, the demo data', 'Meta Ads, the demo data'), STUB)
    assert has(found, 'names Meta Ads without saying'), found
    # the Trademarks section names vendors, not sources
    assert rt.line_source_problems('README.md', readme() + '\nAdapty is a trademark.\n', STUB) == []


def test_the_soon_flags_of_the_grid_and_the_hero_follow_the_registry():
    import json
    srcs = source_status.data_sources(REPO)
    assert rt.media_source_problems(REPO, srcs) == []
    flipped = [dict(s, connectable=True) if s['id'] == 'adapty' else s for s in srcs]
    found = rt.media_source_problems(REPO, flipped)
    assert has(found, 'source-grid.json') and has(found, 'hero.json: soon_ids'), found
    hero = json.load(open(os.path.join(REPO, rt.HERO), encoding='utf-8'))
    assert sorted(hero['soon_ids']) == sorted(source_status.not_connectable_ids(REPO))


def test_a_still_caption_sentence_needs_its_claim():
    """P25.34 (ADR-0061): every sentence of the caption under a recording shown as a still, but its Watch link,
    is the text of a README claim; the REC-4 caption says TikTok Ads cannot be connected."""
    claims = doc_claims.load(REPO)
    text = readme()
    rec4 = 'TikTok Ads cannot be connected in this version.'
    assert rec4 in text and 'nothing was sent to TikTok.' in text
    assert rt.still_caption_problems(text, claims) == []
    without = dict(claims, claims=[c for c in claims['claims'] if rec4 not in (c.get('text') or [])])
    assert len(without['claims']) < len(claims['claims'])
    assert has(rt.still_caption_problems(text, without), rec4), rt.still_caption_problems(text, without)
    cut = changed(rec4, 'TikTok Ads cannot be connected today.')
    assert has(cut, 'TikTok Ads cannot be connected today.') and has(cut, 'no README claim'), cut
    # the sentence names TikTok Ads, a source that cannot be connected, and says so: no writes-section problem
    assert rt.writes_source_problems(text, source_status.data_sources(REPO)) == []


def test_text_claims():
    """P25.24: a claim may hold exact page text (`text`) and the source fragment that backs it (`evidence`)."""
    import tempfile
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, 'docs'))
        with open(os.path.join(root, 'docs', 'platforms.md'), 'w', encoding='utf-8') as f:
            f.write('# Platforms\n\nThe image is built\n  and tested on Linux.\nmacOS is not tested.\n')
        page = ('# Page\n\nMIA is **tested on Linux**; see the\n[platform notes](docs/platforms.md) before'
                ' you `docker build`.\n')
        sentence = 'MIA is tested on Linux; see the [platform notes] before you `docker build`.'
        claim = {'page': 'p.md', 'text': [sentence], 'evidence': ['built and tested on Linux.'],
                 'source': 'file:docs/platforms.md:3-4'}

        def run(c, text=page):
            return doc_claims.check(root, ['p.md'], {'claims': [c]}, {'p.md': text})

        # on the page (across a line break, with bold and a link) and backed by the file range: passes
        assert run(claim) == [], run(claim)
        # text missing from the page: a stale claim
        found = run(claim, page.replace('tested on Linux', 'tested on Windows'))
        assert has(found, "claimed text 'MIA is tested on Linux") and has(found, 'stale claim'), found
        # evidence missing from the source (outside the line range): fails
        found = run(dict(claim, evidence=['macOS is not tested.']))
        assert has(found, "evidence 'macOS is not tested.' is not in docs/platforms.md:3-4"), found
        # without evidence the text is its own evidence: the page sentence is not in the file
        assert has(run(dict(claim, evidence=None)), 'is not in docs/platforms.md:3-4'), run(dict(claim, evidence=None))
        own = {'page': 'p.md', 'text': ['tested on Linux'], 'source': 'file:docs/platforms.md'}
        assert run(own) == [], run(own)
        # a constant or count source cannot back a text
        for source in ('constant:backend/mia/memory/budget.py:MAX_BRIEF_BYTES', 'count:sources'):
            found = run(dict(claim, source=source))
            assert has(found, 'a text claim needs a file, test or recording source'), (source, found)
        # a number inside a claimed text still needs a values entry
        numbered = page.replace('MIA is', 'MIA, with 116 tests, is')
        c116 = dict(claim, text=[sentence.replace('MIA is', 'MIA, with 116 tests, is')], evidence=['tested on Linux'])
        found = run(c116, numbered)
        assert has(found, 'the number 116 has no claims entry'), found
        assert has(found, "claimed text 'MIA, with 116 tests, is tested on Linux") and has(found, 'values'), found
        with open(os.path.join(root, 'docs', 'platforms.md'), 'a', encoding='utf-8') as f:
            f.write('116 tests\n')
        assert run(dict(c116, values=['116'], source='file:docs/platforms.md'), numbered) == []
        # a recording source: the evidence must be in its transcript
        rec = dict(claim, source='recording:REC-404')
        assert has(run(rec), 'has no recording REC-404'), run(rec)


def test_the_requirements_say_what_was_tested_and_what_each_source_needs():
    """P25.26: the Install requirements say tested Linux, untested macOS/WSL2 and the measured build time, backed
    by docs/operations/deployment.md; one line says each source needs its own credential and links the catalog."""
    text = readme()
    install = rt._section(text, 'Install').split('\n### ', 1)[0]
    flat = rt._flat(install)
    for needle in ('Tested on Linux', 'macOS with Docker Desktop or OrbStack', 'Windows with WSL2', 'not tested yet',
                   'Each source needs its own credential', '(docs/connectors/README.md)'):
        assert needle in flat, f'the Install requirements lack {needle!r}'
    assert rt.problems(REPO) == []
    # the old wording that lists macOS and WSL2 as supported fails
    found = changed('Tested on Linux; macOS with Docker Desktop or OrbStack and Windows with WSL2 are not tested yet.',
                    'Runs on Linux, macOS with Docker Desktop or OrbStack and Windows with WSL2.')
    assert has(found, 'Tested on Linux'), found
    # a text claim that points at a deployment.md line without "Not tested yet" fails
    claims = doc_claims.load(REPO)
    mine = [c for c in claims['claims'] if c.get('page') == rt.README
            and any('Tested on Linux' in t for t in c.get('text') or [])]
    assert len(mine) == 1 and mine[0]['source'].startswith('file:docs/operations/deployment.md'), mine
    assert rt.requirements_problems(text, claims) == []
    wrong = dict(mine[0], evidence=['Minimum hardware'])
    other = dict(claims, claims=[wrong if c is mine[0] else c for c in claims['claims']])
    assert has(rt.requirements_problems(text, other), 'Not tested yet'), rt.requirements_problems(text, other)
    moved = dict(mine[0], source='file:docs/operations/deployment.md:1')
    assert has(doc_claims.source_problems(REPO, moved), 'Not tested yet'), doc_claims.source_problems(REPO, moved)
    # a README naming the raw 116 s without a claim fails
    found = changed('took under 2 minutes', 'took 116 seconds')
    assert has(found, 'the number 116 has no claims entry'), found
    # the credentials line must link the source catalog
    found = changed('What each source needs: [source catalog](docs/connectors/README.md).', 'What each source needs.')
    assert has(found, 'Each source needs its own credential'), found


def changed_text(old, new):
    text = readme()
    assert old in text, old
    return text.replace(old, new, 1)


# --- P25.27: the ad-change promise states its Docker condition and the engine's re-authentication rule -----

def test_the_reauthentication_sentence_is_the_engines():
    """The sentence comes from REAUTH_RULES and reauthentication_sentence() of guardrails.py, read without
    importing the backend, and the panel's review-page test pins the same words."""
    sentence = rt.reauthentication_sentence(REPO)
    assert sentence.startswith('MIA asks for your password again') and 'adding countries' in sentence, sentence
    panel = open(os.path.join(REPO, 'panel/src/review/review-page.test.tsx'), encoding='utf-8').read()
    assert sentence in ' '.join(panel.split()), 'the panel review-page test no longer pins the engine sentence'


def test_the_approval_paragraph_carries_its_condition():
    text = readme()
    sentence = rt.reauthentication_sentence(REPO)
    assert rt.approval_problems(text, sentence) == []
    found = changed('Only after you approve that one change, as long as your agent\'s shell cannot run `docker` on '
                    'the MIA host.', 'Only after you approve that one change.')
    assert has(found, 'cannot run `docker` on the MIA host'), found
    assert has(rt.approval_problems(text.replace('(docs/security/threat-model.md#trust-boundary)).\n\n<picture>',
                                                 '(docs/security/threat-model.md)).\n\n<picture>', 1), sentence),
               'link the trust boundary')
    # a change to REAUTH_RULES turns the gate red: the README no longer holds the engine's sentence
    other = sentence.replace('adding countries', 'adding countries, a new keyword')
    assert has(rt.approval_problems(text, other), 'the engine\'s re-authentication sentence')
    assert has(changed('MIA asks for your password again, and', 'MIA asks with your password again, and'),
               're-authentication sentence')
    assert has(rt.approval_problems(text + '\nAfter you approve with your password, done.\n', sentence),
               '"with your password"')
    assert has(changed('Only after you approve that one change', 'After you agree'), 'no paragraph')


def test_the_trust_paragraph_names_both_fixes():
    assert rt.trust_problems(readme()) == []
    assert has(changed('give the agent a scoped token, and keep its shell from reaching the Docker socket of the MIA '
                       'host', 'give the agent a scoped token'), 'Docker socket')
    assert has(changed('give the agent a scoped token, and keep', 'give the agent a token, and keep'), 'scoped token')


def test_the_ad_section_says_the_helper_never_gets_the_permission():
    # P25.37 moved the step-3 sentence into "Can my agent change my ads?"; the claim of tokens.py still backs it
    found = changed('the `agent-header` helper never gets that permission', 'the helper can get it later')
    assert has(found, 'never gets that permission'), found  # the claim of tokens.py turns stale


# --- P25.37: the ad-change section names the permission steps; step 3 holds no count without a source -------

def test_the_ad_section_names_the_permission_steps():
    text = readme()
    assert rt.ad_permission_problems(text) == []
    for word in ('Suggest ad changes', 'Allow ad account changes', 'agent-header'):
        sec = rt._section(text, rt.WRITES_SECTION)
        broken = text.replace(sec, sec.replace(word, 'something'), 1)
        assert has(rt.ad_permission_problems(broken), f'"{word}"'), word
    # the words only in another section do not count
    sec = rt._section(text, rt.WRITES_SECTION)
    stripped = text.replace(sec, '\nOnly after you approve.\n', 1) + '\nSuggest ad changes, Allow ad account changes, agent-header\n'
    assert len(rt.ad_permission_problems(stripped)) == 3


def test_step_three_holds_no_count_of_human_actions():
    text = readme()
    assert rt.ask_count_problems(text) == []
    bad = text.replace('### 3. Ask\n\n', '### 3. Ask\n\nYou do three things an agent should not.\n\n', 1)
    assert has(rt.ask_count_problems(bad), 'three things'), rt.ask_count_problems(bad)
    assert has(problems_of(bad), 'three things')
    assert has(rt.ask_count_problems(text.replace('### 3. Ask\n\n', '### 3. Ask\n\nThree Things first.\n\n', 1)),
               '"Three Things"')
    # the key backup only with its condition: a compose user brings their own key and never gets one
    assert has(rt.ask_count_problems(text.replace(' when MIA made the key', '', 1)), 'key backup'), 'no condition'


# --- P25.28: the client lines say what was run and what was only generated; the growth lead's HTTPS path ------

def test_the_client_lines_say_what_was_run():
    text = readme()
    claims = doc_claims.load(REPO)
    assert rt.client_claim_problems(text, claims) == [], rt.client_claim_problems(text, claims)
    # a generated-only client named in Install with no paragraph that says no model has called MIA's tools
    found = changed('get generated lines only: no model has called MIA\'s tools through them yet', 'work')
    assert has(found, 'no model has called'), found
    # Claude Code named as a client without a version claimed from a recording
    mine = [c for c in claims['claims'] if not (c.get('page') == rt.README
                                                 and c.get('source', '').startswith('recording:')
                                                 and '2.1.354' in c.get('values', []))]
    other = dict(claims, claims=mine)
    assert has(rt.client_claim_problems(text, other), 'Claude Code'), rt.client_claim_problems(text, other)
    assert 'Claude Code 2.1.354 ran' in text
    no_version = text.replace('Claude Code 2.1.354 ran', 'Claude Code ran', 1)
    assert has(rt.client_claim_problems(no_version, claims), 'Claude Code')
    # the growth-lead sentence of "Who is it for?" says HTTPS and a read-only token
    assert has(changed('puts MIA on HTTPS and gives them a read-only token', 'sets MIA up'), 'growth lead')
    assert has(changed('gives them a read-only token', 'gives them a token'), 'read-only token')


# --- P25.29: the alternatives rows name their products and link their section; vendor MCP and build it yourself --

def test_the_alternatives_rows_name_products_and_link_their_section():
    text = readme()
    alt = rt.read(REPO, rt.ALTERNATIVES)
    assert rt.alternatives_problems(text, alt) == [], rt.alternatives_problems(text, alt)
    # a row with a bare category (no products, no link) fails
    found = changed('| [Hosted marketing-data MCPs](docs/alternatives.md#hosted-marketing-data-platforms) '
                    '(Supermetrics, Windsor.ai, Coupler.io) |', '| Hosted marketing-data MCPs |')
    assert has(found, 'Hosted marketing-data MCPs') and has(found, 'names no product'), found
    assert has(found, 'links no section'), found
    # one product only, where the row of docs/alternatives.md names several
    found = changed('(Seametric, HeyMetra, Ertori)', '(Seametric)')
    assert has(found, 'names 1 product'), found
    # a product that is not in the same row of docs/alternatives.md
    found = changed('(Google Ads, Meta, RevenueCat)', '(Google Ads, Meta, Supermetrics)')
    assert has(found, "'Supermetrics' is not in the same row"), found
    # a link to an anchor that is no heading of docs/alternatives.md
    found = changed('docs/alternatives.md#posthog-data-warehouse', 'docs/alternatives.md#posthog')
    assert has(found, 'links #posthog, which is no heading'), found
    # the vendor-MCP advice and the build-it-yourself link are required
    found = changed("If you ask one question about one source, use that vendor's own MCP server.", 'See below.')
    assert has(found, 'vendor-MCP sentence'), found
    found = changed('(docs/alternatives.md#build-it-yourself)', '(docs/alternatives.md)')
    assert has(found, 'build-it-yourself'), found


# --- P25.32: the hero links REC-1 and REC-2 apart; the caption states the pinned demo end ---------------------

def use_case():
    return open(os.path.join(REPO, rt.USE_CASE), encoding='utf-8').read()


def test_the_hero_links_rec1_short_and_rec2_long():
    text, page = readme(), use_case()
    assert rt.hero_link_problems(text, page) == [], rt.hero_link_problems(text, page)
    assert rt.HERO_SHORT == 'docs/use-cases/why-revenue-dropped.md#the-short-session-rec-1'
    assert rt.HERO_LONG == 'docs/use-cases/why-revenue-dropped.md#the-longer-investigation-rec-2'
    # the hero's own <a href> points at the page, not at its REC-1 section
    bad = text.replace(f'<a href="{rt.HERO_SHORT}">', f'<a href="{rt.USE_CASE}">', 1)
    assert has(rt.hero_link_problems(bad, page), 'the hero links'), rt.hero_link_problems(bad, page)
    # the caption's links swapped
    swapped = text.replace(f']({rt.HERO_SHORT}) this picture', ']({X}) this picture', 1) \
        .replace(f']({rt.HERO_LONG}) of the same', f']({rt.HERO_SHORT}) of the same', 1) \
        .replace(']({X}) this picture', f']({rt.HERO_LONG}) this picture', 1)
    found = rt.hero_link_problems(swapped, page)
    assert has(found, "caption's first link") and has(found, "caption's second link"), found
    # an anchor the page does not have
    found = rt.hero_link_problems(text, page.replace('## The short session (REC-1)', '## The short one'))
    assert has(found, 'no heading #the-short-session-rec-1'), found
    found = rt.hero_link_problems(text, page.replace('## The longer investigation (REC-2)', '## The session'))
    assert has(found, 'no heading #the-longer-investigation-rec-2'), found
    # the whole gate runs the check
    assert has(changed(f'<a href="{rt.HERO_SHORT}">', f'<a href="{rt.USE_CASE}">'), 'the hero links')


def test_the_caption_states_the_pin_equal_to_the_hero_transcript():
    rec1 = json.load(open(os.path.join(REPO, 'docs/assets/recordings/REC-1.json'), encoding='utf-8'))
    end = rec1['demo']['end']
    assert rt.hero_pin(REPO) == end
    caption = rt.hero_caption(readme())
    assert end in caption and f'`mia demo --end {end}`' in caption, caption
    assert rt.pin_problems(readme(), end) == []
    # REC-1.json pinned to another end: the caption no longer matches it
    found = rt.pin_problems(readme(), '2026-08-31')
    assert has(found, '2026-08-31') and has(found, 'mia demo --end 2026-08-31'), found
    # a caption without the command
    found = rt.pin_problems(readme().replace(f' (`mia demo --end {end}`)', '', 1), end)
    assert has(found, f'mia demo --end {end}'), found
    # the caption never says the J-24 phrase
    assert rt.DEMO_PHRASE.rstrip('.') not in caption


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except (AssertionError, OSError, KeyError, StopIteration) as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e!r}')
    sys.exit(1 if failed else 0)
