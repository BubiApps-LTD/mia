#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for the P0.11 static gates: catalog:check, instructions:lint, deprecations:check and
deps:check. Each gate must pass the clean case and catch every deliberate violation. Run: python3 this file"""
import datetime as dt
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_check  # noqa: E402
import deprecations_check  # noqa: E402
import deps_check  # noqa: E402
import instructions_lint  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '../..'))


def write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(text)


MODEL = """-- grain: one row per campaign x source_date
-- keys: campaign_id, source_date
WITH daily AS (
  SELECT campaign_id, source_date, sum(spend_micros) AS spend_micros, count(*) AS n
  FROM raw.meta_insights GROUP BY ALL
)
SELECT DISTINCT d.campaign_id, d.source_date, d.spend_micros / 1000000 AS spend, 'USD' AS "currency"
FROM daily AS d
UNION ALL
SELECT campaign_id, source_date, 0, 'USD' FROM raw.empty_scope
"""
CATALOG = """table: core.ad_spend
description: Daily spend per campaign.
grain: One row per campaign x source_date
keys: [campaign_id, source_date]
columns:
  - {name: campaign_id, description: Source campaign id}
  - {name: source_date, description: Source-local date}
  - {name: spend, description: Spend in currency units, unit: currency}
  - {name: currency, description: ISO 4217 code}
"""


def test_catalog(root):
    write(root, 'warehouse/sql/core/ad_spend.sql', MODEL)
    write(root, 'warehouse/catalog/core/ad_spend.yaml', CATALOG)
    write(root, 'warehouse/sql/staging/tmp.sql', '-- grain: x\n-- keys: a\nSELECT a FROM raw.t\n')
    assert catalog_check.check(root) == [], catalog_check.check(root)

    def fails(rel, text, needle):
        old = open(os.path.join(root, rel), encoding='utf-8').read()
        write(root, rel, text)
        hits = catalog_check.check(root)
        write(root, rel, old)
        assert any(needle in h for h in hits), (needle, hits)

    sql, cat = 'warehouse/sql/core/ad_spend.sql', 'warehouse/catalog/core/ad_spend.yaml'
    fails(sql, MODEL.replace("'USD' AS \"currency\"", "'USD' AS \"currency\", installs"),
          'core.ad_spend.installs is not documented')
    fails(cat, CATALOG + '  - {name: clicks, description: Clicks}\n', 'clicks is documented but')
    fails(sql, MODEL.replace('-- grain: one row per campaign x source_date\n', ''), '`-- grain:` is missing')
    fails(sql, MODEL.replace('-- keys: campaign_id, source_date', '-- keys: campaign_id'), 'keys')
    fails(sql, MODEL.replace('x source_date\n-- keys', 'x day\n-- keys'), 'grain `one row per campaign x day`')
    fails(sql, MODEL.replace('SELECT DISTINCT d.campaign_id,', 'SELECT DISTINCT d.*,'), 'SELECT * is not allowed')
    fails(sql, MODEL.replace("'USD' AS \"currency\"\n", "'USD' AS \"currency\", count(*)\n"), 'needs an `AS name`')
    fails(cat, CATALOG.replace('  - {name: currency, description: ISO 4217 code}\n', '  - {name: currency}\n'),
          'core.ad_spend.currency has no description')
    fails(cat, CATALOG.replace('keys: [campaign_id, source_date]', 'keys: [campaign_id, ad_id]'), '`ad_id`')
    fails(cat, CATALOG.replace('description: Daily spend per campaign.\n', ''), 'has no `description`')
    # P1.07: closed value sets of meta.columns and no unknown key (a typo must not fall back to a default)
    spend = '  - {name: spend, description: Spend in currency units, unit: currency}\n'
    fails(cat, CATALOG.replace(spend, spend[:-2] + ', additivity: summable}\n'), 'additivity `summable`')
    fails(cat, CATALOG.replace(spend, spend[:-2] + ', additivity: "overlaps_with:"}\n'), 'additivity `overlaps_with:`')
    fails(cat, CATALOG.replace(spend, spend[:-2] + ', pii_class: email}\n'), 'pii_class `email`')
    fails(cat, CATALOG.replace(spend, spend[:-2] + ', mcp_exposure: mask}\n'), 'mcp_exposure `mask`')
    fails(cat, CATALOG.replace(spend, spend[:-2] + ', pii-class: direct}\n'), 'unknown key `pii-class`')
    fails(cat, CATALOG.replace(spend, spend[:-2] + ', vendor_computed: "yes"}\n'), '`vendor_computed` must be')
    fails(cat, CATALOG + 'caveat: typo of pitfalls\n', 'unknown key `caveat`')
    # P14.22: a tagged pitfall names documented columns or is table-wide, never both or neither
    fails(cat, CATALOG + 'pitfalls: [{text: Restated., columns: [spendz]}]\n', 'column `spendz` is not a documented')
    fails(cat, CATALOG + 'pitfalls: [{text: Restated.}]\n', 'needs exactly one of `columns` or `always: true`')
    fails(cat, CATALOG + 'pitfalls: [{text: Restated., always: true, colums: [spend]}]\n', 'unknown key `colums`')
    # every pitfall is tagged: a plain text would be counted, never quoted, in sql_query's text footer
    fails(cat, CATALOG + 'pitfalls: [Spend restates for 28 days.]\n', 'pitfall 1 of core.ad_spend is not tagged')
    # P7.07: join recipes name documented keys only, never a formula or a fuzzy match
    recipe = 'join_recipes: ["core.ad_spend.{} = core.ad_spend.campaign_id"]\n'
    fails(cat, CATALOG + recipe.format('ad_id'), 'core.ad_spend.ad_id, which is not a documented column')
    fails(cat, CATALOG + 'join_recipes: ["core.ad_spend.spend / core.ad_spend.campaign_id"]\n', 'arithmetic')
    fails(cat, CATALOG + 'join_recipes: ["core.ad_spend.campaign_id LIKE link.x.y"]\n', 'fuzzy')
    fails(cat, CATALOG + 'join_recipes: ["core.ad_spend.campaign_id LIKE link.x.y"]\n', 'undocumented table link.x')
    # P15.16: a raw catalog file's recipe names its own raw view; a documented raw view's columns are checked
    raw = ('table: raw.rc__customers\ndescription: d\ngrain: g\nkeys: [customer_id]\nsources: []\n'
           'columns:\n  - {name: customer_id, description: c}\njoin_recipes: ["raw.rc__customers.%s = '
           'core.ad_spend.campaign_id"]\n')
    write(root, 'warehouse/catalog/raw/rc__customers.yaml', raw % 'customer_id')
    assert not [p for p in catalog_check.check(root) if 'rc__customers' in p], catalog_check.check(root)
    write(root, 'warehouse/catalog/raw/rc__customers.yaml', raw % 'user_key')
    hits = catalog_check.check(root)
    assert any('raw.rc__customers.user_key, which is not a documented column' in p for p in hits), hits
    os.remove(os.path.join(root, 'warehouse/catalog/raw/rc__customers.yaml'))
    ok = CATALOG.replace(spend, spend[:-2] + ', additivity: "overlaps_with:core.transactions", pii_class: none,'
                         ' mcp_exposure: show, vendor_computed: false}\n')
    # P14.17: a `<source>/<stream>` source is a declared connector stream, a demo stream or an internal input
    write(root, 'backend/mia/connectors/meta_ads/connector.yaml', 'id: meta_ads\nstreams:\n  - name: insights\n')
    fails(cat, CATALOG + 'sources: [meta_ads/insightz]\n', 'source `meta_ads/insightz` of core.ad_spend is no stream')
    fails(cat, CATALOG + 'sources: [connectorz/capabilities]\n', 'source `connectorz/capabilities`')
    write(root, cat, ok + 'sources: [meta_ads/insights]\npitfalls: [{text: Spend restates for 28 days, always: true},'
          ' {text: Spend is in account currency., columns: [spend]}, {text: Restated., always: true}]\n'
          + recipe.format('source_date'))
    assert catalog_check.check(root) == [], catalog_check.check(root)
    write(root, cat, CATALOG)
    write(root, 'warehouse/sql/link/claims.sql', '-- grain: claim\n-- keys: claim_id\nSELECT claim_id FROM raw.c\n')
    hits = catalog_check.check(root)
    assert hits == ['warehouse/sql/link/claims.sql: table link.claims is not documented in warehouse/catalog'], hits



PULLS_CATALOG = """table: meta.pulls
description: Pulls.
grain: one row per pull
keys: [pull_id]
columns:
  - {name: pull_id, description: The pull.}
  - {name: status, description: "written, unchanged or empty."}
  - {name: same_as, description: The pull holding the rows of an unchanged pull.}
"""
PULLED_CATALOG = """table: core.reviews
description: Reviews.
grain: one row per review
keys: [review_id]
columns:
  - {name: review_id, description: The review.}
  - {name: source_date, description: The day of the review in source_tz.}
  - {name: source_tz, description: The time zone of source_date.}
  - {name: pull_id, description: %s}
"""


def test_catalog_check_checks_column_aliases(root):
    """P15.17: an alias is a lower-case identifier, never a column of its table, never shared by two columns."""
    write(root, 'warehouse/sql/core/ad_spend.sql', MODEL)
    ok = CATALOG.replace('{name: source_date, description: Source-local date}',
                         '{name: source_date, aliases: [day, report_date], description: Source-local date}')
    write(root, 'warehouse/catalog/core/ad_spend.yaml', ok)
    assert catalog_check.check(root) == [], catalog_check.check(root)
    for text, needle in (
        (ok.replace('[day, report_date]', '[day, spend]'), 'alias `spend` of core.ad_spend.source_date is a column'),
        (ok.replace('{name: currency, description', '{name: currency, aliases: [day], description'),
         'alias `day` of core.ad_spend is declared by more than one column'),
        (ok.replace('[day, report_date]', '[Day]'), 'aliases must be a list of lower-case identifiers'),
    ):
        write(root, 'warehouse/catalog/core/ad_spend.yaml', text)
        hits = catalog_check.check(root)
        assert any(needle in h for h in hits), (needle, hits)


def test_catalog_check_requires_pull_id_lineage(root):
    """P14.23: core pull_id names the winning (often unchanged) pull, whose raw rows sit under meta.pulls.same_as;
    every core, hist and link catalog with a pull_id column states that and carries the shared raw recipe."""
    write(root, 'warehouse/catalog/meta/pulls.yaml', PULLS_CATALOG)
    cat = 'warehouse/catalog/core/reviews.yaml'
    write(root, cat, PULLED_CATALOG % 'The pull the row comes from.')
    hits = catalog_check.check(root)
    assert any('pull_id' in h and 'same_as' in h for h in hits), hits
    assert any('join recipe' in h and 'meta.pulls' in h for h in hits), hits
    good = PULLED_CATALOG % json.dumps(catalog_check.PULL_ID_DESCRIPTION) + 'join_recipes: [%s]\n' % ', '.join(
        json.dumps(r.replace('<table>', 'core.reviews')) for r in catalog_check.PULL_ID_RECIPES)
    write(root, cat, good)
    assert catalog_check.check(root) == [], catalog_check.check(root)
    # a table-specific first sentence may stay, as long as the lineage sentence follows
    write(root, cat, good.replace(json.dumps(catalog_check.PULL_ID_DESCRIPTION),
                                  json.dumps('The snapshot pull that first showed this version. '
                                             + catalog_check.PULL_ID_LINEAGE)))
    assert catalog_check.check(root) == [], catalog_check.check(root)

INSTRUCTIONS_OK = """# MIA

## What MIA is and is not
MIA is a data layer; it does not compute metrics. All computation is done by you. A human approves every
change. Start with `setup_status`; read `mia://guide/setup` or `mia://guide/tools`.

## How to start
Find the project with `project_resolve`, then `catalog_list` and `sql_query`.

## Provenance discipline
Name the tables and `meta.caveats`.

## Time and money
Currencies may be mixed; convert them yourself with `core.fx_rates` (`source_date`/`source_tz`).

## Restatement and maturity
Recent days can change.

## Attribution and capabilities
Check `meta.capabilities` for the question type (aggregate / per user / none).

## Matching problems
Show the reason in the data.

## Writes
Read the current state with `live_entity_get`, then call `actions_propose` with the rationale.

## Code
For a funnel question, inspect the code with `repo_search`/`repo_read` and compare day 7 with ga4 data.

## Limits
Aggregate in SQL.
"""


def test_instructions(root):
    write(root, instructions_lint.INSTRUCTIONS, INSTRUCTIONS_OK)
    write(root, instructions_lint.PROMPTS_DIR + '/growth_review.md',
          '# growth_review\n\nLook at `core.ad_spend` and `meta.caveats` before you draw a conclusion.\n')
    write(root, instructions_lint.PROMPTS_DIR + '/notes.py', 'x = 1\n')  # code is not prompt text
    write(root, instructions_lint.MEMORY_RULES, '# Project memory rules\n\nOne topic per note.\n')
    assert instructions_lint.targets(root) == [instructions_lint.INSTRUCTIONS,
                                               instructions_lint.PROMPTS_DIR + '/growth_review.md',
                                               instructions_lint.MEMORY_RULES]
    assert instructions_lint.check(root) == [], instructions_lint.check(root)
    bad = {
        'rule table': '| metric | action |',
        'threshold': ['Pause nothing below 1.2 here.', 'keep it near 30%', 'a 3x return', 'when cpi < 2',
                      'if spend exceeds $500', 'at least 7 days'],
        'decision': ['Pause the ad set when results look weak.', 'Turn it off.', 'Scale up the budget.',
                     'Increase bids for this keyword.'],
        'formula': ['ROAS = revenue / spend', 'revenue/installs', 'divide spend by installs',
                    'cost divided by clicks', 'LTV is calculated as revenue per user'],
    }
    for rule, lines in bad.items():
        for line in [lines] if isinstance(lines, str) else lines:
            write(root, instructions_lint.PROMPTS_DIR + '/adset_triage.md', f'# adset_triage\n{line}\n')
            hits = instructions_lint.check(root)
            assert len(hits) == 1 and f': {rule}:' in hits[0] and 'adset_triage.md:2' in hits[0], (line, hits)
    os.remove(os.path.join(root, instructions_lint.PROMPTS_DIR + '/adset_triage.md'))
    write(root, instructions_lint.INSTRUCTIONS, INSTRUCTIONS_OK + 'Read the catalog first. ' * 600)
    hits = instructions_lint.check(root)
    assert len(hits) == 2 and 'token budget' in hits[0] and 'character cap' in hits[1], hits
    # P16.17: a capped client keeps the rules: under 4,000 characters, first paragraph self-contained.
    write(root, instructions_lint.INSTRUCTIONS, INSTRUCTIONS_OK + 'Read the catalog first. ' * 160)
    hits = instructions_lint.check(root)
    assert len(hits) == 1 and 'character cap' in hits[0], hits
    write(root, instructions_lint.INSTRUCTIONS, INSTRUCTIONS_OK.replace(' read `mia://guide/setup` or', ' read'))
    hits = instructions_lint.check(root)
    assert len(hits) == 1 and "['mia://guide/setup']" in hits[0], hits
    write(root, instructions_lint.INSTRUCTIONS,
          INSTRUCTIONS_OK.replace('All computation is done by you.', 'All computation is done by you. ' * 16))
    hits = instructions_lint.check(root)
    assert len(hits) == 1 and 'first paragraph ends' in hits[0], hits
    # P21.05: the character cap is exact (3,999 pass, 4,000 fail, counted as characters, not bytes); the
    # first paragraph may end at character 512, not 513; it names `setup_status`.
    pad = INSTRUCTIONS_OK.rstrip('\n') + '\n'
    for size, ok in ((3999, True), (4000, False)):
        text = pad + 'é' * 10 + 'x' * (size - len(pad) - 11) + '\n'
        assert len(text) == size and len(text.encode('utf-8')) == size + 10
        write(root, instructions_lint.INSTRUCTIONS, text)
        hits = instructions_lint.check(root)
        assert (hits == []) is ok and (ok or 'character cap' in hits[0]), (size, hits)
    end, _ = instructions_lint.first_paragraph(INSTRUCTIONS_OK)
    for target, ok in ((512, True), (513, False)):
        filler = 'y' * (target - end - 1)
        grown = INSTRUCTIONS_OK.replace('All computation', filler + ' All computation', 1)
        assert instructions_lint.first_paragraph(grown)[0] == target
        write(root, instructions_lint.INSTRUCTIONS, grown)
        hits = instructions_lint.check(root)
        assert (hits == []) is ok and (ok or 'first paragraph ends' in hits[0]), (target, hits)
    write(root, instructions_lint.INSTRUCTIONS, INSTRUCTIONS_OK.replace('Start with `setup_status`; read', 'Read'))
    hits = instructions_lint.check(root)
    assert len(hits) == 1 and "['setup_status']" in hits[0], hits
    # P3.03: the ten headings, in order, are required.
    write(root, instructions_lint.INSTRUCTIONS, INSTRUCTIONS_OK.replace('## Writes', '## Changes'))
    hits = instructions_lint.check(root)
    assert len(hits) == 1 and 'ten headings' in hits[0], hits
    swapped = INSTRUCTIONS_OK.replace('## Code', '## TMP').replace('## Limits', '## Code').replace('## TMP', '## Limits')
    write(root, instructions_lint.INSTRUCTIONS, swapped)
    hits = instructions_lint.check(root)
    assert len(hits) == 1 and 'ten headings' in hits[0], hits
    # P3.03: the instruction file itself is required.
    os.remove(os.path.join(root, instructions_lint.INSTRUCTIONS))
    hits = instructions_lint.check(root)
    assert len(hits) == 1 and 'missing' in hits[0], hits


def test_deprecations(root):
    today = dt.date(2026, 10, 30)
    write(root, 'docs/deprecations.yaml', 'apis: []\n')
    write(root, 'backend/mia/connectors/base/client.py', 'API_VERSION = "framework"\n')
    assert deprecations_check.check(root, today) == ([], [])
    write(root, 'backend/mia/connectors/meta_ads/connector.py',
          'class MetaAds:\n    API_VERSION: str = "v24.0"\n')
    problems, _ = deprecations_check.check(root, today)
    assert problems == ["backend/mia/connectors/meta_ads: API_VERSION = 'v24.0' has no docs/deprecations.yaml entry"], \
        problems
    entry = ('apis:\n  - connector: meta_ads\n    api: Marketing API\n    version: {v}\n    owner: maintainer\n'
             '    checked: {c}\n    shutdown: {s}\n    source: https://developers.facebook.com/docs/graph-api/changelog\n')
    write(root, 'docs/deprecations.yaml', entry.format(v='v24.0', c='2026-10-30', s='null'))
    assert deprecations_check.check(root, today) == ([], [])
    write(root, 'docs/deprecations.yaml', entry.format(v='v24.0', c='2026-10-30', s='2026-12-01'))
    problems, warnings = deprecations_check.check(root, today)
    assert problems == [] and len(warnings) == 1 and '32 days' in warnings[0], (problems, warnings)
    for v, c, s, needle in (('v24.0', '2026-10-30', '2026-10-30', 'was shut down on 2026-10-30'),
                            ('v23.0', '2026-10-30', 'null', 'version v23.0 is not held'),
                            ('v24.0', '2026-11-02', 'null', 'is in the future'),
                            ('v24.0', 'soon', 'null', 'not a YYYY-MM-DD date')):
        write(root, 'docs/deprecations.yaml', entry.format(v=v, c=c, s=s))
        problems, _ = deprecations_check.check(root, today)
        assert any(needle in p for p in problems), (needle, problems)
    write(root, 'docs/deprecations.yaml', entry.format(v='v24.0', c='2026-10-30', s='null').replace(
        '    owner: maintainer\n', ''))
    problems, _ = deprecations_check.check(root, today)
    assert any('lacks owner' in p for p in problems), problems
    write(root, 'docs/deprecations.yaml', entry.format(v='v24.0', c='2026-10-30', s='null').replace(
        'meta_ads', 'tiktok_ads'))
    problems, _ = deprecations_check.check(root, today)
    assert any('tiktok_ads does not exist' in p for p in problems) and any('meta_ads' in p for p in problems), problems
    os.remove(os.path.join(root, 'docs/deprecations.yaml'))
    assert deprecations_check.check(root, today)[0] == ['docs/deprecations.yaml is missing (R-01)']


def test_deps_licenses(_root):
    ok = deps_check.license_ok
    for good in ('MIT', 'Apache-2.0', 'MPL-2.0', 'BSD-3-Clause OR GPL-2.0-only', '(MIT AND Zlib)', 'CC-BY-4.0',
                 'GPL-3.0-or-later WITH GCC-exception-3.1', 'MIT License', 'Apache 2.0', 'BSD 2-Clause License'):
        assert ok(good), good
    for bad in ('GPL-2.0-only', 'SSPL-1.0', 'BUSL-1.1', 'CC-BY-NC-4.0', 'UNLICENSED', 'Proprietary', '',
                'MIT AND SSPL-1.0', 'Elastic-2.0', 'MIT OR'):
        assert not ok(bad), bad
    pl = deps_check.python_license
    assert pl({'license_expression': 'Apache-2.0 OR BSD-2-Clause'}) == 'Apache-2.0 OR BSD-2-Clause'
    assert ok(pl({'license': 'Full license text\nline two', 'classifiers': [
        'License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)']}))
    assert ok(pl({'license': 'MIT License', 'classifiers': ['License :: OSI Approved :: Apache Software License']}))
    assert not ok(pl({'classifiers': ['License :: Other/Proprietary License']}))
    inv = [{'name': 'mia', 'version': '0', 'license_expression': 'AGPL-3.0-only'},
           {'name': 'good_pkg', 'version': '1', 'license_expression': 'MIT'},
           {'name': 'bad-pkg', 'version': '2', 'license': 'GPL-2.0-only'}]
    packages = {'a@1.0.0': {}, 'fsevents@2.3.3': {'os': ['darwin']}, 'b@2.0.0': {}, '@x/c@1.0.0': {}}
    problems, notes = deps_check.check_licenses(inv, {'good-pkg': '1', 'colorama': '0.4.6'},
                                                {'a@1.0.0': 'ISC', '@x/c@1.0.0': 'SSPL-1.0'}, ['fsevents@2.3.3',
                                                                                             'b@2.0.0'], packages)
    assert sorted(problems) == sorted([
        "python bad-pkg 2: license 'GPL-2.0-only' is not AGPL-3.0 compatible or not recognised",
        "npm @x/c@1.0.0: license 'SSPL-1.0' is not AGPL-3.0 compatible or not recognised",
        'npm b@2.0.0: in pnpm-lock.yaml but not installed (run pnpm install --frozen-lockfile)']), problems
    assert len(notes) == 2, notes


def test_deps_locks(root):
    write(root, 'backend/pyproject.toml', '[project]\nname = "mia"\n')
    assert deps_check.check_python_lock(root, run_uv=False) == ['backend/uv.lock is missing (T-06)']
    write(root, 'backend/uv.lock', 'version = 1\n')
    write(root, 'backend/poetry.lock', '')
    assert deps_check.check_python_lock(root, run_uv=False) == [
        'backend/poetry.lock: foreign lock file (uv.lock is the only Python lock)']
    pkg = {'packageManager': 'pnpm@10.20.0', 'dependencies': {'react': '^19.3.1'}, 'devDependencies': {}}
    write(root, 'panel/package.json', json.dumps(pkg))
    lock = ("lockfileVersion: '9.0'\nimporters:\n  .:\n    dependencies:\n      react:\n"
            "        specifier: ^19.3.1\n        version: 19.3.1\n")
    write(root, 'panel/pnpm-lock.yaml', lock)
    assert deps_check.check_pnpm_lock(root) == []
    pkg['dependencies']['clsx'] = '^2.1.1'
    pkg['packageManager'] = 'pnpm@latest'
    write(root, 'panel/package.json', json.dumps(pkg))
    write(root, 'panel/package-lock.json', '{}')
    hits = deps_check.check_pnpm_lock(root)
    assert len(hits) == 3 and any('dependencies.clsx' in h for h in hits) and any('packageManager' in h for h in hits) \
        and any('package-lock.json' in h for h in hits), hits
    write(root, 'Dockerfile', 'RUN pnpm install --frozen-lockfile\nRUN uv sync --frozen --no-dev\n')
    assert deps_check.check_dockerfile(root) == []
    write(root, 'Dockerfile', 'RUN pnpm install\nRUN uv sync --no-dev\nRUN pip install duckdb\n')
    assert len(deps_check.check_dockerfile(root)) == 3


def test_deps_versions(root):
    adr = deps_check.ADR
    write(root, adr, '# ADR-0003\n\n## Decision\nx\n\n## Approved versions\nText.\n\n- `duckdb`: `2.0.0`\n\n## Alternatives\n')
    assert deps_check.adr_versions(root) == {'duckdb': {'2.0.0'}}
    assert deps_check.check_versions(root, {'fastapi': '1'}, ['fastapi>=0.115']) == []
    assert deps_check.check_versions(root, {'duckdb': '2.0.0', 'mcp': '2.1.0'}, ['duckdb==2.0.0']) == []
    hits = deps_check.check_versions(root, {'duckdb': '2.0.1'}, ['duckdb>=2.0'])
    assert len(hits) == 2 and 'not approved' in hits[0] and 'pinned with ==' in hits[1], hits
    assert 'MCP Python SDK 2.x' in deps_check.check_versions(root, {'mcp': '1.9.0'}, [])[0]
    write(root, adr, '# ADR-0003\n\n## Decision\nx\n')
    assert 'no "Approved versions" entry' in deps_check.check_versions(root, {}, [])[0]
    # the real ADR carries the approved list
    assert deps_check.adr_versions(REPO).get('duckdb') == {'2.0.0'}
    assert deps_check.check_llm({'fastapi', 'langchain-core'}, {'react', '@anthropic-ai/sdk', 'ai'}) == [
        'backend/uv.lock: langchain-core is an LLM SDK (ADR-0007: no model in MIA)',
        'panel/pnpm-lock.yaml: @anthropic-ai/sdk is an LLM SDK (ADR-0007: no model in MIA)',
        'panel/pnpm-lock.yaml: ai is an LLM SDK (ADR-0007: no model in MIA)']


EVENT_CATALOG = """table: core.%s
description: Dated rows.
grain: %s
keys: [row_id]
columns:
  - {name: row_id, description: The row.}
%s"""


def test_catalog_check_requires_event_days(root):
    """P14.27 (V-03): every core catalog whose grain names an event, a day or a review documents source_date and
    source_tz; a source_date stated as a UTC day needs no source_tz; entity tables need neither."""
    day = '  - {name: source_date, description: The day of the row in source_tz.}\n'
    utc_day = '  - {name: source_date, description: The UTC day of occurred_at.}\n'
    tz = '  - {name: source_tz, description: The time zone of source_date.}\n'
    cases = {
        'one row per store review (its newest observation)': ('', 'core.store_reviews has no source_date'),
        'one row per revenue provider event': ('', 'core.revenue_events has no source_date'),
        'one row per app, source day and country': (day, 'core.daily_rows has no source_tz'),
    }
    for name, (grain, (columns, needle)) in zip(('store_reviews', 'revenue_events', 'daily_rows'), cases.items()):
        cat = 'warehouse/catalog/core/%s.yaml' % name
        write(root, cat, EVENT_CATALOG % (name, grain, columns))
        hits = catalog_check.check(root)
        assert any(needle in h for h in hits), (needle, hits)
        write(root, cat, EVENT_CATALOG % (name, grain, (utc_day if name == 'revenue_events' else day + tz)))
        assert catalog_check.check(root) == [], catalog_check.check(root)
    write(root, 'warehouse/catalog/core/customers.yaml',
          EVENT_CATALOG % ('customers', 'one row per provider customer', ''))
    assert catalog_check.check(root) == [], catalog_check.check(root)


def main():
    for test in (test_catalog, test_catalog_check_requires_pull_id_lineage, test_catalog_check_requires_event_days,
                 test_instructions, test_deprecations,
                 test_deps_licenses, test_deps_locks,
                 test_deps_versions):
        with tempfile.TemporaryDirectory() as root:
            test(root)
    print('static gate tests passed')


if __name__ == '__main__':
    main()
