# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P11.32: an honest warehouse publish state (docs/mcp/tools.md, docs/data/storage.md).

On the pilot every rebuild failed with DuckDB "Too many open files", each failure was swallowed and the
jobs ended ``done``, so nothing said that pulled data never reached agents. Now:

- ``refresh_warehouse`` records each outcome in ``state.sqlite``: ``warehouse.publish_failing_since``, a
  classified reason and the redacted error (S-01) on failure; a success clears them. A pull job still ends
  ``done`` (its data is in the lake, V-01).
- MCP ``sync_status`` has a ``warehouse`` block, and ``sync_status``, ``mia_overview`` and
  ``project_overview`` warn "warehouse publish failing since ..."; MCP gets only the classified reason,
  never the raw error, which can name another project's lake path (U-09).
- Repeated identical failures back off: at most 3 rebuilds per 10 minutes, then doubling waits; a success
  or a lake maintenance run resets it.
- A failed rebuild leaves no ``.mia.duckdb.rebuild.tmp`` or its ``.wal`` (kept behaviour).
"""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest
from sqlalchemy import Engine

from mia.connectors import pulls as pulls_module
from mia.connectors.base.http import make_client
from mia.connectors.pulls import ConnectionPulls
from mia.connectors.superwall import SuperwallConnector
from mia.connectors.superwall.connector import DOCS_APP
from mia.connectors.superwall.fake import FakeSuperwallApi, docs_credential
from mia.datadir import WAREHOUSE_FILE
from mia.mcp.ga4_tool import refresh_warehouse
from mia.mcp.read_tools import Overview, ProjectOverview, SyncStatus
from mia.mcp.reader import Caller, ReadService, generation_path
from mia.scheduler import Job, JobKind, JobStatus, Priority
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.state.settings import get_setting
from mia.supervisor import QueryWorkerSupervisor
from mia.vault import REDACTOR, Secret, Vault, load_master_key
from mia.warehouse import raw
from mia.warehouse.builder import WarehouseBuilder
from mia.warehouse.publish_state import (
    DISK_FULL,
    ERROR_KEY,
    MODEL_ERROR,
    OPEN_FILE_LIMIT,
    OTHER,
    PublishBackoff,
    PublishDeferredError,
    classify,
    read_publish_state,
)
from mia.warehouse.publisher import Publisher

NOW = datetime(2026, 11, 27, 0, 0, tzinfo=UTC)
WINDOW = (date(2026, 11, 25), date(2026, 11, 26))
PROJECT, OTHER_PROJECT = "vpn-ar", "vpn-cn"
CONNECTION = "conn-sw"
OTHER_PATH = "/data/lake/source=superwall/account=secret-other-project-app/stream=events/pull=x.parquet"
PILOT_ERROR = f'IO Error: Cannot open file "{OTHER_PATH}": Too many open files'
ALL = Caller("tok-all", ("read",), None)
ONE = Caller("tok-one", ("read",), (PROJECT,))
FAILING = "warehouse publish failing since"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class Rebuilds:
    """``rebuild_warehouse`` that raises the pilot's error while ``failing``; counts attempts."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, error: BaseException | None = None) -> None:
        self.calls = 0
        self.failing = True
        self.error = error if error is not None else duckdb.IOException(PILOT_ERROR)
        real = raw.rebuild_warehouse

        def rebuild(*args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            if self.failing:
                raise self.error
            return real(*args, **kwargs)

        monkeypatch.setattr(raw, "rebuild_warehouse", rebuild)


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("VPN Atlantica", project_id=PROJECT)
    store.create_project("VPN China", project_id=OTHER_PROJECT)
    store.add_connection(
        CONNECTION, source="superwall", level="project", display_name="Superwall", owner_project_id=PROJECT
    )
    store.bind(PROJECT, CONNECTION, "superwall_app", DOCS_APP)
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )
    refresh_warehouse(data_dir, opened)  # generation 1, published while publishing works
    yield opened
    opened.dispose()


class Pulls:
    """The app's pulls and its publisher (P11.33: a pull marks the lake dirty, the publisher publishes)."""

    def __init__(
        self, engine: Engine, data_dir: Path, backoff: PublishBackoff | None = None, clock: Any = None
    ) -> None:
        shipped = SuperwallConnector()
        self.engine = engine
        self.pulls = ConnectionPulls(
            engine,
            data_dir / "lake",
            lambda _connection_id: docs_credential(),
            lambda: {shipped.spec.id: shipped},
            transport=FakeSuperwallApi(),
            clock=clock or (lambda: NOW),
        )
        self.publisher = Publisher(
            lambda e: refresh_warehouse(data_dir, e, backoff=backoff),
            data_dir / "lake",
            clock=clock or (lambda: NOW),
        )


def _pulls(engine: Engine, data_dir: Path, backoff: PublishBackoff | None = None, clock: Any = None) -> Pulls:
    return Pulls(engine, data_dir, backoff, clock)


async def _pull_job(pulls: Pulls, job_id: int = 1) -> None:
    """One scheduled pull; the runner marks the job ``done`` when the handler returns. The queue is idle
    then, so the publisher's next tick publishes."""
    job = Job(job_id, JobKind.PULL, CONNECTION, "events", *WINDOW, Priority.PULL, 1, JobStatus.RUNNING)
    await pulls.pulls.handlers()[JobKind.PULL](job)
    pulls.publisher.tick(pulls.engine)


@pytest.fixture
def reader(engine: Engine, data_dir: Path) -> Iterator[ReadService]:
    worker = QueryWorkerSupervisor(
        data_dir / "lake", data_dir / "tmp" / "query", generation_path(lambda: engine, data_dir)
    )
    try:
        yield ReadService(lambda: engine, lambda: worker)
    finally:
        worker.stop()


def _warnings(reader: ReadService, caller: Caller) -> dict[str, list[str]]:
    status = SyncStatus.model_validate(reader.sync_status(caller, PROJECT))
    return {
        "sync_status": status.warnings,
        "mia_overview": Overview.model_validate(reader.mia_overview(caller)).warnings,
        "project_overview": ProjectOverview.model_validate(reader.project_overview(caller, PROJECT)).warnings,
    }


async def test_a_failing_publish_is_recorded_warned_and_cleared_by_the_next_success(
    engine: Engine, data_dir: Path, reader: ReadService, monkeypatch: pytest.MonkeyPatch
) -> None:
    published = GenerationStore(engine).current()
    assert published is not None
    assert not any(FAILING in w for ws in _warnings(reader, ALL).values() for w in ws)
    ok = reader.sync_status(ALL, PROJECT)["warehouse"]
    assert ok["last_publish_ok"] is True
    assert ok["publish_failing_since"] is None
    assert ok["reason"] is None

    rebuilds = Rebuilds(monkeypatch)
    await _pull_job(_pulls(engine, data_dir))  # returns: the job ends done, its data is in the lake

    assert rebuilds.calls == 1
    state = read_publish_state(engine)
    assert state.failing
    assert state.reason == OPEN_FILE_LIMIT
    assert state.error is not None
    assert "Too many open files" in state.error
    assert GenerationStore(engine).current() == published  # the last good generation keeps serving
    for caller in (ALL, ONE):
        for tool, warnings in _warnings(reader, caller).items():
            [warning] = [w for w in warnings if FAILING in w]
            assert f"generation {published.n}" in warning, tool
            assert "is not visible yet" in warning, tool
            assert OPEN_FILE_LIMIT in warning, tool
    status = reader.sync_status(ONE, PROJECT)
    block = status["warehouse"]
    assert block["generation"] == published.n
    assert block["last_publish_ok"] is False
    assert block["reason"] == OPEN_FILE_LIMIT
    assert block["publish_failing_since"] is not None
    # U-09: MCP gets only the classified reason, never the raw error with another project's lake path
    for answer in (status, reader.mia_overview(ONE), reader.project_overview(ONE, PROJECT)):
        text = json.dumps(answer)
        assert "secret-other-project-app" not in text
        assert "Too many open files" not in text

    rebuilds.failing = False
    await _pull_job(_pulls(engine, data_dir), job_id=2)

    after = read_publish_state(engine)
    assert not after.failing
    assert after.reason is None
    assert after.error is None
    assert after.last_success_at is not None
    current = GenerationStore(engine).current()
    assert current is not None
    assert current.n > published.n
    assert not any(FAILING in w for ws in _warnings(reader, ALL).values() for w in ws)
    assert reader.sync_status(ALL, PROJECT)["warehouse"]["last_publish_ok"] is True


async def test_repeated_identical_failures_cause_at_most_three_rebuilds_in_ten_minutes(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    backoff = PublishBackoff(clock=clock)
    rebuilds = Rebuilds(monkeypatch)
    # the fake clock moves, not the wall clock: Superwall's request pacing would sleep for real
    monkeypatch.setattr(
        pulls_module,
        "make_client",
        lambda domains, transport, rate_limit=None: make_client(domains, transport),
    )
    pulls = _pulls(engine, data_dir, backoff, clock)
    for n in range(50):  # 50 finished jobs within 10 minutes
        await _pull_job(pulls, job_id=n + 1)
        clock.advance(11.9)
    assert clock.now - NOW < timedelta(minutes=10)
    assert rebuilds.calls <= 3
    assert read_publish_state(engine).failing

    # then the waits double while the same error repeats: 10, 20, 40 minutes after the last failure
    calls = rebuilds.calls
    last = NOW + timedelta(seconds=2 * 11.9)  # the third job's failed rebuild
    for wait in (10, 20, 40):
        due = last + timedelta(minutes=wait)
        assert backoff.retry_at() == due
        clock.now = due - timedelta(seconds=1)
        with pytest.raises(PublishDeferredError):
            refresh_warehouse(data_dir, engine, backoff=backoff)
        clock.now = due
        with pytest.raises(duckdb.IOException):
            refresh_warehouse(data_dir, engine, backoff=backoff)
        calls += 1
        assert rebuilds.calls == calls
        last = due

    # a lake maintenance run (or a restart) resets it: the next rebuild is tried at once and succeeds
    backoff.reset()
    rebuilds.failing = False
    refresh_warehouse(data_dir, engine, backoff=backoff)
    assert not read_publish_state(engine).failing
    assert backoff.retry_at() is None


def test_a_different_error_does_not_lift_the_ten_minute_limit(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    backoff = PublishBackoff(clock=clock)
    rebuilds = Rebuilds(monkeypatch)
    errors = [duckdb.IOException(PILOT_ERROR), OSError(28, "No space left on device"), RuntimeError("x")]
    for error in errors:
        rebuilds.error = error
        with pytest.raises(type(error)):
            refresh_warehouse(data_dir, engine, backoff=backoff)
    with pytest.raises(PublishDeferredError):
        refresh_warehouse(data_dir, engine, backoff=backoff)
    assert rebuilds.calls == 3
    assert read_publish_state(engine).reason == OTHER  # the latest failure's reason


def test_a_failed_rebuild_leaves_no_rebuild_tmp_or_wal(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(self: WarehouseBuilder, conn: duckdb.DuckDBPyConnection) -> Any:
        conn.execute("CREATE TABLE IF NOT EXISTS main.half_built AS SELECT 1 AS x")
        raise duckdb.IOException(PILOT_ERROR)

    monkeypatch.setattr(WarehouseBuilder, "build", fail)
    with pytest.raises(duckdb.IOException):
        refresh_warehouse(data_dir, engine)
    tmp = raw.rebuild_tmp(data_dir / WAREHOUSE_FILE)
    assert not tmp.exists()
    assert not tmp.with_name(tmp.name + ".wal").exists()
    assert read_publish_state(engine).reason == OPEN_FILE_LIMIT


def test_the_stored_error_is_redacted(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-publish-state-" + "9f3a7c1e5b"
    REDACTOR.register(secret)
    Rebuilds(monkeypatch, RuntimeError(f"connection string token={secret} rejected"))
    with pytest.raises(RuntimeError):
        refresh_warehouse(data_dir, engine)
    stored = get_setting(engine, ERROR_KEY)
    assert isinstance(stored, str)
    assert "rejected" in stored
    assert secret not in stored  # S-01


def test_reasons_are_classified() -> None:
    assert classify(duckdb.IOException(PILOT_ERROR)) == OPEN_FILE_LIMIT
    assert classify(OSError(24, "Too many open files")) == OPEN_FILE_LIMIT
    assert classify(OSError(28, "No space left on device")) == DISK_FULL
    assert classify(duckdb.IOException("Could not write file: disk is full")) == DISK_FULL
    assert classify(duckdb.BinderException("Referenced column x not found")) == MODEL_ERROR
    assert classify(duckdb.CatalogException("Table y does not exist")) == MODEL_ERROR
    wrapped = RuntimeError("publish failed")
    wrapped.__cause__ = OSError(24, "Too many open files")
    assert classify(wrapped) == OPEN_FILE_LIMIT
    assert classify(ValueError("anything else")) == OTHER
