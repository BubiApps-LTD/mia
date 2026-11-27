#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Receipt consistency (P12.13 review follow-up): the TODO status summary never names a checked task as the
next open task or as "open", and the newest RUNLOG row of the recorded landing session is not stamped
before the session it records. Run: python3 this file"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from docs_check import summary_problems  # noqa: E402  (also run by docs:check in K1)


def _read(rel):
    return open(os.path.join(ROOT, rel), encoding='utf-8').read()


def test_summary_never_lists_a_checked_task_as_open():
    problems = summary_problems(_read('TODO.md'))
    assert not problems, problems


def test_summary_check_catches_a_stale_open_entry():
    todo = ('## Status summary\n| Phase | Status | Theme | Next open task |\n|---|---|---|---|\n'
            '| P9 | IN_PROGRESS | x | P9.02 (P9.01 open) |\n\n## Tasks\n- [x] **P9.01 — a.**\n- [x] **P9.02 — b.**\n')
    found = '\n'.join(summary_problems(todo))
    assert 'P9.01 is listed as open' in found and 'next open task P9.02' in found, found


def test_summary_check_catches_a_checked_task_left_in_the_ready_list():
    # P4 regression: a task commit checked P4.19 but left the summary row naming it; the ready list is checked too
    todo = ('## Status summary\n| Phase | Status | Theme | Next open task |\n|---|---|---|---|\n'
            '| P4 | IN_PROGRESS | x | P4.14 (P4.15, P4.19 ready; P4.17 \u23f8M22; P4.01 done) |\n\n## Tasks\n'
            '- [ ] **P4.14 \u2014 a.**\n- [ ] **P4.15 \u2014 b.**\n- [x] **P4.19 \u2014 c.**\n- [x] **P4.01 \u2014 d.**\n')
    assert summary_problems(todo) == ['P4: P4.19 is listed as ready but checked'], summary_problems(todo)


def runlog_row_problems(runlog):
    """Every RUNLOG row has as many cells as the header and a non-empty Handoff cell."""
    width, problems = None, []
    for n, line in enumerate(runlog.splitlines(), 1):
        if not line.startswith('|') or line.startswith('|---'):
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if width is None:
            width = len(cells)
            continue
        if len(cells) != width:
            problems.append(f'line {n}: {len(cells)} cells, header has {width}')
        elif not cells[-1]:
            problems.append(f'line {n}: empty Handoff cell')
    return problems


def test_every_runlog_row_fills_all_cells():
    # P4.14 regression: the task row stopped after Verification (no Artifacts, Risk/blocker or Handoff)
    problems = runlog_row_problems(_read('RUNLOG.md'))
    assert not problems, problems


def test_runlog_row_check_catches_a_truncated_row():
    runlog = ('| UTC | Task | Verification | Artifacts | Handoff |\n|---|---|---|---|---|\n'
              '| t | P1.01 | K1 PASS | a.py | Next: P1.02 |\n| t | P1.02 | K1 PASS |\n| t | P1.03 | K1 PASS | b.py |  |\n')
    assert runlog_row_problems(runlog) == ['line 4: 3 cells, header has 5', 'line 5: empty Handoff cell'], \
        runlog_row_problems(runlog)


def _latest_runlog_stamp(runlog, task):
    stamp = None
    for line in runlog.splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) > 3 and cells[2] == task:
            stamp = cells[0]
    return stamp


def _runlog_history(root):
    """The RUNLOG with its rotated months (docs/run-log/YYYY-MM.md, oldest first), in append order."""
    folder = os.path.join(root, 'docs', 'run-log')
    months = sorted(f for f in os.listdir(folder) if re.fullmatch(r'\d{4}-\d{2}\.md', f)) if os.path.isdir(folder) else []
    parts = [open(os.path.join(folder, f), encoding='utf-8').read() for f in months]
    parts.append(open(os.path.join(root, 'RUNLOG.md'), encoding='utf-8').read())
    return '\n'.join(parts)


def test_runlog_history_finds_a_row_moved_by_rotation():
    # P13 review r2 regression: `doc_budget.py --rotate-runlog` moved the P12.13 rows to docs/run-log/2026-11.md
    # and the stamp check, reading RUNLOG.md only, reported "no RUNLOG row for P12.13"
    import tempfile
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, 'docs', 'run-log'))
        head = '| UTC | Session | Task | Result | Handoff |\n|---|---|---|---|---|\n'
        with open(os.path.join(root, 'docs', 'run-log', '2026-11.md'), 'w', encoding='utf-8') as f:
            f.write(head + '| 2026-11-02T23:59Z | s | P12.13 | DONE | x |\n| 2026-11-03T09:02Z | s | P12.13 | DONE | x |\n')
        with open(os.path.join(root, 'docs', 'run-log', '2026-10.md'), 'w', encoding='utf-8') as f:
            f.write(head + '| 2026-10-30T10:00Z | s | P12.13 | DONE | x |\n')
        with open(os.path.join(root, 'RUNLOG.md'), 'w', encoding='utf-8') as f:
            f.write(head + '| 2026-11-05T03:40Z | s | P13.01 | DONE | x |\n')
        history = _runlog_history(root)
    assert _latest_runlog_stamp(history, 'P12.13') == '2026-11-03T09:02Z', _latest_runlog_stamp(history, 'P12.13')


def reopened_but_checked(todo, runlog):
    """Tasks whose newest RUNLOG row is REOPENED but whose TODO box is still checked."""
    latest = {}
    for line in runlog.splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) > 3 and re.fullmatch(r'P\d+\.\d+', cells[2]):
            latest[cells[2]] = cells[3]
    checked = set(re.findall(r'^- \[x\][^*]*\*\*(P\d+\.\d+) ', todo, re.M))
    return sorted(t for t, status in latest.items() if status.startswith('REOPENED') and t in checked)


def test_a_reopened_task_is_not_checked():
    # P11.03 review regression: the box stayed [x] although two of the task's four acceptance checks were only
    # moved to new tasks; the correction row reopens it and the box must follow
    problems = reopened_but_checked(_read('TODO.md'), _runlog_history(ROOT))
    assert not problems, f'reopened in RUNLOG but checked in TODO: {problems}'


def test_reopened_check_catches_a_checked_box():
    head = '| UTC | Session | Task | Result | Handoff |\n|---|---|---|---|---|\n'
    runlog = head + '| t1 | s | P9.01 | DONE | x |\n| t2 | s | P9.01 | REOPENED | x |\n| t3 | s | P9.02 | DONE | x |\n'
    todo = '- [x] \u26d3P8.01 **P9.01 \u2014 a.**\n- [x] **P9.02 \u2014 b.**\n'
    assert reopened_but_checked(todo, runlog) == ['P9.01'], reopened_but_checked(todo, runlog)
    assert reopened_but_checked(todo.replace('[x] \u26d3', '[ ] \u26d3'), runlog) == []


def test_recording_runlog_row_is_not_stamped_before_the_session():
    transcript = _read('site/recordings/demo-session.json')
    session = max(re.findall(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', transcript))
    stamp = _latest_runlog_stamp(_runlog_history(ROOT), 'P12.13')
    assert stamp, 'no RUNLOG row for P12.13'
    assert stamp[:16] >= session, f'RUNLOG P12.13 row {stamp} is earlier than the recorded session {session}Z'
    json.loads(transcript)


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
