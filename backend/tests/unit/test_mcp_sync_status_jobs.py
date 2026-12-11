# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P11.47: ``sync_status`` tracks a requested sync (docs/mcp/tools.md).

After ``sync_request`` an agent polls ``sync_status(project, job_ids=[...])``: each job reports its queue
state, why a queued job waits (``waiting_for``) and whether its data is visible to queries yet. The warehouse
publisher sets ``jobs.published_generation`` on every done pull that finished before a successful publish's
build started; ``visible`` is that generation being published. Per stream, ``sync_status`` adds the last lake
write, the last published pull of the project's own accounts, ``pending_publish``, ``visible_to_queries``, a
typical run time and ``will_not_sync`` for a stream MIA never pulls as it stands.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import Engine, select

from mia import __version__
from mia.mcp.reader import MAX_JOB_IDS, Caller, ReadError, ReadService
from mia.mcp.sandbox.runner import Worker
from mia.scheduler import JobKind, JobQueue, Priority
from mia.scheduler.model import RATE_LIMITED
from mia.state import open_state
from mia.state.connections import ConnectionStreamStore, record_credential_fields, record_lake_account
from mia.state.generations import GenerationStore
from mia.state.holds import StreamHoldStore, current_basis
from mia.state.projects import ProjectStore
from mia.state.schema import jobs
from mia.warehouse.publisher import Publisher, mark_published_jobs

T0 = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
CALLER_A = Caller("tok_a", ("read", "sync"), ("prj-a",))
CALLER_B = Caller("tok_b", ("read",), ("prj-b",))
STREAM = "campaign_country_daily"


@dataclass(frozen=True)
class _Result:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]


class FakeWorker:
    """A query worker whose generation holds only ``meta.pulls`` (per lake account), for the reader's fixed
    metadata queries; every other query returns nothing."""

    def __init__(self, pulls: list[tuple[Any, ...]] | None = None) -> None:
        # (source, stream, account_id, pulls, last pulled_at[, complete]); an incomplete pull is truncated
        self.pulls = pulls or []

    def query(self, sql: str, **_: Any) -> _Result:
        if "duckdb_columns()" in sql:
            return _Result(("s", "t", "c", "d"), (("meta", "pulls", "source", "VARCHAR"),))
        if "FROM meta.pulls" in sql:
            rows = []
            for src, stream, account, n, at, *rest in self.pulls:
                complete = rest[0] if rest else True
                ms = int(at.timestamp() * 1000)
                day = at.date().isoformat()
                rows.append(
                    (src, stream, account, n, ms, ms if complete else None, "ok", day if complete else None,
                     0 if complete else n, day if complete else None)
                )  # fmt: skip
            return _Result(("source",), tuple(rows))
        return _Result((), ())


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = open_state(tmp_path / "state.sqlite")
    projects = ProjectStore(engine)
    projects.create_project("Project A", project_id="prj-a")
    projects.create_project("Project B", project_id="prj-b")
    # two connections of the same connector, one per project (not a shared account)
    projects.add_connection(
        "conn-meta-a", source="meta_ads", level="project", display_name="A", owner_project_id="prj-a"
    )
    projects.add_connection(
        "conn-meta-b", source="meta_ads", level="project", display_name="B", owner_project_id="prj-b"
    )
    record_lake_account(engine, "conn-meta-a", "meta_ads", "act_a")
    record_lake_account(engine, "conn-meta-b", "meta_ads", "act_b")
    try:
        yield engine
    finally:
        engine.dispose()


def _publish(engine: Engine, clock: Clock) -> int:
    """A successful publish through the publisher: a new generation is recorded and switched to."""
    store = GenerationStore(engine, clock=clock)

    def refresh(_: Engine) -> int:
        return store.record_and_switch(store.next_number(), 1).n

    return Publisher(refresh, Path("/nonexistent-lake"), clock=clock).publish(engine)


def _reader(engine: Engine, clock: Clock, worker: FakeWorker | None = None) -> ReadService:
    w = cast("Worker", worker or FakeWorker())
    return ReadService(lambda: engine, lambda: w, clock=clock)


def _job(
    reader: ReadService, job_id: int, caller: Caller = CALLER_A, project: str = "prj-a"
) -> dict[str, Any]:
    [job] = reader.sync_status(caller, project, job_ids=[job_id])["jobs"]
    return dict(job)


def test_a_requested_job_goes_queued_running_done_and_turns_visible_after_a_publish(engine: Engine) -> None:
    clock = Clock()
    _publish(engine, clock)  # generation 1, before the request
    queue = JobQueue(engine)
    job_id = queue.enqueue(JobKind.PULL, "conn-meta-a", STREAM, priority=Priority.MANUAL, now=clock.now)
    assert job_id is not None
    reader = _reader(engine, clock)

    queued = _job(reader, job_id)
    assert (queued["status"], queued["waiting_for"], queued["visible"]) == ("queued", "source slot", False)
    assert (queued["connection_id"], queued["source"], queued["stream"]) == (
        "conn-meta-a",
        "meta_ads",
        STREAM,
    )
    assert queued["priority"] == int(Priority.MANUAL)

    clock.now += timedelta(seconds=5)
    assert queue.claim(job_id, clock.now)
    running = _job(reader, job_id)
    assert (running["status"], running["waiting_for"], running["visible"]) == ("running", None, False)

    clock.now += timedelta(seconds=40)
    queue.complete(job_id, clock.now)
    done = _job(reader, job_id)
    assert (done["status"], done["published_generation"], done["visible"]) == ("done", None, False)
    [stream] = [s for s in reader.sync_status(CALLER_A, "prj-a")["streams"] if s["stream"] == STREAM]
    assert stream["pending_publish"] is True
    assert stream["last_job_finished_at"] == "2026-11-27T10:00:45Z"
    assert stream["typical_seconds"] == 40

    clock.now += timedelta(seconds=10)
    generation = _publish(engine, clock)
    published = _job(reader, job_id)
    assert (published["published_generation"], published["visible"]) == (generation, True)
    [stream] = [s for s in reader.sync_status(CALLER_A, "prj-a")["streams"] if s["stream"] == STREAM]
    assert stream["pending_publish"] is False


def test_a_job_finishing_after_the_build_started_waits_for_the_next_publish(engine: Engine) -> None:
    queue = JobQueue(engine)
    job_id = queue.enqueue(JobKind.PULL, "conn-meta-a", STREAM, priority=Priority.MANUAL, now=T0)
    assert job_id is not None
    assert queue.claim(job_id, T0)
    queue.complete(job_id, T0 + timedelta(minutes=2))
    assert mark_published_jobs(engine, 7, T0 + timedelta(minutes=1)) == 0  # the build started first
    assert mark_published_jobs(engine, 8, T0 + timedelta(minutes=3)) == 1
    assert mark_published_jobs(engine, 9, T0 + timedelta(minutes=4)) == 0  # the first generation stays
    with engine.connect() as conn:
        assert conn.execute(select(jobs.c.published_generation)).scalar_one() == 8


def test_another_projects_job_is_not_found_with_no_detail(engine: Engine) -> None:
    clock = Clock()
    queue = JobQueue(engine)
    b_job = queue.enqueue(JobKind.PULL, "conn-meta-b", STREAM, priority=Priority.MANUAL, now=T0)
    assert b_job is not None
    reader = _reader(engine, clock)
    assert _job(reader, b_job) == {"job_id": b_job, "status": "not_found"}
    assert _job(reader, 999_999) == {"job_id": 999_999, "status": "not_found"}
    assert _job(reader, b_job, CALLER_B, "prj-b")["status"] == "queued"
    with pytest.raises(ReadError, match="at most 50"):
        reader.sync_status(CALLER_A, "prj-a", job_ids=list(range(1, MAX_JOB_IDS + 2)))


def test_waiting_for_names_the_rate_limit_the_retry_and_the_hold(engine: Engine) -> None:
    clock = Clock()
    queue = JobQueue(engine)
    reader = _reader(engine, clock)
    limited = queue.enqueue(JobKind.PULL, "conn-meta-a", STREAM, priority=Priority.MANUAL, now=T0)
    assert limited is not None
    assert queue.claim(limited, T0)
    queue.retry(limited, T0 + timedelta(minutes=30), "HTTP 429", error_kind=RATE_LIMITED)
    assert _job(reader, limited)["waiting_for"] == "rate limit until 2026-11-27T10:30:00Z"

    retried = queue.enqueue(JobKind.PULL, "conn-meta-a", "ads_daily", priority=Priority.MANUAL, now=T0)
    assert retried is not None
    assert queue.claim(retried, T0)
    queue.retry(retried, T0 + timedelta(minutes=5), "HTTP 503")
    assert _job(reader, retried)["waiting_for"] == "retry after 2026-11-27T10:05:00Z"

    StreamHoldStore(engine).hold(
        "conn-meta-a",
        STREAM,
        kind="permission",
        reason="HTTP 403: the token lacks ads_read",
        basis=current_basis(engine, "conn-meta-a", __version__),
        now=T0,
    )
    assert _job(reader, limited)["waiting_for"] == "source held: HTTP 403: the token lacks ads_read"


def test_streams_that_never_sync_say_why(engine: Engine) -> None:
    clock = Clock()
    StreamHoldStore(engine).hold(
        "conn-meta-a",
        STREAM,
        kind="permission",
        reason="HTTP 403: the token lacks ads_read",
        basis=current_basis(engine, "conn-meta-a", __version__),
        now=T0,
    )
    ConnectionStreamStore(engine).set_stream(
        "conn-meta-a", "ads_daily", min_every=timedelta(hours=1), enabled=False
    )
    streams = {
        (s["connection_id"], s["stream"]): s
        for s in _reader(engine, clock).sync_status(CALLER_A, "prj-a")["streams"]
    }
    held = streams[("conn-meta-a", STREAM)]
    assert held["health"] == "needs_attention"
    assert held["will_not_sync"] == "held (permission): HTTP 403: the token lacks ads_read"
    assert streams[("conn-meta-a", "ads_daily")]["will_not_sync"] == "the data feed is off"
    assert not [k for k in streams if k[0] == "conn-meta-b"]


def test_a_project_sees_only_its_own_accounts_pulls(engine: Engine) -> None:
    clock = Clock()
    _publish(engine, clock)
    worker = FakeWorker(
        [
            ("meta_ads", STREAM, "act_a", 3, T0 - timedelta(hours=5)),
            ("meta_ads", STREAM, "act_b", 40, T0 - timedelta(hours=1)),
        ]
    )
    reader = _reader(engine, clock, worker)
    [a] = [s for s in reader.sync_status(CALLER_A, "prj-a")["streams"] if s["source"] == "meta_ads"]
    assert (a["pulls"], a["last_pull"]) == (3, "2026-11-27T05:00:00Z")
    assert a["last_published_at"] == "2026-11-27T05:00:00Z"
    assert a["visible_to_queries"] is True
    [b] = [s for s in reader.sync_status(CALLER_B, "prj-b")["streams"] if s["source"] == "meta_ads"]
    assert (b["pulls"], b["last_pull"]) == (40, "2026-11-27T09:00:00Z")
    everything = Caller("tok_all", ("read",), None)
    # P14.15: the portfolio lists each connection's own row, never one merged row per connector
    both = {
        s["connection_id"]: (s["pulls"], s["last_pull"])
        for s in reader.sync_status(everything, "portfolio")["streams"]
        if s["source"] == "meta_ads"
    }
    assert both == {"conn-meta-a": (3, "2026-11-27T05:00:00Z"), "conn-meta-b": (40, "2026-11-27T09:00:00Z")}


def test_one_row_per_connection_stream(engine: Engine) -> None:
    """P14.15: one row per (connection, stream): the lake pulls of a connection's own accounts and its jobs
    meet in the same row, keyed by ``connection_id``, with ``source`` the connector. A stream whose only pull
    is truncated is not visible; a GA4 agent report of ``<property>:<report>`` belongs to the property's
    connection (``mia.lake.accounts.account_family``)."""
    clock = Clock()
    _publish(engine, clock)
    ProjectStore(engine).add_connection(
        "conn-ga4-a", source="ga4", level="project", display_name="GA4", owner_project_id="prj-a"
    )
    record_lake_account(engine, "conn-ga4-a", "ga4", "312345678")
    queue = JobQueue(engine)
    for stream in (STREAM, "ads_daily"):
        job_id = queue.enqueue(JobKind.PULL, "conn-meta-a", stream, priority=Priority.MANUAL, now=T0)
        assert job_id is not None
        assert queue.claim(job_id, T0)
        queue.complete(job_id, T0 + timedelta(seconds=30))
    worker = FakeWorker(
        [
            ("meta_ads", STREAM, "act_a", 3, T0 - timedelta(hours=5)),
            ("meta_ads", "ads_daily", "act_a", 1, T0 - timedelta(hours=4), False),
            ("meta_ads", STREAM, "act_b", 40, T0 - timedelta(hours=1)),
            ("ga4", "agent_reports", "312345678:agent_x", 4, T0 - timedelta(hours=2)),
        ]
    )
    reader = _reader(engine, clock, worker)
    rows = reader.sync_status(CALLER_A, "prj-a")["streams"]
    keys = [(r["connection_id"], r["stream"]) for r in rows]
    assert len(keys) == len(set(keys)), keys
    by_key = {(r["connection_id"], r["stream"]): r for r in rows}

    [pulled] = [r for r in rows if r["stream"] == STREAM]
    assert (pulled["connection_id"], pulled["source"]) == ("conn-meta-a", "meta_ads")
    assert pulled["pulls"] == 3
    assert pulled["covered_through"] is not None
    assert pulled["health"] == "ok"
    assert pulled["visible_to_queries"] is True
    assert not [r for r in rows if r["source"] == "meta_ads" and r["health"] == "never_synced"]
    assert not [r for r in rows if r["source"] in ("conn-meta-a", "conn-ga4-a")]

    truncated = by_key[("conn-meta-a", "ads_daily")]
    assert truncated["pulls"] == 1
    assert truncated["visible_to_queries"] is False
    assert truncated["last_published_at"] is None

    agent = by_key[("conn-ga4-a", "agent_reports")]
    assert (agent["source"], agent["pulls"]) == ("ga4", 4)
    assert agent["visible_to_queries"] is True
    assert agent["last_published_at"] == "2026-11-27T08:00:00Z"


GAP_STREAM = "subscription_event_daily"
UTF8_ERROR = "BadResponse: SUBSCRIPTION_EVENT 2026-06-09: the report is not UTF-8 text"


def _open_gap(engine: Engine, day: str, *, connection: str = "conn-meta-a") -> None:
    from mia.state.schema import gaps

    with engine.begin() as conn:
        conn.execute(
            gaps.insert().values(
                source_id=connection,
                stream=GAP_STREAM,
                source_date=day,
                status="open",
                reason="missing day the source still holds",
                detected_at="2026-11-20T02:00:00Z",
                updated_at="2026-11-20T02:00:00Z",
            )
        )


def _finished(engine: Engine, kind: JobKind, day: str | None, at: datetime, error: str | None = None) -> int:
    queue = JobQueue(engine)
    window = None if day is None else (date.fromisoformat(day), date.fromisoformat(day))
    job_id = queue.enqueue(kind, "conn-meta-a", GAP_STREAM, priority=Priority.GAP_FILL, now=at, window=window)
    assert job_id is not None
    assert queue.claim(job_id, at)
    if error is None:
        queue.complete(job_id, at)
    else:
        queue.fail(job_id, at, error)
    return job_id


def test_open_gap_dates_and_fill_error(engine: Engine) -> None:
    """P14.16: an open gap's date and its gap fill's error text reach the agent (sync_status and the
    overview warning), with coverage 'gaps_open'; health stays the incremental lane's."""
    clock = Clock()
    _open_gap(engine, "2026-06-09")
    _finished(engine, JobKind.GAP_FILL, "2026-06-09", T0 - timedelta(hours=3), UTF8_ERROR)
    reader = _reader(engine, clock)
    [row] = [
        s
        for s in reader.sync_status(CALLER_A, "prj-a")["streams"]
        if (s["connection_id"], s["stream"]) == ("conn-meta-a", GAP_STREAM)
    ]
    assert row["open_gap_count"] == 1
    [gap] = row["open_gaps"]
    assert gap["source_date"] == "2026-06-09"
    assert gap["fill_attempts"] == 1
    assert "not UTF-8 text" in gap["last_fill_error"]
    assert "not UTF-8 text" in row["history_last_error"]
    assert row["coverage"] == "gaps_open"
    overview = reader.mia_overview(CALLER_A)
    [warning] = [w for w in overview["warnings"] if GAP_STREAM in w]
    assert "2026-06-09" in warning
    assert "gap fill failing since 2026-11-27T07:00:00Z" in warning
    project = reader.project_overview(CALLER_A, "prj-a")
    assert [w for w in project["warnings"] if "2026-06-09" in w]
    # another project never sees the gap or its error (U-09)
    assert not [s for s in reader.sync_status(CALLER_B, "prj-b")["streams"] if s["stream"] == GAP_STREAM]
    assert not [w for w in reader.mia_overview(CALLER_B)["warnings"] if "2026-06-09" in w]


def test_gap_fill_failure_is_visible(engine: Engine) -> None:
    """P14.16: a stream whose daily pull succeeds but whose gap fill fails reads health ok (incremental
    lane, P11.37) and still shows the open date and the newest history error; a later successful gap fill
    clears the history error."""
    clock = Clock()
    _open_gap(engine, "2026-06-09")
    _finished(engine, JobKind.PULL, None, T0 - timedelta(hours=5))
    _finished(engine, JobKind.GAP_FILL, "2026-06-09", T0 - timedelta(hours=4), UTF8_ERROR)
    reader = _reader(engine, clock)

    def row() -> dict[str, Any]:
        [found] = [s for s in reader.sync_status(CALLER_A, "prj-a")["streams"] if s["stream"] == GAP_STREAM]
        return dict(found)

    failing = row()
    assert failing["health"] == "ok"
    assert [g["source_date"] for g in failing["open_gaps"]] == ["2026-06-09"]
    assert "not UTF-8 text" in failing["history_last_error"]
    assert failing["coverage"] == "gaps_open"
    _finished(engine, JobKind.BACKFILL, "2026-05-01", T0 - timedelta(hours=2))
    cleared = row()
    assert cleared["history_last_error"] is None
    assert cleared["history_error_kind"] is None


def test_a_source_filter_with_no_connection_in_scope_says_why(engine: Engine) -> None:
    """P15.08: a ``source`` that matches no connection of the scope keeps ``streams == []`` and says why in
    one warning naming the scope's own connectors, never a foreign or unbound connection (U-09)."""
    ProjectStore(engine).add_connection("conn-gads", source="google_ads", level="account", display_name="GA")
    record_lake_account(engine, "conn-gads", "google_ads", "cust_1")
    reader = _reader(engine, Clock())
    for source in ("google_ads", "meta_adz"):
        result = reader.sync_status(CALLER_A, "prj-a", source=source)
        assert result["streams"] == []
        [warning] = [w for w in result["warnings"] if "no connection of" in w]
        assert f"no connection of '{source}' is used by project prj-a" in warning
        assert "meta_ads" in warning
        text = repr(result)
        assert "conn-gads" not in text
        assert "conn-meta-b" not in text
    # a filter that matches a connection of the project gives no such warning
    matched = reader.sync_status(CALLER_A, "prj-a", source="meta_ads")
    assert not [w for w in matched["warnings"] if "no connection of" in w]
    # portfolio scope with an unknown connector: the same warning without the project part
    everything = Caller("tok_all", ("read",), None)
    portfolio = reader.sync_status(everything, "portfolio", source="meta_adz")
    assert portfolio["streams"] == []
    [warning] = [w for w in portfolio["warnings"] if "no connection of" in w]
    assert "no connection of 'meta_adz'" in warning
    assert "project" not in warning.split(";")[0]


def _done_pull(engine: Engine, source_id: str, stream: str, at: datetime) -> None:
    queue = JobQueue(engine)
    job_id = queue.enqueue(JobKind.PULL, source_id, stream, priority=Priority.MANUAL, now=at)
    assert job_id is not None
    assert queue.claim(job_id, at)
    queue.complete(job_id, at + timedelta(seconds=10))


def test_scan_substreams_name_their_writer_and_count_recent_jobs(engine: Engine) -> None:
    """P15.09: a RevenueCat scan sub-stream names the job that writes its pulls (``written_by``), and every
    row gives the last week's job counts (``jobs_recent``) next to the lifetime ones (``jobs``), so old no-op
    jobs of streams that are now unscheduled no longer read as the jobs behind the pulls."""
    from mia.connectors.revenuecat.connector import RevenueCatConnector

    clock = Clock()
    _publish(engine, clock)
    projects = ProjectStore(engine)
    projects.add_connection(
        "rc-a", source="revenuecat", level="project", display_name="RC", owner_project_id="prj-a"
    )
    projects.bind("prj-a", "rc-a", "rc_project", "proj1")
    record_lake_account(engine, "rc-a", "revenuecat", "proj1")
    # a saved credential with no export bucket: transactions cannot pull (P11.52, as on the pilot)
    record_credential_fields(engine, "rc-a", {"secret_key": "sk_x"})
    worker = FakeWorker(
        [
            ("revenuecat", "customers", "proj1", 3, T0 - timedelta(hours=1)),
            ("revenuecat", "subscriptions", "proj1", 3, T0 - timedelta(hours=1)),
        ]
    )
    reader = _reader(engine, clock, worker)
    connector = RevenueCatConnector()
    reader.configure_sources(lambda: {"revenuecat": connector.spec}, lambda: {"revenuecat": connector})
    for hours in (2, 10, 20):
        _done_pull(engine, "rc-a", "customers", T0 - timedelta(hours=hours))
    for n in range(5):
        _done_pull(engine, "rc-a", "subscriptions", T0 - timedelta(days=20, minutes=n))
    for n in range(4):
        _done_pull(engine, "rc-a", "transactions", T0 - timedelta(days=20, minutes=n))

    status = reader.sync_status(CALLER_A, "prj-a")
    rows = {s["stream"]: s for s in status["streams"] if s["connection_id"] == "rc-a"}
    subscriptions = rows["subscriptions"]
    assert subscriptions["written_by"] == "customers"
    assert subscriptions["pulls"] == 3
    assert subscriptions["jobs_recent"] == {}
    assert subscriptions["jobs"] == {"pull_done": 5}
    assert subscriptions["will_not_sync"] == "written by the customers job; see that row for its jobs"
    customers = rows["customers"]
    assert customers["written_by"] is None
    assert customers["jobs_recent"] == {"pull_done": 3}
    transactions = rows["transactions"]
    assert transactions["health"] == "not_scheduled"
    assert transactions["jobs_recent"] == {}
    assert transactions["jobs"] == {"pull_done": 4}
    # the overview's stream rows name the writer too
    overview = {
        s["stream"]: s for s in reader.mia_overview(CALLER_A)["streams"] if s["connection_id"] == "rc-a"
    }
    assert overview["subscriptions"]["written_by"] == "customers"
    assert overview["customers"]["written_by"] is None
