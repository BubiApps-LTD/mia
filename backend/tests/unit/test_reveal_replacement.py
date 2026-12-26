# SPDX-License-Identifier: AGPL-3.0-only

"""A replacement printed reveal link never hides a finished token reveal (P16.29).

Revision 0040 marks an unused ``pending`` link revision 0039 left as elicited (P16.28), so a client without
URL mode that polls after the upgrade gets a fresh printed link while the first one may still be on the
human's screen. Whichever of the two the human completes, the poll reports ``done``, and the other link is
used up with it, so one request never makes two active tokens.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from mia.app import create_app
from mia.mcp.server import apply_public_url
from mia.mcp.tokens import TokenStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.human_links import HumanLinkStore, link_hash
from mia.state.schema import human_links
from mia.state.settings import set_public_url
from tests._admin_setup import setup_code

ORIGIN = "https://mia.example.test"
PASSWORD = "a panel password for the reveal test"  # noqa: S105 - a test password
TOOL = "mcp_token_create"
REQUEST = {"name": "printed agent", "scopes": ["read"]}


def _call(
    client: TestClient, token: str, *, new_link: bool = False, request: dict[str, Any] | None = None
) -> dict[str, Any]:
    """One ``mcp_token_create`` call from a 2026 client that declares form mode only (no URL mode)."""
    asked = REQUEST if request is None else request
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "printed", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}},
    }
    reply = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": TOOL,
                "arguments": {**asked, "new_link": True} if new_link else asked,
                "_meta": meta,
            },
        },
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": TOOL,
        },
    )
    assert reply.status_code == 200, reply.text
    result: dict[str, Any] = reply.json()["result"]
    assert result.get("isError") is not True, result
    content: dict[str, Any] = result["structuredContent"]
    return content


def _printed(client: TestClient, token: str, request: dict[str, Any] | None = None) -> str:
    shown = _call(client, token, request=request)
    assert shown["outcome"] == "pending", shown
    link: str = shown["link"]
    assert link.startswith(f"{ORIGIN}/reveal/"), shown
    return link.rsplit("/", 1)[1]


@pytest.mark.parametrize("completed", ["original", "replacement"])
def test_a_replacement_printed_link_never_hides_a_finished_reveal(completed: str) -> None:
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        tokens = TokenStore(engine)
        admin = tokens.create("admin agent", scopes=["read", "admin"]).token
        before = {t.token_id for t in tokens.list()}

        original = _printed(client, admin)
        # revision 0040 on a link revision 0039 printed: unused and pending, so it counts as elicited
        with engine.begin() as conn:
            conn.execute(
                update(human_links).where(human_links.c.link_hash == link_hash(original)).values(elicited=1)
            )
        replacement = _printed(client, admin)
        assert replacement != original

        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        first, other = (original, replacement) if completed == "original" else (replacement, original)
        revealed = client.post(f"/api/reveal/{first}", json={"scopes": ["read"]}, headers=headers)
        assert revealed.status_code == 200, revealed.text

        polled = _call(client, admin)
        assert polled["outcome"] == "done", polled
        assert polled["link"] is None

        # the other link went with the finished step: its page is gone and it makes no second token
        assert client.get(f"/api/reveal/{other}").status_code == 404
        again = client.post(f"/api/reveal/{other}", json={"scopes": ["read"]}, headers=headers)
        assert again.status_code == 404, again.text
        made = [t for t in tokens.list() if t.token_id not in before and t.revoked_at is None]
        assert [t.name for t in made] == ["printed agent"]
        assert _call(client, admin)["outcome"] == "done"


def test_no_replacement_is_made_once_the_human_used_the_original_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P16 review r1: the poll decided to replace an unused elicited link, and the human finished it before
    the replacement was inserted; the poll reports the finished step and leaves no live link behind."""
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        admin = TokenStore(engine).create("admin agent", scopes=["read", "admin"]).token

        original = _printed(client, admin)
        with engine.begin() as conn:
            conn.execute(
                update(human_links).where(human_links.c.link_hash == link_hash(original)).values(elicited=1)
            )
        # whichever call inserts the new link, the human finishes the original just before it
        real = {name: getattr(HumanLinkStore, name) for name in ("create", "replace")}

        def human_finishes_first(name: str) -> Any:
            def insert(self: HumanLinkStore, *args: Any, **kwargs: Any) -> Any:
                links = HumanLinkStore(engine)
                if links.consume(original, purpose="token_reveal", retire_siblings=True) is not None:
                    assert links.record_outcome(original, "done")
                return real[name](self, *args, **kwargs)

            return insert

        for name in real:
            monkeypatch.setattr(HumanLinkStore, name, human_finishes_first(name))
        polled = _call(client, admin)
        for name, method in real.items():
            monkeypatch.setattr(HumanLinkStore, name, method)
        assert polled["outcome"] == "done", polled
        assert polled["link"] is None
        h = human_links.c
        with engine.connect() as conn:
            live = conn.execute(
                select(h.link_hash).where(h.purpose == "token_reveal", h.used_at.is_(None))
            ).all()
        assert live == []
        assert _call(client, admin)["outcome"] == "done"


def test_a_second_pending_poll_makes_no_live_link_after_the_first_replacement_finished(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P16.31: two polls picked the same unused elicited link; the other poll's replacement was completed
    before this poll replaced the link, so this poll reports the finished step and makes no second token."""
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        tokens = TokenStore(engine)
        admin = tokens.create("admin agent", scopes=["read", "admin"]).token

        original = _printed(client, admin)
        with engine.begin() as conn:
            conn.execute(
                update(human_links).where(human_links.c.link_hash == link_hash(original)).values(elicited=1)
            )
        real = HumanLinkStore.replace

        def other_poll_finished_first(self: HumanLinkStore, replaced: str, **kwargs: Any) -> Any:
            # the other poll replaced the same link and the human completed that replacement
            links = HumanLinkStore(engine)
            other = real(links, replaced, **kwargs)
            assert other is not None
            assert links.consume(other.link_id, purpose="token_reveal", retire_siblings=True) is not None
            assert links.record_outcome(other.link_id, "done")
            return real(self, replaced, **kwargs)

        monkeypatch.setattr(HumanLinkStore, "replace", other_poll_finished_first)
        polled = _call(client, admin)
        monkeypatch.setattr(HumanLinkStore, "replace", real)
        assert polled["outcome"] == "done", polled
        assert polled["link"] is None
        h = human_links.c
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with engine.connect() as conn:
            live = conn.execute(
                select(h.link_hash).where(
                    h.purpose == "token_reveal", h.used_at.is_(None), h.expires_at > now
                )
            ).all()
        assert live == []
        assert _call(client, admin)["outcome"] == "done"


def test_a_finished_reveal_is_never_reported_for_a_fresh_link_made_in_the_same_second() -> None:
    """P16.32: the human finished a reveal and the agent asked ``new_link`` for another token with the same
    arguments in the same UTC second (times are stored at whole seconds); the next poll reports the fresh
    link's step, still pending, never the older finished one."""
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        admin = TokenStore(engine).create("admin agent", scopes=["read", "admin"]).token

        first = _printed(client, admin)
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        revealed = client.post(f"/api/reveal/{first}", json={"scopes": ["read"]}, headers=headers)
        assert revealed.status_code == 200, revealed.text
        assert _call(client, admin)["outcome"] == "done"

        shown = _call(client, admin, new_link=True)
        assert shown["outcome"] == "pending", shown
        fresh = shown["link"].rsplit("/", 1)[1]
        assert fresh != first
        h = human_links.c
        with engine.begin() as conn:
            used_at = conn.execute(select(h.used_at).where(h.link_hash == link_hash(first))).scalar_one()
            assert used_at is not None
            # the fresh link was made in the second the first one was used
            conn.execute(
                update(human_links).where(h.link_hash == link_hash(fresh)).values(created_at=used_at)
            )

        polled = _call(client, admin)
        assert polled["outcome"] == "pending", polled
        assert polled["link"] is None
        # the fresh page still works and its token is the step the next poll reports
        assert client.get(f"/api/reveal/{fresh}").status_code == 200
        again = client.post(f"/api/reveal/{fresh}", json={"scopes": ["read"]}, headers=headers)
        assert again.status_code == 200, again.text
        assert _call(client, admin)["outcome"] == "done"


def test_the_asked_expiry_is_on_the_reveal_page_and_the_human_may_only_keep_or_shorten_it() -> None:
    """P24.42: ``mcp_token_create(expires_in_days=7)`` seals 7 days on the reveal form; a submit with a longer
    expiry or none (never) is a 422 that keeps the link, and 7 or shorter makes the token with that expiry."""
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        admin = TokenStore(engine).create("admin agent", scopes=["read", "admin"]).token
        week = {"name": "week agent", "scopes": ["read"], "expires_in_days": 7}

        shown = _call(client, admin, request=week)
        assert shown["outcome"] == "pending", shown
        assert shown["expires_in_days"] == 7
        link = shown["link"].rsplit("/", 1)[1]
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        form = client.get(f"/api/reveal/{link}")
        assert form.status_code == 200, form.text
        assert form.json()["expires_in_days"] == 7

        for longer in ({"expires_in_days": 30}, {"expires_in_days": None}, {}):
            refused = client.post(f"/api/reveal/{link}", json={"scopes": ["read"], **longer}, headers=headers)
            assert refused.status_code == 422, (longer, refused.text)
        assert client.get(f"/api/reveal/{link}").status_code == 200  # the link stays for another choice
        assert [t.name for t in TokenStore(engine).list()] == ["admin agent"]

        moment = datetime.now(UTC).replace(microsecond=0)
        app.state.clock = lambda: moment
        made = client.post(
            f"/api/reveal/{link}", json={"scopes": ["read"], "expires_in_days": 7}, headers=headers
        )
        assert made.status_code == 200, made.text
        assert made.json()["info"]["expires_at"] == (moment + timedelta(days=7)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        assert _call(client, admin, request=week)["outcome"] == "done"


@pytest.mark.parametrize(
    ("asked", "chosen", "status"),
    [
        (None, None, 200),  # never stays never
        (None, 365, 200),  # a never request may be given an end
        (90, 30, 200),  # shorter
        (90, 365, 422),  # longer
        (365, 7, 200),
    ],
)
def test_the_reveal_page_never_lengthens_the_asked_expiry(
    asked: int | None, chosen: int | None, status: int
) -> None:
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        admin = TokenStore(engine).create("admin agent", scopes=["read", "admin"]).token
        request: dict[str, Any] = {"name": "asked agent", "scopes": ["read"]}
        if asked is not None:
            request["expires_in_days"] = asked
        link = _printed(client, admin, request)
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        assert client.get(f"/api/reveal/{link}").json()["expires_in_days"] == asked
        moment = datetime.now(UTC).replace(microsecond=0)
        app.state.clock = lambda: moment
        made = client.post(
            f"/api/reveal/{link}",
            json={"scopes": ["read"], "expires_in_days": chosen},
            headers={CSRF_HEADER: csrf_token(session)},
        )
        assert made.status_code == status, made.text
        if status == 200:
            expected = None if chosen is None else moment + timedelta(days=chosen)
            got = made.json()["info"]["expires_at"]
            assert got == (None if expected is None else expected.strftime("%Y-%m-%dT%H:%M:%SZ"))


def test_mcp_token_create_refuses_an_expiry_outside_the_choices() -> None:
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        admin = TokenStore(engine).create("admin agent", scopes=["read", "admin"]).token
        reply = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": TOOL,
                    "arguments": {"name": "x", "scopes": ["read"], "expires_in_days": 400},
                },
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {admin}",
                "MCP-Protocol-Version": "2025-11-25",
            },
        )
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert body.get("error") is not None or body["result"].get("isError") is True, body
        with engine.connect() as conn:  # nothing was sealed for a refused request
            links = conn.execute(
                select(human_links.c.link_hash).where(human_links.c.purpose == "token_reveal")
            )
            assert links.all() == []


def test_the_first_client_sees_done_for_a_step_finished_on_its_printed_replacement() -> None:
    """P16.34: a client with URL mode asked, a client without it polled and got a printed replacement, and the
    human finished the replacement (which retired the first link); the first client's ``requestState`` poll
    reports the step's outcome, ``done``, never ``expired``. A link of another step never answers for it."""
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        admin = TokenStore(engine).create("admin agent", scopes=["read", "admin"]).token

        def url_call(state: str | None = None, request: dict[str, Any] | None = None) -> dict[str, Any]:
            meta = {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "elicit", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"url": {}}},
            }
            params: dict[str, Any] = {"name": TOOL, "arguments": request or REQUEST, "_meta": meta}
            if state is not None:
                params["requestState"] = state
                params["inputResponses"] = {"token_reveal": {"action": "accept"}}
            reply = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Authorization": f"Bearer {admin}",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": TOOL,
                },
            )
            assert reply.status_code == 200, reply.text
            result: dict[str, Any] = reply.json()["result"]
            assert result.get("isError") is not True, result
            return result

        asked = url_call()
        assert asked["resultType"] == "input_required", asked
        state = asked["requestState"]
        [sent] = asked["inputRequests"].values()
        original = sent["params"]["url"].rsplit("/", 1)[1]
        # another step with the same binding, also asked over URL mode and left open
        other_request = {"name": "other agent", "scopes": ["read"]}
        other = url_call(request=other_request)
        other_state = other["requestState"]

        replacement = _printed(client, admin)
        assert replacement != original
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        revealed = client.post(f"/api/reveal/{replacement}", json={"scopes": ["read"]}, headers=headers)
        assert revealed.status_code == 200, revealed.text
        assert client.get(f"/api/reveal/{original}").status_code == 404  # retired with its step

        polled = url_call(state)
        assert polled["structuredContent"]["outcome"] == "done", polled
        assert url_call(other_state, other_request)["structuredContent"]["outcome"] == "pending"


def test_a_poll_that_waited_on_the_write_lock_past_the_link_expiry_gets_no_replacement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P16.35: a printed poll read the clock at 10:14:59, while the elicited link it replaces was still live,
    and its replacement waited on the write lock until 10:15:01, past that link's expiry. ``replace`` reads
    the tool's clock once it holds the lock, so the poll reports ``expired`` and makes no fresh link."""
    start = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
    moment = [start]
    app = create_app()
    with TestClient(app, base_url=ORIGIN) as client:
        engine = app.state.state_engine
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": boot}).status_code == 201
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        admin = TokenStore(engine).create("admin agent", scopes=["read", "admin"]).token
        app.state.clock = lambda: moment[0]

        original = _printed(client, admin)
        with engine.begin() as conn:
            conn.execute(
                update(human_links).where(human_links.c.link_hash == link_hash(original)).values(elicited=1)
            )
        moment[0] = start + timedelta(minutes=14, seconds=59)  # the link is still live when the poll starts
        real = HumanLinkStore.replace

        def waits_on_the_lock(self: HumanLinkStore, *args: Any, **kwargs: Any) -> Any:
            moment[0] = start + timedelta(minutes=15, seconds=1)  # the lock freed after the link expired
            return real(self, *args, **kwargs)

        monkeypatch.setattr(HumanLinkStore, "replace", waits_on_the_lock)
        polled = _call(client, admin)
        monkeypatch.setattr(HumanLinkStore, "replace", real)

        assert polled["outcome"] == "expired", polled
        assert polled["link"] is None
        with engine.connect() as conn:
            rows = conn.execute(
                select(human_links.c.link_hash).where(human_links.c.purpose == "token_reveal")
            ).all()
        assert [row.link_hash for row in rows] == [link_hash(original)]  # nothing inserted
