# SPDX-License-Identifier: AGPL-3.0-only

"""Regression tests for P17 review r2 finding R2-1: a pull waiting for an erasure never stalls the loop.

``person_purge`` runs in a worker thread and holds the erasure lock for a warehouse rebuild and a link scan.
Connectors call ``LakeWriter.write_pull`` synchronously from their async pulls on the service's event loop,
so a pull that waited for that lock with a blocking ``flock`` stopped every panel, MCP and ``/healthz``
request until the erasure ended. Now an async pull is admitted (``pull_admission``) before its connector
runs: it waits without blocking the loop and holds the lock for its whole pull; a ``write_pull`` on the loop
without an admission never waits (``PullLockBusyError``).
"""

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest
from sqlalchemy import Engine

from mia.connectors.pulls import ConnectionPulls
from mia.lake import LakeWriter, PullMeta
from mia.lake.erasure import erase_lake
from mia.lake.suppression import (
    PullLockBusyError,
    add_suppression,
    erasure_lock,
    id_hash,
    load_pending,
    load_suppression,
    pull_admission,
)
from mia.scheduler import JobKind, JobQueue, Priority
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from tests.unit.test_connector_pulls import SPEC, FakeConnector
from tests.unit.test_lake_erasure import SCHEMA, Clock, _rows, _values

ERASURE_SECONDS = 1.5  # the warehouse rebuild and link scan the erasure runs under its lock
STALL = 0.5  # a loop that did not run for this long stopped answering requests
CONNECTION = "conn-ex"
STREAM = "insights_daily_country"


class Heartbeat:
    """Stands in for the panel, MCP and ``/healthz`` requests the loop serves: the longest gap between two
    of its 20 ms ticks."""

    def __init__(self) -> None:
        self.gaps: list[float] = []
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def _beat(self) -> None:
        last = time.monotonic()
        while not self._stop.is_set():
            await asyncio.sleep(0.02)
            now = time.monotonic()
            self.gaps.append(now - last)
            last = now

    async def __aenter__(self) -> "Heartbeat":
        self._task = asyncio.create_task(self._beat())
        await asyncio.sleep(0.1)
        return self

    async def __aexit__(self, *exc: object) -> None:
        self._stop.set()
        assert self._task is not None
        await self._task

    @property
    def longest(self) -> float:
        return max(self.gaps)


def _erasure(data_dir: Path, held: threading.Event) -> threading.Thread:
    """``person_purge`` in a worker thread: its identity step under the erasure lock takes ERASURE_SECONDS."""

    def run() -> None:
        with erasure_lock(data_dir):
            held.set()
            time.sleep(ERASURE_SECONDS)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


async def _during_erasure(data_dir: Path, pull: Callable[[], Awaitable[Any]]) -> tuple[Any, float, float]:
    """Run ``pull`` on the loop while an erasure holds its lock: (result, seconds it took, longest stall)."""
    held = threading.Event()
    async with Heartbeat() as beat:
        eraser = _erasure(data_dir, held)
        assert await asyncio.to_thread(held.wait, 5)
        started = time.monotonic()
        try:
            result: Any = await pull()
        except Exception as exc:
            result = exc
        took = time.monotonic() - started
    await asyncio.to_thread(eraser.join, 10)
    assert not eraser.is_alive()
    return result, took, beat.longest


async def test_an_admitted_pull_waits_for_the_erasure_without_stalling_the_loop(data_dir: Path) -> None:
    lake = data_dir / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    meta = PullMeta(source="demo", stream="events", account_id="acc")

    async def pull() -> Any:  # a connector's async pull, admitted the way the scheduler admits it
        async with pull_admission(data_dir):
            return LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, [_rows(("u-2", [], None, "x"))])

    record, took, stall = await _during_erasure(data_dir, pull)
    assert stall < STALL, f"the event loop was blocked for {stall:.2f} s"
    assert took >= ERASURE_SECONDS * 0.6, "the pull did not wait for the erasure"
    assert record.status == "written"
    assert [r["payload"] for r in _values(lake)] == ["x"]


async def test_a_write_on_the_loop_without_an_admission_never_waits(data_dir: Path) -> None:
    # the referee's scenario: an async pull calls write_pull directly on the loop during an erasure
    lake = data_dir / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    meta = PullMeta(source="demo", stream="events", account_id="acc")

    async def pull() -> Any:
        return LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, [_rows(("u-2", [], None, "x"))])

    result, took, stall = await _during_erasure(data_dir, pull)
    assert stall < STALL, f"the event loop was blocked for {stall:.2f} s"
    assert isinstance(result, PullLockBusyError)  # a transient error: the scheduler retries the job later
    assert took < STALL
    assert _values(lake) == []
    # with no erasure running, the same write on the loop goes through at once
    record = LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, [_rows(("u-2", [], None, "x"))])
    assert record.status == "written"


async def test_the_erasure_waits_for_an_admitted_pull_that_is_still_downloading(data_dir: Path) -> None:
    # the pull is admitted before its download: an alias it is the first to report reaches the erasure's
    # link scan even when the erasure is confirmed while the file still downloads
    lake = data_dir / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    meta = PullMeta(source="demo", stream="events", account_id="acc")
    LakeWriter(lake, clock=clock).write_pull(
        meta, SCHEMA, [_rows(("u-1", [], None, "old"), ("u-2", [], None, "kept"))]
    )
    entered = threading.Event()
    found: set[str] = set()

    def eraser() -> None:
        with erasure_lock(data_dir):
            entered.set()
            rows = _values(lake)
            found.update({"u-1"} | {a for r in rows if r["user_id"] == "u-1" for a in r["aliases"]})
            add_suppression(data_dir, {id_hash(i) for i in found}, held=True)
        erase_lake(lake, found, setting="test", always_record=True, clock=clock)

    async with Heartbeat() as beat, pull_admission(data_dir):
        thread = threading.Thread(target=eraser, daemon=True)
        thread.start()  # person_purge confirmed while the file downloads
        await asyncio.sleep(0.5)  # the download
        assert not entered.is_set(), "the erasure scanned the lake while a pull was still downloading"
        LakeWriter(lake, clock=clock).write_pull(
            meta, SCHEMA, [_rows(("u-1", ["alias-1"], None, "link"), ("alias-1", [], None, "alias event"))]
        )
    await asyncio.to_thread(thread.join, 30)
    assert not thread.is_alive()
    assert beat.longest < STALL
    assert sorted(r["payload"] for r in _values(lake)) == ["kept"]
    assert load_suppression(data_dir) == {id_hash("u-1"), id_hash("alias-1")}


async def test_a_pull_that_links_an_erased_persons_alias_reads_no_lake_file_on_the_loop(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17 review r2 (P17F-r1-P17-04): a scheduled pull reports a new alias of an erased person on an
    # installation whose lake holds months of identity-bearing files. The write_pull the connector calls on
    # the loop follows the link only through this pull's own rows; the lake's links are followed by the
    # in-service erasure job in a worker thread (owed through the pending list)
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from tests.unit.test_lake_erasure import _raw_batch

    lake = data_dir / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(data_dir, {id_hash("u-1")})
    meta = PullMeta(source="revenuecat", stream="transactions", account_id="acc-1")
    schema = TRANSACTIONS_SCHEMA
    for n in range(3):  # earlier pulls: identity links the lake holds
        row = {"store_transaction_id": f"tx-{n}", "rc_original_app_user_id": f"alias-{n}",
               "rc_last_seen_app_user_id_alias": f"alias-{n + 1}"}  # fmt: skip
        LakeWriter(lake, clock=clock).write_pull(meta, schema, [_raw_batch(schema, row)])
    stored = set(LakeWriter(lake).visible_files())
    read: list[Path] = []
    for name in ("read_table", "read_schema", "ParquetFile"):
        real = getattr(pq, name)

        def spy(source: Any, *args: Any, _real: Any = real, **kwargs: Any) -> Any:
            read.append(Path(source))
            return _real(source, *args, **kwargs)

        monkeypatch.setattr(pq, name, spy)

    link = {"store_transaction_id": "tx-link", "rc_original_app_user_id": "u-1",
            "rc_last_seen_app_user_id_alias": "alias-0"}  # fmt: skip
    async with pull_admission(data_dir):
        LakeWriter(lake, clock=clock).write_pull(meta, schema, [_raw_batch(schema, link)])
    assert not stored & set(read), "the pull read the lake's files on the event loop"
    assert load_suppression(data_dir) == {id_hash("u-1"), id_hash("alias-0")}
    assert load_pending(data_dir) == {id_hash("alias-0")}


async def test_the_publisher_runs_the_owed_erasure_in_its_worker_thread(data_dir: Path) -> None:
    # P17 review r2: the erasure a pull owes (the rows the lake held of a newly linked id) runs in the
    # publisher's worker thread, never on the loop, every tick; the app wires it to the in-service erasure
    from mia.warehouse.publisher import Publisher

    calls: list[bool] = []
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()

    def owed(_engine: Engine) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            calls.append(True)  # a worker thread
        else:
            calls.append(False)
        if len(calls) >= 2:  # two ticks ran it
            loop.call_soon_threadsafe(stop.set)

    engine = open_state(state_path(data_dir))
    try:
        publisher = Publisher(lambda _engine: 1, data_dir / "lake", erase_pending=owed)
        await asyncio.wait_for(publisher.run(engine, stop, timedelta(milliseconds=20)), 30)
    finally:
        engine.dispose()
    assert len(calls) >= 2
    assert all(calls), "the owed erasure ran on the event loop"

    from mia.app import create_app

    assert create_app().state.publisher.erase_pending is not None


@pytest.fixture
def engine(data_dir: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    projects = ProjectStore(opened)
    projects.create_project("Project A", project_id="prj-a")
    projects.add_connection(
        CONNECTION, source=SPEC.id, level="project", display_name="Example", owner_project_id="prj-a"
    )
    yield opened
    opened.dispose()


async def test_a_scheduled_pull_during_an_erasure_keeps_the_loop_serving(
    engine: Engine, data_dir: Path
) -> None:
    # the service path: the scheduler runs ConnectionPulls.handle as a task on the loop and the connector
    # calls write_pull synchronously from its async pull
    now = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
    pulls = ConnectionPulls(
        engine,
        data_dir / "lake",
        lambda _connection_id: {"token": "tok-1"},
        lambda: {SPEC.id: FakeConnector()},
        clock=lambda: now,
    )
    queue = JobQueue(engine)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.MANUAL, now=now)
    [job] = queue.ready(now)
    assert queue.claim(job.job_id, now)

    _, took, stall = await _during_erasure(data_dir, lambda: pulls.handle(job))
    assert stall < STALL, f"the event loop was blocked for {stall:.2f} s"
    assert took >= ERASURE_SECONDS * 0.6, "the pull did not wait for the erasure"
    assert [p.stream for p in LakeWriter(data_dir / "lake").pulls()] == [STREAM]
