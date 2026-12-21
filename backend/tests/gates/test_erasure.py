# SPDX-License-Identifier: AGPL-3.0-only

"""erasure:test (V-01 exception, ADR-0023): acceptance test for P0.10.

``mia purge --user-key`` follows the identity links of the user key and removes every record of that
person from the lake, ``core``, caches, proposal evidence and logs; a "suppress on restore" list keeps the
record from coming back after a restore of an older backup or a re-pull of the same window; each erasure
leaves one ``meta.retention_log`` entry that does not contain the erased content; other people's data
stays untouched.

The checks run against a reference store and must catch a purge that only rewrites the lake, a purge that
keeps no suppression list and a purge that ignores identity links. Since P7.09 they also run against
``mia.lake.erasure.make_store`` (``make_store(data_dir) -> Store``), a real data folder.
"""

import copy
import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import pytest

from tests._admin_setup import setup_code
from tests.gates._real import real_impl


@dataclass(frozen=True)
class Record:
    user_key: str | None
    device_id: str
    payload: str


class Store(Protocol):
    def ingest(self, records: list[Record]) -> None: ...  # raw pull -> lake -> core (+ caches, logs)
    def link(self, user_key: str, device_id: str) -> None: ...  # source-reported identity link (V-07)
    def remember(self, place: str, text: str) -> None: ...  # cache entry, proposal evidence, log line
    def purge(self, user_key: str) -> None: ...
    def backup(self) -> object: ...
    def restore(self, backup: object) -> None: ...
    def surfaces(self) -> dict[str, list[str]]: ...  # every place data lives, as text
    def retention_log(self) -> list[str]: ...


ALICE = Record("user-alice", "dev-alice-phone", "ALICE-PURCHASE-1")
ALICE_DEVICE_ONLY = Record(None, "dev-alice-tablet", "ALICE-SESSION-2")  # reached only through a link
BOB = Record("user-bob", "dev-bob", "BOB-PURCHASE-1")
ALICE_MARKS = ("user-alice", "dev-alice-phone", "dev-alice-tablet", "ALICE-PURCHASE-1", "ALICE-SESSION-2")


def leaks(store: Store) -> list[str]:
    return sorted(
        {
            f"{place}:{mark}"
            for place, texts in store.surfaces().items()
            for t in texts
            for mark in ALICE_MARKS
            if mark in t
        }
    )


def violations(make_store: Callable[[Path], Store], data_dir: Path) -> list[str]:
    store = make_store(data_dir)
    store.link("user-alice", "dev-alice-tablet")
    store.ingest([ALICE, ALICE_DEVICE_ONLY, BOB])
    store.remember("cache", f"query result: {ALICE.payload}, {BOB.payload}")
    store.remember("evidence", f"proposal evidence row {ALICE.device_id}")
    store.remember("logs", f"pull ok for {ALICE_DEVICE_ONLY.device_id}")
    old_backup = store.backup()
    log_before = len(store.retention_log())

    store.purge("user-alice")
    found = [f"after purge {leak}" for leak in leaks(store)]
    if not any(BOB.payload in t for texts in store.surfaces().values() for t in texts):
        found.append("other user's data removed")
    entries = store.retention_log()[log_before:]
    if len(entries) != 1:
        found.append("no single retention_log entry")
    elif any(mark in entries[0] for mark in ALICE_MARKS):
        found.append("retention_log contains erased content")

    store.restore(old_backup)
    found += [f"after restore {leak}" for leak in leaks(store)]
    store.ingest([ALICE, ALICE_DEVICE_ONLY])  # re-pull of the same window
    found += [f"after re-pull {leak}" for leak in leaks(store)]
    return found


# --- reference store and probes ---------------------------------------------------------------------


@dataclass
class Reference:
    data: dict[str, list[str]] = field(
        default_factory=lambda: {"lake": [], "core": [], "cache": [], "evidence": [], "logs": []}
    )
    links: dict[str, set[str]] = field(default_factory=dict)
    suppressed: set[str] = field(default_factory=set)  # hashed keys, kept outside backups
    log: list[str] = field(default_factory=list)
    purged_places: tuple[str, ...] = ("lake", "core", "cache", "evidence", "logs")
    follow_links: bool = True
    keep_suppression: bool = True

    @staticmethod
    def _h(value: str) -> str:
        return hashlib.sha256(value.encode()).hexdigest()

    def _blocked(self, r: Record) -> bool:
        return bool({self._h(r.device_id), self._h(r.user_key or "")} & self.suppressed)

    def ingest(self, records: list[Record]) -> None:
        for r in records:
            if self.keep_suppression and self._blocked(r):
                continue
            line = f"{r.user_key}|{r.device_id}|{r.payload}"
            self.data["lake"].append(line)
            self.data["core"].append(line)

    def link(self, user_key: str, device_id: str) -> None:
        self.links.setdefault(user_key, set()).add(device_id)

    def remember(self, place: str, text: str) -> None:
        self.data[place].append(text)

    def purge(self, user_key: str) -> None:
        marks = {user_key}
        if self.follow_links:
            marks |= self.links.get(user_key, set())
        devices = {line.split("|")[1] for line in self.data["lake"] if line.split("|")[0] == user_key}
        marks |= devices
        payloads = {line.split("|")[2] for line in self.data["lake"] if {*line.split("|")[:2]} & marks}
        marks |= payloads
        for place in self.purged_places:
            self.data[place] = [t for t in self.data[place] if not any(m in t for m in marks)]
        self.suppressed |= {self._h(m) for m in marks}
        self.log.append(f"erasure of {len(payloads)} records, subject {self._h(user_key)[:12]}")

    def backup(self) -> object:
        return copy.deepcopy(self.data)

    def restore(self, backup: object) -> None:
        assert isinstance(backup, dict)
        self.data = copy.deepcopy(backup)
        if self.keep_suppression:  # suppress on restore
            for place in self.data:
                self.data[place] = [t for t in self.data[place] if not self._mentions_suppressed(t)]

    def _mentions_suppressed(self, text: str) -> bool:
        words = {w.strip(",:") for w in text.replace("|", " ").split()}
        return any(self._h(w) in self.suppressed for w in words)

    def surfaces(self) -> dict[str, list[str]]:
        return {**self.data, "retention_log": list(self.log)}

    def retention_log(self) -> list[str]:
        return list(self.log)


def reference(data_dir: Path) -> Store:
    return Reference()


def lake_only(data_dir: Path) -> Store:
    return Reference(purged_places=("lake", "core"))


def no_suppression(data_dir: Path) -> Store:
    return Reference(keep_suppression=False)


def no_identity_links(data_dir: Path) -> Store:
    return Reference(follow_links=False)


def test_reference_store_erases_everywhere(tmp_path: Path) -> None:
    assert violations(reference, tmp_path) == []


def test_real_store_erases_everywhere(tmp_path: Path) -> None:
    make_store = real_impl("mia.lake.erasure", "make_store", "erasure:test")
    if make_store is None:
        return  # unreachable since P7.09 (mia.lake.erasure exists); kept for the hook's contract
    assert violations(make_store, tmp_path) == []


@pytest.mark.parametrize(
    ("probe", "caught"),
    [
        (lake_only, "after purge cache:ALICE-PURCHASE-1"),
        (no_suppression, "after restore lake:ALICE-PURCHASE-1"),
        (no_identity_links, "after purge lake:ALICE-SESSION-2"),
    ],
)
def test_checks_fail_on_a_broken_purge(tmp_path: Path, probe: Callable[[Path], Store], caught: str) -> None:
    assert caught in violations(probe, tmp_path)


# --- P17.30: person_purge over MCP, after the human confirms on MIA's page ----------------------------------

ORIGIN = "https://mia.example.test"
PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
URL_MODE: dict[str, Any] = {"elicitation": {"url": {}}}


async def test_person_purge_over_mcp_confirms_and_never_audits_the_key(
    data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from mia.app import create_app
    from mia.lake.erasure import make_store
    from mia.lake.suppression import id_hash
    from mia.mcp.server import apply_public_url
    from mia.mcp.tokens import TokenStore
    from mia.mcp.tools import TOOL_SCOPES
    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
    from mia.state.schema import mcp_calls
    from mia.state.settings import set_public_url

    caplog.set_level(logging.INFO)
    assert TOOL_SCOPES["person_purge"] == "admin"
    store = make_store(data_dir)
    store.link("user-alice", "dev-alice-tablet")
    store.ingest([ALICE, ALICE_DEVICE_ONLY, BOB])
    store.remember("cache", f"query result: {ALICE.payload}, {BOB.payload}")
    store.remember("logs", f"pull ok for {ALICE_DEVICE_ONLY.device_id}")
    log_before = len(store.retention_log())
    prefix = id_hash("user-alice")[:12]

    app = create_app()
    with TestClient(app, base_url=ORIGIN) as site:
        engine = app.state.state_engine
        assert (
            site.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(site)}).status_code
            == 201
        )
        set_public_url(engine, ORIGIN)
        apply_public_url(app.state.mcp_server, ORIGIN)
        tokens = TokenStore(engine)
        agent = tokens.create("erasure agent", scopes=["admin"]).token
        restricted = tokens.create("one project", scopes=["admin"], projects=["prj-erasure"]).token
        reader = tokens.create("reader", scopes=["read"]).token
        site.cookies.clear()  # the human's browser starts signed out

        def call(
            token: str, *, state: str | None = None, capabilities: dict[str, Any] | None = None
        ) -> dict[str, Any]:
            meta = {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": URL_MODE
                if capabilities is None
                else capabilities,
            }
            params: dict[str, Any] = {
                "name": "person_purge",
                "arguments": {"user_key": "user-alice"},
                "_meta": meta,
            }
            if state is not None:
                params["requestState"] = state
                params["inputResponses"] = {"confirm": {"action": "accept"}}
            reply = site.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Authorization": f"Bearer {token}",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": "person_purge",
                },
            )
            assert "user-alice" not in reply.text  # the key is never echoed, not even in a refusal
            if reply.status_code != 200:
                return {"status": reply.status_code, "text": reply.text}
            result: dict[str, Any] = reply.json()["result"]
            assert "user-alice" not in json.dumps(result)  # the key is never echoed to the agent
            return result

        # an all-projects admin token only (U-09, P16.06); a client without URL mode is sent to the CLI
        assert "all-projects token" in json.dumps(call(restricted))
        assert call(reader)["status"] == 403  # no admin scope (P16.06)
        refused = call(agent, capabilities={})
        assert refused["isError"] is True
        assert "mia purge --user-key" in json.dumps(refused)

        # the call alone removes nothing
        asked = call(agent)
        assert asked["resultType"] == "input_required", asked
        [request] = asked["inputRequests"].values()
        url = request["params"]["url"]
        assert url.startswith(f"{ORIGIN}/confirm/")
        link = url.rsplit("/", 1)[1]
        assert any("user-alice" in t for t in store.surfaces()["lake"])
        pending = call(agent, state=asked["requestState"])["structuredContent"]
        assert pending["confirm"]["outcome"] == "pending"
        assert pending["key_hash"] == prefix

        # the mcp_calls rows hold only the key's hash prefix
        with engine.connect() as conn:
            audited = [
                a
                for (a,) in conn.execute(
                    select(mcp_calls.c.arguments).where(mcp_calls.c.tool == "person_purge")
                )
            ]
        assert len(audited) == 5  # the refusal without admin scope is audited without arguments
        assert not any("user-alice" in a for a in audited), audited
        assert sum(f"[key hash {prefix}]" in a for a in audited) == 4, audited

        # the human confirms on MIA's page: the erasure runs once, as `mia purge` does
        assert site.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        session = site.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        form = site.get(f"/api/confirm/{link}")
        assert form.status_code == 200, form.text
        assert "user-alice" not in form.text  # P17 review: the page gets the hash prefix, never the key
        shown = form.json()
        assert shown["operation"] == "person_purge"
        assert prefix in shown["summary"]
        assert shown["payload"] == {"user_key_hash": prefix}
        body = {"digest": shown["digest"], "password": PASSWORD}
        confirmed = site.post(f"/api/confirm/{link}", json=body, headers=headers)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json() == {"outcome": "done", "reason": None}
        assert site.post(f"/api/confirm/{link}", json=body, headers=headers).status_code == 404
        done = call(agent, state=asked["requestState"])["structuredContent"]
        assert done["confirm"]["outcome"] == "done"
        buffered = [e.message for e in app.state.log_buffer.recent(limit=10_000)]

    found = leaks(store)
    assert found == [], found
    assert any(BOB.payload in t for texts in store.surfaces().values() for t in texts)
    entries = store.retention_log()[log_before:]
    assert len(entries) == 1
    assert not any(mark in entries[0] for mark in ALICE_MARKS)
    # the logs never held the key: the panel's buffer, the log files and every record of this test
    assert not any("user-alice" in m for m in buffered)
    assert not any("user-alice" in r.getMessage() for r in caplog.records)
    assert not any("user-alice" in t for t in store.surfaces()["logs"])
    # warehouse:rebuild stays green: the lake rebuilds into the same erased core
    store._build()
    assert leaks(store) == []
    assert any(BOB.payload in t for t in store.surfaces()["core"])
