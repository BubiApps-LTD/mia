# SPDX-License-Identifier: AGPL-3.0-only

"""P22 review r1 (P22-R0-3): a read key an earlier version saved on a demo connection never reaches a
provider.

Before P22.06 the panel took a key for a demo connection; the upgrade keeps the demo marker and the sealed
key. The scheduler plans no pull of that connection and a pull already queued stops without decrypting the
key, so no call leaves MIA for it (the panel's Test and discovery and MCP ``connection_test`` and
``connection_discover`` are covered in ``test_connections_api.py`` and ``test_mcp_connection_test.py``).
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.app_store_connect import fake as asc_fake
from mia.connectors.pulls import ConnectionPulls
from mia.scheduler import Job, JobKind, JobStatus, Priority, StopJob
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.demo import DEMO_CREDENTIAL_REFUSAL, mark_demo_connections
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

PROJECT = "pilot"
CONNECTION = "conn-asc"
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
KEY = asc_fake.docs_key()


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("Pilot", project_id=PROJECT)
    store.add_connection(CONNECTION, source="app_store_connect", level="account", display_name="ASC")
    store.set_connection_status(CONNECTION, "active")
    store.bind(PROJECT, CONNECTION, "store_app", "1584931234")
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )
    yield opened
    opened.dispose()


def _pulls(
    engine: Engine, api: asc_fake.FakeAppStoreConnectApi, lake: Path, asked: list[str]
) -> ConnectionPulls:
    credential = asc_fake.docs_credential(KEY)

    def read(connection_id: str) -> dict[str, str]:
        asked.append(connection_id)
        return credential

    shipped = AppStoreConnectConnector()
    return ConnectionPulls(
        engine, lake, read, lambda: {shipped.spec.id: shipped}, transport=api, clock=lambda: NOW
    )


async def test_a_demo_connection_with_a_saved_key_is_neither_planned_nor_pulled(
    engine: Engine, data_dir: Path
) -> None:
    api = asc_fake.FakeAppStoreConnectApi(team=asc_fake.docs_sample(), public_key=KEY.public_key())
    asked: list[str] = []
    pulls = _pulls(engine, api, data_dir / "lake", asked)
    assert any(p.source_id == CONNECTION for p in pulls.plans())  # a real connection: planned

    mark_demo_connections(engine, [CONNECTION])  # the upgrade keeps the marker and the sealed key
    assert not any(p.source_id == CONNECTION for p in pulls.plans())
    job = Job(
        1, JobKind.PULL, CONNECTION, "sales_summary_daily", None, None, Priority.PULL, 1, JobStatus.RUNNING
    )
    with pytest.raises(StopJob, match=DEMO_CREDENTIAL_REFUSAL):
        await pulls.handlers()[JobKind.PULL](job)
    assert asked == []  # the key was never decrypted
    assert api.seen == []
