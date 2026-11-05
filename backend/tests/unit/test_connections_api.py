# SPDX-License-Identifier: AGPL-3.0-only

"""P2.05: the Connections page API.

Connections with the projects they are bound to; a credential is replaced, never shown again (U-08);
streams switched on/off and rescheduled (never more often than declared) and the scheduler follows;
backfill progress, last success and recent errors from the job queue; token expiry; session + CSRF.
"""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.base.spec import ConnectorSpec, load_spec
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.scheduler import JobKind, JobQueue, Priority
from mia.state import SqliteRecordStore
from mia.state.connections import ConnectionStreamStore, credential_record_id
from mia.state.projects import ProjectStore
from mia.vault import Vault

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"
NOW = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)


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
        assert c.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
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
        assert c.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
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
    assert (insights["enabled"], insights["every"], insights["declared_every"], insights["overridden"]) == (
        True,
        "6h",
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

    later = _patch(client, path, {"every": "12h"}).json()["streams"][0]
    assert (later["enabled"], later["every"], later["overridden"]) == (False, "12h", True)

    assert _patch(client, path, {"every": "1h"}).status_code == 422  # more often than declared
    assert _patch(client, path, {"every": "soon"}).status_code == 422
    assert _patch(client, path, {"enabled": None}).status_code == 422
    assert _patch(client, "/api/connections/conn-ex/streams/nope", {"enabled": True}).status_code == 404
    assert _patch(client, "/api/connections/conn-rc/streams/x", {"enabled": True}).status_code == 404

    # the scheduler follows: a switched-off stream has no plan, an override replaces the interval
    store = ConnectionStreamStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    declared = [s.plan("conn-ex") for s in spec.streams]
    assert [p.stream for p in store.plans("conn-ex", declared)] == ["campaigns"]

    back = _patch(client, path, {"enabled": True, "every": None}).json()["streams"][0]
    assert (back["enabled"], back["every"], back["overridden"]) == (True, "6h", False)
    plans = {p.stream: p.every for p in store.plans("conn-ex", declared)}
    assert plans == {"insights_daily_country": timedelta(hours=6), "campaigns": timedelta(days=1)}
    _patch(client, path, {"every": "1d"})
    assert {p.stream: p.every for p in store.plans("conn-ex", declared)}[
        "insights_daily_country"
    ] == timedelta(days=1)


def test_backfill_progress_last_success_and_recent_errors(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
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
