# SPDX-License-Identifier: AGPL-3.0-only

"""scn_agent_recovers_auth_error (P16.21, J-09 agent path): the 2026-12-09 incident, fixed over MCP alone.

An App Store Connect connection is pulled by a scheduler through ``credential_guard`` against the fake API.
Then Apple rejects the key for a while (HTTP 401) and accepts it again, as it did in the pilot:

1. two jobs (the scheduled pull and a gap fill) get three 401 strikes within the hour (P15.02): the first two
   only retry, the third puts the connection on ``auth_error`` and the stream is held; days pass unpulled;
2. the agent (an ``McpAgent`` with a ``sync`` token for the project, no panel session) reads ``sync_status``:
   the connection row names ``auth_error`` and its cause, the held stream needs attention;
3. it calls ``connection_test``: the saved key passes, the status is ``active`` again and the hold is gone;
4. it calls ``sync_request`` for the stream, the pull re-reads from its last successful day and the next
   daily gap scan closes every gap: every day from the connection date through the newest published day is
   in the lake, and ``sync_status`` reports the connection as recovered.

Throughout, the agent client requested ``/mcp`` only (never ``/api``), and no key text reached a tool result.
"""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.app_store_connect.fake import FakeAppStoreConnectApi, docs_credential, docs_key
from mia.connectors.base import make_client, pull_window
from mia.connectors.base.jobs import AUTH_ERROR, AuthStrikes, credential_guard, credential_hold
from mia.lake.coverage import ConnectionLake, LakeCoverage
from mia.lake.writer import LakeWriter
from mia.mcp.server import apply_public_url
from mia.mcp.tokens import TokenStore
from mia.scheduler import BucketPolicy, Job, JobKind, JobQueue, JobStatus, Priority, Scheduler
from mia.state import SqliteRecordStore
from mia.state.connections import credential_record_id
from mia.state.holds import StreamHoldStore
from mia.state.projects import ProjectStore
from mia.state.settings import set_public_url
from mia.vault import Secret, Vault
from tests._admin_setup import setup_code
from tests.scenarios._mcp_agent import AGENT, CLIENT_HEADER, McpAgent, Recorder

ORIGIN = "https://mia.example.test"
PASSWORD = "a panel password for the scenario"  # noqa: S105 - a test password
PROJECT = "prj-weather"
CONN = "conn-asc-pilot"
STREAM = "sales_summary_daily"
CONNECTED = date(2026, 1, 1)
# 21:00Z is 13:00 Pacific: Apple has published the day before (08:00 PT plus the 4h grace)
T0 = datetime(2026, 1, 8, 21, 0, tzinfo=UTC)
UNLIMITED = BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=100)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


class PullClock:
    """Distinct ``pulled_at`` per lake write, following the scenario's day."""

    def __init__(self, day: Clock) -> None:
        self._day = day
        self._n = 0

    def __call__(self) -> datetime:
        self._n += 1
        return self._day() + timedelta(microseconds=self._n)


@pytest.fixture
def site(data_dir: Path) -> Iterator[dict[str, Any]]:
    key = docs_key()
    credential = docs_credential(key)
    api = FakeAppStoreConnectApi(public_key=key.public_key())  # no team: every day has a SALES file
    clock = Clock()
    app = create_app()
    app.state.source_connectors = {"app_store_connect": AppStoreConnectConnector(transport=api, now=clock)}
    app.state.clock = clock  # the MCP tools' clock (connection_test, sync_request), the scenario's day
    recorder = Recorder(app)
    with TestClient(recorder, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        setup = client.post(
            "/api/auth/setup",
            json={"password": PASSWORD, "code": setup_code(client)},
            headers={CLIENT_HEADER: "setup"},
        )
        assert setup.status_code == 201
        client.cookies.clear()  # the agent's client never holds a panel session
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        store = ProjectStore(engine)
        store.create_project("MagicWeather", project_id=PROJECT)
        store.add_connection(CONN, source="app_store_connect", level="account", display_name="ASC")
        store.bind(PROJECT, CONN, "store_app", "1500000001")
        vault = Vault(app.state.master_key.key, SqliteRecordStore(engine))
        vault.put(credential_record_id(CONN), Secret(json.dumps(credential)))
        token = TokenStore(engine).create("pilot agent", scopes=["read", "sync"], projects=[PROJECT]).token
        yield {
            "app": app,
            "client": client,
            "engine": engine,
            "api": api,
            "clock": clock,
            "vault": vault,
            "token": token,
            "recorder": recorder,
            "key_pem": credential["private_key"],
        }


def _missing(coverage: LakeCoverage, newest: date) -> list[date]:
    covered = coverage.covered_days(CONN, STREAM)
    days = [CONNECTED + timedelta(days=n) for n in range((newest - CONNECTED).days + 1)]
    return [d for d in days if d not in covered]


def _row(status: dict[str, Any]) -> dict[str, Any]:
    [row] = [r for r in status["connections"] if r["connection_id"] == CONN]
    return dict(row)


def _stream(status: dict[str, Any]) -> dict[str, Any]:
    [stream] = [s for s in status["streams"] if s["stream"] == STREAM]
    return dict(stream)


async def test_scn_agent_recovers_auth_error(site: dict[str, Any], data_dir: Path) -> None:
    app, engine, api, clock = site["app"], site["engine"], site["api"], site["clock"]
    store = ProjectStore(engine)
    vault: Vault = site["vault"]
    connector = app.state.source_connectors["app_store_connect"]
    declared = connector.spec.stream(STREAM)
    lag = declared.schedule.publication_lag_days

    # the writer side: a scheduler that pulls the stream with the key from the vault
    writer = LakeWriter(data_dir / "lake", clock=PullClock(clock))
    coverage = LakeCoverage(data_dir / "lake", {CONN: ConnectionLake("app_store_connect")})
    requests: list[str] = []

    async def counted(request: Any) -> Any:
        requests.append(request.url)
        return await api(request)

    async def pull(job: Job) -> None:
        values = json.loads(vault.get(credential_record_id(job.source_id)).reveal())
        built = AppStoreConnectConnector(values, transport=counted, now=clock)
        client = make_client(connector.spec.egress_domains, counted)
        if job.window_start is not None and job.window_end is not None:
            window: tuple[date, date] | None = (job.window_start, job.window_end)
        else:  # a scheduled or requested pull re-reads from its last successful day
            newest = declared.schedule.newest_published_day(clock())
            window = pull_window(
                max(coverage.covered_days(job.source_id, job.stream), default=None),
                restatement_days=declared.restatement_days,
                backfill_depth_days=declared.backfill_depth_days,
                today=newest + timedelta(days=lag),
                publication_lag_days=lag,
            )
        if window is not None:
            await built.pull_stream_to_lake(client, writer, job.stream, *window)

    strikes = AuthStrikes(clock)
    app.state.auth_recovery.strikes = strikes  # sync_status shows the writer's 401 strikes (P16.05)
    handler = credential_guard(pull, store, strikes)
    queue = JobQueue(engine)
    scheduler = Scheduler(
        queue,
        {JobKind.PULL: handler, JobKind.GAP_FILL: handler},
        plans=[declared.plan(CONN, expected_from=CONNECTED)],
        coverage=coverage,
        default_bucket=UNLIMITED,
        clock=clock,
        held=credential_hold(store),
    )

    # days 1-2: the daily scheduled pulls (re-reading the restatement days) and the gap fills of the
    # connection date hold every published day so far
    for day in (0, 0, 1, 1):
        clock.now = T0 + timedelta(days=day)
        await scheduler.run_once()
    assert _missing(coverage, declared.schedule.newest_published_day(clock())) == []
    assert not queue.jobs(status=JobStatus.FAILED)

    # the incident: Apple answers 401 to the same key for a while. The scheduled pull and a gap fill (two
    # jobs) get three strikes within the hour: the first two only retry, the third stops the connection
    accepted = api.public_key
    api.public_key = ec.generate_private_key(ec.SECP256R1()).public_key()  # signatures no longer verify
    clock.now = T0 + timedelta(days=2)
    gap = queue.enqueue(
        JobKind.GAP_FILL, CONN, STREAM, priority=Priority.GAP_FILL, now=clock(), window=(CONNECTED, CONNECTED)
    )
    assert gap is not None
    await scheduler.run_once()
    assert store.connection_status(CONN) == "active"
    assert strikes.count(CONN) == 2
    clock.now = T0 + timedelta(days=2, minutes=10)
    await scheduler.run_once()
    assert store.connection_status(CONN) == AUTH_ERROR
    assert queue.jobs(status=JobStatus.FAILED)
    # the pilot's connection also carried an auth hold on the stream (P16.04 ends it with the test)
    holds = StreamHoldStore(engine)
    holds.hold(CONN, STREAM, kind="auth", reason="AuthError: HTTP 401", basis={}, now=clock())

    # Apple accepts the key again, but nobody opens the panel: the held connection is not pulled for days
    api.public_key = accepted
    asked = len(requests)
    for day in range(3, 7):
        clock.now = T0 + timedelta(days=day)
        await scheduler.run_once()
    assert len(requests) == asked
    newest = declared.schedule.newest_published_day(clock())
    missed = _missing(coverage, newest)
    assert missed[0] == date(2026, 1, 9)
    assert missed[-1] == newest

    # the agent: only MCP, a sync token for the project
    agent = McpAgent(site["client"], site["token"])
    status = agent.call("sync_status", {"project": PROJECT})
    assert status.get("isError") is not True, status
    data = status["structuredContent"]
    row = _row(data)
    assert (row["connection_status"], row["auth_error_cause"]) == (AUTH_ERROR, "rejected_401")
    assert "connection_test" in row["next_step"]
    held = _stream(data)
    assert (held["connection_status"], held["health"]) == (AUTH_ERROR, "needs_attention")  # the auth hold

    tested = agent.call("connection_test", {"project": PROJECT, "connection": CONN})
    assert tested.get("isError") is not True, tested
    assert (tested["structuredContent"]["ok"], tested["structuredContent"]["status"]) == (True, "active")
    assert store.connection_status(CONN) == "active"
    assert StreamHoldStore(engine).holds(CONN) == {}

    synced = agent.call("sync_request", {"project": PROJECT, "source": CONN, "streams": [STREAM]})
    assert synced.get("isError") is not True, synced
    [item] = synced["structuredContent"]["requests"]
    assert item["state"] in ("queued", "promoted"), item

    # the writer runs the requested pull (from the last successful day) and the next daily gap scan
    clock.now = clock.now + timedelta(minutes=1)
    await scheduler.run_once()
    assert len(requests) > asked
    assert _missing(coverage, declared.schedule.newest_published_day(clock())) == []
    clock.now = T0 + timedelta(days=7)
    await scheduler.run_once()
    await scheduler.run_once()
    newest = declared.schedule.newest_published_day(clock())
    assert _missing(coverage, newest) == []
    assert [g for g in queue.gaps(CONN, STREAM) if g.status.value == "open"] == []

    status = agent.call("sync_status", {"project": PROJECT})
    data = status["structuredContent"]
    assert [r for r in data["connections"] if r["connection_id"] == CONN] == []  # nothing left to recover
    stream = _stream(data)
    assert stream["connection_status"] == "active"
    assert stream["health"] != "stopped"
    assert stream["gaps"].get("open", 0) == 0

    # the agent spoke MCP only; the key never reached a tool result (U-08/S-01)
    recorder: Recorder = site["recorder"]
    assert set(recorder.calls[AGENT]) == {"/mcp"}
    assert recorder.api_calls(AGENT) == []
    shown = json.dumps(agent.rounds)
    for line in site["key_pem"].splitlines():
        if line and not line.startswith("-----"):
            assert line not in shown
