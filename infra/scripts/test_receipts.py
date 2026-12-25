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


def test_summary_check_catches_a_checked_task_in_the_leading_open_list():
    # P11.07 regression: the task commit checked P11.07 but the P11 row still named it in its leading open list
    # ("P11.59, P11.07 (reopened; ...), P11.08; P11.05 \u23f8M28; ... done"); later segments are not the open list
    todo = ('## Status summary\n| Phase | Status | Theme | Next open task |\n|---|---|---|---|\n'
            '| P11 | IN_PROGRESS | x | P11.59, P11.07 (reopened; re-verify), P11.08; P11.05 \u23f8M28; '
            'P11.01\u2013P11.03, P11.10 done |\n\n## Tasks\n'
            '- [ ] **P11.59 \u2014 a.**\n- [x] **P11.07 \u2014 b.**\n- [ ] **P11.08 \u2014 c.**\n'
            '- [ ] **P11.05 \u2014 d.**\n- [x] **P11.10 \u2014 e.**\n')
    assert summary_problems(todo) == ['P11: P11.07 is listed as open but checked'], summary_problems(todo)


# Rows with a missing cell stay (append-only) only by name and only while a correction row for them exists
# P15.28: b517f119 left out the Risk/blocker cell, so the Handoff `P15.29` sits under Risk/blocker
# P19, P16: the phase records 8a4f38f7 (P19) and 142aae4f (P16) of 2026-12-24 left out the Handoff cell
SHORT_RUNLOG_ROWS = {('P15.28', '2026-12-13T02:16Z'), ('P19', '2026-12-24T06:20Z'), ('P16', '2026-12-24T06:29Z')}


def runlog_row_problems(runlog, short=SHORT_RUNLOG_ROWS):
    """Every RUNLOG row has as many cells as the header and a non-empty Handoff cell, except the named
    short rows (``SHORT_RUNLOG_ROWS``)."""
    width, problems = None, []
    for n, line in enumerate(runlog.splitlines(), 1):
        if not line.startswith('|') or line.startswith('|---'):
            continue
        cells = [c.strip() for c in re.split(r'(?<!\\)\|', line.strip().strip('|'))]  # `\|` stays in its cell
        if width is None:
            width = len(cells)
            continue
        if len(cells) != width and (len(cells) < 3 or (cells[2], cells[0]) not in short):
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


def test_runlog_row_check_keeps_an_escaped_pipe_inside_its_cell():
    # P24.63 regression: the row's summary wrote a literal pipe as `\\|` (a GFM escape, one cell when rendered)
    # and the check split it into 10 cells
    runlog = ('| UTC | Task | Summary | Handoff |\n|---|---|---|---|\n'
              '| t | P1.01 | after / , ; \\| (wbr) | P1.02 |\n| t | P1.02 | a | b | P1.03 |\n')
    assert runlog_row_problems(runlog) == ['line 4: 5 cells, header has 4'], runlog_row_problems(runlog)


def test_runlog_row_check_exempts_only_a_named_short_row():
    # P15.28 review regression: the DONE row left out its Risk/blocker cell, so Handoff sat under Risk/blocker
    runlog = ('| UTC | Session | Task | Risk/blocker | Handoff |\n|---|---|---|---|---|\n'
              '| t1 | s | P1.01 | P1.02 |\n| t2 | s | P1.02 | P1.03 |\n')
    assert runlog_row_problems(runlog, short=set()) == ['line 3: 4 cells, header has 5', 'line 4: 4 cells, header has 5']
    assert runlog_row_problems(runlog, short={('P1.01', 't1')}) == ['line 4: 4 cells, header has 5'], \
        runlog_row_problems(runlog, short={('P1.01', 't1')})



def k1_without_result(runlog):
    """RUNLOG rows whose Verification cell names K1 without PASS/FAIL/NOT RUN in that clause, unless a later
    correction row of the same task names the row's stamp (rows are append-only)."""
    header, rows, problems = None, [], []
    for line in runlog.splitlines():
        if not line.startswith('|') or line.startswith('|---'):
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if header is None:
            header = cells
        elif len(cells) == len(header):
            rows.append(cells)
    if not header or 'Verification' not in header or 'Summary' not in header:
        return problems
    verification, summary = header.index('Verification'), header.index('Summary')
    for n, cells in enumerate(rows):
        clauses = re.split(r';\s*', cells[verification])
        if not any(re.search(r'\bK1\b', c) and not re.search(r'\b(PASS|FAIL|NOT RUN)\b', c) for c in clauses):
            continue
        if any(later[2] == cells[2] and later[summary].startswith(f'Correction of the {cells[2]} ')
               and cells[0] in later[summary] for later in rows[n + 1:]):
            continue
        problems.append(f'{cells[2]} row {cells[0]} names K1 without a result')
    return problems


def test_every_runlog_k1_names_its_result():
    # P11.05 review regression: the reopen row's Verification said "K1 `gate verify:task`" with no PASS/FAIL
    problems = k1_without_result(_read('RUNLOG.md'))
    assert not problems, problems


def test_k1_result_check_catches_a_bare_k1():
    runlog = ('| UTC | Session | Task | Result | Summary | Verification | Handoff |\n|---|---|---|---|---|---|---|\n'
              '| t1 | s | P9.01 | DONE | a | x PASS; K1 `gate verify:task` | Next: P9.02 |\n'
              '| t2 | s | P9.02 | DONE | b | K1 `gate verify:task` PASS; verify:smoke NOT RUN (phase end) | Next: P9.03 |\n'
              '| t3 | s | P9.03 | DONE | c | K1 `gate verify:task` | Next: P9.04 |\n')
    assert k1_without_result(runlog) == ['P9.01 row t1 names K1 without a result',
                                         'P9.03 row t3 names K1 without a result'], k1_without_result(runlog)
    corrected = runlog + ('| t4 | s | P9.01 | DONE | Correction of the P9.01 DONE row (stamped t1): K1 PASS '
                          '| K1 `gate verify:task` PASS | Next: P9.02 |\n')
    assert k1_without_result(corrected) == ['P9.03 row t3 names K1 without a result'], k1_without_result(corrected)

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


def checked_before_dependency(todo, archive=''):
    """Checked tasks whose inline \u26d3 dependency is still an open box (archived tasks count as done)."""
    box = re.compile(r'^- \[(.)\]\s*(?:\u26d3([P\d.,\s]+?)\s*)?\*\*(P\d+\.\d+) ', re.M)
    state = {m.group(3): m.group(1) for m in box.finditer(archive)}
    tasks = list(box.finditer(todo))
    state.update({m.group(3): m.group(1) for m in tasks})
    problems = []
    for m in tasks:
        if m.group(1) == 'x' and m.group(2):
            for dep in re.findall(r'P\d+\.\d+', m.group(2)):
                if state.get(dep, 'x') != 'x':
                    problems.append(f'{m.group(3)} is checked but its dependency {dep} is open')
    return problems


def test_a_task_is_not_checked_before_its_dependency():
    # P11.07 review regression: P11.07 (\u26d3P11.03) was checked one commit after P11.03 was reopened
    archive_path = os.path.join(ROOT, 'docs', 'todo', 'archive.md')
    archive = open(archive_path, encoding='utf-8').read() if os.path.exists(archive_path) else ''
    problems = checked_before_dependency(_read('TODO.md'), archive)
    assert not problems, problems


def test_dependency_check_catches_a_checked_task_with_an_open_dependency():
    todo = ('- [ ] **P9.01 \u2014 a.**\n- [x] \u26d3P9.01 **P9.02 \u2014 b.**\n'
            '- [x] \u26d3P1.01,P9.03 **P9.04 \u2014 c.**\n- [x] **P9.03 \u2014 d.**\n')
    archive = '- [x] **P1.01 \u2014 e.**\n'
    assert checked_before_dependency(todo, archive) == ['P9.02 is checked but its dependency P9.01 is open'], \
        checked_before_dependency(todo, archive)
    assert checked_before_dependency(todo.replace('- [ ] **P9.01', '- [x] **P9.01'), archive) == []


def checked_with_blocked_remainder(todo):
    """Checked tasks whose own unmet scope was handed to a blocked follow-up: an open task that waits on a
    manual item (⏸), depends on the checked task (⛓) and names it as its source (Kaynak)."""
    box = re.compile(r'^- \[(.)\]\s*(⏸\S+\s*)?(?:⛓([P\d.,\s]+?)\s*)?\*\*(P\d+\.\d+) (.*)$', re.M)
    state = {m.group(4): m.group(1) for m in box.finditer(todo)}
    problems = []
    for m in box.finditer(todo):
        if m.group(1) != ' ' or not m.group(2) or not m.group(3):
            continue
        source = re.search(r'Kaynak: (P\d+\.\d+)', m.group(5))
        if source and source.group(1) in re.findall(r'P\d+\.\d+', m.group(3)) and state.get(source.group(1)) == 'x':
            problems.append(f'{source.group(1)} is checked but its remainder {m.group(4)} waits on a manual item')
    return problems


def test_a_checked_task_does_not_leave_its_remainder_blocked():
    # P11.05 review regression: P11.05 was checked although Q-01…Q-03 and Q-05 were only moved to P11.74
    # (⏸M28 ⛓P11.05, Kaynak: P11.05); the task is reopened with the blocker and the follow-up folded back
    problems = checked_with_blocked_remainder(_read('TODO.md'))
    assert not problems, problems


def test_blocked_remainder_check_catches_a_split_task():
    todo = ('- [x] **P9.01 — a.**\n- [ ] ⏸M01 ⛓P9.01 **P9.02 — b.** Kaynak: P9.01.\n'
            '- [ ] ⏸M02 ⛓P9.01 **P9.03 — c.** Kaynak: P8.01.\n- [ ] ⛓P9.01 **P9.04 — d.** Kaynak: P9.01.\n')
    assert checked_with_blocked_remainder(todo) == ['P9.01 is checked but its remainder P9.02 waits on a manual item'], \
        checked_with_blocked_remainder(todo)
    assert checked_with_blocked_remainder(todo.replace('- [x] **P9.01', '- [ ] ⏸M01 **P9.01')) == []


# Rows committed up to b414bf1 (2026-11-27T21:45:50Z) keep their wrong stamps (append-only, corrected by later rows)
RUNLOG_STAMP_RATCHET = 1795815950
# Later wrong rows stay too, but only by name and only while a correction row for them exists (see the test below)
CORRECTED_RUNLOG_ROWS = {('P11.64', '2026-11-28T22:24Z'), ('P11.66', '2026-12-03T18:58Z'),
                         ('P11.68', '2026-12-03T19:40Z'), ('P11.69', '2026-12-03T19:55Z'),
                         ('P11.08', '2026-12-03T21:10Z'), ('P11.72', '2026-12-04T16:10Z'),
                         ('P11.72', '2026-12-04T16:30Z'), ('P11.73', '2026-12-04T17:40Z'),
                         ('P11.77', '2026-12-07T00:00Z'), ('P14.04', '2026-12-07T19:30Z'),
                         ('P14.05', '2026-12-07T19:20Z'), ('P14.06', '2026-12-07T20:10Z'),
                         ('P14.10', '2026-12-07T21:30Z'), ('P16.09', '2026-12-10T08:40Z'),
                         ('P16.16', '2026-12-10T10:05Z'),
                         ('P17.16', '2026-12-10T21:30Z'), ('P17.19', '2026-12-10T23:59Z'),
                         ('PLAN', '2026-12-21T12:00Z'),
                         # P24 review r1: the P24.03 correction row said 01:25Z, its commit 6b5e9600 is 01:16:10Z
                         ('P24.03', '2026-12-23T01:25Z'),
                         # P24 review r1 (K2 r0): the P24.29 correction row said 09:00Z, its commit 6fd8faa3 is
                         # 2026-12-23T21:46:54Z; the P24.41 review row said 01:05Z, its commit 1bfb9074 is 00:51:07Z
                         ('P24.29', '2026-12-24T09:00Z'), ('P24.41', '2026-12-24T01:05Z'),
                         # P24 review r1 (K2 r0 rerun): the P24.67 correction row said 17:05Z, its commit is 16:59Z
                         ('P24.67', '2026-12-24T17:05Z')}


def runlog_rows_stamped_after_commit(blame_porcelain, since=RUNLOG_STAMP_RATCHET, corrected=CORRECTED_RUNLOG_ROWS):
    """RUNLOG rows whose UTC stamp is later than the commit that added them (local time written as UTC)."""
    import datetime
    problems, committed = [], None
    for line in blame_porcelain.splitlines():
        if line.startswith('committer-time '):
            committed = int(line.split()[1])
        elif line.startswith('\t') and committed is not None:
            m = re.match(r'\| (\d{4}-\d{2}-\d{2}T\d{2}:\d{2})Z? \|', line[1:])
            if m and committed > since:
                stamp = datetime.datetime.strptime(m.group(1), '%Y-%m-%dT%H:%M').replace(
                    tzinfo=datetime.timezone.utc).timestamp()
                cells = [c.strip() for c in line[1:].strip().strip('|').split('|')]
                if stamp > committed + 60 and (cells[2], m.group(1) + 'Z') not in corrected:
                    when = datetime.datetime.fromtimestamp(committed, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
                    problems.append(f'{cells[2]} row stamped {m.group(1)}Z after its commit at {when}')
    return problems


def test_runlog_rows_are_not_stamped_after_their_commit():
    # P11.07 review regression: the row said 2026-11-28T01:10Z, its commit was 2026-11-27T21:45:50Z (+03 as UTC)
    import subprocess
    try:
        out = subprocess.run(['git', '-C', ROOT, 'blame', '--line-porcelain', 'RUNLOG.md'],
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return  # no git history (release tarball): nothing to compare against
    problems = runlog_rows_stamped_after_commit(out)
    assert not problems, problems


def test_runlog_stamp_check_catches_local_time_written_as_utc():
    blame = ('abc 1 1 1\ncommitter-time 1795815950\n\t| 2026-11-28T01:10Z | s | P11.07 | DONE |\n'
             'abd 2 2 1\ncommitter-time 1795815950\n\t| 2026-11-27T21:45Z | s | P11.03 | DONE |\n')
    assert runlog_rows_stamped_after_commit(blame, since=0) == [
        'P11.07 row stamped 2026-11-28T01:10Z after its commit at 2026-11-27T21:45Z'], \
        runlog_rows_stamped_after_commit(blame, since=0)
    assert runlog_rows_stamped_after_commit(blame) == []


def test_runlog_stamp_check_exempts_only_a_named_corrected_row():
    blame = ('abc 1 1 1\ncommitter-time 1795818458\n\t| 2026-11-28T22:24Z | s | P11.64 | DONE |\n'
             'abd 2 2 1\ncommitter-time 1795818458\n\t| 2026-11-28T22:25Z | s | P11.64 | DONE |\n')
    assert runlog_rows_stamped_after_commit(blame) == [
        'P11.64 row stamped 2026-11-28T22:25Z after its commit at 2026-11-27T22:27Z'], \
        runlog_rows_stamped_after_commit(blame)


# Rows committed after 83a598a (P15 phase record, 2026-12-10T06:30:11Z) are checked for append order too
RUNLOG_ORDER_RATCHET = 1796884211
# Rows stamped before the row above them stay (append-only) only by name and with a correction row
# P17.01-P17.14 (P17.19 review): a placeholder 2026-12-09T23:59Z stamp under the FAZ P16 row of 2026-12-10T12:00Z
# P15.25, P15.26 (P15 review r1): stamped at their work end, committed (15:52:56Z, 15:53:31Z) after the P15.24 row of 15:52Z
# P16.24 (chain integration): stamped at its work end in a parallel slot, cherry-picked under the P16.23 row of 17:24Z
# P17.36 (chain integration): stamped at its work end in a parallel slot, cherry-picked under the P17.35 row of 18:36Z
# P17.38 (chain integration): stamped at its work end in a parallel slot, cherry-picked under the P17.37 row of 19:49Z
# P17.39 (chain integration): stamped at its work end in a parallel slot, cherry-picked under the P17.38 row of 20:21Z
# P17.41 (chain integration): stamped at its work end in a parallel slot, cherry-picked under the P17.40 row of 21:24Z
# P18.18 (chain integration): stamped at its work end in a parallel slot, cherry-picked under the P18.17 row of 00:13Z
# P19.11 (chain integration): stamped at its work end in a parallel slot, cherry-picked under the P19.10 row of 00:29Z
# P19.14 (chain integration): stamped at its work end in a parallel slot, cherry-picked under the P19.13 row of 00:37Z
OUT_OF_ORDER_RUNLOG_ROWS = {('P16.04', '2026-12-09T07:10Z'), ('P17.01', '2026-12-09T23:59Z'),
                            ('P17.02', '2026-12-09T23:59Z'), ('P17.03', '2026-12-09T23:59Z'),
                            ('P17.04', '2026-12-09T23:59Z'), ('P17.05', '2026-12-09T23:59Z'),
                            ('P17.06', '2026-12-09T23:59Z'), ('P17.07', '2026-12-09T23:59Z'),
                            ('P17.08', '2026-12-09T23:59Z'), ('P17.09', '2026-12-09T23:59Z'),
                            ('P17.10', '2026-12-09T23:59Z'), ('P17.11', '2026-12-09T23:59Z'),
                            ('P17.12', '2026-12-09T23:59Z'), ('P17.13', '2026-12-09T23:59Z'),
                            ('P17.14', '2026-12-09T23:59Z'),
                            ('P15.25', '2026-12-12T15:12Z'), ('P15.26', '2026-12-12T15:14Z'),
                            ('P16.24', '2026-12-12T17:17Z'), ('P17.36', '2026-12-12T18:30Z'),
                            ('P17.38', '2026-12-12T19:47Z'), ('P17.39', '2026-12-12T20:14Z'),
                            ('P17.41', '2026-12-12T20:45Z'), ('P18.18', '2026-12-13T00:11Z'),
                            ('P19.11', '2026-12-13T00:24Z'), ('P19.14', '2026-12-13T00:36Z')}


def runlog_rows_stamped_before_previous(blame_porcelain, since=RUNLOG_ORDER_RATCHET,
                                        corrected=OUT_OF_ORDER_RUNLOG_ROWS, late=None):
    """RUNLOG rows stamped earlier than the row above them (append-only means chronological). An exempted row
    stamped after its commit (``late``, default ``CORRECTED_RUNLOG_ROWS``) does not raise the floor for later rows."""
    late = CORRECTED_RUNLOG_ROWS if late is None else late
    problems, committed, previous = [], None, None
    for line in blame_porcelain.splitlines():
        if line.startswith('committer-time '):
            committed = int(line.split()[1])
        elif line.startswith('\t') and committed is not None:
            m = re.match(r'\| (\d{4}-\d{2}-\d{2}T\d{2}:\d{2})Z? \|', line[1:])
            if not m:
                continue
            cells = [c.strip() for c in line[1:].strip().strip('|').split('|')]
            if (committed > since and previous is not None and m.group(1) < previous
                    and (cells[2], m.group(1) + 'Z') not in corrected):
                problems.append(f'{cells[2]} row stamped {m.group(1)}Z before the row above it ({previous}Z)')
            if (cells[2], m.group(1) + 'Z') not in late:
                previous = max(previous or m.group(1), m.group(1))
    return problems


def test_runlog_rows_are_appended_in_time_order():
    # P16.04 review regression: the DONE row said 2026-12-09T07:10Z under the FAZ P15 row of 2026-12-10T06:30Z;
    # its commit 15943d7 is 2026-12-10T06:48:35Z
    import subprocess
    try:
        out = subprocess.run(['git', '-C', ROOT, 'blame', '--line-porcelain', 'RUNLOG.md'],
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return  # no git history (release tarball): nothing to compare against
    problems = runlog_rows_stamped_before_previous(out)
    assert not problems, problems


def test_runlog_order_check_catches_a_row_dated_a_day_early():
    blame = ('abc 1 1 1\ncommitter-time 1796884211\n\t| 2026-12-10T06:30Z | s | FAZ P15 | DONE |\n'
             'abd 2 2 1\ncommitter-time 1796885315\n\t| 2026-12-09T07:10Z | s | P16.04 | DONE |\n'
             'abe 3 3 1\ncommitter-time 1796885315\n\t| 2026-12-10T06:48Z | s | P16.04 | DONE |\n')
    assert runlog_rows_stamped_before_previous(blame, corrected=set()) == [
        'P16.04 row stamped 2026-12-09T07:10Z before the row above it (2026-12-10T06:30Z)'], \
        runlog_rows_stamped_before_previous(blame, corrected=set())
    assert runlog_rows_stamped_before_previous(blame, corrected={('P16.04', '2026-12-09T07:10Z')}) == []
    assert runlog_rows_stamped_before_previous(blame, since=1796885315, corrected=set()) == []


def test_runlog_order_check_skips_an_exempted_future_stamp():
    # P16.09 review regression: the DONE row was stamped 2026-12-10T08:40Z although its commit 36643e3 is
    # 2026-12-10T08:28:57Z; the correction row written right after it (08:31Z) must not read as out of order
    blame = ('abc 1 1 1\ncommitter-time 1796891337\n\t| 2026-12-10T08:40Z | s | P16.09 | DONE |\n'
             'abd 2 2 1\ncommitter-time 1796891500\n\t| 2026-12-10T08:31Z | s | P16.09 | DONE |\n'
             'abe 3 3 1\ncommitter-time 1796891600\n\t| 2026-12-10T08:30Z | s | P16.10 | DONE |\n')
    late = {('P16.09', '2026-12-10T08:40Z')}
    assert runlog_rows_stamped_before_previous(blame, since=0, corrected=set(), late=late) == [
        'P16.10 row stamped 2026-12-10T08:30Z before the row above it (2026-12-10T08:31Z)'], \
        runlog_rows_stamped_before_previous(blame, since=0, corrected=set(), late=late)
    assert len(runlog_rows_stamped_before_previous(blame, since=0, corrected=set(), late=set())) == 2


def uncorrected_exemptions(runlog, corrected=None):
    """Exempted late rows (``CORRECTED_RUNLOG_ROWS``) missing from ``runlog``, or without a correction row."""
    problems = []
    for task, stamp in sorted(CORRECTED_RUNLOG_ROWS if corrected is None else corrected):
        if f'| {stamp} |' not in runlog or f'| {task} |' not in runlog:
            problems.append(f'exempted row {task} {stamp} is not in the RUNLOG history')
        elif not re.search(rf'\| {re.escape(task)} \| \w+ \| Correction of the {re.escape(task)} \w+ row '
                           rf'\(stamped {re.escape(stamp)}', runlog):
            problems.append(f'no correction row for {task} {stamp}')
    return problems


def test_every_exempted_runlog_row_has_a_correction_row():
    # P11.64 review regression: the DONE row said 2026-11-28T22:24Z, its commit 7db6475 is 2026-11-27T22:27:38Z.
    # The rows are looked up in the whole history: rotation moves them to docs/run-log/ (P11 review r1)
    problems = uncorrected_exemptions(_runlog_history(ROOT),
                                      CORRECTED_RUNLOG_ROWS | OUT_OF_ORDER_RUNLOG_ROWS | SHORT_RUNLOG_ROWS)
    assert not problems, problems


# Commits after 96b40f17 (P18.13, 2026-12-12T00:14:12Z) may only append RUNLOG rows (rotation moves rows verbatim)
RUNLOG_APPEND_RATCHET = 1797034452
# Rows rewritten in place stay only by name, only for the one commit that rewrote them (P16 review r1: a name
# alone let any later commit rewrite the row again unseen) and only while a correction row for them exists
# P18.14: b4a099c7 shortened the row f4b0f52a added instead of appending a correction row
# P19.05: fc6be528 shortened the row c31d2b0e added to the line budget (P19 review r1)
# P17.41: 68633ba8 reworded the row 2d23d360 added (its `PASS|FAIL` text split it into 10 cells)
# P16.10: 4158a06f (P16.14) shortened the row 5b41e19f added to the line budget instead of appending
# P18.19: e4e21532 changed the test count of the row e6e8309d added (39 to 33) instead of appending
# P21.07: 00cddc92 shortened the row 4d6372e1 added to the line budget instead of appending
# P22.05: 6ad722a6 (P22.06 review) shortened the row 1d8cc452 added (2,418 bytes) to the line budget
# P23.03: e7206ac9 (P23.04) shortened the row 15a998bb added (2,486 bytes) to the line budget
# P24.01: 12607d12 (P24.12 review) shortened the row 873d0197 added (2,091 bytes) to the line budget
# P24: a39d57ec (P24 phase record) replaced a stray " | " cell break of the PHASE row 6932f56e added with "; "
# P24.63: 17ee8da4 (P24.64) shortened the row 1bb19f68 added (2,295 bytes) to the line budget instead of appending
# P24.79: 30a227ab (P24.80) shortened the row c10f9cdc added (2,502 bytes) and 93b8b80b put it back; a tuple
# names each commit forgiven for one row
# P24.80: 93b8b80b removed the second copy of the row e886157b added twice
# P25.25: b4e30ec1 shortened the row 5c2b329a added (over 2,000 bytes) to the line budget instead of appending
# P24.94: 5f9991a8 shortened the row b2f47277 added to the line budget; 1537c6db archived the full row
REWRITTEN_RUNLOG_ROWS = {('P18.14', '2026-12-12T00:49Z'): 'b4a099c7', ('P19.05', '2026-12-12T05:10Z'): 'fc6be528',
                         ('P17.41', '2026-12-12T20:45Z'): '68633ba8', ('P16.10', '2026-12-21T12:20Z'): '4158a06f',
                         ('P18.19', '2026-12-21T21:38Z'): 'e4e21532',
                         ('P21.07', '2026-12-21T23:42Z'): '00cddc92',
                         ('P22.05', '2026-12-22T15:47Z'): '6ad722a6',
                         ('P23.03', '2026-12-22T22:01Z'): 'e7206ac9',
                         ('P24.01', '2026-12-22T23:56Z'): '12607d12',
                         ('P24', '2026-12-24T03:44Z'): 'a39d57ec',
                         ('P24.63', '2026-12-24T13:29Z'): '17ee8da4',
                         ('P24.79', '2026-12-25T00:11Z'): ('30a227ab', '93b8b80b'),
                         ('P24.80', '2026-12-25T00:25Z'): '93b8b80b',
                         ('P25.25', '2026-12-25T07:29Z'): 'b4e30ec1',
                         ('P24.94', '2026-12-25T17:15Z'): '5f9991a8'}


def runlog_rows_rewritten(log_patch, since=RUNLOG_APPEND_RATCHET, rewritten=REWRITTEN_RUNLOG_ROWS):
    """RUNLOG data rows a commit removed or changed (``git log -p -U0`` over RUNLOG.md and docs/run-log/) that
    the same commit did not add back verbatim (rotation), except a named rewritten row in the commit named
    for it."""
    problems, commits, current = [], [], None
    for line in log_patch.splitlines():
        m = re.match(r'^commit ([0-9a-f]{7,40}) (\d+)$', line)
        if m:
            current = {'sha': m.group(1), 'time': int(m.group(2)), 'removed': [], 'added': set()}
            commits.append(current)
        elif current is not None and line.startswith('-| ') and not line.startswith('-|---'):
            current['removed'].append(line[1:])
        elif current is not None and line.startswith('+| '):
            current['added'].add(line[1:])
    for c in commits:
        if c['time'] <= since:
            continue
        for row in c['removed']:
            cells = [x.strip() for x in row.strip().strip('|').split('|')]
            if row in c['added'] or len(cells) < 3 or not re.match(r'\d{4}-\d{2}-\d{2}T', cells[0]):
                continue
            forgiven = rewritten.get((cells[2], cells[0]))
            if forgiven is None or not c['sha'].startswith(forgiven):
                problems.append(f'{c["sha"][:8]} rewrote the {cells[2]} row stamped {cells[0]}')
    return problems


def test_runlog_rows_are_never_rewritten_in_place():
    # P18.14 review regression: b4a099c7 shortened the P18.14 row in place to fit the row budget
    import subprocess
    try:
        out = subprocess.run(['git', '-C', ROOT, 'log', '-p', '-U0', '--format=commit %H %ct',
                              f'--since=@{RUNLOG_APPEND_RATCHET}', '--', 'RUNLOG.md', 'docs/run-log'],
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return  # no git history (release tarball): nothing to compare against
    problems = runlog_rows_rewritten(out)
    assert not problems, problems
    problems = uncorrected_exemptions(_runlog_history(ROOT), REWRITTEN_RUNLOG_ROWS)
    assert not problems, problems


def test_runlog_rewrite_check_catches_an_edited_row_and_skips_rotation():
    patch = ('commit aaaaaaa 1797036604\n'
             '-| 2026-12-12T00:49Z | s | P18.14 | DONE | long |\n+| 2026-12-12T00:49Z | s | P18.14 | DONE | short |\n'
             'commit bbbbbbb 1797036700\n'
             '-| 2026-12-01T10:00Z | s | P17.01 | DONE | x |\n+| 2026-12-01T10:00Z | s | P17.01 | DONE | x |\n'
             'commit ccccccc 1797036800\n+| 2026-12-12T01:00Z | s | P18.15 | DONE | y |\n')
    assert runlog_rows_rewritten(patch, rewritten={}) == ['aaaaaaa rewrote the P18.14 row stamped 2026-12-12T00:49Z'], \
        runlog_rows_rewritten(patch, rewritten={})
    assert runlog_rows_rewritten(patch, rewritten={('P18.14', '2026-12-12T00:49Z'): 'aaaaaaa'}) == []
    assert runlog_rows_rewritten(patch, since=1797036604, rewritten={}) == []


def test_a_rewrite_exemption_covers_only_the_named_commit():
    # P16 review r1 (P16.14-C1): 4158a06f shortened the P16.10 row and was exempted by the row's name alone, so
    # any later commit could rewrite that row again unseen; an exemption names the one commit it forgives
    patch = ('commit 4158a06f6b7728494e08d733359d04914bc0f08d 1797859903\n'
             '-| 2026-12-21T12:20Z | s | P16.10 | DONE | long |\n+| 2026-12-21T12:20Z | s | P16.10 | DONE | short |\n'
             'commit dddddddd 1797860000\n'
             '-| 2026-12-21T12:20Z | s | P16.10 | DONE | short |\n+| 2026-12-21T12:20Z | s | P16.10 | DONE | shorter |\n')
    assert runlog_rows_rewritten(patch) == ['dddddddd rewrote the P16.10 row stamped 2026-12-21T12:20Z'], \
        runlog_rows_rewritten(patch)


def test_a_rewrite_exemption_may_name_several_commits_and_no_other():
    # P24.80 review regression: 30a227ab shortened the P24.79 row and 93b8b80b put it back; both are named
    patch = ('commit 30a227ab 1798158600\n'
             '-| 2026-12-25T00:11Z | s | P24.79 | DONE | long |\n+| 2026-12-25T00:11Z | s | P24.79 | DONE | short |\n'
             'commit 93b8b80b 1798158700\n'
             '-| 2026-12-25T00:11Z | s | P24.79 | DONE | short |\n+| 2026-12-25T00:11Z | s | P24.79 | DONE | long |\n'
             'commit eeeeeeee 1798158800\n'
             '-| 2026-12-25T00:11Z | s | P24.79 | DONE | long |\n')
    rewritten = {('P24.79', '2026-12-25T00:11Z'): ('30a227ab', '93b8b80b')}
    assert runlog_rows_rewritten(patch, rewritten=rewritten) == [
        'eeeeeeee rewrote the P24.79 row stamped 2026-12-25T00:11Z'], runlog_rows_rewritten(patch, rewritten=rewritten)


def test_exempted_row_check_survives_runlog_rotation():
    # P11 review r1 regression: `doc_budget.py --rotate-runlog` moved the P11.64 DONE row and its correction to
    # docs/run-log/2026-11.md and the check, reading RUNLOG.md only, reported the exempted row as missing
    import shutil
    import tempfile
    from doc_budget import rotate_runlog
    with tempfile.TemporaryDirectory() as root:
        shutil.copy(os.path.join(ROOT, 'RUNLOG.md'), os.path.join(root, 'RUNLOG.md'))
        archive = os.path.join(ROOT, 'docs', 'run-log')
        if os.path.isdir(archive):
            shutil.copytree(archive, os.path.join(root, 'docs', 'run-log'))
        with open(os.path.join(root, 'RUNLOG.md'), 'a', encoding='utf-8') as f:
            for n in range(40):  # newer rows push the P11.64 rows out of the kept window
                f.write(f'| 2026-12-01T00:{n:02d}Z | s | P99.{n:02d} | DONE | {"x" * 900} |\n')
        assert rotate_runlog(root, 30) > 0
        history = _runlog_history(root)
        with open(os.path.join(root, 'RUNLOG.md'), encoding='utf-8') as f:
            assert 'Correction of the P11.64' not in f.read()
    assert uncorrected_exemptions(history) == [], uncorrected_exemptions(history)
    p1164 = {('P11.64', '2026-11-28T22:24Z')}  # the named rows grew in P11 review r1; this case checks one
    assert uncorrected_exemptions('', p1164) == ['exempted row P11.64 2026-11-28T22:24Z is not in the RUNLOG history']


def test_recording_runlog_row_is_not_stamped_before_the_session():
    transcript = _read('site/recordings/demo-session.json')
    session = max(re.findall(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', transcript))
    stamp = _latest_runlog_stamp(_runlog_history(ROOT), 'P12.13')
    assert stamp, 'no RUNLOG row for P12.13'
    assert stamp[:16] >= session, f'RUNLOG P12.13 row {stamp} is earlier than the recorded session {session}Z'
    json.loads(transcript)


def checked_without_smoke_measurement(todo, runlog, spec_texts):
    """Checked tasks whose spec **Accept:** line asks for measured `verify:smoke` output in RUNLOG, but whose
    RUNLOG rows have no Verification clause where verify:smoke itself reports PASS (a local run of the same
    test outside verify:smoke, or verify:smoke NOT RUN, is not that receipt)."""
    smoke_accept = set()
    for text in spec_texts:
        for m in re.finditer(r'<a id="p(\d+)(\d\d)"></a>(.*?)(?=<a id="p\d+"></a>|\Z)', text, re.S):
            accept = re.search(r'^- \*\*Accept:\*\*(.*)$', m.group(3), re.M)
            if accept and 'verify:smoke' in accept.group(1) and 'RUNLOG' in accept.group(1):
                smoke_accept.add(f'P{m.group(1)}.{m.group(2)}')
    receipted = set()
    for line in runlog.splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) > 5 and cells[2] in smoke_accept:
            for clause in re.split(r'[;.]\s', cells[5]):
                if (re.search(r'\bverify:smoke\b.*\bPASS\b', clause) and 'NOT RUN' not in clause
                        and not re.search(r'\bnot verify:smoke', clause)):
                    receipted.add(cells[2])
    checked = set(re.findall(r'^- \[x\][^*]*\*\*(P\d+\.\d+) ', todo, re.M))
    return sorted(checked & smoke_accept - receipted)


def test_a_task_accepted_by_smoke_is_not_checked_without_the_smoke_receipt():
    # P21.06 review regression: the box was checked with the real demo load timed by a local `-m slow` run and
    # "the verify:smoke seconds are NOT RUN (K2)", although its Accept line asks for verify:smoke's seconds
    import glob
    specs = [open(p, encoding='utf-8').read() for p in glob.glob(os.path.join(ROOT, 'docs', 'product', '*.md'))]
    problems = checked_without_smoke_measurement(_read('TODO.md'), _runlog_history(ROOT), specs)
    assert not problems, f'checked without the verify:smoke receipt its Accept line asks for: {problems}'


def test_smoke_receipt_check_catches_a_local_run_and_a_not_run():
    spec = ('<a id="p901"></a>\n## P9.01 — a.\n- **Accept:** `verify:smoke` green and its seconds in RUNLOG.\n'
            '<a id="p902"></a>\n## P9.02 — b.\n- **Accept:** `verify:task` PASS.\n')
    head = '| UTC | S | Task | Result | Summary | Verification |\n|---|---|---|---|---|---|\n'
    todo = '- [x] **P9.01 — a.**\n- [x] **P9.02 — b.**\n'
    local = head + ('| t1 | s | P9.01 | DONE | x | Real load (`-m slow`, local, not verify:smoke): 79 s PASS; '
                    'K1 PASS; verify:smoke NOT RUN (K2) |\n| t1 | s | P9.02 | DONE | x | K1 PASS |\n')
    assert checked_without_smoke_measurement(todo, local, [spec]) == ['P9.01'], \
        checked_without_smoke_measurement(todo, local, [spec])
    done = local + '| t2 | s | P9.01 | DONE | x | K2 `gate verify:smoke` PASS: first answer after 81 s |\n'
    assert checked_without_smoke_measurement(todo, done, [spec]) == []
    assert checked_without_smoke_measurement(todo.replace('[x] **P9.01', '[ ] **P9.01'), local, [spec]) == []



def checked_with_judge_not_run(todo, runlog):
    """Checked tasks whose newest RUNLOG row says G-JUDGE NOT RUN in one clause: G-JUDGE is an acceptance
    criterion, so a task that names it is checked only with the judges' scores in RUNLOG."""
    latest = {}
    for line in runlog.splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) > 3 and re.fullmatch(r'P\d+\.\d+', cells[2]):
            latest[cells[2]] = ' | '.join(cells[3:])
    checked = set(re.findall(r'^- \[x\][^*]*\*\*(P\d+\.\d+) ', todo, re.M))
    return sorted(t for t, row in latest.items() if t in checked
                  and any('G-JUDGE' in c and 'NOT RUN' in c for c in re.split(r';\s*|\s\|\s', row)))


def test_a_task_with_judge_not_run_is_not_checked():
    # P24.08 review regression: the box was checked while its DONE row said "G-JUDGE (panel) NOT RUN"
    problems = checked_with_judge_not_run(_read('TODO.md'), _runlog_history(ROOT))
    assert not problems, f'checked although the newest RUNLOG row says G-JUDGE NOT RUN: {problems}'


def test_judge_not_run_check_catches_a_checked_box():
    head = '| UTC | S | Task | Result | Summary | Verification | Risk/blocker |\n|---|---|---|---|---|---|---|\n'
    runlog = head + ('| t1 | s | P9.01 | DONE | x | K1 PASS | G-JUDGE (panel) NOT RUN: no judges; K2 NOT RUN |\n'
                     '| t1 | s | P9.02 | DONE | x | G-JUDGE: a mean 8.2, b mean 8.0; K2 NOT RUN (phase end) | - |\n')
    todo = '- [x] \u26d3P8.01 **P9.01 \u2014 a.**\n- [x] **P9.02 \u2014 b.**\n'
    assert checked_with_judge_not_run(todo, runlog) == ['P9.01'], checked_with_judge_not_run(todo, runlog)
    assert checked_with_judge_not_run(todo.replace('[x] \u26d3', '[ ] \u26d3'), runlog) == []
    scored = runlog + '| t2 | s | P9.01 | DONE | Correction | G-JUDGE: mean 8.4, every dimension 7 or more | - |\n'
    assert checked_with_judge_not_run(todo, scored) == []


def _tests_after_runner(source):
    """Names of `test_*` functions defined after the `if __name__ == '__main__':` runner block."""
    m = re.search(r"^if __name__ == ['\"]__main__['\"]:", source, re.M)
    return [] if m is None else re.findall(r'^def (test_\w+)', source[m.end():], re.M)


def test_every_gates_test_is_defined_before_its_runner():
    """P25.13 review: gates:test runs each infra/scripts/test_*.py as a script, so a test defined after the
    runner block (which ends in sys.exit) is never run there."""
    here = os.path.dirname(os.path.abspath(__file__))
    late = {}
    for name in sorted(os.listdir(here)):
        if name.startswith('test_') and name.endswith('.py'):
            found = _tests_after_runner(open(os.path.join(here, name), encoding='utf-8').read())
            if found:
                late[name] = found
    assert not late, f'tests after the runner block, never run by gates:test: {late}'


def test_runner_order_check_catches_a_test_after_the_runner():
    source = "def test_a():\n    pass\n\n\nif __name__ == '__main__':\n    run()\n\n\ndef test_b():\n    pass\n"
    assert _tests_after_runner(source) == ['test_b']
    assert _tests_after_runner("def test_a():\n    pass\n") == []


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
