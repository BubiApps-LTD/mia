# SPDX-License-Identifier: AGPL-3.0-only

"""P24.77: ``build_world()`` finishes within 5 s of wall-clock time on the dev box.

The budget of public-readiness-demo-brand-tasks.md#story-dates is a wall-clock limit: how long the
generator keeps a person waiting. A wall clock measured inside the parallel K1/K2 lanes also counts other
processes (P24 review r1: 7.99 s wall for about 3.5 s of CPU), so this bound runs in ``tests/perf``, which
K2 runs alone after every lane has finished. The unit test keeps the same 5 s as CPU time, so a K1 run still
catches a generator that does more work. The result is printed as one ``perf:demo_generator`` JSON line.
"""

import json
import time
from datetime import date

from mia.demo.generator import build_world

BUDGET_S = 5.0
REFERENCE_END = date(2026, 9, 30)  # the reference window that holds the story, as in the unit test


def test_build_world_finishes_within_its_wall_clock_budget() -> None:
    started_wall = time.perf_counter()
    started_cpu = time.process_time()
    world = build_world(end=REFERENCE_END)
    wall = time.perf_counter() - started_wall
    cpu = time.process_time() - started_cpu
    print(
        json.dumps(
            {
                "perf:demo_generator": {
                    "wall_s": round(wall, 2),
                    "cpu_s": round(cpu, 2),
                    "pulls": len(world.pulls),
                    "budget_s": BUDGET_S,
                }
            }
        )
    )
    assert world.truths.stories  # the timed run built the whole story window
    assert wall <= BUDGET_S, (
        f"build_world took {wall:.2f} s of wall-clock time, over the {BUDGET_S:.0f} s budget"
    )
