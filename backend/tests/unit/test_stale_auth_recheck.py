# SPDX-License-Identifier: AGPL-3.0-only

"""P11.66, P15.03: a connection does not stay on ``auth_error`` once its unchanged credential passes again.

The pilot's Google Play connection was put on ``auth_error`` by an older version's 403 on ``releases``
(optional since P11.40); the job was stopped before revision 0025, so it has no ``error_kind``. On start the
writer re-tests such a connection with its saved credential and sets it ``active`` when the test passes.
P15.03: the pilot's App Store Connect connection was put on ``auth_error`` by a stray 401 of a valid key;
the re-test now runs periodically with per-connection backoff and also covers a 401 stop. A 403 on a
required stream, or a test that still fails, leave the status as it is.
"""

import asyncio
import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update

from mia.app import create_app
from mia.connectors.base.errors import AuthError
from mia.connectors.base.jobs import credential_hold
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play import fake as play_fake
from mia.connectors.google_play.connector import PERMISSION_RELEASES
from mia.connectors.google_play.fake import MAGIC_WEATHER, FakeGooglePlayApi
from mia.connectors.pulls import ConnectionPulls
from mia.connectors.stale_auth import (
    RECHECK_MAX_GAP,
    RecheckBackoff,
    last_stopping_job,
    recheck_auth_errors_loop,
    recheck_stale_auth_errors,
)
from mia.scheduler import JobKind, JobQueue, Priority
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.state.schema import connections, jobs
from mia.vault import Secret, Vault, load_master_key

PROJECT = "pilot"
CONNECTION = "conn-play"
STOPPED_AT = datetime(2026, 11, 27, 1, 3, tzinfo=UTC)
KEY = play_fake.docs_key()
CREDENTIAL = play_fake.docs_credential(KEY)
# how the version before P11.39/P11.40 recorded the releases 403 (no error_kind column yet)
LEGACY_RELEASES_STOP = (
    "stopped: PermissionMissing: HTTP 403 from androidpublisher.googleapis.com: The current user has"
    f" insufficient permissions. (needs the {PERMISSION_RELEASES})"
)


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    _connect(opened, master_key_file)
    yield opened
    opened.dispose()


def _connect(engine: Engine, master_key_file: Path) -> None:
    store = ProjectStore(engine)
    store.create_project("Pilot", project_id=PROJECT)
    store.add_connection(CONNECTION, source="google_play", level="account", display_name="Google Play")
    store.set_connection_status(CONNECTION, "auth_error")
    store.bind(PROJECT, CONNECTION, "store_app", MAGIC_WEATHER)
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )


def _stop(
    engine: Engine,
    stream: str,
    error: str,
    kind: str | None,
    at: datetime = STOPPED_AT,
    job: JobKind = JobKind.PULL,
) -> None:
    """A job of the connection that failed at ``at`` with ``error`` (and ``error_kind`` ``kind``)."""
    queue = JobQueue(engine)
    job_id = queue.enqueue(job, CONNECTION, stream, priority=Priority.PULL, now=at - timedelta(minutes=1))
    assert job_id is not None
    queue.claim(job_id, at - timedelta(seconds=30))
    queue.fail(job_id, at, error, error_kind=kind)


def _api(**fake: Any) -> FakeGooglePlayApi:
    return FakeGooglePlayApi(developer=play_fake.docs_sample(), public_key=KEY.public_key(), **fake)


def _pulls(engine: Engine, api: FakeGooglePlayApi) -> ConnectionPulls:
    shipped = GooglePlayConnector()
    return ConnectionPulls(
        engine,
        Path("/nonexistent-lake"),
        lambda _: CREDENTIAL,
        lambda: {shipped.spec.id: shipped},
        transport=api,
    )


async def _recheck(engine: Engine, api: FakeGooglePlayApi) -> list[str]:
    pulls = _pulls(engine, api)
    shipped = GooglePlayConnector()
    return await recheck_stale_auth_errors(
        engine, lambda _: CREDENTIAL, lambda: {shipped.spec.id: shipped}, pulls.build
    )


def _status(engine: Engine) -> str | None:
    return ProjectStore(engine).connection_status(CONNECTION)


def _checked_at(engine: Engine) -> str | None:
    with engine.connect() as conn:
        value = conn.execute(
            select(connections.c.credential_checked_at).where(connections.c.connection_id == CONNECTION)
        ).scalar_one()
    return None if value is None else str(value)


async def test_an_old_optional_403_on_releases_is_cleared_when_the_test_passes(engine: Engine) -> None:
    """The regression: the key's only failure is the optional 403 on track releases (an edit)."""
    _stop(engine, "releases", LEGACY_RELEASES_STOP, None)
    api = _api(forbidden=frozenset({"edits"}))
    assert credential_hold(ProjectStore(engine))(CONNECTION)  # held before the start

    assert await _recheck(engine, api) == [CONNECTION]

    assert _status(engine) == "active"
    assert not credential_hold(ProjectStore(engine))(CONNECTION)
    assert api.seen  # the connection test really called Play with the saved key
    assert not any("edits" in url for url in api.seen)  # the test never asks the optional permission
    planned = {p.stream for p in _pulls(engine, api).plans()}
    assert {"reviews", "stats_installs"} <= planned  # its streams are planned again


async def test_a_current_permission_stop_on_an_optional_stream_is_cleared_too(engine: Engine) -> None:
    _stop(
        engine, "reviews", f"stopped: PermissionMissing: 403 (needs the {PERMISSION_RELEASES})", "permission"
    )
    assert await _recheck(engine, _api()) == [CONNECTION]
    assert _status(engine) == "active"


async def test_the_newest_stop_decides(engine: Engine) -> None:
    """An older optional 403 does not clear a newer required 403 (P15.03: a 401 is now re-tested, so the
    newer stop that must win is a required permission)."""
    _stop(engine, "releases", LEGACY_RELEASES_STOP, None, STOPPED_AT)
    _stop(engine, "vitals_daily", "stopped: AuthError: HTTP 401", None, STOPPED_AT + timedelta(hours=1))
    assert last_stopping_job(engine, CONNECTION) == ("vitals_daily", "auth")
    _stop(
        engine,
        "vitals_daily",
        "stopped: PermissionMissing: 403",
        "permission",
        STOPPED_AT + timedelta(hours=2),
    )
    assert last_stopping_job(engine, CONNECTION) == ("vitals_daily", "permission")
    api = _api()
    assert await _recheck(engine, api) == []
    assert _status(engine) == "auth_error"
    assert api.seen == []  # a required 403 waits for the panel's Test


async def test_a_401_stop_of_a_valid_key_is_tested_again(engine: Engine) -> None:
    """P15.03 (requirement changed, owner decision 2026-12-09): a 401 stop is re-tested, even on a
    connector with optional streams, and a passing key is active again."""
    _stop(engine, "releases", "stopped: AuthError: HTTP 401", "auth")
    api = _api()
    assert await _recheck(engine, api) == [CONNECTION]
    assert _status(engine) == "active"
    assert api.seen
    checked = _checked_at(engine)
    assert checked is not None  # P15.05: the passed re-test resolves the connection's 401
    with engine.connect() as conn:  # P15.31: the 401 keeps this test's time when a later test passes
        assert conn.execute(select(jobs.c.credential_checked_at)).scalars().all() == [checked]


@pytest.mark.parametrize(
    ("stream", "error", "kind"),
    [
        ("vitals_daily", "stopped: PermissionMissing: 403 (needs the 'View app information')", None),
        ("vitals_daily", "stopped: PermissionMissing: 403", "permission"),
        ("stats_installs", "stopped: PermissionMissing: 403 on the bucket", "permission"),
    ],
)
async def test_a_required_stop_is_not_tested_again(
    engine: Engine, stream: str, error: str, kind: str | None
) -> None:
    _stop(engine, stream, error, kind)
    api = _api()
    assert await _recheck(engine, api) == []
    assert _status(engine) == "auth_error"
    assert api.seen == []


async def test_a_failing_test_leaves_the_auth_error(engine: Engine) -> None:
    """The last stop was optional, but the key now fails a core permission: the hold stays."""
    _stop(engine, "releases", LEGACY_RELEASES_STOP, None)
    api = _api(forbidden=frozenset({"apps"}))
    assert await _recheck(engine, api) == []
    assert _status(engine) == "auth_error"
    assert api.seen  # it was tested


async def test_a_revoked_key_leaves_the_auth_error(engine: Engine) -> None:
    _stop(engine, "releases", LEGACY_RELEASES_STOP, None)
    assert await _recheck(engine, _api(revoked=True)) == []
    assert _status(engine) == "auth_error"


async def test_a_key_replaced_and_rejected_during_the_test_stays_on_auth_error(
    engine: Engine, master_key_file: Path
) -> None:
    """P11 review r1 regression: while the start test of saved key A waits, the user saves key B in the panel
    (``untested``) and B's panel test fails (``auth_error``). A's late pass must not make B ``active``."""
    _stop(engine, "releases", LEGACY_RELEASES_STOP, None)
    api = _api()
    pulls = _pulls(engine, api)
    shipped = GooglePlayConnector()
    store = ProjectStore(engine)

    class SlowA:
        def __init__(self, connector: Any) -> None:
            self.connector = connector

        async def test_connection(self, values: Any) -> None:
            await self.connector.test_connection(values)  # key A passes...
            # ...but its answer arrives after the user replaced it with B and B's panel test failed (401)
            Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine)).put(
                credential_record_id(CONNECTION), Secret('{"key": "B"}')
            )
            store.set_connection_status(CONNECTION, "untested")
            store.set_connection_status(CONNECTION, "auth_error")

    cleared = await recheck_stale_auth_errors(
        engine,
        lambda _: CREDENTIAL,
        lambda: {shipped.spec.id: shipped},
        lambda connector, values: SlowA(pulls.build(connector, values)),
    )
    assert cleared == []
    assert _status(engine) == "auth_error"
    assert credential_hold(store)(CONNECTION)


async def test_only_auth_error_connections_with_a_stop_are_tested(engine: Engine) -> None:
    api = _api()
    assert await _recheck(engine, api) == []  # auth_error but no stopping job (set by Test connection)
    _stop(engine, "releases", LEGACY_RELEASES_STOP, None)
    ProjectStore(engine).set_connection_status(CONNECTION, "disconnected")
    assert await _recheck(engine, api) == []
    assert _status(engine) == "disconnected"
    assert api.seen == []


async def test_a_done_or_transient_job_is_not_a_stop(engine: Engine) -> None:
    _stop(engine, "releases", LEGACY_RELEASES_STOP, None)
    _stop(
        engine,
        "vitals_daily",
        "HTTP 503 after 5 attempts",
        "transient_exhausted",
        STOPPED_AT + timedelta(hours=1),
    )
    assert last_stopping_job(engine, CONNECTION) == ("releases", "permission")


# --- P15.03: the periodic re-test of a 401 stop ----------------------------------------------------------

ASC_CONNECTION = "conn-asc"
T0 = datetime(2026, 12, 9, 0, 30, tzinfo=UTC)


class AscStub:
    """Like App Store Connect (no ``optional_permission_streams``); its test fails ``fails`` times first."""

    def __init__(self, fails: int | None) -> None:
        self.fails = fails  # None: always fails
        self.tested: list[datetime] = []
        self.now = T0

    async def test_connection(self, values: Any) -> None:
        self.tested.append(self.now)
        if self.fails is None or len(self.tested) <= self.fails:
            raise AuthError("HTTP 401 from api.appstoreconnect.apple.com")


def _asc(engine: Engine, master_key_file: Path) -> None:
    store = ProjectStore(engine)
    store.add_connection(ASC_CONNECTION, source="app_store_connect", level="account", display_name="ASC")
    store.set_connection_status(ASC_CONNECTION, "auth_error")
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine)).put(
        credential_record_id(ASC_CONNECTION), Secret('{"key": "A"}')
    )
    queue = JobQueue(engine)
    job_id = queue.enqueue(
        JobKind.PULL,
        ASC_CONNECTION,
        "customer_reviews",
        priority=Priority.PULL,
        now=T0 - timedelta(minutes=6),
    )
    assert job_id is not None
    queue.claim(job_id, T0 - timedelta(minutes=6))
    queue.fail(job_id, T0 - timedelta(minutes=5), "stopped: AuthError: HTTP 401", error_kind="auth")


async def _asc_round(engine: Engine, stub: AscStub, backoff: RecheckBackoff, at: datetime) -> list[str]:
    stub.now = at
    return await recheck_stale_auth_errors(
        engine, lambda _: {"key": "A"}, lambda: {"app_store_connect": stub}, lambda _c, _v: stub, backoff, at
    )


def _asc_status(engine: Engine) -> str | None:
    return ProjectStore(engine).connection_status(ASC_CONNECTION)


async def test_an_auth_error_from_a_401_recovers_through_the_periodic_test(
    engine: Engine, master_key_file: Path
) -> None:
    _asc(engine, master_key_file)
    stub, backoff = AscStub(fails=2), RecheckBackoff()

    assert await _asc_round(engine, stub, backoff, T0) == []  # tested, fails
    assert _asc_status(engine) == "auth_error"
    assert await _asc_round(engine, stub, backoff, T0 + timedelta(minutes=10)) == []  # waits 15 minutes
    assert await _asc_round(engine, stub, backoff, T0 + timedelta(minutes=15)) == []  # fails, waits 30
    assert await _asc_round(engine, stub, backoff, T0 + timedelta(minutes=40)) == []  # not due yet
    assert stub.tested == [T0, T0 + timedelta(minutes=15)]
    assert await _asc_round(engine, stub, backoff, T0 + timedelta(minutes=45)) == [ASC_CONNECTION]
    assert stub.tested == [T0, T0 + timedelta(minutes=15), T0 + timedelta(minutes=45)]
    assert _asc_status(engine) == "active"
    assert not credential_hold(ProjectStore(engine))(ASC_CONNECTION)
    assert _status(engine) == "auth_error"  # the Play connection has no stop: it is not tested


async def test_a_failing_401_retest_backs_off_doubling_to_six_hours(
    engine: Engine, master_key_file: Path
) -> None:
    _asc(engine, master_key_file)
    stub, backoff = AscStub(fails=None), RecheckBackoff()
    at = T0
    end = T0 + timedelta(days=2)
    while at <= end:  # a round every 5 minutes for two days
        await _asc_round(engine, stub, backoff, at)
        at += timedelta(minutes=5)
    gaps = [b - a for a, b in zip(stub.tested, stub.tested[1:], strict=False)]
    minutes = [int(g.total_seconds() // 60) for g in gaps]
    assert minutes[:6] == [15, 30, 60, 120, 240, 360]
    assert all(g == RECHECK_MAX_GAP for g in gaps[5:])
    assert _asc_status(engine) == "auth_error"


async def test_a_replaced_credential_resets_the_backoff(engine: Engine, master_key_file: Path) -> None:
    _asc(engine, master_key_file)
    stub, backoff = AscStub(fails=None), RecheckBackoff()
    await _asc_round(engine, stub, backoff, T0)
    await _asc_round(engine, stub, backoff, T0 + timedelta(minutes=15))  # next one waits 30 minutes
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine)).put(
        credential_record_id(ASC_CONNECTION), Secret('{"key": "B"}')
    )
    await _asc_round(engine, stub, backoff, T0 + timedelta(minutes=20))  # the new record is due at once
    assert stub.tested[-1] == T0 + timedelta(minutes=20)


async def test_a_401_retest_never_activates_a_credential_replaced_meanwhile(
    engine: Engine, master_key_file: Path
) -> None:
    _asc(engine, master_key_file)
    store = ProjectStore(engine)

    class ReplacedDuringTest(AscStub):
        async def test_connection(self, values: Any) -> None:
            await super().test_connection(values)  # key A passes...
            Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine)).put(
                credential_record_id(ASC_CONNECTION), Secret('{"key": "B"}')
            )  # ...after the user saved key B, whose panel test failed
            store.set_connection_status(ASC_CONNECTION, "untested")
            store.set_connection_status(ASC_CONNECTION, "auth_error")

    assert await _asc_round(engine, ReplacedDuringTest(fails=0), RecheckBackoff(), T0) == []
    assert _asc_status(engine) == "auth_error"


async def test_the_loop_runs_rounds_until_stopped(engine: Engine, master_key_file: Path) -> None:
    _asc(engine, master_key_file)
    stop = asyncio.Event()

    class StopsAfterThird(AscStub):
        async def test_connection(self, values: Any) -> None:
            if len(self.tested) == 2:
                stop.set()  # the round still activates; the loop then ends
            await super().test_connection(values)

    stub = StopsAfterThird(fails=2)
    clock = iter(T0 + timedelta(minutes=m) for m in range(0, 10_000, 5))

    def now() -> datetime:
        stub.now = next(clock)
        return stub.now

    await asyncio.wait_for(
        recheck_auth_errors_loop(
            engine,
            lambda _: {"key": "A"},
            lambda: {"app_store_connect": stub},
            lambda _c, _v: stub,
            stop,
            clock=now,
            poll=timedelta(milliseconds=1),
        ),
        timeout=30,
    )
    assert stub.tested == [T0, T0 + timedelta(minutes=15), T0 + timedelta(minutes=45)]
    assert _asc_status(engine) == "active"


# --- the app re-tests on start ----------------------------------------------------------------------------


class PlayOnFake(GooglePlayConnector):
    """The shipped Play connector, wired to the fake API (the app builds connectors without a transport)."""

    api: ClassVar[FakeGooglePlayApi]

    def __init__(self, credential: Any = None, *, now: Any = None) -> None:
        super().__init__(credential, transport=type(self).api, now=now)


def test_the_app_clears_the_stale_auth_error_on_start(
    data_dir: Path, master_key_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mia.app.SCHEDULER_POLL", timedelta(milliseconds=50))
    before = open_state(state_path(data_dir))
    ProjectStore(before).create_project("Pilot", project_id=PROJECT)
    store = ProjectStore(before)
    store.add_connection(CONNECTION, source="google_play", level="account", display_name="Google Play")
    store.set_connection_status(CONNECTION, "auth_error")
    store.bind(PROJECT, CONNECTION, "store_app", MAGIC_WEATHER)
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(before)).put(
        credential_record_id(CONNECTION), Secret(json.dumps(CREDENTIAL))
    )
    _stop(before, "releases", LEGACY_RELEASES_STOP, None)
    with before.begin() as conn:  # the old version left no error_kind
        conn.execute(update(jobs).values(error_kind=None))
    before.dispose()

    PlayOnFake.api = _api(forbidden=frozenset({"edits"}))
    app = create_app(scheduler=True)
    app.state.source_connectors = {"google_play": PlayOnFake()}
    with TestClient(app):
        engine = app.state.state_engine
        deadline = time.monotonic() + 60
        while ProjectStore(engine).connection_status(CONNECTION) != "active":
            assert time.monotonic() < deadline, "the stale auth_error was not cleared on start"
            time.sleep(0.05)
