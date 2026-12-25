# SPDX-License-Identifier: AGPL-3.0-only

"""P2.06: the source card framework (J-02).

Cards in the wizard's category order with the step-by-step console guide and a credential form generated
from the connector's JSON schema; a connection created from a card keeps its credential in the vault; the
connection test and discovery call the connector, a failure is a readable reason with a fix link, and the
connection's status follows; discovered parts carry the project they are bound to (U-09).
"""

import copy
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from mia.app import create_app
from mia.connectors.base.card import CardConnector, ConnectionCheck, DiscoveredPart, readable_error
from mia.connectors.base.errors import (
    AuthError,
    BadResponse,
    ConnectorError,
    EgressRefused,
    PermissionMissing,
    RateLimited,
    RequestRejected,
    TransientError,
)
from mia.connectors.base.spec import AuthType, ConnectorSpec, SpecError, load_spec, parse_spec
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.scheduler import JobQueue
from mia.scheduler.model import from_text
from mia.state import SqliteRecordStore
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.vault import KeyFence, Vault, VaultError
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"
TOKEN = "tok-good-1234567890"  # noqa: S105 - a fake credential for the fake connector
GUIDE = "https://developers.example.com/docs/api-tokens"


def _raw() -> dict[str, Any]:
    raw: dict[str, Any] = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    return raw


def ads_spec() -> ConnectorSpec:
    raw = _raw()
    raw["auth"]["steps"] = [
        {"text": "Open the developer console and sign in.", "url": "https://console.example.com/"},
        {"text": "Create an API token with the ads_read permission."},
    ]
    raw["auth"]["notice"] = "Example Ads accepts company accounts only."
    raw["auth"]["setup_minutes"] = 2
    return parse_spec(raw, "ads")


def revenue_spec() -> ConnectorSpec:
    raw = _raw()
    raw.update(id="example_revenue", display_name="Example Revenue", category="revenue")
    raw["connection_level"] = "project"
    raw["verification"] = "docs"
    raw["auth"]["credential_schema"] = {
        "type": "object",
        "required": ["key", "region"],
        "properties": {
            "key": {"type": "string", "title": "Secret key", "pattern": "^sk_", "writeOnly": True},
            "region": {"type": "string", "title": "Region", "enum": ["eu", "us"]},
            "note": {"type": "string", "title": "Key file", "format": "textarea", "description": "Paste"},
        },
    }
    return parse_spec(raw, "revenue")


def reference_spec() -> ConnectorSpec:
    raw = _raw()
    raw.update(id="example_fx", display_name="Example FX", category="reference")
    raw["auth"] = {"type": "none"}
    return parse_spec(raw, "fx")


class FakeCardConnector:
    """Answers by the token: ``tok-good…`` passes; ``bad``, ``noperm``, ``slow`` and ``leak…`` fail."""

    def __init__(self, spec: ConnectorSpec) -> None:
        self._spec = spec
        self.calls: list[str] = []

    @property
    def spec(self) -> ConnectorSpec:
        return self._spec

    def _check(self, credential: Mapping[str, str]) -> None:
        token = credential.get("token", credential.get("key", ""))
        if token == "bad":  # noqa: S105 - fake credential values
            raise AuthError("401 invalid token")
        if token == "noperm":  # noqa: S105
            raise PermissionMissing("403", permission="ads_read")
        if token == "busy":  # noqa: S105
            raise RateLimited("429", retry_after=None)
        if token.startswith("leak"):
            raise RequestRejected(f"400 token {token} malformed", status=400)

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        self.calls.append("test")
        self._check(credential)
        return ConnectionCheck(message="Reached 2 ad accounts.")

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        self.calls.append("discover")
        self._check(credential)
        return [
            DiscoveredPart("ad_account", "act_2", "Run Club ads"),
            DiscoveredPart("ad_account", "act_1", "Snap Notes ads", name="Snap Notes Ads", detail="USD"),
            DiscoveredPart("ad_account", "act_1", "duplicate"),
            DiscoveredPart("pixel", "px_1", "not a binding type"),
        ]


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


@pytest.fixture
def connectors() -> dict[str, FakeCardConnector]:
    return {s.id: FakeCardConnector(s) for s in (revenue_spec(), ads_spec(), reference_spec())}


@pytest.fixture
def client(connectors: dict[str, FakeCardConnector]) -> Iterator[TestClient]:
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
    return client.post(path, json=body, headers=_headers(client))


def _saved_records(client: TestClient) -> dict[str, Any]:
    """Every sealed vault record. Read before a request, it holds only what the fixture's sign-in kept (the
    admin password's length, P24.13), so an equal read afterwards proves the request saved nothing."""
    store = SqliteRecordStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    records = {record_id: store.load(record_id) for record_id in store.record_ids()}
    assert not any(record_id.startswith("connection") for record_id in records), sorted(records)
    return records


def _connect(client: TestClient, token: str = TOKEN) -> str:
    response = _post(
        client,
        "/api/sources/example_ads/connections",
        {"display_name": "Studio ads", "values": {"token": token}},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["connection"]["connection_id"])


def test_routes_need_a_session_and_csrf(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.get("/api/sources").status_code == 401
        assert c.post("/api/sources/x/connections", json={}).status_code == 401
        assert c.post("/api/connections/c/test").status_code == 401
        assert c.post("/api/connections/c/discover").status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        # the shipped card sources in wizard order: RevenueCat since P4.03, App Store Connect since P4.05,
        # Google Play since P4.07, Google Ads since P4.08, Meta Ads since P4.10, Apple Ads since P4.12,
        # GA4 since P5.01, the BigQuery bridge since P5.03, AdMob since P5.04, AppLovin MAX since P5.05,
        # AppsFlyer since P6.05, Adjust since P6.06, Tenjin since P6.07 (one category sorts by name; ECB FX
        # needs no credential, so it has no card)
        assert [card["source"] for card in c.get("/api/sources").json()] == [
            "adapty",
            "revenuecat",
            "superwall",
            "app_store_connect",
            "google_play",
            "apple_ads",
            "google_ads",
            "meta_ads",
            "tiktok_ads",
            "bigquery_bridge",
            "ga4",
            "admob",
            "applovin_max",
            "adjust",
            "appsflyer",
            "tenjin",
        ]
        assert c.post("/api/connections/c/test").status_code == 403
        assert c.post("/api/connections/c/discover").status_code == 403


def test_cards_follow_the_category_order_with_guide_and_generated_form(client: TestClient) -> None:
    cards = client.get("/api/sources").json()
    assert [(c["source"], c["category"]) for c in cards] == [
        ("example_revenue", "revenue"),
        ("example_ads", "ads"),
    ]  # revenue before ads; the reference source needs no card
    revenue, ads = cards
    assert ads["connection_level"] == "account"
    # the card says which sources were checked only against the API docs (ADR-0033, P12.15)
    assert (ads["verification"], revenue["verification"]) == ("account", "docs")
    assert ads["auth_type"] == "api_key"
    assert ads["notice"] == "Example Ads accepts company accounts only."
    assert (ads["setup_minutes"], revenue["setup_minutes"]) == (2, None)  # the catalog tile's "~2 min"
    assert ads["guide"] == [
        {"text": "Open the developer console and sign in.", "url": "https://console.example.com/"},
        {"text": "Create an API token with the ads_read permission.", "url": None},
    ]
    assert ads["guides"] == [{"title": "Example Ads docs: API tokens", "url": GUIDE}]  # a named link (P13.14)
    assert ads["credential_fields"] == [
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
    fields = {f["name"]: f for f in revenue["credential_fields"]}
    assert (fields["key"]["secret"], fields["key"]["required"]) == (True, True)
    assert (fields["region"]["options"], fields["region"]["secret"]) == (["eu", "us"], False)
    assert (fields["note"]["multiline"], fields["note"]["required"], fields["note"]["description"]) == (
        True,
        False,
        "Paste",
    )
    assert client.get("/api/sources", params={"project_id": "nope"}).status_code == 404


def test_a_card_creates_an_account_connection_with_its_credential_sealed(client: TestClient) -> None:
    connection_id = _connect(client)
    detail = client.get(f"/api/connections/{connection_id}").json()
    assert detail["connection"]["level"] == "account"
    assert detail["connection"]["status"] == "untested"
    assert detail["connection"]["credential_set"] is True
    assert TOKEN not in client.get("/api/sources").text
    app = client.app
    vault = Vault(app.state.master_key.key, SqliteRecordStore(app.state.state_engine))  # type: ignore[attr-defined]
    assert TOKEN in vault.get(credential_record_id(connection_id)).reveal()
    card = next(c for c in client.get("/api/sources").json() if c["source"] == "example_ads")
    assert [
        (c["connection_id"], c["credential_set"], c["needs_sign_in"], c["expires_at"])
        for c in card["connections"]
    ] == [(connection_id, True, False, None)]  # an API key has no browser sign-in (P13.25)
    # an account-level source is connected once, not per project
    refused = _post(
        client,
        "/api/sources/example_ads/connections",
        {"display_name": "x", "project_id": "p-snap", "values": {"token": TOKEN}},
    )
    assert refused.status_code == 422


def test_a_project_level_card_needs_its_owner_and_the_schema_rules(client: TestClient) -> None:
    path = "/api/sources/example_revenue/connections"
    good = {"key": "sk_live_abc", "region": "eu"}
    assert _post(client, path, {"display_name": "RC", "values": good}).status_code == 422
    assert (
        _post(client, path, {"display_name": "RC", "project_id": "nope", "values": good}).status_code == 404
    )
    for values, needle in (
        ({"key": "pk_wrong", "region": "eu"}, "Secret key does not have the expected form"),
        ({"key": "sk_ok", "region": "mars"}, "Region must be one of eu, us"),
        ({"key": "sk_ok"}, "required credential fields are empty: region"),
        ({"key": "sk_ok", "region": "eu", "extra": "1"}, "unknown credential fields: extra"),
    ):
        response = _post(client, path, {"display_name": "RC", "project_id": "p-snap", "values": values})
        assert response.status_code == 422
        assert needle in response.text
        assert "pk_wrong" not in response.text
    created = _post(client, path, {"display_name": "RC", "project_id": "p-snap", "values": good})
    assert created.status_code == 201
    connection = created.json()["connection"]
    assert (connection["level"], connection["owner_project_id"]) == ("project", "p-snap")
    # another project's card does not offer this project's connection (U-09)
    run_cards = client.get("/api/sources", params={"project_id": "p-run"}).json()
    assert next(c for c in run_cards if c["source"] == "example_revenue")["connections"] == []
    snap_cards = client.get("/api/sources", params={"project_id": "p-snap"}).json()
    assert len(next(c for c in snap_cards if c["source"] == "example_revenue")["connections"]) == 1


def test_a_card_that_does_not_sync_says_so_and_saves_nothing(data_dir: Path) -> None:
    """P14.08: a connector marked not schedulable (no scheduler entry point yet) keeps its card, which says
    "Not syncing in this version"; neither save route stores its key, and the source is never called."""
    from mia.connectors.base.card import NOT_SYNCING

    raw = _raw()
    raw.update(id="example_later", display_name="Example Later")
    later = FakeCardConnector(parse_spec(raw, "later"))
    later.schedulable = False  # type: ignore[attr-defined]
    ads = FakeCardConnector(ads_spec())
    app = create_app()
    app.state.source_connectors = {"example_later": later, "example_ads": ads}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        cards = {card["source"]: card for card in c.get("/api/sources").json()}
        assert (cards["example_later"]["syncs"], cards["example_ads"]["syncs"]) == (False, True)
        body = {"display_name": "Later", "values": {"token": TOKEN}}
        for route in ("connections", "connect"):
            refused = _post(c, f"/api/sources/example_later/{route}", body)
            assert refused.status_code == 409, refused.text
            assert NOT_SYNCING in refused.json()["detail"]
        assert ProjectStore(c.app.state.state_engine).snapshot().connections == ()  # type: ignore[attr-defined]
        assert later.calls == []
        assert _post(c, "/api/sources/example_ads/connect", body).json()["ok"] is True


def test_unknown_or_cardless_sources_are_refused(client: TestClient) -> None:
    body = {"display_name": "x", "values": {"token": TOKEN}}
    assert _post(client, "/api/sources/nope/connections", body).status_code == 404
    assert _post(client, "/api/sources/example_fx/connections", body).status_code == 404


def test_a_passing_test_activates_the_connection(
    client: TestClient, connectors: dict[str, FakeCardConnector]
) -> None:
    connection_id = _connect(client)
    result = _post(client, f"/api/connections/{connection_id}/test").json()
    assert result == {"ok": True, "message": "Reached 2 ad accounts.", "error": None, "status": "active"}
    assert client.get(f"/api/connections/{connection_id}").json()["connection"]["status"] == "active"
    assert connectors["example_ads"].calls == ["test"]


def test_a_passing_test_plans_the_first_sync(client: TestClient) -> None:
    """P13.31 (R-06, V-01): a verified key has its first sync planned, so no screen says "none planned".

    Only where the app's scheduler pulls connectors (P11.13); the next test covers the app without one.
    """
    client.app.state.pulls_connectors = True  # type: ignore[attr-defined]
    connection_id = _connect(client)
    before = client.get(f"/api/connections/{connection_id}").json()["connection"]["sync"]
    assert before["next_run_at"] is None
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    queue = JobQueue(engine)
    streams = [s["name"] for s in client.get(f"/api/connections/{connection_id}").json()["streams"]]
    assert len(streams) >= 2
    # a feed that is off gets no plan
    off = streams[-1]
    response = client.patch(
        f"/api/connections/{connection_id}/streams/{off}", json={"enabled": False}, headers=_headers(client)
    )
    assert response.status_code == 200, response.text
    started = datetime.now(UTC).replace(microsecond=0)
    assert _post(client, f"/api/connections/{connection_id}/test").json()["ok"] is True
    for stream in streams[:-1]:
        due = queue.next_due(connection_id, stream)
        assert due is not None
        assert started <= from_text(due) <= datetime.now(UTC)
    assert queue.next_due(connection_id, off) is None
    sync = client.get(f"/api/connections/{connection_id}").json()["connection"]["sync"]
    assert sync["next_run_at"] is not None
    # a repeated test never moves a planned run
    later = datetime(2030, 1, 1, tzinfo=UTC)
    queue.set_next_due(connection_id, streams[0], later)
    assert _post(client, f"/api/connections/{connection_id}/test").json()["ok"] is True
    assert from_text(queue.next_due(connection_id, streams[0]) or "") == later
    # a failed test plans nothing
    rejected = _connect(client, "bad")
    assert _post(client, f"/api/connections/{rejected}/test").json()["ok"] is False
    assert all(queue.next_due(rejected, s) is None for s in streams)


def test_no_first_sync_is_promised_without_a_scheduler_that_pulls(
    connectors: dict[str, FakeCardConnector],
) -> None:
    """P13 review r1: without the app's scheduler nothing would ever consume a planned ``next_due``; a passed
    test then plans nothing and no screen says "Starts in a moment". With the scheduler the app pulls the
    connections (P11.13) and the first sync is planned and run (``test_connector_pulls``)."""
    app = create_app(scheduler=False)
    app.state.source_connectors = connectors
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        assert app.state.pulls_connectors is False
        connection_id = _connect(client)
        assert _post(client, f"/api/connections/{connection_id}/test").json()["ok"] is True
        queue = JobQueue(app.state.state_engine)
        streams = [s["name"] for s in client.get(f"/api/connections/{connection_id}").json()["streams"]]
        assert streams
        assert all(queue.next_due(connection_id, s) is None for s in streams)
        sync = client.get(f"/api/connections/{connection_id}").json()["connection"]["sync"]
        assert sync["next_run_at"] is None
        assert sync["activity"] == "idle"


@pytest.mark.parametrize(
    ("token", "kind", "needle", "fix", "status"),
    [
        ("bad", "AuthError", "Example Ads rejected the credential", GUIDE, "auth_error"),
        ("noperm", "PermissionMissing", "lacks the permission ads_read", GUIDE, "auth_error"),
        ("busy", "RateLimited", "is limiting requests right now", None, "untested"),
    ],
)
def test_a_failed_test_is_a_readable_reason_with_a_fix_link(
    client: TestClient, token: str, kind: str, needle: str, fix: str | None, status: str
) -> None:
    connection_id = _connect(client, token)
    result = _post(client, f"/api/connections/{connection_id}/test").json()
    assert result["ok"] is False
    assert result["error"]["kind"] == kind
    assert needle in result["error"]["reason"]
    assert result["error"]["fix_url"] == fix
    assert result["status"] == status
    assert client.get(f"/api/connections/{connection_id}").json()["connection"]["status"] == status


def test_a_credential_in_a_source_error_is_redacted(client: TestClient) -> None:
    secret = "leak-" + "echo" * 4  # a fake credential the fake source echoes back, built at run time
    connection_id = _connect(client, secret)
    for path in ("test", "discover"):
        response = _post(client, f"/api/connections/{connection_id}/{path}")
        assert response.status_code == 200
        assert secret not in response.text
        assert "[REDACTED]" in response.json()["error"]["reason"]


def test_discovery_lists_parts_with_their_project(client: TestClient) -> None:
    connection_id = _connect(client)
    _post(
        client,
        "/api/projects/p-snap/bindings",
        {
            "connection_id": connection_id,
            "selector_type": "ad_account",
            "selector_value": "act_1",
        },
    )
    result = _post(client, f"/api/connections/{connection_id}/discover").json()
    assert result["ok"] is True
    assert result["parts"] == [
        {
            "selector_type": "ad_account",
            "selector_value": "act_1",
            "label": "Snap Notes ads",
            "name": "Snap Notes Ads",
            "detail": "USD",
            "project_id": "p-snap",
            "project_name": "Snap Notes",
        },
        {
            "selector_type": "ad_account",
            "selector_value": "act_2",
            "label": "Run Club ads",
            "name": None,
            "detail": None,
            "project_id": None,
            "project_name": None,
        },
    ]
    # P13.26 (R-27): the reported name is kept, so the project's Sources tab names the account.
    detail = client.get("/api/projects/p-snap").json()
    assert [(b["selector_value"], b["name"]) for b in detail["bindings"]] == [("act_1", "Snap Notes Ads")]
    # P13.31 (R-27, V-05): the connection page's assignment table names the account too
    page = client.get(f"/api/connections/{connection_id}").json()
    assert [(b["selector_value"], b["name"]) for b in page["bindings"]] == [("act_1", "Snap Notes Ads")]
    failed = _post(client, f"/api/connections/{_connect(client, 'bad')}/discover").json()
    assert (failed["ok"], failed["parts"], failed["error"]["fix_url"]) == (False, [], GUIDE)


def test_test_and_discovery_need_a_shipped_connector_and_a_saved_credential(client: TestClient) -> None:
    store = ProjectStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    store.add_connection("conn-old", source="meta_ads", level="account", display_name="Meta")
    store.add_connection("conn-empty", source="example_ads", level="account", display_name="Empty")
    assert _post(client, "/api/connections/nope/test").status_code == 404
    assert _post(client, "/api/connections/conn-old/test").status_code == 404
    assert _post(client, "/api/connections/conn-empty/test").status_code == 409
    assert _post(client, "/api/connections/conn-empty/discover").status_code == 409


# --- P11.17 review fix: test first, persist only a key that works (U-08, U-09) ----------------------------


def _connect_tested(client: TestClient, source: str, body: dict[str, Any]) -> Any:
    response = _post(client, f"/api/sources/{source}/connect", body)
    assert response.status_code == 200, response.text
    return response.json()


def _sealed(client: TestClient, connection_id: str) -> str:
    app = client.app
    vault = Vault(app.state.master_key.key, SqliteRecordStore(app.state.state_engine))  # type: ignore[attr-defined]
    return vault.get(credential_record_id(connection_id)).reveal()


def _connection_ids(client: TestClient) -> list[str]:
    store = ProjectStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    return sorted(c.connection_id for c in store.snapshot().connections)


def test_test_and_save_keeps_nothing_of_a_key_that_fails(
    client: TestClient, connectors: dict[str, FakeCardConnector]
) -> None:
    """P11.17 review (blocker, U-08): a failed key was saved first, then stayed in the form; now nothing is
    saved until the source accepts it, so the panel never holds a saved credential in a field."""
    result = _connect_tested(
        client, "example_ads", {"display_name": "Studio ads", "values": {"token": "noperm"}}
    )
    assert result["ok"] is False
    assert result["connection_id"] is None
    assert result["error"]["kind"] == "PermissionMissing"
    assert result["error"]["fix_url"] == GUIDE
    assert _connection_ids(client) == []
    assert connectors["example_ads"].calls == ["test"]
    # a credential the source echoes back is redacted in the reason
    secret = "leak-" + "echo" * 4
    leaked = _post(
        client, "/api/sources/example_ads/connect", {"display_name": "x", "values": {"token": secret}}
    )
    assert secret not in leaked.text
    assert "[REDACTED]" in leaked.json()["error"]["reason"]
    assert _connection_ids(client) == []


def test_test_and_save_creates_an_active_connection_once_the_key_works(client: TestClient) -> None:
    client.app.state.pulls_connectors = True  # type: ignore[attr-defined]
    result = _connect_tested(
        client, "example_ads", {"display_name": "Studio ads", "values": {"token": TOKEN}}
    )
    assert (result["ok"], result["message"], result["error"]) == (True, "Reached 2 ad accounts.", None)
    connection_id = result["connection_id"]
    assert _connection_ids(client) == [connection_id]
    detail = client.get(f"/api/connections/{connection_id}").json()["connection"]
    assert (detail["status"], detail["display_name"], detail["level"]) == ("active", "Studio ads", "account")
    assert TOKEN in _sealed(client, connection_id)
    assert detail["sync"]["next_run_at"] is not None  # the first sync is planned like a passed test (P13.31)
    # a project-only source keeps its owner project
    owned = _connect_tested(
        client,
        "example_revenue",
        {"display_name": "RC", "project_id": "p-snap", "values": {"key": "sk_live_abc", "region": "eu"}},
    )
    assert owned["ok"] is True
    store = ProjectStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    made = next(c for c in store.snapshot().connections if c.connection_id == owned["connection_id"])
    assert (made.level, made.owner_project_id, made.status) == ("project", "p-snap", "active")


def test_test_and_save_replaces_a_key_only_once_the_new_one_works(client: TestClient) -> None:
    created = _connect_tested(
        client,
        "example_revenue",
        {"display_name": "RC", "project_id": "p-snap", "values": {"key": "sk_old", "region": "eu"}},
    )
    connection_id = created["connection_id"]
    body = {
        "connection_id": connection_id,
        "project_id": "p-snap",
        "values": {"key": "sk_ok", "region": "eu"},
    }
    replaced = _connect_tested(client, "example_revenue", body)
    assert replaced == {
        "ok": True,
        "message": "Reached 2 ad accounts.",
        "error": None,
        "connection_id": connection_id,
    }
    assert "sk_ok" in _sealed(client, connection_id)
    assert _connection_ids(client) == [connection_id]  # the same connection, never a second one


def test_a_failed_replacement_keeps_the_saved_key_and_status(client: TestClient) -> None:
    connection_id = _connect_tested(
        client, "example_ads", {"display_name": "Studio ads", "values": {"token": TOKEN}}
    )["connection_id"]
    failed = _connect_tested(
        client, "example_ads", {"connection_id": connection_id, "values": {"token": "bad"}}
    )
    assert (failed["ok"], failed["connection_id"], failed["error"]["kind"]) == (False, None, "AuthError")
    assert TOKEN in _sealed(client, connection_id)
    assert client.get(f"/api/connections/{connection_id}").json()["connection"]["status"] == "active"


# --- P11.17-P11.18 review r2: a tested key and the status it earned are one unit (U-08) -----------------


def fail_status_writes(engine: Any) -> None:
    """A status write that fails in the database (a full disk, a broken file): every status UPDATE aborts."""
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER fail_status_writes BEFORE UPDATE OF status ON connections"
            " BEGIN SELECT RAISE(ABORT, 'status write failed'); END"
        )


def test_a_replacement_whose_status_write_fails_keeps_the_saved_key(client: TestClient) -> None:
    """Review r2 (blocker, U-08): the vault committed the new key before the status write; when that write
    failed the route answered 500 with the key already saved (and the panel kept it in the form). Now the
    key and its status commit together or not at all."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    connection_id = _connect(client, "tok-old-1234567890")  # saved untested, so a passed test changes it
    saved = SqliteRecordStore(engine).load(credential_record_id(connection_id))
    fail_status_writes(engine)
    with pytest.raises(DBAPIError, match="status write failed"):
        _post(
            client,
            "/api/sources/example_ads/connect",
            {"connection_id": connection_id, "values": {"token": "tok-new-1234567890"}},
        )
    assert SqliteRecordStore(engine).load(credential_record_id(connection_id)) == saved
    assert "tok-old-1234567890" in _sealed(client, connection_id)
    assert ProjectStore(engine).connection_status(connection_id) == "untested"


def test_a_new_connection_whose_key_is_not_saved_leaves_no_connection(client: TestClient) -> None:
    """Review r2: the connection row committed before its key; a vault write the key fence refuses left an
    ``active`` connection without a credential. Now neither is saved."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    signed_in = _saved_records(client)
    SqliteRecordStore(engine).set_fence(KeyFence(active_key_id="another-master-key"))
    with pytest.raises(VaultError, match="was not saved"):
        _post(client, "/api/sources/example_ads/connect", {"display_name": "Ads", "values": {"token": TOKEN}})
    with pytest.raises(VaultError, match="was not saved"):
        _post(
            client,
            "/api/sources/example_ads/connections",
            {"display_name": "Ads", "values": {"token": TOKEN}},
        )
    assert _connection_ids(client) == []
    assert _saved_records(client) == signed_in


def test_a_replacement_takes_its_status_from_this_test(
    client: TestClient, connectors: dict[str, FakeCardConnector], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review r2 (major): the replacement compared a status read before the remote test; another request's
    ``auth_error`` set during the test survived a passed replacement that answered ok. The status now comes
    from this test and is written with the key."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    connection_id = _connect_tested(
        client, "example_ads", {"display_name": "Studio ads", "values": {"token": TOKEN}}
    )["connection_id"]
    fake = connectors["example_ads"]
    passing = fake.test_connection

    async def racing(credential: Mapping[str, str]) -> ConnectionCheck:
        # meanwhile a test of the old key (another request) finds it rejected
        ProjectStore(engine).set_connection_status(connection_id, "auth_error")
        return await passing(credential)

    monkeypatch.setattr(fake, "test_connection", racing)
    replaced = _connect_tested(
        client, "example_ads", {"connection_id": connection_id, "values": {"token": "tok-new-1234567890"}}
    )
    assert (replaced["ok"], replaced["connection_id"]) == (True, connection_id)
    assert "tok-new-1234567890" in _sealed(client, connection_id)
    assert ProjectStore(engine).connection_status(connection_id) == "active"


def test_a_refused_request_saves_nothing_even_after_the_test(
    client: TestClient, connectors: dict[str, FakeCardConnector], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review r2: the panel keeps a typed key only after ``ok: false`` or a 4xx, which must mean nothing was
    saved. A connection gone while its new key was tested is a 404 that leaves no key behind."""
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    signed_in = _saved_records(client)
    with engine.begin() as conn:  # a connection row the API never deletes, so the test removes it itself
        conn.exec_driver_sql(
            "INSERT INTO connections (connection_id, source, level, display_name, status, created_at)"
            " VALUES ('conn-gone', 'example_ads', 'account', 'Gone', 'active', '2026-11-01T00:00:00Z')"
        )
    fake = connectors["example_ads"]
    passing = fake.test_connection

    async def removed(credential: Mapping[str, str]) -> ConnectionCheck:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM connections WHERE connection_id = 'conn-gone'")
        return await passing(credential)

    monkeypatch.setattr(fake, "test_connection", removed)
    response = _post(
        client, "/api/sources/example_ads/connect", {"connection_id": "conn-gone", "values": {"token": TOKEN}}
    )
    assert response.status_code == 404
    assert _saved_records(client) == signed_in


def test_test_and_save_refuses_a_connection_of_another_project_or_source(
    client: TestClient, connectors: dict[str, FakeCardConnector]
) -> None:
    """P11.17 review (U-09): a key typed for project B never lands in project A's connection."""
    snap = _connect_tested(
        client,
        "example_revenue",
        {"display_name": "RC", "project_id": "p-snap", "values": {"key": "sk_snap", "region": "eu"}},
    )["connection_id"]
    ads = _connect_tested(client, "example_ads", {"display_name": "Ads", "values": {"token": TOKEN}})[
        "connection_id"
    ]
    connectors["example_revenue"].calls.clear()
    path = "/api/sources/example_revenue/connect"
    good = {"key": "sk_run", "region": "eu"}
    for body, code in (
        ({"connection_id": snap, "project_id": "p-run", "values": good}, 422),  # another project's connection
        ({"connection_id": snap, "values": good}, 422),  # a project-only replacement names its project
        ({"connection_id": ads, "project_id": "p-snap", "values": good}, 422),  # another source's connection
        ({"connection_id": "nope", "project_id": "p-snap", "values": good}, 404),
        ({"display_name": "RC", "values": good}, 422),  # a new project-only connection needs its project
        ({"display_name": "RC", "project_id": "nope", "values": good}, 404),
        ({"project_id": "p-run", "values": good}, 422),  # a new connection needs its name
        ({"display_name": "RC", "project_id": "p-run", "values": {"key": "pk_x", "region": "eu"}}, 422),
    ):
        assert _post(client, path, body).status_code == code, body
    assert connectors["example_revenue"].calls == []  # refused before the source is called
    assert "sk_snap" in _sealed(client, snap)
    # an account-level source has no owner project
    refused = _post(
        client,
        "/api/sources/example_ads/connect",
        {"display_name": "x", "project_id": "p-snap", "values": {"token": TOKEN}},
    )
    assert refused.status_code == 422
    assert _post(client, "/api/sources/nope/connect", {"display_name": "x", "values": {}}).status_code == 404
    assert (
        _post(client, "/api/sources/example_fx/connect", {"display_name": "x", "values": {}}).status_code
        == 404
    )


# --- the framework pieces ----------------------------------------------------------------------------


def test_the_fake_follows_the_card_protocol() -> None:
    assert isinstance(FakeCardConnector(ads_spec()), CardConnector)


@pytest.mark.parametrize(
    ("error", "needle", "fixed"),
    [
        (AuthError("401"), "rejected the credential", True),
        (PermissionMissing("403"), "lacks the permission it needs", True),
        (RateLimited("429", retry_after=None), "Test again later", False),
        (TransientError("timeout"), "did not answer in time", False),
        (EgressRefused("x"), "outside this connector's allowed domains", False),
        (RequestRejected("bad", status=400), "HTTP 400", True),
        (BadResponse("html"), "could not read", False),
        (ConnectorError("other"), "failed", True),
    ],
)
def test_readable_errors(error: ConnectorError, needle: str, fixed: bool) -> None:
    readable = readable_error(error, ads_spec())
    assert needle in readable.reason
    assert (readable.fix_url == GUIDE) is fixed


@pytest.mark.parametrize(
    ("patch", "needle"),
    [
        ({"steps": [{"text": "Open it", "url": "http://console.example.com"}]}, "auth.steps[0].url"),
        ({"steps": [{"url": "https://console.example.com"}]}, "auth.steps[0].text: is required"),
        ({"steps": "open the console"}, "auth.steps: must be a list"),
        ({"notice": ""}, "auth.notice: must be a non-empty string"),
        ({"setup_minutes": 0}, "auth.setup_minutes: must be between 1 and 120"),
        ({"setup_minutes": "2 min"}, "auth.setup_minutes: must be an integer"),
        (
            # E-05 / U-26: the panel appends "(optional)" itself, so a manifest title never says it
            {
                "credential_schema": {
                    "type": "object",
                    "properties": {"n": {"type": "string", "title": "Folder inside the bucket (Optional)"}},
                }
            },
            "properties.n.title: must not say (optional)",
        ),
        (
            {"credential_schema": {"type": "object", "properties": {"n": {"type": "integer"}}}},
            "properties.n: must be a mapping with type: string",
        ),
        (
            {"credential_schema": {"type": "object", "properties": {"n": {"type": "string", "enum": []}}}},
            "properties.n.enum",
        ),
        (
            {
                "credential_schema": {
                    "type": "object",
                    "properties": {"n": {"type": "string", "pattern": "("}},
                }
            },
            "properties.n.pattern",
        ),
        (
            {"credential_schema": {"type": "object", "required": ["x"], "properties": {}}},
            "auth.credential_schema.required",
        ),
    ],
)
def test_guide_steps_and_form_schema_are_validated(patch: dict[str, Any], needle: str) -> None:
    raw = copy.deepcopy(_raw())
    raw["auth"].update(patch)
    with pytest.raises(SpecError) as caught:
        parse_spec(raw, "t")
    assert any(needle in p for p in caught.value.problems), caught.value.problems


def test_no_shipped_manifest_title_says_optional() -> None:
    """E-05 regression ("Secret API key (optional) (optional)"): no shipped manifest title says it."""
    manifests = sorted((Path(__file__).resolve().parents[2] / "mia" / "connectors").glob("*/connector.yaml"))
    specs = [load_spec(path) for path in manifests]
    assert specs
    titles = [
        str(prop.get("title", ""))
        for spec in specs
        for prop in (spec.auth.credential_schema.get("properties") or {}).values()
    ]
    assert titles
    assert not [t for t in titles if "(optional)" in t.lower()]
    cards = [s for s in specs if s.auth.type is not AuthType.NONE and s.category.value != "reference"]
    assert all(s.auth.setup_minutes is not None for s in cards), [
        s.id for s in cards if s.auth.setup_minutes is None
    ]
