# SPDX-License-Identifier: AGPL-3.0-only

"""P14.14: a stream the connector cannot schedule reports so, never health ``ok``.

The pilot's RevenueCat connection has no export bucket and no webhook. Saved before P11.52, its credential's
field names were unknown at the first plan, so ``transactions`` was planned and every run wrote nothing yet
finished as ``pull_done``; ``sync_status`` then showed health ``ok`` for a stream that never published. Now a
job whose stream turns out unplannable when it runs is dropped (no ``done`` row), and ``sync_status`` shows
such a stream with health ``not_scheduled`` and a reason that does not claim the scan covers it.
"""

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.connectors.pulls import ConnectionPulls
from mia.connectors.revenuecat import RevenueCatConnector
from mia.mcp.reader import Caller, ReadService
from mia.scheduler import Job, JobKind, JobQueue, Priority, Scheduler
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

START = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
PROJECT = "pilot"
CONNECTION = "revenuecat-pilot"
KEY = {"secret_key": "sk_testtesttesttest"}  # a fake key: no request is made
CALLER = Caller("tok", ("read",), (PROJECT,))
QUIET = {"transactions", "webhook_events"}  # the streams that pull nothing without an export or webhook


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("Pilot", project_id=PROJECT)
    store.add_connection(
        CONNECTION, source="revenuecat", level="project", display_name="RevenueCat", owner_project_id=PROJECT
    )
    store.set_connection_status(CONNECTION, "active")
    store.bind(PROJECT, CONNECTION, "rc_project", "proj1a2b3c4d")
    # saved before P11.52: the credential's field names are not recorded yet
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret(json.dumps(KEY))
    )
    yield opened
    opened.dispose()


def test_an_unscheduled_revenuecat_stream_is_not_ok_and_records_no_pull_done(
    engine: Engine, data_dir: Path
) -> None:
    clock = _Clock(START)
    connector = RevenueCatConnector()
    pulls = ConnectionPulls(
        engine, data_dir / "lake", lambda _cid: KEY, lambda: {"revenuecat": connector}, clock=clock
    )
    real = pulls.handlers()[JobKind.PULL]

    async def handler(job: Job) -> None:
        if job.stream in QUIET:  # these never reach the network
            await real(job)
        # the scan, charts and offerings would need RevenueCat: they are not what this test checks

    queue = JobQueue(engine)
    # the pilot's state before P11.52: a webhook pull queued with its schedule row
    queue.set_next_due(CONNECTION, "webhook_events", START)
    queue.enqueue(JobKind.PULL, CONNECTION, "webhook_events", priority=Priority.PULL, now=START)
    scheduler = Scheduler(
        queue,
        dict.fromkeys((JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL), handler),
        plans=pulls.plans,
        coverage=pulls,
        only_handled=True,
        clock=clock,
    )
    for _ in range(2):  # two scheduler cycles, a day apart
        asyncio.run(scheduler.run_once())
        clock.now += timedelta(days=1)

    reader = ReadService(lambda: engine, lambda: None, clock=clock)
    reader.configure_sources(lambda: {"revenuecat": connector.spec}, lambda: {"revenuecat": connector})
    streams = {
        s["stream"]: s
        for s in reader.sync_status(CALLER, PROJECT)["streams"]
        if s["connection_id"] == CONNECTION
    }
    for name in QUIET:
        row = streams[name]
        assert row["health"] == "not_scheduled", (name, row["health"], row["jobs"])
        assert not any(k.endswith("_done") for k in row["jobs"]), (name, row["jobs"])
        assert row["visible_to_queries"] is False
    reason = streams["transactions"]["will_not_sync"]
    assert reason is not None
    assert "no export bucket" in reason
    assert "subscription transactions" in reason
    assert "scan" not in reason  # it never claims the customers scan stands in for transactions
