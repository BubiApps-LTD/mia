# SPDX-License-Identifier: AGPL-3.0-only

"""P2.05: the Connections page API.

Connections with the projects they are bound to; a credential is replaced, never shown again (U-08);
streams switched on/off and rescheduled (never below the feed's freshness floor, ADR-0038) and the
scheduler follows; the connection's "Sync every" (P11.45); the history import's pause and depth (P11.55);
backfill progress, last success and recent errors from the job queue; token expiry; session + CSRF.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from mia.app import create_app
from mia.connectors.base.jobs import credential_hold
from mia.connectors.base.spec import ConnectorSpec, load_spec
from mia.demo.generator import build_world, register_projects
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.scheduler import JobKind, JobQueue, Priority
from mia.state import SqliteRecordStore
from mia.state.connections import (
    ConnectionStreamStore,
    credential_record_id,
    record_lake_account,
    write_credential_record_id,
)
from mia.state.projects import ProjectStore
from mia.vault import REDACTOR, Secret, Vault
from mia.warehouse.publish_state import record_attempt, record_failure, record_success
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"
NOW = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _PublishedMeta:
    """The part of ``GenerationMeta`` the connection states read (P11.50)."""

    accounts: frozenset[tuple[str, str]]
    n: int = 754
    published_at: datetime = datetime(2026, 11, 26, 0, 22, 45, tzinfo=UTC)
    pulls: tuple[Any, ...] = ()


class _PublishedReader:
    """A read service whose published generation holds pulls of ``accounts``."""

    def __init__(self, accounts: set[tuple[str, str]]) -> None:
        self.meta = _PublishedMeta(frozenset(accounts))

    def generation_meta(self) -> _PublishedMeta:
        return self.meta


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


@pytest.fixture
def spec() -> ConnectorSpec:
    return load_spec(EXAMPLE)


@pytest.fixture
def client(spec: ConnectorSpec) -> Iterator[TestClient]:
    app = create_app()
    app.state.connector_specs = {spec.id: spec}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        engine = c.app.state.state_engine  # type: ignore[attr-defined]
        store = ProjectStore(engine)
        store.create_project("Snap Notes", project_id="p-snap")
        store.create_project("Run Club", project_id="p-run")
        store.add_connection(
            "conn-ex",
            source="example_ads",
            level="account",
            display_name="Example Ads (Studio)",
            expires_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        store.add_connection(
            "conn-rc", source="revenuecat", level="project", display_name="RC", owner_project_id="p-snap"
        )
        store.bind("p-snap", "conn-ex", "ad_account", "act_1")
        store.bind("p-snap", "conn-ex", "campaign", "c-1")
        store.bind("p-run", "conn-ex", "ad_account", "act_2")
        yield c


def _patch(client: TestClient, path: str, body: object) -> Any:
    return client.patch(path, json=body, headers=_headers(client))


def _put(client: TestClient, path: str, body: object) -> Any:
    return client.put(path, json=body, headers=_headers(client))


def test_routes_need_a_session_and_csrf(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.get("/api/connections").status_code == 401
        assert c.get("/api/connections/conn-ex").status_code == 401
        assert c.put("/api/connections/conn-ex/credential", json={"values": {}}).status_code == 401
        assert c.patch("/api/connections/conn-ex/streams/s", json={}).status_code == 401
        assert c.patch("/api/connections/conn-ex", json={}).status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        assert c.get("/api/connections").json() == []
        assert c.put("/api/connections/conn-ex/credential", json={"values": {}}).status_code == 403
        assert c.patch("/api/connections/conn-ex/streams/s", json={}).status_code == 403


def test_list_shows_projects_expiry_and_streams(client: TestClient) -> None:
    listed = client.get("/api/connections").json()
    assert [c["connection_id"] for c in listed] == ["conn-ex", "conn-rc"]  # account-level first
    ex = listed[0]
    assert (ex["level"], ex["owner_project_id"]) == ("account", None)
    assert ex["expires_at"] == "2026-12-01T00:00:00Z"
    assert ex["credential_set"] is False
    assert ex["projects"] == [
        {"project_id": "p-run", "name": "Run Club", "parts": 1},
        {"project_id": "p-snap", "name": "Snap Notes", "parts": 2},
    ]
    assert (ex["streams_on"], ex["streams_total"]) == (2, 2)
    assert ex["last_sync_at"] is None  # no pull has finished yet
    rc = listed[1]
    assert (rc["level"], rc["owner_project_id"], rc["streams_total"]) == ("project", "p-snap", 0)


def test_detail_shows_bindings_form_and_declared_streams(client: TestClient) -> None:
    detail = client.get("/api/connections/conn-ex").json()
    assert detail["connector_available"] is True
    assert detail["credential_fields"] == [
        {
            "name": "token",
            "title": "API token",
            "description": None,
            "required": True,
            "multiline": False,
            "secret": True,
            "options": None,
        }
    ]
    assert {(b["project_name"], b["selector_type"], b["selector_value"]) for b in detail["bindings"]} == {
        ("Snap Notes", "ad_account", "act_1"),
        ("Snap Notes", "campaign", "c-1"),
        ("Run Club", "ad_account", "act_2"),
    }
    insights = detail["streams"][0]
    assert insights["name"] == "insights_daily_country"
    # a daily-published feed: "Sync every" 3h, but its freshness floor is 1 day (ADR-0038)
    assert (insights["enabled"], insights["every"], insights["declared_every"], insights["overridden"]) == (
        True,
        "1d",
        "6h",
        False,
    )
    assert (insights["restatement_days"], insights["backfill_depth_days"]) == (28, 1095)
    assert insights["retention_window_days"] == 1125
    assert detail["errors"] == []

    unknown = client.get("/api/connections/conn-rc").json()
    assert (unknown["connector_available"], unknown["streams"], unknown["credential_fields"]) == (
        False,
        [],
        [],
    )
    assert client.get("/api/connections/nope").status_code == 404


def test_credential_is_replaced_and_never_shown_again(client: TestClient) -> None:
    canary = "miacanary-connection-credential-0123456789"
    response = _put(client, "/api/connections/conn-ex/credential", {"values": {"token": canary}})
    assert response.status_code == 200
    assert response.json()["connection"]["credential_set"] is True
    texts = [
        response.text,
        client.get("/api/connections").text,
        client.get("/api/connections/conn-ex").text,
        client.get("/api/projects/p-snap").text,
    ]
    assert not any(canary in t for t in texts)

    app_state = client.app.state  # type: ignore[attr-defined]
    vault = Vault(app_state.master_key.key, SqliteRecordStore(app_state.state_engine))
    assert json.loads(vault.get(credential_record_id("conn-ex")).reveal()) == {"token": canary}

    # replace only: a new value overwrites the old one
    assert (
        _put(client, "/api/connections/conn-ex/credential", {"values": {"token": "second"}}).status_code
        == 200
    )
    assert json.loads(vault.get(credential_record_id("conn-ex")).reveal()) == {"token": "second"}

    # a new credential is not proven yet: a connection held by a rejected one (J-09) becomes untested
    store = ProjectStore(app_state.state_engine)
    store.set_connection_status("conn-ex", "auth_error")
    assert (
        _put(client, "/api/connections/conn-ex/credential", {"values": {"token": "third"}}).status_code == 200
    )
    assert store.connection_status("conn-ex") == "untested"
    assert store.connection_status("conn-none") is None


def test_a_replaced_credential_and_its_status_are_saved_together(client: TestClient) -> None:
    """P11.17-P11.18 review r2 (U-08): the vault committed the new credential before the status write; a
    failed status write answered 500 with the credential already saved. Now neither is saved."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    vault = Vault(client.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]
    assert (
        _put(client, "/api/connections/conn-ex/credential", {"values": {"token": "first"}}).status_code == 200
    )
    ProjectStore(engine).set_connection_status("conn-ex", "auth_error")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER fail_status_writes BEFORE UPDATE OF status ON connections"
            " BEGIN SELECT RAISE(ABORT, 'status write failed'); END"
        )
    with pytest.raises(DBAPIError, match="status write failed"):
        _put(client, "/api/connections/conn-ex/credential", {"values": {"token": "second"}})
    assert json.loads(vault.get(credential_record_id("conn-ex")).reveal()) == {"token": "first"}
    assert ProjectStore(engine).connection_status("conn-ex") == "auth_error"


@pytest.mark.parametrize(
    ("connection", "values", "code"),
    [
        ("conn-ex", {"token": "  "}, 422),  # required field empty
        ("conn-ex", {"token": "x", "extra": "y"}, 422),  # unknown field
        ("conn-ex", {}, 422),
        ("conn-rc", {"token": "x"}, 409),  # connector not shipped: no form
        ("nope", {"token": "x"}, 404),
    ],
)
def test_invalid_credentials_are_refused(
    client: TestClient, connection: str, values: dict[str, str], code: int
) -> None:
    response = _put(client, f"/api/connections/{connection}/credential", {"values": values})
    assert response.status_code == code
    assert "credential_set" not in response.text


def test_a_refused_credential_is_not_echoed(client: TestClient) -> None:
    canary = "miacanary-refused-credential-9876543210"
    response = _put(
        client, "/api/connections/conn-ex/credential", {"values": {"token": canary, "other": "1"}}
    )
    assert response.status_code == 422
    assert canary not in response.text
    # a value in the wrong shape fails body validation; the 422 names the field but never echoes it
    wrong = _put(client, "/api/connections/conn-ex/credential", {"values": {"token": [canary]}})
    assert wrong.status_code == 422
    assert canary not in wrong.text
    assert wrong.json()["detail"][0]["loc"] == ["body", "values", "token"]


def test_streams_switch_off_and_reschedule(client: TestClient, spec: ConnectorSpec) -> None:
    path = "/api/connections/conn-ex/streams/insights_daily_country"
    off = _patch(client, path, {"enabled": False}).json()
    assert off["streams"][0]["enabled"] is False
    assert off["connection"]["streams_on"] == 1

    later = _patch(client, path, {"every": "2d"}).json()["streams"][0]
    assert (later["enabled"], later["every"], later["overridden"]) == (False, "2d", True)

    assert _patch(client, path, {"every": "12h"}).status_code == 422  # below the daily floor (ADR-0038)
    assert _patch(client, path, {"every": "1h"}).status_code == 422
    assert _patch(client, path, {"every": "soon"}).status_code == 422
    assert _patch(client, path, {"enabled": None}).status_code == 422
    assert _patch(client, "/api/connections/conn-ex/streams/nope", {"enabled": True}).status_code == 404
    assert _patch(client, "/api/connections/conn-rc/streams/x", {"enabled": True}).status_code == 404

    # the scheduler follows: a switched-off stream has no plan, an override replaces the interval
    store = ConnectionStreamStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    declared = [s.plan("conn-ex") for s in spec.streams]
    assert [p.stream for p in store.plans("conn-ex", declared)] == ["campaigns"]

    back = _patch(client, path, {"enabled": True, "every": None}).json()["streams"][0]
    assert (back["enabled"], back["every"], back["overridden"]) == (True, "1d", False)
    plans = {p.stream: p.every for p in store.plans("conn-ex", declared)}
    assert plans == {"insights_daily_country": timedelta(days=1), "campaigns": timedelta(days=1)}
    _patch(client, path, {"every": "3d"})
    assert {p.stream: p.every for p in store.plans("conn-ex", declared)}[
        "insights_daily_country"
    ] == timedelta(days=3)


def test_sync_every_is_validated_and_sets_the_intervals(client: TestClient, spec: ConnectorSpec) -> None:
    """P11.45: PATCH /api/connections/{id} takes "Sync every" within 1-24 h (ADR-0038)."""
    path = "/api/connections/conn-ex"
    listed = {c["connection_id"]: c for c in client.get("/api/connections").json()}
    assert listed["conn-ex"]["sync_every"] == "3h"  # the default while none is saved
    for bad in ("30m", "59m", "25h", "2d", "soon"):
        assert _patch(client, path, {"sync_every": bad}).status_code == 422, bad
    assert _patch(client, "/api/connections/nope", {"sync_every": "3h"}).status_code == 404
    for good, shown in (("1h", "1h"), ("24h", "1d"), ("6h", "6h")):
        detail = _patch(client, path, {"sync_every": good})
        assert detail.status_code == 200
        assert detail.json()["connection"]["sync_every"] == shown
    store = ConnectionStreamStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    assert store.sync_every("conn-ex") == timedelta(hours=6)
    # a daily-published feed keeps its 1-day floor; an override still wins over "Sync every"
    declared = [s.plan("conn-ex") for s in spec.streams]
    assert {p.stream: p.every for p in store.plans("conn-ex", declared)} == {
        "insights_daily_country": timedelta(days=1),
        "campaigns": timedelta(days=1),
    }
    reset = _patch(client, path, {"sync_every": None}).json()
    assert reset["connection"]["sync_every"] == "3h"
    assert store.sync_every("conn-ex") == timedelta(hours=3)
    assert _patch(client, path, {}).status_code == 200  # nothing sent, nothing changes


def test_history_import_is_paused_and_its_depth_validated_and_applied(client: TestClient) -> None:
    """P11.55: PATCH /api/connections/{id} pauses the history import and limits its depth (1 to the
    connector's deepest declared history); lowering it drops the queued chunks older than it."""
    path = "/api/connections/conn-ex"
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    listed = {c["connection_id"]: c for c in client.get("/api/connections").json()}
    shown = listed["conn-ex"]
    assert (shown["history_paused"], shown["history_depth_days"], shown["history_depth_max"]) == (
        False,
        None,
        1095,
    )
    queue = JobQueue(engine)
    today = datetime.now(UTC).date()
    queue.enqueue_backfill(
        "conn-ex",
        "insights_daily_country",
        oldest=today - timedelta(days=1095),
        newest=today,
        max_window_days=30,
        now=datetime.now(UTC),
    )
    for bad in (0, 1096, -5):
        assert _patch(client, path, {"history_depth_days": bad}).status_code == 422, bad
    assert _patch(client, path, {"history_depth_days": "a year"}).status_code == 422
    assert _patch(client, "/api/connections/nope", {"history_paused": True}).status_code == 404

    paused = _patch(client, path, {"history_paused": True})
    assert paused.status_code == 200
    assert paused.json()["connection"]["history_paused"] is True
    assert ConnectionStreamStore(engine).history_paused() == {"conn-ex"}

    limited = _patch(client, path, {"history_depth_days": 90}).json()["connection"]
    assert (limited["history_paused"], limited["history_depth_days"]) == (True, 90)
    oldest = today - timedelta(days=90)
    windows = [j.window_end for j in queue.jobs(kind=JobKind.BACKFILL, source_id="conn-ex")]
    assert windows
    assert all(end is not None and end >= oldest for end in windows)

    restored = _patch(client, path, {"history_depth_days": None, "history_paused": False}).json()[
        "connection"
    ]
    assert (restored["history_paused"], restored["history_depth_days"]) == (False, None)
    starts = [j.window_start for j in queue.jobs(kind=JobKind.BACKFILL, source_id="conn-ex")]
    assert min(s for s in starts if s is not None) == today - timedelta(days=1095)  # queued again


def test_a_refused_update_leaves_the_connection_unchanged(client: TestClient) -> None:
    """P11.63: every field of PATCH /api/connections/{id} is validated before any is saved, so a 422
    leaves the history controls, the queued chunks and "Sync every" as they were."""
    path = "/api/connections/conn-ex"
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    store = ConnectionStreamStore(engine)
    queue = JobQueue(engine)
    today = datetime.now(UTC).date()
    queue.enqueue_backfill(
        "conn-ex",
        "insights_daily_country",
        oldest=today - timedelta(days=1095),
        newest=today,
        max_window_days=30,
        now=datetime.now(UTC),
    )

    def state() -> tuple[object, ...]:
        jobs = [(j.job_id, j.window_start, j.window_end) for j in queue.jobs(source_id="conn-ex")]
        return store.history("conn-ex"), store.sync_every("conn-ex"), jobs

    before = state()
    refused = (
        {"history_paused": True, "sync_every": "48h"},  # out of range
        {"history_paused": True, "sync_every": "soon"},  # unparsable
        {"history_depth_days": 90, "sync_every": "30m"},  # depth valid, schedule below 1 hour
        {"sync_every": "6h", "history_depth_days": 5000},  # schedule valid, depth too deep
        {"sync_every": "6h", "history_paused": True, "history_depth_days": 0},
    )
    for body in refused:
        assert _patch(client, path, body).status_code == 422, body
        assert state() == before, body

    saved = _patch(client, path, {"history_paused": True, "history_depth_days": 90, "sync_every": "6h"})
    assert saved.status_code == 200
    shown = saved.json()["connection"]
    assert (shown["history_paused"], shown["history_depth_days"], shown["sync_every"]) == (True, 90, "6h")


def test_backfill_progress_last_success_and_recent_errors(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    # the page reads errors of the last ERRORS_LOOKBACK (P15.26): read it at the jobs' own time
    client.app.state.clock = lambda: NOW + timedelta(hours=1)  # type: ignore[attr-defined]
    queue = JobQueue(engine)
    ids = queue.enqueue_backfill(
        "conn-ex",
        "insights_daily_country",
        oldest=date(2026, 1, 1),
        newest=date(2026, 4, 10),
        max_window_days=30,
        now=NOW,
    )
    assert len(ids) == 4
    for job_id in ids[:2]:
        assert queue.claim(job_id, NOW)
        queue.complete(job_id, NOW)
    assert queue.claim(ids[2], NOW)
    queue.fail(ids[2], NOW + timedelta(minutes=5), "401 token rejected")
    other = queue.enqueue(JobKind.PULL, "conn-other", "x", priority=Priority.PULL, now=NOW)
    assert other is not None

    detail = client.get("/api/connections/conn-ex").json()
    insights = detail["streams"][0]
    assert insights["backfill"] == {"total": 4, "done": 2, "failed": 1, "pending": 1}
    assert insights["last_success_at"] == "2026-10-31T12:00:00Z"
    assert detail["streams"][1]["backfill"] == {"total": 0, "done": 0, "failed": 0, "pending": 0}
    assert [(e["stream"], e["kind"], e["error"]) for e in detail["errors"]] == [
        ("insights_daily_country", "backfill", "401 token rejected")
    ]
    assert detail["errors"][0]["failed_at"] == "2026-10-31T12:05:00Z"
    # P13.10: the newest successful pull of any stream is the connection's "Last sync", on the list too
    assert detail["connection"]["last_sync_at"] == "2026-10-31T12:00:00Z"
    listed = {c["connection_id"]: c for c in client.get("/api/connections").json()}
    assert listed["conn-ex"]["last_sync_at"] == "2026-10-31T12:00:00Z"
    assert listed["conn-rc"]["last_sync_at"] is None


# --- P13.18: data readiness and "Sync now" -----------------------------------------------------------------


def _post(client: TestClient, path: str) -> Any:
    return client.post(path, headers=_headers(client))


def _fresh(client: TestClient) -> str:
    """A connection without an expiry, so the test does not depend on today's date."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    ProjectStore(engine).add_connection("conn-new", source="example_ads", level="account", display_name="New")
    return "conn-new"


def _sync(client: TestClient, connection: str = "conn-new") -> dict[str, Any]:
    listed = {c["connection_id"]: c for c in client.get("/api/connections").json()}
    detail = client.get(f"/api/connections/{connection}").json()["connection"]
    assert listed[connection]["sync"] == detail["sync"]  # the list and the detail say the same
    sync: dict[str, Any] = detail["sync"]
    return sync


def test_readiness_moves_from_key_verified_to_data_available(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _fresh(client)
    # no credential: nothing to sync, and "Sync now" is not offered
    assert _sync(client) == {
        "activity": "idle",
        "has_data": False,
        "feeds_total": 2,
        "feeds_done": 0,
        "next_run_at": None,
        "covered_through": None,
        "can_sync_now": False,
        "feeds_failed": 0,
        "feeds_retrying": 0,
        "feeds_attention": 0,
        "awaiting_publish": False,
        "waiting_for": None,
        "waiting_part": None,
        "not_scheduled": {},
        "incremental": {"activity": "idle", "last_success_at": None, "next_run_at": None},
        "history": {
            "done": 0,
            "failed": 0,
            "pending": 0,
            "oldest_day": None,
            "finished_last_hour": 0,
            "streams": {},
        },
    }
    _put(client, "/api/connections/conn-new/credential", {"values": {"token": "t"}})
    ProjectStore(engine).set_connection_status("conn-new", "active")
    queue = JobQueue(engine)
    # key verified, waiting for the first sync: the next run comes from the scheduler's next_due
    queue.set_next_due("conn-new", "campaigns", NOW + timedelta(hours=2))
    queue.set_next_due("conn-new", "insights_daily_country", NOW + timedelta(minutes=20))
    waiting = _sync(client)
    assert (waiting["activity"], waiting["has_data"], waiting["can_sync_now"]) == ("idle", False, True)
    assert waiting["next_run_at"] == "2026-10-31T12:20:00Z"
    # first sync queued, then running with feed progress
    first = queue.enqueue(JobKind.PULL, "conn-new", "insights_daily_country", priority=Priority.PULL, now=NOW)
    second = queue.enqueue(JobKind.PULL, "conn-new", "campaigns", priority=Priority.PULL, now=NOW)
    assert first is not None
    assert second is not None
    assert _sync(client)["activity"] == "queued"
    assert queue.claim(first, NOW)
    assert _sync(client)["activity"] == "running"
    queue.complete(first, NOW)
    running = _sync(client)
    assert (running["activity"], running["feeds_done"], running["feeds_total"]) == ("queued", 1, 2)
    # P11.50: a pull finished, but nothing of it is published yet: "Synced, not yet published"
    assert (running["has_data"], running["awaiting_publish"]) == (False, True)
    record_lake_account(engine, "conn-new", "example_ads", "acct-1")
    client.app.state.read_service = _PublishedReader({("example_ads", "acct-1")})  # type: ignore[attr-defined]
    published = _sync(client)
    assert (published["has_data"], published["awaiting_publish"]) == (True, False)
    assert queue.claim(second, NOW)
    queue.complete(second, NOW)
    done = _sync(client)
    assert (done["activity"], done["feeds_done"], done["has_data"]) == ("idle", 2, True)
    # a stream switched off counts neither as a feed nor for the next run
    _patch(client, "/api/connections/conn-new/streams/insights_daily_country", {"enabled": False})
    off = _sync(client)
    assert (off["feeds_total"], off["feeds_done"], off["next_run_at"]) == (1, 1, "2026-10-31T14:00:00Z")


def test_feeds_failed_counts_feeds_whose_newest_pull_failed(client: TestClient) -> None:
    """P13.25: "Sync failed" is a connection state every screen shows, not only the feed table's."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _fresh(client)
    _put(client, "/api/connections/conn-new/credential", {"values": {"token": "t"}})
    queue = JobQueue(engine)

    def pull(stream: str, at: datetime, error: str | None = None) -> None:
        job = queue.enqueue(JobKind.PULL, "conn-new", stream, priority=Priority.PULL, now=at)
        assert job is not None
        assert queue.claim(job, at)
        if error is None:
            queue.complete(job, at)
        else:
            queue.fail(job, at, error)

    assert _sync(client)["feeds_failed"] == 0
    # a first pull fails: the feed has failed, with no data yet
    pull("campaigns", NOW, "500 upstream")
    failed = _sync(client)
    assert (failed["feeds_failed"], failed["has_data"]) == (1, False)
    # the other feed succeeds; the failed one stays failed
    pull("insights_daily_country", NOW + timedelta(minutes=1))
    assert _sync(client)["feeds_failed"] == 1
    # a later success clears the failure
    pull("campaigns", NOW + timedelta(minutes=2))
    assert _sync(client)["feeds_failed"] == 0
    # a failure after the newest success counts again; a feed switched off does not count
    pull("insights_daily_country", NOW + timedelta(minutes=3), "timeout")
    assert _sync(client)["feeds_failed"] == 1
    _patch(client, "/api/connections/conn-new/streams/insights_daily_country", {"enabled": False})
    assert _sync(client)["feeds_failed"] == 0


def test_covered_through_is_per_connection_and_capped_by_the_published_warehouse(client: TestClient) -> None:
    @dataclass(frozen=True)
    class Pulls:
        source: str
        covered_through: str | None

    @dataclass(frozen=True)
    class Meta:
        pulls: tuple[Pulls, ...]
        accounts: frozenset[tuple[str, str]] = frozenset(
            {("example_ads", "acct-new"), ("example_ads", "acct-other"), ("example_ads", "acct-ex")}
        )

    class Reader:
        def generation_meta(self) -> Meta:
            return Meta(
                (
                    Pulls("example_ads", "2026-10-29"),
                    Pulls("example_ads", "2026-10-30"),
                    Pulls("example_ads", None),
                    Pulls("revenuecat", "2026-10-01"),
                )
            )

    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    client.app.state.read_service = Reader()  # type: ignore[attr-defined]
    _fresh(client)
    store = ProjectStore(engine)
    # a second example_ads connection, project-level and owned by another project, that has synced
    store.add_connection(
        "conn-other", source="example_ads", level="project", display_name="Other", owner_project_id="p-run"
    )
    queue = JobQueue(engine)

    def done(connection: str, stream: str, window: tuple[date, date] | None) -> None:
        job = queue.enqueue(JobKind.PULL, connection, stream, priority=Priority.PULL, now=NOW, window=window)
        assert job is not None
        assert queue.claim(job, NOW)
        queue.complete(job, NOW)

    for connection in ("conn-other", "conn-ex"):
        record_lake_account(engine, connection, "example_ads", f"acct-{connection.removeprefix('conn-')}")
    done("conn-other", "campaigns", (date(2026, 10, 25), date(2026, 10, 31)))
    # never pulled: the other connection's data and day are not this connection's (U-09)
    fresh = _sync(client)
    assert (fresh["covered_through"], fresh["has_data"]) == (None, False)
    # its own pull, newer than the published warehouse: capped at the published day
    other = _sync(client, "conn-other")
    assert (other["covered_through"], other["has_data"]) == ("2026-10-30", True)
    # its own pull, older than the warehouse's newest day of the source: its own day
    record_lake_account(engine, "conn-new", "example_ads", "acct-new")
    done("conn-new", "campaigns", (date(2026, 10, 20), date(2026, 10, 28)))
    own = _sync(client)
    assert (own["covered_through"], own["has_data"]) == ("2026-10-28", True)
    # a cursor pull without a window: data is there, but no day is claimed for it
    done("conn-ex", "campaigns", None)
    cursor = _sync(client, "conn-ex")
    assert (cursor["covered_through"], cursor["has_data"]) == (None, True)
    # a connection that never pulled shows no day even when the warehouse has its source
    assert _sync(client, "conn-rc")["covered_through"] is None


def test_sync_now_queues_a_manual_pull_of_every_stream_that_is_on(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _fresh(client)
    # no credential yet, unknown connection, connector not shipped
    assert _post(client, "/api/connections/conn-new/sync").status_code == 409
    assert _post(client, "/api/connections/nope/sync").status_code == 404
    assert _post(client, "/api/connections/conn-rc/sync").status_code == 409
    _put(client, "/api/connections/conn-new/credential", {"values": {"token": "t"}})
    _patch(client, "/api/connections/conn-new/streams/insights_daily_country", {"enabled": False})

    response = _post(client, "/api/connections/conn-new/sync")
    assert response.status_code == 200
    assert response.json()["connection"]["sync"]["activity"] == "queued"
    queue = JobQueue(engine)
    queued = queue.jobs(kind=JobKind.PULL)
    assert [(j.source_id, j.stream, j.priority) for j in queued] == [
        ("conn-new", "campaigns", Priority.MANUAL)
    ]
    # asked twice: the pull already waiting is not queued again
    assert _post(client, "/api/connections/conn-new/sync").status_code == 200
    assert len(queue.jobs(kind=JobKind.PULL)) == 1

    # every stream off
    _patch(client, "/api/connections/conn-new/streams/campaigns", {"enabled": False})
    assert _post(client, "/api/connections/conn-new/sync").status_code == 409
    _patch(client, "/api/connections/conn-new/streams/campaigns", {"enabled": True})
    # a rejected credential is renewed first (J-09), never pulled again
    store = ProjectStore(engine)
    store.set_connection_status("conn-new", "auth_error")
    refused = _post(client, "/api/connections/conn-new/sync")
    assert refused.status_code == 409
    assert "renew" in refused.json()["detail"]
    assert _sync(client)["can_sync_now"] is False


def test_sync_now_refuses_an_expired_credential(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    ProjectStore(engine).add_connection(
        "conn-old",
        source="example_ads",
        level="account",
        display_name="Old",
        expires_at=datetime(2020, 1, 1, tzinfo=UTC),
    )
    _put(client, "/api/connections/conn-old/credential", {"values": {"token": "t"}})
    assert _post(client, "/api/connections/conn-old/sync").status_code == 409
    assert _sync(client, "conn-old")["can_sync_now"] is False
    assert JobQueue(engine).jobs(kind=JobKind.PULL) == []


def test_sync_now_needs_a_session_and_csrf(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.post("/api/connections/conn-ex/sync").status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        assert c.post("/api/connections/conn-ex/sync").status_code == 403


def test_disconnect_stops_syncing_deletes_the_credentials_and_keeps_the_data(client: TestClient) -> None:
    """P13.19 (V-08): Disconnect deletes both credentials and the queued pulls; synced data stays (U-04)."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _fresh(client)
    store = ProjectStore(engine)
    store.bind("p-snap", "conn-new", "ad_account", "act_9")
    _put(client, "/api/connections/conn-new/credential", {"values": {"token": "t"}})
    store.set_connection_status("conn-new", "active")
    vault = Vault(client.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]
    vault.put(write_credential_record_id("conn-new"), Secret('{"token": "w"}'))
    queue = JobQueue(engine)
    done = queue.enqueue(JobKind.PULL, "conn-new", "campaigns", priority=Priority.PULL, now=NOW)
    assert done is not None
    queue.claim(done, NOW)
    queue.complete(done, NOW)
    record_lake_account(engine, "conn-new", "example_ads", "act_9")
    client.app.state.read_service = _PublishedReader({("example_ads", "act_9")})  # type: ignore[attr-defined]
    queue.enqueue(JobKind.PULL, "conn-new", "insights_daily_country", priority=Priority.PULL, now=NOW)
    queue.set_next_due("conn-new", "campaigns", NOW + timedelta(hours=6))
    queue.enqueue(JobKind.PULL, "conn-ex", "campaigns", priority=Priority.PULL, now=NOW)

    assert client.delete("/api/connections/conn-new").status_code == 403  # CSRF
    assert client.delete("/api/connections/nope", headers=_headers(client)).status_code == 404
    response = client.delete("/api/connections/conn-new", headers=_headers(client))
    assert response.status_code == 200
    c = response.json()["connection"]
    assert (c["status"], c["credential_set"], c["writes_enabled"]) == ("disconnected", False, False)
    assert c["sync"]["activity"] == "idle"
    assert c["sync"]["next_run_at"] is None
    assert c["sync"]["can_sync_now"] is False
    assert not vault.exists(credential_record_id("conn-new"))
    assert not vault.exists(write_credential_record_id("conn-new"))
    # the queued pull is gone, the finished one (and its data) stays; another connection is untouched
    assert [(j.source_id, j.status.value) for j in queue.jobs(kind=JobKind.PULL)] == [
        ("conn-new", "done"),
        ("conn-ex", "queued"),
    ]
    assert c["sync"]["has_data"] is True
    # the connection and its assignments stay, so the synced data keeps its project (U-04, U-09)
    detail = client.get("/api/connections/conn-new").json()
    assert [b["selector_value"] for b in detail["bindings"]] == ["act_9"]
    assert _post(client, "/api/connections/conn-new/sync").status_code == 409
    # held in the scheduler until a new credential is saved
    assert credential_hold(store)("conn-new") is True
    # disconnecting again is harmless; saving a new key reconnects it as "untested"
    assert client.delete("/api/connections/conn-new", headers=_headers(client)).status_code == 200
    renewed = _put(client, "/api/connections/conn-new/credential", {"values": {"token": "t2"}}).json()
    assert renewed["connection"]["status"] == "untested"
    assert credential_hold(store)("conn-new") is False


def test_disconnect_needs_a_session(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.delete("/api/connections/conn-ex").status_code == 401


# --- P13.25: one source state everywhere ---------------------------------------------------------------

GOOGLE_ADS = Path(__file__).resolve().parents[2] / "mia" / "connectors" / "google_ads" / "connector.yaml"


def test_each_feed_says_whether_its_own_pull_runs_or_waits(client: TestClient) -> None:
    """R-05: the feed rows carry the queue state of their own stream, so they agree with the header."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _fresh(client)
    queue = JobQueue(engine)
    first = queue.enqueue(JobKind.PULL, "conn-new", "insights_daily_country", priority=Priority.PULL, now=NOW)
    second = queue.enqueue(JobKind.PULL, "conn-new", "campaigns", priority=Priority.PULL, now=NOW)
    assert first is not None
    assert second is not None

    def feeds() -> dict[str, str]:
        detail = client.get("/api/connections/conn-new").json()
        return {s["name"]: s["activity"] for s in detail["streams"]}

    assert feeds() == {"insights_daily_country": "queued", "campaigns": "queued"}
    assert queue.claim(first, NOW)
    assert feeds() == {"insights_daily_country": "running", "campaigns": "queued"}
    queue.complete(first, NOW)
    assert feeds() == {"insights_daily_country": "idle", "campaigns": "queued"}
    # another connection's jobs never show here (U-09)
    other = queue.enqueue(JobKind.PULL, "conn-ex", "campaigns", priority=Priority.PULL, now=NOW)
    assert other is not None
    assert feeds()["campaigns"] == "queued"
    assert queue.claim(second, NOW)
    queue.complete(second, NOW)
    assert set(feeds().values()) == {"idle"}


def test_a_saved_oauth_client_without_its_sign_in_needs_sign_in(data_dir: Path) -> None:
    """R-02: Google Ads with only its OAuth client saved syncs nothing until the browser sign-in."""
    spec = load_spec(GOOGLE_ADS)
    assert spec.auth.sign_in_field == "refresh_token"
    app = create_app()
    app.state.connector_specs = {spec.id: spec}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        engine = c.app.state.state_engine  # type: ignore[attr-defined]
        ProjectStore(engine).add_connection(
            "conn-gads", source="google_ads", level="account", display_name="Google Ads"
        )
        vault = Vault(c.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]

        def summary() -> dict[str, Any]:
            listed = {x["connection_id"]: x for x in c.get("/api/connections").json()}
            detail = c.get("/api/connections/conn-gads").json()["connection"]
            assert listed["conn-gads"] == detail
            return detail  # type: ignore[no-any-return]

        assert summary()["needs_sign_in"] is False  # nothing saved yet: "No credential", not sign-in
        client_only = {
            "client_id": "1-a.apps.googleusercontent.com",
            "client_secret": "s",
            "customer_id": "1234567890",
        }
        vault.put(credential_record_id("conn-gads"), Secret(json.dumps(client_only)))
        waiting = summary()
        assert (waiting["credential_set"], waiting["needs_sign_in"]) == (True, True)
        assert waiting["sync"]["can_sync_now"] is False  # "Sync now" waits for the sign-in too
        refused = c.post("/api/connections/conn-gads/sync", headers=_headers(c))
        assert (refused.status_code, refused.json()["detail"]) == (
            409,
            "sign in first; MIA syncs nothing until you do",
        )
        canary = "1//refresh-canary-p1325"
        signed_in = {**client_only, "refresh_token": canary}
        vault.put(credential_record_id("conn-gads"), Secret(json.dumps(signed_in)))
        signed = summary()
        assert signed["needs_sign_in"] is False
        # only whether the token is there leaves the API, never the token (U-08)
        assert canary not in c.get("/api/connections").text
        assert canary not in c.get("/api/connections/conn-gads").text


def test_an_api_key_source_never_needs_sign_in(client: TestClient) -> None:
    _fresh(client)
    _put(client, "/api/connections/conn-new/credential", {"values": {"token": "t"}})
    assert client.get("/api/connections/conn-new").json()["connection"]["needs_sign_in"] is False


def test_demo_connections_are_marked_and_a_saved_credential_ends_the_mark(data_dir: Path) -> None:
    """P13.27 (R-04): the demo data set's connections (no credential, never synced) say ``demo``."""
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        store = ProjectStore(c.app.state.state_engine)  # type: ignore[attr-defined]
        register_projects(store, build_world())
        listed = c.get("/api/connections").json()
        assert listed
        assert all(x["demo"] is True and x["credential_set"] is False for x in listed)
        first = listed[0]["connection_id"]
        # the owner's own connection (saved with its credential) and a disconnected one are never demo
        store.set_connection_status(first, "untested")
        store.add_connection(
            "conn-own", source="revenuecat", level="account", display_name="Own", status="untested"
        )
        store.add_connection(
            "conn-gone", source="revenuecat", level="account", display_name="Gone", status="disconnected"
        )
        by_id = {x["connection_id"]: x for x in c.get("/api/connections").json()}
        assert (by_id[first]["demo"], by_id["conn-own"]["demo"], by_id["conn-gone"]["demo"]) == (
            False,
            False,
            False,
        )


# Regression (P20.13): Disconnect keeps a demo connection's bindings and rows, but ``demo`` follows the
# active status, so the Data header lost the demo's dates for the rows it still shows. ``demo_data`` says
# the demo data set registered the connection, whatever its status; an owner's connection never says it.
def test_a_disconnected_demo_connection_still_says_it_holds_demo_data(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        store = ProjectStore(c.app.state.state_engine)  # type: ignore[attr-defined]
        register_projects(store, build_world())
        listed = c.get("/api/connections").json()
        assert listed
        assert all(x["demo_data"] is True for x in listed)
        first = listed[0]["connection_id"]
        assert c.delete(f"/api/connections/{first}", headers=_headers(c)).status_code == 200
        store.add_connection(
            "conn-gone", source="revenuecat", level="account", display_name="Gone", status="disconnected"
        )
        store.add_connection(
            "conn-own", source="revenuecat", level="account", display_name="Own", status="untested"
        )
        by_id = {x["connection_id"]: x for x in c.get("/api/connections").json()}
        gone = by_id[first]
        assert (gone["status"], gone["demo"], gone["demo_data"]) == ("disconnected", False, True)
        assert by_id[first]["projects"] == listed[0]["projects"]
        assert (by_id["conn-gone"]["demo_data"], by_id["conn-own"]["demo_data"]) == (False, False)
        detail = c.get(f"/api/connections/{first}").json()["connection"]
        assert (detail["demo"], detail["demo_data"]) == (False, True)


def test_the_builtin_ecb_connection_is_never_demo_data(data_dir: Path) -> None:
    """P24.85: the built-in ECB connection is active without a credential like a demo connection, but it is
    public reference data: ``demo`` and ``demo_data`` are False on a demo install and on a real one."""
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.state.builtin import BUILTIN_ECB_FX, ensure_builtin_connections
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY

    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        engine = c.app.state.state_engine  # type: ignore[attr-defined]
        assert ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()}) == [BUILTIN_ECB_FX]
        set_setting(engine, MODE_KEY, "demo")
        register_projects(ProjectStore(engine), build_world())
        by_id = {x["connection_id"]: x for x in c.get("/api/connections").json()}
        assert (by_id[BUILTIN_ECB_FX]["demo"], by_id[BUILTIN_ECB_FX]["demo_data"]) == (False, False)
        assert all(x["demo"] for cid, x in by_id.items() if cid != BUILTIN_ECB_FX)
        set_setting(engine, MODE_KEY, "connect")
        detail = c.get(f"/api/connections/{BUILTIN_ECB_FX}").json()["connection"]
        assert (detail["demo"], detail["demo_data"]) == (False, False)


# --- P11.50: the warehouse publish state and "Synced, not yet published" ------------------------------------


def _done_pull(client: TestClient, connection: str, stream: str = "campaigns") -> None:
    queue = JobQueue(client.app.state.state_engine)  # type: ignore[attr-defined]
    job = queue.enqueue(JobKind.PULL, connection, stream, priority=Priority.PULL, now=NOW)
    assert job is not None
    assert queue.claim(job, NOW)
    queue.complete(job, NOW)


def test_connections_and_overview_return_the_publish_failure_until_a_publish(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    client.app.state.read_service = _PublishedReader(set())  # type: ignore[attr-defined]
    started = datetime(2026, 11, 26, 0, 40, 31, tzinfo=UTC)
    record_attempt(engine, started)
    error = OSError(24, "IO Error: Too many open files: /data/lake/raw/google_play/part-1.parquet")
    record_failure(engine, started, error)

    def states() -> list[dict[str, Any]]:
        listed = client.get("/api/connections").json()
        overview = client.get("/api/projects/p-snap").json()
        return [c["warehouse"] for c in listed] + [overview["warehouse"]]

    for w in states():
        assert w["failing"] is True
        assert w["publish_failing_since"] == "2026-11-26T00:40:31Z"
        assert w["reason"] == "open_file_limit"
        assert "Too many open files" in w["error"]
        assert (w["generation"], w["published_at"]) == (754, "2026-11-26T00:22:45Z")
        assert w["last_attempt_at"] == "2026-11-26T00:40:31Z"

    record_success(engine, datetime(2026, 11, 27, 6, 0, tzinfo=UTC))
    for w in states():
        assert w["failing"] is False
        assert (w["publish_failing_since"], w["reason"], w["error"]) == (None, None, None)
        assert w["last_success_at"] == "2026-11-27T06:00:00Z"


def test_publish_error_shown_in_the_panel_is_redacted(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    secret = "sk-panel-publish-" + "4d8b2e6f0a"
    REDACTOR.register(secret)
    record_failure(engine, NOW, RuntimeError(f"rebuild failed with token={secret}"))
    body = client.get("/api/connections").text + client.get("/api/projects/p-snap").text
    assert "rebuild failed" in body
    assert secret not in body


def test_done_pulls_without_a_published_account_read_synced_not_yet_published(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _fresh(client)
    store = ProjectStore(engine)
    store.add_connection(
        "conn-other", source="example_ads", level="project", display_name="Other", owner_project_id="p-run"
    )
    record_lake_account(engine, "conn-new", "example_ads", "act_new")
    record_lake_account(engine, "conn-other", "example_ads", "act_other")
    _done_pull(client, "conn-new")
    _done_pull(client, "conn-other")

    # nothing published at all: both synced, neither available
    for connection in ("conn-new", "conn-other"):
        sync = _sync(client, connection)
        assert (sync["has_data"], sync["awaiting_publish"]) == (False, True)

    # only the other project's account is published: it never counts for conn-new (U-09)
    client.app.state.read_service = _PublishedReader({("example_ads", "act_other")})  # type: ignore[attr-defined]
    assert (_sync(client)["has_data"], _sync(client)["awaiting_publish"]) == (False, True)
    other = _sync(client, "conn-other")
    assert (other["has_data"], other["awaiting_publish"]) == (True, False)
    # the same account id under another source is another account
    client.app.state.read_service = _PublishedReader({("revenuecat", "act_new")})  # type: ignore[attr-defined]
    assert _sync(client)["has_data"] is False

    # after a publish that holds its own account: "Data available"
    client.app.state.read_service = _PublishedReader({("example_ads", "act_new")})  # type: ignore[attr-defined]
    sync = _sync(client)
    assert (sync["has_data"], sync["awaiting_publish"]) == (True, False)


# --- P11.37: stable per-stream sync health -----------------------------------------------------------------


def _finish(
    client: TestClient,
    kind: JobKind,
    stream: str,
    at: datetime,
    error: str | None = None,
    window: tuple[date, date] | None = None,
) -> None:
    queue = JobQueue(client.app.state.state_engine)  # type: ignore[attr-defined]
    priority = Priority.PULL if kind is JobKind.PULL else Priority.BACKFILL
    job = queue.enqueue(kind, "conn-new", stream, priority=priority, now=at, window=window)
    assert job is not None
    assert queue.claim(job, at)
    if error is None:
        queue.complete(job, at)
    else:
        queue.fail(job, at, error)


def _health(client: TestClient) -> dict[str, str]:
    detail = client.get("/api/connections/conn-new").json()
    return {s["name"]: s["health"] for s in detail["streams"]}


A, B = "campaigns", "insights_daily_country"


def test_a_failed_pull_stays_failed_while_another_feeds_backfill_queues_runs_and_finishes(
    client: TestClient,
) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _fresh(client)
    queue = JobQueue(engine)
    _finish(client, JobKind.PULL, A, NOW, "400 rejected")
    _finish(client, JobKind.PULL, B, NOW)
    seen: list[tuple[int, str]] = []

    def observe() -> None:
        seen.append((_sync(client)["feeds_failed"], _health(client)[A]))

    observe()
    chunk = queue.enqueue(
        JobKind.BACKFILL, "conn-new", B, priority=Priority.BACKFILL, now=NOW,
        window=(date(2026, 9, 1), date(2026, 9, 30)),
    )  # fmt: skip
    assert chunk is not None
    observe()  # queued
    assert queue.claim(chunk, NOW)
    observe()  # running
    queue.complete(chunk, NOW + timedelta(minutes=5))
    observe()  # finished
    assert seen == [(1, "failed")] * 4
    assert _health(client)[B] == "ok"


def test_a_backfill_success_after_a_failed_pull_leaves_the_feed_failed(client: TestClient) -> None:
    """The Play vitals case: the daily pull failed, later backfill parts succeeded."""
    _fresh(client)
    _finish(client, JobKind.PULL, A, NOW, "400 rejected")
    _finish(
        client, JobKind.BACKFILL, A, NOW + timedelta(hours=1), window=(date(2026, 9, 1), date(2026, 9, 30))
    )
    assert _health(client)[A] == "failed"
    assert _sync(client)["feeds_failed"] == 1


def test_a_backfill_failure_after_a_good_pull_is_history_only(client: TestClient) -> None:
    """The Google Ads change_events case: pull OK, a backfill chunk failed later."""
    _fresh(client)
    _finish(client, JobKind.PULL, A, NOW)
    _finish(client, JobKind.BACKFILL, A, NOW + timedelta(minutes=7), "400 too old",
            window=(date(2026, 1, 1), date(2026, 1, 30)))  # fmt: skip
    sync = _sync(client)
    assert _health(client)[A] == "ok"
    assert sync["feeds_failed"] == 0
    assert sync["history"]["failed"] == 1
    assert sync["history"]["streams"][A]["failed"] == 1


def test_a_gap_fill_for_today_after_a_good_pull_changes_nothing(client: TestClient) -> None:
    _fresh(client)
    _finish(client, JobKind.PULL, A, NOW)
    before = (_health(client), _sync(client)["feeds_failed"], _sync(client)["incremental"])
    _finish(
        client,
        JobKind.GAP_FILL,
        A,
        NOW + timedelta(hours=12),
        window=(date(2026, 10, 31), date(2026, 10, 31)),
    )
    assert (_health(client), _sync(client)["feeds_failed"], _sync(client)["incremental"]) == before


def test_more_than_ten_failed_backfill_parts_leave_feeds_failed_unchanged(client: TestClient) -> None:
    _fresh(client)
    _finish(client, JobKind.PULL, A, NOW, "400 rejected")
    _finish(client, JobKind.PULL, B, NOW)
    for i in range(12):
        day = date(2026, 1, 1) + timedelta(days=i)
        _finish(client, JobKind.BACKFILL, B, NOW + timedelta(minutes=i + 1), "400", window=(day, day))
    sync = _sync(client)
    assert sync["feeds_failed"] == 1
    assert _health(client) == {A: "failed", B: "ok"}
    assert sync["history"]["failed"] == 12


def test_health_reads_retrying_never_synced_and_the_lanes(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _fresh(client)
    queue = JobQueue(engine)
    assert _health(client) == {A: "never_synced", B: "never_synced"}
    _finish(client, JobKind.PULL, A, NOW, "500 upstream")
    _finish(client, JobKind.PULL, B, NOW + timedelta(minutes=1))
    recent = datetime.now(UTC) - timedelta(minutes=10)  # the panel reads the last hour by the real clock
    _finish(client, JobKind.BACKFILL, B, recent, window=(date(2026, 3, 1), date(2026, 3, 31)))
    _finish(
        client, JobKind.BACKFILL, B, NOW - timedelta(hours=3), window=(date(2026, 2, 1), date(2026, 2, 28))
    )
    chunk = queue.enqueue(
        JobKind.BACKFILL, "conn-new", B, priority=Priority.BACKFILL, now=NOW,
        window=(date(2026, 1, 1), date(2026, 1, 31)),
    )  # fmt: skip
    assert chunk is not None
    assert queue.claim(chunk, NOW)
    queue.set_next_due("conn-new", A, NOW + timedelta(minutes=20))
    sync = _sync(client)
    # a running backfill chunk is the history lane, not the incremental one
    assert sync["incremental"] == {
        "activity": "idle",
        "last_success_at": "2026-10-31T12:01:00Z",
        "next_run_at": "2026-10-31T12:20:00Z",
    }
    history = {k: v for k, v in sync["history"].items() if k != "streams"}
    assert history == {
        "done": 2,
        "failed": 0,
        "pending": 1,
        "oldest_day": "2026-02-01",
        "finished_last_hour": 1,
    }
    retry = queue.enqueue(JobKind.PULL, "conn-new", A, priority=Priority.MANUAL, now=NOW)
    assert retry is not None
    assert _health(client)[A] == "retrying"
    sync = _sync(client)
    assert (sync["feeds_failed"], sync["incremental"]["activity"]) == (1, "queued")
    assert queue.claim(retry, NOW)
    queue.complete(retry, NOW + timedelta(minutes=2))
    assert _health(client)[A] == "ok"
    assert _sync(client)["feeds_failed"] == 0


# --- P11.54: the panel tells a retry of the failed feed itself from a failure ------------------------------


def test_feeds_retrying_counts_only_a_failed_feed_whose_own_pull_is_queued_again(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _fresh(client)
    queue = JobQueue(engine)
    _finish(client, JobKind.PULL, A, NOW, "500 upstream")
    _finish(client, JobKind.PULL, B, NOW)
    chunk = queue.enqueue(
        JobKind.BACKFILL, "conn-new", B, priority=Priority.BACKFILL, now=NOW,
        window=(date(2026, 1, 1), date(2026, 1, 31)),
    )  # fmt: skip
    assert chunk is not None
    assert queue.claim(chunk, NOW)
    sync = _sync(client)
    # another feed's backfill running is not a retry of the failed feed
    assert (sync["feeds_failed"], sync["feeds_retrying"], sync["feeds_attention"]) == (1, 0, 0)
    retry = queue.enqueue(JobKind.PULL, "conn-new", A, priority=Priority.MANUAL, now=NOW)
    assert retry is not None
    sync = _sync(client)
    assert (sync["feeds_failed"], sync["feeds_retrying"]) == (1, 1)


# --- P15.05: each sync error is marked resolved or open ---------------------------------------------------


@dataclass(frozen=True)
class _Check:
    message: str


class _PassingConnector:
    """The example connector whose connection test passes (the panel's Test button)."""

    def __init__(self, spec: ConnectorSpec) -> None:
        self.spec = spec
        self.id = spec.id

    async def test_connection(self, credential: dict[str, str]) -> _Check:
        return _Check("Example Ads answered")


def _job(
    queue: JobQueue,
    kind: JobKind,
    stream: str,
    at: datetime,
    *,
    error: str | None = None,
    error_kind: str | None = None,
    window: tuple[date, date] | None = None,
) -> None:
    priority = Priority.PULL if kind is JobKind.PULL else Priority.BACKFILL
    job = queue.enqueue(kind, "conn-ex", stream, priority=priority, now=at, window=window)
    assert job is not None
    assert queue.claim(job, at)
    if error is None:
        queue.complete(job, at)
    else:
        queue.fail(job, at, error, error_kind=error_kind)


def test_sync_errors_carry_resolved_at_from_a_later_success_or_test(client: TestClient) -> None:
    app_state = client.app.state  # type: ignore[attr-defined]
    engine = app_state.state_engine
    clock = {"now": NOW}
    app_state.clock = lambda: clock["now"]
    app_state.source_connectors = {"example_ads": _PassingConnector(app_state.connector_specs["example_ads"])}
    assert (
        _put(client, "/api/connections/conn-ex/credential", {"values": {"token": "tok"}}).status_code == 200
    )
    queue = JobQueue(engine)
    gap_day = date(2026, 6, 9)
    # (a) a 401 on one stream, fixed by a passed connection test an hour later
    _job(queue, JobKind.PULL, B, NOW, error="401 token rejected", error_kind="auth")
    # (b) a pull error of 'campaigns', fixed by a later good pull of the same stream
    _job(queue, JobKind.PULL, A, NOW, error="500 upstream")
    # (c) a gap fill of one day; a later good pull of other days does not cover it
    _job(queue, JobKind.GAP_FILL, B, NOW, error="400 day refused", window=(gap_day, gap_day))
    clock["now"] = NOW + timedelta(hours=1)
    tested = client.post("/api/connections/conn-ex/test", headers=_headers(client))
    assert tested.json()["ok"] is True
    _job(queue, JobKind.PULL, A, NOW + timedelta(hours=2))
    _job(queue, JobKind.PULL, B, NOW + timedelta(hours=2), window=(date(2026, 10, 30), date(2026, 10, 31)))
    clock["now"] = NOW + timedelta(hours=3)

    errors = client.get("/api/connections/conn-ex").json()["errors"]
    assert [(e["kind"], e["stream"], e["resolved_at"]) for e in errors] == [
        ("gap_fill", B, None),  # the only open error comes first
        ("pull", A, "2026-10-31T14:00:00Z"),  # (b) newest resolution first
        ("pull", B, "2026-10-31T13:00:00Z"),  # (a) the passed test at NOW+1h resolved the 401
    ]
    assert [e["error_kind"] for e in errors] == [None, None, "auth"]
    with engine.connect() as conn:
        checked = conn.execute(
            text("SELECT credential_checked_at FROM connections WHERE connection_id = 'conn-ex'")
        ).scalar_one()
    assert checked == "2026-10-31T13:00:00Z"

    # (d) 12 newer backfill chunks failed and were redone: the open gap fill is still listed, first
    for i in range(12):
        day = date(2026, 1, 1) + timedelta(days=i)
        failed = NOW + timedelta(hours=4, minutes=i)
        _job(queue, JobKind.BACKFILL, A, failed, error="503 busy", window=(day, day))
        _job(queue, JobKind.BACKFILL, A, failed + timedelta(minutes=30), window=(day, day))
    clock["now"] = NOW + timedelta(hours=6)
    errors = client.get("/api/connections/conn-ex").json()["errors"]
    assert errors[0]["kind"] == "gap_fill"
    assert errors[0]["resolved_at"] is None
    resolved = [e for e in errors if e["resolved_at"] is not None]
    assert len(resolved) == 10  # the newest ten resolved errors, never pushing the open one out
    assert [e["resolved_at"] for e in resolved] == sorted((e["resolved_at"] for e in resolved), reverse=True)
    assert resolved[0]["resolved_at"] == "2026-10-31T16:41:00Z"

    # resolved errors leave the list after 7 days; an open one stays
    clock["now"] = NOW + timedelta(days=8)
    errors = client.get("/api/connections/conn-ex").json()["errors"]
    assert [(e["kind"], e["resolved_at"]) for e in errors] == [("gap_fill", None)]


def test_a_credential_error_stays_open_while_the_connection_is_on_auth_error(client: TestClient) -> None:
    """P15.25: a later good job does not resolve a 401 while the connection is still auth_error; only a passed
    test or a status change does."""
    app_state = client.app.state  # type: ignore[attr-defined]
    engine = app_state.state_engine
    clock = {"now": NOW}
    app_state.clock = lambda: clock["now"]
    app_state.source_connectors = {"example_ads": _PassingConnector(app_state.connector_specs["example_ads"])}
    assert (
        _put(client, "/api/connections/conn-ex/credential", {"values": {"token": "tok"}}).status_code == 200
    )
    store = ProjectStore(engine)
    queue = JobQueue(engine)
    # an in-flight pull of another stream started before the 401 (a held connection starts no job, P15.29)
    started = NOW - timedelta(minutes=5)
    in_flight = queue.enqueue(JobKind.PULL, "conn-ex", A, priority=Priority.PULL, now=started)
    assert in_flight is not None
    assert queue.claim(in_flight, started)
    _job(queue, JobKind.PULL, B, NOW, error="401 token rejected", error_kind="auth")
    store.set_connection_status("conn-ex", "auth_error")
    # it finishes after the 401: the key is still rejected
    queue.complete(in_flight, NOW + timedelta(minutes=30))
    clock["now"] = NOW + timedelta(hours=1)
    detail = client.get("/api/connections/conn-ex").json()
    assert detail["connection"]["status"] == "auth_error"
    assert [(e["stream"], e["error_kind"], e["resolved_at"]) for e in detail["errors"]] == [(B, "auth", None)]

    # a passed test resolves it at the test's time
    clock["now"] = NOW + timedelta(hours=2)
    assert client.post("/api/connections/conn-ex/test", headers=_headers(client)).json()["ok"] is True
    errors = client.get("/api/connections/conn-ex").json()["errors"]
    assert [(e["stream"], e["resolved_at"]) for e in errors] == [(B, "2026-10-31T14:00:00Z")]

    # a stray 401 that did not stop the connection is resolved by the next good job, as before
    _job(queue, JobKind.PULL, A, NOW + timedelta(hours=3), error="401 once", error_kind="auth")
    _job(queue, JobKind.PULL, B, NOW + timedelta(hours=4))
    clock["now"] = NOW + timedelta(hours=5)
    errors = client.get("/api/connections/conn-ex").json()["errors"]
    assert [(e["stream"], e["resolved_at"]) for e in errors] == [
        (A, "2026-10-31T16:00:00Z"),
        (B, "2026-10-31T14:00:00Z"),
    ]


class _CountingConnector(_PassingConnector):
    """The passing example connector that counts the calls it would send to the provider."""

    def __init__(self, spec: ConnectorSpec) -> None:
        super().__init__(spec)
        self.calls = 0

    async def test_connection(self, credential: dict[str, str]) -> _Check:
        self.calls += 1
        return await super().test_connection(credential)


def test_a_key_saved_before_the_demo_marker_is_never_tested_against_the_provider(client: TestClient) -> None:
    """P22 review r1 (P22-R0-3): a read key saved on a demo connection by an earlier version stays in the
    vault, but the panel's Test and discovery refuse it like a new key, so no call reaches the provider."""
    from mia.state.demo import DEMO_CREDENTIAL_REFUSAL, mark_demo_connections

    app_state = client.app.state  # type: ignore[attr-defined]
    counting = _CountingConnector(app_state.connector_specs["example_ads"])
    app_state.source_connectors = {"example_ads": counting}
    saved = _put(client, "/api/connections/conn-ex/credential", {"values": {"token": "tok"}})
    assert saved.status_code == 200  # the earlier version: no demo marker yet
    mark_demo_connections(app_state.state_engine, ["conn-ex"])  # the upgrade keeps the marker and the key

    for path in ("/api/connections/conn-ex/test", "/api/connections/conn-ex/discover"):
        answer = client.post(path, headers=_headers(client))
        assert answer.status_code == 409, (path, answer.text)
        assert DEMO_CREDENTIAL_REFUSAL in answer.text
    assert counting.calls == 0


# --- P24.55: a demo source MIA cannot connect for real in this version says so --------------------------


def test_each_connection_says_whether_its_source_is_available_in_this_version(data_dir: Path) -> None:
    """Meta Ads and TikTok Ads ship as demo data only (``schedulable = False``): their connections say
    ``available_in_this_version`` false; Google Ads, RevenueCat, the built-in ECB rates and GitHub true."""
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        store = ProjectStore(c.app.state.state_engine)  # type: ignore[attr-defined]
        register_projects(store, build_world())
        store.add_connection("rc-own", source="revenuecat", level="account", display_name="RC")
        store.add_connection("builtin-ecb-fx", source="ecb_fx", level="account", display_name="ECB")
        store.add_connection("gh-own", source="github", level="account", display_name="GitHub")
        by_source = {x["source"]: x["available_in_this_version"] for x in c.get("/api/connections").json()}
        assert {s: by_source[s] for s in ("meta_ads", "tiktok_ads", "google_ads", "revenuecat")} == {
            "meta_ads": False,
            "tiktok_ads": False,
            "google_ads": True,
            "revenuecat": True,
        }
        assert (by_source["ecb_fx"], by_source["github"]) == (True, True)
        detail = c.get("/api/connections/conn-meta_ads").json()["connection"]
        assert detail["available_in_this_version"] is False
