# SPDX-License-Identifier: AGPL-3.0-only

"""P11.52: streams that cannot have data are not scheduled.

A connector's ``plannable(stream, connection)`` hook names the reason a stream can never pull data for a
connection. RevenueCat names one for ``webhook_events`` (no webhook route), ``transactions`` without an
export bucket and the four scan sub-streams. ``plans()`` leaves such a stream out (no job, no
``next_due``), deciding from the saved credential's filled field names only (U-08), and the panel shows
"Not scheduled: <reason>" for it.
"""

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from mia.app import create_app
from mia.connectors.base import ConnectionFacts, not_plannable
from mia.connectors.pulls import ConnectionPulls
from mia.connectors.revenuecat import RevenueCatConnector
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.scheduler import DropJob, Job, JobKind, JobQueue, JobStatus, Priority, Scheduler
from mia.state import open_state, state_path
from mia.state.connections import (
    credential_record_id,
    record_credential_fields,
    saved_credential_fields,
)
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
START = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
PROJECT = "pilot"
CONNECTION = "revenuecat-pilot"
SELECTOR = "rc_project"
RC_PROJECT = "proj1a2b3c4d"
KEY = {"secret_key": "sk_testtesttesttest"}  # a fake key: no request is made
EXPORT = {
    **KEY,
    "export_provider": "s3",
    "export_bucket": "rc-exports",
    "export_region": "us-east-1",
    "export_access_id": "AKIAFAKEFAKE",
    "export_secret": "fake-secret",
}
NEVER = {
    "webhook_events",
    "subscriptions",
    "purchases",
    "customer_attributes",
    "products",
    "subscription_transactions",
    "customer_events",
}


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("Pilot", project_id=PROJECT)
    store.add_connection(
        CONNECTION, source="revenuecat", level="project", display_name="RevenueCat", owner_project_id=PROJECT
    )
    store.bind(PROJECT, CONNECTION, SELECTOR, RC_PROJECT)
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret(json.dumps(KEY))
    )
    yield opened
    opened.dispose()


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _pulls(engine: Engine, data_dir: Path, clock: _Clock, credential: dict[str, str]) -> ConnectionPulls:
    shipped = RevenueCatConnector()
    return ConnectionPulls(
        engine, data_dir / "lake", lambda _cid: credential, lambda: {"revenuecat": shipped}, clock=clock
    )


def _queued_streams(engine: Engine) -> set[str]:
    return {
        j.stream
        for j in JobQueue(engine).jobs(status=JobStatus.QUEUED)
        if j.source_id == CONNECTION and j.kind in (JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL)
    }


def _day_of_ticks(engine: Engine, pulls: ConnectionPulls, clock: _Clock) -> set[str]:
    """24 hourly ticks; the queued pulls are not run (no network), only what the scheduler queues counts."""
    scheduler = Scheduler(
        JobQueue(engine), pulls.handlers(), plans=pulls.plans, coverage=pulls, only_handled=True, clock=clock
    )
    seen: set[str] = set()
    for _ in range(24):
        scheduler.enqueue_due()
        seen |= _queued_streams(engine)
        clock.now += timedelta(hours=1)
    return seen


def test_without_an_export_bucket_or_webhooks_only_streams_that_can_have_data_are_planned(
    engine: Engine, data_dir: Path
) -> None:
    record_credential_fields(engine, CONNECTION, KEY)
    queue = JobQueue(engine)
    # the pilot's state before P11.52: a webhook pull queued and its hourly schedule row
    queue.set_next_due(CONNECTION, "webhook_events", START)
    queue.enqueue(JobKind.PULL, CONNECTION, "webhook_events", priority=Priority.PULL, now=START)
    clock = _Clock(START)
    seen = _day_of_ticks(engine, _pulls(engine, data_dir, clock, KEY), clock)
    assert seen == {"customers", "charts", "offerings"}
    assert queue.next_due(CONNECTION, "webhook_events") is None
    assert queue.next_due(CONNECTION, "transactions") is None


def test_with_an_export_bucket_transactions_are_planned(engine: Engine, data_dir: Path) -> None:
    record_credential_fields(engine, CONNECTION, EXPORT)
    clock = _Clock(START)
    seen = _day_of_ticks(engine, _pulls(engine, data_dir, clock, EXPORT), clock)
    assert "transactions" in seen
    assert not seen & NEVER


def test_unknown_credential_fields_plan_transactions_until_a_pull_records_them(
    engine: Engine, data_dir: Path
) -> None:
    clock = _Clock(START)
    pulls = _pulls(engine, data_dir, clock, KEY)
    assert saved_credential_fields(engine, CONNECTION) is None  # saved before P11.52
    assert "transactions" in {p.stream for p in pulls.plans()}
    # a pull reads the credential anyway and records its filled field names, never a value (U-08)
    job = Job(1, JobKind.PULL, CONNECTION, "webhook_events", None, None, Priority.PULL, 1, JobStatus.RUNNING)
    # P14.14: the stream cannot have data, so the job is dropped rather than finished as a no-op pull
    with pytest.raises(DropJob, match="not scheduled: "):
        asyncio.run(pulls.handle(job))
    assert saved_credential_fields(engine, CONNECTION) == frozenset({"secret_key"})
    assert "transactions" not in {p.stream for p in pulls.plans()}


def test_revenuecat_reasons_read_field_names_only() -> None:
    rc = RevenueCatConnector()
    key_only = ConnectionFacts(CONNECTION, frozenset({"secret_key"}))
    with_export = ConnectionFacts(CONNECTION, frozenset(EXPORT))
    unknown = ConnectionFacts(CONNECTION)
    assert not_plannable(rc, "transactions", key_only) == (
        "no export bucket: subscription renewals come from the REST subscription transactions read (App "
        "Store and Play Store only); an export bucket adds renewal_number, refunded_at, offer and tax columns"
    )
    assert not_plannable(rc, "transactions", with_export) is None
    assert not_plannable(rc, "transactions", unknown) is None
    assert "webhook" in (not_plannable(rc, "webhook_events", key_only) or "")
    hooked = ConnectionFacts(CONNECTION, frozenset({*KEY, "webhook_authorization"}))
    assert "webhook route" in (not_plannable(rc, "webhook_events", hooked) or "")
    for stream in (
        "subscriptions",
        "purchases",
        "customer_attributes",
        "products",
        "subscription_transactions",
        "customer_events",
    ):
        assert not_plannable(rc, stream, key_only) == "written by the nightly customers scan"
    for stream in ("customers", "charts", "offerings"):
        assert not_plannable(rc, stream, key_only) is None
    assert not_plannable(object(), "anything", key_only) is None  # no hook: every stream is plannable


def test_credential_fields_keep_names_only(engine: Engine) -> None:
    record_credential_fields(engine, CONNECTION, {**KEY, "export_provider": "", "webhook_authorization": " "})
    assert saved_credential_fields(engine, CONNECTION) == frozenset({"secret_key"})


# --- panel API ---------------------------------------------------------------------------------------------


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app()
    app.state.source_connectors = {"revenuecat": RevenueCatConnector()}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        engine = c.app.state.state_engine  # type: ignore[attr-defined]
        store = ProjectStore(engine)
        store.create_project("Pilot", project_id=PROJECT)
        store.add_connection(
            CONNECTION,
            source="revenuecat",
            level="project",
            display_name="RevenueCat",
            owner_project_id=PROJECT,
        )
        store.bind(PROJECT, CONNECTION, SELECTOR, RC_PROJECT)
        yield c


def _detail(client: TestClient) -> dict[str, Any]:
    detail: dict[str, Any] = client.get(f"/api/connections/{CONNECTION}").json()
    listed = {c["connection_id"]: c for c in client.get("/api/connections").json()}
    assert listed[CONNECTION]["sync"] == detail["connection"]["sync"]
    return detail


def test_the_panel_says_not_scheduled_and_sync_now_skips_those_streams(client: TestClient) -> None:
    saved = client.put(
        f"/api/connections/{CONNECTION}/credential", json={"values": KEY}, headers=_headers(client)
    )
    assert saved.status_code == 200, saved.text
    detail = _detail(client)
    reasons = {s["name"]: s["not_scheduled"] for s in detail["streams"]}
    assert reasons["transactions"] == (
        "no export bucket: subscription renewals come from the REST subscription transactions read (App "
        "Store and Play Store only); an export bucket adds renewal_number, refunded_at, offer and tax columns"
    )
    assert reasons["customers"] is None
    assert {name for name, reason in reasons.items() if reason is not None} == NEVER | {"transactions"}
    sync = detail["connection"]["sync"]
    assert set(sync["not_scheduled"]) == NEVER | {"transactions"}
    assert sync["feeds_total"] == 3  # customers, charts, offerings

    # status is untested after a replaced credential; Sync now needs an accepted one
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    ProjectStore(engine).set_connection_status(CONNECTION, "active")
    assert client.post(f"/api/connections/{CONNECTION}/sync", headers=_headers(client)).status_code == 200
    queued = {j.stream for j in JobQueue(engine).jobs(status=JobStatus.QUEUED)}
    assert queued == {"customers", "charts", "offerings"}

    # with an export bucket saved, transactions is scheduled again
    saved = client.put(
        f"/api/connections/{CONNECTION}/credential", json={"values": EXPORT}, headers=_headers(client)
    )
    assert saved.status_code == 200, saved.text
    reasons = {s["name"]: s["not_scheduled"] for s in _detail(client)["streams"]}
    assert reasons["transactions"] is None
