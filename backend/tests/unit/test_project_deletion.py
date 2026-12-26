# SPDX-License-Identifier: AGPL-3.0-only

"""P12.17 (KR9): deleting a project removes it and every row that belongs to it; raw lake files stay.

The owner chose a full delete: bindings, apps, schemas, repositories, saved GA4 reports, write proposals
with their actions, audit events, approvals and dispatch intents, and the project's own connections with
their saved keys, schedule and job records. Account-level connections and other projects stay untouched,
the immutability triggers still refuse every other delete, a project with an ad change in flight is
refused (S-05), a restricted MCP token left without a project is revoked, and the panel route needs a
session and CSRF and then serves 404 for the deleted project. P18.15: the project's memory (notes, their
append-only revisions, held proposals and full-text rows) goes in the same transaction; the other project's
memory and the revision triggers stay.
"""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mia.actions.guardrails import (
    LIMIT_DEFAULTS,
    GuardrailSettings,
    GuardrailViolation,
    Planned,
    Reservation,
    evaluate,
    reservation,
)
from mia.actions.spec import Impact
from mia.app import create_app
from mia.mcp.tokens import TokenStore
from mia.memory.store import MemoryStore, NoteContent, WriteMeta
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import open_state, state_path
from mia.state.project_deletion import delete_project
from mia.state.projects import CvEntry, ProjectConflictError, ProjectNotFoundError, ProjectStore
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
NOW = "2026-11-08T10:00:00Z"

# every state.sqlite table with a row of the deleted project or of its own connection
PROJECT_TABLES = (
    "project_bindings",
    "apps",
    "cv_schemas",
    "project_repos",
    "ga4_saved_reports",
    "mcp_token_projects",
    "action_proposals",
    "proposal_actions",
    "action_events",
    "action_approvals",
    "action_dispatches",
)


def _exec(engine: Engine, sql: str, **params: object) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql), params)


def _count(engine: Engine, table: str, where: str = "1 = 1", **params: object) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM {table} WHERE {where}"), params).scalar_one())  # noqa: S608 - test tables


def _proposal(
    engine: Engine,
    project: str,
    connection: str,
    n: int,
    status: str = "applied",
    *,
    action_type: str = "set_status",
    entity: str = "campaign/1",
    increase: str | None = None,
    at: str = NOW,
) -> str:
    """One proposal with one action, two audit events, an approval and a released dispatch intent."""
    proposal, action, approval = f"prop-{project}-{n}", f"act-{project}-{n}", f"appr-{project}-{n}"
    _exec(
        engine,
        "INSERT INTO action_proposals (proposal_id, project_id, token_id, rationale, evidence, created_at,"
        " expires_at) VALUES (:p, :proj, 'tok', 'r', '[]', :now, :now)",
        p=proposal,
        proj=project,
        now=NOW,
    )
    _exec(
        engine,
        "INSERT INTO proposal_actions (action_id, proposal_id, seq, project_id, connection_id, source,"
        " entity, entity_kind, campaign_id, action_type, params, before_state, after_state, inverse,"
        " warnings,"
        " live_read_at, payload_digest, status, updated_at, budget_increase, budget_currency) VALUES (:a,"
        " :p, 1, :proj, :conn, 'meta_ads', :entity, 'campaign', '1', :type, '{}', '{}', '{}', '{}', '[]',"
        " :now, 'd', :status, :now, :inc, :cur)",
        a=action,
        p=proposal,
        proj=project,
        conn=connection,
        status=status,
        now=NOW,
        entity=entity,
        type=action_type,
        inc=increase,
        cur=None if increase is None else "USD",
    )
    for to_status in ("pending_approval", status):
        _exec(
            engine,
            "INSERT INTO action_events (action_id, at, to_status, actor) VALUES (:a, :now, :s, 'system')",
            a=action,
            s=to_status,
            now=at,
        )
    _exec(
        engine,
        "INSERT INTO action_approvals (approval_id, action_id, payload_digest, session_id, approved_at,"
        " reauthenticated, signature) VALUES (:ap, :a, 'd', 's', :now, 0, 'sig')",
        ap=approval,
        a=action,
        now=NOW,
    )
    released = None if status == "dispatching" else NOW
    _exec(
        engine,
        "INSERT INTO action_dispatches (action_id, approval_id, source, connection_id, entity,"
        " idempotency_key, intent_at, released_at, outcome) VALUES (:a, :ap, 'meta_ads', :conn,"
        " 'campaign/1', :a, :now, :rel,"
        " :out)",
        a=action,
        ap=approval,
        conn=connection,
        now=NOW,
        rel=released,
        out=None if released is None else status,
    )
    return action


def _world(engine: Engine) -> None:
    """Two projects sharing an account-level connection; ``p-gone`` has its own connection and history."""
    store = ProjectStore(engine)
    for pid in ("p-gone", "p-stay"):
        store.create_project(pid.title(), project_id=pid)
    store.add_connection("conn-meta", source="meta_ads", level="account", display_name="Meta")
    store.add_connection(
        "conn-rc", source="revenuecat", level="project", display_name="RC", owner_project_id="p-gone"
    )
    store.add_connection("conn-gh", source="github", level="account", display_name="GitHub")
    store.bind("p-gone", "conn-meta", "campaign", "1")
    store.bind("p-stay", "conn-meta", "campaign", "2")
    store.bind("p-gone", "conn-rc", "rc_project", "proj1")
    gone_app = store.add_app("p-gone", name="Gone", platform="ios", bundle_id="com.example.gone")
    store.add_app("p-stay", name="Stay", platform="ios", bundle_id="com.example.stay")
    store.add_cv_schema(
        "p-gone",
        gone_app,
        valid_from=datetime(2026, 1, 1, tzinfo=UTC),
        entries=[CvEntry(postback_window=1, fine_value=1, coarse_value=None, meaning="trial")],
    )
    store.bind_repo("p-gone", "conn-gh", "example/gone", default_branch="main", role="app")
    _exec(
        engine,
        "INSERT INTO ga4_saved_reports (project_id, property_id, report_def_id, kind, title, definition_json,"
        " scheduled, created_at, updated_at) VALUES ('p-gone', '1', 'agent_x', 'report', 't', '{}', 1, :now,"
        " :now)",
        now=NOW,
    )
    for name in ("connection.conn-rc", "connection_write.conn-rc", "connection.conn-meta"):
        _exec(
            engine,
            "INSERT INTO vault_records (record_id, key_id, wrapped_key, ciphertext, version)"
            " VALUES (:r, 'k', x'00', x'00', 1)",
            r=name,
        )
    _exec(
        engine,
        "INSERT INTO connection_streams (connection_id, stream, enabled, updated_at) VALUES"
        " ('conn-rc', 'customers', 0, :now), ('conn-meta', 'campaigns', 0, :now)",
        now=NOW,
    )
    _exec(
        engine,
        "INSERT INTO part_names (connection_id, selector_type, selector_value, name, updated_at) VALUES"
        " ('conn-rc', 'rc_project', 'proj1', 'Gone RC', :now)",
        now=NOW,
    )
    _exec(
        engine,
        "INSERT INTO stream_schedule (source_id, stream, next_due) VALUES ('conn-rc', 'customers', :now),"
        " ('conn-meta', 'campaigns', :now)",
        now=NOW,
    )
    _exec(
        engine,
        "INSERT INTO gaps (source_id, stream, source_date, status, reason, detected_at, updated_at) VALUES"
        " ('conn-rc', 'customers', '2026-11-01', 'open', 'missing', :now, :now)",
        now=NOW,
    )
    for job, status in (("q", "queued"), ("d", "done"), ("r", "running")):
        _exec(
            engine,
            "INSERT INTO jobs (kind, source_id, stream, priority, status, attempts, not_before, dedupe_key,"
            " created_at) VALUES ('pull', 'conn-rc', 'customers', 1, :s, 0, :now, :k, :now)",
            s=status,
            k=f"conn-rc/{job}",
            now=NOW,
        )
    _proposal(engine, "p-gone", "conn-meta", 1)
    _proposal(engine, "p-gone", "conn-meta", 2, status="rejected")
    _proposal(engine, "p-stay", "conn-meta", 1)


def _vault_records(engine: Engine, template: str) -> int:
    """Count vault records whose id fits ``template`` (string literals stay out of the SQL)."""
    return _count(engine, "vault_records", "record_id = :r", r=template)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    e = open_state(state_path(tmp_path))
    try:
        _world(e)
        yield e
    finally:
        e.dispose()


def test_delete_removes_the_project_and_every_row_of_it(engine: Engine) -> None:
    gone_only = TokenStore(engine).create("gone agent", projects=["p-gone"])
    both = TokenStore(engine).create("both agent", projects=["p-gone", "p-stay"])
    everything = TokenStore(engine).create("all agent")
    stay_before = {t: _count(engine, t, "project_id = 'p-stay'") for t in ("apps", "project_bindings")}

    deleted = delete_project(engine, "p-gone")

    assert deleted.connections == ("conn-rc",)
    assert deleted.revoked_tokens == (gone_only.info.token_id,)
    assert _count(engine, "projects", "project_id = 'p-gone'") == 0
    for table in ("project_bindings", "apps", "cv_schemas", "project_repos", "ga4_saved_reports"):
        assert _count(engine, table, "project_id = 'p-gone'") == 0, table
    assert _count(engine, "mcp_token_projects", "project_id = 'p-gone'") == 0
    # the proposal history and its audit are gone, the other project's stays
    assert _count(engine, "action_proposals", "project_id = 'p-gone'") == 0
    assert _count(engine, "proposal_actions", "project_id = 'p-gone'") == 0
    for table in ("action_events", "action_approvals", "action_dispatches"):
        assert _count(engine, table, "action_id LIKE 'act-p-gone-%'") == 0, table
        assert _count(engine, table, "action_id = 'act-p-stay-1'") >= 1, table
    assert _count(engine, "project_deletions") == 0
    # the project-level connection and everything of it; a running job finishes on its own
    assert _count(engine, "connections", "connection_id = 'conn-rc'") == 0
    assert _vault_records(engine, "connection.conn-rc") == 0
    assert _vault_records(engine, "connection_write.conn-rc") == 0
    for table in ("connection_streams", "part_names"):
        assert _count(engine, table, "connection_id = 'conn-rc'") == 0, table
    for table in ("stream_schedule", "gaps"):
        assert _count(engine, table, "source_id = 'conn-rc'") == 0, table
    assert _count(engine, "jobs", "source_id = 'conn-rc' AND status <> 'running'") == 0
    assert _count(engine, "jobs", "source_id = 'conn-rc' AND status = 'running'") == 1
    # account-level connections, their keys and settings, and the other project stay
    assert _count(engine, "connections", "connection_id IN ('conn-meta', 'conn-gh')") == 2
    assert _vault_records(engine, "connection.conn-meta") == 1
    assert _count(engine, "connection_streams", "connection_id = 'conn-meta'") == 1
    assert _count(engine, "stream_schedule", "source_id = 'conn-meta'") == 1
    assert {
        t: _count(engine, t, "project_id = 'p-stay'") for t in ("apps", "project_bindings")
    } == stay_before
    # tokens: the one left without a project is revoked, the others keep working
    tokens = TokenStore(engine)
    assert tokens.verify(gone_only.token) is None
    for kept in (both, everything):
        assert tokens.verify(kept.token) is not None
    assert _count(engine, "mcp_token_projects", "token_id = :t", t=both.info.token_id) == 1


def test_the_snapshot_the_warehouse_copies_no_longer_knows_the_project(engine: Engine) -> None:
    """The writer copies this snapshot into core.* and derives every project_id from its bindings (U-09)."""
    delete_project(engine, "p-gone")
    snap = ProjectStore(engine).snapshot()
    assert [p.project_id for p in snap.projects] == ["p-stay"]
    assert {b.project_id for b in snap.bindings} == {"p-stay"}
    assert {a.project_id for a in snap.apps} == {"p-stay"}
    assert snap.repos == ()
    assert snap.cv_schemas == ()
    assert [c.connection_id for c in snap.connections] == ["conn-gh", "conn-meta"]


def test_the_history_triggers_still_refuse_any_other_delete(engine: Engine) -> None:
    for sql in (
        "DELETE FROM action_dispatches WHERE action_id = 'act-p-stay-1'",
        "DELETE FROM action_approvals WHERE action_id = 'act-p-stay-1'",
        "DELETE FROM action_events WHERE action_id = 'act-p-stay-1'",
        "DELETE FROM proposal_actions WHERE action_id = 'act-p-stay-1'",
        "DELETE FROM action_proposals WHERE project_id = 'p-stay'",
    ):
        with pytest.raises(Exception, match=r"immutable|append-only"):
            _exec(engine, sql)
    delete_project(engine, "p-gone")
    assert _count(engine, "action_events", "action_id = 'act-p-stay-1'") == 2


def test_the_deleted_history_keeps_counting_against_the_write_guardrails(engine: Engine) -> None:
    """KARAR review r1: the daily action limit, the account increase limit and Meta's hourly budget change
    limit are installation-wide safety limits (S-05). The deleted project's applied actions keep counting
    until their window ends, so deleting a project never frees room for another project's writes."""
    _proposal(
        engine, "p-gone", "conn-meta", 3, action_type="set_daily_budget", entity="adset/9", increase="10.5"
    )
    _proposal(engine, "p-gone", "conn-meta", 4, at="2026-11-06T10:00:00Z")  # out of the 24 h window
    _proposal(engine, "p-gone", "conn-meta", 5, status="manual_required")
    soon = datetime(2026, 11, 8, 10, 30, tzinfo=UTC)

    def held(moment: datetime) -> Reservation:
        with engine.connect() as conn:
            return reservation(conn, moment)

    before = held(soon)
    assert before.actions == 4  # gone-1, gone-3, gone-5 (manual step) and stay-1
    delete_project(engine, "p-gone", clock=lambda: soon)
    after = held(soon)
    assert after.actions == before.actions
    assert after.increase == before.increase == {("conn-meta", "USD"): Decimal("10.5")}
    assert after.budget_changes == before.budget_changes == {("meta_ads", "conn-meta", "adset/9"): 1}
    # the stay project's next action is still refused at a daily limit of 4
    plan = [Planned("conn-meta", "meta_ads", "set_status", "campaign/2", "campaign", Impact())]
    settings = GuardrailSettings(
        master_switch=True,
        enabled=frozenset({("meta_ads", "set_status")}),
        limits={**LIMIT_DEFAULTS, "actions_applied_per_day": 4},
    )
    (verdict,) = evaluate(settings, plan, after)
    assert isinstance(verdict, GuardrailViolation)
    # the hourly rule ends after an hour, every usage after 24 hours from its application
    assert held(datetime(2026, 11, 8, 11, 1, tzinfo=UTC)).budget_changes == {}
    later = held(datetime(2026, 11, 9, 10, 31, tzinfo=UTC))
    assert later.increase == {}
    assert later.actions == 0


@pytest.mark.parametrize("status", ["approved", "dispatching", "unknown"])
def test_a_change_in_flight_refuses_the_delete_and_changes_nothing(engine: Engine, status: str) -> None:
    _proposal(engine, "p-gone", "conn-meta", 3, status=status)
    before = {t: _count(engine, t) for t in PROJECT_TABLES}
    with pytest.raises(ProjectConflictError, match="still running or whose outcome is unknown"):
        delete_project(engine, "p-gone")
    assert {t: _count(engine, t) for t in PROJECT_TABLES} == before
    assert _count(engine, "projects", "project_id = 'p-gone'") == 1


def test_an_unknown_project_is_not_found(engine: Engine) -> None:
    with pytest.raises(ProjectNotFoundError):
        delete_project(engine, "nope")


def test_the_migration_recreates_the_guarded_triggers(tmp_path: Path) -> None:
    open_state(state_path(tmp_path / "fresh")).dispose()
    sql = dict(
        sqlite3.connect(state_path(tmp_path / "fresh")).execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND name LIKE '%no_delete'"
        )
    )
    for name in (
        "tr_action_proposals_no_delete",
        "tr_proposal_actions_no_delete",
        "tr_action_events_no_delete",
        "tr_action_approvals_no_delete",
        "tr_action_dispatches_no_delete",
    ):
        assert "project_deletions" in sql[name], name


# --- project memory (P18.15) --------------------------------------------------------------------------------


MEMORY_TABLES = ("memory_notes", "memory_revisions", "memory_proposals")


def _memory(engine: Engine) -> None:
    """Both projects hold an ``ads`` note with the same words, an edit, an archive and a held proposal."""
    store = MemoryStore(engine)
    meta = WriteMeta(author_kind="import", reason="test", sources=("test",))
    moment = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
    for project in ("p-gone", "p-stay"):
        content = NoteContent(
            kind="topic", title="Ads", summary="Paid search setup", body="zebracorn keywords lead.\n"
        )
        note = store.create(project, "ads", content, meta, now=moment)
        edited = NoteContent(
            kind="topic", title="Ads", summary="Paid search setup", body="zebracorn keywords lead the list.\n"
        )
        store.update(project, "ads", edited, base_revision=note.current_revision, meta=meta, now=moment)
        old = store.create(
            project,
            "old-plan",
            NoteContent(kind="topic", title="Old plan", summary="Dropped", body="quokka.\n"),
            meta,
            now=moment,
        )
        store.archive(project, "old-plan", base_revision=old.current_revision, meta=meta, now=moment)
        store.propose(project, "ads", edited, action="update", base_revision=2, meta=meta, now=moment)


def _fts(engine: Engine, word: str) -> list[str]:
    with engine.connect() as conn:
        return sorted(
            conn.execute(
                text(
                    "SELECT n.project_id FROM memory_fts JOIN memory_notes n ON n.note_id = memory_fts.rowid"
                    " WHERE memory_fts MATCH :w"
                ),
                {"w": word},
            ).scalars()
        )


def test_delete_removes_the_projects_memory_and_keeps_the_others(engine: Engine) -> None:
    _memory(engine)
    stay_before = {t: _count(engine, t, "project_id = 'p-stay'") for t in MEMORY_TABLES}
    assert all(stay_before.values())

    delete_project(engine, "p-gone")

    for table in MEMORY_TABLES:
        assert _count(engine, table, "project_id = 'p-gone'") == 0, table
    assert {t: _count(engine, t, "project_id = 'p-stay'") for t in MEMORY_TABLES} == stay_before
    assert _count(engine, "memory_note_deletions") == 0
    assert _count(engine, "project_deletions") == 0
    # the full-text index holds no row of the deleted notes and stays consistent with memory_notes
    assert _fts(engine, "zebracorn") == ["p-stay"]
    assert _count(engine, "memory_fts") == _count(engine, "memory_notes")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO memory_fts (memory_fts, rank) VALUES ('integrity-check', 1)"))
    # the revision triggers still refuse every other delete or update
    for sql in (
        "DELETE FROM memory_revisions WHERE project_id = 'p-stay'",
        "UPDATE memory_revisions SET body = 'x' WHERE project_id = 'p-stay'",
    ):
        with pytest.raises(Exception, match="append-only"):
            _exec(engine, sql)


def test_a_refused_delete_keeps_the_memory(engine: Engine) -> None:
    _memory(engine)
    _proposal(engine, "p-gone", "conn-meta", 3, status="unknown")
    before = {t: _count(engine, t) for t in (*MEMORY_TABLES, "memory_fts")}
    with pytest.raises(ProjectConflictError):
        delete_project(engine, "p-gone")
    assert {t: _count(engine, t) for t in (*MEMORY_TABLES, "memory_fts")} == before
    assert _fts(engine, "zebracorn") == ["p-gone", "p-stay"]


# --- the panel route ---------------------------------------------------------------------------------------


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        yield c


def test_the_route_needs_a_session_and_csrf(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.delete("/api/projects/p-gone").status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        assert c.delete("/api/projects/p-gone").status_code == 403


def test_the_route_deletes_the_project_and_answers_404_after(client: TestClient) -> None:
    engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
    _world(engine)
    _proposal(engine, "p-gone", "conn-meta", 3, status="unknown")
    refused = client.delete("/api/projects/p-gone", headers=_headers(client))
    assert refused.status_code == 409
    _exec(engine, "UPDATE proposal_actions SET status = 'reconciled_failed' WHERE action_id = 'act-p-gone-3'")

    response = client.delete("/api/projects/p-gone", headers=_headers(client))
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert body == {"project_id": "p-gone", "deleted_connections": ["conn-rc"], "revoked_tokens": []}
    assert client.get("/api/projects/p-gone").status_code == 404
    assert [p["project_id"] for p in client.get("/api/projects").json()] == ["p-stay"]
    assert client.delete("/api/projects/p-gone", headers=_headers(client)).status_code == 404
