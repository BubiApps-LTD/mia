# SPDX-License-Identifier: AGPL-3.0-only

"""P17.09: ``connection_disconnect`` and ``connection_writes_disable`` only reduce what can happen.

``connection_disconnect`` (scope ``admin``) runs the panel's "Disconnect" (``DELETE /api/connections/{id}``)
only after the human confirms in the client's form: a declined form changes nothing, an accepted one deletes
the read and the write key and keeps every lake file (U-04). A client without form mode gets the connection's
panel page and nothing changes. ``connection_writes_disable`` (scope ``configure``) runs "Disable writes"
(``DELETE /api/connections/{id}/writes``): the write record goes, the read credential stays. A connection of
project B is "not found" for project A (U-09).
"""

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import (
    ClientCapabilities,
    ElicitationCapability,
    ElicitResult,
    FormElicitationCapability,
    InputRequiredResult,
)
from sqlalchemy import Engine

from mia.app import create_app
from mia.mcp.connection_tools import ConnectionDisconnectResult, ConnectionToolService
from mia.mcp.elicit import CONFIRM
from mia.mcp.reader import Caller
from mia.mcp.tools import FORBIDDEN_WORDS, TOOL_SCOPES, forbidden_tool_names
from mia.state import SqliteRecordStore
from mia.state.connections import credential_record_id, write_credential_record_id
from mia.state.projects import ProjectStore
from mia.state.settings import set_public_url
from mia.vault import Secret, Vault
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
READ_KEY = "fake_meta_read_token_5d1c"  # fake credential values that must never be served
WRITE_KEY = "fake_meta_write_token_9e44"
ORIGIN = "https://mia.example.test"
PROJECT_A = "prj-a"
PROJECT_B = "prj-b"
META = "meta-shared"  # account level, bound to A and B
META_W = "meta-writes"  # account level, bound to A only
RC_A = "rc-a"  # revenuecat, project A: no write actions
META_B = "meta-b"  # bound to B only
ADMIN_A = Caller("tok-admin-a", ("admin",), (PROJECT_A,))
CONFIGURE_A = Caller("tok-conf-a", ("configure",), (PROJECT_A,))
CONFIGURE_ALL = Caller("tok-conf-all", ("configure",), None)
FORM_MODE = ClientCapabilities(elicitation=ElicitationCapability(form=FormElicitationCapability()))


async def _call(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await client.app.state.mcp_server.call_tool(tool, args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


async def _data(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await _call(client, caller, tool, args)
    assert not result.is_error, result.content
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    listed = next(t for t in await server.list_tools() if t.name == tool)
    data = dict(result.structured_content)
    Draft202012Validator(listed.model_dump(mode="json", by_alias=True)["outputSchema"]).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]  # U-03 first, S-08 marked
    text = json.dumps(result.model_dump(mode="json"))
    assert READ_KEY not in text  # U-08
    assert WRITE_KEY not in text
    return data


def _vault(client: TestClient) -> Vault:
    engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
    return Vault(client.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]


def _keys(client: TestClient, connection: str) -> tuple[bool, bool]:
    vault = _vault(client)
    return (
        vault.exists(credential_record_id(connection)),
        vault.exists(write_credential_record_id(connection)),
    )


def _status(client: TestClient, connection: str) -> str | None:
    return ProjectStore(client.app.state.state_engine).connection_status(connection)  # type: ignore[attr-defined]


def _lake(data_dir: Path) -> dict[str, str]:
    lake = data_dir / "lake"
    return {
        str(p.relative_to(lake)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(lake.rglob("*"))
        if p.is_file()
    }


@pytest.fixture
def site(tmp_path: Path, data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id=PROJECT_A)
        store.create_project("Bravo", project_id=PROJECT_B)
        vault = _vault(client)
        for cid, source, level, owner in (
            (META, "meta_ads", "account", None),
            (META_W, "meta_ads", "account", None),
            (META_B, "meta_ads", "account", None),
            (RC_A, "revenuecat", "project", PROJECT_A),
        ):
            store.add_connection(
                cid,
                source=source,
                level=level,
                display_name=f"Ads {cid}",
                owner_project_id=owner,
                credential=vault.sealed(credential_record_id(cid), Secret(json.dumps({"token": READ_KEY}))),
            )
            vault.put(write_credential_record_id(cid), Secret(json.dumps({"token": WRITE_KEY})))
        store.bind(PROJECT_A, META, "ad_account", "act_1")
        store.bind(PROJECT_B, META, "ad_account", "act_2")
        store.bind(PROJECT_A, META_W, "ad_account", "act_3")
        store.bind(PROJECT_B, META_B, "ad_account", "act_4")
        raw = data_dir / "lake" / "raw" / "meta_ads" / META / "pull-1.parquet"
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_bytes(b"synced rows stay")
        set_public_url(engine, ORIGIN)
        yield client


def _service(client: TestClient) -> ConnectionToolService:
    engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
    vault = _vault(client)
    return ConnectionToolService(
        lambda: engine, vault=lambda: vault, connectors=lambda: {}, pulls_connectors=lambda: False
    )


def _form(state: str | None = None, answer: ElicitResult | None = None) -> Any:
    return SimpleNamespace(
        protocol_version="2026-07-28",
        client_capabilities=FORM_MODE,
        request_state=state,
        input_responses=None if answer is None else {CONFIRM: answer},
    )


async def test_disconnect_needs_a_confirm_and_writes_disable_reduces(
    site: TestClient, data_dir: Path
) -> None:
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    listed = {t.name: t for t in await server.list_tools()}
    names = ["connection_disconnect", "connection_writes_disable"]
    assert forbidden_tool_names(names) == []
    assert TOOL_SCOPES["connection_disconnect"] == "admin"
    assert TOOL_SCOPES["connection_writes_disable"] == "configure"
    for name in names:
        tool = listed[name]
        assert not {w.strip(".,:;()'").lower() for w in (tool.description or "").split()} & FORBIDDEN_WORDS
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is False
        assert tool.annotations.destructive_hint is True
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False
        assert set(tool.input_schema["properties"]) == {"project", "connection"}  # no secret field
        assert "project" in tool.input_schema["required"]  # U-09
    lake = _lake(data_dir)
    assert lake

    # without form mode: the connection's panel page, and nothing changes
    plain = await _data(site, ADMIN_A, "connection_disconnect", {"project": PROJECT_A, "connection": META})
    assert plain["outcome"] == "human_step"
    assert plain["url"] == f"{ORIGIN}/connections/{META}"
    assert plain["panel_page"] == f"/connections/{META}"
    assert _keys(site, META) == (True, True)
    assert _status(site, META) == "active"

    service = _service(site)
    # form mode: asked with one form naming the connection and the projects (B only counted for an A token)
    asked = service.disconnect(ADMIN_A, PROJECT_A, META, _form())
    assert isinstance(asked, InputRequiredResult)
    request = (asked.input_requests or {})[CONFIRM]
    assert request.params.mode == "form"  # type: ignore[union-attr]
    message = request.params.message  # type: ignore[union-attr]
    assert META in message
    assert "Alpha (prj-a)" in message
    assert "1 other project" in message
    assert PROJECT_B not in message  # U-09
    assert "Bravo" not in message
    assert _keys(site, META) == (True, True)

    # declined (or answered no): nothing changes
    for answer in (
        ElicitResult(action="decline"),
        ElicitResult(action="cancel"),
        ElicitResult(action="accept", content={"disconnect": False}),
    ):
        declined = service.disconnect(ADMIN_A, PROJECT_A, META, _form(asked.request_state, answer))
        assert isinstance(declined, ConnectionDisconnectResult)
        assert declined.outcome == "declined"
        assert _keys(site, META) == (True, True)
        assert _status(site, META) == "active"

    # accepted: both keys go, the status is disconnected, every lake file stays (U-04)
    accepted = ElicitResult(action="accept", content={"disconnect": True})
    done = service.disconnect(ADMIN_A, PROJECT_A, META, _form(asked.request_state, accepted))
    assert isinstance(done, ConnectionDisconnectResult)
    assert done.outcome == "disconnected"
    assert done.credential_removed is True
    assert done.write_credential_removed is True
    assert [p.project_id for p in done.affected_projects] == [PROJECT_A]
    assert done.other_projects == 1
    assert _keys(site, META) == (False, False)
    assert _status(site, META) == "disconnected"
    assert _lake(data_dir) == lake
    # a repeat changes nothing and asks nothing
    again = service.disconnect(ADMIN_A, PROJECT_A, META, _form())
    assert isinstance(again, ConnectionDisconnectResult)
    assert again.outcome == "already_disconnected"

    # writes_disable: the write record goes, the read credential stays; a repeat gives the same state
    assert _keys(site, META_W) == (True, True)
    data = await _data(
        site, CONFIGURE_A, "connection_writes_disable", {"project": PROJECT_A, "connection": META_W}
    )
    assert data["connection"]["writes_enabled"] is False
    assert _keys(site, META_W) == (True, False)
    assert _status(site, META_W) == "active"
    await _data(site, CONFIGURE_A, "connection_writes_disable", {"project": PROJECT_A, "connection": META_W})
    assert _keys(site, META_W) == (True, False)
    # a source with no write actions is refused with the panel's text
    with pytest.raises(ToolError, match="revenuecat has no write actions"):
        await _call(
            site, CONFIGURE_A, "connection_writes_disable", {"project": PROJECT_A, "connection": RC_A}
        )

    # U-09 and scopes: project B's connection is "not found" for project A; nothing changes
    refused: list[tuple[Caller, str, dict[str, Any], str]] = [
        (ADMIN_A, "connection_disconnect", {"project": PROJECT_A, "connection": META_B}, "not found"),
        (ADMIN_A, "connection_disconnect", {"project": PROJECT_B, "connection": META_B}, "may not use"),
        (CONFIGURE_A, "connection_writes_disable", {"project": PROJECT_A, "connection": META_B}, "not found"),
        (
            CONFIGURE_ALL,
            "connection_writes_disable",
            {"project": PROJECT_A, "connection": META_B},
            "not found",
        ),
        (CONFIGURE_A, "connection_disconnect", {"project": PROJECT_A, "connection": RC_A}, "no admin scope"),
        (
            ADMIN_A,
            "connection_writes_disable",
            {"project": PROJECT_A, "connection": RC_A},
            "no configure scope",
        ),
        (ADMIN_A, "connection_disconnect", {"project": "portfolio", "connection": META_W}, "portfolio"),
    ]
    for caller, tool, args, reason in refused:
        with pytest.raises(ToolError, match=reason):
            await _call(site, caller, tool, args)
    with pytest.raises(Exception, match="not found"):
        service.disconnect(ADMIN_A, PROJECT_A, META_B, _form(asked.request_state, accepted))
    assert _keys(site, META_B) == (True, True)
    assert _status(site, META_B) == "active"
