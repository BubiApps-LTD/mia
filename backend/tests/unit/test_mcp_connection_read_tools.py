# SPDX-License-Identifier: AGPL-3.0-only

"""P17.03: ``connections_list`` and ``connection_get`` serve the panel's Connections page over MCP.

Both run ``mia.manage.connection_view``, the code of ``GET /api/connections`` and
``GET /api/connections/{id}``, so the IDs, statuses and stream counts match the panel. A GitHub connection
appears with its expiry. No credential value appears anywhere in a result (U-08), a project-A token never
sees a project-B connection (U-09), and ``portfolio`` needs an all-projects token.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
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
from mia.vault.redact import REDACTED
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
FAKE_KEY = "sk_fake_connection_key_41d07a"  # a fake credential value that must never be served
FAKE_PAT = "github_pat_fake_9f2c41e0"  # a fake token that must never be served
PROJECT_A = "prj-a"
PROJECT_B = "prj-b"
RC_A = "rc-a"  # project-level, owned by A
RC_B = "rc-b"  # project-level, owned by B
ADS_SHARED = "ads-shared"  # account-level, bound to A and to B
ADS_FREE = "ads-free"  # account-level, bound to no project
GH = "github-a"  # account-level GitHub connection with a repo of A
GH_EXPIRES = datetime(2027, 3, 1, tzinfo=UTC)
ALL = Caller("tok-all", ("read",), None)
ONLY_A = Caller("tok-a", ("read",), (PROJECT_A,))
NO_SCOPE = Caller("tok-none", (), None)
TOOLS = ("connections_list", "connection_get")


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
    served = json.dumps(result.model_dump(mode="json"))  # the text form too
    assert FAKE_KEY not in served  # U-08
    assert FAKE_PAT not in served
    text = "".join(c.text for c in result.content).encode()
    structured = json.dumps(result.structured_content, separators=(",", ":")).encode()
    assert max(len(text), len(structured)) <= DEFAULT_BUDGET * 3  # ~8k tokens, one per three bytes
    return data


def _ids(data: dict[str, Any]) -> list[str]:
    return [c["connection_id"] for c in data["connections"]]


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
        for cid in (ADS_SHARED, ADS_FREE):
            store.add_connection(cid, source="apple_ads", level="account", display_name=f"Apple Ads {cid}")
        store.bind(PROJECT_A, ADS_SHARED, "campaign", "c-alpha")
        store.bind(PROJECT_B, ADS_SHARED, "campaign", "c-bravo-secret")
        store.add_connection(
            GH,
            source="github",
            level="account",
            display_name="GitHub (alpha)",
            status="active",
            expires_at=GH_EXPIRES,
            credential=vault.sealed(credential_record_id(GH), Secret(json.dumps({"token": FAKE_PAT}))),
        )
        store.bind_repo(PROJECT_A, GH, "alpha/app", default_branch="main", role="app")
        yield client


async def test_connections_over_mcp_match_the_panel_without_secrets(site: TestClient) -> None:
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    listed = {t.name: t for t in await server.list_tools()}
    assert forbidden_tool_names(list(TOOLS)) == []
    for name in TOOLS:
        tool = listed[name]
        assert not {w.strip(".,:;()").lower() for w in (tool.description or "").split()} & FORBIDDEN_WORDS
        assert TOOL_SCOPES[name] == "read"
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert "project" in tool.input_schema["required"]  # U-09

    # portfolio with an all-projects token: the panel's list, same IDs, order, statuses and stream counts
    panel = site.get("/api/connections").json()
    assert FAKE_KEY not in json.dumps(panel)
    data = await _data(site, ALL, "connections_list", {"project": "portfolio"})
    assert _ids(data) == [c["connection_id"] for c in panel]
    assert set(_ids(data)) == {RC_A, RC_B, ADS_SHARED, ADS_FREE, GH}
    keys = ("source", "status", "level", "credential_set", "streams_on", "streams_total", "writes_enabled")
    for ours, theirs in zip(data["connections"], panel, strict=True):
        for key in keys:
            assert ours[key] == theirs[key], (ours["connection_id"], key)
        assert ours["sync"]["feeds_total"] == theirs["sync"]["feeds_total"]
        assert ours["warehouse"]["error"] is None  # the publish error text stays in the panel (U-09)
    by_id = {c["connection_id"]: c for c in data["connections"]}
    assert by_id[GH]["expires_at"] == "2027-03-01T00:00:00Z"  # the GitHub list's expiry
    assert by_id[GH]["credential_set"] is True
    assert by_id[RC_A]["credential_set"] is True
    assert "connections[].display_name" in data["untrusted"]["fields"]

    # source narrows the list: GitHub connections, as GET /api/github/connections
    github = site.get("/api/github/connections").json()
    gh = await _data(site, ALL, "connections_list", {"project": "portfolio", "source": "github"})
    assert _ids(gh) == [c["connection_id"] for c in github] == [GH]
    assert gh["connections"][0]["expires_at"] == github[0]["expires_at"]

    # one project: only its connections (owned, bound or with its repo), never another project's
    a = await _data(site, ALL, "connections_list", {"project": PROJECT_A})
    assert set(_ids(a)) == {RC_A, ADS_SHARED, GH}
    only_a = await _data(site, ONLY_A, "connections_list", {"project": PROJECT_A})
    assert set(_ids(only_a)) == {RC_A, ADS_SHARED, GH}
    shared = next(c for c in only_a["connections"] if c["connection_id"] == ADS_SHARED)
    assert [p["project_id"] for p in shared["projects"]] == [PROJECT_A]  # B's assignment stays hidden
    assert "Bravo" not in json.dumps(only_a)

    # connection_get: the panel's detail; credential field names, never values
    detail = site.get(f"/api/connections/{RC_A}").json()
    got = await _data(site, ONLY_A, "connection_get", {"project": PROJECT_A, "connection": RC_A})
    assert got["connection"]["connection_id"] == RC_A
    assert got["connection"]["status"] == detail["connection"]["status"]
    assert [s["name"] for s in got["streams"]] == [s["name"] for s in detail["streams"]]
    assert got["connection"]["streams_on"] == detail["connection"]["streams_on"]
    assert [f["name"] for f in got["credential_fields"]] == [f["name"] for f in detail["credential_fields"]]
    assert got["credential_fields"]  # the form's field names are served
    assert got["auth"]["auth_error_cause"] is None  # P16.05 recovery fields
    assert got["auth"]["next_test_at"] is None
    shared_get = await _data(site, ONLY_A, "connection_get", {"project": PROJECT_A, "connection": ADS_SHARED})
    assert [b["selector_value"] for b in shared_get["bindings"]] == ["c-alpha"]
    assert "c-bravo-secret" not in json.dumps(shared_get)
    portfolio = {"project": "portfolio", "connection": ADS_SHARED}
    portfolio_get = await _data(site, ALL, "connection_get", portfolio)
    assert {b["selector_value"] for b in portfolio_get["bindings"]} == {"c-alpha", "c-bravo-secret"}

    refused: list[tuple[Caller, str, dict[str, Any], str]] = [
        (ONLY_A, "connections_list", {"project": PROJECT_B}, "unknown project"),
        (ONLY_A, "connections_list", {"project": "portfolio"}, "all-projects token"),
        (ALL, "connections_list", {"project": "prj-missing"}, "unknown project"),
        (ONLY_A, "connection_get", {"project": PROJECT_A, "connection": RC_B}, "not found"),
        (ONLY_A, "connection_get", {"project": PROJECT_A, "connection": ADS_FREE}, "not found"),
        (ALL, "connection_get", {"project": PROJECT_A, "connection": RC_B}, "not found"),
        (ONLY_A, "connection_get", {"project": PROJECT_B, "connection": RC_B}, "unknown project"),
        (NO_SCOPE, "connections_list", {"project": "portfolio"}, "no read scope"),
    ]
    for caller, tool, args, reason in refused:
        with pytest.raises(ToolError, match=reason):
            await _call(site, caller, tool, args)


# --- P24.05: recent_runs, the panel's run history over MCP -------------------------------------------------

LEAKED = "mia_at_" + "Q" * 20 + "7" * 23  # a token-shaped string inside a stored error (never served)


def _runs(engine: Engine, connection: str, count: int, *, error: str | None = None) -> None:
    from sqlalchemy import insert

    from mia.scheduler.model import to_text
    from mia.state.schema import jobs

    base = datetime(2026, 12, 1, tzinfo=UTC)
    rows = []
    for n in range(count):
        at = to_text(base.replace(hour=n % 24, day=1 + n // 24))
        failed = error is not None and n == count - 1
        rows.append(
            {
                "kind": "pull",
                "source_id": connection,
                "stream": f"s{n:02d}",
                "priority": 10,
                "status": "failed" if failed else "done",
                "attempts": 1,
                "not_before": at,
                "dedupe_key": f"{connection}:{n}",
                "created_at": at,
                "started_at": at,
                "finished_at": at,
                "error": error if failed else None,
                "error_kind": "auth" if failed else None,
            }
        )
    with engine.begin() as conn:
        conn.execute(insert(jobs), rows)


async def test_connection_get_returns_recent_runs(site: TestClient) -> None:
    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]
    args = {"project": PROJECT_A, "connection": RC_A}
    # zero runs: an empty list, in the panel and over MCP
    assert (await _data(site, ONLY_A, "connection_get", args))["recent_runs"] == []
    assert site.get(f"/api/connections/{RC_A}").json()["recent_runs"] == []

    # 25 runs: the newest 10, newest first; the last one failed with a token-shaped string in its text
    _runs(engine, RC_A, 25, error=f"401 from the API: bad key {LEAKED} rejected")
    _runs(engine, RC_B, 3)
    got = await _data(site, ONLY_A, "connection_get", args)
    runs = got["recent_runs"]
    assert [r["stream"] for r in runs] == [f"s{n:02d}" for n in range(24, 14, -1)]
    newest = runs[0]
    assert newest["status"] == "failed"
    assert newest["error_kind"] == "auth"
    assert newest["kind"] == "pull"
    assert newest["finished_at"] == "2026-12-02T00:00:00Z"
    assert LEAKED not in json.dumps(got)  # redacted (S-01), in errors too
    assert newest["error"] == f"401 from the API: bad key {REDACTED} rejected"
    assert all(r["status"] == "done" and r["error"] is None for r in runs[1:])
    assert all(r["rows"] is None for r in runs)  # P24.18: no recorded pull, no count
    assert "recent_runs[].error" in got["untrusted"]["fields"]
    panel = site.get(f"/api/connections/{RC_A}").json()
    assert LEAKED not in json.dumps(panel)
    assert [r["stream"] for r in panel["recent_runs"]] == [r["stream"] for r in runs]

    # P24.18: a pull job that recorded a pull of 3 rows serves rows 3, in the panel and over MCP
    from sqlalchemy import update

    from mia.state.schema import jobs

    with engine.begin() as conn:
        conn.execute(update(jobs).where(jobs.c.dedupe_key == f"{RC_A}:23").values(row_count=3))
    counted = (await _data(site, ONLY_A, "connection_get", args))["recent_runs"]
    assert [(r["stream"], r["rows"]) for r in counted[:3]] == [("s24", None), ("s23", 3), ("s22", None)]
    assert [r["rows"] for r in site.get(f"/api/connections/{RC_A}").json()["recent_runs"][:3]] == [
        None,
        3,
        None,
    ]

    # another project's connection: its runs are never served (U-09)
    with pytest.raises(ToolError, match="not found"):
        await _call(site, ONLY_A, "connection_get", {"project": PROJECT_A, "connection": RC_B})
    other = await _data(site, ALL, "connection_get", {"project": PROJECT_B, "connection": RC_B})
    assert len(other["recent_runs"]) == 3
    assert [r["stream"] for r in other["recent_runs"]] == ["s02", "s01", "s00"]  # B's own runs only


# --- P24.56: an open sync error keeps its failed run in recent_runs ----------------------------------------


def _job(engine: Engine, connection: str, key: str, **values: Any) -> None:
    from sqlalchemy import insert

    from mia.state.schema import jobs

    row = {"source_id": connection, "priority": 10, "attempts": 1, "dedupe_key": f"{connection}:{key}"}
    row.update(values)
    row.setdefault("not_before", row["started_at"])
    row.setdefault("created_at", row["started_at"])
    with engine.begin() as conn:
        conn.execute(insert(jobs), [row])


async def test_an_open_sync_error_keeps_its_failed_run_in_recent_runs(site: TestClient) -> None:
    from datetime import timedelta

    from mia.scheduler.model import to_text

    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]
    args = {"project": PROJECT_A, "connection": RC_A}
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    failed_at = to_text(today.replace(hour=13, minute=30))
    cycle_at = to_text(today.replace(hour=13, minute=48))
    window = {"window_start": "2026-11-01", "window_end": "2026-11-07"}
    gap_fill = {"kind": "gap_fill", "stream": "transactions", **window}
    _job(
        engine,
        RC_A,
        "gap",
        **gap_fill,
        status="failed",
        started_at=failed_at,
        finished_at=failed_at,
        error="503 from the API",
        error_kind="transient",
    )
    # a later scheduled cycle: 11 good pulls of other feeds, all newer than the failure
    for n in range(11):
        _job(
            engine,
            RC_A,
            f"cycle{n}",
            kind="pull",
            stream=f"feed{n:02d}",
            status="done",
            started_at=cycle_at,
            finished_at=cycle_at,
        )
    # another connection's open failure, never served for RC_A (U-09)
    _job(
        engine,
        RC_B,
        "gap",
        **gap_fill,
        status="failed",
        started_at=failed_at,
        finished_at=failed_at,
        error="503 from the API",
        error_kind="transient",
    )

    got = await _data(site, ONLY_A, "connection_get", args)
    assert [e["resolved_at"] for e in got["errors"]] == [None]  # the error is open
    runs = got["recent_runs"]
    # the newest 10 started jobs (RECENT_RUNS) plus the open error's failed run, oldest, last
    assert len(runs) == 11
    assert [r["status"] for r in runs] == ["done"] * 10 + ["failed"]
    assert (runs[-1]["kind"], runs[-1]["stream"]) == ("gap_fill", "transactions")
    assert runs[-1]["finished_at"].endswith("T13:30:00Z")
    panel = site.get(f"/api/connections/{RC_A}").json()["recent_runs"]
    assert [(r["kind"], r["status"]) for r in panel] == [(r["kind"], r["status"]) for r in runs]

    # a covering good gap fill resolves it: the newest 10 runs only, the failure gone from the history
    fixed_at = to_text(today.replace(hour=14))
    _job(engine, RC_A, "gap-ok", **gap_fill, status="done", started_at=fixed_at, finished_at=fixed_at)
    got = await _data(site, ONLY_A, "connection_get", args)
    assert [e["resolved_at"] is not None for e in got["errors"]] == [True]
    runs = got["recent_runs"]
    assert len(runs) == 10
    assert all(r["status"] == "done" for r in runs)
    assert runs[0]["kind"] == "gap_fill"

    # B's own failure is B's: listed only on B
    other = await _data(site, ALL, "connection_get", {"project": PROJECT_B, "connection": RC_B})
    assert [(r["kind"], r["status"]) for r in other["recent_runs"]] == [("gap_fill", "failed")]


# --- P24.55: available_in_this_version, the same over MCP as in the panel --------------------------------


async def test_connections_list_says_whether_a_source_is_available_in_this_version(site: TestClient) -> None:
    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]
    store = ProjectStore(engine)
    for cid, source in (
        ("meta-a", "meta_ads"),
        ("tiktok-a", "tiktok_ads"),
        ("gads-a", "google_ads"),
        ("builtin-ecb-fx", "ecb_fx"),
    ):
        store.add_connection(cid, source=source, level="account", display_name=cid, status="active")
    data = await _data(site, ALL, "connections_list", {"project": "portfolio"})
    got = {c["connection_id"]: c["available_in_this_version"] for c in data["connections"]}
    panel = {c["connection_id"]: c["available_in_this_version"] for c in site.get("/api/connections").json()}
    assert got == panel
    assert got == {
        "meta-a": False,
        "tiktok-a": False,
        "gads-a": True,
        "builtin-ecb-fx": True,
        RC_A: True,
        RC_B: True,
        ADS_SHARED: True,
        ADS_FREE: True,
        GH: True,
    }
    detail = await _data(site, ALL, "connection_get", {"project": "portfolio", "connection": "meta-a"})
    assert detail["connection"]["available_in_this_version"] is False
