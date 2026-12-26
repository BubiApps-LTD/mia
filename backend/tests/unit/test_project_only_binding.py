# SPDX-License-Identifier: AGPL-3.0-only

"""P24.30: a project-only connection binds the parts its key reaches after a passed test (INDIE-06, OPS-12).

A RevenueCat key connected to one project (``connection_level: project``, ``bound_selector: rc_project``)
used to stay "Waits for a project to be assigned" until the owner found Manage → Find apps and campaigns:
its pulls read only bound projects, and a project-only connection has nothing to assign. Now a passed Test
and a passed Test and save run the connector's discovery and mark every reached part of that selector type
that no project holds as the owner's (``method="auto"``). A discovery failure keeps the test's pass and the
wait; a part another project holds stays there (U-09); an account-level connection is never bound
automatically.
"""

from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from mia.app import create_app
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.errors import TransientError
from mia.connectors.base.spec import ConnectorSpec
from mia.connectors.ga4.connector import Ga4Connector
from mia.connectors.revenuecat.connector import RevenueCatConnector
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.projects import ProjectStore
from mia.state.schema import project_bindings
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
KEY = "sk_fakekey1234567890abcd"  # a fake credential for the fake connector
RC_PROJECT = "proj1a2b3c4d"


class FakeBoundConnector:
    """A shipped spec with a bound selector; ``discover`` answers from ``parts`` or raises ``failure``."""

    def __init__(self, spec: ConnectorSpec, selector: str, parts: list[DiscoveredPart]) -> None:
        self._spec = spec
        self.bound_selector = selector
        self.parts = parts
        self.failure: Exception | None = None
        self.calls: list[str] = []

    @property
    def spec(self) -> ConnectorSpec:
        return self._spec

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        self.calls.append("test")
        return ConnectionCheck(message="Reached 1 project.")

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        self.calls.append("discover")
        if self.failure is not None:
            raise self.failure
        return self.parts


@pytest.fixture
def connectors() -> dict[str, FakeBoundConnector]:
    rc = FakeBoundConnector(
        RevenueCatConnector().spec,
        "rc_project",
        [
            DiscoveredPart("rc_project", RC_PROJECT, "Snap Notes"),
            DiscoveredPart("store_app", "com.example.snap", "not the bound selector"),
        ],
    )
    ga4 = FakeBoundConnector(
        Ga4Connector().spec, "ga4_property", [DiscoveredPart("ga4_property", "123456", "Snap Notes GA4")]
    )
    return {"revenuecat": rc, "ga4": ga4}


@pytest.fixture
def client(connectors: dict[str, FakeBoundConnector]) -> Iterator[TestClient]:
    app = create_app()
    app.state.source_connectors = connectors
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        store = ProjectStore(c.app.state.state_engine)  # type: ignore[attr-defined]
        store.create_project("Snap Notes", project_id="p-snap")
        store.create_project("Run Club", project_id="p-run")
        yield c


def _post(client: TestClient, path: str, body: object = None) -> Any:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return client.post(path, json=body, headers={CSRF_HEADER: csrf_token(token)})


def _store(client: TestClient) -> ProjectStore:
    return ProjectStore(client.app.state.state_engine)  # type: ignore[attr-defined]


def _bindings(client: TestClient, connection_id: str) -> list[tuple[str, str, str, str]]:
    return sorted(
        (b.project_id, b.selector_type, b.selector_value, b.method)
        for b in _store(client).snapshot().bindings
        if b.connection_id == connection_id
    )


def _sync(client: TestClient, connection_id: str) -> dict[str, Any]:
    response = client.get(f"/api/connections/{connection_id}")
    assert response.status_code == 200, response.text
    sync: dict[str, Any] = response.json()["connection"]["sync"]
    return sync


def _connect_rc(client: TestClient) -> str:
    response = _post(
        client,
        "/api/sources/revenuecat/connect",
        {"display_name": "Snap RC", "project_id": "p-snap", "values": {"secret_key": KEY}},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["ok"] is True, result
    return str(result["connection_id"])


def _add_saved(client: TestClient, source: str, owner: str | None) -> str:
    """A connection with a saved key and no test yet (the panel's Add, then Test)."""
    response = _post(
        client,
        f"/api/sources/{source}/connections",
        {
            "display_name": f"{source} key",
            **({"project_id": owner} if owner is not None else {}),
            "values": {"secret_key": KEY} if source == "revenuecat" else {"service_account_json": "{}"},
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["connection"]["connection_id"])


def test_test_and_save_binds_the_reached_project_to_the_owner(client: TestClient) -> None:
    connection_id = _connect_rc(client)
    assert _bindings(client, connection_id) == [("p-snap", "rc_project", RC_PROJECT, "auto")]
    sync = _sync(client, connection_id)
    assert (sync["waiting_for"], sync["waiting_part"]) == (None, None)


def test_a_passed_test_binds_too(client: TestClient, connectors: dict[str, FakeBoundConnector]) -> None:
    connection_id = _add_saved(client, "revenuecat", "p-snap")
    assert _sync(client, connection_id)["waiting_for"] == "binding"
    result = _post(client, f"/api/connections/{connection_id}/test").json()
    assert (result["ok"], result["status"]) == (True, "active")
    assert _bindings(client, connection_id) == [("p-snap", "rc_project", RC_PROJECT, "auto")]
    assert _sync(client, connection_id)["waiting_for"] is None
    assert connectors["revenuecat"].calls == ["test", "discover"]
    # a repeated test changes nothing and fails nothing
    assert _post(client, f"/api/connections/{connection_id}/test").json()["ok"] is True
    assert _bindings(client, connection_id) == [("p-snap", "rc_project", RC_PROJECT, "auto")]


def test_a_discovery_failure_keeps_the_pass_and_the_wait(
    client: TestClient, connectors: dict[str, FakeBoundConnector]
) -> None:
    connectors["revenuecat"].failure = TransientError(f"503 upstream for key {KEY}")
    connection_id = _connect_rc(client)
    assert _bindings(client, connection_id) == []
    sync = _sync(client, connection_id)
    assert (sync["waiting_for"], sync["waiting_part"]) == ("binding", "project")
    again = _post(client, f"/api/connections/{connection_id}/test").json()
    assert (again["ok"], again["status"], again["error"]) == (True, "active", None)
    assert _sync(client, connection_id)["waiting_for"] == "binding"


def test_a_part_another_project_holds_stays_there(client: TestClient) -> None:
    """U-09: a part held elsewhere (an older binding) is never moved or doubled by the automatic binding."""
    connection_id = _add_saved(client, "revenuecat", "p-snap")
    with _store(client).engine.begin() as conn:
        conn.execute(
            insert(project_bindings).values(
                project_id="p-run",
                connection_id=connection_id,
                selector_type="rc_project",
                selector_value=RC_PROJECT,
                method="manual",
                created_at=datetime(2026, 12, 1, tzinfo=UTC).isoformat(),
            )
        )
    assert _post(client, f"/api/connections/{connection_id}/test").json()["ok"] is True
    assert _bindings(client, connection_id) == [("p-run", "rc_project", RC_PROJECT, "manual")]


def test_an_account_level_connection_gets_no_automatic_binding(
    client: TestClient, connectors: dict[str, FakeBoundConnector]
) -> None:
    connection_id = _add_saved(client, "ga4", None)
    assert _post(client, f"/api/connections/{connection_id}/test").json()["ok"] is True
    assert _bindings(client, connection_id) == []
    assert "discover" not in connectors["ga4"].calls
