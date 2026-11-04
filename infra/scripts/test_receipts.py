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


def test_recording_runlog_row_is_not_stamped_before_the_session():
    transcript = _read('site/recordings/demo-session.json')
    session = max(re.findall(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', transcript))
    stamp = _latest_runlog_stamp(_read('RUNLOG.md'), 'P12.13')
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
