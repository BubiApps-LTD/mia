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
TASK = re.compile(r'\bP\d+\.\d{2}\b')


def _read(rel):
    return open(os.path.join(ROOT, rel), encoding='utf-8').read()


def _checked(todo):
    done = set()
    for line in todo.splitlines():
        m = re.match(r'- \[x\] .*?\*\*(P\d+\.\d{2})\b', line)
        if m:
            done.add(m.group(1))
    return done


def _summary_cells(todo):
    section = todo.split('## Status summary', 1)[1].split('\n## ', 1)[0]
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) == 4 and re.fullmatch(r'P\d+', cells[0]):
            yield cells[0], cells[3]


def summary_problems(todo):
    done = _checked(todo)
    out = []
    for phase, cell in _summary_cells(todo):
        first = TASK.match(cell)
        if first and first.group(0) in done:
            out.append(f'{phase}: next open task {first.group(0)} is checked')
        for m in re.finditer(r'\b(P\d+\.\d{2}) open\b', cell):
            if m.group(1) in done:
                out.append(f'{phase}: {m.group(1)} is listed as open but checked')
    return out


def test_summary_never_lists_a_checked_task_as_open():
    problems = summary_problems(_read('TODO.md'))
    assert not problems, problems


def test_summary_check_catches_a_stale_open_entry():
    todo = ('## Status summary\n| Phase | Status | Theme | Next open task |\n|---|---|---|---|\n'
            '| P9 | IN_PROGRESS | x | P9.02 (P9.01 open) |\n\n## Tasks\n- [x] **P9.01 — a.**\n- [x] **P9.02 — b.**\n')
    found = '\n'.join(summary_problems(todo))
    assert 'P9.01 is listed as open' in found and 'next open task P9.02' in found, found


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
