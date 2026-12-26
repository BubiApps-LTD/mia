# SPDX-License-Identifier: AGPL-3.0-only

"""P16.04: an agent tests a connection over MCP (``connection_test``), like the panel's Test button.

The pilot incident: one stray 401 left the App Store Connect connection on ``auth_error`` and only the panel
could run the test. ``connection_test`` runs the same shared steps (``mia.manage.connections``): the holds
end, a passed test makes the connection ``active`` and plans its first sync. A token for another project,
or one without the ``sync`` scope, gets a tool error and changes nothing; the key never reaches the result
or the ``mcp_calls`` log (U-08/S-01, U-09).
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine, select

from mia.app import create_app
from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.app_store_connect.fake import (
    FakeAppStoreConnectApi,
    docs_credential,
    docs_key,
    docs_sample,
)
from mia.mcp.reader import Caller
from mia.scheduler import JobQueue
from mia.state import SqliteRecordStore
from mia.state.connections import credential_record_id
from mia.state.demo import DEMO_CREDENTIAL_REFUSAL, mark_demo_connections
from mia.state.holds import StreamHoldStore
from mia.state.projects import ProjectStore
from mia.state.schema import mcp_calls
from mia.vault import Secret, Vault

PRJ_A = "prj-alpha"
PRJ_B = "prj-bravo"
CONN = "conn-asc-a"
ASC_NOW = datetime(2026, 1, 8, 12, 0, tzinfo=UTC)
SYNC_A = Caller("tok-sync-a", ("sync",), (PRJ_A,))
READ_ONLY = Caller("tok-read", ("read",), None)


class _Site:
    def __init__(self, client: TestClient, key_pem: str, api: FakeAppStoreConnectApi) -> None:
        self.client = client
        self.app: Any = client.app
        self.engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
        self.key_pem = key_pem
        self.api = api


@pytest.fixture
def site() -> Iterator[_Site]:
    key = docs_key()
    credential = docs_credential(key)
    api = FakeAppStoreConnectApi(team=docs_sample(), public_key=key.public_key())
    app = create_app()
    app.state.source_connectors = {
        "app_store_connect": AppStoreConnectConnector(transport=api, now=lambda: ASC_NOW)
    }
    with TestClient(app) as client:
        app.state.pulls_connectors = True  # a scheduler that pulls connectors consumes the first-sync plan
        engine: Engine = app.state.state_engine
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id=PRJ_A)
        store.create_project("Bravo", project_id=PRJ_B)
        store.add_connection(CONN, source="app_store_connect", level="account", display_name="ASC")
        store.bind(PRJ_A, CONN, "store_app", "1500000001")
        vault = Vault(app.state.master_key.key, SqliteRecordStore(engine))
        vault.put(credential_record_id(CONN), Secret(json.dumps(credential)))
        store.set_connection_status(CONN, "auth_error")  # one stray 401 (the pilot incident)
        stream = app.state.source_connectors["app_store_connect"].spec.streams[0].name
        StreamHoldStore(engine).hold(
            CONN, stream, kind="auth", reason="AuthError: HTTP 401", basis={}, now=ASC_NOW
        )
        yield _Site(client, credential["private_key"], api)


async def _call(site: _Site, caller: Caller, args: dict[str, Any], tool: str = "connection_test") -> Any:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await site.app.state.mcp_server.call_tool(tool, args)
    finally:
        auth_context_var.reset(marker)


def _status(site: _Site) -> str:
    [found] = [c for c in ProjectStore(site.engine).snapshot().connections if c.connection_id == CONN]
    return found.status


def _key_lines(site: _Site) -> list[str]:
    return [line for line in site.key_pem.splitlines() if line and not line.startswith("-----")]


async def test_connection_test_tool_lifts_auth_error_like_the_panel(site: _Site) -> None:
    # another project's token and a read-only token are refused and change nothing (U-09, scope)
    with pytest.raises(ToolError, match="may not use that project"):
        await _call(site, SYNC_A, {"project": PRJ_B, "connection": CONN})
    with pytest.raises(ToolError, match="not found in this project"):
        await _call(site, Caller("tok-sync-b", ("sync",), (PRJ_B,)), {"project": PRJ_B, "connection": CONN})
    with pytest.raises(ToolError, match="no sync scope"):
        await _call(site, READ_ONLY, {"project": PRJ_A, "connection": CONN})
    assert _status(site) == "auth_error"
    assert StreamHoldStore(site.engine).holds(CONN) != {}

    # the sync token for project A runs the panel's Test: active again, holds ended, first sync planned
    result = await _call(site, SYNC_A, {"project": PRJ_A, "connection": CONN})
    assert not result.is_error, result.content
    tools = {t.name: t for t in await site.app.state.mcp_server.list_tools()}
    schema = tools["connection_test"].model_dump(mode="json", by_alias=True)["outputSchema"]
    data = dict(result.structured_content)
    Draft202012Validator(schema).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]  # U-03 first, S-08 marked
    assert data["untrusted"]["fields"] == ["message", "error.reason"]
    assert data["ok"] is True
    assert data["status"] == "active"
    assert data["error"] is None
    assert _status(site) == "active"
    assert StreamHoldStore(site.engine).holds(CONN) == {}
    spec = site.app.state.source_connectors["app_store_connect"].spec
    queue = JobQueue(site.engine)
    assert any(queue.next_due(CONN, s.name) is not None for s in spec.streams)

    # U-08/S-01: the key is in neither the result nor the mcp_calls log
    with site.engine.connect() as conn:
        rows = conn.execute(select(mcp_calls)).all()
    assert [r.tool for r in rows] == ["connection_test"] * 4
    logged = json.dumps([list(map(str, r)) for r in rows])
    shown = json.dumps(data) + "".join(getattr(c, "text", "") for c in result.content)
    for line in _key_lines(site):
        assert line not in shown
        assert line not in logged


async def test_a_demo_connection_with_a_key_from_an_earlier_version_never_calls_the_provider(
    site: _Site,
) -> None:
    """P22 review r1 (P22-R0-3): the key an earlier version saved on a demo connection stays in the vault, but
    ``connection_test`` and ``connection_discover`` refuse it like a new key: no call reaches the provider."""
    mark_demo_connections(site.engine, [CONN])
    configure = Caller("tok-configure-a", ("sync", "configure"), (PRJ_A,))
    for tool in ("connection_test", "connection_discover"):
        with pytest.raises(ToolError, match=DEMO_CREDENTIAL_REFUSAL):
            await _call(site, configure, {"project": PRJ_A, "connection": CONN}, tool)
    assert site.api.seen == []
    assert _status(site) == "auth_error"  # nothing recorded either
