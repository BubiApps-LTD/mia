# SPDX-License-Identifier: AGPL-3.0-only

"""KARAR root cause (KARAR-R2-1): a deleted account takes its parts out of the warehouse.

A GA4 ``agent_reports`` pull's account is ``<property>:<report_def_id>``: its id comes from the agent's
definitions (saved or not), so neither the connection's credential nor its bindings name it, and lakes
written before revision 0023 hold no record of it. Deleting a project used to leave such pulls published
(``core.ga4_report_rows`` with ``project_id`` NULL, visible to the portfolio). An account and its parts are
now one family (``mia.lake.accounts``): the warehouse cuts a part off with its deleted account, and an
account whose part a remaining connection holds is kept.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pytest
from sqlalchemy import Engine

from mia.connectors.base import make_client
from mia.connectors.ga4.connector import Ga4Connector
from mia.connectors.ga4.custom import AGENT_SCHEMA, AGENT_STREAM, agent_account, parse_definition
from mia.connectors.ga4.fake import DOCS_PROPERTY, FakeGa4Api, docs_credential, docs_key, docs_sample
from mia.connectors.ga4.reports import QuotaGuard
from mia.connectors.pulls import named_lake_accounts
from mia.lake.accounts import account_family, part_account
from mia.lake.manifest import LakeIndex, PullRecord
from mia.lake.writer import LakeWriter, PullMeta
from mia.state import open_state, state_path
from mia.state.connections import record_lake_account
from mia.state.project_deletion import delete_project
from mia.state.projects import DeletedAccount, ProjectStore
from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
from mia.warehouse.graph import models_dir
from mia.warehouse.lakemeta import without_deleted

OWN = "conn-ga4-gone"
OTHER = "conn-ga4-other"
NOW = datetime(2026, 1, 10, 18, 30, tzinfo=UTC)


@pytest.fixture
def engine(data_dir: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("Gone", project_id="p-gone")
    store.create_project("Stay", project_id="p-stay")
    store.add_connection(OWN, source="ga4", level="project", display_name="GA4", owner_project_id="p-gone")
    store.bind("p-gone", OWN, "ga4_property", DOCS_PROPERTY)
    yield opened
    opened.dispose()


def _no_credential(_cid: str) -> dict[str, str]:
    raise LookupError("none")


def _delete(engine: Engine) -> tuple[DeletedAccount, ...]:
    shipped = Ga4Connector()
    named = named_lake_accounts(engine, _no_credential, lambda: {"ga4": shipped})
    delete_project(engine, "p-gone", named_accounts=named)
    return ProjectStore(engine).snapshot().deleted_accounts


def test_a_historical_agent_report_pull_leaves_with_its_project(engine: Engine, data_dir: Path) -> None:
    lake = data_dir / "lake"
    writer = LakeWriter(lake, clock=lambda: datetime(2026, 1, 1, tzinfo=UTC))
    for account in (DOCS_PROPERTY, agent_account(DOCS_PROPERTY, "agent_abc")):
        stream = "default_report" if account == DOCS_PROPERTY else AGENT_STREAM
        writer.write_pull(
            PullMeta(source="ga4", stream=stream, account_id=account, api_version="v1beta"),
            AGENT_SCHEMA,
            [],
        )
    deleted = _delete(engine)
    left = without_deleted(LakeIndex.read(lake).pulls, deleted)
    assert [(r.stream, r.account_id) for r in left] == []


async def test_an_unsaved_agent_report_leaves_the_warehouse_with_its_project(
    engine: Engine, data_dir: Path
) -> None:
    """The MCP tool's answer, never saved and never recorded: its rows leave ``core`` with the project."""
    lake = data_dir / "lake"
    key = docs_key()
    api = FakeGa4Api(properties=docs_sample(), public_key=key.public_key())
    connector = Ga4Connector(docs_credential(key), transport=api, now=lambda: NOW)
    report = parse_definition(
        {
            "dimensions": ["date", "countryId", "platform"],
            "metrics": ["activeUsers", "newUsers"],
            "start_date": "2026-01-05",
            "end_date": "2026-01-07",
        },
        today=NOW.date(),
    )
    record = (await connector.pull_agent_report_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(lake), DOCS_PROPERTY, report, NOW.date(),
        quota=QuotaGuard(),
    )).record  # fmt: skip
    assert record.account_id == part_account(DOCS_PROPERTY, report.report_def_id)
    sql = "SELECT count(*) FROM core.ga4_report_rows"
    with _build(engine, data_dir) as conn:
        assert conn.execute(sql + " WHERE project_id = 'p-gone'").fetchone()[0] > 0  # type: ignore[index]

    _delete(engine)

    with _build(engine, data_dir) as conn:
        assert conn.execute(sql).fetchone() == (0,)  # neither with the project nor unassigned
        assert conn.execute("SELECT count(*) FROM meta.pulls WHERE source = 'ga4'").fetchone() == (0,)
    assert LakeIndex.read(lake).pulls[0].pull_id == record.pull_id  # the raw pull stays (U-04)


def test_a_part_a_remaining_connection_holds_keeps_its_account(engine: Engine) -> None:
    """Another project's connection pulled an agent report of the property: the property family stays."""
    store = ProjectStore(engine)
    store.add_connection(OTHER, source="ga4", level="account", display_name="GA4 shared")
    assert record_lake_account(engine, OTHER, "ga4", agent_account(DOCS_PROPERTY, "agent_shared"))
    assert _delete(engine) == ()


def test_a_deleted_account_cuts_off_only_its_own_parts() -> None:
    moment = datetime(2026, 1, 5, tzinfo=UTC)
    deleted = [DeletedAccount("ga4", "111", moment)]
    stamp = datetime(2026, 1, 1, tzinfo=UTC)

    assert account_family("111:agent_a:x") == ("111:agent_a:x", "111:agent_a", "111")
    assert account_family("111") == ("111",)
    assert part_account("111", "agent_a") == "111:agent_a"

    def record(source: str, account: str, at: datetime = stamp) -> PullRecord:
        return PullRecord(
            pull_id=f"{source}-{account}-{at.day}",
            source=source,
            stream="s",
            account_id=account,
            pulled_at=at,
            window_start=date(2026, 1, 1),
            window_end=date(2026, 1, 1),
            source_revision=None,
            complete=True,
            api_version="v1",
            content_hash="h",
            rows=0,
            status="empty",
            same_as=None,
        )

    pulls = [
        record("ga4", "111"),
        record("ga4", "111:agent_a"),
        record("ga4", "1112:agent_a"),  # another property sharing the prefix digits
        record("ga4", "222:agent_a"),
        record("adapty", "111:agent_a"),  # another source
        record("ga4", "111:agent_a", datetime(2026, 1, 9, tzinfo=UTC)),  # pulled after the deletion
    ]
    left = [(r.source, r.account_id, r.pulled_at.day) for r in without_deleted(pulls, deleted)]
    assert left == [("ga4", "1112:agent_a", 1), ("ga4", "222:agent_a", 1), ("adapty", "111:agent_a", 1),
                    ("ga4", "111:agent_a", 9)]  # fmt: skip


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
