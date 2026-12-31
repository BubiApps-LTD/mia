#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance test for P12.02 (R-01): the maintainer live-check routine in infra/routines/mia-connector-health.

routine.md is a valid routine for the owner's routines repo (HH:MM schedule, days, absolute workdir) and names
scripts that exist; run.sh runs the live check with the credential file loaded, writes the report, links
`latest`, keeps the newest reports and maps the exit codes; open_maintenance.py opens one issue per new
maintenance key (deduplicated against open and closed issues, limited, dry-run aware). `mia dev live-check`
itself is tested in backend/tests/unit/test_livecheck.py. Run: python3 this file"""
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
ROUTINE = os.path.join(REPO, 'infra/routines/mia-connector-health')
MAIN_CHECKOUT = '/home/mahir/Documents/mia'
TIME_RE = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
DAYS = {'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'}


def frontmatter():
    text = open(os.path.join(ROUTINE, 'routine.md'), encoding='utf-8').read()
    assert text.startswith('---\n'), 'routine.md has no frontmatter'
    head, body = text[4:].split('\n---\n', 1)
    return yaml.safe_load(head), body


def test_routine_md_is_a_valid_routine():
    meta, body = frontmatter()
    for key in ('title', 'schedule', 'enabled', 'workdir', 'provider', 'runtime_mode'):
        assert key in meta, f'routine.md lacks {key}'
    times = [t.strip() for t in str(meta['schedule']).split(',')]
    assert times and all(TIME_RE.match(t) for t in times), f'schedule must be HH:MM times: {meta["schedule"]}'
    days = [d.strip() for d in str(meta.get('days') or '').split(',') if d.strip()]
    assert all(d in DAYS for d in days), f'unknown days: {days}'
    assert meta['workdir'] == MAIN_CHECKOUT
    assert meta['enabled'] is True
    for needle in ('run.sh', 'open_maintenance.py', 'review_due', '60 days', 'Never write to an ad account'):
        assert needle in body, f'routine.md does not mention {needle!r}'
    for path in re.findall(r'`(/home/mahir/Documents/mia/[^`\s]+)`', body):
        local = os.path.join(REPO, os.path.relpath(path, MAIN_CHECKOUT))
        assert os.path.exists(local), f'routine.md names a missing file: {path}'


def test_scripts_parse():
    for name in ('run.sh', 'install.sh'):
        subprocess.run(['bash', '-n', os.path.join(ROUTINE, name)], check=True)
    path = os.path.join(ROUTINE, 'open_maintenance.py')
    compile(open(path, encoding='utf-8').read(), path, 'exec')


STUB = '''#!/usr/bin/env bash
# fake `mia dev live-check`: records its arguments and whether the credential was loaded
json= md=
while [ $# -gt 0 ]; do case "$1" in --json) json=$2; shift;; --markdown) md=$2; shift;; esac; shift; done
[ "${STUB_WRITE:-1}" = 1 ] || exit 3
python3 -c 'import json, os, sys; print(json.dumps({"format": "mia-connector-health", "loaded": "yes" if os.environ.get("MIA_FAKE_TOKEN") else "", "cwd": os.getcwd(), "env": {k: v for k, v in os.environ.items() if k.startswith("MIA_") and k.endswith(("_KEY", "_TOKEN", "_ID", "_IDS"))}}))' > "$json"
echo '# Connector health' > "$md"
exit "${STUB_EXIT:-0}"
'''


def run_sh(tmp, envtext='MIA_FAKE_TOKEN=canary-value\n', **env):
    stub = os.path.join(tmp, 'stub.sh')
    with open(stub, 'w', encoding='utf-8') as f:
        f.write(STUB)
    os.chmod(stub, 0o755)
    envfile = os.path.join(tmp, 'health.env')
    with open(envfile, 'w', encoding='utf-8') as f:
        f.write(envtext)
    full = {**os.environ, 'MIA_REPO': REPO, 'MIA_HEALTH_ENV': envfile, 'MIA_HEALTH_DIR': os.path.join(tmp, 'out'),
            'MIA_LIVE_CHECK': stub, **env}
    return subprocess.run(['bash', os.path.join(ROUTINE, 'run.sh')], env=full, capture_output=True, text=True,
                          cwd=tmp)


def test_run_sh_writes_the_report_and_maps_exit_codes():
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'out')
        os.makedirs(out)
        for day in ('2026-01-01', '2026-01-02', '2026-01-03'):
            for ext in ('json', 'md'):
                open(os.path.join(out, f'{day}.{ext}'), 'w').close()
        r = run_sh(tmp, MIA_HEALTH_KEEP='2')
        assert r.returncode == 0, r.stderr
        report = json.load(open(os.path.join(out, 'latest.json'), encoding='utf-8'))
        assert report['loaded'] == 'yes', 'the credential file was not loaded'
        assert report['cwd'] == REPO, 'the check must run from the MIA checkout (docs/deprecations.yaml)'
        assert 'canary-value' not in r.stdout + r.stderr
        assert os.path.islink(os.path.join(out, 'latest.md'))
        kept = sorted(f for f in os.listdir(out) if f.endswith('.json') and f != 'latest.json')
        assert len(kept) == 2 and '2026-01-01.json' not in kept, kept
        assert not os.path.exists(os.path.join(out, '2026-01-01.md'))
        assert run_sh(tmp, STUB_EXIT='1').returncode == 1, 'an unhealthy report must exit 1'
        assert run_sh(tmp, STUB_WRITE='0').returncode == 2, 'no report must exit 2'
        assert run_sh(tmp, MIA_REPO=os.path.join(tmp, 'nope')).returncode == 2


# Synthetic, not a real key. The header is split so the secret scanner's private-key rule does not match
# the source text; the assembled value is the same PEM shape at run time.
PEM = ('-----BEGIN ' + 'PRIVATE KEY-----\nMIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQg\n'
       'c2FtcGxlLWtleS1ub3QtcmVhbA==\n-----END ' + 'PRIVATE KEY-----')


def test_run_sh_reads_the_credential_file_as_data():
    # The Apple Ads key is the .p8 PEM text: pasted under its KEY= line, unquoted, or quoted over several
    # lines. The file is data: nothing in it runs, every value arrives whole, comments and blanks are skipped.
    envtext = (
        '# MIA live-check credentials\n'
        '# apple_ads\n'
        'MIA_APPLE_ADS_KEY_ID=ABC123 DEF\n'
        'MIA_APPLE_ADS_PRIVATE_KEY=\n' + PEM + '\n'
        '\n'
        'MIA_TIKTOK_ACCESS_TOKEN="' + PEM.replace('PRIVATE KEY', 'EC KEY') + '"\n'
        "MIA_FAKE_TOKEN='canary-value'\n"
        'export MIA_ADJUST_APP_IDS=a1,b2\r\n'
        'MIA_EVIL_ID=$(touch pwned)`touch pwned2`\n'
        'MIA_EMPTY_ID=\n'
    )
    with tempfile.TemporaryDirectory() as tmp:
        r = run_sh(tmp, envtext)
        assert r.returncode == 0, r.stderr
        assert 'command not found' not in r.stderr, r.stderr
        assert 'MIGHAgEA' not in r.stdout + r.stderr, 'key material must never be printed'
        report = json.load(open(os.path.join(tmp, 'out', 'latest.json'), encoding='utf-8'))
        got = report['env']
        assert report['loaded'] == 'yes'
        assert got['MIA_APPLE_ADS_PRIVATE_KEY'] == PEM
        assert got['MIA_APPLE_ADS_KEY_ID'] == 'ABC123 DEF'
        assert got['MIA_TIKTOK_ACCESS_TOKEN'] == PEM.replace('PRIVATE KEY', 'EC KEY')
        assert got['MIA_FAKE_TOKEN'] == 'canary-value'
        assert got['MIA_ADJUST_APP_IDS'] == 'a1,b2'
        assert got['MIA_EVIL_ID'] == '$(touch pwned)`touch pwned2`'
        assert got.get('MIA_EMPTY_ID', '') == ''
        for name in ('pwned', 'pwned2'):
            assert not os.path.exists(os.path.join(REPO, name)) and not os.path.exists(os.path.join(tmp, name))


def test_run_sh_closes_a_quote_before_trailing_space_or_comment():
    # P12.14: whitespace or a ` # note` after the closing quote ended the value there; before, the quote
    # read as open and swallowed the next lines, so later connectors were never exported.
    envtext = (
        'MIA_A_ID="abc" \n'
        'MIA_B_ID="def"   # the B app\n'
        "MIA_C_ID='ghi'\t# note with \"quotes\"\n"
        'MIA_D_ID="a # b"\n'
        'MIA_E_TOKEN="line1\n'
        'line2" # multi-line, then a comment\n'
        'MIA_F_ID="x"#y\n'
        'MIA_G_ID="say "hi""\n'
        'MIA_FAKE_TOKEN=canary-value\n'
    )
    with tempfile.TemporaryDirectory() as tmp:
        r = run_sh(tmp, envtext)
        assert r.returncode == 0, r.stderr
        got = json.load(open(os.path.join(tmp, 'out', 'latest.json'), encoding='utf-8'))['env']
        assert got['MIA_A_ID'] == 'abc'
        assert got['MIA_B_ID'] == 'def'
        assert got['MIA_C_ID'] == 'ghi'
        assert got['MIA_D_ID'] == 'a # b'
        assert got['MIA_E_TOKEN'] == 'line1\nline2'
        assert got['MIA_F_ID'] == 'x'
        assert got['MIA_G_ID'] == 'say "hi"'
        assert got['MIA_FAKE_TOKEN'] == 'canary-value', 'the lines after a closed quote must still load'


GH = '''#!/usr/bin/env python3
import json, os, sys
log = os.environ['GH_LOG']
with open(log, 'a') as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:3] == ['issue', 'list']:
    print(json.dumps([{"number": 7, "title": "old", "body": "text\\n`mia-maintenance:meta_ads:v3:2026-12-30`"}]))
elif sys.argv[1:3] == ['issue', 'create']:
    print("https://github.com/o/r/issues/8")
'''


def item(version, shutdown):
    return {'key': f'mia-maintenance:meta_ads:{version}:{shutdown}', 'connector': 'meta_ads', 'api': 'Marketing API',
            'version': version, 'shutdown': shutdown, 'days_left': 30, 'source': 'https://vendor.example/n',
            'title': f'Migrate meta_ads off Marketing API {version} before {shutdown}'}


def open_maintenance(tmp, report, *extra):
    gh = os.path.join(tmp, 'gh')
    with open(gh, 'w', encoding='utf-8') as f:
        f.write(GH)
    os.chmod(gh, 0o755)
    path = os.path.join(tmp, 'report.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(report, f)
    log = os.path.join(tmp, 'gh.log')
    if os.path.exists(log):
        os.remove(log)
    r = subprocess.run([sys.executable, os.path.join(ROUTINE, 'open_maintenance.py'), path, '--repo', 'o/r',
                        '--gh', gh, *extra], env={**os.environ, 'GH_LOG': log}, capture_output=True, text=True)
    calls = [json.loads(line) for line in open(log)] if os.path.exists(log) else []
    return r, calls


def test_open_maintenance_creates_only_new_keys():
    with tempfile.TemporaryDirectory() as tmp:
        report = {'format': 'mia-connector-health',
                  'maintenance': [item('v3', '2026-12-30'), item('v4', '2026-11-30'), item('v5', '2026-12-01')]}
        r, calls = open_maintenance(tmp, report, '--limit', '1')
        assert r.returncode == 0, r.stderr
        creates = [c for c in calls if c[:2] == ['issue', 'create']]
        assert len(creates) == 1, creates
        assert creates[0][creates[0].index('--title') + 1] == 'Migrate meta_ads off Marketing API v4 before 2026-11-30'
        assert '`mia-maintenance:meta_ads:v4:2026-11-30`' in creates[0][creates[0].index('--body') + 1]
        assert 'exists #7' in r.stdout and 'skipped (limit 1)' in r.stdout
        listing = next(c for c in calls if c[:2] == ['issue', 'list'])
        assert listing[listing.index('--state') + 1] == 'all', 'closed issues must deduplicate too'
        assert not any(c[:2] in (['issue', 'edit'], ['issue', 'close'], ['issue', 'comment']) for c in calls)

        r, calls = open_maintenance(tmp, report, '--dry-run')
        assert r.returncode == 0 and 'would create' in r.stdout
        assert not any(c[:2] == ['issue', 'create'] for c in calls)

        r, calls = open_maintenance(tmp, {'format': 'mia-connector-health', 'maintenance': []})
        assert r.returncode == 0 and calls == [] and 'no maintenance items' in r.stdout
        r, _ = open_maintenance(tmp, {'format': 'other'})
        assert r.returncode == 1


INSTALLED = '/home/mahir/routines/routines/mia-connector-health/routine.md'


def test_routine_install_is_done_or_tracked():
    # The routine runs scripts from the MIA main checkout, so it is installed in the owner's routines repo
    # only after this work reaches main. Until then an open TODO task must track the install.
    if not os.path.isdir(os.path.dirname(os.path.dirname(os.path.dirname(INSTALLED)))):
        print("  (NOT RUN: this machine has no routines repository; the check runs on the maintainer's)")
        return
    if os.path.exists(INSTALLED):
        assert open(INSTALLED, encoding='utf-8').read() == open(os.path.join(ROUTINE, 'routine.md'),
                                                                encoding='utf-8').read(), \
            'installed routine.md differs from infra/routines/mia-connector-health/routine.md'
        return
    todo = open(os.path.join(REPO, 'TODO.md'), encoding='utf-8').read().splitlines()
    tracking = [line for line in todo if line.startswith('- [ ]') and 'mia-connector-health' in line
                and 'install' in line.lower()]
    assert tracking, f'{INSTALLED} is missing and no open TODO task tracks the routine install'
    done = next(line for line in todo if '**P12.02' in line)
    assert '/home/mahir/routines` running' not in done, 'P12.02 still claims the routine runs in /home/mahir/routines'


def test_install_task_closes_only_after_a_scheduled_run():
    # P12.12 accepts "one scheduled run writes latest.md"; a manual run.sh run does not count. The box may
    # be [x] only after the manual row that confirms the first scheduled run (M21) is DONE.
    todo = open(os.path.join(REPO, 'TODO.md'), encoding='utf-8').read().splitlines()
    task = next(line for line in todo if '**P12.12' in line)
    m21 = next(line for line in todo if line.startswith('| M21 |'))
    assert 'scheduled' in m21 and 'latest.md' in m21, m21
    if task.startswith('- [x]'):
        assert m21.rstrip().rstrip('|').strip().split('|')[-1].strip().startswith('DONE'), \
            'P12.12 is [x] but M21 (first scheduled run confirmed) is not DONE'
    else:
        assert '⏸M21' in task, 'open P12.12 must wait on M21'


def runlog_rows(repo=REPO):
    # Rotation (doc_budget.py --rotate-runlog) moves older rows to docs/run-log/<month>.md, so read the
    # archives first (oldest month first) and then RUNLOG.md.
    archive = os.path.join(repo, 'docs', 'run-log')
    paths = [os.path.join(archive, f) for f in sorted(os.listdir(archive)) if f.endswith('.md')] \
        if os.path.isdir(archive) else []
    rows = []
    for path in paths + [os.path.join(repo, 'RUNLOG.md')]:
        for line in open(path, encoding='utf-8').read().splitlines():
            if line.startswith('| 20'):
                rows.append([cell.strip() for cell in line.strip('|').split('|')])
    return rows


def test_runlog_rows_include_rotated_archives():
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, 'docs', 'run-log'))
        head = '| UTC | a | Task | b |\n|---|---|---|---|\n'
        with open(os.path.join(tmp, 'docs', 'run-log', '2026-11.md'), 'w', encoding='utf-8') as f:
            f.write('# archive\n\n' + head + '| 2026-11-01T10:00Z | s | P12.01 | DONE |\n')
        with open(os.path.join(tmp, 'RUNLOG.md'), 'w', encoding='utf-8') as f:
            f.write('# RUNLOG\n\n' + head + '| 2026-11-03T10:00Z | s | P9.16 | DONE |\n')
        assert [r[2] for r in runlog_rows(tmp)] == ['P12.01', 'P9.16']


def test_runlog_row_carries_the_commit_time_and_stays_in_order():
    rows = runlog_rows()
    p12_01 = next(r for r in rows if r[2] == 'P12.01')
    p12_02 = next(r for r in rows if r[2] == 'P12.02')
    assert re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z', p12_02[0]), p12_02[0]
    assert p12_02[0] >= p12_01[0], f'P12.02 row {p12_02[0]} is earlier than the P12.01 row {p12_01[0]}'
    for doc in ('docs/connectors/testing.md', 'docs/development/setup.md', 'docs/reference/risks.md'):
        text = open(os.path.join(REPO, doc), encoding='utf-8').read()
        stamp = re.search(r'^> Last updated: (\d{4}-\d{2}-\d{2})', text, re.M)
        assert stamp, f'{doc} has no Last updated stamp'
        assert stamp.group(1) >= p12_02[0][:10], f'{doc} stamp {stamp.group(1)} predates the P12.02 row {p12_02[0]}'


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except (AssertionError, subprocess.CalledProcessError) as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e}')
    sys.exit(1 if failed else 0)
