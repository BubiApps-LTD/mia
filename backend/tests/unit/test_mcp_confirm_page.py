# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P16.22: irreversible CLI jobs are confirmed on a single-use MIA page.

A test operation in ``CONFIRMED_OPERATIONS`` records its runs; a probe tool asks for it with
``need_human_confirm``. The tool call runs nothing; a browser without a session gets the login; with a
session but without re-authentication nothing runs; with it the job runs once; a second submit and a changed
payload are refused; the agent's retry reports ``done`` (U-04, U-08, S-03, S-08, T-01).
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context
from mcp.types import InputRequiredResult
from sqlalchemy import select

from mia.app import create_app
from mia.manage.confirm import CONFIRMED_OPERATIONS, ConfirmedOperation, ConfirmRun
from mia.mcp.elicit import ConfirmStatus, need_human_confirm
from mia.mcp.server import MiaMCPServer, apply_public_url
from mia.mcp.tokens import MiaAccessToken, TokenStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token, totp_code
from mia.state import SqliteRecordStore
from mia.state.human_links import link_hash, sealed_record_id
from mia.state.schema import human_links
from mia.state.settings import set_public_url
from mia.vault import Vault
from tests._admin_setup import setup_code

ORIGIN = "https://mia.example.test"
PASSWORD = "a panel password for the confirm test"  # noqa: S105 - a test password
OPERATION = "test_drop_versions"
TOOL = "confirm_job_probe"
URL_MODE: dict[str, Any] = {"elicitation": {"url": {}}}


@pytest.fixture
def runs() -> Iterator[list[dict[str, Any]]]:
    """A test operation that records the payload of each run."""
    seen: list[dict[str, Any]] = []

    def record(run: ConfirmRun) -> None:
        seen.append(dict(run.payload))

    CONFIRMED_OPERATIONS[OPERATION] = ConfirmedOperation(
        name=OPERATION, title="Drop the test versions for good", cli="mia compact --drop", run=record
    )
    try:
        yield seen
    finally:
        del CONFIRMED_OPERATIONS[OPERATION]


def test_an_irreversible_job_runs_only_after_the_page_confirm(runs: list[dict[str, Any]]) -> None:
    app = create_app()
    server: MiaMCPServer = app.state.mcp_server

    @server.tool(name=TOOL)
    def confirm_job_probe(table: str, ctx: Context[Any, Any]) -> ConfirmStatus | InputRequiredResult:
        token = get_access_token()
        assert isinstance(token, MiaAccessToken)
        engine = app.state.state_engine
        return need_human_confirm(
            ctx,
            OPERATION,
            f"Drop the old versions of {table}",
            {"table": table},
            engine=engine,
            vault=Vault(app.state.master_key.key, SqliteRecordStore(engine)),
            principal=token.token_id,
            base_url=ORIGIN,
        )

    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        client.cookies.clear()  # the human's browser starts signed out
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        agent = TokenStore(engine).create("ops agent", scopes=["admin"]).token

        def call(table: str, *, state: str | None = None, capabilities: dict[str, Any] | None = None) -> Any:
            meta = {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": URL_MODE
                if capabilities is None
                else capabilities,
            }
            params: dict[str, Any] = {"name": TOOL, "arguments": {"table": table}, "_meta": meta}
            if state is not None:
                params["requestState"] = state
                params["inputResponses"] = {"confirm": {"action": "accept"}}
            reply = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Authorization": f"Bearer {agent}",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": TOOL,
                },
            )
            assert reply.status_code == 200, reply.text
            return reply.json()["result"]

        # a client without URL mode gets the CLI command and no link
        refused = call("core.fact", capabilities={})
        assert refused["isError"] is True
        assert "mia compact --drop" in json.dumps(refused)
        with engine.connect() as conn:
            assert conn.execute(select(human_links)).fetchall() == []

        # the tool call runs nothing: it returns one URL request on MIA's origin
        asked = call("core.fact")
        assert asked["resultType"] == "input_required", asked
        [request] = asked["inputRequests"].values()
        assert request["params"]["mode"] == "url"
        url = request["params"]["url"]
        assert url.startswith(f"{ORIGIN}/confirm/")
        link = url.rsplit("/", 1)[1]
        state = asked["requestState"]
        assert link not in state
        assert runs == []
        assert call("core.fact", state=state)["structuredContent"]["outcome"] == "pending"

        # a browser without a session sees the login: the shell is public, the request and submit are not
        shell = client.get(f"/confirm/{link}")
        assert shell.status_code == 200
        assert shell.headers["cache-control"] == "no-store"
        assert "core.fact" not in shell.text
        assert client.get(f"/api/confirm/{link}").status_code == 401
        assert client.post(f"/api/confirm/{link}", json={"digest": "0" * 64}).status_code == 401
        assert runs == []

        # with a session the page shows the operation, the agent's parts marked untrusted
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        form = client.get(f"/api/confirm/{link}")
        assert form.status_code == 200, form.text
        assert form.headers["cache-control"] == "no-store"
        shown = form.json()
        assert shown["title"] == "Drop the test versions for good"
        assert shown["requester"] == "ops agent"  # P24.07: the page names who asked
        assert shown["summary"] == "Drop the old versions of core.fact"
        assert shown["payload"] == {"table": "core.fact"}
        assert set(shown["untrusted"]) == {"summary", "payload"}
        digest = shown["digest"]

        # with a session but without re-authentication nothing runs, and the link stays usable
        assert client.post(f"/api/confirm/{link}", json={"digest": digest}).status_code == 403  # no CSRF
        bare = client.post(f"/api/confirm/{link}", json={"digest": digest}, headers=headers)
        assert bare.status_code == 403
        wrong = client.post(
            f"/api/confirm/{link}", json={"digest": digest, "password": "not it"}, headers=headers
        )
        assert wrong.status_code == 403
        stale = client.post(
            f"/api/confirm/{link}", json={"digest": "f" * 64, "password": PASSWORD}, headers=headers
        )
        assert stale.status_code == 409
        assert runs == []

        # with it, the job runs once
        done = client.post(
            f"/api/confirm/{link}", json={"digest": digest, "password": PASSWORD}, headers=headers
        )
        assert done.status_code == 200, done.text
        assert done.json() == {"outcome": "done", "reason": None}
        assert runs == [{"table": "core.fact"}]
        vault = Vault(app.state.master_key.key, SqliteRecordStore(engine))
        assert not vault.exists(sealed_record_id(link_hash(link)))  # the sealed request goes with the run

        # a second submit is refused
        again = client.post(
            f"/api/confirm/{link}", json={"digest": digest, "password": PASSWORD}, headers=headers
        )
        assert again.status_code == 404
        assert client.get(f"/api/confirm/{link}").status_code == 404
        assert runs == [{"table": "core.fact"}]

        # the retry reports done
        assert call("core.fact", state=state)["structuredContent"]["outcome"] == "done"

        # a changed payload is refused and runs nothing
        other = call("core.other")
        other_link = other["inputRequests"]["confirm"]["params"]["url"].rsplit("/", 1)[1]
        other_digest = client.get(f"/api/confirm/{other_link}").json()["digest"]
        changed = json.dumps(
            {
                "operation": OPERATION,
                "payload": {"table": "core.everything"},
                "summary": "Drop the old versions",
            }
        )
        vault.put(sealed_record_id(link_hash(other_link)), changed)
        assert client.get(f"/api/confirm/{other_link}").status_code == 409
        refused_change = client.post(
            f"/api/confirm/{other_link}",
            json={"digest": other_digest, "password": PASSWORD},
            headers=headers,
        )
        assert refused_change.status_code == 409
        assert runs == [{"table": "core.fact"}]
        assert call("core.other", state=other["requestState"])["structuredContent"]["outcome"] == "pending"

        # P24.51 (ADR-0044 decision (d)): with two-factor on, the password alone runs nothing and keeps the
        # link; the password and a current code run the job
        secret = client.post("/api/auth/totp/setup", json={"password": PASSWORD}, headers=headers).json()[
            "secret"
        ]
        step = int(datetime.now(UTC).timestamp()) // 30
        enabled = client.post(
            "/api/auth/totp/enable", json={"code": totp_code(secret, step)}, headers=headers
        )
        assert enabled.status_code == 204, enabled.text
        two = call("core.two")
        two_link = two["inputRequests"]["confirm"]["params"]["url"].rsplit("/", 1)[1]
        two_digest = client.get(f"/api/confirm/{two_link}").json()["digest"]
        one_factor = client.post(
            f"/api/confirm/{two_link}", json={"digest": two_digest, "password": PASSWORD}, headers=headers
        )
        assert one_factor.status_code == 403
        assert "password and your authenticator code" in one_factor.json()["detail"]
        assert runs == [{"table": "core.fact"}]
        assert client.get(f"/api/confirm/{two_link}").status_code == 200  # the link stays open
        both = client.post(
            f"/api/confirm/{two_link}",
            json={"digest": two_digest, "password": PASSWORD, "totp_code": totp_code(secret, step + 1)},
            headers=headers,
        )
        assert both.status_code == 200, both.text
        assert both.json() == {"outcome": "done", "reason": None}
        assert runs == [{"table": "core.fact"}, {"table": "core.two"}]
