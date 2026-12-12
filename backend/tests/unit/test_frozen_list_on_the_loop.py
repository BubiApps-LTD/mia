# SPDX-License-Identifier: AGPL-3.0-only

"""Regression tests for P17.40: the final suppression check never waits for the erasure folder's lock on
the service's event loop.

A pull checks its staged rows against the list and commits its manifest inside ``frozen_list``: the
erasure folder's exclusive ``flock``. A backup holds that lock around its writer barrier (P17.37), which
waits up to its timeout for a running commit or generation publish, and every change of a hash file takes
it too. ``write_pull`` runs synchronously on the event loop, so a blocking wait there stopped every panel,
MCP and ``/healthz`` request until the holder let go. On the loop the check now takes the lock without
blocking or raises ``PullLockBusyError`` (transient: the scheduler retries the job); off the loop it waits.
"""

import asyncio
import fcntl
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mia.lake import LakeWriter, PullMeta
from mia.lake.suppression import (
    ERASURE_DIR,
    PullLockBusyError,
    add_suppression,
    frozen_list,
    id_hash,
    pull_admission,
)
from tests.unit.test_erasure_beside_async_pulls import STALL, Heartbeat
from tests.unit.test_lake_erasure import SCHEMA, Clock, _rows, _values

HOLD_SECONDS = 1.5  # a backup holding the erasure folder's lock while it waits for its barrier


@contextmanager
def _held_folder_lock(data_dir: Path, seconds: float) -> Iterator[threading.Event]:
    """Another thread holds the erasure folder's exclusive lock for ``seconds`` (a backup snapshot)."""
    held = threading.Event()

    def run() -> None:
        with frozen_list(data_dir):
            held.set()
            time.sleep(seconds)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield held
    finally:
        thread.join(10)
        assert not thread.is_alive()


async def test_an_admitted_pulls_final_check_never_blocks_the_loop(data_dir: Path) -> None:
    lake = data_dir / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    meta = PullMeta(source="demo", stream="events", account_id="acc")
    add_suppression(data_dir, {id_hash("erased-person")})  # an earlier erasure: the folder exists

    async def pull() -> Any:  # admitted the way the scheduler admits it; no erasure is running
        async with pull_admission(data_dir):
            return LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, [_rows(("u-2", [], None, "x"))])

    async with Heartbeat() as beat:
        with _held_folder_lock(data_dir, HOLD_SECONDS) as held:
            assert await asyncio.to_thread(held.wait, 5)
            started = time.monotonic()
            try:
                result: Any = await pull()
            except Exception as exc:
                result = exc
            took = time.monotonic() - started
            await asyncio.sleep(HOLD_SECONDS)  # let the holder finish while the heartbeat still ticks
    assert beat.longest < STALL, f"the event loop was blocked for {beat.longest:.2f} s"
    assert isinstance(result, PullLockBusyError), result  # transient: the scheduler retries the job later
    assert took < STALL
    assert _values(lake) == []  # nothing of the pull was committed
    assert not any(p.suffix == ".parquet" for p in lake.rglob("*")), "the staged files were not discarded"

    # the retry, with the lock free, commits the pull
    record = await pull()
    assert record.status == "written"
    assert [r["payload"] for r in _values(lake)] == ["x"]


def test_off_the_loop_the_final_check_waits_for_the_lock(data_dir: Path) -> None:
    # a worker thread (an erasure job, a CLI pull) still waits: it blocks no request
    lake = data_dir / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    meta = PullMeta(source="demo", stream="events", account_id="acc")
    add_suppression(data_dir, {id_hash("erased-person")})
    with _held_folder_lock(data_dir, 0.5) as held:
        assert held.wait(5)
        started = time.monotonic()
        record = LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, [_rows(("u-2", [], None, "x"))])
        took = time.monotonic() - started
    assert record.status == "written"
    assert took >= 0.3, "the pull did not wait for the lock off the loop"


async def test_frozen_list_on_the_loop_takes_a_free_lock_at_once(data_dir: Path) -> None:
    add_suppression(data_dir, {id_hash("erased-person")})
    with frozen_list(data_dir) as current:
        assert current == {id_hash("erased-person")}
        # the lock is really held: another descriptor cannot take it
        fd = os.open(data_dir / ERASURE_DIR, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
