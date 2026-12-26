# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P17.08: an OAuth source signs in through the agent's credential link.

For an ``oauth2_user`` source (Google Ads here: it is the shipped Google source that signs in with the user's
own OAuth client; GA4 uses a service account key), ``connection_credential_link`` makes an ``oauth`` link.
The human's browser opens MIA's page, enters the OAuth client, starts the provider sign-in there, consents
at the (fake) provider and comes back to ``/oauth/callback``. The pending sign-in (state, PKCE verifier) lives
in ``state.sqlite`` and the vault, so MIA is re-created between the start and the callback and still
finishes it. The agent's retry learns ``saved_and_tested``; no code, state or refresh token reaches an MCP
output or an audit row, and the agent never calls ``/api/*``.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from mia.app import create_app
from mia.connectors.google_ads import GoogleAdsConnector
from mia.connectors.google_ads.fake import DOCS_REFRESH_TOKEN, FakeGoogleAdsApi, docs_credential, docs_sample
from mia.manage.connections import load_credential
from mia.mcp.server import apply_public_url
from mia.mcp.tokens import TokenStore
from mia.state import SqliteRecordStore
from mia.state.human_links import link_hash, sealed_record_id
from mia.state.projects import ProjectStore
from mia.state.schema import human_links, mcp_calls
from mia.state.settings import set_public_url
from mia.vault import Vault
from tests._admin_setup import setup_code
from tests.scenarios._mcp_agent import AGENT, CLIENT_HEADER, HumanBrowser, McpAgent, PageScript, Recorder

ORIGIN = "https://mia.example.test"
PASSWORD = "a panel password for the scenario"  # noqa: S105 - a test password
LINK = "connection_credential_link"
CLIENT_FIELDS = {k: v for k, v in docs_credential().items() if k != "refresh_token"}


@contextmanager
def _mia(api: FakeGoogleAdsApi) -> Iterator[tuple[FastAPI, Recorder, TestClient]]:
    """One life of the MIA process on the same data folder (``data_dir`` fixture) and master key."""
    app = create_app()
    app.state.source_connectors = {"google_ads": GoogleAdsConnector(transport=api)}
    recorder = Recorder(app)
    with TestClient(recorder, base_url=ORIGIN) as client:
        yield app, recorder, client


def _outputs(rounds: list[dict[str, Any]]) -> list[str]:
    return [json.dumps(r) for r in rounds]


def test_oauth_source_sign_in_through_the_link() -> None:
    api = FakeGoogleAdsApi(accounts=[docs_sample()])
    outputs: list[str] = []

    # --- first life: setup, the connection, the link and the start of the sign-in ------------------------
    with _mia(api) as (app, recorder, client):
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
        ProjectStore(engine).create_project("Alpha", project_id="prj-a")
        token = TokenStore(engine).create("all", scopes=["configure", "secrets"]).token

        # the agent adds the connection without a key (no URL mode on this call), then asks for the link
        created = McpAgent(client, token, url_mode=False).call(
            "connection_create", {"project": "prj-a", "source": "google_ads", "display_name": "Ads"}
        )
        outputs.append(json.dumps(created))
        connection_id = created["structuredContent"]["connection_id"]
        args = {"project": "prj-a", "connection": connection_id}
        agent = McpAgent(client, token)
        first = agent._post(LINK, args, None, None)
        assert first["resultType"] == "input_required", first
        [(key, request)] = first["inputRequests"].items()
        assert key == "oauth"
        assert request["params"]["mode"] == "url"
        url = request["params"]["url"]
        assert url.startswith(f"{ORIGIN}/connect/")
        assert "Google Ads" in request["params"]["message"]
        assert "sign in" in request["params"]["message"].lower()

        # the human opens the page, signs in to MIA, enters the OAuth client and starts the provider sign-in
        browser = HumanBrowser(client, {"oauth": PageScript(CLIENT_FIELDS)}, password=PASSWORD)
        authorization_url = browser.start_sign_in(key, url)
        query = {k: v[0] for k, v in parse_qs(urlsplit(authorization_url).query).items()}
        assert query["redirect_uri"] == f"{ORIGIN}/oauth/callback"
        assert query["code_challenge_method"] == "S256"
        # the pending sign-in is durable: an oauth row and a sealed verifier, never the clear state
        with engine.connect() as conn:
            rows = conn.execute(select(human_links).where(human_links.c.purpose == "oauth")).fetchall()
        assert link_hash(query["state"]) in {r.link_hash for r in rows}
        assert query["state"] not in json.dumps([[str(v) for v in r] for r in rows])
        vault = Vault(app.state.master_key.key, SqliteRecordStore(engine))
        assert vault.exists(sealed_record_id(link_hash(query["state"])))
        state = first["requestState"]
        responses = {key: {"action": "accept"}}
        outputs += _outputs(agent.rounds)
        first_calls = recorder.api_calls(AGENT)

    # the human consents at the provider, which redirects back with a code (MIA is down meanwhile)
    code = api.authorize(query["code_challenge"], query["redirect_uri"])
    callback = f"{ORIGIN}/oauth/callback?{urlencode({'state': query['state'], 'code': code})}"

    # --- second life: the callback finishes the same sign-in, the agent's retry learns the outcome -------
    with _mia(api) as (app, recorder, client):
        engine = app.state.state_engine
        apply_public_url(app.state.mcp_server, ORIGIN)
        browser = HumanBrowser(client, {"oauth": PageScript(CLIENT_FIELDS)}, password=PASSWORD)
        done = browser.finish_sign_in(callback)
        assert done == {"ok": True, "connection_id": connection_id, "error": None}
        vault = Vault(app.state.master_key.key, SqliteRecordStore(engine))
        assert not vault.exists(sealed_record_id(link_hash(query["state"])))  # the verifier is gone (S-01)

        agent = McpAgent(client, token)
        result = agent._post(LINK, args, state, responses)
        outputs += _outputs(agent.rounds)
        assert result.get("isError") is not True, result
        outcome = result["structuredContent"]
        assert outcome["outcome"] == "saved_and_tested", outcome
        assert outcome["status"] == "active"
        saved = load_credential(vault, connection_id)
        assert saved is not None
        assert saved["client_id"] == CLIENT_FIELDS["client_id"]
        refresh = saved["refresh_token"]
        assert refresh in api.refresh_tokens
        assert refresh != DOCS_REFRESH_TOKEN

        # the same callback cannot be used twice
        assert browser.finish_sign_in(callback, expect=400) is None

        # the agent spoke only MCP; no code, state or refresh token is in an MCP output or audit row
        assert first_calls == []
        assert recorder.api_calls(AGENT) == []
        with engine.connect() as conn:
            audit = conn.execute(select(mcp_calls)).fetchall()
        assert LINK in {r.tool for r in audit}
        outputs += [json.dumps([str(v) for v in r]) for r in audit]
    for text in outputs:
        assert code not in text
        assert query["state"] not in text
        assert refresh not in text
        assert CLIENT_FIELDS["client_secret"] not in text


def test_a_second_sign_in_from_the_same_link_saves_nothing() -> None:
    """P17 review r1: two tabs of one credential page start two provider sign-ins. The first callback uses
    the agent's single-use link up and saves its token; the second must not replace the saved credential
    the agent's outcome describes, so it is refused before anything is saved."""
    api = FakeGoogleAdsApi(accounts=[docs_sample()])
    with _mia(api) as (app, _recorder, client):
        engine = app.state.state_engine
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        client.cookies.clear()
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        ProjectStore(engine).create_project("Alpha", project_id="prj-a")
        token = TokenStore(engine).create("all", scopes=["configure", "secrets"]).token
        created = McpAgent(client, token, url_mode=False).call(
            "connection_create", {"project": "prj-a", "source": "google_ads", "display_name": "Ads"}
        )
        connection_id = created["structuredContent"]["connection_id"]
        first = McpAgent(client, token)._post(
            LINK, {"project": "prj-a", "connection": connection_id}, None, None
        )
        [(key, request)] = first["inputRequests"].items()
        browser = HumanBrowser(client, {"oauth": PageScript(CLIENT_FIELDS)}, password=PASSWORD)
        callbacks = []
        for _tab in range(2):
            started = browser.start_sign_in(key, request["params"]["url"])
            query = {k: v[0] for k, v in parse_qs(urlsplit(started).query).items()}
            code = api.authorize(query["code_challenge"], query["redirect_uri"])
            callbacks.append(f"{ORIGIN}/oauth/callback?{urlencode({'state': query['state'], 'code': code})}")
        vault = Vault(app.state.master_key.key, SqliteRecordStore(engine))
        assert browser.finish_sign_in(callbacks[0]) == {
            "ok": True,
            "connection_id": connection_id,
            "error": None,
        }
        saved = load_credential(vault, connection_id)
        assert saved is not None
        second = browser.finish_sign_in(callbacks[1])
        assert second is not None
        assert second["ok"] is False
        assert "already used" in second["error"]["reason"]
        assert load_credential(vault, connection_id) == saved  # the agent's outcome still describes it
