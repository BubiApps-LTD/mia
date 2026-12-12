# SPDX-License-Identifier: AGPL-3.0-only

"""P18.16: the panel API of project memory under ``/api/projects/{id}/memory``, on the same ``MemoryService``
as the memory tools.

On the demo site (Puzzle Pals holds ``overview``, ``ads``, ``campaign-naming`` and a runlog):

- every route needs a session (401 without one) and CSRF on the state-changing ones;
- the reads give the brief, the index and the usage, a note with its linked notes, search hits and the
  revisions with their diffs; an unknown project or another project's slug is 404 (U-09);
- the owner writes, edits, logs, archives, restores, reverts and deletes (archived notes only, applied at
  once); every write is authored ``owner`` with the panel session ID and is born confirmed;
- each refusal (budget, screen, conflict, duplicate, link, edit) is the one the memory tools give for the same
  write, named by its code, and changes nothing.
"""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine, func, select, text

from mia.app import create_app
from mia.demo.generator import write_demo
from mia.mcp.reader import Caller
from mia.memory.store import MemoryNotFoundError, MemoryStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.projects import ProjectStore
from mia.state.schema import memory_proposals, memory_revisions

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
PUZZLE = "prj-puzzle-pals"
OTHER = "prj-habit-harbor"
BASE = f"/api/projects/{PUZZLE}/memory"
WRITER = Caller("tok-notes", ("read", "memory"), (PUZZLE,))
BODY = "# ASO keywords\n\n- Daily puzzle and brain break lead the list.\n- See [[ads]] for paid search.\n"
TOPIC: dict[str, Any] = {
    "kind": "topic",
    "title": "ASO keywords",
    "summary": "Which store search keywords Puzzle Pals targets and why",
    "body": BODY,
}


@pytest.fixture
def site(data_dir: Path, tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")) as client:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
        write_demo(data_dir, ProjectStore(_engine(client)), start=date(2025, 10, 1), months=1)
        yield client


def _engine(client: TestClient) -> Engine:
    return client.app.state.state_engine  # type: ignore[attr-defined,no-any-return]


def _store(client: TestClient) -> MemoryStore:
    return MemoryStore(_engine(client))


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _send(client: TestClient, method: str, path: str, body: object | None = None, **params: Any) -> Any:
    return client.request(method, path, json=body, params=params or None, headers=_csrf(client))


def _ok(client: TestClient, method: str, path: str, body: object | None = None, **params: Any) -> Any:
    response = _send(client, method, path, body, **params)
    assert response.status_code in (200, 201), response.text
    return response.json()


def _session_id(client: TestClient) -> str:
    sessions = client.get("/api/auth/sessions").json()
    return str(next(s["session_id"] for s in sessions if s["current"]))


def _snapshot(client: TestClient) -> tuple[Any, ...]:
    store = _store(client)
    notes = store.list(PUZZLE, include_archived=True)
    revisions = sum(len(store.history(PUZZLE, n.slug)) for n in notes)
    return tuple(notes), revisions, tuple(store.pending_proposals(PUZZLE))


async def _tool_refusal(client: TestClient, name: str, args: dict[str, Any]) -> str:
    marker = auth_context_var.set(AuthenticatedUser(WRITER.access_token()))
    try:
        with pytest.raises(ToolError) as refused:
            await client.app.state.mcp_server.call_tool(name, args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)
    return str(refused.value)


def _code_of(message: str) -> str:
    return message.split(":", 1)[0].strip()


ROUTES: tuple[tuple[str, str], ...] = (
    ("GET", BASE),
    ("GET", f"{BASE}/notes/ads"),
    ("GET", f"{BASE}/search?q=ads"),
    ("GET", f"{BASE}/notes/ads/revisions"),
    ("PUT", f"{BASE}/notes/aso-keywords"),
    ("POST", f"{BASE}/notes/ads/edit"),
    ("POST", f"{BASE}/runlog"),
    ("POST", f"{BASE}/notes/ads/archive"),
    ("POST", f"{BASE}/notes/ads/restore"),
    ("POST", f"{BASE}/notes/ads/revert"),
    ("DELETE", f"{BASE}/notes/ads?base_revision=1"),
)


def test_every_memory_route_needs_a_session(site: TestClient) -> None:
    before = _snapshot(site)
    cookies = dict(site.cookies)
    site.cookies.clear()
    for method, path in ROUTES:
        assert site.request(method, path, json={}).status_code == 401, (method, path)
    site.cookies.update(cookies)
    for method, path in ROUTES:  # a session without the CSRF token changes nothing
        if method != "GET":
            assert site.request(method, path, json={}).status_code == 403, (method, path)
    assert _snapshot(site) == before


def test_the_reads_give_the_brief_index_notes_search_and_revisions(site: TestClient) -> None:
    overview = _ok(site, "GET", BASE)
    assert overview["provenance"].startswith("provenance: ")
    assert overview["project_id"] == PUZZLE
    assert "Puzzle Pals" in overview["brief"]
    assert [n["slug"] for n in overview["notes"]] == ["overview", "ads", "campaign-naming", "runlog"]
    assert overview["archived"] == []
    assert "unconfirmed" in overview["notes"][0]["flags"]
    # P19.01: each index row names who wrote its current revision (the Memory tab's author mark)
    assert {(n["author_kind"], n["client_name"]) for n in overview["notes"]} == {("system", "MIA demo")}
    usage = overview["usage"]
    assert usage["notes"] == 4
    assert usage["note_limit"] == 30
    assert usage["bytes_limit"] == 80_000
    assert usage["bytes_used"] == sum(n["body_bytes"] for n in overview["notes"])
    assert usage["pending_review"] == 0

    read = _ok(site, "GET", f"{BASE}/notes/ads", follow_links=1)
    assert [(n["slug"], n["linked_from"]) for n in read["notes"]] == [
        ("ads", None),
        ("campaign-naming", "ads"),
    ]
    ads = read["notes"][0]
    assert ads["body"] == _store(site).get(PUZZLE, "ads").body  # raw Markdown for the panel's renderer
    assert ads["revision"] == 1
    assert ads["confirmed"] is False
    assert ads["author_kind"] == "system"
    assert ads["backlinks"] == ["overview", "runlog"]  # the runlog entry links [[ads]]
    assert [n["slug"] for n in _ok(site, "GET", f"{BASE}/notes/ads")["notes"]] == ["ads"]

    found = _ok(site, "GET", f"{BASE}/search", q="naming")
    assert found["hits"][0]["slug"] == "campaign-naming"
    assert "naming" in found["hits"][0]["line"].lower()
    assert _send(site, "GET", f"{BASE}/search", q="  ").status_code == 422
    assert _ok(site, "GET", f"{BASE}/search", q='"OR NEAR(*')["hits"] == []  # data, never FTS syntax

    _ok(site, "POST", f"{BASE}/runlog", {"text": "checked the naming scheme", "refs": ["campaign-naming"]})
    history = _ok(site, "GET", f"{BASE}/notes/runlog/revisions")
    assert history["current_revision"] == 4  # three seeded entries, then this one
    assert [r["revision"] for r in history["revisions"]] == [4, 3, 2, 1]
    newest = history["revisions"][0]
    assert newest["author_kind"] == "owner"
    assert "+- " in newest["diff"]
    assert "checked the naming scheme" in newest["diff"]


def test_unknown_project_and_another_projects_slug_are_not_found(site: TestClient) -> None:
    assert _send(site, "GET", "/api/projects/prj-nope/memory").status_code == 404
    assert _send(site, "PUT", "/api/projects/prj-nope/memory/notes/aso-keywords", TOPIC).status_code == 404
    assert _send(site, "GET", "/api/projects/portfolio/memory").status_code == 404
    other = _ok(site, "GET", f"/api/projects/{OTHER}/memory")
    assert other["notes"] == []
    assert _send(site, "GET", f"/api/projects/{OTHER}/memory/notes/ads").status_code == 404
    refused = _send(site, "GET", f"/api/projects/{OTHER}/memory/notes/ads/revisions")
    assert refused.status_code == 404
    assert refused.json()["detail"]["code"] == "memory_not_found"


def test_the_owner_writes_every_operation_born_confirmed(site: TestClient) -> None:
    session = _session_id(site)
    created = _ok(site, "PUT", f"{BASE}/notes/aso-keywords", {**TOPIC, "reason": "listed the keywords"})
    assert created["action"] == "create"
    note = created["note"]
    assert (note["revision"], note["confirmed"], note["author_kind"], note["links"]) == (
        1,
        True,
        "owner",
        ["ads"],
    )
    assert created["provenance"].startswith("provenance: ")
    revision = _store(site).history(PUZZLE, "aso-keywords")[0]
    assert (revision.author_kind, revision.actor, revision.reason) == (
        "owner",
        session,
        "listed the keywords",
    )
    assert _store(site).get(PUZZLE, "aso-keywords").confirmed_revision == 1

    replaced = _ok(
        site,
        "PUT",
        f"{BASE}/notes/aso-keywords",
        {**TOPIC, "body": BODY + "- Calm puzzles.\n", "base_revision": 1},
    )
    assert (replaced["action"], replaced["note"]["revision"]) == ("update", 2)

    edited = _ok(
        site,
        "POST",
        f"{BASE}/notes/aso-keywords/edit",
        {"old_text": "brain break", "new_text": "brain teaser", "base_revision": 2},
    )
    assert (edited["note"]["revision"], edited["note"]["confirmed"]) == (3, True)
    assert "brain teaser" in edited["note"]["body"]

    logged = _ok(
        site, "POST", f"{BASE}/runlog", {"text": "listed the ASO keywords", "refs": ["aso-keywords"]}
    )
    assert logged["note"]["slug"] == "runlog"
    assert (
        _store(site)
        .get(PUZZLE, "runlog")
        .body.rstrip("\n")
        .endswith(": listed the ASO keywords [[aso-keywords]]")
    )

    archived = _ok(site, "POST", f"{BASE}/notes/aso-keywords/archive", {"base_revision": 3})
    assert (archived["note"]["status"], archived["note"]["revision"]) == ("archived", 4)
    archived_rows = _ok(site, "GET", BASE)["archived"]
    assert [(n["slug"], n["author_kind"], n["client_name"]) for n in archived_rows] == [
        ("aso-keywords", "owner", None)
    ]
    restored = _ok(site, "POST", f"{BASE}/notes/aso-keywords/restore", {"base_revision": 4})
    assert (restored["note"]["status"], restored["note"]["revision"]) == ("active", 5)
    reverted = _ok(
        site,
        "POST",
        f"{BASE}/notes/aso-keywords/revert",
        {"revision": 1, "base_revision": 5, "reason": "back"},
    )
    assert (reverted["action"], reverted["note"]["revision"], reverted["note"]["body"]) == ("revert", 6, BODY)
    assert reverted["note"]["confirmed"] is True

    # a note an agent or the system wrote becomes confirmed when the owner edits it
    ads = _ok(
        site,
        "POST",
        f"{BASE}/notes/ads/edit",
        {"old_text": "Meta and", "new_text": "Meta Ads and", "base_revision": 1},
    )
    assert (ads["note"]["revision"], ads["note"]["confirmed"], ads["note"]["author_kind"]) == (
        2,
        True,
        "owner",
    )
    assert _store(site).pending_proposals(PUZZLE) == []


def test_the_owner_deletes_an_archived_note_at_once(site: TestClient) -> None:
    active = _send(site, "DELETE", f"{BASE}/notes/campaign-naming", base_revision=1)
    assert active.status_code == 409
    assert active.json()["detail"]["code"] == "memory_state"
    assert "archive it first" in active.json()["detail"]["message"]
    _ok(site, "POST", f"{BASE}/notes/campaign-naming/archive", {"base_revision": 1})
    note_id = _store(site).get(PUZZLE, "campaign-naming").note_id
    # an agent asked to delete it before: the owner's delete closes that held write
    with _engine(site).begin() as conn:
        conn.execute(
            memory_proposals.insert().values(
                proposal_id="mem-asked",
                project_id=PUZZLE,
                slug="campaign-naming",
                note_id=note_id,
                base_revision=2,
                action="delete",
                kind="topic",
                title="t",
                summary="s",
                body="b",
                status="archived",
                links="[]",
                author_kind="agent",
                actor="tok-notes",
                reason="outdated",
                sources='["conversation"]',
                created_at="2026-12-12T00:00:00+00:00",
                proposal_status="pending",
            )
        )
    stale = _send(site, "DELETE", f"{BASE}/notes/campaign-naming", base_revision=1)
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "memory_conflict"
    response = _send(site, "DELETE", f"{BASE}/notes/campaign-naming", base_revision=2)
    assert response.status_code == 204, response.text
    with pytest.raises(MemoryNotFoundError):
        _store(site).get(PUZZLE, "campaign-naming")
    with _engine(site).connect() as conn:
        assert (
            conn.execute(
                select(func.count())
                .select_from(memory_revisions)
                .where(memory_revisions.c.note_id == note_id)
            ).scalar()
            == 0
        )
        assert conn.execute(text("SELECT count(*) FROM memory_note_deletions")).scalar() == 0
        decided = conn.execute(
            select(memory_proposals.c.proposal_status, memory_proposals.c.decided_by).where(
                memory_proposals.c.proposal_id == "mem-asked"
            )
        ).one()
    assert decided == ("rejected", _session_id(site))
    hits = _ok(site, "GET", f"{BASE}/search", q="naming", include_archived=True)["hits"]
    assert "campaign-naming" not in [h["slug"] for h in hits]
    assert _send(site, "DELETE", f"{BASE}/notes/campaign-naming", base_revision=2).status_code == 404


async def test_refusals_are_the_ones_the_memory_tools_give(site: TestClient) -> None:
    before = _snapshot(site)
    agent = {**TOPIC, "project": PUZZLE, "slug": "aso-keywords", "reason": "r", "sources": ["conversation"]}
    cases: list[tuple[str, dict[str, Any], str, str, dict[str, Any]]] = [
        (  # budget
            "memory_write",
            {**agent, "body": "# ASO\n\n" + "- word\n" * 800},
            "PUT",
            "notes/aso-keywords",
            {**TOPIC, "body": "# ASO\n\n" + "- word\n" * 800},
        ),
        (  # screen
            "memory_write",
            {**agent, "body": "# ASO\n\n- Ask owner@puzzlepals.example.\n"},
            "PUT",
            "notes/aso-keywords",
            {**TOPIC, "body": "# ASO\n\n- Ask owner@puzzlepals.example.\n"},
        ),
        (  # link
            "memory_write",
            {**agent, "body": "# ASO\n\n- See [[revenu]].\n"},
            "PUT",
            "notes/aso-keywords",
            {**TOPIC, "body": "# ASO\n\n- See [[revenu]].\n"},
        ),
        (  # duplicate
            "memory_write",
            {
                **agent,
                "slug": "naming",
                "title": "Campaign naming",
                "summary": _store(site).get(PUZZLE, "campaign-naming").summary,
            },
            "PUT",
            "notes/naming",
            {
                **TOPIC,
                "title": "Campaign naming",
                "summary": _store(site).get(PUZZLE, "campaign-naming").summary,
            },
        ),
        (  # conflict
            "memory_edit",
            {
                "project": PUZZLE,
                "slug": "ads",
                "old_text": "Meta",
                "new_text": "Meta Ads",
                "base_revision": 7,
                "reason": "r",
            },
            "POST",
            "notes/ads/edit",
            {"old_text": "Meta", "new_text": "Meta Ads", "base_revision": 7},
        ),
        (  # edit: not unique
            "memory_edit",
            {
                "project": PUZZLE,
                "slug": "ads",
                "old_text": "campaign",
                "new_text": "c",
                "base_revision": 1,
                "reason": "r",
            },
            "POST",
            "notes/ads/edit",
            {"old_text": "campaign", "new_text": "c", "base_revision": 1},
        ),
        (  # state: restore an active note
            "memory_restore",
            {"project": PUZZLE, "slug": "ads", "base_revision": 1, "reason": "r"},
            "POST",
            "notes/ads/restore",
            {"base_revision": 1},
        ),
        (  # revert to a revision that does not exist
            "memory_revert",
            {"project": PUZZLE, "slug": "ads", "revision": 9, "base_revision": 1, "reason": "r"},
            "POST",
            "notes/ads/revert",
            {"revision": 9, "base_revision": 1},
        ),
        (  # runlog entry over its limit
            "memory_log",
            {"project": PUZZLE, "text": "x" * 295, "refs": []},
            "POST",
            "runlog",
            {"text": "x" * 295, "refs": []},
        ),
    ]
    expected = [
        "memory_budget",
        "memory_screen",
        "memory_link",
        "memory_duplicate",
        "memory_conflict",
        "memory_edit",
        "memory_state",
        "memory_not_found",
        "memory_budget",
    ]
    for (tool, args, method, path, body), code in zip(cases, expected, strict=True):
        by_tool = await _tool_refusal(site, tool, args)
        assert code in by_tool, (tool, by_tool)
        response = _send(site, method, f"{BASE}/{path}", body)
        assert response.status_code in (404, 409, 422), (path, response.text)
        detail = response.json()["detail"]
        assert detail["code"] == code, (path, detail)
        assert code in detail["message"] or code in ("memory_budget",), detail
        if code == "memory_screen":
            assert "owner@puzzlepals.example" not in response.text  # the match is never echoed
    assert _snapshot(site) == before
