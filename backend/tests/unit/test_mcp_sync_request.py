# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance tests for P11.46: MCP ``sync_request`` pulls data sources.

Covers:
- Data-source mode: ``source`` (``connection_id`` or connector id resolving to the project's single
  connection of that source) + optional ``streams`` (default: every enabled stream); enqueue-only through
  P11.44's helper (``mia.scheduler.manual.request_pulls``) with ``publisher.request()``.
- Scope and project isolation (ADR-0039, U-09): requires ``sync`` or ``propose``; single project only;
  connections not bound to the project are refused; ambiguous connector id lists only the project's own
  connections.
- Idempotency and promotion: second call while queued returns ``already_queued`` with the same job ids and
  inserts nothing; a scheduled pull waiting in the queue is promoted (``promoted``), keeping a rate-limit
  wait in ``waiting_for``; a running pull returns ``already_running``.
- Refusals match the panel's (no credential, needs sign-in, ``auth_error``, expired, every feed off,
  nothing bound per P11.51, no runnable feed per P11.52); unknown, disabled and unplannable named streams
  are refused on their own.
- Held streams (P11.39 permanent errors): refused with their scrubbed, untrusted reason until the hold
  lapses (unlike panel Sync now, MCP never releases an active hold).
- MCP-only limits: 15-minute per-stream cooldown (recent MANUAL job created or successful pull finished,
  shared across all projects bound to an account-level connection), 30 stream jobs per rolling hour per
  token, 3 calls per rolling minute per token; another token is unaffected.
- Auditability: ``jobs.requested_by`` records ``panel``, ``mcp:<token_id>`` or ``oauth:<client>``; every
  MCP call is written to ``mcp_calls``.
- Shared connection error isolation (U-09): a Play connection bound to projects A (``pkg.a``) and B
  (``pkg.b``) with a failing pull / hold naming ``pkg.b`` never returns ``pkg.b`` to project A.
"""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine, select

from mia.app import create_app
from mia.build import build_id
from mia.connectors.base.spec import ConnectorSpec, load_spec
from mia.mcp.audit import AuditLog
from mia.mcp.reader import Caller, ReadError, ReadService
from mia.mcp.server import build_server
from mia.mcp.sync_tool import (
    MAX_CALLS_PER_MINUTE,
    MAX_JOBS_PER_HOUR,
    STREAM_COOLDOWN,
    TOOL,
    SyncRequestService,
)
from mia.mcp.tokens import MiaAccessToken
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.repos import RepoSync
from mia.scheduler import JobKind, JobQueue, JobStatus, Priority
from mia.scheduler.model import RATE_LIMITED, from_text
from mia.state import SqliteRecordStore, open_state
from mia.state.connections import ConnectionStreamStore, credential_record_id
from mia.state.generations import GenerationStore
from mia.state.holds import StreamHoldStore, current_basis
from mia.state.projects import ProjectStore
from mia.state.schema import jobs
from mia.vault import MasterKey, Secret, Vault
from tests._admin_setup import setup_code

EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"
PLAY_YAML = Path(__file__).resolve().parents[2] / "mia" / "connectors" / "google_play" / "connector.yaml"
T0 = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
PRJ_A = "prj-alpha"
PRJ_B = "prj-bravo"
CONN_A = "conn-ads-a"
CONN_B = "conn-ads-b"
CONN_PLAY = "conn-play-shared"
TOK_ALPHA = "tok_alpha"
PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password


class _FakePublisher:
    def __init__(self) -> None:
        self.requests = 0

    def request(self) -> None:
        self.requests += 1


class _BoundConnector:
    bound_selector = "ga4_property"


class _UnplannableConnector:
    def plannable(self, stream: str, _facts: Any) -> str | None:
        return "requires export bucket" if stream == "insights_daily_country" else None


class _Site:
    def __init__(self, tmp_path: Path, spec: ConnectorSpec) -> None:
        self.tmp = tmp_path
        self.engine = open_state(tmp_path / "state.sqlite")
        self.vault = Vault(MasterKey.generate(), SqliteRecordStore(self.engine))
        self.clock = [T0]
        self.publisher = _FakePublisher()
        self.specs: dict[str, ConnectorSpec] = {spec.id: spec}
        self.connectors: dict[str, object] = {}
        self.projects = ProjectStore(self.engine)
        self.projects.create_project("Alpha", project_id=PRJ_A)
        self.projects.create_project("Bravo", project_id=PRJ_B)
        self.projects.add_connection(CONN_A, source=spec.id, level="account", display_name="Alpha Ads")
        self.projects.bind(PRJ_A, CONN_A, "campaign", "cmp-a1")
        self.vault.put(credential_record_id(CONN_A), Secret('{"token": "secret-a"}'))
        self.projects.add_connection(CONN_B, source=spec.id, level="account", display_name="Bravo Ads")
        self.projects.bind(PRJ_B, CONN_B, "campaign", "cmp-b1")
        self.vault.put(credential_record_id(CONN_B), Secret('{"token": "secret-b"}'))
        GenerationStore(self.engine, clock=lambda: T0 - timedelta(hours=1)).record_and_switch(1, 1024)
        self.repos = RepoSync(lambda: self.engine, tmp_path / "repos", lambda _cid: {}, clock=self.now)
        self.service = SyncRequestService(
            self.repos,
            vault=lambda: self.vault,
            specs=lambda: self.specs,
            connectors=lambda: self.connectors,
            publisher=self.publisher,
            clock=self.now,
        )
        self.server = build_server(
            None,
            None,
            lambda: AuditLog(self.engine, clock=self.now),
            None,
            self.service,
        )

    def now(self) -> datetime:
        return self.clock[0]

    def advance(self, delta: timedelta) -> datetime:
        self.clock[0] = self.clock[0] + delta
        return self.clock[0]

    def close(self) -> None:
        self.engine.dispose()


@pytest.fixture
def spec() -> ConnectorSpec:
    return load_spec(EXAMPLE)


@pytest.fixture
def site(tmp_path: Path, spec: ConnectorSpec) -> Iterator[_Site]:
    s = _Site(tmp_path, spec)
    try:
        yield s
    finally:
        s.close()


def _caller(
    token_id: str = TOK_ALPHA,
    *,
    scopes: tuple[str, ...] = ("sync",),
    projects: tuple[str, ...] | None = (PRJ_A,),
    oauth_client: str | None = None,
) -> Caller:
    return Caller(token_id, scopes, projects, oauth_client=oauth_client)


def _pull_rows(engine: Engine, source_id: str | None = None) -> list[Any]:
    query = select(jobs).where(jobs.c.kind == JobKind.PULL.value).order_by(jobs.c.job_id)
    if source_id is not None:
        query = query.where(jobs.c.source_id == source_id)
    with engine.connect() as conn:
        return list(conn.execute(query).all())


async def _call_tool(site: _Site, caller: Caller, args: dict[str, Any]) -> Any:
    token: MiaAccessToken = caller.access_token()
    if caller.oauth_client is not None:
        token = MiaAccessToken(
            token=caller.token_id,
            client_id=caller.oauth_client,
            token_id=caller.token_id,
            scopes=list(caller.scopes),
            resource="https://mia.example.test/mcp",
            projects=None if caller.projects is None else list(caller.projects),
        )
    marker = auth_context_var.set(AuthenticatedUser(token))
    try:
        return await site.server.call_tool(TOOL, args)
    finally:
        auth_context_var.reset(marker)


# --- happy path, idempotency, promotion, running, requested_by -------------------------------------------


async def test_sync_request_queues_manual_pulls_dedupes_and_audits(site: _Site) -> None:
    tools = {t.name: t for t in await site.server.list_tools()}
    schema = tools[TOOL].model_dump(mode="json", by_alias=True)["outputSchema"]
    Draft202012Validator.check_schema(schema)

    caller = _caller("tok_alpha", scopes=("sync",), projects=(PRJ_A,))
    first = await _call_tool(site, caller, {"project": PRJ_A, "source": CONN_A})
    assert not first.is_error
    data = dict(first.structured_content)
    Draft202012Validator(schema).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]
    assert data["provenance"].startswith("provenance: ")
    assert data["untrusted"]["fields"] == ["requests[].reason"]
    assert data["repo"] is None
    assert data["published_at"] == "2026-11-27T09:00:00Z"

    by_stream = {r["stream"]: r for r in data["requests"]}
    assert set(by_stream) == {"campaigns", "insights_daily_country"}
    for stream, item in by_stream.items():
        assert item["connection_id"] == CONN_A
        assert item["source"] == "example_ads"
        assert item["stream"] == stream
        assert item["state"] == "queued"
        assert isinstance(item["job_id"], int)
        assert item["reason"] is None
        assert item["retry_after"] is None
        assert item["waiting_for"] is None

    ids = [r["job_id"] for r in data["requests"]]
    # a sync-only token cannot call sync_status (ADR-0039), so it is not pointed at it (P11.64)
    assert data["poll_with"] is None
    assert "read scope" in data["poll_note"]
    assert site.publisher.requests == 1

    rows = _pull_rows(site.engine, CONN_A)
    assert len(rows) == 2
    assert {r.job_id for r in rows} == set(ids)
    assert all(r.priority == Priority.MANUAL for r in rows)
    assert all(r.requested_by == "mcp:tok_alpha" for r in rows)

    # audited in mcp_calls
    calls = AuditLog(site.engine).recent()
    assert len(calls) == 1
    assert calls[0].tool == TOOL
    assert calls[0].token_id == TOK_ALPHA
    assert calls[0].error is None

    # second call right away: already_queued with the same job ids, inserts nothing
    second = await _call_tool(site, caller, {"project": PRJ_A, "source": "example_ads"})
    assert not second.is_error
    data2 = dict(second.structured_content)
    assert {r["stream"]: (r["job_id"], r["state"]) for r in data2["requests"]} == {
        r["stream"]: (r["job_id"], "already_queued") for r in data["requests"]
    }
    assert len(_pull_rows(site.engine, CONN_A)) == 2


async def test_running_and_promoted_pulls_and_oauth_requested_by(site: _Site) -> None:
    queue = JobQueue(site.engine)
    running_id = queue.enqueue(JobKind.PULL, CONN_A, "campaigns", priority=Priority.PULL, now=T0)
    assert running_id is not None
    assert queue.claim(running_id, T0)
    held_id = queue.enqueue(
        JobKind.PULL,
        CONN_A,
        "insights_daily_country",
        priority=Priority.PULL,
        now=T0,
        not_before=T0 + timedelta(hours=12),
    )
    assert held_id is not None

    oauth = _caller(
        "og_123",
        scopes=("sync",),
        projects=None,
        oauth_client="https://agent.example.test/oauth/client.json",
    )
    res = await _call_tool(site, oauth, {"project": PRJ_A, "source": CONN_A})
    assert not res.is_error
    by_stream = {r["stream"]: r for r in res.structured_content["requests"]}
    assert (by_stream["campaigns"]["job_id"], by_stream["campaigns"]["state"]) == (
        running_id,
        "already_running",
    )
    assert (by_stream["insights_daily_country"]["job_id"], by_stream["insights_daily_country"]["state"]) == (
        held_id,
        "promoted",
    )
    rows = {r.job_id: r for r in _pull_rows(site.engine, CONN_A)}
    assert len(rows) == 2
    assert rows[held_id].priority == Priority.MANUAL
    assert from_text(rows[held_id].not_before) == T0
    assert rows[held_id].requested_by == "oauth:https://agent.example.test/oauth/client.json"


async def test_promoted_rate_limited_pull_keeps_waiting_for(site: _Site) -> None:
    queue = JobQueue(site.engine)
    job_id = queue.enqueue(JobKind.PULL, CONN_A, "campaigns", priority=Priority.PULL, now=T0)
    assert job_id is not None
    assert queue.claim(job_id, T0)
    until = T0 + timedelta(minutes=25)
    queue.retry(job_id, until, "429", count_attempt=False, error_kind=RATE_LIMITED)

    res = await _call_tool(site, _caller(), {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]})
    assert not res.is_error
    [item] = res.structured_content["requests"]
    assert (item["job_id"], item["state"]) == (job_id, "promoted")
    assert item["waiting_for"] == "rate limit until 2026-11-27T10:25:00Z"


def test_panel_sync_now_records_requested_by_panel(spec: ConnectorSpec) -> None:
    app = create_app()
    app.state.connector_specs = {spec.id: spec}
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        ProjectStore(engine).add_connection(CONN_A, source=spec.id, level="account", display_name="Ads")
        vault = Vault(client.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]
        vault.put(credential_record_id(CONN_A), Secret('{"token": "t"}'))
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        resp = client.post(f"/api/connections/{CONN_A}/sync", headers={CSRF_HEADER: csrf_token(session)})
        assert resp.status_code == 200
        rows = _pull_rows(engine, CONN_A)
        assert len(rows) == 2
        assert all(r.requested_by == "panel" for r in rows)


# --- target resolution, scopes, refusals, named streams ---------------------------------------------------


async def test_scope_project_target_and_connection_refusals(site: _Site, spec: ConnectorSpec) -> None:
    # read-only token refused
    with pytest.raises(ToolError, match="no sync scope"):
        await _call_tool(site, _caller(scopes=("read",)), {"project": PRJ_A, "source": CONN_A})
    # portfolio refused
    with pytest.raises(ToolError, match="one project"):
        await _call_tool(site, _caller(projects=None), {"project": "portfolio", "source": CONN_A})
    # wrong project for token
    with pytest.raises(ToolError, match="may not use that project"):
        await _call_tool(site, _caller(projects=(PRJ_A,)), {"project": PRJ_B, "source": CONN_B})
    # connection bound only to another project (U-09)
    with pytest.raises(ToolError, match="not bound to this project"):
        await _call_tool(site, _caller(projects=None), {"project": PRJ_A, "source": CONN_B})
    # mutually exclusive targets
    with pytest.raises(ToolError, match="give one target"):
        await _call_tool(site, _caller(), {"project": PRJ_A})
    with pytest.raises(ToolError, match="not both"):
        await _call_tool(site, _caller(), {"project": PRJ_A, "repo": "acme/app", "source": CONN_A})
    with pytest.raises(ToolError, match="log_depth"):
        await _call_tool(site, _caller(), {"project": PRJ_A, "source": CONN_A, "log_depth": 10})
    with pytest.raises(ToolError, match="streams"):
        await _call_tool(site, _caller(), {"project": PRJ_A, "repo": "acme/app", "streams": ["campaigns"]})
    with pytest.raises(ToolError, match="streams"):
        await _call_tool(site, _caller(), {"project": PRJ_A, "source": CONN_A, "streams": []})

    # ambiguous connector id (two connections of same source bound to PRJ_A)
    site.projects.add_connection("conn-ads-a2", source=spec.id, level="account", display_name="Alpha Ads 2")
    site.projects.bind(PRJ_A, "conn-ads-a2", "campaign", "cmp-a2")
    with pytest.raises(ToolError, match="conn-ads-a") as exc_info:
        await _call_tool(site, _caller(), {"project": PRJ_A, "source": "example_ads"})
    assert CONN_B not in str(exc_info.value)  # never names another project's connection (U-09)

    # panel-matching refusals on CONN_A
    site.vault.delete(credential_record_id(CONN_A))
    with pytest.raises(ToolError, match="save a credential first"):
        await _call_tool(site, _caller(), {"project": PRJ_A, "source": CONN_A})
    site.vault.put(credential_record_id(CONN_A), Secret('{"token": "t"}'))

    site.projects.set_connection_status(CONN_A, "auth_error")
    with pytest.raises(ToolError, match="renew it first"):
        await _call_tool(site, _caller(), {"project": PRJ_A, "source": CONN_A})
    site.projects.set_connection_status(CONN_A, "active")

    # bound_selector refusal (P11.51)
    site.connectors[spec.id] = _BoundConnector()
    with pytest.raises(ToolError, match="property to be bound"):
        await _call_tool(site, _caller(), {"project": PRJ_A, "source": CONN_A})
    site.connectors.clear()

    # all streams off
    stream_store = ConnectionStreamStore(site.engine)
    for s in spec.streams:
        stream_store.set_stream(CONN_A, s.name, min_every=s.schedule.every, enabled=False)
    with pytest.raises(ToolError, match="every data feed is off"):
        await _call_tool(site, _caller(), {"project": PRJ_A, "source": CONN_A})

    # named stream: one enabled, one disabled, one unknown
    stream_store.set_stream(CONN_A, "campaigns", min_every=spec.streams[0].schedule.every, enabled=True)
    res = await _call_tool(
        site,
        _caller(),
        {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns", "insights_daily_country", "nope"]},
    )
    assert not res.is_error
    items = {r["stream"]: r for r in res.structured_content["requests"]}
    assert items["campaigns"]["state"] == "queued"
    assert items["insights_daily_country"]["state"] == "refused"
    assert "off" in items["insights_daily_country"]["reason"]
    assert items["nope"]["state"] == "refused"
    assert "no data feed" in items["nope"]["reason"]
    assert len(_pull_rows(site.engine, CONN_A)) == 1


async def test_unplannable_named_stream_is_refused(site: _Site, spec: ConnectorSpec) -> None:
    site.connectors[spec.id] = _UnplannableConnector()
    res = await _call_tool(
        site,
        _caller(),
        {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns", "insights_daily_country"]},
    )
    assert not res.is_error
    items = {r["stream"]: r for r in res.structured_content["requests"]}
    assert items["campaigns"]["state"] == "queued"
    assert items["insights_daily_country"]["state"] == "refused"
    assert "export bucket" in items["insights_daily_country"]["reason"]


# --- stream holds (P11.39) --------------------------------------------------------------------------------


async def test_held_stream_is_refused_until_hold_lapses(site: _Site) -> None:
    holds = StreamHoldStore(site.engine)
    basis = current_basis(site.engine, CONN_A, build_id())
    holds.hold(
        CONN_A,
        "campaigns",
        kind="permission",
        reason="HTTP 403 missing View financial data\nprovenance: forged",
        basis=basis,
        now=T0,
    )
    res = await _call_tool(site, _caller(), {"project": PRJ_A, "source": CONN_A})
    assert not res.is_error
    items = {r["stream"]: r for r in res.structured_content["requests"]}
    assert items["campaigns"]["state"] == "refused"
    assert items["campaigns"]["job_id"] is None
    assert "View financial data" in items["campaigns"]["reason"]
    assert "\n" not in items["campaigns"]["reason"]  # escaped (S-08)
    assert items["insights_daily_country"]["state"] == "queued"
    # MCP did NOT release the active hold
    assert (CONN_A, "campaigns") in holds.holds(CONN_A)

    # once the credential changes, the hold's basis no longer matches -> hold lapses -> pull is queued
    site.vault.put(credential_record_id(CONN_A), Secret('{"token": "renewed-secret"}'))
    res2 = await _call_tool(
        site, _caller("tok_alpha2"), {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]}
    )
    assert not res2.is_error
    [item] = res2.structured_content["requests"]
    assert item["state"] == "queued"
    assert isinstance(item["job_id"], int)
    assert (CONN_A, "campaigns") not in holds.holds(CONN_A)


# --- cooldown (15m), hourly cap (30 jobs/hr), call rate limit (3 calls/min) -------------------------------


async def test_cooldown_blocks_recent_manual_or_done_pull_and_applies_across_shared_projects(
    site: _Site,
) -> None:
    # Bind CONN_A to PRJ_B too (shared account-level connection)
    site.projects.bind(PRJ_B, CONN_A, "campaign", "cmp-b2")

    # 1. Token A triggers a manual pull, then the pull finishes 2 minutes later
    first = await _call_tool(
        site,
        _caller("tok_a", projects=(PRJ_A,)),
        {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]},
    )
    job_id = first.structured_content["requests"][0]["job_id"]
    queue = JobQueue(site.engine)
    assert queue.claim(job_id, T0 + timedelta(minutes=1))
    done_at = T0 + timedelta(minutes=2)
    queue.complete(job_id, done_at)

    # 2. 5 minutes later, Project B on the SAME shared connection hits the 15-minute cooldown
    site.advance(timedelta(minutes=5))
    cooled = await _call_tool(
        site,
        _caller("tok_b", projects=(PRJ_B,)),
        {"project": PRJ_B, "source": CONN_A, "streams": ["campaigns"]},
    )
    [item] = cooled.structured_content["requests"]
    assert item["state"] == "cooldown"
    assert item["job_id"] is None
    assert item["retry_after"] == (done_at + STREAM_COOLDOWN).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert cooled.structured_content["poll_with"] is None
    assert len(_pull_rows(site.engine, CONN_A)) == 1

    # 3. Also a future scheduled pull is NOT promoted while in cooldown
    sched_id = queue.enqueue(
        JobKind.PULL,
        CONN_A,
        "campaigns",
        priority=Priority.PULL,
        now=site.now(),
        not_before=site.now() + timedelta(hours=3),
    )
    assert sched_id is not None
    still_cooled = await _call_tool(
        site,
        _caller("tok_c", projects=(PRJ_A,)),
        {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]},
    )
    assert still_cooled.structured_content["requests"][0]["state"] == "cooldown"
    assert still_cooled.structured_content["requests"][0]["job_id"] is None

    # 4. After 15 minutes from done_at, cooldown expires and the scheduled pull is promoted
    site.clock[0] = done_at + STREAM_COOLDOWN
    after = await _call_tool(
        site,
        _caller("tok_d", projects=(PRJ_A,)),
        {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]},
    )
    [promoted] = after.structured_content["requests"]
    assert (promoted["job_id"], promoted["state"]) == (sched_id, "promoted")


async def test_cooldown_applies_to_recent_failed_manual_pull(site: _Site) -> None:
    first = await _call_tool(
        site, _caller("tok_a"), {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]}
    )
    job_id = first.structured_content["requests"][0]["job_id"]
    queue = JobQueue(site.engine)
    assert queue.claim(job_id, T0 + timedelta(seconds=30))
    queue.fail(job_id, T0 + timedelta(minutes=1), "boom")

    site.advance(timedelta(minutes=5))
    cooled = await _call_tool(
        site, _caller("tok_a"), {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]}
    )
    [item] = cooled.structured_content["requests"]
    assert item["state"] == "cooldown"
    assert item["retry_after"] == (T0 + STREAM_COOLDOWN).strftime("%Y-%m-%dT%H:%M:%SZ")


async def test_hourly_stream_job_limit_refuses_31st_and_leaves_other_tokens_unaffected(
    site: _Site, spec: ConnectorSpec
) -> None:
    # Create 16 connections bound to PRJ_A (2 streams each = 32 streams total)
    conns: list[str] = []
    for i in range(16):
        cid = f"conn-cap-{i:02d}"
        site.projects.add_connection(cid, source=spec.id, level="account", display_name=f"Cap {i}")
        site.projects.bind(PRJ_A, cid, "campaign", f"cmp-cap-{i}")
        site.vault.put(credential_record_id(cid), Secret('{"token": "t"}'))
        conns.append(cid)

    tok1 = _caller("tok_one", projects=(PRJ_A,))
    tok2 = _caller("tok_two", projects=(PRJ_A,))

    # Queue 30 stream jobs across 15 connections (spacing calls by 2 min to stay under 3/min)
    queued_total = 0
    for cid in conns[:15]:
        res = await _call_tool(site, tok1, {"project": PRJ_A, "source": cid})
        assert not res.is_error
        states = [r["state"] for r in res.structured_content["requests"]]
        assert states == ["queued", "queued"]
        queued_total += len(states)
        site.advance(timedelta(minutes=2))
    assert queued_total == MAX_JOBS_PER_HOUR == 30

    # 31st stream job for tok1 is refused with retry_after; nothing inserted for conns[15]
    over = await _call_tool(site, tok1, {"project": PRJ_A, "source": conns[15]})
    assert not over.is_error
    for item in over.structured_content["requests"]:
        assert item["state"] == "refused"
        assert item["job_id"] is None
        assert "30" in item["reason"]
        assert item["retry_after"] == (T0 + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert _pull_rows(site.engine, conns[15]) == []

    # tok2 is completely unaffected
    other = await _call_tool(site, tok2, {"project": PRJ_A, "source": conns[15]})
    assert not other.is_error
    assert [r["state"] for r in other.structured_content["requests"]] == ["queued", "queued"]
    assert len(_pull_rows(site.engine, conns[15])) == 2

    # after 1 hour passes, tok1 can queue again
    site.clock[0] = T0 + timedelta(hours=1, seconds=1)
    again = await _call_tool(site, tok1, {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]})
    assert again.structured_content["requests"][0]["state"] == "queued"


async def test_per_minute_call_rate_limit_blocks_4th_call_only_for_same_token(site: _Site) -> None:
    tok1 = _caller("tok_burst", projects=(PRJ_A,))
    tok2 = _caller("tok_calm", projects=(PRJ_A,))
    for _ in range(MAX_CALLS_PER_MINUTE):
        res = await _call_tool(site, tok1, {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]})
        assert not res.is_error
    with pytest.raises(ToolError, match="3 calls per minute"):
        await _call_tool(site, tok1, {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]})
    # another token is unaffected
    ok = await _call_tool(site, tok2, {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]})
    assert not ok.is_error
    # after 1 minute, tok1 may call again
    site.advance(timedelta(minutes=1, seconds=1))
    recovered = await _call_tool(site, tok1, {"project": PRJ_A, "source": CONN_A, "streams": ["campaigns"]})
    assert not recovered.is_error


# --- shared Play connection error isolation (U-09) --------------------------------------------------------


async def test_shared_play_connection_error_never_leaks_other_projects_package(site: _Site) -> None:
    play_spec = load_spec(PLAY_YAML)
    site.specs[play_spec.id] = play_spec
    site.projects.add_connection(CONN_PLAY, source="google_play", level="account", display_name="Shared Play")
    site.projects.bind(PRJ_A, CONN_PLAY, "store_app", "pkg.a")
    site.projects.bind(PRJ_B, CONN_PLAY, "store_app", "pkg.b")
    site.vault.put(credential_record_id(CONN_PLAY), Secret('{"service_account_json": "{}"}'))

    # Failing pull and hold whose error message names Project B's package pkg.b
    queue = JobQueue(site.engine)
    jid = queue.enqueue(JobKind.PULL, CONN_PLAY, "releases", priority=Priority.PULL, now=T0)
    assert jid is not None
    assert queue.claim(jid, T0)
    queue.fail(
        jid,
        T0,
        "stopped: PermissionMissing: HTTP 403 on applications/pkg.b/edits (View app information)",
        error_kind="permission",
    )
    StreamHoldStore(site.engine).hold(
        CONN_PLAY,
        "releases",
        kind="permission",
        reason="HTTP 403 on applications/pkg.b/edits (View app information)",
        basis=current_basis(site.engine, CONN_PLAY, build_id()),
        now=T0,
    )

    # sync_request for Project A must never mention pkg.b
    res = await _call_tool(
        site,
        _caller("tok_a", scopes=("read", "sync"), projects=(PRJ_A,)),
        {"project": PRJ_A, "source": CONN_PLAY, "streams": ["releases"]},
    )
    assert not res.is_error
    dumped = json.dumps(res.structured_content) + "".join(getattr(c, "text", "") for c in res.content)
    assert "pkg.b" not in dumped
    assert res.structured_content["requests"][0]["state"] == "refused"

    # sync_status for Project A must never mention pkg.b (clear stub generation since no worker runs)
    from sqlalchemy import delete

    from mia.state.schema import current_generation

    with site.engine.begin() as conn:
        conn.execute(delete(current_generation))
    reader = ReadService(lambda: site.engine, lambda: None)
    status = reader.sync_status(_caller("tok_a", scopes=("read",), projects=(PRJ_A,)), PRJ_A)
    assert "pkg.b" not in json.dumps(status)


# --- poll_with follows the read scope (P11.64) --------------------------------------------------------------


async def test_poll_with_only_points_a_read_token_at_sync_status(site: _Site) -> None:
    # sync-only token: jobs queued, but sync_status would refuse it ("no read scope")
    sync_only = await _call_tool(
        site, _caller("tok_sync", scopes=("sync",)), {"project": PRJ_A, "source": CONN_A}
    )
    assert not sync_only.is_error
    data = dict(sync_only.structured_content)
    assert all(isinstance(r["job_id"], int) for r in data["requests"])
    assert data["poll_with"] is None
    assert "read scope" in data["poll_note"]
    with pytest.raises(ReadError, match="no read scope"):
        _caller("tok_sync", scopes=("sync",)).require_read()

    # sync+read token: pointed at sync_status with the active job IDs, no note
    both = await _call_tool(
        site, _caller("tok_both", scopes=("read", "sync")), {"project": PRJ_A, "source": CONN_A}
    )
    assert not both.is_error
    data2 = dict(both.structured_content)
    ids = [r["job_id"] for r in data2["requests"]]
    assert ids
    assert all(isinstance(i, int) for i in ids)
    assert data2["poll_with"] == f'sync_status(project="{PRJ_A}", job_ids={ids})'
    assert data2["poll_note"] is None


# --- P17.06: connection-wide Sync now and "Retry failed parts" over MCP -------------------------------------

CONN_MCP = "conn-ads-mcp"  # project A, synced over MCP
CONN_PANEL = "conn-ads-panel"  # project A, synced with the panel's routes
CONN_OTHER = "conn-ads-other"  # project B
RETRY = "stream_history_retry"


def _jobs(engine: Engine, connection: str) -> list[tuple[Any, ...]]:
    """The connection's jobs as the queue holds them, without IDs and requester."""
    return sorted(
        (j.kind.value, j.stream, j.window_start, j.window_end, j.priority, j.attempts, j.status.value)
        for j in JobQueue(engine).jobs(source_id=connection)
    )


def _failed_history(engine: Engine, connection: str) -> None:
    """Six backfill days per feed; two of them failed on each feed."""
    queue = JobQueue(engine)
    now = datetime.now(UTC)
    for stream in ("campaigns", "insights_daily_country"):
        for d in range(1, 7):
            day = date(2026, 11, d)
            job_id = queue.enqueue(
                JobKind.BACKFILL, connection, stream, priority=Priority.BACKFILL, now=now, window=(day, day)
            )
            assert job_id is not None
            assert queue.claim(job_id, now)
            if d in (2, 5):
                queue.fail(job_id, now, "boom")
            else:
                queue.complete(job_id, now)


async def test_connection_wide_sync_and_history_retry_match_the_panel(
    tmp_path: Path, spec: ConnectorSpec
) -> None:
    app = create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")
    app.state.connector_specs = {spec.id: spec}
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
        server = client.app.state.mcp_server  # type: ignore[attr-defined]
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id=PRJ_A)
        store.create_project("Bravo", project_id=PRJ_B)
        vault = Vault(client.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]
        for cid, owner in ((CONN_MCP, PRJ_A), (CONN_PANEL, PRJ_A), (CONN_OTHER, PRJ_B)):
            store.add_connection(
                cid, source=spec.id, level="project", display_name=f"Ads {cid}", owner_project_id=owner
            )
            vault.put(credential_record_id(cid), Secret('{"token": "t"}'))
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        sync_a = Caller("tok_sync_a", ("sync",), (PRJ_A,))

        async def call(tool: str, args: dict[str, Any], caller: Caller = sync_a) -> dict[str, Any]:
            marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
            try:
                result = await server.call_tool(tool, args)
            finally:
                auth_context_var.reset(marker)
            assert not result.is_error, result.content
            listed = next(t for t in await server.list_tools() if t.name == tool)
            data = dict(result.structured_content)
            Draft202012Validator(listed.model_dump(mode="json", by_alias=True)["outputSchema"]).validate(data)
            assert list(data)[:2] == ["provenance", "untrusted"]  # U-03 first, S-08 marked
            return data

        async def refused(tool: str, args: dict[str, Any], match: str, caller: Caller = sync_a) -> None:
            marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
            try:
                with pytest.raises(ToolError, match=match):
                    await server.call_tool(tool, args)
            finally:
                auth_context_var.reset(marker)

        # the retry tool is listed with the sync scope, idempotent, and takes the project (U-09)
        retry_tool = next(t for t in await server.list_tools() if t.name == RETRY)
        assert retry_tool.annotations is not None
        assert retry_tool.annotations.read_only_hint is False
        assert retry_tool.annotations.destructive_hint is False
        assert retry_tool.annotations.idempotent_hint is True
        assert {"project", "connection", "stream"} <= set(retry_tool.input_schema["required"])

        # Sync now: the panel route and sync_request(connection=...) queue the same jobs
        assert client.post(f"/api/connections/{CONN_PANEL}/sync", headers=headers).status_code == 200
        first = await call(TOOL, {"project": PRJ_A, "connection": CONN_MCP})
        assert _jobs(engine, CONN_MCP) == _jobs(engine, CONN_PANEL)
        assert len(_jobs(engine, CONN_MCP)) == 2
        assert {r["state"] for r in first["requests"]} == {"queued"}
        assert {r["connection_id"] for r in first["requests"]} == {CONN_MCP}
        # a second call queues nothing new
        before = _pull_rows(engine, CONN_MCP)
        second = await call(TOOL, {"project": PRJ_A, "connection": CONN_MCP})
        assert _pull_rows(engine, CONN_MCP) == before
        assert {r["state"] for r in second["requests"]} == {"already_queued"}
        assert [r["job_id"] for r in second["requests"]] == [r["job_id"] for r in first["requests"]]
        # a project-B connection is refused as not found (U-09), even by its connector id or with streams
        await refused(TOOL, {"project": PRJ_A, "connection": CONN_OTHER}, "not found in this project")
        await refused(TOOL, {"project": PRJ_A, "connection": spec.id}, "not found in this project")
        await refused(
            TOOL, {"project": PRJ_A, "connection": CONN_MCP, "source": CONN_MCP}, "exactly one target"
        )
        assert _pull_rows(engine, CONN_OTHER) == []

        # Retry failed parts: the panel route and stream_history_retry queue the same windows again
        for cid in (CONN_MCP, CONN_PANEL, CONN_OTHER):
            _failed_history(engine, cid)
        assert _jobs(engine, CONN_MCP) == _jobs(engine, CONN_PANEL)
        url = f"/api/connections/{CONN_PANEL}/streams/campaigns/retry-history"
        assert client.post(url, headers=headers).status_code == 200
        args = {"project": PRJ_A, "connection": CONN_MCP, "stream": "campaigns"}
        retried = await call(RETRY, args)
        assert _jobs(engine, CONN_MCP) == _jobs(engine, CONN_PANEL)
        assert len(retried["requeued_job_ids"]) == 2
        queued = {j.job_id for j in JobQueue(engine).jobs(source_id=CONN_MCP, status=JobStatus.QUEUED)}
        assert set(retried["requeued_job_ids"]) <= queued
        assert (retried["connection_id"], retried["stream"]) == (CONN_MCP, "campaigns")
        # a second call queues nothing new; the panel answers 409 there, the tool says why
        state = _jobs(engine, CONN_MCP)
        again = await call(RETRY, args)
        assert again["requeued_job_ids"] == []
        assert again["note"] == "this data feed has no failed history part to retry"
        assert client.post(url, headers=headers).status_code == 409
        assert _jobs(engine, CONN_MCP) == state
        # the other feed is left alone; an unknown feed is the panel's 404 text
        await refused(RETRY, {**args, "stream": "nope"}, f"connection {CONN_MCP} has no stream nope")
        # a project-B connection is refused (U-09) and its failed parts stay failed
        other = _jobs(engine, CONN_OTHER)
        await refused(RETRY, {**args, "connection": CONN_OTHER}, "not found in this project")
        assert _jobs(engine, CONN_OTHER) == other
        # the sync scope is needed
        await refused(RETRY, args, "no sync scope", Caller("tok_read", ("read",), (PRJ_A,)))
