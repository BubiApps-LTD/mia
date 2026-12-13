# SPDX-License-Identifier: AGPL-3.0-only

"""P16.23: ``HumanLinkStore.sweep`` runs on a schedule in the writer.

Before the fix ``sweep`` had no caller: an unopened confirm link kept its sealed payload
(``human_link.<hash>``) in the vault for ever and ``human_links`` grew without bound. The writer now sweeps
on start and then every ``SWEEP_EVERY``: the vault record sealed for an expired link goes at once (S-01,
U-08), and the link row itself after ``OUTCOME_KEEP``, so an agent's retry still reads the outcome of a step
that ran past the link's time.
"""

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from mia.app import create_app
from mia.state import SqliteRecordStore, open_state, state_path
from mia.state.human_links import (
    DEFAULT_TTL,
    OUTCOME_KEEP,
    SWEEP_EVERY,
    HumanLinkStore,
    sealed_record_id,
    sweep_expired,
)
from mia.vault import MasterKey, Vault

NOW = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)


def test_sweep_expired_drops_sealed_records_at_once_and_rows_after_the_keep_window(tmp_path: Path) -> None:
    engine = open_state(tmp_path / "state.sqlite")
    try:
        store = HumanLinkStore(engine)
        vault = Vault(MasterKey.generate(), SqliteRecordStore(engine))
        unopened = store.create(
            "confirm", subject="person_purge", payload_digest="e" * 64, principal="t", now=NOW
        )
        vault.put(sealed_record_id(unopened.link_hash), "sealed-erasure-payload")
        ran_long = store.create("confirm", subject="compact", payload_digest="f" * 64, principal="t", now=NOW)
        assert store.consume(ran_long.link_id, purpose="confirm", now=NOW + timedelta(minutes=1))
        live = store.create("admin_setup", principal="setup", now=NOW)
        vault.put(sealed_record_id(live.link_hash), "still-live-setup-value")
        vault.put("connection.conn-1", "a-credential-that-is-not-a-link-record")

        # Nothing has expired yet: nothing goes.
        assert sweep_expired(engine, now=NOW + timedelta(minutes=5)) == (0, 0)

        # The job finished after the link's time; its outcome is still recorded and read.
        after = NOW + DEFAULT_TTL + timedelta(minutes=1)
        assert store.record_outcome(ran_long.link_id, "done")
        assert sweep_expired(engine, now=after) == (1, 0)
        records = SqliteRecordStore(engine).record_ids()
        assert sealed_record_id(unopened.link_hash) not in records  # S-01: the sealed payload is gone
        assert sealed_record_id(live.link_hash) in records
        assert "connection.conn-1" in records
        assert store.outcome(unopened.link_id, now=after) == "expired"
        assert store.outcome(ran_long.link_id, now=after) == "done"

        # Past the keep window the two expired rows go too; the admin setup link (60 minutes) has expired by
        # now as well, so its sealed record goes while its row waits for its own keep window.
        late = NOW + DEFAULT_TTL + OUTCOME_KEEP
        assert sweep_expired(engine, now=late) == (1, 2)
        assert store.find(unopened.link_id) is None
        assert store.find(ran_long.link_id) is None
        assert store.outcome(unopened.link_id, now=late) is None
        assert sealed_record_id(live.link_hash) not in SqliteRecordStore(engine).record_ids()
        assert store.find(live.link_id) is not None
        assert "connection.conn-1" in SqliteRecordStore(engine).record_ids()
        assert sweep_expired(engine, now=late) == (0, 0)  # a second run finds nothing left
    finally:
        engine.dispose()


def test_the_writer_sweeps_expired_links_on_start(tmp_path: Path, master_key_file: Path) -> None:
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    engine = open_state(state_path(folder))
    long_ago = datetime.now(UTC) - OUTCOME_KEEP - timedelta(hours=1)
    recent = datetime.now(UTC) - DEFAULT_TTL - timedelta(minutes=1)
    try:
        store = HumanLinkStore(engine)
        vault = Vault(MasterKey.generate(), SqliteRecordStore(engine))
        old = store.create(
            "confirm", subject="person_purge", payload_digest="a" * 64, principal="t", now=long_ago
        )
        vault.put(sealed_record_id(old.link_hash), "old-sealed-payload")
        fresh = store.create("confirm", subject="compact", payload_digest="b" * 64, principal="t", now=recent)
        vault.put(sealed_record_id(fresh.link_hash), "fresh-sealed-payload")
    finally:
        engine.dispose()
    assert timedelta(minutes=15) >= SWEEP_EVERY  # scheduled, not only on start

    with TestClient(create_app(data_dir=folder, master_key_path=master_key_file)) as client:
        assert client.get("/healthz").status_code == 200
        engine = open_state(state_path(folder))
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                records = SqliteRecordStore(engine).record_ids()
                if HumanLinkStore(engine).find(old.link_id) is None and not any(
                    r.startswith("human_link.") for r in records
                ):
                    break
                time.sleep(0.05)
            records = SqliteRecordStore(engine).record_ids()
            assert sealed_record_id(old.link_hash) not in records
            assert sealed_record_id(fresh.link_hash) not in records
            assert HumanLinkStore(engine).find(old.link_id) is None
            assert HumanLinkStore(engine).outcome(fresh.link_id) == "expired"
        finally:
            engine.dispose()


def test_a_sweep_at_expiry_keeps_the_sealed_record_of_a_link_its_callback_just_used(tmp_path: Path) -> None:
    """P16 review r1: an OAuth callback consumes its state just before expiry, then reads the sealed PKCE
    verifier. A sweep running at expiry in between must not delete that record, or the spent single-use
    state can never finish the sign-in."""
    engine = open_state(tmp_path / "state.sqlite")
    try:
        store = HumanLinkStore(engine)
        vault = Vault(MasterKey.generate(), SqliteRecordStore(engine))
        signing_in = store.create("oauth", principal="sign_in:panel", subject="conn-1", now=NOW)
        vault.put(sealed_record_id(signing_in.link_hash), "sealed-pkce-verifier")
        unopened = store.create("oauth", principal="sign_in:panel", subject="conn-2", now=NOW)
        vault.put(sealed_record_id(unopened.link_hash), "unused-pkce-verifier")
        assert store.consume(
            signing_in.link_id, purpose="oauth", now=NOW + DEFAULT_TTL - timedelta(seconds=1)
        )

        at_expiry = NOW + DEFAULT_TTL
        assert sweep_expired(engine, now=at_expiry) == (1, 0)
        assert store.sweep(now=at_expiry, principal_prefix="sign_in:") == 1  # a new sign-in's own sweep
        records = SqliteRecordStore(engine).record_ids()
        assert sealed_record_id(unopened.link_hash) not in records  # an unused expired link: at once
        assert sealed_record_id(signing_in.link_hash) in records  # the callback can still read it
        assert vault.get(sealed_record_id(signing_in.link_hash)).reveal() == "sealed-pkce-verifier"

        # A used link's leftover record does not stay for ever: it goes one grace period later.
        assert sweep_expired(engine, now=at_expiry + DEFAULT_TTL) == (1, 0)
        assert sealed_record_id(signing_in.link_hash) not in SqliteRecordStore(engine).record_ids()
    finally:
        engine.dispose()


def test_a_backlog_beyond_the_sqlite_variable_limit_is_swept(tmp_path: Path) -> None:
    """P16 review r1: 32,767 expired links (more than SQLite's 32,766 bind variables) built up before the
    scheduled sweep existed. One ``IN (...)`` over all of them raised, every run, and nothing was cleaned."""
    from sqlalchemy import insert

    from mia.state.schema import human_links

    engine = open_state(tmp_path / "state.sqlite")
    count = 32_767
    expires = (NOW + DEFAULT_TTL).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        with engine.begin() as conn:
            conn.execute(
                insert(human_links),
                [
                    {
                        "link_hash": f"{i:064x}",
                        "purpose": "confirm",
                        "principal": "t",
                        "created_at": NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "expires_at": expires,
                        "outcome": "pending",
                    }
                    for i in range(count)
                ],
            )
        vault = Vault(MasterKey.generate(), SqliteRecordStore(engine))
        vault.put(sealed_record_id(f"{0:064x}"), "first-sealed-payload")
        vault.put(sealed_record_id(f"{count - 1:064x}"), "last-sealed-payload")

        assert sweep_expired(engine, now=NOW + DEFAULT_TTL + OUTCOME_KEEP) == (2, count)
        assert not any(r.startswith("human_link.") for r in SqliteRecordStore(engine).record_ids())
        with engine.connect() as conn:
            assert conn.execute(select(func.count()).select_from(human_links)).scalar_one() == 0
    finally:
        engine.dispose()
