# SPDX-License-Identifier: AGPL-3.0-only

"""P18.13: the memory write tools ``memory_write``, ``memory_edit``, ``memory_log``, ``memory_archive``,
``memory_restore``, ``memory_revert`` and ``memory_delete``.

On the demo site (the puzzle game holds ``overview``, ``ads``, ``campaign-naming`` and a runlog, all
unconfirmed):

- a ``read``-only token gets a scope error for every write tool; nothing else in MIA changes through them;
- a ``memory`` token writes, edits (a stale base is a conflict, an ``old_text`` found twice asks to make it
  unique), logs, archives, restores and reverts, each as a new revision through the ``MemoryService``
  pipeline; a refused write changes nothing; an agent write needs a source that is not another note;
- under ``REVIEW_POLICY = "confirmed_only"`` (the owner's P18.01 answer, M40 option 1, set by P19.04)
  editing, archiving or reverting a confirmed note or the ``decisions`` hub leaves it unchanged and stores a
  proposal (``pending_review`` with the panel link); ``memory_delete`` always does; under ``every_write`` (or
  the per-project setting) every write does; under ``none`` only ``memory_delete`` does;
- every call is audited in ``mcp_calls`` with the tool and the token ID.
"""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine, select, update

from mia.app import create_app
from mia.demo.generator import write_demo
from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES, REFUND_PROJECT_ID
from mia.mcp.reader import Caller
from mia.mcp.tools import FORBIDDEN_WORDS, TOOL_SCOPES, TOOLS, forbidden_tool_names
from mia.mcp.untrusted import NOTICE
from mia.memory import policy
from mia.memory.store import MemoryStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.projects import ProjectStore
from mia.state.schema import mcp_calls, memory_notes
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
PUZZLE = ADS_PROJECT_ID
WRITE_TOOLS = (
    "memory_write",
    "memory_edit",
    "memory_log",
    "memory_archive",
    "memory_restore",
    "memory_revert",
    "memory_delete",
    "memory_import",  # P19.07
)
WRITER = Caller("tok-notes", ("read", "memory"), (PUZZLE,))
READER = Caller("tok-reader", ("read",), (PUZZLE,))
EVERYTHING_BUT_MEMORY = Caller(
    "tok-admin", ("read", "sync", "propose", "configure", "secrets", "admin"), None
)
BODY = "# ASO keywords\n\n- Daily puzzle and brain break lead the list.\n- See [[ads]] for paid search.\n"
TOPIC: dict[str, Any] = {
    "project": PUZZLE,
    "slug": "aso-keywords",
    "kind": "topic",
    "title": "ASO keywords",
    "summary": f"Which store search keywords {PROJECT_NAMES[0]} targets and why",
    "body": BODY,
    "reason": "the owner listed the store keywords",
    "sources": ["conversation"],
}


async def _call(client: TestClient, caller: Caller, name: str, args: dict[str, Any]) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await client.app.state.mcp_server.call_tool(name, args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


async def _data(client: TestClient, caller: Caller, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await _call(client, caller, name, args)
    assert not result.is_error, result.content
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    tool = next(t for t in await server.list_tools() if t.name == name)
    data = dict(result.structured_content)
    Draft202012Validator(tool.model_dump(mode="json", by_alias=True)["outputSchema"]).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"], name  # U-03 first, S-08 marked
    assert data["untrusted"]["notice"] == NOTICE
    text = "".join(c.text for c in result.content)
    assert text.split("\n", 1)[0] == data["provenance"], name
    assert data["provenance"].startswith("provenance: "), name
    return data


async def _refusal(client: TestClient, caller: Caller, name: str, args: dict[str, Any]) -> str:
    with pytest.raises(ToolError) as refused:
        await _call(client, caller, name, args)
    return str(refused.value)


@pytest.fixture
def site(data_dir: Path, tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        write_demo(data_dir, ProjectStore(_engine(client)), end=date(2025, 10, 31), months=1)
        yield client


def _engine(client: TestClient) -> Engine:
    return client.app.state.state_engine  # type: ignore[attr-defined,no-any-return]


def _store(client: TestClient) -> MemoryStore:
    return MemoryStore(_engine(client))


def _confirm(client: TestClient, slug: str) -> None:
    """What the owner's confirm (P19.04) records: the current revision is the confirmed one."""
    with _engine(client).begin() as conn:
        conn.execute(
            update(memory_notes)
            .where(memory_notes.c.project_id == PUZZLE, memory_notes.c.slug == slug)
            .values(confirmed_revision=memory_notes.c.current_revision)
        )


def _snapshot(client: TestClient) -> tuple[Any, ...]:
    store = _store(client)
    notes = store.list(PUZZLE, include_archived=True)
    revisions = sum(len(store.history(PUZZLE, n.slug)) for n in notes)
    return tuple(notes), revisions, tuple(store.pending_proposals(PUZZLE))


async def test_the_write_tools_are_registered_with_the_memory_scope(site: TestClient) -> None:
    server = site.app.state.mcp_server  # type: ignore[attr-defined]
    listed = {t.name: t for t in await server.list_tools()}
    assert forbidden_tool_names(list(WRITE_TOOLS)) == []
    for name in WRITE_TOOLS:
        assert name in TOOLS
        assert TOOL_SCOPES[name] == "memory"
        tool = listed[name]
        hints = tool.annotations
        assert hints is not None
        assert hints.read_only_hint is False
        assert hints.idempotent_hint is False
        assert hints.open_world_hint is False
        assert hints.destructive_hint is (name == "memory_delete")
        assert "project" in tool.input_schema["required"]  # U-09
        assert not {w.strip(".,:;()'").lower() for w in (tool.description or "").split()} & FORBIDDEN_WORDS


async def test_a_token_without_memory_gets_a_scope_error_for_every_write_tool(site: TestClient) -> None:
    before = _snapshot(site)
    args: dict[str, dict[str, Any]] = {
        "memory_write": TOPIC,
        "memory_edit": {
            "project": PUZZLE,
            "slug": "ads",
            "old_text": "Meta",
            "new_text": "Meta Ads",
            "base_revision": 1,
            "reason": "r",
        },
        "memory_log": {"project": PUZZLE, "text": "noted the keywords", "refs": []},
        "memory_archive": {"project": PUZZLE, "slug": "ads", "base_revision": 1, "reason": "r"},
        "memory_restore": {"project": PUZZLE, "slug": "ads", "base_revision": 1, "reason": "r"},
        "memory_revert": {"project": PUZZLE, "slug": "ads", "revision": 1, "base_revision": 1, "reason": "r"},
        "memory_delete": {"project": PUZZLE, "slug": "ads", "base_revision": 1, "reason": "r"},
        "memory_import": {
            "project": PUZZLE,
            "files": [{"path": "a.md", "content": "# A\n"}],
            "dry_run": False,
        },
    }
    assert set(args) == set(WRITE_TOOLS)
    for caller in (READER, EVERYTHING_BUT_MEMORY):
        for name in WRITE_TOOLS:
            refused = await _refusal(site, caller, name, args[name])
            assert f"this token has no memory scope; {name} needs memory" in refused, name
    assert _snapshot(site) == before


async def test_a_memory_token_writes_edits_logs_archives_restores_and_reverts(site: TestClient) -> None:
    created = await _data(site, WRITER, "memory_write", TOPIC)
    assert created["outcome"] == "written"
    assert created["action"] == "create"
    assert created["revision"] == 1
    assert created["proposal_id"] is None
    note = _store(site).get(PUZZLE, "aso-keywords")
    assert note.links == ("ads",)
    revision = _store(site).history(PUZZLE, "aso-keywords")[0]
    assert (revision.author_kind, revision.actor, revision.reason) == (
        "agent",
        "tok-notes",
        "the owner listed the store keywords",
    )
    assert revision.sources == ("conversation",)

    # full replace with base_revision
    replaced = await _data(
        site,
        WRITER,
        "memory_write",
        {**TOPIC, "body": BODY + "- Calm puzzles too.\n", "base_revision": 1},
    )
    assert (replaced["action"], replaced["revision"]) == ("update", 2)

    edit = {
        "project": PUZZLE,
        "slug": "aso-keywords",
        "old_text": "brain break",
        "new_text": "brain teaser",
        "base_revision": 1,
        "reason": "the owner corrected a keyword",
    }
    stale = await _refusal(site, WRITER, "memory_edit", edit)
    assert "memory_conflict" in stale
    assert "revision 2" in stale

    twice = await _refusal(site, WRITER, "memory_edit", {**edit, "old_text": "puzzle", "base_revision": 2})
    assert "occurs 2 times" in twice
    assert "make it unique" in twice
    missing = await _refusal(
        site, WRITER, "memory_edit", {**edit, "old_text": "crossword", "base_revision": 2}
    )
    assert "does not occur" in missing

    edited = await _data(site, WRITER, "memory_edit", {**edit, "base_revision": 2})
    assert (edited["action"], edited["revision"]) == ("update", 3)
    assert "brain teaser" in _store(site).get(PUZZLE, "aso-keywords").body

    logged = await _data(
        site,
        WRITER,
        "memory_log",
        {"project": PUZZLE, "text": "listed the ASO keywords", "refs": ["aso-keywords"]},
    )
    assert (logged["slug"], logged["outcome"]) == ("runlog", "written")
    assert (
        _store(site)
        .get(PUZZLE, "runlog")
        .body.rstrip("\n")
        .endswith(": listed the ASO keywords [[aso-keywords]]")
    )

    archived = await _data(
        site,
        WRITER,
        "memory_archive",
        {"project": PUZZLE, "slug": "aso-keywords", "base_revision": 3, "reason": "r"},
    )
    assert (archived["action"], archived["status"], archived["revision"]) == ("archive", "archived", 4)
    restored = await _data(
        site,
        WRITER,
        "memory_restore",
        {"project": PUZZLE, "slug": "aso-keywords", "base_revision": 4, "reason": "r"},
    )
    assert (restored["status"], restored["revision"]) == ("active", 5)
    reverted = await _data(
        site,
        WRITER,
        "memory_revert",
        {
            "project": PUZZLE,
            "slug": "aso-keywords",
            "revision": 1,
            "base_revision": 5,
            "reason": "back to r1",
        },
    )
    assert (reverted["action"], reverted["revision"]) == ("revert", 6)
    assert _store(site).get(PUZZLE, "aso-keywords").body == BODY
    assert _store(site).pending_proposals(PUZZLE) == []


async def test_a_refused_write_changes_nothing(site: TestClient) -> None:
    before = _snapshot(site)
    screened = await _refusal(
        site,
        WRITER,
        "memory_write",
        {**TOPIC, "body": "# ASO keywords\n\n- Ask owner@puzzlestudio.example.\n"},
    )
    assert "memory_screen" in screened
    assert "owner@puzzlestudio.example" not in screened  # the match is never echoed
    over = await _refusal(site, WRITER, "memory_write", {**TOPIC, "body": "# ASO\n\n" + "- word\n" * 800})
    assert "memory_budget" in over
    broken = await _refusal(site, WRITER, "memory_write", {**TOPIC, "body": "# ASO\n\n- See [[revenu]].\n"})
    assert "memory_link" in broken
    only_notes = await _refusal(
        site, WRITER, "memory_write", {**TOPIC, "sources": ["[[ads]]", "campaign-naming"]}
    )
    assert "memory_source" in only_notes
    none = await _refusal(site, WRITER, "memory_write", {**TOPIC, "sources": []})
    assert "memory_source" in none
    portfolio = await _refusal(site, WRITER, "memory_write", {**TOPIC, "project": "portfolio"})
    assert "per project" in portfolio
    other = await _refusal(site, WRITER, "memory_write", {**TOPIC, "project": REFUND_PROJECT_ID})
    assert "unknown project" in other
    assert _snapshot(site) == before


async def test_confirmed_notes_and_decisions_are_held_for_review(site: TestClient) -> None:
    _confirm(site, "ads")
    before = _store(site).get(PUZZLE, "ads")
    edit = {
        "project": PUZZLE,
        "slug": "ads",
        "old_text": "Apple Ads for search on iOS",
        "new_text": "Apple Ads for search on iOS and iPadOS",
        "base_revision": before.current_revision,
        "reason": "the owner added iPadOS",
    }
    held = await _data(site, WRITER, "memory_edit", edit)
    assert held["outcome"] == "pending_review"
    assert held["proposal_id"]
    assert held["revision"] == before.current_revision  # the note stays where it was
    assert held["panel_page"] == f"/projects/{PUZZLE}/memory"
    assert held["panel_url"].endswith(f"/projects/{PUZZLE}/memory")
    for name, args in (
        (
            "memory_archive",
            {"project": PUZZLE, "slug": "ads", "base_revision": before.current_revision, "reason": "r"},
        ),
        (
            "memory_revert",
            {
                "project": PUZZLE,
                "slug": "ads",
                "revision": 1,
                "base_revision": before.current_revision,
                "reason": "r",
            },
        ),
    ):
        assert (await _data(site, WRITER, name, args))["outcome"] == "pending_review", name
    assert _store(site).get(PUZZLE, "ads") == before
    proposals = _store(site).pending_proposals(PUZZLE)
    assert [(p.slug, p.action) for p in proposals] == [
        ("ads", "update"),
        ("ads", "archive"),
        ("ads", "revert"),
    ]
    assert "iPadOS" in proposals[0].body
    assert proposals[0].author_kind == "agent"
    assert proposals[0].actor == "tok-notes"

    # an unconfirmed note is written at once; a new decisions hub is held
    direct = await _data(
        site,
        WRITER,
        "memory_edit",
        {
            **edit,
            "slug": "overview",
            "old_text": "no timers",
            "new_text": "no timers or lives",
            "base_revision": 1,
        },
    )
    assert direct["outcome"] == "written"
    decision = await _data(
        site,
        WRITER,
        "memory_write",
        {
            **TOPIC,
            "slug": "decisions",
            "kind": "decisions",
            "title": "Decisions",
            "summary": f"Dated owner decisions about {PROJECT_NAMES[0]}, newest first",
            "body": "# Decisions\n\n- 2026-12-01: paused the worldwide campaign (owner said).\n",
        },
    )
    assert (decision["outcome"], decision["revision"]) == ("pending_review", None)
    assert [n.slug for n in _store(site).list(PUZZLE)].count("decisions") == 0
    # a held write still runs the whole pipeline: a refused one stores no proposal
    count = len(_store(site).pending_proposals(PUZZLE))
    refused = await _refusal(
        site, WRITER, "memory_edit", {**edit, "new_text": "write to owner@puzzlestudio.example"}
    )
    assert "memory_screen" in refused
    assert len(_store(site).pending_proposals(PUZZLE)) == count


async def test_memory_delete_is_always_a_proposal(site: TestClient) -> None:
    active = await _refusal(
        site,
        WRITER,
        "memory_delete",
        {"project": PUZZLE, "slug": "campaign-naming", "base_revision": 1, "reason": "r"},
    )
    assert "memory_state" in active
    assert "archive it first" in active
    await _data(
        site,
        WRITER,
        "memory_archive",
        {"project": PUZZLE, "slug": "campaign-naming", "base_revision": 1, "reason": "r"},
    )
    for review in ("none", "confirmed_only", "every_write"):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(policy, "REVIEW_POLICY", review)
            asked = await _data(
                site,
                WRITER,
                "memory_delete",
                {"project": PUZZLE, "slug": "campaign-naming", "base_revision": 2, "reason": "outdated"},
            )
        assert asked["outcome"] == "pending_review", review
        assert asked["action"] == "delete"
    assert _store(site).get(PUZZLE, "campaign-naming").status == "archived"
    assert [p.action for p in _store(site).pending_proposals(PUZZLE)] == ["delete"] * 3


async def test_every_write_holds_every_write_and_none_holds_only_deletes(
    site: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(policy, "REVIEW_POLICY", "every_write")
    before = _snapshot(site)[:2]
    created = await _data(site, WRITER, "memory_write", TOPIC)
    logged = await _data(
        site, WRITER, "memory_log", {"project": PUZZLE, "text": "listed keywords", "refs": []}
    )
    assert (created["outcome"], logged["outcome"]) == ("pending_review", "pending_review")
    assert _snapshot(site)[:2] == before
    assert [(p.slug, p.action) for p in _store(site).pending_proposals(PUZZLE)] == [
        ("aso-keywords", "create"),
        ("runlog", "update"),
    ]

    monkeypatch.setattr(policy, "REVIEW_POLICY", "none")
    _confirm(site, "ads")
    archived = await _data(
        site, WRITER, "memory_archive", {"project": PUZZLE, "slug": "ads", "base_revision": 1, "reason": "r"}
    )
    assert archived["outcome"] == "written"


async def test_an_agent_log_after_an_owner_log_is_written_at_once(site: TestClient) -> None:
    """P18.18: an owner's runlog entry confirms the runlog; an agent's next ``memory_log`` still appends
    directly (ADR-0052), while an agent edit of the confirmed runlog stays held."""
    session = site.cookies.get(SESSION_COOKIE)
    assert session is not None
    owner = site.post(
        f"/api/projects/{PUZZLE}/memory/runlog",
        json={"text": "the owner checked the ASO keywords", "refs": []},
        headers={CSRF_HEADER: csrf_token(session)},
    )
    assert owner.status_code in (200, 201), owner.text
    runlog = _store(site).get(PUZZLE, "runlog")
    assert runlog.confirmed_revision == runlog.current_revision  # the owner's write is born confirmed

    logged = await _data(
        site, WRITER, "memory_log", {"project": PUZZLE, "text": "listed the next keywords", "refs": []}
    )
    assert (logged["slug"], logged["outcome"]) == ("runlog", "written")
    after = _store(site).get(PUZZLE, "runlog")
    assert after.current_revision == runlog.current_revision + 1
    assert after.body.rstrip("\n").endswith(": listed the next keywords")
    assert _store(site).pending_proposals(PUZZLE) == []

    edited = await _data(
        site,
        WRITER,
        "memory_edit",
        {
            "project": PUZZLE,
            "slug": "runlog",
            "base_revision": after.current_revision,
            "old_text": "listed the next keywords",
            "new_text": "rewrote the owner's history",
            "reason": "r",
        },
    )
    assert edited["outcome"] == "pending_review"  # only the append is direct; rewriting it is held
    assert [(p.slug, p.action) for p in _store(site).pending_proposals(PUZZLE)] == [("runlog", "update")]


def test_the_policy_routes_each_option() -> None:
    def note(kind: str, confirmed: int | None) -> Any:
        return type("N", (), {"kind": kind, "confirmed_revision": confirmed})()

    held = policy.held
    assert policy.REVIEW_POLICY == "confirmed_only"  # the owner's answer to P18.01 (M40 option 1, P19.04)
    assert set(policy.POLICIES) == {"confirmed_only", "every_write", "none"}
    topic, confirmed = note("topic", None), note("topic", 3)
    for action in ("create", "update", "archive", "restore", "revert", "log"):
        assert (
            held("confirmed_only", action=action, author_kind="agent", note=topic, kinds=("topic",)) is False
        )
        assert held("confirmed_only", action=action, author_kind="agent", note=confirmed, kinds=("topic",))
        assert held("confirmed_only", action=action, author_kind="agent", note=None, kinds=("decisions",))
        assert held("confirmed_only", action=action, author_kind="agent", note=None, kinds=("conventions",))
        assert held("every_write", action=action, author_kind="agent", note=topic, kinds=("topic",))
        assert held("none", action=action, author_kind="agent", note=confirmed, kinds=("decisions",)) is False
        assert held(
            "none", action=action, author_kind="agent", note=topic, kinds=("topic",), review_every_write=True
        )
        for author in ("owner", "system", "import"):  # people, the system and imports are not agent writes
            assert (
                held("every_write", action=action, author_kind=author, note=confirmed, kinds=("decisions",))
                is False
            )
    for review in policy.POLICIES:
        assert held(review, action="delete", author_kind="agent", note=topic, kinds=("topic",))
    # P18.18: appending to a confirmed runlog is direct; any other change to it is held
    runlog = note("runlog", 4)
    assert held("confirmed_only", action="log", author_kind="agent", note=runlog, kinds=("runlog",)) is False
    for action in ("update", "archive", "revert"):
        assert held("confirmed_only", action=action, author_kind="agent", note=runlog, kinds=("runlog",))
    assert held("every_write", action="log", author_kind="agent", note=runlog, kinds=("runlog",))


async def test_every_call_is_audited_with_the_tool_and_token(site: TestClient) -> None:
    await _data(site, WRITER, "memory_write", TOPIC)
    await _refusal(site, READER, "memory_log", {"project": PUZZLE, "text": "x", "refs": []})
    with _engine(site).connect() as conn:
        rows = conn.execute(select(mcp_calls.c.tool, mcp_calls.c.token_id, mcp_calls.c.error)).all()
    assert ("memory_write", "tok-notes", None) in rows
    refused = [r for r in rows if r.tool == "memory_log"]
    assert refused
    assert refused[0].token_id == READER.token_id
    assert "memory scope" in (refused[0].error or "")


async def test_the_client_name_comes_from_the_token_name(site: TestClient) -> None:
    from mia.mcp.tokens import TokenStore

    issued = TokenStore(_engine(site)).create("Claude Desktop", scopes=["read", "memory"], projects=[PUZZLE])
    caller = Caller(issued.info.token_id, ("read", "memory"), (PUZZLE,))
    await _data(site, caller, "memory_log", {"project": PUZZLE, "text": "named the client", "refs": []})
    assert "Claude Desktop: named the client" in _store(site).get(PUZZLE, "runlog").body
    assert _store(site).history(PUZZLE, "runlog")[0].client_name == "Claude Desktop"
