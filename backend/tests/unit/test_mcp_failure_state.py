# SPDX-License-Identifier: AGPL-3.0-only

"""A stream's failure state follows job completion order, not enqueue order (J-09, P4 review r1).

The scheduler runs jobs by priority, so a later-enqueued pull can finish before an earlier backfill of the
same stream. ``sync_status`` and ``mia_overview`` judge the stream by the job that finished last
(``finished_at``, then ``job_id`` on a tie): a failure after an earlier success stays reported, and a success
after an earlier failure clears it.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import insert
from sqlalchemy.engine import Engine

from mia.mcp.reader import Caller, ReadService
from mia.scheduler.model import to_text
from mia.state import open_state, state_path
from mia.state.schema import jobs

READER = Caller("tok-agent", ("read",), None)
T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
SOURCE = "con_meta"
STREAM = "campaign_country_daily"


@pytest.fixture
def engine(data_dir: Path) -> Iterator[Engine]:
    engine = open_state(state_path(data_dir))
    try:
        yield engine
    finally:
        engine.dispose()


def _job(engine: Engine, job_id: int, kind: str, status: str, finished: datetime, error: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(jobs).values(
                job_id=job_id,
                kind=kind,
                source_id=SOURCE,
                stream=STREAM,
                priority=10 if kind == "pull" else 50,
                status=status,
                attempts=1,
                not_before=to_text(T0),
                dedupe_key=f"{kind}:{job_id}",
                created_at=to_text(T0),
                started_at=to_text(T0),
                finished_at=to_text(finished),
                error=error,
            )
        )


def _state(engine: Engine) -> tuple[dict[str, Any], dict[str, Any]]:
    service = ReadService(lambda: engine, lambda: None, clock=lambda: T0 + timedelta(hours=1))
    overview = service.mia_overview(READER)
    [stream] = [s for s in service.sync_status(READER, "portfolio")["streams"] if s["stream"] == STREAM]
    return overview, stream


def test_a_failure_finishing_after_an_earlier_enqueued_success_stays_reported(engine: Engine) -> None:
    # backfill job 1 is enqueued first; the higher-priority pull job 2 finishes first, then job 1 fails
    _job(engine, 1, "backfill", "failed", T0 + timedelta(minutes=5), "the source refused the window")
    _job(engine, 2, "pull", "done", T0 + timedelta(minutes=1), None)
    overview, stream = _state(engine)
    assert stream["last_error"] == "the source refused the window"
    assert overview["failed_jobs"] == 1
    assert f"stream {SOURCE}/{STREAM}: last job failed" in overview["warnings"]


def test_a_success_finishing_after_an_earlier_enqueued_failure_clears_it(engine: Engine) -> None:
    _job(engine, 1, "pull", "done", T0 + timedelta(minutes=5), None)
    _job(engine, 2, "backfill", "failed", T0 + timedelta(minutes=1), "the source refused the window")
    overview, stream = _state(engine)
    assert stream["last_error"] is None
    assert overview["failed_jobs"] == 0
    assert stream["jobs"] == {"pull_done": 1, "backfill_failed": 1}


def test_a_tie_on_finished_at_is_broken_by_job_id(engine: Engine) -> None:
    same = T0 + timedelta(minutes=2)
    _job(engine, 1, "pull", "done", same, None)
    _job(engine, 2, "backfill", "failed", same, "the source refused the window")
    overview, stream = _state(engine)
    assert stream["last_error"] == "the source refused the window"
    assert overview["failed_jobs"] == 1
