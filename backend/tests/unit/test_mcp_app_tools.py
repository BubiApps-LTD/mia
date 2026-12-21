# SPDX-License-Identifier: AGPL-3.0-only

"""P17.13: ``app_add``, ``app_update`` and ``app_remove`` match the panel's Apps tab.

The three tools (scope ``configure``) run ``mia.manage.projects`` (``add_app``, ``update_app``,
``remove_app``), the code of ``POST``/``PATCH``/``DELETE /api/projects/{id}/apps``. A store link is read like
the panel's app dialog (``panel/src/projects/store-link.ts``): an App Store link gives the App Store ID, a
Google Play link the package name, and nothing is fetched (U-05). A store key of another project's app is
refused (U-09); an app picked through a connection binds its ``store_app`` part, the binding follows a key
change and goes with the app.
"""

import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine

from mia.app import create_app
from mia.manage.projects import StoreLink, parse_store_link
from mia.mcp.reader import Caller
from mia.mcp.tools import FORBIDDEN_WORDS, TOOL_SCOPES, forbidden_tool_names
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.projects import ProjectStore
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
PROJECT_A = "prj-a"
PROJECT_B = "prj-b"
ASC = "conn-asc"  # account-level App Store Connect connection
PLAY = "conn-play"  # account-level Google Play connection
OWN_B = "conn-own-b"  # project-level of B: never usable by A (U-09)
CONFIGURE_ALL = Caller("tok-all", ("read", "configure"), None)
CONFIGURE_A = Caller("tok-a", ("read", "configure"), (PROJECT_A,))
READ_ALL = Caller("tok-read", ("read",), None)
TOOLS = ("app_add", "app_update", "app_remove")
APP_STORE = "https://apps.apple.com/us/app/snap-notes/id6450000001"
PLAY_LINK = "https://play.google.com/store/apps/details?hl=en&id=com.acme.snap"

# The cases of panel/src/projects/store-link.test.ts (P13.09): what the panel's dialog reads from each link
PANEL_LINKS: dict[str, StoreLink | None] = {
    "https://apps.apple.com/us/app/snap-notes/id6450000001": StoreLink("ios", apple_adam_id="6450000001"),
    "https://apps.apple.com/app/id6450000001?platform=iphone": StoreLink("ios", apple_adam_id="6450000001"),
    "apps.apple.com/tr/app/snap/id6450000001": StoreLink("ios", apple_adam_id="6450000001"),
    "  https://itunes.apple.com/us/app/snap/id6450000001?mt=8  ": StoreLink(
        "ios", apple_adam_id="6450000001"
    ),
    "https://APPS.APPLE.COM/app/id6450000001/": StoreLink("ios", apple_adam_id="6450000001"),
    "https://play.google.com/store/apps/details?id=com.acme.snap": StoreLink(
        "android", package_name="com.acme.snap"
    ),
    "play.google.com/store/apps/details?hl=en&id=com.acme.snap_2": StoreLink(
        "android", package_name="com.acme.snap_2"
    ),
    "https://play.google.com/store/apps/details/?id=com.acme.snap": StoreLink(
        "android", package_name="com.acme.snap"
    ),
    "": None,
    "com.acme.snap": None,
    "https://example.com/app/id6450000001": None,
    "https://apps.apple.com.evil.test/app/id6450000001": None,
    "https://apps.apple.com/us/app/snap": None,
    "https://apps.apple.com/app/id0123": None,
    "https://play.google.com/store/apps/details": None,
    "https://play.google.com/store/apps/details?id=1com.bad": None,
    "https://play.google.com/store/apps/developer?id=Acme": None,
    "javascript:alert(1)": None,
    "ftp://apps.apple.com/app/id6450000001": None,
}


@pytest.fixture
def site(tmp_path: Path, data_dir: Path) -> Iterator[TestClient]:
    app = create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine: Engine = app.state.state_engine
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id=PROJECT_A)
        store.create_project("Bravo", project_id=PROJECT_B)
        store.add_connection(ASC, source="app_store_connect", level="account", display_name="ASC")
        store.add_connection(PLAY, source="google_play", level="account", display_name="Play")
        store.add_connection(
            OWN_B, source="app_store_connect", level="project", display_name="B", owner_project_id=PROJECT_B
        )
        yield client


@pytest.fixture
def egress(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every outbound request or socket connect (U-05); the in-process test client uses neither."""
    seen: list[str] = []

    def sync_send(self: Any, request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        raise AssertionError(f"outbound request: {request.url}")

    async def async_send(self: Any, request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        raise AssertionError(f"outbound request: {request.url}")

    real_connect = socket.socket.connect

    def connect(self: socket.socket, address: Any) -> None:
        if self.family in (socket.AF_INET, socket.AF_INET6):
            seen.append(f"socket {address}")
        return real_connect(self, address)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", sync_send)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_send)
    monkeypatch.setattr(socket.socket, "connect", connect)
    return seen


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
    return data


async def _refused(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> str:
    with pytest.raises(ToolError) as refused:
        await _call(client, caller, tool, args)
    return str(refused.value)


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _bindings(engine: Engine, project: str) -> set[tuple[str, str, str]]:
    return {
        (b.connection_id, b.selector_type, b.selector_value)
        for b in ProjectStore(engine).snapshot().bindings
        if b.project_id == project
    }


async def test_apps_over_mcp_match_the_panel(site: TestClient, egress: list[str]) -> None:
    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    listed = {t.name: t for t in await server.list_tools()}
    assert forbidden_tool_names(list(TOOLS)) == []
    for name in TOOLS:
        tool = listed[name]
        assert not {w.strip(".,:;()'").lower() for w in (tool.description or "").split()} & FORBIDDEN_WORDS
        assert TOOL_SCOPES[name] == "configure"
        assert "project" in tool.input_schema["required"]  # U-09
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is False
        assert tool.annotations.open_world_hint is False  # U-05: links are parsed, never fetched
    assert listed["app_add"].annotations.idempotent_hint is False
    assert listed["app_update"].annotations.idempotent_hint is True
    assert listed["app_remove"].annotations.destructive_hint is True

    # the panel's link reader, case by case
    for link, expected in PANEL_LINKS.items():
        assert parse_store_link(link) == expected, link

    # an App Store link gives the App Store ID; the bundle ID is not in it and is asked for
    text = await _refused(
        site, CONFIGURE_ALL, "app_add", {"project": PROJECT_A, "name": "Snap", "store_link": APP_STORE}
    )
    assert "bundle ID" in text
    ios = await _data(
        site,
        CONFIGURE_ALL,
        "app_add",
        {
            "project": PROJECT_A,
            "name": "Snap iOS",
            "store_link": APP_STORE,
            "bundle_id": "com.acme.snap",
            "connection": ASC,
        },
    )
    assert ios["changed"] is True
    added = next(a for a in ios["apps"] if a["app_id"] == ios["app_id"])
    assert (added["platform"], added["bundle_id"], added["apple_adam_id"], added["package_name"]) == (
        "ios",
        "com.acme.snap",
        "6450000001",
        None,
    )
    assert added["connection_id"] == ASC
    assert (ASC, "store_app", "6450000001") in _bindings(engine, PROJECT_A)

    # a Play link gives the package name; the platform comes from the link
    android = await _data(
        site,
        CONFIGURE_ALL,
        "app_add",
        {"project": PROJECT_A, "name": "Snap Android", "store_link": PLAY_LINK},
    )
    added = next(a for a in android["apps"] if a["app_id"] == android["app_id"])
    assert (added["platform"], added["package_name"], added["bundle_id"]) == (
        "android",
        "com.acme.snap",
        None,
    )

    # the panel adds the same kind of app with the same fields from the same IDs
    panel = site.post(
        f"/api/projects/{PROJECT_A}/apps",
        json={"platform": "android", "name": "Twin", "package_name": "com.acme.twin"},
        headers=_headers(site),
    )
    assert panel.status_code == 201, panel.text
    twin = await _data(
        site,
        CONFIGURE_ALL,
        "app_add",
        {
            "project": PROJECT_A,
            "name": "Twin 2",
            "store_link": "https://play.google.com/store/apps/details?id=com.acme.twin2",
        },
    )
    panel_app = next(a for a in panel.json()["project"]["apps"] if a["name"] == "Twin")
    mcp_app = next(a for a in twin["apps"] if a["app_id"] == twin["app_id"])
    for field in ("platform", "bundle_id", "apple_adam_id", "connection_id"):
        assert panel_app[field] == mcp_app[field], field

    # a link for the other platform than the one given, or not a store link, is refused
    text = await _refused(
        site,
        CONFIGURE_ALL,
        "app_add",
        {
            "project": PROJECT_A,
            "name": "X",
            "platform": "ios",
            "store_link": PLAY_LINK,
            "bundle_id": "com.x.y",
        },
    )
    assert "Android" in text
    text = await _refused(
        site,
        CONFIGURE_ALL,
        "app_add",
        {"project": PROJECT_A, "name": "X", "store_link": "https://example.com/x"},
    )
    assert "not an App Store or Google Play app link" in text

    # U-09: a store key of another project's app is refused, through MCP as through the panel
    text = await _refused(
        site, CONFIGURE_ALL, "app_add", {"project": PROJECT_B, "name": "Copy", "store_link": PLAY_LINK}
    )
    assert "already registered for another project" in text
    panel = site.post(
        f"/api/projects/{PROJECT_B}/apps",
        json={"platform": "android", "name": "Copy", "package_name": "com.acme.snap"},
        headers=_headers(site),
    )
    assert panel.status_code == 409
    assert not [a for a in ProjectStore(engine).snapshot().apps if a.project_id == PROJECT_B]
    # U-09: another project's own connection, another project, a read-only token
    text = await _refused(
        site,
        CONFIGURE_A,
        "app_add",
        {
            "project": PROJECT_A,
            "name": "X",
            "platform": "android",
            "package_name": "com.x.y",
            "connection": OWN_B,
        },
    )
    assert "not found" in text
    assert PROJECT_B not in text
    text = await _refused(
        site,
        CONFIGURE_A,
        "app_add",
        {"project": PROJECT_B, "name": "X", "store_link": "play.google.com/store/apps/details?id=com.x.z"},
    )
    assert "unknown project" in text
    text = await _refused(
        site, READ_ALL, "app_add", {"project": PROJECT_A, "name": "X", "store_link": PLAY_LINK}
    )
    assert "configure" in text

    # app_update: a new App Store link moves the store_app binding; a repeat changes nothing
    moved = await _data(
        site,
        CONFIGURE_A,
        "app_update",
        {"project": PROJECT_A, "app": ios["app_id"], "store_link": "https://apps.apple.com/app/id6450000002"},
    )
    assert moved["changed"] is True
    bound = _bindings(engine, PROJECT_A)
    assert (ASC, "store_app", "6450000002") in bound
    assert (ASC, "store_app", "6450000001") not in bound
    again = await _data(
        site,
        CONFIGURE_A,
        "app_update",
        {"project": PROJECT_A, "app": ios["app_id"], "store_link": "https://apps.apple.com/app/id6450000002"},
    )
    assert again["changed"] is False
    renamed = await _data(
        site,
        CONFIGURE_A,
        "app_update",
        {"project": PROJECT_A, "app": android["app_id"], "name": "Snap\nDroid"},
    )
    assert (
        next(a for a in renamed["apps"] if a["app_id"] == android["app_id"])["name"] != "Snap\nDroid"
    )  # S-08
    assert "apps[].name" in renamed["untrusted"]["fields"]
    text = await _refused(
        site,
        CONFIGURE_A,
        "app_update",
        {"project": PROJECT_A, "app": android["app_id"], "store_link": APP_STORE},
    )
    assert "iOS" in text
    text = await _refused(
        site, CONFIGURE_A, "app_update", {"project": PROJECT_A, "app": "a-nope", "name": "X"}
    )
    assert "unknown app" in text

    # app_remove deletes the app and the store_app binding it created through the connection
    removed = await _data(site, CONFIGURE_A, "app_remove", {"project": PROJECT_A, "app": ios["app_id"]})
    assert all(a["app_id"] != ios["app_id"] for a in removed["apps"])
    assert not any(t == "store_app" for _, t, _ in _bindings(engine, PROJECT_A))
    assert all(b["selector_type"] != "store_app" for b in removed["bindings"])
    text = await _refused(site, CONFIGURE_A, "app_remove", {"project": PROJECT_A, "app": ios["app_id"]})
    assert "unknown app" in text

    # U-05: no call left the process
    assert egress == []
