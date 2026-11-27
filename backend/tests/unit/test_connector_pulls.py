# SPDX-License-Identifier: AGPL-3.0-only

"""P11.13: the app's in-process scheduler pulls the saved connections.

A "Sync now" pull of a fake connector runs in the app (the credential decrypted in the writer, the pull
written to the lake, the warehouse published by the publisher, P11.33) and the connection reaches "Data
available"; a passed connection test plans the first scheduled sync and the scheduler runs it; only active
connections with a saved credential are planned, with the panel's stream settings; a rejected credential
holds the connection (J-09); a connector without a lake pull stops its job with a message instead of
waiting.
"""

import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from mia.app import create_app
from mia.connectors.base.errors import AuthError
from mia.connectors.base.spec import ConnectorSpec, load_spec
from mia.connectors.pulls import ConnectionPulls
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter, PullMeta
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority, StopJob
from mia.state import open_state, state_path
from mia.state.connections import ConnectionStreamStore, credential_record_id
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key
from mia.warehouse.publisher import read_dirty

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"
SPEC: ConnectorSpec = load_spec(EXAMPLE)
_FIELDS: "list[pa.Field[Any]]" = [
    pa.field("source_date", pa.date32()),
    pa.field("campaign_id", pa.string()),
    pa.field("impressions", pa.int64()),
]
SCHEMA = pa.schema(_FIELDS)
TODAY = date(2026, 11, 5)


@dataclass(frozen=True)
class Check:
    message: str


class FakeConnector:
    """A connector of the example declaration: each pull writes one row per day of its window."""

    spec: ClassVar[ConnectorSpec] = SPEC
    id: ClassVar[str] = SPEC.id
    pulls: ClassVar[list[tuple[str, str, date, date]]] = []
    reject: ClassVar[bool] = False

    def __init__(self, credential: dict[str, str] | None = None) -> None:
        self.credential = credential or {}

    async def test_connection(self, credential: dict[str, str]) -> Check:
        return Check("Example Ads answered")

    async def pull_stream_to_lake(
        self, client: Any, writer: LakeWriter, stream: str, start: date, end: date
    ) -> list[Any]:
        if type(self).reject:
            raise AuthError("the token was revoked")
        type(self).pulls.append((self.credential["token"], stream, start, end))
        rows = []
        day = start
        while day <= end:
            rows.append({"source_date": day, "campaign_id": "c-1", "impressions": 10})
            day += timedelta(days=1)
        meta = PullMeta(source=SPEC.id, stream=stream, account_id="act_1", window_start=start, window_end=end)
        return [writer.write_pull(meta, SCHEMA, [pa.RecordBatch.from_pylist(rows, schema=SCHEMA)])]


class NoLakePull:
    """A shipped connector this version cannot pull on a schedule yet (no ``pull_stream_to_lake``)."""

    spec: ClassVar[ConnectorSpec] = SPEC

    def __init__(self, credential: dict[str, str] | None = None) -> None:
        self.credential = credential


@pytest.fixture(autouse=True)
def fresh_fake() -> None:
    FakeConnector.pulls = []
    FakeConnector.reject = False


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _wait(predicate: Any, seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("the scheduler did not get there in time")


@pytest.fixture
def app_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr("mia.app.SCHEDULER_POLL", timedelta(milliseconds=50))
    app = create_app(scheduler=True)
    app.state.connector_specs = {SPEC.id: SPEC}
    app.state.source_connectors = {SPEC.id: FakeConnector()}
    with TestClient(app) as c:
        assert c.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
        ProjectStore(c.app.state.state_engine).add_connection(  # type: ignore[attr-defined]
            "conn-ex", source=SPEC.id, level="account", display_name="Example Ads", status="untested"
        )
        saved = c.put(
            "/api/connections/conn-ex/credential", json={"values": {"token": "tok-1"}}, headers=_headers(c)
        )
        assert saved.status_code == 200
        yield c


def _sync(client: TestClient) -> dict[str, Any]:
    detail = client.get("/api/connections/conn-ex").json()
    sync: dict[str, Any] = detail["connection"]["sync"]
    return sync


def test_a_manual_pull_of_a_fake_connector_runs_and_the_connection_has_data(app_client: TestClient) -> None:
    engine = app_client.app.state.state_engine  # type: ignore[attr-defined]
    assert app_client.app.state.pulls_connectors is True  # type: ignore[attr-defined]
    assert _sync(app_client)["has_data"] is False

    queued = app_client.post("/api/connections/conn-ex/sync", headers=_headers(app_client))
    assert queued.status_code == 200

    _wait(lambda: _sync(app_client)["has_data"] and _sync(app_client)["activity"] == "idle")
    sync = _sync(app_client)
    assert (sync["feeds_done"], sync["feeds_total"], sync["feeds_failed"]) == (2, 2, 0)  # "Data available"
    # the credential was decrypted in the writer and handed to the connector; both feeds were pulled
    assert {(token, stream) for token, stream, _, _ in FakeConnector.pulls} == {
        ("tok-1", "insights_daily_country"),
        ("tok-1", "campaigns"),
    }
    manual = JobQueue(engine).jobs(kind=JobKind.PULL)
    assert {(j.priority, j.status) for j in manual if j.priority == Priority.MANUAL} == {
        (Priority.MANUAL, JobStatus.DONE)
    }
    # the pulls are in the lake and the warehouse was published after them
    lake = app_client.app.state.data_dir / "lake"  # type: ignore[attr-defined]
    assert {r.stream for r in LakeIndex.read(lake).pulls if r.source == SPEC.id} == {
        "insights_daily_country",
        "campaigns",
    }
    _wait(lambda: GenerationStore(engine).current() is not None)


def test_a_passed_connection_test_plans_the_first_scheduled_sync(app_client: TestClient) -> None:
    tested = app_client.post("/api/connections/conn-ex/test", headers=_headers(app_client))
    assert tested.json()["ok"] is True
    # no "Sync now": the scheduler's plan of the now active connection queues and runs the first pulls
    queue = JobQueue(app_client.app.state.state_engine)  # type: ignore[attr-defined]

    def first_pulls_done() -> bool:
        return {(j.stream, j.status) for j in queue.jobs(kind=JobKind.PULL)} == {
            ("insights_daily_country", JobStatus.DONE),
            ("campaigns", JobStatus.DONE),
        }

    _wait(first_pulls_done)
    sync = _sync(app_client)
    assert sync["feeds_done"] == 2
    assert sync["next_run_at"] is not None  # the next scheduled pull is planned
    # P11.14: the history of the day stream is backfilled behind it, newest chunk first
    backfill = queue.jobs(kind=JobKind.BACKFILL)
    assert {j.stream for j in backfill} == {"insights_daily_country"}
    assert backfill[0].window_end == max(j.window_end for j in backfill if j.window_end)


# --- the pull service on its own ---------------------------------------------------------------------------


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    yield opened
    opened.dispose()


def _vault(engine: Engine, master_key_file: Path) -> Vault:
    return Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine))


def _pulls(engine: Engine, data_dir: Path, connectors: dict[str, Any]) -> ConnectionPulls:
    def credential(connection_id: str) -> dict[str, str]:
        if SqliteRecordStore(engine).load(credential_record_id(connection_id)) is None:
            raise LookupError(connection_id)
        return {"token": "tok-1"}

    return ConnectionPulls(
        engine,
        data_dir / "lake",
        credential,
        lambda: connectors,
        clock=lambda: datetime(2026, 11, 5, 12, 0, tzinfo=UTC),
    )


def test_only_active_connections_with_a_credential_are_planned(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    store = ProjectStore(engine)
    vault = _vault(engine, master_key_file)
    store.add_connection("conn-a", source=SPEC.id, level="account", display_name="A")
    store.add_connection("conn-u", source=SPEC.id, level="account", display_name="U", status="untested")
    store.add_connection("conn-demo", source=SPEC.id, level="account", display_name="Demo")  # no credential
    store.add_connection("conn-x", source="unknown_source", level="account", display_name="X")
    for cid in ("conn-a", "conn-u", "conn-x"):
        vault.put(credential_record_id(cid), Secret('{"token": "t"}'))
    ConnectionStreamStore(engine).set_stream(
        "conn-a", "campaigns", declared_every=SPEC.stream("campaigns").schedule.every, enabled=False
    )
    pulls = _pulls(engine, data_dir, {SPEC.id: FakeConnector()})
    assert [(p.source_id, p.stream) for p in pulls.plans()] == [("conn-a", "insights_daily_country")]
    assert set(pulls.handlers()) == {JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL}


async def test_the_scheduled_pull_rereads_from_its_own_last_day(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    store = ProjectStore(engine)
    store.add_connection("conn-a", source=SPEC.id, level="account", display_name="A")
    _vault(engine, master_key_file).put(credential_record_id("conn-a"), Secret('{"token": "t"}'))
    pulls = _pulls(engine, data_dir, {SPEC.id: FakeConnector()})
    stream = SPEC.stream("insights_daily_country")
    queue = JobQueue(engine)
    now = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
    # 04:00 PT on 11-05: the 11-04 file is due at 08:00 PT, so the newest published day is 11-03 (P11.34)
    newest = stream.schedule.newest_published_day(now)
    assert newest == TODAY - timedelta(days=2)

    # a backfill chunk pulls its own window
    window = (date(2026, 10, 1), date(2026, 10, 20))
    job_id = queue.enqueue(
        JobKind.BACKFILL, "conn-a", stream.name, priority=Priority.BACKFILL, now=now, window=window
    )
    assert job_id is not None
    await pulls.handle(
        Job(job_id, JobKind.BACKFILL, "conn-a", stream.name, *window, 40, 1, JobStatus.RUNNING)
    )
    queue.complete(job_id, now)
    # the next scheduled pull re-reads the restatement window before its own newest day
    await pulls.handle(Job(2, JobKind.PULL, "conn-a", stream.name, None, None, 10, 1, JobStatus.RUNNING))
    assert [(s, e) for _, _, s, e in FakeConnector.pulls] == [
        window,
        (date(2026, 10, 20) - timedelta(days=stream.restatement_days), newest),
    ]
    dirty = read_dirty(engine)  # P11.33: each pull marks the lake dirty; the publisher publishes them
    assert dirty is not None
    assert dirty.marks == 2


async def test_a_rejected_credential_holds_the_connection(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    store = ProjectStore(engine)
    store.add_connection("conn-a", source=SPEC.id, level="account", display_name="A")
    _vault(engine, master_key_file).put(credential_record_id("conn-a"), Secret('{"token": "t"}'))
    pulls = _pulls(engine, data_dir, {SPEC.id: FakeConnector()})
    FakeConnector.reject = True
    with pytest.raises(StopJob):
        await pulls.handlers()[JobKind.PULL](
            Job(1, JobKind.PULL, "conn-a", "campaigns", None, None, 10, 1, JobStatus.RUNNING)
        )
    assert store.connection_status("conn-a") == "auth_error"
    assert pulls.held()("conn-a") is True
    assert pulls.plans() == []


async def test_a_connector_without_a_lake_pull_stops_its_job_with_a_reason(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    store = ProjectStore(engine)
    store.add_connection("conn-a", source=SPEC.id, level="account", display_name="A")
    _vault(engine, master_key_file).put(credential_record_id("conn-a"), Secret('{"token": "t"}'))
    pulls = _pulls(engine, data_dir, {SPEC.id: NoLakePull()})
    job = Job(1, JobKind.PULL, "conn-a", "campaigns", None, None, 0, 1, JobStatus.RUNNING)
    with pytest.raises(StopJob, match="can't pull Example Ads"):
        await pulls.handle(job)
    with pytest.raises(StopJob, match="does not exist"):
        await pulls.handle(
            Job(2, JobKind.PULL, "conn-gone", "campaigns", None, None, 0, 1, JobStatus.RUNNING)
        )
