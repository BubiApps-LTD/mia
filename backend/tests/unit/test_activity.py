# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P24.03: the Activity stream, ``GET /api/activity``, its export and ``activity_list``.

- Events of the nine kinds merge newest first; calls of one token form one session while the gap is under
  15 minutes (14 min 59 s: one session; 15 min 0 s: two).
- A summary is the tool name and validated identifiers only: SQL text and hostile values never reach it.
- Typed names and agent text come back intact (a non-Latin project name, ``<script>``), as data.
- A CSV export prefixes formula cells with ``'``; JSON lines hold one event per line.
- An empty install gives an empty page; a cursor from a deleted row continues from the next row.
- The audit keeps a call's project only when it names an existing project (X-23).
"""

import csv
import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, insert, select

from mia.manage.activity import (
    ACTIVITY_KINDS,
    ActivityCursorError,
    ActivityFilters,
    Viewer,
    activity_events,
    activity_page,
    call_summary,
    csv_cell,
    render_export,
)
from mia.mcp.admin_tools import ActivityToolService
from mia.mcp.audit import AuditLog
from mia.mcp.reader import Caller, ReadError
from mia.state.migrations import open_state
from mia.state.projects import ProjectStore
from mia.state.schema import (
    action_events,
    action_proposals,
    generations,
    human_links,
    jobs,
    mcp_calls,
    memory_notes,
    memory_proposals,
    memory_revisions,
    panel_sessions,
    proposal_actions,
    write_setting_events,
)

T0 = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
CAFE = "Café 東京"


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(table: Any, values: dict[str, Any]) -> dict[str, Any]:
    """``values`` plus a placeholder in every other NOT NULL column without a default."""
    row = dict(values)
    for column in table.columns:
        if column.name in row or column.nullable or (column.primary_key and column.autoincrement is True):
            continue
        if column.server_default is not None or column.default is not None:
            continue
        row[column.name] = 0 if column.type.python_type is int else "x"
    return row


def _put(engine: Engine, table: Any, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(insert(table).values(**_row(table, values)))


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = open_state(tmp_path / "state.sqlite")
    store = ProjectStore(engine)
    store.create_project("Project One", project_id="p1")
    store.create_project(CAFE, project_id="p2")
    yield engine
    engine.dispose()


def _call(engine: Engine, token: str | None, at: datetime, tool: str = "sql_query", **arguments: Any) -> int:
    return AuditLog(engine).record(
        tool=tool,
        arguments=arguments,
        token_id=token,
        duration_ms=3,
        called_at=at,
        project=arguments.get("project"),
    )


def _nine_kinds(engine: Engine) -> None:
    """One event of every kind, one minute apart, oldest first."""
    store = ProjectStore(engine)
    store.add_connection("conn-g", source="google_ads", level="account", display_name="G")
    _call(engine, "tok-1", T0, project="p1", sql="SELECT 1")
    _put(engine, action_proposals, proposal_id="prop_1", project_id="p1", token_id="tok-1",  # noqa: S106
         created_at=_iso(T0), expires_at=_iso(T0))  # fmt: skip
    _put(engine, proposal_actions, action_id="act_1", proposal_id="prop_1", project_id="p1",
         connection_id="conn-g", status="rejected", updated_at=_iso(T0))  # fmt: skip
    _put(engine, action_events, action_id="act_1", at=_iso(T0 + timedelta(minutes=1)),
         from_status="pending_approval", to_status="rejected", actor="panel:sess-secret-id",
         detail="Not now", reason_code="not_now")  # fmt: skip
    _put(engine, memory_notes, note_id=1, project_id="p1", slug="overview", status="active", links="[]",
         current_revision=2, created_at=_iso(T0), updated_at=_iso(T0))  # fmt: skip
    _put(engine, memory_revisions, note_id=1, project_id="p1", slug="overview", revision=2,
         action="update", author_kind="agent", actor="tok-1", reason="fresh numbers", status="active",
         links="[]", sources="[]", created_at=_iso(T0 + timedelta(minutes=2)))  # fmt: skip
    _put(engine, jobs, kind="pull", source_id="conn-g", stream="campaigns", priority=1, status="failed",
         attempts=1, not_before=_iso(T0), dedupe_key="d1", created_at=_iso(T0),
         finished_at=_iso(T0 + timedelta(minutes=3)), error="HTTP 401")  # fmt: skip
    _put(
        engine,
        generations,
        n=7,
        file="gen-7.duckdb",
        size_bytes=1,
        published_at=_iso(T0 + timedelta(minutes=4)),
    )
    _put(engine, write_setting_events, at=_iso(T0 + timedelta(minutes=5)), actor="panel:sess-secret-id",
         setting="writes.master_switch", value="true")  # fmt: skip
    _put(engine, panel_sessions, session_id="sess-secret-id", token_hash="h" * 64,
         created_at=_iso(T0 + timedelta(minutes=7)), last_seen_at=_iso(T0), expires_at=_iso(T0))  # fmt: skip
    _put(engine, human_links, link_hash="f" * 64, purpose="credential", subject="conn-g", principal="tok-1",
         project_id="p1", created_at=_iso(T0), expires_at=_iso(T0 + timedelta(minutes=15)),
         used_at=_iso(T0 + timedelta(minutes=8)), outcome="saved_and_tested")  # fmt: skip
    from mia.mcp.tokens import TokenStore

    TokenStore(engine, clock=lambda: T0 + timedelta(minutes=6)).create("laptop", scopes=["read"])


def test_events_of_the_nine_kinds_merge_newest_first(engine: Engine) -> None:
    _nine_kinds(engine)
    page = activity_page(engine)
    assert [e.kind for e in page.events] == [
        "human_link", "sign_in", "token", "write_setting", "publish", "pull", "memory", "action", "agent"
    ]  # fmt: skip
    assert sorted({e.kind for e in page.events}) == sorted(ACTIVITY_KINDS)
    assert [e.at for e in page.events] == sorted((e.at for e in page.events), reverse=True)
    by_kind = {e.kind: e for e in page.events}
    assert by_kind["action"].actor == "Admin"
    assert by_kind["action"].summary.endswith("rejected, reason not_now")
    assert by_kind["sign_in"].actor == "Admin"
    assert by_kind["pull"].error
    assert by_kind["pull"].detail == "HTTP 401"
    assert by_kind["pull"].projects == []  # an account connection bound to no project yet
    assert by_kind["publish"].summary == "New data published for agents at 2026-12-21 09:04 UTC"
    dumped = page.model_dump_json()
    assert "sess-secret-id" not in dumped  # a panel actor is "Admin", never its session (U-08)
    assert "f" * 64 not in dumped  # a link is its purpose, never its hash


def test_a_gap_under_fifteen_minutes_is_one_session(engine: Engine) -> None:
    _call(engine, "tok-1", T0, project="p1")
    _call(engine, "tok-1", T0 + timedelta(minutes=14, seconds=59), project="p1")
    _call(engine, "tok-1", T0 + timedelta(minutes=29, seconds=59), project="p1")  # exactly 15 min later
    events = activity_page(engine).events
    assert [(e.call_count, e.first_at, e.at) for e in events] == [
        (1, "2026-12-21T09:29:59Z", "2026-12-21T09:29:59Z"),
        (2, "2026-12-21T09:00:00Z", "2026-12-21T09:14:59Z"),
    ]
    assert events[1].summary == "2 calls: sql_query"


def test_two_tokens_and_two_projects_never_share_a_session(engine: Engine) -> None:
    _call(engine, "tok-1", T0, project="p1")
    _call(engine, "tok-2", T0 + timedelta(minutes=1), project="p1")
    _call(engine, "tok-1", T0 + timedelta(minutes=2), project="p2")
    assert len(activity_page(engine).events) == 3


@pytest.mark.parametrize(
    "arguments",
    [
        {"project": "p1", "sql": "SELECT 1; '; DROP TABLE campaigns; --"},
        {"project": "p1", "sql": "SELECT " + "x, " * 3_500 + "1"},
        {"project": "p1", "table": "'; DROP TABLE campaigns; --"},
    ],
)
def test_a_summary_is_the_tool_name_and_identifiers_only(engine: Engine, arguments: dict[str, Any]) -> None:
    _call(engine, "tok-1", T0, **arguments)
    [event] = activity_page(engine).events
    assert event.summary == "1 call: sql_query"
    assert event.calls[0].summary == "sql_query (project p1)"
    assert "DROP" not in event.summary + event.calls[0].summary
    assert "DROP" in (event.calls[0].arguments or "") or len(arguments["sql"]) > 10_000  # kept as data


def test_call_summary_names_validated_identifiers() -> None:
    args = json.dumps({"project": "p1", "table": "core.campaign_days", "slug": "overview", "sql": "SELECT 1"})
    assert call_summary("catalog_describe", args) == (
        "catalog_describe (project p1, table core.campaign_days, slug overview)"
    )
    assert call_summary("<script>", args).startswith("unknown tool")
    assert call_summary("sql_query", "not json") == "sql_query"


def test_typed_names_and_agent_text_stay_intact(engine: Engine) -> None:
    _call(engine, "tok-1", T0, project="p2", note="<script>alert(1)</script>")
    [event] = activity_page(engine).events
    assert event.projects[0].name == CAFE
    assert "<script>alert(1)</script>" in (event.calls[0].arguments or "")
    service = ActivityToolService(lambda: engine)
    result = service.list(Caller("tok-all", ("read", "admin"), None))
    assert result.events[0].projects[0].name == CAFE
    assert "<script>alert(1)</script>" in (result.events[0].calls[0].arguments or "")
    assert result.provenance.startswith("provenance: ")
    assert "events[].calls[].arguments" in result.untrusted.fields


def test_csv_cells_that_start_a_formula_are_prefixed(engine: Engine) -> None:
    assert csv_cell('=HYPERLINK("https://x.test","y")') == '\'=HYPERLINK("https://x.test","y")'
    assert [csv_cell(v) for v in ("+1", "-1", "@SUM(A1)", "plain", None)] == [
        "'+1",
        "'-1",
        "'@SUM(A1)",
        "plain",
        "",
    ]
    _put(engine, panel_sessions, session_id="s1", token_hash="a" * 64, created_at=_iso(T0),
         last_seen_at=_iso(T0), expires_at=_iso(T0))  # fmt: skip
    _put(engine, write_setting_events, at=_iso(T0 + timedelta(minutes=1)), actor="panel:s1",
         setting="writes.master_switch", value='=HYPERLINK("https://x.test","y")')  # fmt: skip
    text = "".join(render_export(activity_events(engine), "csv"))
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0][:3] == ["at", "kind", "actor_kind"]
    detail = rows[0].index("detail")
    assert rows[1][detail] == '\'=HYPERLINK("https://x.test","y")'
    lines = "".join(render_export(activity_events(engine), "jsonl")).splitlines()
    assert [json.loads(line)["kind"] for line in lines] == ["write_setting", "sign_in"]


def test_an_empty_install_returns_an_empty_page(engine: Engine) -> None:
    page = activity_page(engine)
    assert (page.events, page.next_cursor) == ([], None)
    assert "".join(render_export(activity_events(engine), "jsonl")) == ""
    assert ActivityToolService(lambda: engine).list(Caller("tok-all", ("read",), None)).events == []


def test_a_cursor_from_a_deleted_row_continues_from_the_next_row(engine: Engine) -> None:
    ids = [_call(engine, f"tok-{n}", T0 + timedelta(minutes=n), project="p1") for n in range(4)]
    first = activity_page(engine, limit=2)
    assert [e.actor for e in first.events] == ["Agent", "Agent"]
    assert first.next_cursor is not None
    with engine.begin() as conn:  # the page's last row goes away
        conn.execute(delete(mcp_calls).where(mcp_calls.c.call_id == ids[2]))
    rest = activity_page(engine, cursor=first.next_cursor, limit=2)
    assert [e.token_id for e in rest.events] == ["tok-1", "tok-0"]
    assert rest.next_cursor is None
    with pytest.raises(ActivityCursorError):
        activity_page(engine, cursor="not-a-cursor")


def test_walking_the_pages_returns_every_event_once(engine: Engine) -> None:
    # a cursor from a row that still exists: the next page starts after it, never repeats it
    for n in range(5):
        _call(engine, f"tok-{n}", T0 + timedelta(minutes=n), project="p1")
    seen: list[str | None] = []
    cursor = None
    for _ in range(5):
        page = activity_page(engine, cursor=cursor, limit=2)
        seen += [e.token_id for e in page.events]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert seen == ["tok-4", "tok-3", "tok-2", "tok-1", "tok-0"]


def test_filters_narrow_the_stream(engine: Engine) -> None:
    _nine_kinds(engine)
    _call(engine, "tok-2", T0 + timedelta(hours=2), project="p2")
    assert {e.kind for e in activity_page(engine, filters=ActivityFilters(actor="admin")).events} == {
        "action", "write_setting", "token", "sign_in", "human_link"
    }  # fmt: skip
    only_p2 = activity_page(engine, filters=ActivityFilters(project="p2")).events
    assert [(e.kind, e.token_id) for e in only_p2] == [("agent", "tok-2")]
    window = ActivityFilters(since=T0 + timedelta(minutes=3), until=T0 + timedelta(minutes=5))
    assert [e.kind for e in activity_page(engine, filters=window).events] == [
        "write_setting",
        "publish",
        "pull",
    ]
    assert [e.kind for e in activity_page(engine, filters=ActivityFilters(kind="memory")).events] == [
        "memory"
    ]


def test_memory_held_writes_and_decisions_are_events(engine: Engine) -> None:
    _put(engine, memory_proposals, proposal_id="mp_1", project_id="p1", slug="overview", action="update",
         author_kind="agent", actor="tok-1", reason="why", status="active", links="[]", sources="[]",
         created_at=_iso(T0), proposal_status="rejected", decided_at=_iso(T0 + timedelta(minutes=1)),
         decided_by="sess-secret-id", decision_note="no", decision_code="wrong_target")  # fmt: skip
    events = activity_page(engine).events
    assert [e.summary for e in events] == [
        "Held memory update of overview rejected, reason wrong_target",
        "Memory update of overview held for review",
    ]
    assert events[0].actor == "Admin"
    assert "sess-secret-id" not in activity_page(engine).model_dump_json()


def test_a_read_caller_sees_other_tokens_calls_as_tool_and_time_only(engine: Engine) -> None:
    _call(engine, "tok-mine", T0, project="p1", sql="SELECT mine")
    _call(engine, "tok-other", T0 + timedelta(minutes=1), project="p1", sql="SELECT theirs")
    viewer = Viewer(projects=None, admin=False, token_id="tok-mine")  # noqa: S106 - a token ID
    events = {e.calls[0].at: e for e in activity_page(engine, viewer).events}
    mine, theirs = events["2026-12-21T09:00:00Z"], events["2026-12-21T09:01:00Z"]
    assert mine.token_id == "tok-mine"  # noqa: S105 - a token ID
    assert "SELECT mine" in (mine.calls[0].arguments or "")
    assert (theirs.token_id, theirs.actor, theirs.calls[0].arguments) == (None, "Another agent", None)
    assert theirs.calls[0].summary == "sql_query"


def test_the_audit_keeps_only_an_existing_project(engine: Engine) -> None:
    audit = AuditLog(engine)
    for project in ("p1", "nope", None):
        audit.record(tool="project_overview", arguments={}, token_id=None, duration_ms=1, project=project)
    with engine.connect() as conn:
        stored = conn.execute(select(mcp_calls.c.project_id).order_by(mcp_calls.c.call_id)).scalars().all()
    assert stored == ["p1", None, None]


def test_the_server_audits_a_project_only_inside_the_tokens_projects() -> None:
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

    from mia.mcp.server import _audited_project
    from mia.mcp.tokens import MiaAccessToken

    def token(projects: list[str] | None) -> MiaAccessToken:
        return MiaAccessToken(token="t", client_id="c", scopes=["read"], token_id="tok", projects=projects)  # noqa: S106

    for allowed, project, expected in (
        (None, "p1", "p1"),
        (["p1"], "p1", "p1"),
        (["p1"], "p2", None),
        (None, "portfolio", None),
        (None, 7, None),
    ):
        marker = auth_context_var.set(AuthenticatedUser(token(allowed)))
        try:
            assert _audited_project({"project": project}) == expected
        finally:
            auth_context_var.reset(marker)


def test_the_tool_refuses_a_foreign_project_and_bad_input(engine: Engine) -> None:
    service = ActivityToolService(lambda: engine)
    restricted = Caller("tok-p1", ("read",), ("p1",))
    with pytest.raises(ReadError, match="project"):
        service.list(restricted, project="p2")
    with pytest.raises(ReadError, match="cursor"):
        service.list(restricted, cursor="garbage")
    with pytest.raises(ReadError, match="read"):
        service.list(Caller("tok-sync", ("sync",), None))
    exported = service.list(Caller("tok-all", ("read",), None), export_format="csv")
    assert exported.export is not None
    assert exported.export.startswith("at,kind,")
    assert exported.events == []


def test_the_panel_routes_list_and_export_with_the_filters(engine: Engine, tmp_path: Path) -> None:
    from fastapi import FastAPI

    from mia.panel_api import activity
    from mia.panel_api.auth import require_session

    _nine_kinds(engine)
    app = FastAPI()
    app.state.state_engine = engine
    app.include_router(activity.router, prefix="/api")
    app.dependency_overrides[require_session] = lambda: None
    client = TestClient(app)
    page = client.get("/api/activity", params={"kind": "pull"}).json()
    assert [e["kind"] for e in page["events"]] == ["pull"]
    assert client.get("/api/activity", params={"cursor": "garbage"}).status_code == 422
    export = client.get("/api/activity/export", params={"format": "csv", "actor": "admin"})
    assert export.status_code == 200
    assert export.headers["content-type"].startswith("text/csv")
    assert "attachment" in export.headers["content-disposition"]
    assert export.headers["cache-control"] == "no-store"
    kinds = [r["kind"] for r in csv.DictReader(io.StringIO(export.text))]
    assert kinds == ["human_link", "sign_in", "token", "write_setting", "action"]
    lines = client.get(
        "/api/activity/export", params={"format": "jsonl", "kind": "publish"}
    ).text.splitlines()
    assert [json.loads(line)["kind"] for line in lines] == ["publish"]
