# SPDX-License-Identifier: AGPL-3.0-only

"""P16.08: single-use human links live in ``state.sqlite``.

Every link MIA sends a human (credential entry, OAuth sign-in, admin setup, token reveal, action review,
irreversible-operation confirm) is one row of ``human_links``: only the SHA-256 of its clear ID is stored, it
is consumed once by a compare-and-set, it expires, it survives a restart of the writer, and ``sweep`` removes
an expired link together with any vault record sealed for it (S-01, U-08).
"""

import hashlib
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine

from mia.state import SqliteRecordStore, open_state
from mia.state.db import create_state_engine
from mia.state.human_links import (
    ADMIN_SETUP_TTL,
    DEFAULT_TTL,
    HumanLinkStore,
    sealed_record_id,
)
from mia.state.migrations import _config
from mia.vault import REDACTOR, MasterKey, Vault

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
