# SPDX-License-Identifier: AGPL-3.0-only

"""Regression test for P14.12: RevenueCat chart measures are identified by name.

RevenueCat's ``chart_data`` measures carry no stable id, only a display name, and their position in the
answer moved when RevenueCat split churn into voluntary and involuntary churn (2026-10-28). The scheduled
pull re-reads only its 30-day restatement window, so before this fix older days kept the old layout and
``measure_index`` 2 meant 'Churn Rate' on old days and 'Voluntary Churned Actives' on new ones.

Pull 1 covers D1..D40 with [Actives, Churned Actives, Churn Rate]; pull 2 covers the last 30 days with
[Actives, Churned Actives, Voluntary, Involuntary, Churn Rate]. Then (a) the charts stream plans a re-read of
its whole backfill depth, which runs even though the lake already holds those days; (b) after that re-read
``core.vendor_charts`` has one measure name per chart and measure_index over every day, and 'Churn Rate' is
one series over D1..D40; (c) the catalog keys of ``core.vendor_charts`` and its versions name the measure by
``measure_name``.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest
from sqlalchemy import Engine

from mia.connectors.pulls import ConnectionPulls
from mia.connectors.revenuecat import RevenueCatConnector
from mia.connectors.revenuecat.fake import FakeProject, FakeRevenueCatApi
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot, ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from tests._versions_oracle import rebuild_checked

PROJECT = "pilot"
RC_PROJECT = "proj1ab2c3d4"
CREDENTIAL = {"secret_key": "sk_fixture_not_a_real_key"}
D1 = date(2026, 1, 1)
DAYS = [D1 + timedelta(days=i) for i in range(40)]  # D1..D40
NOW = datetime.combine(DAYS[-1] + timedelta(days=1), datetime.min.time(), tzinfo=UTC) + timedelta(hours=18)
OLD = ["Actives", "Churned Actives", "Churn Rate"]
NEW = ["Actives", "Churned Actives", "Voluntary Churned Actives", "Involuntary Churned Actives", "Churn Rate"]


def _churn(measures: list[str]) -> dict[str, Any]:
    """A churn chart answer over D1..D40 in the given measure layout (synthetic values)."""
    values = []
    for d in DAYS:
        cohort = int(datetime.combine(d, datetime.min.time(), tzinfo=UTC).timestamp())
        for i, name in enumerate(measures):
            value = 4.5 if name == "Churn Rate" else 100 + i
            values.append({"cohort": cohort, "measure": i, "value": value, "incomplete": False})
    return {
        "object": "chart_data", "category": "churn", "display_name": "Churn", "resolution": "day",
        "yaxis_currency": None, "last_computed_at": int(NOW.timestamp()),
        "measures": [
            {"display_name": n, "description": f"RevenueCat's definition of {n}", "unit": "%" if "Rate" in n
             else "#", "decimals": 2}
            for n in measures
        ],
        "values": values,
    }  # fmt: skip


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("Pilot", project_id=PROJECT)
    store.add_connection(
        "conn-rc", source="revenuecat", level="project", display_name="RevenueCat", owner_project_id=PROJECT
    )
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id("conn-rc"), Secret("{}")
    )
    store.bind(PROJECT, "conn-rc", "rc_project", RC_PROJECT)
    yield opened
    opened.dispose()


def _pulls(engine: Engine, lake: Path, api: FakeRevenueCatApi) -> ConnectionPulls:
    shipped = RevenueCatConnector()
    return ConnectionPulls(
        engine,
        lake,
        lambda _cid: CREDENTIAL,
        lambda: {"revenuecat": shipped},
        transport=api,
        clock=lambda: NOW,
    )


def _job(kind: JobKind, window: tuple[date, date], job_id: int = 1) -> Job:
    return Job(job_id, kind, "conn-rc", "charts", *window, Priority.PULL, 1, JobStatus.RUNNING)


def _charts_backfill(engine: Engine) -> list[Job]:
    return [
        j for j in JobQueue(engine).jobs(kind=JobKind.BACKFILL, source_id="conn-rc") if j.stream == "charts"
    ]


def _build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    created = datetime(2026, 1, 1, tzinfo=UTC)
    snapshot = ProjectSnapshot(
        projects=(Project(PROJECT, "Pilot", (), None, None, created),),
        connections=(Connection("conn-rc", "revenuecat", "project", PROJECT, "RevenueCat", "active", None),),
        bindings=(Binding(PROJECT, "conn-rc", "revenuecat", "rc_project", RC_PROJECT, "manual"),),
    )
    target = data_dir / "mia.duckdb"
    rebuild_checked(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), snapshot
    )
    return duckdb.connect(str(target), read_only=True)


async def test_a_measure_layout_change_rereads_the_whole_history_and_core_keys_measures_by_name(
    engine: Engine, data_dir: Path
) -> None:
    lake = data_dir / "lake"
    project = FakeProject(RC_PROJECT, "Pilot", charts={"churn": _churn(OLD)})
    api = FakeRevenueCatApi(projects=[project])
    pulls = _pulls(engine, lake, api)
    handle = pulls.handlers()[JobKind.PULL]

    # pull 1: D1..D40 in the old layout; nothing to compare with, so no re-read is planned
    await handle(_job(JobKind.PULL, (DAYS[0], DAYS[-1])))
    assert _charts_backfill(engine) == []

    # RevenueCat inserts the voluntary/involuntary split; the scheduled pull re-reads only its last 30 days
    project.charts["churn"] = _churn(NEW)
    await handle(_job(JobKind.PULL, (DAYS[10], DAYS[-1]), job_id=2))

    # (a) the layout change plans a re-read of the stream's whole backfill depth
    declared = RevenueCatConnector().spec.stream("charts")
    planned = _charts_backfill(engine)
    assert planned, "a measure layout change must plan a full-depth charts re-read"
    newest = NOW.date() - timedelta(days=declared.schedule.publication_lag_days)
    assert min(j.window_start for j in planned if j.window_start) == NOW.date() - timedelta(
        days=declared.backfill_depth_days
    )
    assert max(j.window_end for j in planned if j.window_end) == newest
    days = {
        d for j in planned if j.window_start and j.window_end for d in _range(j.window_start, j.window_end)
    }
    assert set(DAYS) <= days
    # the re-read chunks run although the lake already holds their days (they restate, not backfill)
    for n, job in enumerate(sorted(planned, key=lambda j: j.window_start or D1), start=10):
        assert job.window_start is not None
        assert job.window_end is not None
        await pulls.handlers()[JobKind.BACKFILL](
            Job(
                n,
                JobKind.BACKFILL,
                "conn-rc",
                "charts",
                job.window_start,
                job.window_end,
                Priority.BACKFILL,
                1,
                JobStatus.RUNNING,
            )
        )
    # a restated chunk pulled once is not restated again, and the new layout plans nothing more
    before = len(_charts_backfill(engine))
    pulls.plans()
    assert len([j for j in _charts_backfill(engine) if j.status is JobStatus.QUEUED]) <= before

    # (b) every stored day is in the new layout: one name per measure_index, Churn Rate one series
    conn = _build(data_dir)
    names = conn.execute(
        "SELECT measure_index, count(DISTINCT measure_name) FROM core.vendor_charts"
        " WHERE provider = 'revenuecat' AND chart_name = 'churn' GROUP BY measure_index"
    ).fetchall()
    assert names
    assert all(n == 1 for _i, n in names)
    per_day = conn.execute(
        "SELECT count(*) FROM (SELECT source_date, measure_index FROM core.vendor_charts"
        " WHERE chart_name = 'churn' GROUP BY ALL HAVING count(DISTINCT measure_name) > 1)"
    ).fetchone()
    assert per_day == (0,)
    series = conn.execute(
        "SELECT source_date, measure_index FROM core.vendor_charts"
        " WHERE chart_name = 'churn' AND measure_name = 'Churn Rate' ORDER BY source_date"
    ).fetchall()
    assert [d for d, _i in series] == DAYS
    assert {i for _d, i in series} == {4}
    described = conn.execute(
        "SELECT DISTINCT measure_description FROM core.vendor_charts WHERE measure_name = 'Churn Rate'"
    ).fetchall()
    assert described == [("RevenueCat's definition of Churn Rate",)]


async def test_a_refused_segmentation_neither_stops_the_charts_job_nor_loses_a_layout_reread(
    engine: Engine, data_dir: Path
) -> None:
    """P14 review r1 (orchestrator decision): a segmentation RevenueCat refuses is permanent, so it never
    stops the charts job (a stop would put the stream on hold on every run and leave the charts stale). The
    job ends normally and the re-read the same pull asked for (a measure layout change) is planned."""
    lake = data_dir / "lake"
    project = FakeProject(
        RC_PROJECT, "Pilot", charts={"churn": _churn(OLD)}, chart_options={"churn": ["store"]}
    )  # store is offered but refused (400): no segmented answer
    api = FakeRevenueCatApi(projects=[project])
    pulls = _pulls(engine, lake, api)
    handle = pulls.handlers()[JobKind.PULL]
    await handle(_job(JobKind.PULL, (DAYS[0], DAYS[-1])))  # no stop for the refused segmentation
    assert _charts_backfill(engine) == []
    project.charts["churn"] = _churn(NEW)
    await handle(_job(JobKind.PULL, (DAYS[10], DAYS[-1]), job_id=2))
    assert _charts_backfill(engine), "the layout change must plan a full-depth re-read"


async def test_a_layout_change_is_reread_also_when_the_pull_stops_afterwards(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P14 review r1 (kept from ba44921): a pull that asked for a re-read (a measure layout change) and then
    stops (e.g. a later project of the same pull is refused) keeps that re-read; the next pull would not see
    the change again."""
    from mia.connectors.base.errors import RequestRejected

    lake = data_dir / "lake"
    project = FakeProject(RC_PROJECT, "Pilot", charts={"churn": _churn(OLD)})
    api = FakeRevenueCatApi(projects=[project])
    pulls = _pulls(engine, lake, api)
    handle = pulls.handlers()[JobKind.PULL]
    await handle(_job(JobKind.PULL, (DAYS[0], DAYS[-1])))
    project.charts["churn"] = _churn(NEW)
    pull = RevenueCatConnector.pull_stream_to_lake

    async def then_stop(
        self: RevenueCatConnector, client: Any, writer: Any, stream: str, start: date, end: date,
        *, scope: Any = None,
    ) -> Any:  # fmt: skip
        await pull(self, client, writer, stream, start, end, scope=scope)
        raise RequestRejected("charts: a later project was refused", 400)

    monkeypatch.setattr(RevenueCatConnector, "pull_stream_to_lake", then_stop)
    with pytest.raises(Exception, match="a later project was refused"):
        await handle(_job(JobKind.PULL, (DAYS[10], DAYS[-1]), job_id=2))
    assert _charts_backfill(engine), "the layout change must plan a full-depth re-read despite the stop"


def test_the_catalog_keys_a_vendor_chart_measure_by_name() -> None:
    # (c) the measure is identified by its name; measure_index is only its position in one answer
    catalog = load_catalog(catalog_dir())
    for table in ("core.vendor_charts", "hist.vendor_charts_versions"):
        keys = catalog[table].keys
        assert "measure_name" in keys, table
        assert "measure_index" not in keys, table
    models = load_models(models_dir()).models
    for model in ("core.vendor_charts", "hist.vendor_charts_versions"):
        assert "measure_name" in models[model].keys, model
        assert "measure_index" not in models[model].keys, model


def _range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]
