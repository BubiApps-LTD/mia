# SPDX-License-Identifier: AGPL-3.0-only

"""P17.02: ``sources_catalog`` serves the panel's source cards over MCP.

The tool answers the same cards as ``GET /api/sources`` (same source IDs, order and credential field names),
each with a link to its ``mia://guide/source/<id>`` page; with ``source`` one card in full (guide steps, links
and form fields equal to the panel's). Both stay within the default response budget. No credential value
appears anywhere in the result, and a project-restricted token sees only its own projects' connections (U-09).
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine

from mia.app import create_app
from mia.mcp.budget import DEFAULT_BUDGET
from mia.mcp.reader import Caller
from mia.mcp.tools import FORBIDDEN_WORDS, TOOL_SCOPES, forbidden_tool_names
from mia.state import SqliteRecordStore
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.vault import Secret, Vault
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
FAKE_KEY = "sk_fake_catalog_key_8c1f2e"  # a fake credential value that must never be served
PROJECT_A = "prj-a"
PROJECT_B = "prj-b"
RC_A = "rc-a"  # project-level, owned by A
RC_B = "rc-b"  # project-level, owned by B
ADS_A = "ads-a"  # account-level, bound to A
ADS_FREE = "ads-free"  # account-level, bound to no project
ALL = Caller("tok-all", ("read",), None)
ONLY_A = Caller("tok-a", ("read",), (PROJECT_A,))
NO_SCOPE = Caller("tok-none", (), None)


async def _call(client: TestClient, caller: Caller, args: dict[str, Any]) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await client.app.state.mcp_server.call_tool("sources_catalog", args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


async def _data(client: TestClient, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    result = await _call(client, caller, args)
    assert not result.is_error, result.content
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    tool = next(t for t in await server.list_tools() if t.name == "sources_catalog")
    data = dict(result.structured_content)
    Draft202012Validator(tool.model_dump(mode="json", by_alias=True)["outputSchema"]).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]  # U-03 first, S-08 marked
    assert FAKE_KEY not in json.dumps(result.model_dump(mode="json"))  # U-08: text form included
    return data


def _within_budget(result: Any) -> bool:
    """The text form and the structured form each fit ~8k tokens, counted as one per three UTF-8 bytes."""
    text = "".join(c.text for c in result.content).encode()
    structured = json.dumps(result.structured_content, separators=(",", ":")).encode()
    return max(len(text), len(structured)) <= DEFAULT_BUDGET * 3


def _connections(data: dict[str, Any]) -> set[str]:
    return {c["connection_id"] for card in data["cards"] for c in card["connections"]}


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
        vault = Vault(client.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]
        for cid, owner in ((RC_A, PROJECT_A), (RC_B, PROJECT_B)):
            store.add_connection(
                cid,
                source="revenuecat",
                level="project",
                display_name=f"RevenueCat {cid}",
                owner_project_id=owner,
                credential=vault.sealed(credential_record_id(cid), Secret(json.dumps({"api_key": FAKE_KEY}))),
            )
        for cid in (ADS_A, ADS_FREE):
            store.add_connection(cid, source="apple_ads", level="account", display_name=f"Apple Ads {cid}")
        store.bind(PROJECT_A, ADS_A, "campaign", "c-1")
        yield client


async def test_sources_catalog_matches_the_panel_cards(site: TestClient) -> None:
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    assert forbidden_tool_names(["sources_catalog"]) == []
    tool = next(t for t in await server.list_tools() if t.name == "sources_catalog")
    assert not {w.strip(".,:;()").lower() for w in (tool.description or "").split()} & FORBIDDEN_WORDS
    assert TOOL_SCOPES["sources_catalog"] == "read"
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True

    panel = site.get("/api/sources").json()
    data = await _data(site, ALL, {})
    assert [c["source"] for c in data["cards"]] == [c["source"] for c in panel]  # same IDs, same order
    assert len(panel) >= 10  # the shipped card sources, not an empty catalog
    # the list stays within the default response budget (~8k tokens, one per three bytes), in either form
    assert _within_budget(await _call(site, ALL, {}))
    for ours, theirs in zip(data["cards"], panel, strict=True):
        names = [f["name"] for f in theirs["credential_fields"]]
        assert ours["credential_field_names"] == names, ours["source"]
        assert ours["guide_uri"] == f"mia://guide/source/{ours['source']}"
        for key in ("connection_level", "auth_type", "verification", "notice", "setup_minutes", "syncs"):
            assert ours[key] == theirs[key], (ours["source"], key)
        assert (ours["guide"], ours["guides"], ours["credential_fields"]) == (None, None, None)
        # one card in full: the panel's guide steps, links and form fields, within the budget too
        assert _within_budget(await _call(site, ALL, {"source": ours["source"]})), ours["source"]
        (full,) = (await _data(site, ALL, {"source": ours["source"]}))["cards"]
        for key in ("guide", "guides", "credential_fields", "connections"):
            assert full[key] == theirs[key], (ours["source"], key)
    # an all-projects token sees what the panel sees, credential saved but never served
    assert _connections(data) == {c["connection_id"] for card in panel for c in card["connections"]}
    assert _connections(data) == {RC_A, RC_B, ADS_A, ADS_FREE}
    rc = next(c for c in data["cards"] if c["source"] == "revenuecat")
    assert {c["connection_id"]: c["credential_set"] for c in rc["connections"]} == {RC_A: True, RC_B: True}
    assert "cards[].connections[].display_name" in data["untrusted"]["fields"]
    assert FAKE_KEY not in site.get("/api/sources").text

    # with project: the panel's view of that project (account-level connections stay listed)
    panel_a = site.get("/api/sources", params={"project_id": PROJECT_A}).json()
    all_a = await _data(site, ALL, {"project": PROJECT_A})
    assert _connections(all_a) == {c["connection_id"] for card in panel_a for c in card["connections"]}
    assert _connections(all_a) == {RC_A, ADS_A, ADS_FREE}

    # a project-A token sees only connections of project A (owned or bound), with or without project
    assert _connections(await _data(site, ONLY_A, {})) == {RC_A, ADS_A}
    assert _connections(await _data(site, ONLY_A, {"project": PROJECT_A})) == {RC_A, ADS_A}
    # the catalog itself is the same for every token
    assert [c["source"] for c in (await _data(site, ONLY_A, {}))["cards"]] == [c["source"] for c in panel]

    refused: list[tuple[Caller, dict[str, Any], str]] = [
        (ONLY_A, {"project": PROJECT_B}, "unknown project"),
        (ALL, {"project": "prj-missing"}, "unknown project"),
        (ALL, {"project": "portfolio"}, "not 'portfolio'"),
        (ALL, {"source": "no_such_source"}, "unknown source"),
        (NO_SCOPE, {}, "no read scope"),
    ]
    for caller, args, reason in refused:
        with pytest.raises(ToolError, match=reason):
            await _call(site, caller, args)
