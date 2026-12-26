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
from mia.connectors.base.spec import AuthType, ConnectorSpec, load_spec
from mia.connectors.pulls import ConnectionPulls, shipped_connectors
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter, PullMeta
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority, RetryLater, StopJob
from mia.state import open_state, state_path
from mia.state.connections import ConnectionStreamStore, credential_record_id
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key
from mia.warehouse.publisher import read_dirty
from tests._admin_setup import setup_code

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


def _wait(predicate: Any, seconds: float = 300) -> None:
    """Polls until ``predicate`` holds; the deadline only bounds a hang (a loaded K2 host passed 60 s)."""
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
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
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

    def settled() -> bool:  # one snapshot: data published, nothing queued or running
        sync = _sync(app_client)
        return bool(sync["has_data"]) and sync["activity"] == "idle"

    _wait(settled)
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
        "conn-a", "campaigns", min_every=SPEC.stream("campaigns").schedule.every, enabled=False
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


async def test_a_pull_job_keeps_the_rows_its_pull_recorded(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    """P24.18: the run history's Rows is the source-reported row count of the pull the job wrote; a job
    that recorded no pull, like every job older than revision 0046, reads ``None``."""
    store = ProjectStore(engine)
    store.add_connection("conn-a", source=SPEC.id, level="account", display_name="A")
    _vault(engine, master_key_file).put(credential_record_id("conn-a"), Secret('{"token": "t"}'))
    pulls = _pulls(engine, data_dir, {SPEC.id: FakeConnector()})
    stream = SPEC.stream("insights_daily_country")
    queue = JobQueue(engine)
    now = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
    window = (date(2026, 10, 1), date(2026, 10, 3))  # three days: the fake returns one row per day
    job_id = queue.enqueue(
        JobKind.BACKFILL, "conn-a", stream.name, priority=Priority.BACKFILL, now=now, window=window
    )
    assert job_id is not None
    assert queue.claim(job_id, now)
    await pulls.handle(
        Job(job_id, JobKind.BACKFILL, "conn-a", stream.name, *window, 40, 1, JobStatus.RUNNING)
    )
    queue.complete(job_id, now)
    assert sum(r.rows for r in LakeIndex.read(data_dir / "lake").pulls) == 3

    # a job finished without a recorded pull (as every job before revision 0046 reads): no count
    old = (date(2026, 9, 1), date(2026, 9, 3))
    old_id = queue.enqueue(
        JobKind.BACKFILL, "conn-a", stream.name, priority=Priority.BACKFILL, now=now, window=old
    )
    assert old_id is not None
    assert queue.claim(old_id, now)
    queue.complete(old_id, now + timedelta(seconds=1))

    runs = {r.job_id: r.rows for r in ConnectionStreamStore(engine).recent_runs("conn-a")}
    assert runs == {job_id: 3, old_id: None}


async def test_a_rejected_credential_holds_the_connection(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    store = ProjectStore(engine)
    store.add_connection("conn-a", source=SPEC.id, level="account", display_name="A")
    _vault(engine, master_key_file).put(credential_record_id("conn-a"), Secret('{"token": "t"}'))
    pulls = _pulls(engine, data_dir, {SPEC.id: FakeConnector()})
    FakeConnector.reject = True
    handler = pulls.handlers()[JobKind.PULL]
    # P15.02 (owner decision 2026-12-09): the first two 401s only retry their jobs; the third from
    # distinct jobs within the hour puts the connection on auth_error
    for job_id in (1, 2):
        job = Job(job_id, JobKind.PULL, "conn-a", "campaigns", None, None, 10, 1, JobStatus.RUNNING)
        with pytest.raises(RetryLater):
            await handler(job)
        assert store.connection_status("conn-a") != "auth_error"
        assert pulls.held()("conn-a") is False
    with pytest.raises(StopJob):
        await handler(Job(3, JobKind.PULL, "conn-a", "campaigns", None, None, 10, 1, JobStatus.RUNNING))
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


# --- P14.08: a connector the panel can connect also syncs ---------------------------------------------------

NOT_SYNCING_YET = frozenset({"meta_ads", "tiktok_ads", "adapty", "bigquery_bridge"})
"""The shipped card connectors without a scheduler entry point yet (P14.08 default: marked, not hidden)."""


def test_every_card_connector_is_schedulable() -> None:
    """P14.08: every shipped connector with a source card and declared streams either pulls through the app's
    scheduler (``pull_stream_to_lake``) or is marked not schedulable, so the panel says "Not syncing in this
    version" and refuses to save it. AdMob (the owner's ad revenue path) syncs."""
    from mia.connectors.base.card import syncs_on_schedule
    from mia.panel_api.sources import CARD_CATEGORIES

    unmarked: list[str] = []
    both: list[str] = []
    not_syncing: set[str] = set()
    shipped = shipped_connectors()  # every registry connector with a declaration, by connector id
    assert "admob" in shipped
    for connector in shipped.values():
        spec: ConnectorSpec = connector.spec
        if spec.category not in CARD_CATEGORIES or spec.auth.type is AuthType.NONE or not spec.streams:
            continue
        pulls = getattr(connector, "pull_stream_to_lake", None) is not None
        marked = not syncs_on_schedule(connector)
        if not pulls and not marked:
            unmarked.append(spec.id)
        if pulls and marked:
            both.append(spec.id)
        if marked:
            not_syncing.add(spec.id)
    assert unmarked == [], "a card connector without pull_stream_to_lake must be marked schedulable = False"
    assert both == [], "a connector that pulls on schedule must not be marked not schedulable"
    assert not_syncing == NOT_SYNCING_YET
    assert "admob" not in not_syncing


# --- P14.06: the built-in ECB reference rates -------------------------------------------------------------


def _real_source(engine: Engine, master_key_file: Path, connection_id: str = "conn-real") -> None:
    """The install's first real source: a connection outside the demo set with a sealed fake credential."""
    ProjectStore(engine).add_connection(connection_id, source=SPEC.id, level="account", display_name="Real")
    _vault(engine, master_key_file).put(credential_record_id(connection_id), Secret('{"token": "t"}'))


async def test_builtin_ecb_is_planned_and_pulls_without_credential(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    """A fresh connect-mode install gets the built-in ECB connection at app start. P24.85 (requirement
    changed: it used to pull at once): it is not planned while the install holds no real source; once one
    is connected it is planned without a credential, its first queued backfill chunk pulls through the fake
    ECB API into the lake, and after a publish core.fx_rates has rows in a project scope."""
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.connectors.ecb_fx.fake import FakeEcbApi
    from mia.mcp.sandbox.compiler import Relations, Scope, compile_query
    from mia.state.builtin import BUILTIN_ECB_FX, ensure_builtin_connections
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY
    from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
    from mia.warehouse.graph import models_dir

    set_setting(engine, MODE_KEY, "connect")
    connectors: dict[str, Any] = {"ecb_fx": EcbFxConnector()}
    assert ensure_builtin_connections(engine, connectors) == [BUILTIN_ECB_FX]
    assert ensure_builtin_connections(engine, connectors) == []  # idempotent: an app restart adds nothing
    (connection,) = ProjectStore(engine).snapshot().connections
    assert (connection.connection_id, connection.source, connection.level) == (
        BUILTIN_ECB_FX,
        "ecb_fx",
        "account",
    )
    assert connection.owner_project_id is None
    assert connection.status == "active"

    def no_credential(connection_id: str) -> dict[str, str]:
        raise LookupError(connection_id)  # the ECB needs none; a lookup would be a bug

    pulls = ConnectionPulls(
        engine,
        data_dir / "lake",
        no_credential,
        lambda: connectors,
        transport=FakeEcbApi(),
        clock=lambda: datetime(2026, 11, 5, 18, 0, tzinfo=UTC),
    )
    assert pulls.plans() == []  # no real source yet: nothing is planned and nothing queued
    assert JobQueue(engine).jobs(source_id=BUILTIN_ECB_FX) == []
    _real_source(engine, master_key_file)
    assert (BUILTIN_ECB_FX, "daily_rates") in [(p.source_id, p.stream) for p in pulls.plans()]
    chunks = JobQueue(engine).jobs(kind=JobKind.BACKFILL, source_id=BUILTIN_ECB_FX)
    assert len(chunks) == 31  # 11000 days in 366-day chunks
    newest = max(chunks, key=lambda j: j.window_end or date.min)
    await pulls.handle(newest)
    records = [r for r in LakeIndex.read(data_dir / "lake").pulls if r.source == "ecb_fx"]
    assert records
    assert {(r.stream, r.account_id) for r in records} == {("daily_rates", "ecb")}

    ProjectStore(engine).create_project("Alpha", project_id="p1")
    target = data_dir / "mia.duckdb"
    graph, catalog = load_models(models_dir()), load_catalog(catalog_dir())
    rebuild_warehouse(data_dir / "lake", target, graph, catalog, ProjectStore(engine).snapshot())
    import duckdb

    with duckdb.connect(str(target), read_only=True) as conn:
        rows = conn.execute(
            "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
            "FROM information_schema.columns GROUP BY ALL"
        ).fetchall()
        compiled = compile_query(
            "SELECT count(*) FROM core.fx_rates", Scope("p1"), Relations.from_columns(dict(rows))
        )
        (count,) = conn.execute(compiled.sql).fetchone() or (0,)
    assert count > 0


async def test_queued_builtin_chunks_are_dropped_once_the_install_holds_only_demo_data(
    engine: Engine, data_dir: Path
) -> None:
    """P24.85: chunks queued before the demo was chosen (or by an older version) pull nothing: the handler
    drops them before any client is built, and the planner drops the rest of the built-in's queue."""
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.connectors.ecb_fx.fake import FakeEcbApi
    from mia.scheduler.runner import DropJob
    from mia.state.builtin import BUILTIN_ECB_FX, ensure_builtin_connections
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY

    set_setting(engine, MODE_KEY, "connect")
    connectors: dict[str, Any] = {"ecb_fx": EcbFxConnector()}
    ensure_builtin_connections(engine, connectors)
    ecb = FakeEcbApi()
    sent: list[str] = []

    async def counting(request: Any) -> Any:
        sent.append(request.url)
        return await ecb(request)

    pulls = ConnectionPulls(
        engine,
        data_dir / "lake",
        lambda cid: {},
        lambda: connectors,
        transport=counting,
        clock=lambda: datetime(2026, 11, 5, 18, 0, tzinfo=UTC),
    )
    # what the walkthrough install had: the 31 history chunks queued while no mode or source existed
    pulls._enqueue_history(BUILTIN_ECB_FX, EcbFxConnector().spec.stream("daily_rates"))
    chunks = JobQueue(engine).jobs(kind=JobKind.BACKFILL, source_id=BUILTIN_ECB_FX)
    assert len(chunks) == 31
    set_setting(engine, MODE_KEY, "demo")
    newest = max(chunks, key=lambda j: j.window_end or date.min)
    with pytest.raises(DropJob, match="holds no real source yet"):
        await pulls.handle(newest)
    assert sent == []
    assert not [r for r in LakeIndex.read(data_dir / "lake").pulls if r.source == "ecb_fx"]
    assert JobQueue(engine).jobs(status=JobStatus.QUEUED, source_id=BUILTIN_ECB_FX) == []
    assert pulls.plans() == []
    assert JobQueue(engine).jobs(status=JobStatus.QUEUED, source_id=BUILTIN_ECB_FX) == []


def test_a_demo_install_with_a_real_connection_plans_the_builtin(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    """P24.85: the predicate is the facts, not the mode: a demo install that gets a real source pulls the
    built-in rates too."""
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.state.builtin import BUILTIN_ECB_FX, builtin_pulls_on, ensure_builtin_connections
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY

    connectors: dict[str, Any] = {"ecb_fx": EcbFxConnector(), SPEC.id: FakeConnector()}
    ensure_builtin_connections(engine, connectors)  # added before any mode is chosen
    set_setting(engine, MODE_KEY, "demo")
    pulls = ConnectionPulls(engine, data_dir / "lake", lambda cid: {"token": "t"}, lambda: connectors)
    assert not builtin_pulls_on(engine)
    assert BUILTIN_ECB_FX not in {p.source_id for p in pulls.plans()}
    _real_source(engine, master_key_file)
    assert builtin_pulls_on(engine)
    assert BUILTIN_ECB_FX in {p.source_id for p in pulls.plans()}


def test_a_demo_install_gets_no_builtin_connection(engine: Engine) -> None:
    """The demo lake holds synthetic rates under the account ``ecb``; a real backfill would replace them."""
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.state.builtin import ensure_builtin_connections
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY

    set_setting(engine, MODE_KEY, "demo")
    assert ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()}) == []
    assert ProjectStore(engine).snapshot().connections == ()


def test_the_app_adds_the_builtin_ecb_connection_at_start_and_pulls_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The writer adds the built-in connection before its scheduler starts. P24.85 (requirement changed: it
    used to pull at once): nothing is queued while the install holds no real source; once one is connected
    the scheduler pulls it without a credential (an offline ECB: the fake API instead of the network)."""
    from mia.connectors.base.http import make_client
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.connectors.ecb_fx.fake import FakeEcbApi
    from mia.state.builtin import BUILTIN_ECB_FX

    class OfflineEcb(EcbFxConnector):
        async def pull_stream_to_lake(
            self, client: Any, writer: LakeWriter, stream: str, start: date, end: date
        ) -> list[Any]:
            offline = make_client(self.egress_domains, FakeEcbApi())
            return await super().pull_stream_to_lake(offline, writer, stream, start, end)

    monkeypatch.setattr("mia.app.SCHEDULER_POLL", timedelta(milliseconds=50))
    monkeypatch.setattr("mia.app.ADD_BUILTINS", True)
    app = create_app(scheduler=True)
    app.state.source_connectors = {"ecb_fx": OfflineEcb()}
    with TestClient(app) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        assert [c.connection_id for c in ProjectStore(engine).snapshot().connections] == [BUILTIN_ECB_FX]
        queue = JobQueue(engine)
        time.sleep(0.5)  # several scheduler ticks
        assert queue.jobs(source_id=BUILTIN_ECB_FX) == []
        ProjectStore(engine).add_connection(  # the first real source; its own pulls need a credential
            "conn-real", source=SPEC.id, level="account", display_name="Real", status="untested"
        )
        _wait(lambda: bool(queue.jobs(status=JobStatus.DONE, source_id=BUILTIN_ECB_FX)))
        # the built-in source is always on: the panel cannot disconnect it
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        refused = client.delete(f"/api/connections/{BUILTIN_ECB_FX}", headers=_headers(client))
        assert refused.status_code == 409
        assert ProjectStore(engine).connection_status(BUILTIN_ECB_FX) == "active"
