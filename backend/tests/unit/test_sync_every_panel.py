# SPDX-License-Identifier: AGPL-3.0-only

"""P11.57: each feed's effective interval and why, as the connection page shows it.

``StreamInfo.effective_every`` and ``interval_reason`` must match the scheduler's own plan
(``ConnectionStreamStore.plans``, ADR-0038) for a 3-hour connection with a daily-published stream, a
12-hour floor and a 1-hour floor; an override, a long "Sync every" and the publication moment too.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.base.spec import ConnectorSpec, load_spec
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.connections import ConnectionStreamStore
from mia.state.projects import ProjectStore
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"

# the example connector with three streams: daily-published (08:00 PT + 4 h grace), a 12 h and a 1 h floor
_STREAMS = """streams:
  - name: sales_daily
    cursor: date_window
    max_window_days: 30
    backfill_depth_days: 30
    restatement_days: 0
    replacement: {mode: replace_scope, scope: [account, source_date]}
    schedule:
      every: 6h
      min_every: 1d
      publication_lag_days: 1
      publication_time: "08:00"
      publication_tz: America/Los_Angeles
      publication_grace: 4h
    retention_window_days: null
  - name: audiences
    cursor: full_snapshot
    max_window_days: 1
    backfill_depth_days: 0
    restatement_days: 0
    replacement: {mode: keyed_upsert, scope: [audience_id]}
    schedule: {every: 12h, min_every: 12h, publication_lag_days: 0}
    retention_window_days: null
  - name: events
    cursor: date_window
    max_window_days: 1
    backfill_depth_days: 0
    restatement_days: 0
    replacement: {mode: keyed_upsert, scope: [event_id]}
    schedule: {every: 1h, min_every: 1h, publication_lag_days: 0}
    retention_window_days: null
"""


@pytest.fixture
def spec(tmp_path: Path) -> ConnectorSpec:
    text = EXAMPLE.read_text()
    path = tmp_path / "example" / "connector.yaml"
    path.parent.mkdir()
    path.write_text(text[: text.index("streams:")] + _STREAMS)
    return load_spec(path)


@pytest.fixture
def client(spec: ConnectorSpec) -> Iterator[TestClient]:
    app = create_app()
    app.state.connector_specs = {spec.id: spec}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        store = ProjectStore(c.app.state.state_engine)  # type: ignore[attr-defined]
        store.create_project("Snap Notes", project_id="p-snap")
        store.add_connection("conn-ex", source="example_ads", level="account", display_name="Studio")
        yield c


def _patch(client: TestClient, path: str, body: object) -> Any:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return client.patch(path, json=body, headers={CSRF_HEADER: csrf_token(token)})


def _feeds(client: TestClient) -> dict[str, dict[str, Any]]:
    return {s["name"]: s for s in client.get("/api/connections/conn-ex").json()["streams"]}


def _scheduler(client: TestClient, spec: ConnectorSpec) -> dict[str, timedelta]:
    store = ConnectionStreamStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    return {p.stream: p.every for p in store.plans("conn-ex", [s.plan("conn-ex") for s in spec.streams])}


_SECONDS = {"m": 60, "h": 3600, "d": 86400}


def _delta(text: str) -> timedelta:
    return timedelta(seconds=int(text[:-1]) * _SECONDS[text[-1]])


def test_effective_interval_and_reason_match_the_scheduler_plan(
    client: TestClient, spec: ConnectorSpec
) -> None:
    feeds = _feeds(client)
    assert client.get("/api/connections/conn-ex").json()["connection"]["sync_every"] == "3h"
    assert {n: (f["effective_every"], f["interval_reason"]) for n, f in feeds.items()} == {
        "sales_daily": ("1d", "publication"),
        "audiences": ("12h", "freshness_floor"),
        "events": ("3h", "sync_every"),
    }
    plan = _scheduler(client, spec)
    assert {n: _delta(f["effective_every"]) for n, f in feeds.items()} == plan
    assert all(f["every"] == f["effective_every"] for f in feeds.values())
    assert {n: f["min_every"] for n, f in feeds.items()} == {
        "sales_daily": "1d",
        "audiences": "12h",
        "events": "1h",
    }
    # the daily feed is pulled after its publication time + grace in the source's zone; intraday has none
    assert (feeds["sales_daily"]["publication_time"], feeds["sales_daily"]["publication_tz"]) == (
        "12:00",
        "America/Los_Angeles",
    )
    assert (feeds["events"]["publication_time"], feeds["events"]["publication_tz"]) == (None, None)


def test_reason_follows_an_override_and_a_longer_sync_every(client: TestClient, spec: ConnectorSpec) -> None:
    assert _patch(client, "/api/connections/conn-ex/streams/events", {"every": "6h"}).status_code == 200
    assert _patch(client, "/api/connections/conn-ex", {"sync_every": "24h"}).status_code == 200
    feeds = _feeds(client)
    assert {n: (f["effective_every"], f["interval_reason"]) for n, f in feeds.items()} == {
        "sales_daily": ("1d", "publication"),
        "audiences": ("1d", "sync_every"),
        "events": ("6h", "override"),
    }
    assert {n: _delta(f["effective_every"]) for n, f in feeds.items()} == _scheduler(client, spec)
    # an override on the daily feed still wins, and it still lands after publication
    assert _patch(client, "/api/connections/conn-ex/streams/sales_daily", {"every": "2d"}).status_code == 200
    daily = _feeds(client)["sales_daily"]
    assert (daily["effective_every"], daily["interval_reason"], daily["publication_time"]) == (
        "2d",
        "override",
        "12:00",
    )
