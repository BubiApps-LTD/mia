# SPDX-License-Identifier: AGPL-3.0-only

"""KARAR review r1: a deleted project's own data leaves the warehouse, while its raw lake files stay.

Removing the bindings alone left the rows of the project's own connection in the warehouse with
``project_id = NULL`` (``core.paywall_events`` left-joins the bindings), so a portfolio query still found
them. Deleting a project now records the lake accounts its own connections pulled (and the parts they bound)
as deleted up to that moment; every warehouse build leaves their pulls out of the ``raw`` views and
``meta.pulls``. An account another remaining connection also pulls or binds stays, and a pull made after
the deletion (the account connected again) is published as usual.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest
from sqlalchemy import Engine

from mia.connectors.base import make_client
from mia.connectors.base.http import Request, Response
from mia.connectors.pulls import ConnectionPulls, named_lake_accounts
from mia.connectors.superwall import SuperwallConnector
from mia.connectors.superwall.connector import DOCS_APP
from mia.connectors.superwall.fake import FakeSuperwallApi, docs_credential
from mia.lake.compaction import Compactor
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter, PullMeta
from mia.scheduler import Job, JobKind, JobStatus, Priority
from mia.scheduler.runner import StopJob
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.project_deletion import delete_project
from mia.state.projects import DeletedAccount, ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key
from mia.warehouse import attach_lake, catalog_dir, load_catalog, load_models, rebuild_warehouse
from mia.warehouse.graph import models_dir

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
WINDOW = (date(2026, 1, 8), date(2026, 1, 9))
OWN = "conn-sw-gone"


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    for pid in ("p-gone", "p-stay"):
        store.create_project(pid.title(), project_id=pid)
    _connection(opened, master_key_file, OWN, "p-gone")
    store.bind("p-gone", OWN, "superwall_app", DOCS_APP)
    yield opened
    opened.dispose()


def _connection(engine: Engine, key_file: Path, connection_id: str, owner: str | None) -> None:
    ProjectStore(engine).add_connection(
        connection_id,
        source="superwall",
        level="account" if owner is None else "project",
        display_name="Superwall",
        owner_project_id=owner,
    )
    Vault(load_master_key(key_file).key, SqliteRecordStore(engine)).put(
        credential_record_id(connection_id), Secret("{}")
    )


async def _pull_through_the_app(engine: Engine, lake: Path, connection_id: str) -> None:
    shipped = SuperwallConnector()
    pulls = ConnectionPulls(
        engine,
        lake,
        lambda _connection_id: docs_credential(),
        lambda: {shipped.spec.id: shipped},
        lambda _engine: None,
        transport=FakeSuperwallApi(),
        clock=lambda: NOW,
    )
    job = Job(1, JobKind.PULL, connection_id, "events", *WINDOW, Priority.PULL, 1, JobStatus.RUNNING)
    await pulls.handlers()[JobKind.PULL](job)


def _build(engine: Engine, data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "check.duckdb"
    rebuild_warehouse(
        data_dir / "lake",
        target,
        load_models(models_dir()),
        load_catalog(catalog_dir()),
        ProjectStore(engine).snapshot(),
    )
    return duckdb.connect(str(target), read_only=True)


def _rows(conn: duckdb.DuckDBPyConnection, sql: str) -> int:
    return int(conn.execute(sql).fetchone()[0])  # type: ignore[index]


PAYWALL = "SELECT count(*) FROM core.paywall_events WHERE provider = 'superwall'"
PULLS = "SELECT count(*) FROM meta.pulls WHERE source = 'superwall'"


async def test_the_deleted_projects_own_data_leaves_the_warehouse(engine: Engine, data_dir: Path) -> None:
    lake = data_dir / "lake"
    await _pull_through_the_app(engine, lake, OWN)
    with _build(engine, data_dir) as conn:
        assert _rows(conn, PAYWALL + " AND project_id = 'p-gone'") > 0
    files = LakeIndex.read(lake).live_files()

    delete_project(engine, "p-gone")

    with _build(engine, data_dir) as conn:
        assert _rows(conn, PAYWALL) == 0  # neither with the project nor unassigned
        assert _rows(conn, "SELECT count(*) FROM raw.superwall__events") == 0
        assert _rows(conn, PULLS) == 0
    assert LakeIndex.read(lake).live_files() == files  # raw files are never touched (U-04)
    assert all(f.absolute(lake).exists() for f in files)


async def test_a_pull_written_before_the_record_existed_is_left_out_by_its_binding(
    engine: Engine, data_dir: Path
) -> None:
    """Lakes pulled by an earlier version: the owned connection's bound parts name its accounts."""
    api = FakeSuperwallApi()
    connector = SuperwallConnector(docs_credential(), transport=api, now=lambda: NOW)
    await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(data_dir / "lake"), "events", *WINDOW
    )
    delete_project(engine, "p-gone")
    with _build(engine, data_dir) as conn:
        assert _rows(conn, PAYWALL) == 0


async def test_an_account_a_remaining_connection_pulls_stays(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    lake = data_dir / "lake"
    _connection(engine, master_key_file, "conn-sw-shared", None)
    ProjectStore(engine).bind("p-stay", "conn-sw-shared", "superwall_app", DOCS_APP)
    await _pull_through_the_app(engine, lake, OWN)
    await _pull_through_the_app(engine, lake, "conn-sw-shared")
    delete_project(engine, "p-gone")
    with _build(engine, data_dir) as conn:
        assert _rows(conn, PAYWALL) > 0
        assert _rows(conn, PAYWALL + " AND project_id IS DISTINCT FROM 'p-stay'") == 0


async def test_a_pull_after_the_deletion_is_published_again(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    lake = data_dir / "lake"
    await _pull_through_the_app(engine, lake, OWN)
    with _build(engine, data_dir) as conn:
        one_run = _rows(conn, PULLS)
    delete_project(engine, "p-gone")
    _connection(engine, master_key_file, "conn-sw-again", "p-stay")
    ProjectStore(engine).bind("p-stay", "conn-sw-again", "superwall_app", DOCS_APP)
    await _pull_through_the_app(engine, lake, "conn-sw-again")
    with _build(engine, data_dir) as conn:
        assert _rows(conn, PAYWALL + " AND project_id = 'p-stay'") > 0
        assert _rows(conn, PULLS) == one_run  # only the new run's pulls; the deleted project's stay out


# --- KARAR review r2 ----------------------------------------------------------------------------------------


def test_a_compaction_file_serves_only_the_rows_of_its_published_pulls(tmp_path: Path) -> None:
    """A compaction file holding a deleted account's earlier pull serves only the later pull's rows."""
    lake = tmp_path / "lake"
    fields: list[pa.Field[pa.DataType]] = [
        pa.field("source_date", pa.date32()),
        pa.field("key", pa.string()),
    ]
    schema = pa.schema(fields)
    moments = iter(datetime(2026, 10, d, 12, tzinfo=UTC) for d in (2, 20))
    writer = LakeWriter(lake, clock=lambda: next(moments))
    meta = PullMeta(source="adapty", stream="paywall_events", account_id="app-1", api_version="v1")
    for key in ("before", "after"):
        batch = pa.RecordBatch.from_pylist([{"source_date": date(2026, 10, 1), "key": key}], schema=schema)
        writer.write_pull(meta, schema, [batch])
    report = Compactor(lake, clock=lambda: datetime(2026, 12, 20, tzinfo=UTC)).compact()
    assert len(report.compacted) == 1  # both pulls now live in one compaction file
    deleted = [DeletedAccount("adapty", "app-1", datetime(2026, 10, 10, tzinfo=UTC))]
    with duckdb.connect() as conn:
        attach_lake(conn, lake, {}, deleted)
        assert conn.execute("SELECT key FROM raw.adapty__paywall_events").fetchall() == [("after",)]
        assert conn.execute("SELECT count(*) FROM raw.published_pulls").fetchone() == (1,)


SECOND_APP = "4022"


async def test_an_older_installations_unbound_account_leaves_with_the_project(
    engine: Engine, data_dir: Path
) -> None:
    """Pulled before revision 0023: the credential names an application the connection never bound."""
    api = FakeSuperwallApi()
    for _, rows in api.tables.values():
        rows += [{**r, "applicationId": SECOND_APP} for r in rows if str(r["applicationId"]) == DOCS_APP]
    credential = docs_credential(application_ids=f"{DOCS_APP},{SECOND_APP}")
    connector = SuperwallConnector(credential, transport=api, now=lambda: NOW)
    await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(data_dir / "lake"), "events", *WINDOW
    )
    with _build(engine, data_dir) as conn:
        assert _rows(conn, PAYWALL + f" AND account_id = '{SECOND_APP}'") > 0
    shipped = SuperwallConnector()
    named = named_lake_accounts(engine, lambda _connection_id: credential, lambda: {shipped.spec.id: shipped})
    delete_project(engine, "p-gone", named_accounts=named)
    with _build(engine, data_dir) as conn:
        assert _rows(conn, PAYWALL) == 0


def test_the_panel_names_the_credentials_accounts_when_it_deletes(data_dir: Path) -> None:
    """The app hands the deletion the accounts each saved credential names (U-08: in the writer)."""
    from fastapi.testclient import TestClient

    from mia.app import create_app

    with TestClient(create_app()) as client:
        named = client.app.state.named_lake_accounts  # type: ignore[attr-defined]
        assert named("conn-unknown") == ()


class _DeletingApi:
    """The Query API that deletes the connection's project while the pull waits for its answer."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._api = FakeSuperwallApi()
        self._deleted = False

    async def __call__(self, request: Request) -> Response:
        if not self._deleted:
            self._deleted = True
            delete_project(self._engine, "p-gone")
        return await self._api(request)


async def test_a_pull_running_when_its_project_is_deleted_writes_nothing(
    engine: Engine, data_dir: Path
) -> None:
    lake = data_dir / "lake"
    shipped = SuperwallConnector()
    pulls = ConnectionPulls(
        engine,
        lake,
        lambda _connection_id: docs_credential(),
        lambda: {shipped.spec.id: shipped},
        lambda _engine: None,
        transport=_DeletingApi(engine),
        clock=lambda: NOW,
    )
    job = Job(1, JobKind.PULL, OWN, "events", *WINDOW, Priority.PULL, 1, JobStatus.RUNNING)
    with pytest.raises(StopJob):
        await pulls.handle(job)
    assert LakeIndex.read(lake).pulls == ()
    with _build(engine, data_dir) as conn:
        assert _rows(conn, PAYWALL) == 0
