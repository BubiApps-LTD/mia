#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Open one GitHub issue per maintenance item of a connector-health report (R-01, P12.02).

`mia dev live-check` lists every API version whose shutdown is 60 days away or closer under `maintenance`,
each with a stable `key` (`mia-maintenance:<connector>:<version>:<shutdown>`). This script looks for an
issue (open or closed) whose body carries the key and creates one only when none exists, at most `--limit`
per run. It only creates issues: it never edits, comments on or closes one.

Usage: open_maintenance.py REPORT.json [--repo OWNER/NAME] [--gh gh] [--limit 5] [--dry-run]
Exit: 0 done · 1 the report or gh failed.
"""
import argparse
import json
import subprocess
import sys

MARKER = 'mia-maintenance'
FORMAT = 'mia-connector-health'


def gh_json(gh, args):
    out = subprocess.run([gh, *args], check=True, capture_output=True, text=True).stdout
    return json.loads(out or '[]')


def existing_keys(gh, repo):
    issues = gh_json(gh, ['issue', 'list', '--repo', repo, '--state', 'all', '--limit', '500',
                          '--search', f'{MARKER} in:body', '--json', 'number,title,body'])
    found = {}
    for issue in issues:
        for line in (issue.get('body') or '').splitlines():
            line = line.strip().strip('`')
            if line.startswith(f'{MARKER}:'):
                found[line] = issue
    return found


def body_of(item):
    return '\n'.join([
        f"The connector-health live check found that **{item['api']} {item['version']}** used by the "
        f"`{item['connector']}` connector shuts down on **{item['shutdown']}** ({item['days_left']} days left).",
        '',
        f"Vendor notice: {item['source']}",
        '',
        'Steps (T-08, R-01):',
        f"1. Move the `API_VERSION` constant of `backend/mia/connectors/{item['connector']}/` to the new version.",
        '2. Update the entry in `docs/deprecations.yaml` and the connector doc in the same PR.',
        '3. Re-record the fixtures (`mia dev record`) and run `connector:contract` and `mia dev live-check`.',
        '',
        f"`{item['key']}`",
    ])


def main(argv=None):
    ap = argparse.ArgumentParser(description='open maintenance issues for a connector-health report')
    ap.add_argument('report')
    ap.add_argument('--repo', default='BubiApps-LTD/mia')
    ap.add_argument('--gh', default='gh')
    ap.add_argument('--limit', type=int, default=5)
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args(argv)
    try:
        with open(a.report, encoding='utf-8') as f:
            report = json.load(f)
    except (OSError, ValueError) as e:
        print(f'open_maintenance: cannot read {a.report}: {e}', file=sys.stderr)
        return 1
    if report.get('format') != FORMAT:
        print(f'open_maintenance: {a.report} is not a {FORMAT} report', file=sys.stderr)
        return 1
    items = report.get('maintenance') or []
    if not items:
        print('no maintenance items')
        return 0
    try:
        known = existing_keys(a.gh, a.repo)
        created = 0
        for item in items:
            if item['key'] in known:
                issue = known[item['key']]
                print(f"exists #{issue['number']}: {issue['title']}")
                continue
            if created >= a.limit:
                print(f"skipped (limit {a.limit}): {item['title']}")
                continue
            if a.dry_run:
                print(f"would create: {item['title']}")
            else:
                url = subprocess.run(
                    [a.gh, 'issue', 'create', '--repo', a.repo, '--title', item['title'], '--body', body_of(item)],
                    check=True, capture_output=True, text=True).stdout.strip()
                print(f"created {url}: {item['title']}")
            created += 1
    except (OSError, subprocess.CalledProcessError, ValueError) as e:
        detail = getattr(e, 'stderr', '') or str(e)
        print(f'open_maintenance: gh failed: {detail.strip()}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
