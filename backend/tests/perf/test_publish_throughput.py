# SPDX-License-Identifier: AGPL-3.0-only

"""P11.33 benchmark: a fake-connector backfill of 1,000 chunks finishes at >= 4x the jobs per hour of the
pre-change path, where every job rebuilt and published the warehouse and waited for it.

Four connections of the example connector each backfill 250 one-day chunks through the app's real
``Scheduler`` (4 slots, one running job per source as the default bucket) into a real tmp lake; each pull
waits ``PULL_WAIT_S`` as its network time and writes one lake file. The refresh is the real
``refresh_warehouse``.

- **Before** (the pre-change handler: the pull, then ``refresh_warehouse`` in a worker thread, behind its
  lock): measured on the first ``BEFORE_CHUNKS`` chunks, because every job rebuilds; the lake is smallest
  there, so the number is in the old path's favour.
- **After** (P11.33: the pull marks the lake dirty; the publisher runs next to the scheduler with its
  default 10-minute cap and publishes once the queue is idle): all 1,000 chunks, until the last pull is
  published.

The result is printed as one ``perf:publish`` JSON line and recorded in RUNLOG.
"""

import asyncio
import json
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio.to_thread
from sqlalchemy import Engine

from mia.connectors.pulls import ConnectionPulls
from mia.lake.writer import LakeWriter
from mia.mcp.ga4_tool import refresh_warehouse
from mia.scheduler import Job, JobKind, JobQueue, Priority, Scheduler
from mia.scheduler.buckets import BucketPolicy
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key
from mia.warehouse.publisher import Publisher, read_dirty
from tests.unit.test_connector_pulls import SPEC, FakeConnector

CONNECTIONS = 4
CHUNKS = 1000
BEFORE_CHUNKS = 12
PULL_WAIT_S = 0.05
MIN_SPEEDUP = 4.0
STREAM = "insights_daily_country"
BUCKET = BucketPolicy(capacity=1000.0, refill_per_second=1000.0, max_concurrent=1)


class TimedConnector(FakeConnector):
    """The example connector with a network wait before the lake write."""

    async def pull_stream_to_lake(
        self, client: Any, writer: LakeWriter, stream: str, start: date, end: date
    ) -> list[Any]:
        await asyncio.sleep(PULL_WAIT_S)
        return await super().pull_stream_to_lake(client, writer, stream, start, end)


def _setup(folder: Path, key_file: Path, chunks: int) -> tuple[Engine, ConnectionPulls]:
    folder.mkdir(parents=True)
    engine = open_state(state_path(folder))
    vault = Vault(load_master_key(key_file).key, SqliteRecordStore(engine))
    queue = JobQueue(engine)
    now = datetime.now(UTC)
    newest = date(2026, 11, 25)
    for c in range(CONNECTIONS):
        connection = f"conn-{c}"
        ProjectStore(engine).add_connection(
            connection, source=SPEC.id, level="account", display_name=connection
        )
        vault.put(credential_record_id(connection), Secret('{"token": "tok-1"}'))
    for i in range(chunks):
        day = newest - timedelta(days=i // CONNECTIONS)
        queue.enqueue(
            JobKind.BACKFILL,
            f"conn-{i % CONNECTIONS}",
            STREAM,
            priority=Priority.BACKFILL,
            now=now,
            window=(day, day),
        )
    shipped = TimedConnector()
    pulls = ConnectionPulls(
        engine, folder / "lake", lambda _c: {"token": "tok-1"}, lambda: {SPEC.id: shipped}
    )
    return engine, pulls


def _left(engine: Engine) -> int:
    counts = JobQueue(engine).status_counts()
    return counts.get("queued", 0) + counts.get("running", 0)


async def _drive(engine: Engine, handler: Any, publisher: Publisher | None) -> float:
    """Run the backfill through the scheduler until it is done (and published); returns the seconds."""
    scheduler = Scheduler(
        JobQueue(engine),
        dict.fromkeys((JobKind.BACKFILL,), handler),
        default_bucket=BUCKET,
        only_handled=True,
    )
    stop = asyncio.Event()
    poll = timedelta(milliseconds=20)
    started = time.monotonic()
    tasks = [asyncio.create_task(scheduler.run(stop, poll=poll))]
    if publisher is not None:
        tasks.append(asyncio.create_task(publisher.run(engine, stop, timedelta(milliseconds=200))))
    try:
        # the queue lives in state.sqlite, not in an event
        while _left(engine) or (publisher is not None and read_dirty(engine) is not None):  # noqa: ASYNC110
            await asyncio.sleep(0.05)
    finally:
        elapsed = time.monotonic() - started
        stop.set()
        await asyncio.gather(*tasks)
    return elapsed


async def test_coalesced_publishing_finishes_a_backfill_at_four_times_the_jobs_per_hour(
    tmp_path: Path, master_key_file: Path
) -> None:
    before_dir = tmp_path / "before"
    engine, pulls = _setup(before_dir, master_key_file, BEFORE_CHUNKS)
    rebuilds = [0]

    async def old_handler(job: Job) -> None:
        # the pre-change ConnectionPulls.handle: the pull, then the refresh, awaited by the job
        await pulls.handle(job)
        rebuilds[0] += 1
        await anyio.to_thread.run_sync(refresh_warehouse, before_dir, engine)

    before_s = await _drive(engine, old_handler, None)
    engine.dispose()

    after_dir = tmp_path / "after"
    engine, pulls = _setup(after_dir, master_key_file, CHUNKS)
    published = [0]

    def refresh(e: Engine) -> int:
        published[0] += 1
        return refresh_warehouse(after_dir, e)

    after_s = await _drive(engine, pulls.handle, Publisher(refresh, after_dir / "lake"))
    assert GenerationStore(engine).current() is not None
    engine.dispose()

    before_per_hour = BEFORE_CHUNKS / before_s * 3600
    after_per_hour = CHUNKS / after_s * 3600
    speedup = after_per_hour / before_per_hour
    print(
        "perf:publish "
        + json.dumps(
            {
                "chunks_before": BEFORE_CHUNKS,
                "rebuilds_before": rebuilds[0],
                "seconds_before": round(before_s, 1),
                "jobs_per_hour_before": round(before_per_hour),
                "chunks_after": CHUNKS,
                "rebuilds_after": published[0],
                "seconds_after": round(after_s, 1),
                "jobs_per_hour_after": round(after_per_hour),
                "speedup": round(speedup, 1),
            }
        )
    )
    assert rebuilds[0] == BEFORE_CHUNKS
    assert published[0] <= 2  # the whole backfill took less than the 10-minute cap: one publish at the end
    assert speedup >= MIN_SPEEDUP
