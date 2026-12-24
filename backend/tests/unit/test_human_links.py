# SPDX-License-Identifier: AGPL-3.0-only

"""P16.08: single-use human links live in ``state.sqlite``.

Every link MIA sends a human (credential entry, OAuth sign-in, admin setup, token reveal, action review,
irreversible-operation confirm) is one row of ``human_links``: only the SHA-256 of its clear ID is stored, it
is consumed once by a compare-and-set, it expires, it survives a restart of the writer, and ``sweep`` removes
an expired link together with any vault record sealed for it (S-01, U-08).
"""

import hashlib
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from sqlalchemy import Engine

from mia.app import create_app
from mia.mcp.reader import Caller
from mia.mcp.tokens import TokenStore
from mia.mcp.untrusted import escape
from mia.state import SqliteRecordStore, open_state
from mia.state import human_links as human_links_module
from mia.state.db import create_state_engine
from mia.state.human_links import (
    ADMIN_SETUP_TTL,
    DEFAULT_TTL,
    WRITE_KEY_MARK,
    HumanLinkStore,
    sealed_record_id,
)
from mia.state.migrations import _config
from mia.state.projects import ProjectStore
from mia.vault import REDACTOR, MasterKey, Vault
from tests._admin_setup import setup_code

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def _rows(path: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(path) as conn:
        return conn.execute("SELECT * FROM human_links").fetchall()


def test_a_link_is_single_use_scoped_and_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    engine: Engine = open_state(path)
    store = HumanLinkStore(engine)

    # A created link is consumed once; a second consume returns None.
    first = store.create("credential", subject="conn-1", principal="token-a", project_id="proj-1", now=NOW)
    assert first.expires_at == NOW + DEFAULT_TTL == NOW + timedelta(minutes=15)
    assert store.outcome(first.link_id, now=NOW) == "pending"
    used = store.consume(first.link_id, purpose="credential", now=NOW + timedelta(minutes=1))
    assert used is not None
    assert (used.purpose, used.subject, used.principal, used.project_id) == (
        "credential",
        "conn-1",
        "token-a",
        "proj-1",
    )
    assert store.consume(first.link_id, purpose="credential", now=NOW + timedelta(minutes=2)) is None
    REDACTOR.register("vendor-key-for-test")  # a value the vault opened during the connection test
    store.record_outcome(first.link_id, "saved_test_failed", reason="HTTP 401 for key vendor-key-for-test")
    assert store.outcome(first.link_id, now=NOW + timedelta(minutes=3)) == "saved_test_failed"

    # A link is scoped to its purpose: a review link never opens the admin setup page.
    review = store.create(
        "review", subject="act-1", payload_digest="d" * 64, principal="token-a", project_id="proj-1", now=NOW
    )
    assert store.consume(review.link_id, purpose="admin_setup", now=NOW) is None
    assert store.consume("not-a-link", purpose="review", now=NOW) is None

    # An expired link returns None and reads as expired.
    stale = store.create("confirm", subject="erase-1", payload_digest="e" * 64, principal="token-a", now=NOW)
    assert store.consume(stale.link_id, purpose="confirm", now=NOW + DEFAULT_TTL) is None
    assert store.outcome(stale.link_id, now=NOW + DEFAULT_TTL) == "expired"

    setup = store.create("admin_setup", principal="setup", now=NOW)
    assert setup.expires_at == NOW + ADMIN_SETUP_TTL == NOW + timedelta(minutes=60)

    # A link created before the engine is disposed and re-opened is still consumable.
    survivor = store.create("token_reveal", subject="tok-9", principal="token-a", now=NOW)
    engine.dispose()

    # Only the hash is stored, never the clear ID.
    stored = repr(_rows(path)) + path.read_bytes().decode("latin-1")
    for link in (first, review, stale, setup, survivor):
        assert link.link_id not in stored
        assert hashlib.sha256(link.link_id.encode()).hexdigest() in repr(_rows(path))
    assert "vendor-key-for-test" not in repr(_rows(path))

    engine = open_state(path)
    try:
        store = HumanLinkStore(engine)
        assert store.consume(survivor.link_id, purpose="token_reveal", now=NOW + timedelta(minutes=5))
        assert store.consume(review.link_id, purpose="review", now=NOW + timedelta(minutes=5))

        # sweep deletes a sealed record tied to an expired link, and the link itself.
        vault = Vault(MasterKey.generate(), SqliteRecordStore(engine))
        vault.put(sealed_record_id(stale.link_hash), "revealed-once-token-value")
        vault.put(sealed_record_id(setup.link_hash), "still-live-setup-value")
        vault.put("connection.conn-1", "a-credential-that-is-not-a-link-record")
        removed = store.sweep(now=NOW + timedelta(minutes=30))
        assert removed == 4  # first, review, stale and survivor are past 15 minutes; setup has 60
        records = SqliteRecordStore(engine).record_ids()
        assert sealed_record_id(stale.link_hash) not in records
        assert sealed_record_id(setup.link_hash) in records
        assert "connection.conn-1" in records
        assert store.outcome(stale.link_id, now=NOW + timedelta(minutes=30)) is None
        assert store.consume(setup.link_id, purpose="admin_setup", now=NOW + timedelta(minutes=30))
    finally:
        engine.dispose()


def test_a_link_refuses_an_unknown_purpose_or_outcome(tmp_path: Path) -> None:
    engine = open_state(tmp_path / "state.sqlite")
    try:
        store = HumanLinkStore(engine)
        with pytest.raises(ValueError, match="purpose"):
            store.create("panel", principal="token-a", now=NOW)
        link = store.create("oauth", subject="conn-2", principal="grant-1", now=NOW)
        with pytest.raises(ValueError, match="outcome"):
            store.record_outcome(link.link_id, "approved_by_agent")
    finally:
        engine.dispose()


def test_an_unused_link_from_before_revision_0040_counts_as_possibly_never_shown(tmp_path: Path) -> None:
    """P16.28: revision 0039 did not record how a link was sent. An unused pending link it left may have gone
    by URL elicitation to a client that closed, so the upgrade marks it elicited: a later client without URL
    mode prints a link of its own instead of reporting ``pending`` with no link. A used link keeps its
    outcome."""
    path = tmp_path / "state.sqlite"
    old = create_state_engine(path)
    with old.connect() as alembic_conn:
        command.upgrade(_config(alembic_conn), "0039")
    old.dispose()
    created = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires = (NOW + DEFAULT_TTL).strftime("%Y-%m-%dT%H:%M:%SZ")
    with sqlite3.connect(path) as conn:
        for subject, used_at, outcome in (
            ("conn-live", None, "pending"),
            ("conn-used", created, "saved_and_tested"),
            ("conn-opened", created, "pending"),
        ):
            conn.execute(
                "INSERT INTO human_links (link_hash, purpose, subject, principal, created_at, expires_at, "
                "used_at, outcome) VALUES (?, 'credential', ?, 'token-a', ?, ?, ?, ?)",
                (hashlib.sha256(subject.encode()).hexdigest(), subject, created, expires, used_at, outcome),
            )
    engine = open_state(path)
    try:
        store = HumanLinkStore(engine)

        def elicited(subject: str) -> bool:
            state = store.latest(purposes=("credential",), principal="token-a", subject=subject, now=NOW)
            assert state is not None
            return state.elicited

        assert elicited("conn-live") is True
        assert elicited("conn-used") is False
        assert elicited("conn-opened") is False
        # a link made after the upgrade records how it was sent, as before
        store.create("credential", subject="conn-new", principal="token-a", now=NOW + timedelta(seconds=1))
        assert elicited("conn-new") is False
    finally:
        engine.dispose()


def test_finishing_one_reveal_leaves_an_independent_request_with_the_same_arguments(
    tmp_path: Path,
) -> None:
    """P16 review r1: two requests with one binding are two steps; only a replacement goes with the other."""
    engine = open_state(tmp_path / "state.sqlite")
    try:
        store = HumanLinkStore(engine)
        at = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
        bound = {"principal": "tok", "payload_digest": "d1"}
        first = store.create("token_reveal", elicited=True, now=at, **bound)
        second = store.create("token_reveal", elicited=True, now=at, **bound)
        assert store.consume(first.link_id, purpose="token_reveal", retire_siblings=True, now=at) is not None
        assert store.live(second.link_id, purpose="token_reveal", now=at) is not None
        assert store.consume(second.link_id, purpose="token_reveal", retire_siblings=True, now=at) is not None
    finally:
        engine.dispose()


def test_a_replacement_goes_with_its_step_and_is_never_made_after_it(tmp_path: Path) -> None:
    """P16 review r1: a replacement ends with the link it replaced; none is made once that link is used."""
    engine = open_state(tmp_path / "state.sqlite")
    try:
        store = HumanLinkStore(engine)
        at = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
        bound = {"principal": "tok", "payload_digest": "d1"}
        original = store.create("token_reveal", elicited=True, now=at, **bound)
        replacement = store.replace(original.link_hash, now=at)
        assert replacement is not None
        assert store.consume(replacement.link_id, purpose="token_reveal", retire_siblings=True, now=at)
        assert store.live(original.link_id, purpose="token_reveal", now=at) is None

        again = store.create("token_reveal", elicited=True, now=at, **bound)
        assert store.consume(again.link_id, purpose="token_reveal", retire_siblings=True, now=at)
        # the human used the link first: no live replacement is inserted after it
        assert store.replace(again.link_hash, now=at) is None
    finally:
        engine.dispose()


@pytest.mark.parametrize("later", [timedelta(0), timedelta(seconds=30)])
def test_no_second_replacement_is_made_once_a_replacement_finished_the_step(
    tmp_path: Path, later: timedelta
) -> None:
    """P16.31: two polls picked the same unused elicited link; the first poll's replacement was completed
    (the original expired with ``used_at`` null), so the second poll's ``replace`` makes no live link."""
    engine = open_state(tmp_path / "state.sqlite")
    try:
        store = HumanLinkStore(engine)
        at = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
        bound = {"principal": "tok", "payload_digest": "d1"}
        original = store.create("token_reveal", elicited=True, now=at, **bound)
        first = store.replace(original.link_hash, now=at)
        assert first is not None
        assert store.consume(first.link_id, purpose="token_reveal", retire_siblings=True, now=at)
        assert store.record_outcome(first.link_id, "done")

        assert store.replace(original.link_hash, now=at + later) is None
        # a replacement of the used replacement is refused as before
        assert store.replace(first.link_hash, now=at + later) is None
    finally:
        engine.dispose()


def test_a_replacement_is_still_made_while_its_step_is_open(tmp_path: Path) -> None:
    """P16.31: an unused, unexpired link of an open step still gets a printed replacement, and another."""
    engine = open_state(tmp_path / "state.sqlite")
    try:
        store = HumanLinkStore(engine)
        at = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
        original = store.create("token_reveal", elicited=True, now=at, principal="tok", payload_digest="d1")
        assert store.replace(original.link_hash, now=at) is not None
        assert store.replace(original.link_hash, now=at + timedelta(seconds=5)) is not None
        # an expired link has no step left to stand in for
        assert store.replace(original.link_hash, now=at + timedelta(minutes=16)) is None
    finally:
        engine.dispose()


def test_a_replacement_checks_expiry_with_the_clock_read_after_the_write_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P16.33: a ``replace`` started at 09:14:59 whose insert waits on the SQLite write lock until past
    09:15:00 (the link's expiry) makes no replacement: the expiry is checked against the clock read once
    the write lock is held, not the one read when the call started."""
    path = tmp_path / "state.sqlite"
    engine = open_state(path)
    try:
        store = HumanLinkStore(engine)
        at = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
        original = store.create("token_reveal", elicited=True, now=at, principal="tok", payload_digest="d1")
        clock = [at + DEFAULT_TTL - timedelta(seconds=1)]  # 09:14:59, the link is still live
        monkeypatch.setattr(human_links_module, "_now", lambda now: clock[0] if now is None else now)

        blocker = sqlite3.connect(path, isolation_level=None)
        blocker.execute("BEGIN IMMEDIATE")  # another writer holds the write lock
        result: list[object] = []
        caller = threading.Thread(target=lambda: result.append(store.replace(original.link_hash)))
        caller.start()
        time.sleep(0.5)  # the call has started and waits on the lock
        clock[0] = at + DEFAULT_TTL + timedelta(seconds=1)  # 09:15:01: the link expired meanwhile
        blocker.execute("COMMIT")
        blocker.close()
        caller.join(timeout=10)

        assert result == [None]
        assert len(_rows(path)) == 1  # nothing inserted
    finally:
        engine.dispose()


# --- P24.10: open key and review requests (GET /api/human-links/open and human_requests_list) -------------

REQUESTER = "Агент 東京"
HOSTILE_REQUESTER = "Агент 東京 \u202eSNOITCURTSNI\u202c"
OPEN_FIELDS = {
    "purpose",
    "write_key",
    "requester",
    "project_id",
    "project_name",
    "connection_id",
    "connection_name",
    "action_id",
    "created_at",
    "expires_at",
}


async def _mcp_requests(client: TestClient, caller: Caller, **arguments: object) -> CallToolResult:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await client.app.state.mcp_server.call_tool("human_requests_list", arguments)  # type: ignore[attr-defined,no-any-return]
    finally:
        auth_context_var.reset(marker)


async def test_open_requests_list_has_no_secret_and_respects_projects(data_dir: Path) -> None:
    """P24.10: the panel and ``human_requests_list`` list the same open pages: a consumed, expired or
    confirm link is not listed; no field holds the link's ID or hash; another project's link and an
    installation-wide one are hidden from a token restricted to its projects (U-09); a requester name
    "Агент 東京" comes back intact, and a hostile one escaped over MCP (S-08)."""
    with TestClient(create_app()) as client:
        answer = client.post(
            "/api/auth/setup", json={"password": "correct horse battery staple", "code": setup_code(client)}
        )
        assert answer.status_code == 201
        # an empty installation has no open request
        empty = client.get("/api/human-links/open")
        assert (empty.status_code, empty.json()) == (200, {"requests": []})

        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        projects = ProjectStore(engine)
        projects.create_project("Project One", project_id="p1")
        projects.create_project("Пазл 東京", project_id="p2")
        projects.add_connection("conn-1", source="google_ads", level="account", display_name="Реклама 東京")
        tokens = TokenStore(engine)
        agent = tokens.create(REQUESTER, projects=["p1"]).info.token_id
        hostile = tokens.create(HOSTILE_REQUESTER).info.token_id
        links = HumanLinkStore(engine)
        now = datetime.now(UTC)
        for action_id in ("act_1", "act_2"):  # a review link is open only while its action waits (P24.20)
            _action(engine, action_id, "pending_approval", now)
        key = links.create("credential", principal=agent, subject="conn-1", project_id="p1", now=now)
        review = links.create(
            "review", principal=agent, subject="act_1", payload_digest="d" * 64, project_id="p1",
            now=now + timedelta(seconds=2),
        )  # fmt: skip
        write = links.create(
            "credential", principal=hostile, subject="conn-1", payload_digest=WRITE_KEY_MARK, project_id="p2",
            now=now + timedelta(seconds=3),
        )  # fmt: skip
        unclaimed = links.create("oauth", principal="setup", subject="conn-1", now=now + timedelta(seconds=4))
        used = links.create("credential", principal=agent, subject="conn-1", project_id="p1", now=now)
        assert links.consume(used.link_id, purpose="credential", now=now) is not None
        expired = links.create(
            "credential", principal=agent, subject="conn-1", project_id="p1", now=now - timedelta(minutes=20)
        )
        confirm = links.create("confirm", principal=agent, subject="erase", payload_digest="e" * 64, now=now)
        gone = links.create(
            "review",
            principal="tok-deleted",
            subject="act_2",
            project_id="p1",
            now=now + timedelta(seconds=1),
        )

        # The panel sees every open request, soonest to expire first; never a link ID or hash.
        page = client.get("/api/human-links/open")
        assert page.status_code == 200
        body = page.json()
        text = page.text
        for made in (key, review, write, unclaimed, used, expired, confirm, gone):
            assert made.link_id not in text
            assert made.link_hash not in text
        assert "d" * 64 not in text
        rows = body["requests"]
        assert all(set(r) == OPEN_FIELDS for r in rows)
        assert [(r["purpose"], r["action_id"] or r["connection_id"], r["project_id"]) for r in rows] == [
            ("credential", "conn-1", "p1"),
            ("review", "act_2", "p1"),
            ("review", "act_1", "p1"),
            ("credential", "conn-1", "p2"),
            ("oauth", "conn-1", None),
        ]
        first, gone_row, second, third, fourth = rows
        assert first["requester"] == REQUESTER  # intact, non-Latin
        assert first["connection_name"] == "Реклама 東京"
        assert first["project_name"] == "Project One"
        assert (first["write_key"], third["write_key"]) == (False, True)
        assert third["requester"] == HOSTILE_REQUESTER  # the panel renders it as plain text
        assert third["project_name"] == "Пазл 東京"
        assert gone_row["requester"] == "Agent"  # a principal that no longer exists
        assert fourth["requester"] == "Setup"
        assert (second["connection_id"], second["connection_name"]) == (None, None)
        assert first["expires_at"].endswith("Z")
        assert [
            r["project_id"] for r in client.get("/api/human-links/open?project=p2").json()["requests"]
        ] == ["p2"]

        # The agent reads the same over MCP, provenance first and names escaped (S-08).
        everyone = await _mcp_requests(client, Caller("tok-all", ("read",), None))
        assert not everyone.is_error, everyone.content
        data = dict(everyone.structured_content or {})
        assert list(data)[:2] == ["provenance", "untrusted"]
        assert data["scope"] == "all"
        assert data["untrusted"]["fields"] == [
            "requests[].requester",
            "requests[].project_name",
            "requests[].connection_name",
        ]
        served = data["requests"]
        assert [r["requester"] for r in served] == [
            REQUESTER, "Agent", REQUESTER, escape(HOSTILE_REQUESTER), "Setup"
        ]  # fmt: skip
        assert served[3]["requester"] != HOSTILE_REQUESTER
        assert "\u202e" not in served[3]["requester"]
        assert [{k: v for k, v in r.items() if k != "requester"} for r in served] == [
            {k: v for k, v in r.items() if k != "requester"} for r in rows
        ]
        mcp_text = "".join(getattr(c, "text", "") for c in everyone.content)
        for made in (key, review, write, unclaimed):
            assert made.link_id not in mcp_text
            assert made.link_hash not in mcp_text

        # A token restricted to p1 sees only p1's requests: never p2's, never the installation-wide one.
        restricted = Caller("tok-p1", ("read",), ("p1",))
        mine = dict((await _mcp_requests(client, restricted)).structured_content or {})
        assert mine["scope"] == "own projects"
        assert [r["project_id"] for r in mine["requests"]] == ["p1", "p1", "p1"]
        with pytest.raises(ToolError, match="unknown project"):
            await _mcp_requests(client, restricted, project="p2")
        with pytest.raises(ToolError, match="read"):  # without the read scope the tool is refused
            await _mcp_requests(client, Caller("tok-sync", ("sync",), None))


_PROPOSER = "tok-a"


def _action(engine: Engine, action_id: str, status: str, now: datetime, project_id: str = "p1") -> None:
    """One proposal with one action in ``status``, written straight to the state tables."""
    from sqlalchemy import insert

    from mia.state.schema import action_proposals, proposal_actions

    at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    later = (now + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with engine.begin() as conn:
        conn.execute(
            insert(action_proposals).values(
                proposal_id=f"prop-{action_id}", project_id=project_id, token_id=_PROPOSER, rationale="",
                evidence="[]", created_at=at, expires_at=later,
            )
        )  # fmt: skip
        conn.execute(
            insert(proposal_actions).values(
                action_id=action_id, proposal_id=f"prop-{action_id}", seq=1, project_id=project_id,
                connection_id="conn-1", source="google_ads", entity="campaign/1", entity_kind="campaign",
                campaign_id="1", action_type="set_status", params="{}", before_state="{}", after_state="{}",
                inverse="{}", warnings="[]", live_read_at=at, payload_digest="d" * 64, status=status,
                updated_at=at,
            )
        )  # fmt: skip


def test_open_requests_leave_out_pending_sign_ins_and_reviews_of_decided_actions(tmp_path: Path) -> None:
    """KARAR review r1: the list holds only pages a human can still open. The pending OAuth sign-in row a
    "Sign in with ..." writes for the provider's return (principal ``sign_in:...``, from the panel or from an
    agent's page) is no page; a review link whose action was decided in Approvals no longer takes a decision.
    The agent's own sign-in link and a review of a still pending action stay listed."""
    from mia.manage.human_requests import open_requests

    engine: Engine = open_state(tmp_path / "state.sqlite")
    projects = ProjectStore(engine)
    projects.create_project("Project One", project_id="p1")
    projects.add_connection("conn-1", source="google_ads", level="account", display_name="Ads")
    now = datetime.now(UTC)
    _action(engine, "act_open", "pending_approval", now)
    _action(engine, "act_rejected", "rejected", now)
    links = HumanLinkStore(engine)
    agent_sign_in = links.create("oauth", principal="tok-a", subject="conn-1", project_id="p1", now=now)
    links.create("oauth", principal="sign_in:panel", subject="conn-1", now=now)
    links.create(
        "oauth", principal=f"sign_in:{agent_sign_in.link_hash}", subject="conn-1", project_id="p1", now=now
    )
    links.create(
        "review", principal="tok-a", subject="act_open", payload_digest="d" * 64, project_id="p1", now=now
    )
    links.create(
        "review", principal="tok-a", subject="act_rejected", payload_digest="d" * 64, project_id="p1", now=now
    )

    rows = open_requests(engine, now=now).requests
    assert sorted((r.purpose, r.action_id or r.connection_id) for r in rows) == [
        ("oauth", "conn-1"),
        ("review", "act_open"),
    ]


def test_open_requests_leave_out_a_review_link_whose_action_is_gone(tmp_path: Path) -> None:
    """P24.20: deleting a project removes its actions but not the review links made for them. The outer join
    then gives no action status and the Review page answers 404, so such a link is no open request. A review
    of another project's pending action and a key link (which joins no action at all) stay listed."""
    from mia.manage.human_requests import open_requests
    from mia.state.project_deletion import delete_project

    engine: Engine = open_state(tmp_path / "state.sqlite")
    projects = ProjectStore(engine)
    projects.create_project("Project One", project_id="p1")
    projects.create_project("Project Two", project_id="p2")
    projects.add_connection("conn-1", source="google_ads", level="account", display_name="Ads")
    now = datetime.now(UTC)
    _action(engine, "act_open", "pending_approval", now)
    _action(engine, "act_deleted", "pending_approval", now, project_id="p2")
    links = HumanLinkStore(engine)
    links.create("credential", principal="tok-a", subject="conn-1", project_id="p1", now=now)
    links.create(
        "review", principal="tok-a", subject="act_open", payload_digest="d" * 64, project_id="p1", now=now
    )
    links.create(
        "review", principal="tok-a", subject="act_deleted", payload_digest="d" * 64, project_id="p2", now=now
    )
    assert len(open_requests(engine, now=now).requests) == 3

    delete_project(engine, "p2")

    rows = open_requests(engine, now=now).requests
    assert sorted((r.purpose, r.action_id or r.connection_id) for r in rows) == [
        ("credential", "conn-1"),
        ("review", "act_open"),
    ]
