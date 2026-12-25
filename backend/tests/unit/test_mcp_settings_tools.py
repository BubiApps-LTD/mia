# SPDX-License-Identifier: AGPL-3.0-only

"""P17.18: ``settings_get`` and ``settings_set`` run the panel's Settings page code, safe changes only.

``settings_get`` is the body of ``GET /api/settings`` (``mia.manage.settings.settings_state``) without key
material. ``settings_set`` applies at once only what deletes nothing and widens no access (more backups kept,
a longer retention, the update check off); a public URL change, the update check on, fewer backups, a shorter
retention or a compaction change leaves the setting as it is and returns the panel page for the human. Both
need the admin scope and an all-projects token (U-09).
"""

import base64
import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args

import anyio
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError

from mia.app import create_app
from mia.backup import local_backups
from mia.manage.settings import OffReason
from mia.mcp.reader import Caller
from mia.mcp.tools import TOOL_SCOPES
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.demo import mark_demo_connections
from mia.state.projects import ProjectStore
from mia.state.settings import (
    backup_keep,
    compaction_enabled,
    deep_mode_retention_months,
    public_url,
    set_setting,
    set_update_check_enabled,
    update_check_enabled,
)
from mia.state.setup import MODE_KEY
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
ADMIN_ALL = Caller("tok-admin", ("read", "admin"), None)
ADMIN_ONE = Caller("tok-admin-one", ("read", "admin"), ("prj-one",))
READ_ALL = Caller("tok-read", ("read", "configure"), None)
SETTINGS_PAGE = "http://127.0.0.1:8790/settings/general"
BACKUPS_PAGE = "http://127.0.0.1:8790/settings/backups"


@pytest.fixture
def site(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        yield client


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


def _engine(client: TestClient) -> Any:
    return client.app.state.state_engine  # type: ignore[attr-defined]


async def test_the_output_schema_names_every_off_reason(site: TestClient) -> None:
    """P24.85 pre-merge review: an agent never receives a reason the ``outbound`` text does not name."""
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    (tool,) = [t for t in await server.list_tools() if t.name == "settings_get"]
    text = tool.model_dump(mode="json", by_alias=True)["outputSchema"]["properties"]["outbound"][
        "description"
    ]
    missing = [reason for reason in get_args(OffReason) if reason not in text]
    assert not missing


async def test_settings_over_mcp_apply_only_safe_changes(site: TestClient) -> None:
    assert (TOOL_SCOPES["settings_get"], TOOL_SCOPES["settings_set"]) == ("admin", "admin")
    engine = _engine(site)

    # settings_get is the panel's page, without key bytes; it names the rotate command
    got = await _data(site, ADMIN_ALL, "settings_get", {})
    panel = site.get("/api/settings").json()
    for part in ("public_url", "backups", "retention", "security", "update_check", "about", "outbound"):
        assert got[part] == panel[part], part
    # P24.41: the same outbound list as the panel's System & security card
    assert [row["source"] for row in got["outbound"]] == ["ecb_fx", "update_check"]
    assert got["outbound"][1]["hosts"] == ["api.github.com"]
    # P24.55: every Off row says why, the same reason as the panel. P24.85: with no real source the built-in
    # ECB pull waits for the first one, whether or not its connection exists (this app adds none)
    assert [(r["on"], r["off_reason"]) for r in got["outbound"]] == [
        (False, "no_source_yet"),
        (False, "switched_off"),
    ]
    assert got["security"]["master_key"]["rotate_command"].startswith("docker exec mia mia rotate-key")
    material = site.app.state.master_key.key.material()  # type: ignore[attr-defined]
    text = json.dumps(got)
    for form in (
        material.hex(),
        base64.b64encode(material).decode(),
        base64.urlsafe_b64encode(material).decode(),
    ):
        assert form not in text
    assert "backups.files[].name" in got["untrusted"]["fields"]
    # P24.39: the schedule and the next backup time are the panel's (no scheduler in this app: off)
    assert (got["backups"]["schedule"], got["backups"]["next_after"]) == ("off", None)

    # a longer retention and more backups apply at once, like the panel's routes
    months, keep = deep_mode_retention_months(engine), backup_keep(engine)
    longer = await _data(
        site,
        ADMIN_ALL,
        "settings_set",
        {"retention": {"deep_mode_months": months + 6}, "backups_keep": keep + 3},
    )
    assert (longer["changed"], sorted(longer["applied"]), longer["human_steps"]) == (
        True,
        ["backups_keep", "deep_mode_months"],
        [],
    )
    assert (deep_mode_retention_months(engine), backup_keep(engine)) == (months + 6, keep + 3)
    assert longer["retention"]["deep_mode_months"] == months + 6
    assert site.get("/api/settings").json()["backups"]["keep"] == keep + 3
    again = await _data(site, ADMIN_ALL, "settings_set", {"retention": {"deep_mode_months": months + 6}})
    assert (again["changed"], again["unchanged"]) == (False, ["deep_mode_months"])

    # a shorter retention, update_check on, a new public URL, fewer backups and a compaction change: nothing
    # changes and each returns the human's page
    compaction = compaction_enabled(engine)
    asked = await _data(
        site,
        ADMIN_ALL,
        "settings_set",
        {
            "retention": {"deep_mode_months": 1, "compaction": not compaction},
            "update_check": True,
            "public_url": "https://mia.example.com",
            "backups_keep": 1,
        },
    )
    assert (asked["changed"], asked["applied"]) == (False, [])
    steps = {s["setting"]: s for s in asked["human_steps"]}
    assert set(steps) == {"public_url", "update_check", "deep_mode_months", "backups_keep", "compaction"}
    assert (steps["public_url"]["step"], steps["public_url"]["url"]) == ("settings", SETTINGS_PAGE)
    assert steps["update_check"]["url"] == SETTINGS_PAGE
    assert steps["deep_mode_months"]["url"] == steps["backups_keep"]["url"] == BACKUPS_PAGE
    assert (deep_mode_retention_months(engine), backup_keep(engine)) == (months + 6, keep + 3)
    assert (update_check_enabled(engine), public_url(engine), compaction_enabled(engine)) == (
        False,
        None,
        compaction,
    )
    # clearing an unset public URL is no change; an http URL is refused with the panel's text (S-09)
    same = await _data(site, ADMIN_ALL, "settings_set", {"public_url": ""})
    assert (same["unchanged"], same["human_steps"]) == (["public_url"], [])
    assert "https" in await _refused(
        site, ADMIN_ALL, "settings_set", {"public_url": "http://mia.example.com"}
    )
    assert public_url(engine) is None

    # turning the update check off applies
    set_update_check_enabled(engine, True)
    off = await _data(site, ADMIN_ALL, "settings_set", {"update_check": False})
    assert (off["applied"], off["update_check"], update_check_enabled(engine)) == (
        ["update_check"],
        False,
        False,
    )

    # a restricted token and a token without admin are refused for both tools
    assert "all-projects token" in await _refused(site, ADMIN_ONE, "settings_get", {})
    assert "all-projects token" in await _refused(site, ADMIN_ONE, "settings_set", {"backups_keep": 90})
    assert "no admin scope" in await _refused(site, READ_ALL, "settings_get", {})
    assert "no admin scope" in await _refused(site, READ_ALL, "settings_set", {"backups_keep": 90})
    assert backup_keep(engine) == keep + 3


def test_a_safe_raise_is_checked_again_when_it_is_written(tmp_path: Path) -> None:
    """P17 review r1: ``settings_set`` sorted 7 -> 10 backups as safe, then the panel saved 20 before the
    write. Writing 10 then would be a reduction the human never approved, so it is not written."""
    from mia.manage.settings import apply_safe, classify_change
    from mia.state import open_state, state_path
    from mia.state.settings import (
        backup_keep,
        deep_mode_retention_months,
        set_backup_keep,
        set_deep_mode_retention_months,
    )

    engine = open_state(state_path(tmp_path))
    try:
        set_backup_keep(engine, 7)
        set_deep_mode_retention_months(engine, 25)
        changes = classify_change(engine, backups_keep=10, deep_mode_months=30)
        assert [c.outcome for c in changes] == ["apply", "apply"]
        set_backup_keep(engine, 20)  # the panel, meanwhile
        set_deep_mode_retention_months(engine, 30)
        done = apply_safe(engine, changes, backups_keep=10, deep_mode_months=30)
        assert backup_keep(engine) == 20
        assert deep_mode_retention_months(engine) == 30
        assert [(c.setting, c.outcome) for c in done] == [
            ("backups_keep", "human"),
            ("deep_mode_months", "same"),
        ]
    finally:
        engine.dispose()


def _first_backup(data_dir: Path) -> Path:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not local_backups(data_dir):
        time.sleep(0.05)
    return local_backups(data_dir)[0]


async def test_the_backup_schedule_and_back_up_now_match_the_panel(data_dir: Path) -> None:
    """P24.39: with the scheduler the service backs up at start; settings_get gives the panel's schedule and
    next backup time, and the panel's Back up now and backup_create share one job per generation."""
    with TestClient(create_app(scheduler=True)) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        folder = data_dir / "backups"
        newest = await anyio.to_thread.run_sync(_first_backup, data_dir)
        expected = (datetime.fromtimestamp(newest.stat().st_mtime, UTC) + timedelta(hours=24)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        panel = client.get("/api/settings").json()["backups"]
        assert (panel["schedule"], panel["next_after"]) == ("daily", expected)
        got = await _data(client, ADMIN_ALL, "settings_get", {})
        assert (got["backups"]["schedule"], got["backups"]["next_after"]) == ("daily", expected)
        assert got["backups"] == panel

        # the startup backup holds this generation: neither the panel nor MCP queues another
        token = client.cookies.get(SESSION_COOKIE)
        assert token is not None
        asked = client.post("/api/settings/backups/run", headers={CSRF_HEADER: csrf_token(token)}).json()
        assert asked["queued"] is False
        created = await _data(client, ADMIN_ALL, "backup_create", {})
        assert created["queued"] is False
        assert [p.name for p in local_backups(data_dir)] == [newest.name]
        assert folder.is_dir()


async def test_settings_get_outbound_says_why_a_demo_row_is_off(site: TestClient) -> None:
    """P24.55: on a demo install the ECB row and a demo Meta Ads row are Off with the reason ``demo``."""
    engine = _engine(site)
    set_setting(engine, MODE_KEY, "demo")
    ProjectStore(engine).add_connection(
        "conn-meta_ads", source="meta_ads", level="account", display_name="Meta Ads", status="active"
    )
    mark_demo_connections(engine, ["conn-meta_ads"])
    got = await _data(site, ADMIN_ALL, "settings_get", {})
    assert got["outbound"] == site.get("/api/settings").json()["outbound"]
    assert {r["source"]: (r["on"], r["off_reason"]) for r in got["outbound"]} == {
        "ecb_fx": (False, "demo"),
        "meta_ads": (False, "demo"),
        "update_check": (False, "switched_off"),
    }


async def test_settings_get_outbound_gives_the_same_host_reasons(site: TestClient) -> None:
    """P24.62 (U-05): settings_get serves each wildcard host's reason unchanged from GET /api/settings."""
    engine = _engine(site)
    projects = ProjectStore(engine)
    projects.create_project("Kashbok", project_id="prj-k")
    projects.add_connection(
        "rc-1",
        source="revenuecat",
        level="project",
        display_name="RC",
        owner_project_id="prj-k",
        status="active",
    )
    got = await _data(site, ADMIN_ALL, "settings_get", {})
    assert got["outbound"] == site.get("/api/settings").json()["outbound"]
    rows = {r["source"]: r for r in got["outbound"]}
    assert set(rows["revenuecat"]["host_reasons"]) == {"*.amazonaws.com", "*.blob.core.windows.net"}
    assert "api.revenuecat.com" not in rows["revenuecat"]["host_reasons"]
    assert rows["update_check"]["host_reasons"] == {}
