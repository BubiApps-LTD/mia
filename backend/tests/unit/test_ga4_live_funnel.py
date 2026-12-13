# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P11.73: GA4 live funnel answers parse (docs/product/pilot-tasks.md).

- **Funnel shape:** GA4's real ``runFunnelReport`` answer (recorded from the pilot with ``mia dev record``'s
  redactor on 2026-12-04; the committed fixture keeps its shape with invented values and the fake's property)
  lists the four funnel metric headers twice while every row carries four values, types every metric
  ``TYPE_INTEGER`` and adds a ``funnelVisualization``. It is read as one block of metrics, one raw row per
  table row and metric; any other header/value mismatch is still refused.
- **No publish wait (P15.18, was the bounded wait of P11.73/P14.24):** the warehouse publish after the
  pull (minutes on a large data folder) never holds the call: the call answers from the rows its own pull
  wrote, with provenance naming the lake pull, ``report.published`` false and ``report.read_sql``; the
  publish goes on, and ``read_sql`` reads the same rows once it is published. A second call does not wait
  for the first call's publish.
"""

import asyncio
import copy
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from sqlalchemy import Engine

from mia.connectors.base import BadResponse, make_client
from mia.connectors.base.recorder import ReplayTransport, load_fixture
from mia.connectors.ga4 import Ga4Connector
from mia.connectors.ga4.custom import AGENT_STREAM, DefinitionError, funnel_answer_rows, parse_definition
from mia.connectors.ga4.fake import DOCS_PROPERTY, FakeGa4Api, docs_credential, docs_key, docs_sample
from mia.connectors.ga4.reports import QuotaGuard
from mia.lake.suppression import add_suppression, erasure_lock, id_hash, pull_admission
from mia.lake.writer import LakeWriter
from mia.mcp.budget import _json_cell
from mia.mcp.ga4_tool import TOOL, Ga4QueryService, refresh_warehouse
from mia.mcp.reader import Caller, ReadError, ReadService, generation_path
from mia.mcp.server import build_server
from mia.state import open_state, state_path
from mia.state.ga4 import Ga4ToolLedger
from mia.state.projects import ProjectStore
from mia.supervisor import QueryWorkerSupervisor

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "connectors"
    / "ga4"
    / "funnel_2026-11-03_2026-11-30.json"
)
KEY = docs_key()
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
STEPS = ("first_open", "paywall_view", "purchase_start", "purchase_success")
LIVE_FUNNEL = {
    "kind": "funnel",
    "title": "Install to purchase (Nov 2026)",
    "dimensions": ["platform"],
    "open_funnel": False,
    "start_date": "2026-11-03",
    "end_date": "2026-11-30",
    "steps": [{"name": n, "filter": {"funnelEventFilter": {"eventName": n}}} for n in STEPS],
}
METRICS = ["activeUsers", "funnelStepCompletionRate", "funnelStepAbandonments", "funnelStepAbandonmentRate"]


def _answer() -> dict[str, Any]:
    [funnel] = [
        e for e in load_fixture(FIXTURE)["exchanges"] if e["request"]["url"].endswith(":runFunnelReport")
    ]
    return copy.deepcopy(funnel["response"]["json"])


# --- the recorded answer shape ----------------------------------------------------------------------------


def test_the_recorded_answer_has_ga4s_repeated_metric_headers() -> None:
    table = _answer()["funnelTable"]
    assert [h["name"] for h in table["metricHeaders"]] == METRICS * 2
    assert {h["type"] for h in table["metricHeaders"]} == {"TYPE_INTEGER"}
    assert {len(r["metricValues"]) for r in table["rows"]} == {4}
    assert "funnelVisualization" in _answer()


async def test_the_recorded_funnel_replays_to_one_raw_row_per_table_row_and_metric() -> None:
    report = parse_definition(LIVE_FUNNEL, today=NOW.date())
    connector = Ga4Connector(
        docs_credential(KEY), transport=ReplayTransport(load_fixture(FIXTURE)), now=lambda: NOW
    )
    client = make_client(connector.egress_domains, ReplayTransport(load_fixture(FIXTURE)))
    rows = await connector.run_agent_report(
        client,
        connector._tokens_for(None),  # the connector's own credential
        DOCS_PROPERTY,
        report,
        date(2026, 11, 3),
        date(2026, 11, 30),
        quota=QuotaGuard(),
    )
    assert len(rows) == 12 * 4  # 4 steps x (total, Android, iOS), 4 metrics each
    assert {r["metric"] for r in rows} == set(METRICS)
    assert {r["source_date"] for r in rows} == {date(2026, 11, 30)}
    assert {r["source_tz"] for r in rows} == {"Etc/GMT-3"}
    by = {(r["dimensions_json"], r["metric"]): r["value"] for r in rows}
    assert len(by) == len(rows)  # no row doubled by the repeated headers
    total = '{"funnelStepName":"1. first_open","platform":"RESERVED_TOTAL"}'
    assert by[(total, "activeUsers")] == "1000"
    assert by[(total, "funnelStepAbandonments")] == "250"
    assert by[(total, "funnelStepCompletionRate")] == "0.75"
    last = '{"funnelStepName":"4. purchase_success","platform":"iOS"}'
    assert by[(last, "activeUsers")] == "20"
    assert by[(last, "funnelStepCompletionRate")] == "1"


@pytest.mark.parametrize(
    "headers",
    [
        [
            *METRICS,
            "activeUsers",
            "funnelStepCompletionRate",
            "funnelStepAbandonmentRate",
            "funnelStepAbandonments",
        ],
        [*METRICS, *METRICS[:2]],
        METRICS[:3],
    ],
    ids=["not-a-repeat", "partial-repeat", "fewer-headers"],
)
def test_any_other_header_and_value_mismatch_is_still_refused(headers: list[str]) -> None:
    answer = _answer()
    answer["funnelTable"]["metricHeaders"] = [{"name": n, "type": "TYPE_INTEGER"} for n in headers]
    report = parse_definition(LIVE_FUNNEL, today=NOW.date())
    with pytest.raises(BadResponse, match="metricValues does not match its headers"):
        funnel_answer_rows(
            report,
            DOCS_PROPERTY,
            answer,
            date(2026, 11, 3),
            date(2026, 11, 30),
            time_zone="UTC",
            currency=None,
        )


def test_rows_of_different_widths_are_refused() -> None:
    answer = _answer()
    answer["funnelTable"]["rows"][0]["metricValues"].append({"value": "1"})
    report = parse_definition(LIVE_FUNNEL, today=NOW.date())
    with pytest.raises(BadResponse, match="metricValues does not match its headers"):
        funnel_answer_rows(
            report,
            DOCS_PROPERTY,
            answer,
            date(2026, 11, 3),
            date(2026, 11, 30),
            time_zone="UTC",
            currency=None,
        )


# --- the tool over the fake in the recorded shape ---------------------------------------------------------

PROJECT = "vpn"
CONNECTION = "ga4-main"
CALLER = Caller("tok-vpn", ("read",), (PROJECT,))
TOTALS = {
    "dimensions": ["platform"],
    "metrics": ["activeUsers"],
    "start_date": "2026-11-03",
    "end_date": "2026-11-30",
}


class Site:
    def __init__(self, folder: Path, engine: Engine, api: FakeGa4Api, reader: ReadService) -> None:
        self.folder, self.engine, self.api, self.reader = folder, engine, api, reader

    def service(
        self, publish: Callable[[Engine], object] | None = None, wait: float = 60.0, transport: Any = None
    ) -> Ga4QueryService:
        api = transport or self.api
        return Ga4QueryService(
            lambda: self.engine,
            self.reader,
            self.folder / "lake",
            lambda connection_id: docs_credential(KEY),
            publish or (lambda engine: refresh_warehouse(self.folder, engine)),
            connector=lambda credential: Ga4Connector(credential, transport=api, now=lambda: NOW),
            clock=lambda: NOW,
            call_budget=timedelta(seconds=wait),
        )


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    yield from _site(tmp_path, published=True)


@pytest.fixture
def fresh_site(tmp_path: Path) -> Iterator[Site]:
    """A data folder no warehouse generation was ever published for (P15.24)."""
    yield from _site(tmp_path, published=False)


def _site(tmp_path: Path, *, published: bool) -> Iterator[Site]:
    engine = open_state(state_path(tmp_path))
    store = ProjectStore(engine)
    store.create_project("VPN", project_id=PROJECT)
    store.add_connection(CONNECTION, source="ga4", level="account", display_name="GA4")
    store.bind(PROJECT, CONNECTION, "ga4_property", DOCS_PROPERTY)
    props = docs_sample()
    props[0].rows.append({"dims": {"platform": "Android"}, "metrics": {"activeUsers": "130"}})
    props[0].funnel_rows = [
        {"dims": {"funnelStepName": f"{i + 1}. {s}", "platform": p},
         "metrics": {"activeUsers": str(u), "funnelStepCompletionRate": "0.5", "funnelStepAbandonments": "1",
                     "funnelStepAbandonmentRate": "0.5"}}
        for i, s in enumerate(STEPS)
        for p, u in (("RESERVED_TOTAL", 40 - i), ("Android", 30 - i), ("iOS", 10))
    ]  # fmt: skip
    api = FakeGa4Api(properties=props, public_key=KEY.public_key())
    if published:
        refresh_warehouse(tmp_path, engine)
    worker = QueryWorkerSupervisor(
        tmp_path / "lake", tmp_path / "tmp" / "query", generation_path(lambda: engine, tmp_path)
    )
    try:
        yield Site(tmp_path, engine, api, ReadService(lambda: engine, lambda: worker))
    finally:
        worker.stop()
        engine.dispose()


def rows_of(structured: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(zip(structured["columns"], r, strict=True)) for r in structured["rows"]]


async def test_the_q06_funnel_comes_back_as_a_valid_answer(site: Site) -> None:
    page, run = await site.service().run(CALLER, PROJECT, definition=LIVE_FUNNEL)  # the fake: recorded shape
    assert run is not None
    assert site.api.seen[-1].endswith(f"/v1alpha/properties/{DOCS_PROPERTY}:runFunnelReport")
    rows = rows_of(page.structured)
    assert len(rows) == 12 * 4
    total = [r for r in rows if '"1. first_open"' in r["dimensions"] and "RESERVED_TOTAL" in r["dimensions"]]
    assert {r["metric"]: r["value"] for r in total}["activeUsers"] == "40.000000000"


PUBLISH_WAIT = 5.0
"""The call budget of the held-publish tests. It covers both calls' GA4 pulls, which share one lock; a 0.5 s
budget ran out before the second pull under full-suite load (P14.25 check), so the call refused. The publish
is held on an Event, so the answer never depends on publish timing."""


async def test_a_held_publish_still_answers_with_the_pulls_own_rows(site: Site) -> None:
    # P15.18 regression: the call waited for the warehouse publish and, past its budget, returned a
    # publish_pending error with no rows; the handle's read_sql then read 0 rows until the publish landed
    release = threading.Event()
    finished: list[int] = []
    published = threading.Semaphore(0)

    def held_publish(engine: Engine) -> int:
        assert release.wait(120)
        try:
            n = refresh_warehouse(site.folder, engine)
            finished.append(n)
            return n
        finally:
            published.release()

    service = site.service(held_publish, wait=PUBLISH_WAIT)
    server = build_server(None, site.reader, None, service)
    marker = auth_context_var.set(AuthenticatedUser(CALLER.access_token()))
    try:
        result = await server.call_tool(TOOL, {"project": PROJECT, "definition": LIVE_FUNNEL})
    finally:
        auth_context_var.reset(marker)
    try:
        assert not result.is_error, result.content  # type: ignore[union-attr]
        data = result.structured_content  # type: ignore[union-attr]
        assert data is not None
        assert list(data)[:2] == ["provenance", "untrusted"]
        [pull] = LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)
        provenance = data["provenance"]
        assert pull.pull_id in provenance["answer"]
        assert "not yet in a published warehouse generation" in provenance["answer"]
        assert provenance["answer"] in provenance["summary"]
        assert "hist.ga4_report_rows_versions" in [t["table"] for t in provenance["tables"]]
        text = result.content[0].text  # type: ignore[union-attr]
        assert text.startswith("provenance: ")
        assert "not yet published: read it later with read_sql" in text
        rows = rows_of(data)
        assert len(rows) == data["total_rows"] == 12 * 4
        total = [
            r for r in rows if '"1. first_open"' in r["dimensions"] and "RESERVED_TOTAL" in r["dimensions"]
        ]
        assert {r["metric"]: r["value"] for r in total}["activeUsers"] == "40.000000000"
        report = data["report"]
        assert report["published"] is False
        assert report["pull_id"] == pull.pull_id
        assert f"pull_id = '{pull.pull_id}'" in report["read_sql"]
        assert not finished  # the call answered while the publish was still held
    finally:
        release.set()
    assert await asyncio.to_thread(published.acquire, True, 300)
    assert finished
    landed = site.reader.query(CALLER, PROJECT, report["read_sql"])
    assert data["rows"] == [
        [_json_cell(v) for v in r] for r in landed.rows
    ]  # the lake page and the published hist rows are identical, in the same order


async def test_the_first_call_on_a_folder_with_no_published_generation_answers(fresh_site: Site) -> None:
    # P15.24 regression: rows_page required a published generation's catalog, so on a fresh data folder the
    # first call pulled from GA4 (spending quota) and then failed with "no warehouse generation has been
    # published yet"; a retry spent the quota again
    site = fresh_site
    assert site.reader.generation_meta() is None
    release = threading.Event()
    published = threading.Semaphore(0)

    def held_publish(engine: Engine) -> int:
        assert release.wait(120)
        try:
            return refresh_warehouse(site.folder, engine)
        finally:
            published.release()

    service = site.service(held_publish, wait=PUBLISH_WAIT)
    server = build_server(None, site.reader, None, service)
    marker = auth_context_var.set(AuthenticatedUser(CALLER.access_token()))
    try:
        result = await server.call_tool(TOOL, {"project": PROJECT, "definition": LIVE_FUNNEL})
    finally:
        auth_context_var.reset(marker)
    try:
        assert not result.is_error, result.content  # type: ignore[union-attr]
        data = result.structured_content  # type: ignore[union-attr]
        assert data is not None
        assert list(data)[:2] == ["provenance", "untrusted"]
        [pull] = LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)
        provenance = data["provenance"]
        assert pull.pull_id in provenance["answer"]
        assert "not yet in a published warehouse generation" in provenance["answer"]
        assert "hist.ga4_report_rows_versions" in [t["table"] for t in provenance["tables"]]
        caveats = " ".join(str(c) for c in provenance.get("caveats") or [])
        assert "never add versions of one key to each other" in caveats  # the shipped catalog's pitfall
        rows = rows_of(data)
        assert len(rows) == data["total_rows"] == 12 * 4
        assert data["report"]["published"] is False
        reports = [u for u in site.api.seen if u.endswith(":runFunnelReport")]
        assert len(reports) == 1  # one GA4 report request: the call spent its quota once and answered
    finally:
        release.set()
    assert await asyncio.to_thread(published.acquire, True, 300)
    landed = site.reader.query(CALLER, PROJECT, data["report"]["read_sql"])
    assert data["rows"] == [[_json_cell(v) for v in r] for r in landed.rows]


async def test_a_property_bound_to_two_projects_is_refused_before_any_request(site: Site) -> None:
    # P15.18: the warehouse assigns such a property's rows to no project (hist/core project_id NULL), so
    # its published read is empty in project scope; the call's own page must not show more (U-09)
    store = ProjectStore(site.engine)
    store.create_project("Other", project_id="other")
    store.bind("other", CONNECTION, "ga4_property", DOCS_PROPERTY)
    with pytest.raises(ReadError, match="bound to 2 projects"):
        await site.service().run(CALLER, PROJECT, definition=TOTALS)
    assert not [u for u in site.api.seen if "analyticsdata" in u]
    assert LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM) == []


@pytest.mark.parametrize("pull_delay", [0.0, 0.3], ids=["fast-pulls", "pulls-under-load"])
async def test_a_slow_publish_answers_both_calls_at_once_and_the_answer_lands(
    site: Site, pull_delay: float
) -> None:
    release = threading.Event()
    started: list[float] = []
    finished: list[float] = []
    published = threading.Semaphore(0)  # one permit per finished publish: the test syncs on it, not on time

    def slow_publish(engine: Engine) -> int:
        started.append(1)
        assert release.wait(120)
        try:
            n = refresh_warehouse(site.folder, engine)
            finished.append(1)
            return n
        finally:
            published.release()

    service = site.service(slow_publish, wait=PUBLISH_WAIT, transport=SlowGa4(site.api, pull_delay))
    server = build_server(None, site.reader, None, service)
    marker = auth_context_var.set(AuthenticatedUser(CALLER.access_token()))
    try:
        loop = asyncio.get_running_loop()
        began = loop.time()
        first, second = await asyncio.gather(
            server.call_tool(TOOL, {"project": PROJECT, "definition": TOTALS}),
            server.call_tool(TOOL, {"project": PROJECT, "definition": LIVE_FUNNEL}),
        )
        elapsed = loop.time() - began
    finally:
        auth_context_var.reset(marker)
    assert not finished  # both calls answered while every publish was still held
    assert elapsed < PUBLISH_WAIT + 10  # within the call budget, not after a publish
    handles = []
    for result in (first, second):
        assert not result.is_error  # type: ignore[union-attr]
        data = result.structured_content  # type: ignore[union-attr]
        assert data is not None
        assert list(data)[:2] == ["provenance", "untrusted"]
        assert data["report"]["published"] is False
        assert data["total_rows"] > 0
        handles.append({**data["report"], "row_count": data["total_rows"]})
    pulls = {p.pull_id for p in LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)}
    assert {h["pull_id"] for h in handles} == pulls

    def landed() -> bool:
        return all(
            len(site.reader.query(CALLER, PROJECT, h["read_sql"]).rows) == h["row_count"] for h in handles
        )

    release.set()
    for _ in range(2):  # the publishes go on after the calls returned: one shared, or one per pull
        assert await asyncio.to_thread(published.acquire, True, 300)
        if landed():
            break
    for h in handles:
        assert len(site.reader.query(CALLER, PROJECT, h["read_sql"]).rows) == h["row_count"]
    assert 1 <= len(started) <= 2  # the second pull shared a queued publish or queued its own


async def _two_calls_of_one_definition(
    site: Site,
    wait: float,
    monkeypatch: pytest.MonkeyPatch,
    published: threading.Semaphore | None = None,
) -> tuple[list[Any], list[str]]:
    """Two concurrent runs of TOTALS whose publish starts only once both pulls are in the lake.

    Each call asks for its publish right after its pull is written, so the second such request is the
    deterministic signal that both pulls are in the lake (no polling with a fixed sleep). ``published``,
    when given, gets one permit per finished publish."""
    release = threading.Event()

    def held_publish(engine: Engine) -> int:
        assert release.wait(120)
        try:
            return refresh_warehouse(site.folder, engine)
        finally:
            if published is not None:
                published.release()

    service = site.service(held_publish, wait=wait)
    both_pulled = asyncio.Event()
    asked: list[None] = []
    publish_after_pull = service._publish_after_pull

    def counted() -> "asyncio.Future[object]":
        asked.append(None)
        if len(asked) == 2:
            both_pulled.set()
        return publish_after_pull()

    monkeypatch.setattr(service, "_publish_after_pull", counted)

    async def call() -> Any:
        return await service.run(CALLER, PROJECT, definition=TOTALS)

    calls = [asyncio.ensure_future(call()), asyncio.ensure_future(call())]
    waiting = asyncio.ensure_future(both_pulled.wait())
    # a call may return (its own pull's page) before the other's pull is written; wait for both pulls, or
    # for both calls to end without them (then surface their outcomes)
    while not waiting.done() and not all(c.done() for c in calls):
        pending = {waiting, *(c for c in calls if not c.done())}
        await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
    if not both_pulled.is_set():
        waiting.cancel()
        raise AssertionError([c.exception() or c.result() for c in calls])
    pulls = sorted(p.pull_id for p in LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM))
    assert len(pulls) == 2
    release.set()
    return list(await asyncio.gather(*calls)), pulls


async def test_a_pending_handle_stays_readable_when_a_newer_pull_of_its_definition_lands(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Review r1 regression: core.ga4_report_rows keeps only the newest pull of a definition and range, so the
    # older handle's read_sql gave zero rows after publication although both pulls were published
    published = threading.Semaphore(0)  # one permit per finished publish: the test syncs on it, not on time
    results, pulls = await _two_calls_of_one_definition(site, PUBLISH_WAIT, monkeypatch, published)
    handles = [{"pull_id": run.pull_id, "read_sql": run.read_sql, "row_count": page.structured["total_rows"]}
               for page, run in results]  # fmt: skip
    assert sorted(h["pull_id"] for h in handles) == pulls

    def landed() -> bool:
        return all(
            len(site.reader.query(CALLER, PROJECT, h["read_sql"]).rows) == h["row_count"] for h in handles
        )

    for _ in range(2):  # the publishes go on after the calls returned: one shared, or one per pull
        assert await asyncio.to_thread(published.acquire, True, 300)
        if landed():
            break
    for h in handles:
        assert h["row_count"] > 0
        assert len(site.reader.query(CALLER, PROJECT, h["read_sql"]).rows) == h["row_count"]


async def test_an_overtaken_call_still_reads_its_own_answer(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    # each call answers from its own pull (P15.18), so the overtaken call never reads the newer pull's
    # rows or an empty core; the call budget is tested elsewhere, here it only must not expire
    results, pulls = await _two_calls_of_one_definition(site, 600.0, monkeypatch)
    assert sorted(run.pull_id for _, run in results) == pulls
    first, second = (rows_of(page.structured) for page, _ in results)
    assert first, "the overtaken call read its own pull as empty"
    assert first == second  # the same definition over the same GA4 answer


# --- P14.24: the funnel contract in the schema and the call budget ------------------------------------------


async def test_funnel_contract_is_in_the_tool_schema(site: Site) -> None:
    server = build_server(None, site.reader, None, site.service())
    [tool] = [t for t in await server.list_tools() if t.name == TOOL]
    schema = tool.model_dump(mode="json", by_alias=True)["inputSchema"]
    definition = schema["$defs"]["Definition"]["properties"]
    metrics = definition["metrics"]["description"]
    assert "funnel" in metrics
    for name in METRICS:
        assert name in metrics
    assert "funnel" in definition["dimension_filter"]["description"]
    with pytest.raises(DefinitionError) as refused:
        parse_definition({**LIVE_FUNNEL, "metrics": ["activeUsers"]}, today=NOW.date())
    for name in METRICS:
        assert name in str(refused.value)
    assert "step" in str(refused.value)
    with pytest.raises(DefinitionError, match="dimension_filter"):
        parse_definition({**LIVE_FUNNEL, "dimension_filter": {"filter": {}}}, today=NOW.date())


class SlowGa4:
    """The fake GA4 that answers a Data API request only after ``delay`` seconds."""

    def __init__(self, api: FakeGa4Api, delay: float) -> None:
        self.api, self.delay = api, delay

    async def __call__(self, request: Any) -> Any:
        if "analyticsdata" in str(request.url):
            await asyncio.sleep(self.delay)
        return await self.api(request)


class LoopClock:
    """Moves the running loop's clock forward: a fake step "takes" budget time without a real sleep.

    The call's budget, the pull's ``timeout_at`` and the publish wait all read ``loop.time()``, so a step that
    advances this clock uses up exactly that much of the budget, whatever the host's load."""

    def __init__(self, loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> None:
        self.loop, self.offset = loop, 0.0
        real = loop.time
        monkeypatch.setattr(loop, "time", lambda: real() + self.offset)

    def advance(self, seconds: float) -> None:
        self.offset += seconds
        self.loop.call_soon_threadsafe(lambda: None)  # wake the loop so a timer now due fires


class TimedGa4:
    """The fake GA4 whose Data API request takes ``seconds`` of the loop clock."""

    def __init__(self, api: FakeGa4Api, clock: LoopClock, seconds: float) -> None:
        self.api, self.clock, self.seconds = api, clock, seconds

    async def __call__(self, request: Any) -> Any:
        if "analyticsdata" in str(request.url):
            self.clock.advance(self.seconds)
        return await self.api(request)


async def test_the_call_returns_within_its_budget_including_the_pull(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P14.24 regression: the publish wait started only after the pull, so a call took pull + wait and a
    # client with the 60 s default timeout gave up before it got the handle. The GA4 request takes 20 s of a
    # 30 s budget and the held publish the other 10 s, both on the loop clock. Since P15.18 the call never
    # waits for the publish: it answers from its pull at once, unpublished.
    budget, pull, slack = 30.0, 20.0, 10.0
    loop = asyncio.get_running_loop()
    clock = LoopClock(loop, monkeypatch)
    release = threading.Event()

    def never_publishes(engine: Engine) -> int:
        clock.advance(budget - pull)
        release.wait(60)
        return 0

    service = site.service(never_publishes, wait=budget, transport=TimedGa4(site.api, clock, pull))
    began = loop.time()
    try:
        page, run = await service.run(CALLER, PROJECT, definition=TOTALS)
        elapsed = loop.time() - began
        assert run is not None
        assert run.published is False
        assert page.rows_shown > 0
    finally:
        release.set()
    # the budget plus the host's real overhead (slack); a wait past the budget adds the 20 s the pull took
    assert elapsed < budget + slack


async def test_a_ga4_request_past_the_budget_is_refused_and_records_nothing(site: Site) -> None:
    service = site.service(wait=0.3, transport=SlowGa4(site.api, 2.0))
    loop = asyncio.get_running_loop()
    began = loop.time()
    with pytest.raises(ReadError, match="GA4 did not answer within"):
        await service.run(CALLER, PROJECT, definition=TOTALS)
    assert loop.time() - began < 1.0
    assert len(LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)) == 0
    assert Ga4ToolLedger(site.engine).spent(DOCS_PROPERTY, NOW).today == 0


# --- P17 review R3-1: a running erasure and the call's budget ----------------------------------------------


class OverlappingGa4:
    """The fake GA4 whose Data API request takes ``seconds`` of the loop clock; ``overlap`` is set once it
    ran ``after`` seconds (the erasure beside it ends then)."""

    def __init__(self, api: FakeGa4Api, clock: LoopClock, seconds: float, after: float) -> None:
        self.api, self.clock, self.seconds, self.after = api, clock, seconds, after
        self.overlap = threading.Event()

    async def __call__(self, request: Any) -> Any:
        if "analyticsdata" in str(request.url):
            self.clock.advance(self.after)
            self.overlap.set()
            self.clock.advance(self.seconds - self.after)
            await asyncio.sleep(0.01)  # a real suspension: a call past its budget is cancelled here
        return await self.api(request)


def _erasure_beside(folder: Path, until: Callable[[], object]) -> tuple[threading.Thread, threading.Event]:
    """``person_purge`` in a worker thread: holds the erasure lock until ``until`` returns."""
    held = threading.Event()

    def run() -> None:
        with erasure_lock(folder):
            held.set()
            until()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, held


async def test_an_erasure_ending_during_the_ga4_request_keeps_the_report(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the referee's scenario: the call starts with 20 s left on the erasure lock and a report that takes
    # 25 s; the fetch overlaps the erasure, so the report is stored within the 40 s budget. A fetch that
    # waited for the erasure first ended at 45 s and stored nothing.
    budget, request, erasure_left = 40.0, 25.0, 20.0
    clock = LoopClock(asyncio.get_running_loop(), monkeypatch)
    ga4 = OverlappingGa4(site.api, clock, request, erasure_left)

    def rest_of_the_erasure() -> None:
        if not ga4.overlap.wait(2.0):  # the request did not run beside the erasure
            clock.advance(erasure_left)  # so the erasure's 20 s pass before it starts

    eraser, held = _erasure_beside(site.folder, rest_of_the_erasure)
    assert await asyncio.to_thread(held.wait, 5)
    try:
        page, run = await site.service(wait=budget, transport=ga4).run(CALLER, PROJECT, definition=TOTALS)
    finally:
        await asyncio.to_thread(eraser.join, 10)
    assert run is not None
    assert page.rows_shown > 0
    [pull] = LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)
    assert pull.status == "written"


async def test_an_erasure_outlasting_the_budget_is_named_and_nothing_is_stored(site: Site) -> None:
    # the report was fetched (its GA4 tokens are spent and recorded) but the erasure still holds the lake:
    # the call says so instead of "GA4 did not answer", and writes no pull
    release = threading.Event()
    eraser, held = _erasure_beside(site.folder, lambda: release.wait(10))
    assert await asyncio.to_thread(held.wait, 5)
    try:
        with pytest.raises(ReadError, match="personal data erasure is running"):
            await site.service(wait=0.5).run(CALLER, PROJECT, definition=TOTALS)
    finally:
        release.set()
        await asyncio.to_thread(eraser.join, 10)
    assert LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM) == []
    assert Ga4ToolLedger(site.engine).spent(DOCS_PROPERTY, NOW).today > 0


class CountingGa4:
    """The fake GA4 that counts its Data API requests; ``both`` is set once two of them ran."""

    def __init__(self, api: FakeGa4Api) -> None:
        self.api, self.requests = api, 0
        self.both = threading.Event()

    async def __call__(self, request: Any) -> Any:
        if "analyticsdata" in str(request.url):
            self.requests += 1
            if self.requests >= 2:
                self.both.set()
        return await self.api(request)


async def test_a_report_waiting_to_write_does_not_hold_the_next_ga4_request(site: Site) -> None:
    # P17 review round 1 (P17F-r0-2): the first call has its answer and settled its quota but waits for a
    # running erasure to write. A second call's GA4 request must run beside that wait, not after the
    # erasure: only its own write waits. With the service-wide GA4 lock held through the first call's write
    # wait, the second request ran only after the erasure ended.
    ga4 = CountingGa4(site.api)
    seen_during_erasure = threading.Event()

    def until_both_requests_ran() -> None:
        if ga4.both.wait(5.0):
            seen_during_erasure.set()

    eraser, held = _erasure_beside(site.folder, until_both_requests_ran)
    assert await asyncio.to_thread(held.wait, 5)
    service = site.service(wait=30.0, transport=ga4)
    try:
        other = {**TOTALS, "dimensions": ["country"]}
        results = await asyncio.gather(
            service.run(CALLER, PROJECT, definition=TOTALS), service.run(CALLER, PROJECT, definition=other)
        )
    finally:
        await asyncio.to_thread(eraser.join, 10)
    assert seen_during_erasure.is_set()
    assert all(run is not None for _, run in results)
    assert len(LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)) == 2


# --- P17 review round 2: the answer is what the lake stored, and the newest GA4 answer stays current --------

ERASED = "person-erased"
"""A person's id as a configured GA4 custom dimension reports it (invented)."""
KEPT = "person-kept"
BY_USER = {**TOTALS, "dimensions": ["customEvent:user_id"]}


class AnsweredGa4:
    """The fake GA4 that sets ``answered`` once it answered a Data API request."""

    def __init__(self, api: FakeGa4Api) -> None:
        self.api = api
        self.answered = threading.Event()

    async def __call__(self, request: Any) -> Any:
        response = await self.api(request)
        if "analyticsdata" in str(request.url):
            self.answered.set()
        return response


async def test_a_row_the_lake_dropped_for_an_erasure_is_not_in_the_answer(site: Site) -> None:
    # P17F-r1-P17-02: GA4 answers a report by a custom user-id dimension while the person is being erased;
    # the write reads the erasure's list and drops the person's row, so the page (and the result sql_page
    # pages through) must hold exactly the stored rows. It held the call's in-memory batch, the person
    # included, also when the stored pull had no row of them.
    site.api.properties[0].rows += [  # type: ignore[index]
        {"dims": {"customEvent:user_id": ERASED}, "metrics": {"activeUsers": "3"}},
        {"dims": {"customEvent:user_id": KEPT}, "metrics": {"activeUsers": "4"}},
    ]
    ga4 = AnsweredGa4(site.api)

    def erase_once_ga4_answered() -> None:
        ga4.answered.wait(5.0)
        add_suppression(site.folder, {id_hash(ERASED)}, held=True)  # the erasure's step: the list

    eraser, held = _erasure_beside(site.folder, erase_once_ga4_answered)
    assert await asyncio.to_thread(held.wait, 5)
    try:
        page, run = await site.service(wait=30.0, transport=ga4).run(CALLER, PROJECT, definition=BY_USER)
    finally:
        await asyncio.to_thread(eraser.join, 10)
    assert run is not None
    assert ga4.answered.is_set()
    [pull] = LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)
    assert pull.rows == 1
    rows = rows_of(page.structured)
    assert [r["dimensions"] for r in rows] == ['{"customEvent:user_id":"person-kept"}']
    assert page.structured["total_rows"] == pull.rows
    assert ERASED not in page.text


class NewerSecondGa4:
    """The fake GA4 whose second Data API answer is newer: GA4 revised the platform row in between."""

    def __init__(self, api: FakeGa4Api) -> None:
        self.api, self.requests = api, 0

    async def __call__(self, request: Any) -> Any:
        if "analyticsdata" in str(request.url):
            self.requests += 1
            if self.requests == 2:
                for row in self.api.properties[0].rows:  # type: ignore[index]
                    if set(row["dims"]) == {"platform"}:
                        row["metrics"] = {"activeUsers": "999"}
            await asyncio.sleep(0.01)  # the two answers are apart in time
        return await self.api(request)


async def test_an_older_answer_written_last_does_not_replace_the_newer_one(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17F-r1-P17-03: two calls of one definition and range. The first has GA4's older answer and still
    # waits for its lake admission (an erasure ran) when the second, answered later, writes; the first then
    # writes last. core.ga4_report_rows must keep the newer answer: a pull ranks by when GA4 answered it,
    # not by when its write got in. It ranked by the write, so the older answer became current.
    entered: list[int] = []
    second_wrote = asyncio.Event()

    @asynccontextmanager
    async def ordered(data_dir: Path) -> AsyncIterator[None]:
        n = len(entered)
        entered.append(n)
        if n == 0:
            await second_wrote.wait()  # still polling for admission while the second call writes
        async with pull_admission(data_dir):
            yield
        if n == 1:
            second_wrote.set()

    monkeypatch.setattr("mia.mcp.ga4_tool.pull_admission", ordered)
    service = site.service(wait=60.0, transport=NewerSecondGa4(site.api))
    results = await asyncio.gather(
        service.run(CALLER, PROJECT, definition=TOTALS), service.run(CALLER, PROJECT, definition=TOTALS)
    )
    await service.published()
    by_value = {rows_of(page.structured)[0]["value"]: run for page, run in results}
    assert set(by_value) == {"130.000000000", "999.000000000"}
    newer = by_value["999.000000000"]
    assert newer is not None
    assert len(LakeWriter(site.folder / "lake").pulls("ga4", AGENT_STREAM)) == 2
    current_sql = (
        "SELECT pull_id, value FROM core.ga4_report_rows "  # noqa: S608 - the id comes from MIA
        f"WHERE report_def_id = '{newer.report_def_id}'"
    )
    current = site.reader.query(CALLER, PROJECT, current_sql)
    assert [(str(p), str(v)) for p, v in current.rows] == [(newer.pull_id, "999.000000000")]
