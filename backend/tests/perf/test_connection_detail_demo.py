# SPDX-License-Identifier: AGPL-3.0-only

"""P24.82 benchmark: the demo connection page's detail request answers within 300 ms on the server.

A clean install loads the demo through the panel (``demo_site`` of the demo sandbox scenario), then
``GET /api/connections/conn-apple_ads`` (``connection_detail``) is timed five times after one warm-up call.
The median must stay under ``BUDGET_S``. The result is printed as one ``perf:connection_detail`` JSON line
and recorded in RUNLOG.
"""

import json
import statistics
import time
from pathlib import Path

from tests.scenarios.test_scn_demo_sandbox_write import demo_site

CONNECTION = "conn-apple_ads"
RUNS = 5
BUDGET_S = 0.300


def test_demo_connection_detail_answers_within_budget(tmp_path: Path) -> None:
    with demo_site(tmp_path) as site:
        warm = site.client.get(f"/api/connections/{CONNECTION}")
        assert warm.status_code == 200, warm.text
        assert warm.json()["connection"]["demo"] is True
        times: list[float] = []
        for _ in range(RUNS):
            start = time.perf_counter()
            response = site.client.get(f"/api/connections/{CONNECTION}")
            times.append(time.perf_counter() - start)
            assert response.status_code == 200, response.text
        median = statistics.median(times)
        print(
            json.dumps(
                {
                    "perf:connection_detail": {
                        "connection": CONNECTION,
                        "median_ms": round(median * 1000, 1),
                        "max_ms": round(max(times) * 1000, 1),
                        "budget_ms": BUDGET_S * 1000,
                    }
                }
            )
        )
        assert median < BUDGET_S, f"median {median * 1000:.0f} ms is over the {BUDGET_S * 1000:.0f} ms budget"
