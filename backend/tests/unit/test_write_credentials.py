# SPDX-License-Identifier: AGPL-3.0-only

"""P9.05 acceptance: write credentials are separate and exist only after "Enable writes" (D-13).

Through the real app (panel routes, vault, proposal and approval services, dispatcher) with a fake Meta
connector; no real ad account (U-02):

- a new ad network connection is read-only: no write credential record, the panel says writes are off, and
  a proposal on it is refused before any live read;
- "Enable writes" tests the pasted write credential first and seals it as a separate vault record only when
  the source accepts it; it is never returned (U-08) and the read credential is untouched;
- the dispatcher sends with the write credential only; live reads keep using the read credential;
- "Disable writes" deletes the record: new proposals are refused and an approved action fails at execution
  with nothing sent;
- a source without write actions has no "Enable writes"; an OAuth source (Google Ads) enables writes with a
  separate sign-in whose token becomes the write record, never the read credential.
"""

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from mia.actions.dispatch import DispatchRequest
from mia.actions.platforms import WRITE_SPECS
from mia.actions.proposals import ActionInput, ProposalError, Proposer
from mia.app import create_app
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.errors import AuthError
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.connectors.base.spec import ConnectorSpec
from mia.connectors.google_ads import GoogleAdsConnector
from mia.connectors.google_ads.fake import FakeGoogleAdsApi, docs_credential, docs_sample
from mia.connectors.meta_ads import MetaAdsConnector
from mia.connectors.registry import connector_by_id
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import SqliteRecordStore
from mia.state.connections import credential_record_id, write_credential_record_id, writes_enabled
from mia.state.projects import ProjectStore
from mia.vault import Vault
from tests._admin_setup import setup_code
from tests.unit.test_action_proposals import SetStatus

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
READ_TOKEN = "READ" + "r" * 30
WRITE_TOKEN = "WRITE" + "w" * 30
OTHER_TOKEN = "OTHER" + "o" * 30
ACCOUNT = "act_1234"
CALLBACK = "http://127.0.0.1:8484/oauth/callback"
PROPOSER = Proposer("tok-test", None)


@dataclass
class Account:
    """The fake Meta account: which tokens it accepts and every call with the token it came with."""

    accepted: set[str] = field(default_factory=lambda: {READ_TOKEN, WRITE_TOKEN})
    fields: dict[str, Any] = field(default_factory=lambda: {"campaign_id": "c1", "status": "ACTIVE"})
    calls: list[tuple[str, str]] = field(default_factory=list)


class FakeMeta:
    """Stands in for the Meta connector: the app builds it with a connection's credential values."""

    id = "meta_ads"
    account: ClassVar[Account] = Account()
    _spec: ClassVar[ConnectorSpec | None] = None

    def __init__(self, credential: Mapping[str, str] | None = None) -> None:
        self.credential = dict(credential or {})

    @property
    def spec(self) -> ConnectorSpec:
        if FakeMeta._spec is None:
            FakeMeta._spec = MetaAdsConnector().spec
        return FakeMeta._spec

    def _token(self, credential: Mapping[str, str]) -> str:
        token = credential.get("access_token", "")
        if token not in self.account.accepted:
            raise AuthError("Meta rejected the token")
        return token

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        self.account.calls.append(("test", self._token(credential)))
        return ConnectionCheck("Ad account readable")

    async def discover(self, credential: Mapping[str, str]) -> list[DiscoveredPart]:
        return []

    async def live_get(self, entity: str) -> LiveEntity:
        self.account.calls.append(("read", self._token(self.credential)))
        if entity != "campaign/c1":
            raise EntityNotFoundError(entity)
        return LiveEntity(entity, dict(self.account.fields), datetime.now(UTC))

    async def apply_write(self, request: DispatchRequest) -> None:
        self.account.calls.append(("write", self._token(self.credential)))
        self.account.fields.update(request.after)


@dataclass
class Site:
    client: TestClient
    engine: Engine
    account: Account

    def headers(self) -> dict[str, str]:
        token = self.client.cookies.get(SESSION_COOKIE)
        assert token is not None
        return {CSRF_HEADER: csrf_token(token)}

    def put(self, path: str, body: object) -> Any:
        return self.client.put(path, json=body, headers=self.headers())

    def delete(self, path: str) -> Any:
        return self.client.delete(path, headers=self.headers())

    def post(self, path: str, body: object = None) -> Any:
        return self.client.post(path, json=body, headers=self.headers())

    def vault(self) -> Vault:
        key = self.client.app.state.master_key.key  # type: ignore[attr-defined]
        return Vault(key, SqliteRecordStore(self.engine))

    def propose(self) -> dict[str, Any]:
        action = ActionInput("meta_ads", "campaign/c1", "set_status", {"status": "paused"})
        proposals = self.client.app.state.proposals  # type: ignore[attr-defined]
        return self.client.portal.call(  # type: ignore[union-attr]
            lambda: proposals.propose(PROPOSER, "p1", [action], "Pause for the test.")
        )

    def approve_and_execute(self, action_id: str) -> Any:
        approvals = self.client.app.state.approvals  # type: ignore[attr-defined]
        approval = approvals.approve(action_id, session_id="sess-test")
        return self.client.portal.call(lambda: approvals.execute(approval))  # type: ignore[union-attr]


@pytest.fixture
def site(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Site]:
    account = Account()
    monkeypatch.setattr(FakeMeta, "account", account)
    real = connector_by_id
    monkeypatch.setattr(
        "mia.app.connector_by_id", lambda source: FakeMeta() if source == "meta_ads" else real(source)
    )
    monkeypatch.setitem(WRITE_SPECS, ("meta_ads", "set_status"), SetStatus())
    app = create_app(scheduler=False)
    app.state.source_connectors = {"meta_ads": FakeMeta()}
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
        projects = ProjectStore(engine)
        projects.create_project("Alpha", project_id="p1")
        site = Site(client, engine, account)
        created = site.post(
            "/api/sources/meta_ads/connections",
            {"display_name": "Meta", "values": {"access_token": READ_TOKEN, "ad_account_id": ACCOUNT}},
        )
        assert created.status_code == 201, created.text
        conn = created.json()["connection"]["connection_id"]
        projects.bind("p1", conn, "campaign", "c1")
        assert site.post(f"/api/connections/{conn}/test").json()["ok"] is True
        rules = client.app.state.proposals.guardrails()  # type: ignore[attr-defined]
        rules.set_master_switch(True, actor="test")
        rules.set_enabled("meta_ads", "set_status", True, actor="test")
        site.connection = conn  # type: ignore[attr-defined]
        yield site


def _conn(site: Site) -> str:
    return str(site.connection)  # type: ignore[attr-defined]


def test_a_new_connection_is_read_only_and_cannot_be_proposed_on(site: Site) -> None:
    conn = _conn(site)
    assert not site.vault().exists(write_credential_record_id(conn))
    assert not writes_enabled(site.engine, conn)
    summary = site.client.get(f"/api/connections/{conn}").json()["connection"]
    assert (summary["writes_available"], summary["writes_enabled"]) == (True, False)
    reads_before = len(site.account.calls)
    with pytest.raises(ProposalError, match="writes are not enabled for this connection"):
        site.propose()
    assert len(site.account.calls) == reads_before  # refused before any live read
    caps = site.client.app.state.proposals.capabilities(PROPOSER, "p1")  # type: ignore[attr-defined]
    meta = next(p for p in caps["platforms"] if p["platform"] == "meta_ads")
    assert (meta["connections"], meta["writes_enabled_connections"]) == ([conn], [])


def test_enable_writes_tests_and_seals_a_separate_credential(site: Site) -> None:
    conn = _conn(site)
    site.account.accepted.discard(OTHER_TOKEN)
    refused = site.put(
        f"/api/connections/{conn}/writes", {"values": {"access_token": OTHER_TOKEN, "ad_account_id": ACCOUNT}}
    )
    assert refused.status_code == 422
    assert OTHER_TOKEN not in refused.text
    assert not site.vault().exists(write_credential_record_id(conn))

    missing = site.put(f"/api/connections/{conn}/writes", {"values": {"ad_account_id": ACCOUNT}})
    assert missing.status_code == 422
    assert not site.vault().exists(write_credential_record_id(conn))

    enabled = site.put(
        f"/api/connections/{conn}/writes", {"values": {"access_token": WRITE_TOKEN, "ad_account_id": ACCOUNT}}
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["connection"]["writes_enabled"] is True
    assert WRITE_TOKEN not in enabled.text  # U-08
    for listed in (
        site.client.get("/api/connections").text,
        site.client.get(f"/api/connections/{conn}").text,
    ):
        assert WRITE_TOKEN not in listed
        assert READ_TOKEN not in listed
    assert ("test", WRITE_TOKEN) in site.account.calls
    write = json.loads(site.vault().get(write_credential_record_id(conn)).reveal())
    read = json.loads(site.vault().get(credential_record_id(conn)).reveal())
    assert (write["access_token"], read["access_token"]) == (WRITE_TOKEN, READ_TOKEN)


def test_the_dispatcher_writes_with_the_write_credential_only(site: Site) -> None:
    conn = _conn(site)
    assert (
        site.put(
            f"/api/connections/{conn}/writes",
            {"values": {"access_token": WRITE_TOKEN, "ad_account_id": ACCOUNT}},
        ).status_code
        == 200
    )
    site.account.calls.clear()
    proposal = site.propose()
    [action] = proposal["actions"]
    outcome = site.approve_and_execute(action["action_id"])
    assert outcome.status == "applied", outcome
    writes = [token for kind, token in site.account.calls if kind == "write"]
    reads = {token for kind, token in site.account.calls if kind == "read"}
    assert writes == [WRITE_TOKEN]
    assert reads == {READ_TOKEN}  # proposal, staleness check and read-back read with the read credential


def test_disable_writes_deletes_the_credential_and_nothing_is_sent(site: Site) -> None:
    conn = _conn(site)
    assert (
        site.put(
            f"/api/connections/{conn}/writes",
            {"values": {"access_token": WRITE_TOKEN, "ad_account_id": ACCOUNT}},
        ).status_code
        == 200
    )
    [action] = site.propose()["actions"]
    disabled = site.delete(f"/api/connections/{conn}/writes")
    assert disabled.status_code == 200
    assert disabled.json()["connection"]["writes_enabled"] is False
    assert not site.vault().exists(write_credential_record_id(conn))
    assert site.vault().exists(credential_record_id(conn))  # reading goes on
    outcome = site.approve_and_execute(action["action_id"])
    assert outcome.status == "failed"
    assert "writes are no longer enabled" in (outcome.detail or "")
    assert not [c for c in site.account.calls if c[0] == "write"]
    with pytest.raises(ProposalError, match="writes are not enabled"):
        site.propose()


def test_routes_need_a_session_csrf_and_a_write_capable_source(site: Site) -> None:
    conn = _conn(site)
    body = {"values": {"access_token": WRITE_TOKEN, "ad_account_id": ACCOUNT}}
    assert site.client.put(f"/api/connections/{conn}/writes", json=body).status_code == 403
    assert site.client.delete(f"/api/connections/{conn}/writes").status_code == 403
    assert site.put("/api/connections/nope/writes", body).status_code == 404
    store = ProjectStore(site.engine)
    store.add_connection(
        "conn-rc", source="revenuecat", level="project", display_name="RC", owner_project_id="p1"
    )
    assert site.put("/api/connections/conn-rc/writes", body).status_code == 409
    assert site.delete("/api/connections/conn-rc/writes").status_code == 409
    assert site.client.get("/api/connections/conn-rc").json()["connection"]["writes_available"] is False
    assert not site.vault().exists(write_credential_record_id(conn))


def test_session_less_requests_are_refused(data_dir: Path) -> None:
    with TestClient(create_app(scheduler=False)) as c:
        assert c.put("/api/connections/c/writes", json={"values": {}}).status_code == 401
        assert c.delete("/api/connections/c/writes").status_code == 401


# --- OAuth sources: a separate sign-in -------------------------------------------------------------------


@pytest.fixture
def google(data_dir: Path) -> Iterator[tuple[TestClient, FakeGoogleAdsApi]]:
    api = FakeGoogleAdsApi(accounts=[docs_sample()])
    app = create_app(scheduler=False)
    app.state.source_connectors = {"google_ads": GoogleAdsConnector(transport=api)}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        yield c, api


def _sign_in(client: TestClient, api: FakeGoogleAdsApi, connection_id: str, purpose: str) -> Any:
    headers = {CSRF_HEADER: csrf_token(str(client.cookies.get(SESSION_COOKIE)))}
    started = client.post(
        f"/api/connections/{connection_id}/oauth/start",
        json={"redirect_uri": CALLBACK, "purpose": purpose},
        headers=headers,
    )
    assert started.status_code == 200, started.text
    query = {k: v[0] for k, v in parse_qs(urlsplit(started.json()["authorization_url"]).query).items()}
    code = api.authorize(query["code_challenge"], CALLBACK)
    return client.post("/api/oauth/complete", json={"state": query["state"], "code": code}, headers=headers)


def test_an_oauth_source_enables_writes_with_a_separate_sign_in(
    google: tuple[TestClient, FakeGoogleAdsApi],
) -> None:
    client, api = google
    headers = {CSRF_HEADER: csrf_token(str(client.cookies.get(SESSION_COOKIE)))}
    values = {k: v for k, v in docs_credential().items() if k != "refresh_token"}
    created = client.post(
        "/api/sources/google_ads/connections", json={"display_name": "Ads", "values": values}, headers=headers
    )
    connection_id = created.json()["connection"]["connection_id"]
    engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
    vault = Vault(client.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]

    assert _sign_in(client, api, connection_id, "read").json()["ok"] is True
    read_before = vault.get(credential_record_id(connection_id)).reveal()
    assert not vault.exists(write_credential_record_id(connection_id))

    pasted = client.put(f"/api/connections/{connection_id}/writes", json={"values": values}, headers=headers)
    assert pasted.status_code == 409  # the token comes from a sign-in, never a form

    done = _sign_in(client, api, connection_id, "write")
    assert done.json() == {"ok": True, "connection_id": connection_id, "error": None}
    write = json.loads(vault.get(write_credential_record_id(connection_id)).reveal())
    read = json.loads(vault.get(credential_record_id(connection_id)).reveal())
    assert vault.get(credential_record_id(connection_id)).reveal() == read_before
    assert write["refresh_token"] != read["refresh_token"]
    assert write["client_id"] == read["client_id"]
    detail = client.get(f"/api/connections/{connection_id}")
    assert detail.json()["connection"]["writes_enabled"] is True
    assert not any(t in detail.text for t in api.refresh_tokens)
