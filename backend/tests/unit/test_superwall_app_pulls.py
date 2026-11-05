# SPDX-License-Identifier: AGPL-3.0-only

"""P11.15: Superwall's ``paywall_configs`` stream pulls through the app.

The app's pull handler (``ConnectionPulls``) runs every stream ``connector.yaml`` declares, so the
full-snapshot ``paywall_configs`` stream reaches the lake with the fake API like the Query API streams. A
stream the connector does not know is a ``ConnectorError`` (``UnknownStream``) that stops the job at once,
not a ``KeyError`` the scheduler would retry as transient.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.connectors.base import ConnectorError, UnknownStream, job_signal, make_client
from mia.connectors.base.spec import Cursor
from mia.connectors.pulls import ConnectionPulls
from mia.connectors.superwall import SuperwallConnector
from mia.connectors.superwall.connector import DOCS_APP
from mia.connectors.superwall.fake import FakeSuperwallApi, docs_credential
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter
from mia.scheduler import Job, JobKind, JobStatus, Priority, StopJob
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
WINDOW = (date(2026, 1, 8), date(2026, 1, 9))
PROJECT = "pilot"
CONNECTION = "conn-sw"


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("Pilot", project_id=PROJECT)
    store.add_connection(
        CONNECTION, source="superwall", level="project", display_name="Superwall", owner_project_id=PROJECT
    )
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )
    yield opened
    opened.dispose()


def _pulls(engine: Engine, lake: Path, api: FakeSuperwallApi) -> ConnectionPulls:
    shipped = SuperwallConnector()
    return ConnectionPulls(
        engine,
        lake,
        lambda _connection_id: docs_credential(),
        lambda: {shipped.spec.id: shipped},
        lambda _engine: None,
        transport=api,
        clock=lambda: NOW,
    )


def _job(stream: str, window: tuple[date, date] | None) -> Job:
    start, end = window if window is not None else (None, None)
    return Job(1, JobKind.PULL, CONNECTION, stream, start, end, Priority.PULL, 1, JobStatus.RUNNING)


async def test_a_planned_paywall_configs_pull_reaches_the_lake(engine: Engine, data_dir: Path) -> None:
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake, FakeSuperwallApi())
    planned = {p.stream for p in pulls.plans() if p.source_id == CONNECTION}
    assert "paywall_configs" in planned  # the scheduler plans the declared full-snapshot stream
    await pulls.handlers()[JobKind.PULL](_job("paywall_configs", None))
    (record,) = [r for r in LakeIndex.read(lake).pulls if r.stream == "paywall_configs"]
    assert (record.source, record.account_id, record.status, record.rows) == (
        "superwall", DOCS_APP, "written", 8
    )  # fmt: skip


async def test_every_declared_superwall_stream_pulls_through_the_app(engine: Engine, data_dir: Path) -> None:
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake, FakeSuperwallApi())
    spec = SuperwallConnector().spec
    for declared in spec.streams:
        dated = declared.cursor is Cursor.DATE_WINDOW
        await pulls.handlers()[JobKind.PULL](_job(declared.name, WINDOW if dated else None))
    pulled = {r.stream for r in LakeIndex.read(lake).pulls if r.source == "superwall"}
    assert pulled == {s.name for s in spec.streams}


async def test_an_unknown_stream_is_a_connector_error_that_stops_the_job(tmp_path: Path) -> None:
    api = FakeSuperwallApi()
    connector = SuperwallConnector(docs_credential(), transport=api, now=lambda: NOW)
    client = make_client(connector.egress_domains, api)
    writer = LakeWriter(tmp_path / "lake")
    with pytest.raises(UnknownStream) as pulled:
        await connector.pull_stream_to_lake(client, writer, "no_such_stream", *WINDOW)
    assert isinstance(pulled.value, ConnectorError)
    assert not isinstance(pulled.value, KeyError)
    assert isinstance(job_signal(pulled.value), StopJob)  # not retried as transient
    with pytest.raises(UnknownStream):
        await connector.backfill_to_lake(client, writer, "paywall_configs", WINDOW[1])
