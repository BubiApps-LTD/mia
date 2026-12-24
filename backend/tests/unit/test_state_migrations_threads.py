# SPDX-License-Identifier: AGPL-3.0-only

"""Two threads of one process upgrade their own state databases at once (P24 review r2).

Alembic's ``context`` module is one proxy per process: ``command.upgrade`` installs it on entry and deletes
its names on exit. Two upgrades overlapping in one process (the demo load's thread and the app's startup in
``scn_time_to_first_answer``) deleted each other's names and failed with ``KeyError: 'config'``.
"""

import threading
from pathlib import Path

from mia.state.migrations import current_revision, head_revision, open_state

THREADS = 8
ROUNDS = 3


def test_concurrent_upgrades_in_one_process_all_reach_head(tmp_path: Path) -> None:
    errors: list[BaseException] = []
    start = threading.Barrier(THREADS)

    def worker(index: int) -> None:
        try:
            start.wait()
            for round_ in range(ROUNDS):
                engine = open_state(tmp_path / f"state-{index}-{round_}.sqlite")
                try:
                    assert current_revision(engine) == head_revision()
                finally:
                    engine.dispose()
        except BaseException as exc:  # every thread's failure is reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == [], errors
