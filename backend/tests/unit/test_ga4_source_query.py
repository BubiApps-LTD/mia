# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P5.02: ``source_query_ga4`` (docs/mcp/tools.md, docs/connectors/ga4.md).

An agent-defined GA4 report or funnel runs against the fake GA4 APIs through the real connector, lake
writer, warehouse rebuild and publish, query worker and compiler:

- **Definitions:** validated (names, ranges, steps, limits); the ``report_def_id`` is the digest of the
  definition (the title is not part of it); ``runReport`` goes to Data API ``v1beta`` and
  ``runFunnelReport`` to ``v1alpha``, both with ``returnPropertyQuota``.
- **Result:** the answer is one ``ga4/agent_reports`` pull and lands in ``core.ga4_report_rows``; the tool
  returns it as a page with provenance first, the token budget and a ``query_id`` for ``sql_page``. Running
  the same definition and range again replaces the answer (V-02), a different range is another answer.
- **Saved definitions and schedule:** ``save``/``schedule`` keep the definition for the project; a saved
  one reruns by id; without a definition the saved ones are listed and GA4 gets no request; the scheduled
  pull of ``agent_reports`` runs every scheduled definition of a property.
- **GA4 quota protection:** the tool's own daily and hourly token budget (ledger in ``state.sqlite``, kept
  across restarts, reset at midnight Pacific time) and the property reserve it always leaves refuse the
  next request before it is sent.
- **Scope (U-09):** only a project the token may read, never ``portfolio``, only the project's bound
  property; saved definitions stay in their project.
- **MCP:** the tool is listed with input/output schemas and ``readOnlyHint`` + ``openWorldHint``; its
  structured result validates against the output schema and starts with provenance (U-03).
"""

import importlib.util
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest
from alembic import command
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine

from mia.connectors.base import make_client
from mia.connectors.ga4 import Ga4Connector
from mia.connectors.ga4.custom import (
    AGENT_STREAM,
    DefinitionError,
    ToolBudget,
    funnel_body,
    load_definition,
    parse_definition,
    report_body,
)
from mia.connectors.ga4.fake import (
    DOCS_PROPERTY,
    OTHER_PROPERTY,
    FakeGa4Api,
    docs_credential,
    docs_key,
    docs_sample,
)
from mia.demo.identity import PROJECT_NAMES
from mia.lake.writer import LakeWriter
from mia.mcp.ga4_tool import SOURCE_HINTS, TOOL, Ga4QueryService, refresh_warehouse
from mia.mcp.reader import Caller, ReadError, ReadService, generation_path
from mia.mcp.server import build_server
from mia.mcp.tools import tool_names
from mia.state import open_state, state_path
from mia.state.db import create_state_engine
from mia.state.ga4 import Ga4ToolLedger, SavedReportStore
from mia.state.migrations import _config, upgrade_engine
from mia.state.projects import ProjectStore
from mia.supervisor import QueryWorkerSupervisor

NOW = datetime(2026, 1, 10, 18, 30, tzinfo=UTC)
ANSWER_WAIT = timedelta(minutes=15)
TODAY = NOW.date()
PUZZLE, HABIT = "puzzle", "habit"
CONNECTION = "ga4-main"
KEY = docs_key()
ALL = Caller("tok-all", ("read",), None)
PUZZLE_ONLY = Caller("tok-puzzle", ("read",), (PUZZLE,))
HABIT_ONLY = Caller("tok-habit", ("read",), (HABIT,))
GEO = {
    "dimensions": ["date", "countryId", "platform"],
    "metrics": ["activeUsers", "newUsers"],
    "start_date": "2026-01-05",
    "end_date": "2026-01-07",
}
TOTALS = {"dimensions": ["platform"], "metrics": ["activeUsers"], "last_days": 7, "title": "Platform totals"}
FUNNEL = {
    "kind": "funnel",
    "steps": [
        {"name": "First open", "filter": {"funnelEventFilter": {"eventName": "first_open"}}},
        {"name": "Paywall shown", "filter": {"funnelEventFilter": {"eventName": "paywall_shown"}}},
    ],
    "dimensions": ["platform"],
    "start_date": "2026-01-01",
    "end_date": "2026-01-07",
}


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Site:
    folder: Path
    engine: Engine
    api: FakeGa4Api
    reader: ReadService
    clock: Clock
    worker: QueryWorkerSupervisor

    def service(self, budget: ToolBudget | None = None) -> Ga4QueryService:
        key = KEY
        return Ga4QueryService(
            lambda: self.engine,
            self.reader,
            self.folder / "lake",
            lambda connection_id: docs_credential(key),
            lambda engine: refresh_warehouse(self.folder, engine),
            connector=lambda credential: Ga4Connector(credential, transport=self.api, now=self.clock),
            budget=budget,
            clock=self.clock,
            # These tests check the answer, not the call budget (tested in test_ga4_live_funnel.py): a GA4
            # pull on a loaded host must not hit the 40 s CALL_BUDGET. Since P15.18 the call never waits for
            # the publish; a test that reads the warehouse after a call awaits service.published() first.
            call_budget=ANSWER_WAIT,
        )


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    engine = open_state(state_path(tmp_path))
    store = ProjectStore(engine)
    store.create_project(PROJECT_NAMES[0], project_id=PUZZLE)
    store.create_project("Habit Hero", project_id=HABIT)
    store.add_connection(CONNECTION, source="ga4", level="account", display_name="GA4")
    store.bind(PUZZLE, CONNECTION, "ga4_property", DOCS_PROPERTY)
    store.bind(HABIT, CONNECTION, "ga4_property", OTHER_PROPERTY)
    props = docs_sample()
    props[0].rows.append({"dims": {"platform": "Android"}, "metrics": {"activeUsers": "130"}})
    props[0].rows.append({"dims": {"platform": "iOS"}, "metrics": {"activeUsers": "41"}})
    props[0].funnel_rows = [
        {"dims": {"funnelStepName": "1. First open", "platform": "Android"},
         "metrics": {"activeUsers": "14", "funnelStepCompletionRate": "0.5", "funnelStepAbandonments": "7",
                     "funnelStepAbandonmentRate": "0.5"}},
        {"dims": {"funnelStepName": "2. Paywall shown", "platform": "Android"},
         "metrics": {"activeUsers": "7", "funnelStepCompletionRate": "0", "funnelStepAbandonments": "0",
                     "funnelStepAbandonmentRate": "0"}},
    ]  # fmt: skip
    api = FakeGa4Api(properties=props, public_key=KEY.public_key())
    refresh_warehouse(tmp_path, engine)
    worker = QueryWorkerSupervisor(
        tmp_path / "lake", tmp_path / "tmp" / "query", generation_path(lambda: engine, tmp_path)
    )
    reader = ReadService(lambda: engine, lambda: worker)
    try:
        yield Site(tmp_path, engine, api, reader, Clock(), worker)
    finally:
        worker.stop()
        engine.dispose()


def data_queries(api: FakeGa4Api) -> list[dict[str, Any]]:
    return list(api.queries)


def by_definition(columns: str, report_def_id: str) -> str:
    assert report_def_id.startswith("agent_")
    assert report_def_id.isascii()
    return f"SELECT {columns} FROM core.ga4_report_rows WHERE report_def_id = '{report_def_id}'"  # noqa: S608


def rows_of(structured: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(zip(structured["columns"], r, strict=True)) for r in structured["rows"]]


# --- definitions -------------------------------------------------------------------------------------------


def test_a_definition_is_validated_and_its_id_is_the_digest_of_the_definition() -> None:
    report = parse_definition(GEO, today=TODAY)
    titled = parse_definition({**GEO, "title": "Geo by day"}, today=TODAY)
    assert report.report_def_id == titled.report_def_id
    assert report.report_def_id.startswith("agent_")
    assert len(report.report_def_id) == 22
    assert (
        parse_definition({**GEO, "end_date": "2026-01-06"}, today=TODAY).report_def_id != report.report_def_id
    )
    assert load_definition(titled.to_json()) == titled
    assert report.date_range(TODAY) == (date(2026, 1, 5), date(2026, 1, 7))
    assert parse_definition(TOTALS, today=TODAY).date_range(TODAY) == (date(2026, 1, 3), date(2026, 1, 9))
    bad: list[tuple[dict[str, Any], str]] = [
        ({**GEO, "metrics": []}, "metrics takes 1 to 10"),
        ({**GEO, "dimensions": ["date; DROP"]}, "not a GA4 API name"),
        ({**GEO, "dimensions": ["d"] * 2}, "twice"),
        ({**GEO, "dimensions": [f"d{i}" for i in range(10)]}, "0 to 9"),
        ({**GEO, "end_date": "2026-01-10"}, "before today"),
        ({**GEO, "start_date": "2026-01-08"}, "before start_date"),
        ({**GEO, "start_date": "2024-01-01"}, "longer than 366"),
        ({**GEO, "last_days": 3}, "either last_days"),
        ({**GEO, "limit": 100_001}, "limit"),
        ({**GEO, "kind": "realtime"}, "kind"),
        ({**GEO, "sql": "x"}, "unknown definition fields: sql"),
        ({**GEO, "dimension_filter": "x"}, "dimension_filter"),
        ({**FUNNEL, "steps": FUNNEL["steps"][:1]}, "2 to 10 steps"),
        ({**FUNNEL, "metrics": ["activeUsers"]}, "fixed funnel metrics"),
        ({**FUNNEL, "dimensions": ["a", "b"]}, "0 to 1"),
        ({**FUNNEL, "steps": [{"name": "a"}, {"name": "b", "filter": {"x": 1}}]}, "steps[0].filter"),
    ]
    for raw, message in bad:
        with pytest.raises(DefinitionError, match=message.replace("[", r"\[").replace("]", r"\]")):
            parse_definition(raw, today=TODAY)


def test_report_and_funnel_bodies_ask_the_property_quota() -> None:
    report = parse_definition({**GEO, "dimension_filter": {"filter": {"fieldName": "platform"}}}, today=TODAY)
    body = report_body(report, date(2026, 1, 5), date(2026, 1, 7))
    assert body["dateRanges"] == [{"startDate": "2026-01-05", "endDate": "2026-01-07"}]
    assert body["returnPropertyQuota"] is True
    assert body["limit"] == "10000"
    assert body["dimensionFilter"] == {"filter": {"fieldName": "platform"}}
    funnel = parse_definition(FUNNEL, today=TODAY)
    fbody = funnel_body(funnel, date(2026, 1, 1), date(2026, 1, 7))
    assert fbody["returnPropertyQuota"] is True
    assert [s["name"] for s in fbody["funnel"]["steps"]] == ["First open", "Paywall shown"]
    assert fbody["funnelBreakdown"] == {"breakdownDimension": {"name": "platform"}}
    assert fbody["limit"] == "10001"  # one row more than the limit: a funnel answer has no rowCount


# --- runs --------------------------------------------------------------------------------------------------


async def test_a_report_lands_in_core_and_comes_back_as_a_page_with_provenance(site: Site) -> None:
    service = site.service()
    page, run = await service.run(PUZZLE_ONLY, PUZZLE, definition=GEO)
    assert run is not None
    assert page.text.startswith("provenance: ")
    assert list(page.structured)[:2] == ["provenance", "untrusted"]
    assert "core.ga4_report_rows" in json.dumps(page.structured["provenance"])
    rows = rows_of(page.structured)
    assert len(rows) == 3 * 2  # three geo rows x two metrics
    tr = [r for r in rows if r["source_date"] == "2026-01-05" and '"TR"' in r["dimensions"]]
    assert {r["metric"]: r["value"] for r in tr} == {
        "activeUsers": "61.000000000",
        "newUsers": "14.000000000",
    }
    assert {(r["range_start"], r["range_end"]) for r in rows} == {("2026-01-05", "2026-01-07")}
    assert (run.property_id, run.range_start, run.range_end, run.saved) == (
        DOCS_PROPERTY, "2026-01-05", "2026-01-07", False
    )  # fmt: skip
    [query] = site.api.queries
    assert query["property"] == DOCS_PROPERTY
    assert query["returnPropertyQuota"] is True
    assert any(u.endswith(f"/v1beta/properties/{DOCS_PROPERTY}:runReport") for u in site.api.seen)

    # the same definition and range again: the newer pull replaces the answer, nothing is doubled (V-02)
    site.api.prop(DOCS_PROPERTY).rows[5]["metrics"]["activeUsers"] = "62"  # type: ignore[union-attr]
    again, run2 = await service.run(PUZZLE_ONLY, PUZZLE, definition={**GEO, "title": "Geo again"})
    assert run2 is not None
    assert run2.report_def_id == run.report_def_id
    assert run2.pull_id != run.pull_id
    await service.published()  # the call answered from its pull; the warehouse read needs the publish
    core = site.reader.query(ALL, PUZZLE, by_definition("pull_id, value", run.report_def_id))
    assert {r[0] for r in core.rows} == {run2.pull_id}
    assert len(core.rows) == 6
    assert {r["value"] for r in rows_of(again.structured) if r["metric"] == "activeUsers"} >= {"62.000000000"}
    pulls = LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)
    assert len(pulls) == 2
    assert {p.account_id for p in pulls} == {f"{DOCS_PROPERTY}:{run.report_def_id}"}


async def test_a_large_answer_pages_by_query_id_within_the_token_budget(site: Site) -> None:
    prop = site.api.prop(DOCS_PROPERTY)
    assert prop is not None
    prop.rows += [{"dims": {"appVersion": f"1.{i}"}, "metrics": {"activeUsers": str(i)}} for i in range(400)]
    versions = {"dimensions": ["appVersion"], "metrics": ["activeUsers"], "last_days": 28}
    page, run = await site.service().run(PUZZLE_ONLY, PUZZLE, definition=versions, budget=1000)
    assert run is not None
    assert page.query_id is not None
    assert len(page.text.encode()) <= 1000 * 3
    seen = page.rows_shown
    query_id: str | None = page.query_id
    while query_id is not None:
        following = site.reader.sql_page(PUZZLE_ONLY, PUZZLE, query_id, budget=1000)
        assert following.text.startswith("provenance: ")
        seen += following.rows_shown
        query_id = following.query_id
    assert seen == 400
    with pytest.raises(ReadError):  # the query_id is bound to the token (U-09)
        site.reader.sql_page(HABIT_ONLY, HABIT, page.query_id)


async def test_a_range_aggregate_and_a_funnel_carry_the_range_end_as_their_day(site: Site) -> None:
    service = site.service()
    page, run = await service.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)
    assert run is not None
    assert (run.range_start, run.range_end) == ("2026-01-03", "2026-01-09")
    assert {(r["source_date"], r["dimensions"], r["value"]) for r in rows_of(page.structured)} == {
        ("2026-01-09", '{"platform":"Android"}', "130.000000000"),
        ("2026-01-09", '{"platform":"iOS"}', "41.000000000"),
    }
    funnel_page, funnel = await service.run(PUZZLE_ONLY, PUZZLE, definition=FUNNEL)
    assert funnel is not None
    assert funnel.kind == "funnel"
    assert any(u.endswith(f"/v1alpha/properties/{DOCS_PROPERTY}:runFunnelReport") for u in site.api.seen)
    assert any(u.endswith(f"/v1beta/properties/{DOCS_PROPERTY}") for u in site.api.seen)  # its time zone
    rows = rows_of(funnel_page.structured)
    assert {r["source_date"] for r in rows} == {"2026-01-07"}
    assert {r["metric"] for r in rows} == {
        "activeUsers", "funnelStepCompletionRate", "funnelStepAbandonments", "funnelStepAbandonmentRate"
    }  # fmt: skip
    first = [r for r in rows if "First open" in r["dimensions"] and r["metric"] == "activeUsers"]
    assert [r["value"] for r in first] == ["14.000000000"]
    await service.published()  # the call answered from its pull; the warehouse read needs the publish
    tz = site.reader.query(ALL, PUZZLE, by_definition("DISTINCT source_tz", funnel.report_def_id))
    assert [r[0] for r in tz.rows] == ["Europe/Istanbul"]


async def test_saved_definitions_rerun_list_and_go_on_the_schedule(site: Site) -> None:
    service = site.service()
    _, run = await service.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS, schedule=True)
    assert run is not None
    assert run.saved
    assert run.scheduled
    _, geo = await service.run(PUZZLE_ONLY, PUZZLE, definition=GEO, save=True)
    assert geo is not None
    assert geo.saved
    assert not geo.scheduled
    sent = len(site.api.queries)
    listing, nothing = await service.run(PUZZLE_ONLY, PUZZLE)
    assert nothing is None
    assert len(site.api.queries) == sent
    assert listing.text.startswith("provenance: ")
    listed = {r["report_def_id"]: r for r in rows_of(listing.structured)}
    assert set(listed) == {run.report_def_id, geo.report_def_id}
    assert listed[run.report_def_id]["title"] == "Platform totals"
    assert listed[run.report_def_id]["scheduled"]

    # rerun by id, then take it off the schedule
    _, again = await service.run(PUZZLE_ONLY, PUZZLE, saved_report_id=run.report_def_id)
    assert again is not None
    assert again.report_def_id == run.report_def_id
    assert again.scheduled
    _, off = await service.run(PUZZLE_ONLY, PUZZLE, saved_report_id=run.report_def_id, schedule=False)
    assert off is not None
    assert not off.scheduled
    with pytest.raises(ReadError, match="no saved definition"):
        await service.run(PUZZLE_ONLY, PUZZLE, saved_report_id="agent_0000000000000000")

    # the scheduled pull of agent_reports: every scheduled definition of the property
    store = SavedReportStore(site.engine)
    store.set_scheduled(PUZZLE, DOCS_PROPERTY, geo.report_def_id, True)
    scheduled = [load_definition(s.definition_json) for s in store.scheduled(DOCS_PROPERTY)]
    assert [s.report_def_id for s in scheduled] == [geo.report_def_id]
    connector = Ga4Connector(docs_credential(KEY), transport=site.api, now=site.clock)
    records = await connector.pull_saved_reports_to_lake(
        make_client(connector.egress_domains, site.api),
        LakeWriter(site.folder / "lake"),
        DOCS_PROPERTY,
        scheduled,
        TODAY,
    )
    assert [r.account_id for r in records] == [f"{DOCS_PROPERTY}:{geo.report_def_id}"]


FILTERED = {
    "dimensions": ["platform"],
    "metrics": ["activeUsers"],
    "dimension_filter": {"filter": {"fieldName": "platform", "stringFilter": {"value": "Android"}}},
    "start_date": "2026-01-05",
    "end_date": "2026-01-07",
    "title": "Android only",
}


async def test_listing_shows_unsaved_run_definitions(site: Site) -> None:
    # P14.24 regression: only saved definitions were listed, so an agent_* report run without save had no
    # recoverable dimensions, metrics or filter anywhere
    service = site.service()
    _, run = await service.run(PUZZLE_ONLY, PUZZLE, definition=FILTERED)
    assert run is not None
    assert not run.saved
    sent = len(site.api.queries)
    listing, nothing = await service.run(PUZZLE_ONLY, PUZZLE)
    assert nothing is None
    assert len(site.api.queries) == sent
    assert listing.text.startswith("provenance: ")
    provenance: Any = listing.structured["provenance"]
    tables = [t["table"] for t in provenance["tables"]]
    assert tables == ["core.ga4_agent_report_defs"]  # the state-built table, not core.ga4_report_rows
    listed = {r["report_def_id"]: r for r in rows_of(listing.structured)}
    assert set(listed) == {run.report_def_id}
    row = listed[run.report_def_id]
    assert row["saved"] is False
    assert row["scheduled"] is False
    assert row["kind"] == "report"
    assert row["title"] == "Android only"
    assert json.loads(row["dimensions"]) == ["platform"]  # list cells are JSON text, as in sql_query pages
    assert json.loads(row["metrics"]) == ["activeUsers"]
    assert json.loads(row["filters"]) == FILTERED["dimension_filter"]
    assert json.loads(row["ranges"]) == ["2026-01-05..2026-01-07"]

    # saving it later flips the flag; running it again unsaved never takes the flag back
    await service.run(PUZZLE_ONLY, PUZZLE, definition=FILTERED, save=True)
    await service.run(PUZZLE_ONLY, PUZZLE, definition=FILTERED)
    again, _ = await service.run(PUZZLE_ONLY, PUZZLE)
    assert [r["saved"] for r in rows_of(again.structured)] == [True]

    # the same definitions in SQL, in the project's scope only (U-09)
    sql = (
        "SELECT report_def_id, saved, metrics, dimension_filter, ranges FROM core.ga4_agent_report_defs "
        "ORDER BY report_def_id"
    )
    await service.published()  # the call answered from its pull; the warehouse read needs the publish
    found: list[Any] = list(site.reader.query(PUZZLE_ONLY, PUZZLE, sql).rows)
    assert len(found) == 1
    assert found[0][0] == run.report_def_id
    assert found[0][1] is True
    assert list(found[0][2]) == ["activeUsers"]
    assert json.loads(found[0][3]) == FILTERED["dimension_filter"]
    assert list(found[0][4]) == ["2026-01-05..2026-01-07"]
    assert len(site.reader.query(HABIT_ONLY, HABIT, sql).rows) == 0
    joined = site.reader.query(
        PUZZLE_ONLY,
        PUZZLE,
        "SELECT DISTINCT d.title FROM core.ga4_report_rows r JOIN core.ga4_agent_report_defs d "
        "ON r.report_def_id = d.report_def_id AND r.project_id = d.project_id",
    ).rows
    assert list(joined) == [("Android only",)]


async def test_an_empty_listing_counts_agent_reports_without_a_stored_definition(site: Site) -> None:
    # agent_* answers pulled before definitions were recorded: the listing says how many have none
    report = parse_definition(TOTALS, today=TODAY)
    connector = Ga4Connector(docs_credential(KEY), transport=site.api, now=site.clock)
    await connector.pull_saved_reports_to_lake(
        make_client(connector.egress_domains, site.api),
        LakeWriter(site.folder / "lake"),
        DOCS_PROPERTY,
        [report],
        TODAY,
    )
    refresh_warehouse(site.folder, site.engine)
    listing, _ = await site.service().run(PUZZLE_ONLY, PUZZLE)
    assert rows_of(listing.structured) == []
    notes: Any = listing.structured["warnings"]
    assert any("1 agent_* report_def_id" in n and "no stored definition" in n for n in notes)
    assert "no stored definition" in listing.text
    habit, _ = await site.service().run(HABIT_ONLY, HABIT)  # the other project sees none of it
    habit_notes: Any = habit.structured["warnings"]
    assert not any("agent_*" in n for n in habit_notes)


def test_migration_0031_keeps_earlier_definitions_saved_and_is_forward_only(tmp_path: Path) -> None:
    engine = create_state_engine(tmp_path / "state.sqlite")
    with engine.connect() as conn:
        command.upgrade(_config(conn), "0030")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO projects (project_id, name, aliases, created_at) "
            "VALUES ('p', 'P', '[]', '2026-11-26T00:00:00Z')"
        )
        conn.exec_driver_sql(
            "INSERT INTO ga4_saved_reports (project_id, property_id, report_def_id, kind, title, "
            "definition_json, scheduled, created_at, updated_at) VALUES ('p', '1', 'agent_x', 'report', 't', "
            "'{}', 1, '2026-11-26T00:00:00Z', '2026-11-26T00:00:00Z')"
        )
    upgrade_engine(engine)
    with engine.connect() as conn:
        kept = conn.exec_driver_sql("SELECT report_def_id, saved FROM ga4_saved_reports").all()
    engine.dispose()
    assert [tuple(r) for r in kept] == [("agent_x", 1)]  # every row before 0031 was saved
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0031_ga4_saved_report_flag.py"
    spec = importlib.util.spec_from_file_location("migration_0031", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == ("0031", "0030")
    with pytest.raises(NotImplementedError):
        module.downgrade()


# --- quota protection --------------------------------------------------------------------------------------


async def test_ga4_quota_protection_refuses_before_the_request_and_resets(site: Site) -> None:
    """GA4 quota protection: the tool's own token budget per Pacific day and hour, kept in state.sqlite,
    and the property reserve the tool always leaves; a refused request is never sent."""
    service = site.service(ToolBudget(tokens_per_day=25, tokens_per_hour=1_000))
    for _ in range(3):  # 10 tokens an answer (the fake): 10, 20, 30
        await service.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)
    sent = len(site.api.queries)
    with pytest.raises(ReadError, match=r"quota protection: .*spent 30 of its 25 .* midnight Pacific"):
        await service.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)
    assert len(site.api.queries) == sent
    assert Ga4ToolLedger(site.engine).spent(DOCS_PROPERTY, site.clock()).today == 30
    # the ledger survives a restart (a new service on the same state.sqlite)
    with pytest.raises(ReadError, match="midnight Pacific"):
        await site.service(ToolBudget(tokens_per_day=25)).run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)
    # another property has its own budget
    await service.run(HABIT_ONLY, HABIT, definition={**TOTALS, "title": "habit"})
    # the next Pacific day (08:00 UTC) the budget is fresh
    site.clock.now = datetime(2026, 1, 11, 8, 0, 1, tzinfo=UTC)
    await service.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)

    hourly = site.service(ToolBudget(tokens_per_day=10_000, tokens_per_hour=15))
    await hourly.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)  # 20 this hour (two answers since 08:00)
    sent = len(site.api.queries)
    with pytest.raises(ReadError, match="this hour; it can run again next hour"):
        await hourly.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)
    assert len(site.api.queries) == sent

    # the property reserve the tool leaves for the owner's own GA4 use (5 % of the daily tokens)
    prop = site.api.prop(DOCS_PROPERTY)
    assert prop is not None
    prop.remaining["tokensPerDay"] = 10_015
    site.clock.now += timedelta(hours=1)
    reserve = site.service()
    await reserve.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)  # leaves 10,005
    await reserve.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)  # leaves 9,995, at the reserve
    sent = len(site.api.queries)
    with pytest.raises(ReadError, match="daily quota tokens left, the reserve is 10000"):
        await reserve.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)
    assert len(site.api.queries) == sent


async def test_a_report_with_more_rows_than_its_limit_is_refused_and_not_written(site: Site) -> None:
    with pytest.raises(ReadError, match="more than its limit of 2"):
        await site.service().run(PUZZLE_ONLY, PUZZLE, definition={**GEO, "limit": 2})
    assert LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM) == []


# --- scope -------------------------------------------------------------------------------------------------


async def test_a_funnel_capped_at_its_limit_is_refused_and_not_written(site: Site) -> None:
    """P5 review RX-4: GA4 cuts a funnel answer at ``limit`` rows and says nothing about the rest (no
    ``rowCount``), so MIA asks one row more than the limit and refuses when that row comes back (V-02)."""
    with pytest.raises(ReadError, match="more rows than its limit of 1"):
        await site.service().run(PUZZLE_ONLY, PUZZLE, definition={**FUNNEL, "limit": 1})
    assert LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM) == []
    asked = [q for q in site.api.queries if q.get("funnel")]
    assert [q["limit"] for q in asked] == ["2"]  # the limit and one row more to see a cut


async def test_a_funnel_within_its_limit_is_written_whole(site: Site) -> None:
    page, run = await site.service().run(PUZZLE_ONLY, PUZZLE, definition=FUNNEL)
    assert run is not None
    funnel_rows = {r["dimensions"] for r in rows_of(page.structured)}
    limit = len(funnel_rows)  # exactly as many funnel rows as GA4 has: not a cut
    page, run = await site.service().run(PUZZLE_ONLY, PUZZLE, definition={**FUNNEL, "limit": limit})
    assert run is not None
    assert {r["dimensions"] for r in rows_of(page.structured)} == funnel_rows


async def test_the_tool_stays_inside_the_project_and_its_bound_property(site: Site) -> None:
    service = site.service()
    refusals: list[tuple[Caller, str, dict[str, Any], str]] = [
        (ALL, "portfolio", {}, "one project"),
        (HABIT_ONLY, PUZZLE, {}, "may not read that project"),
        (ALL, "nope", {}, "unknown project"),
        (PUZZLE_ONLY, PUZZLE, {"property_id": OTHER_PROPERTY}, "not bound to this project"),
        (Caller("tok-propose", ("propose",), None), PUZZLE, {}, "read scope"),
    ]
    for caller, project, extra, message in refusals:
        with pytest.raises(ReadError, match=message):
            await service.run(caller, project, definition=TOTALS, **extra)
    assert site.api.queries == []
    ProjectStore(site.engine).create_project("Empty", project_id="empty")
    with pytest.raises(ReadError, match="no GA4 property bound"):
        await service.run(ALL, "empty", definition=TOTALS)
    _, run = await service.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS, save=True)
    assert run is not None
    listing, _ = await service.run(HABIT_ONLY, HABIT)
    assert listing.structured["rows"] == []  # another project's saved definitions stay hidden
    with pytest.raises(ReadError, match="no saved definition"):
        await service.run(HABIT_ONLY, HABIT, saved_report_id=run.report_def_id)
    await service.published()  # published, the pull still stays out of the other project
    rows = site.reader.query(HABIT_ONLY, HABIT, by_definition("count(*)", run.report_def_id))
    assert rows.rows == ((0,),)
    ProjectStore(site.engine).set_connection_status(CONNECTION, "auth_error")
    with pytest.raises(ReadError, match="rejected this connection's credential"):
        await service.run(PUZZLE_ONLY, PUZZLE, definition=TOTALS)


# --- MCP ---------------------------------------------------------------------------------------------------


async def test_the_tool_is_listed_and_its_result_matches_the_output_schema(site: Site) -> None:
    server = build_server(None, site.reader, None, site.service())
    tools = {t.name: t for t in await server.list_tools()}
    assert TOOL in tools
    assert TOOL in tool_names()
    tool = tools[TOOL].model_dump(mode="json", by_alias=True)
    for schema in (tool["inputSchema"], tool["outputSchema"]):
        Draft202012Validator.check_schema(schema)
    assert tool["inputSchema"]["required"] == ["project"]
    assert tool["outputSchema"]["required"][0] == "provenance"
    hints = SOURCE_HINTS.model_dump(by_alias=True, exclude_none=True)
    assert hints == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    }
    assert {k: tool["annotations"][k] for k in hints} == hints

    with pytest.raises(ToolError, match="not authenticated"):
        await server.call_tool(TOOL, {"project": PUZZLE, "definition": TOTALS})
    marker = auth_context_var.set(AuthenticatedUser(PUZZLE_ONLY.access_token()))
    try:
        result = await server.call_tool(TOOL, {"project": PUZZLE, "definition": TOTALS, "save": True})
        listing = await server.call_tool(TOOL, {"project": PUZZLE})
        with pytest.raises(ToolError, match="one project"):
            await server.call_tool(TOOL, {"project": "portfolio", "definition": TOTALS})
    finally:
        auth_context_var.reset(marker)
    for answer in (result, listing):
        assert not answer.is_error  # type: ignore[union-attr]
        data = answer.structured_content  # type: ignore[union-attr]
        assert data is not None
        Draft202012Validator(tool["outputSchema"]).validate(data)
        assert list(data)[:2] == ["provenance", "untrusted"]
        assert answer.content[0].text.startswith("provenance: ")  # type: ignore[union-attr]
    assert result.structured_content["report"]["saved"] is True  # type: ignore[union-attr]
    assert listing.structured_content["report"] is None  # type: ignore[union-attr]


async def test_a_failing_publish_still_answers_from_the_pull_and_records_usage(site: Site) -> None:
    """P11.32, contract changed by P15.18: the answer is the call's own pull, so a failing publish no longer
    fails the call; the answer stays in the lake, its quota spending is recorded, and the raw error text never
    reaches the agent."""

    def failing_publish(engine: Engine) -> int:
        raise duckdb.IOException('IO Error: Cannot open file "/data/lake/x.parquet": Too many open files')

    service = Ga4QueryService(
        lambda: site.engine,
        site.reader,
        site.folder / "lake",
        lambda connection_id: docs_credential(KEY),
        failing_publish,
        connector=lambda credential: Ga4Connector(credential, transport=site.api, now=site.clock),
        clock=site.clock,
        call_budget=ANSWER_WAIT,
    )
    server = build_server(None, site.reader, None, service)
    marker = auth_context_var.set(AuthenticatedUser(PUZZLE_ONLY.access_token()))
    try:
        result = await server.call_tool(TOOL, {"project": PUZZLE, "definition": TOTALS})
        await service.published()  # the failure is logged in the background, never raised
    finally:
        auth_context_var.reset(marker)
    assert not result.is_error  # type: ignore[union-attr]
    data = result.structured_content  # type: ignore[union-attr]
    assert data is not None
    assert list(data)[:2] == ["provenance", "untrusted"]
    assert data["report"]["published"] is False
    assert {r["value"] for r in rows_of(data)} == {"130.000000000", "41.000000000"}
    text = result.content[0].text  # type: ignore[union-attr]
    assert "x.parquet" not in text
    assert "Too many open files" not in text
    [pull] = LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)
    assert data["report"]["pull_id"] == pull.pull_id
    assert Ga4ToolLedger(site.engine).spent(DOCS_PROPERTY, site.clock()).today > 0


# --- P22.03: the demo GA4 property is served from the stored events_daily report --------------------------


@dataclass
class DemoSite:
    folder: Path
    engine: Engine
    reader: ReadService
    worker: QueryWorkerSupervisor

    def service(self) -> Ga4QueryService:
        def no_credential(connection_id: str) -> Any:
            raise LookupError(connection_id)

        def never(credential: Any) -> Ga4Connector:
            raise AssertionError("a demo GA4 call must never build a connector")

        return Ga4QueryService(
            lambda: self.engine,
            self.reader,
            self.folder / "lake",
            no_credential,
            lambda engine: refresh_warehouse(self.folder, engine),
            connector=never,
            clock=Clock(),
            call_budget=ANSWER_WAIT,
        )


def _demo_site(folder: Path, *, before: Callable[[ProjectStore], None] | None = None) -> DemoSite:
    from mia.demo.generator import write_demo

    engine = open_state(state_path(folder))
    store = ProjectStore(engine)
    if before is not None:
        before(store)
    write_demo(folder, store, end=date(2025, 11, 30), months=1)
    refresh_warehouse(folder, engine)
    worker = QueryWorkerSupervisor(
        folder / "lake", folder / "tmp" / "query", generation_path(lambda: engine, folder)
    )
    return DemoSite(folder, engine, ReadService(lambda: engine, lambda: worker), worker)


async def test_the_demo_property_answers_from_the_stored_report_without_a_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mia.demo.identity import STORY_PROJECT_ID
    from mia.state.demo import demo_connections
    from tests.gates.test_egress import SocketGuard

    site = _demo_site(tmp_path)
    try:
        bound = [
            b
            for b in ProjectStore(site.engine).snapshot().bindings
            if b.project_id == STORY_PROJECT_ID and b.selector_type == "ga4_property"
        ]
        assert len(bound) == 1
        assert bound[0].connection_id in demo_connections(site.engine)
        guard = SocketGuard()
        guard.install(monkeypatch)
        with pytest.raises(ReadError) as refused:
            await site.service().run(ALL, STORY_PROJECT_ID, definition=GEO)
        monkeypatch.undo()
        assert guard.attempts == []
        message = str(refused.value)
        assert "core.ga4_report_rows" in message
        assert "sql_query" in message
        assert "no credential" not in message
        assert LakeWriter(tmp_path / "lake").pulls("ga4", AGENT_STREAM) == []
    finally:
        site.worker.stop()
        site.engine.dispose()


async def test_a_real_ga4_connection_keeps_the_missing_credential_message(tmp_path: Path) -> None:
    """The demo marker never leaks to a real connection: one the owner added before ``mia demo`` with the
    demo's own connection ID is not marked, and another real one without a key says so as before."""
    from mia.demo.identity import ADS_PROJECT_ID, STORY_PROJECT_ID
    from mia.state.demo import demo_connections

    def own_first(store: ProjectStore) -> None:
        store.add_connection("conn-ga4", source="ga4", level="account", display_name="Own GA4")

    site = _demo_site(tmp_path, before=own_first)
    try:
        assert "conn-ga4" not in demo_connections(site.engine)
        store = ProjectStore(site.engine)
        store.add_connection("ga4-own", source="ga4", level="account", display_name="Own")
        store.bind(ADS_PROJECT_ID, "ga4-own", "ga4_property", "123456789")
        for project in (STORY_PROJECT_ID, ADS_PROJECT_ID):
            with pytest.raises(ReadError, match="no credential is saved for the GA4 connection"):
                await site.service().run(ALL, project, definition=GEO)
    finally:
        site.worker.stop()
        site.engine.dispose()
