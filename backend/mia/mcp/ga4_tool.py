# SPDX-License-Identifier: AGPL-3.0-only

"""``source_query_ga4`` (P5.02, docs/mcp/tools.md, docs/connectors/ga4.md): an agent's own GA4 report.

The tool runs one agent definition against a GA4 property of one project: a Data API ``runReport``
(``v1beta``) or ``runFunnelReport`` (``v1alpha``) over a date range. It is a read tool that reaches the
source (``readOnlyHint``, ``openWorldHint``): it changes nothing at Google.

1. **Scope (U-09):** the token needs ``read``; the project must be one project the token may read (never
   ``portfolio``) and the property one of the project's ``ga4_property`` bindings.
2. **Quota protection:** the tool has its own share of the property's GA4 quota tokens (``ToolBudget``, per
   Pacific day and per hour, from the ledger of every answer's ``propertyQuota``) and always leaves the
   property's ``TOOL_RESERVE``; a refused request is never sent, and the message names the wait.
3. **Lake and answer (P15.18, ADR-0048):** the answer is one ``ga4/agent_reports`` pull (write-once,
   V-01). The result page is built from the rows the call itself wrote, projected exactly like
   ``hist.ga4_report_rows_versions`` (``mia.warehouse.agent_pull``), without waiting for a warehouse
   publish: provenance first (naming the lake pull while no published generation holds it), the MCP token
   budget (8k default, 20k max) and ``query_id`` paging (U-03), the exposure policy (S-10). The publish
   starts in the background, so ``read_sql`` reads the same rows through ``sql_query`` later.
4. **Definitions:** every definition the tool runs is recorded for the project (``ga4_saved_reports``, with
   ``saved`` = false unless saved, P14.24); ``save`` keeps it, ``schedule`` also puts it on the daily
   ``agent_reports`` pull; ``saved_report_id`` runs a saved one again. Without a definition or a saved id the
   tool lists every definition of the project (``core.ga4_agent_report_defs``: saved/scheduled, kind,
   dimensions, metrics, filters and the ranges with pulls) and sends nothing to GA4.
5. **Call budget (P14.24):** the wait for the tool's GA4 slot and the GA4 request end within
   ``CALL_BUDGET`` from the call's start, below the 60 s default request timeout of MCP clients; the call
   never waits for the publish (P15.18). The lake write waits for a running personal data erasure
   (``person_purge``) only after GA4 answered, so the request overlaps the erasure instead of queueing
   behind it; an erasure that outlasts the budget is named in the refusal, and nothing is stored (P17
   review R3-1).

Refusals reach the agent as tool errors with a safe message. A failing publish never fails the call: it is
logged with its classified reason, and while publishing is on backoff (P11.32) the page carries a warning
with that reason and ``retry_after``.
"""

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Final

import anyio
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field
from sqlalchemy import Engine

from mia.connectors.base import AuthError, ConnectorError, PermissionMissing, RateLimited
from mia.connectors.ga4 import Ga4Connector
from mia.connectors.ga4.connector import AgentPull
from mia.connectors.ga4.custom import (
    AGENT_STREAM,
    FUNNEL_METRICS,
    TOOL_RESERVE,
    AgentReport,
    DefinitionError,
    ToolBudget,
    agent_account,
    load_definition,
    parse_definition,
)
from mia.connectors.ga4.reports import QuotaGuard, until_next_day, until_next_hour
from mia.lake.suppression import pull_admission
from mia.lake.writer import LakeWriter
from mia.mcp.budget import Page
from mia.mcp.read_tools import Budget, Project, ResultPage
from mia.mcp.reader import Caller, LakeAnswer, ReadError, ReadService
from mia.state.action_log import applied_changes
from mia.state.demo import demo_connections
from mia.state.ga4 import Ga4ToolLedger, SavedReportStore
from mia.state.live_reads import live_reads
from mia.state.projects import ProjectStore
from mia.warehouse import publish_state
from mia.warehouse.agent_pull import pull_rows
from mia.warehouse.publish_state import PublishBackoff, PublishDeferredError
from mia.warehouse.reportdefs import GA4_AGENT_REPORT_DEFS, definition_parts

log = logging.getLogger(__name__)

TOOL: Final = "source_query_ga4"
TABLE: Final = "core.ga4_report_rows"
PULL_TABLE: Final = "hist.ga4_report_rows_versions"
"""Where a call's own pull is read once published: core keeps only the newest pull of a definition and range,
so a pull a concurrent call of the same definition overtook would read as empty there (P11 review r1). The
call's page has this relation's columns, provenance and caveats (P15.18)."""
RAW_RELATION: Final = "raw.ga4__agent_reports"
"""The raw relation of the call's lake pull, named in the page's provenance until it is published."""
SOURCE_HINTS: Final = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)
"""Reads only, but every call spends GA4 quota and writes a new pull (not idempotent), and it reaches
Google (open world)."""
PROPERTY_SELECTOR: Final = "ga4_property"
DEMO_PROPERTY_ANSWER: Final = (
    "this is the demo's GA4 property: MIA sends no request for it, and its events_daily report (day x event "
    "name x platform x app version) is already stored in core.ga4_report_rows; read it with sql_query "
    "(report_def_id = 'events_daily')"
)
"""The answer on a demo GA4 connection (P22.03, ``mia.state.demo``): no request leaves MIA (U-05)."""
RESULT_COLUMNS: Final = (
    "source_date", "range_start", "range_end", "dimensions", "metric", "metric_type", "value", "currency",
    "thresholded", "sampled", "other_row_loss", "other_row",
)  # fmt: skip
_RESULT_SQL: Final = (
    f"SELECT {', '.join(RESULT_COLUMNS)} FROM {PULL_TABLE} "  # noqa: S608 - fixed names, values bound as params
    "WHERE report_def_id = $1 AND pull_id = $2 ORDER BY source_date, dimensions, metric"
)
DEFS_TABLE: Final = GA4_AGENT_REPORT_DEFS
"""The relation whose provenance the listing carries: the definitions MIA copies from ``state.sqlite``."""
LISTED_COLUMNS: Final = (
    "report_def_id", "property_id", "kind", "title", "saved", "scheduled", "dimensions", "metrics", "filters",
    "date_range", "ranges",
)  # fmt: skip
_AGENT_IDS_SQL: Final = (
    "SELECT DISTINCT report_def_id FROM core.ga4_report_rows WHERE starts_with(report_def_id, 'agent_')"
)

CALL_BUDGET: Final = timedelta(seconds=40)
"""How long the wait for the tool's GA4 slot and the GA4 request may take from the call's start (P14.24):
below the 60 s default request timeout of MCP clients (the TypeScript SDK's ``DEFAULT_REQUEST_TIMEOUT_MSEC``).
The warehouse publish after the pull (minutes on a large data folder, pilot: 4 to 7) is never waited for: the
page comes from the call's own pull (P15.18)."""

Credential = Callable[[str], Mapping[str, str]]
ConnectorFactory = Callable[[Mapping[str, str]], Ga4Connector]


def _ga4(credential: Mapping[str, str]) -> Ga4Connector:
    return Ga4Connector(credential)


@dataclass(frozen=True)
class Ga4Run:
    report_def_id: str
    title: str
    kind: str
    property_id: str
    range_start: str
    range_end: str
    pull_id: str
    saved: bool
    scheduled: bool
    tokens_spent_today: int
    tokens_budget_today: int
    tokens_spent_this_hour: int
    tokens_budget_this_hour: int
    published: bool
    read_sql: str


def read_sql(report_def_id: str, pull_id: str) -> str:
    """The ``sql_query`` statement that reads one pull from ``hist.ga4_report_rows_versions`` once a
    published generation holds it; ids from MIA (``agent_<hex>`` and a UUID), never agent text."""
    return (
        f"SELECT {', '.join(RESULT_COLUMNS)} FROM {PULL_TABLE} "  # noqa: S608 - ids from MIA
        f"WHERE report_def_id = '{report_def_id}' AND pull_id = '{pull_id}' "
        "ORDER BY source_date, dimensions, metric"
    )


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Ga4QueryService:
    """The logic of ``source_query_ga4``; every dependency is a callable so tests and the app wire it."""

    def __init__(
        self,
        state: Callable[[], Engine | None],
        reader: ReadService,
        lake: Path,
        credential: Credential,
        publish: Callable[[Engine], object],
        *,
        connector: ConnectorFactory = _ga4,
        budget: ToolBudget | None = None,
        clock: Callable[[], datetime] | None = None,
        call_budget: timedelta = CALL_BUDGET,
    ) -> None:
        self._state = state
        self._reader = reader
        self._lake = lake
        self._credential = credential
        self._publish = publish
        self._connector = connector
        self.budget = budget or ToolBudget()
        self._clock = clock or (lambda: datetime.now(UTC))
        self.quota = QuotaGuard(reserve=TOOL_RESERVE)
        """The property quotas GA4 last reported to the tool, held at the tool's reserve."""
        self._lock = asyncio.Lock()
        self.call_budget = call_budget
        self._publishing: asyncio.Future[object] | None = None
        """The newest publish a call started."""
        self._queued = False
        """Whether that publish is still waiting for the one before it (a later pull may share it)."""

    def _engine(self) -> Engine:
        engine = self._state()
        if engine is None:
            raise ReadError("MIA is starting; try again in a moment")
        return engine

    # --- scope --------------------------------------------------------------------------------------------

    def _property(self, project: str, property_id: str | None) -> tuple[str, str]:
        """``(connection_id, property_id)`` of the project's GA4 property; refuses any other property, and a
        property bound to more than one project (P15.18): the warehouse assigns such a property's rows to no
        project, so its published read is empty in project scope and the call's page must not show more
        (U-09)."""
        snapshot = ProjectStore(self._engine()).snapshot()
        bound = sorted(
            {
                (b.selector_value, b.connection_id)
                for b in snapshot.bindings
                if b.project_id == project and b.source == "ga4" and b.selector_type == PROPERTY_SELECTOR
            }
        )
        if not bound:
            raise ReadError(
                "this project has no GA4 property bound; the owner connects Firebase / GA4 and binds a "
                "property to the project in the panel"
            )
        if property_id is None:
            properties = sorted({p for p, _ in bound})
            if len(properties) > 1:
                raise ReadError(
                    f"this project has several GA4 properties; give property_id: {', '.join(properties)}"
                )
            property_id = properties[0]
        found = next((c for p, c in bound if p == property_id.removeprefix("properties/")), None)
        if found is None:
            raise ReadError("that GA4 property is not bound to this project")
        prop = property_id.removeprefix("properties/")
        sharing = sorted(
            {
                b.project_id
                for b in snapshot.bindings
                if b.source == "ga4"
                and b.selector_type == PROPERTY_SELECTOR
                and b.selector_value.removeprefix("properties/") == prop
            }
        )
        if len(sharing) > 1:
            raise ReadError(
                f"GA4 property {prop} is bound to {len(sharing)} projects; MIA assigns its rows to no single "
                "project, so source_query_ga4 does not run on it. The owner binds the property to one "
                "project in the panel"
            )
        connection = next(c for c in snapshot.connections if c.connection_id == found)
        if connection.status == "auth_error":
            raise ReadError(
                "GA4 rejected this connection's credential; the owner renews it in the panel before the tool "
                "can run"
            )
        return found, prop

    # --- quota --------------------------------------------------------------------------------------------

    def _check_budget(self, property_id: str) -> None:
        now = self._clock()
        spent = Ga4ToolLedger(self._engine()).spent(property_id, now)
        if spent.today >= self.budget.tokens_per_day:
            raise RateLimited(
                f"source_query_ga4 spent {spent.today} of its {self.budget.tokens_per_day} GA4 quota tokens "
                f"of property {property_id} today; it can run again after midnight Pacific time",
                retry_after=until_next_day(now),
            )
        if spent.this_hour >= self.budget.tokens_per_hour:
            raise RateLimited(
                f"source_query_ga4 spent {spent.this_hour} of its {self.budget.tokens_per_hour} GA4 quota "
                f"tokens of property {property_id} this hour; it can run again next hour",
                retry_after=until_next_hour(now),
            )

    def _record(self, property_id: str, answer: Mapping[str, Any]) -> None:
        quota = answer.get("propertyQuota")
        consumed = 0
        if isinstance(quota, Mapping) and isinstance(quota.get("tokensPerDay"), Mapping):
            value = quota["tokensPerDay"].get("consumed")
            if isinstance(value, int | str) and not isinstance(value, bool) and str(value).isdigit():
                consumed = int(value)
        Ga4ToolLedger(self._engine()).record(property_id, consumed, self._clock())

    # --- the tool -----------------------------------------------------------------------------------------

    def _publish_after_pull(self) -> "asyncio.Future[object]":
        """A publish that starts after the caller's pull was written (P11.73).

        A publish another call started that has not begun yet is shared; otherwise a new one is queued
        behind the running one (the refresh lock would serialize them anyway). The publish is never cancelled
        when the caller stops waiting: the lake is marked dirty first, so the publisher loop retries a
        failure (``Publisher.publish``)."""
        current = self._publishing
        if current is not None and not current.done() and self._queued:
            return current
        engine = self._engine()

        async def run() -> object:
            if current is not None and not current.done():
                await asyncio.wait({current})
            if self._publishing is task:
                self._queued = False
            return await anyio.to_thread.run_sync(self._publish, engine)

        self._queued = True
        task = asyncio.ensure_future(run())
        task.add_done_callback(_settled)
        self._publishing = task
        return task

    def _definition(
        self, project: str, property_id: str, definition: Mapping[str, Any] | None, saved_id: str | None
    ) -> tuple[AgentReport, bool]:
        if definition is not None and saved_id is not None:
            raise ReadError("give either definition or saved_report_id, not both")
        if saved_id is not None:
            saved = SavedReportStore(self._engine()).get(project, saved_id, property_id)
            if saved is None:
                raise ReadError("no saved definition with that id for this project and property")
            return load_definition(saved.definition_json), saved.scheduled
        if definition is None:
            raise ReadError("give a definition or a saved_report_id")
        try:
            return parse_definition(definition, today=self._clock().astimezone(UTC).date()), False
        except DefinitionError as exc:
            raise ReadError(f"definition: {exc}") from exc

    def saved_reports(self, caller: Caller, project: str, budget: int | None = None) -> Page:
        """Every definition the project ran or saved as a result page (P14.24); nothing is sent to GA4.

        The ranges are the definition's complete pulls in the lake (also the scheduled ones, before any
        publish). A warning counts the ``agent_*`` ids of the project's ``core.ga4_report_rows`` that have no
        stored definition (pulled before every run was recorded)."""
        project_id = self._reader.project_scope(caller, project)
        lake = LakeWriter(self._lake)
        rows = []
        stored = SavedReportStore(self._engine()).of_project(project_id)
        for r in stored:
            parts = definition_parts(r.definition_json)
            pulls = lake.pulls("ga4", AGENT_STREAM, agent_account(r.property_id, r.report_def_id))
            ranges = sorted(
                {
                    f"{p.window_start.isoformat()}..{p.window_end.isoformat()}"
                    for p in pulls
                    if p.complete and p.window_start is not None and p.window_end is not None
                }
            )
            rows.append(
                (
                    r.report_def_id,
                    r.property_id,
                    r.kind,
                    r.title,
                    r.saved,
                    r.scheduled,
                    parts["dimensions"],
                    parts["metrics"],
                    parts["dimension_filter"] if r.kind == "report" else parts["steps"],
                    parts["date_range"],
                    ranges,
                )
            )
        page = self._reader.rows_page(caller, project_id, DEFS_TABLE, LISTED_COLUMNS, rows, budget)
        missing = self._undefined_agent_reports(caller, project_id, {r.report_def_id for r in stored})
        if not missing:
            return page
        note = (
            f"{missing} agent_* report_def_id(s) in core.ga4_report_rows of this project have no stored "
            "definition (pulled before source_query_ga4 recorded every run); their dimensions, metrics and "
            "filters are not known to MIA, so read their rows by report_def_id and range only"
        )
        structured = dict(page.structured)
        structured["warnings"] = [*list(structured.get("warnings") or []), note]  # type: ignore[call-overload]
        return replace(page, text=f"{page.text}\nwarning: {note}", structured=structured)

    def _undefined_agent_reports(self, caller: Caller, project_id: str, known: set[str]) -> int:
        try:
            found = self._reader.query(caller, project_id, _AGENT_IDS_SQL)
        except ReadError:
            return 0  # no published generation yet: nothing to count
        return len({str(r[0]) for r in found.rows} - known)

    async def run(
        self,
        caller: Caller,
        project: str,
        *,
        definition: Mapping[str, Any] | None = None,
        saved_report_id: str | None = None,
        property_id: str | None = None,
        save: bool = False,
        schedule: bool | None = None,
        budget: int | None = None,
    ) -> tuple[Page, Ga4Run | None]:
        began = asyncio.get_running_loop().time()
        if definition is None and saved_report_id is None:
            if save or schedule is not None:
                raise ReadError("save and schedule need a definition or a saved_report_id")
            page = await anyio.to_thread.run_sync(partial(self.saved_reports, caller, project, budget))
            return page, None
        project_id = await anyio.to_thread.run_sync(self._reader.project_scope, caller, project)
        connection_id, prop = await anyio.to_thread.run_sync(self._property, project_id, property_id)
        if connection_id in await anyio.to_thread.run_sync(demo_connections, self._engine()):
            # P22.03: the demo property has no API behind it; nothing is sent (U-05)
            raise ReadError(DEMO_PROPERTY_ANSWER)
        report, was_scheduled = self._definition(project_id, prop, definition, saved_report_id)
        today = self._clock().astimezone(UTC).date()
        start, end = report.date_range(today)
        if end >= today or end < start:
            raise ReadError("the saved definition's fixed range is not a past range")
        deadline = began + self.call_budget.total_seconds()
        try:
            connector = self._connector(self._credential(connection_id))
        except LookupError as exc:
            raise ReadError("no credential is saved for the GA4 connection; the owner saves one") from exc
        pulled: AgentPull | None = None
        admission = _WriteAdmission(self._lake.parent, _HeldLock(self._lock))
        try:
            # one GA4 request at a time (the ledger is checked against settled spending); the wait for the
            # lock, the request and the lake write's wait for a running erasure share the call's budget, and
            # an expiry stores nothing (P14.24, P17 review R3-1). The lock is let go once GA4 answered and
            # the spending is settled, before the write waits for an erasure: the next call's request runs
            # meanwhile (P17 review round 1)
            async with asyncio.timeout_at(deadline), admission.request:
                pulled = await self._pull(connector, prop, report, today, admission)
        except TimeoutError:
            if pulled is None and admission.waiting:
                budget = int(self.call_budget.total_seconds())
                raise ReadError(
                    "GA4 answered, but a personal data erasure is running and holds the lake past this "
                    f"call's {budget} s budget: the report was not stored (its GA4 quota tokens are spent). "
                    "Try again once the erasure has finished"
                ) from None
            if pulled is None:  # an expiry after the lake write (no await left) still keeps the pull
                raise ReadError(
                    f"GA4 did not answer within {int(self.call_budget.total_seconds())} s (this call's "
                    "budget, below the usual MCP client timeout); nothing was stored. Try again, or ask a "
                    "shorter range or fewer dimensions"
                ) from None
        store = SavedReportStore(self._engine(), clock=self._clock)
        saved = save or schedule is not None or saved_report_id is not None
        scheduled = was_scheduled if schedule is None else schedule
        if saved:
            store.save(
                project_id,
                prop,
                report.report_def_id,
                kind=report.kind,
                title=report.title,
                definition_json=report.to_json(),
                scheduled=scheduled,
                created_by=caller.token_id,
            )
        else:  # every run is recorded, so its definition stays listable (P14.24)
            store.record_run(
                project_id,
                prop,
                report.report_def_id,
                kind=report.kind,
                title=report.title,
                definition_json=report.to_json(),
                created_by=caller.token_id,
            )
        # the publish runs in the background, outside the lock (P11.73): the call never waits for it and
        # answers from its own pull (P15.18); later sql_query reads of read_sql see the published rows
        publishing = self._publish_after_pull()
        return await self._answer(
            caller, project_id, report, prop, pulled, (start, end), saved and scheduled, saved, budget,
            published=_succeeded(publishing),
        )  # fmt: skip

    async def published(self) -> None:
        """Wait for the newest publish a call started (and the ones before it); its outcome is logged."""
        current = self._publishing
        if current is not None:
            await asyncio.wait({current})

    async def _pull(
        self,
        connector: Ga4Connector,
        prop: str,
        report: AgentReport,
        today: date,
        admission: "_WriteAdmission",
    ) -> AgentPull:
        try:
            return await connector.pull_agent_report_to_lake(
                connector.client(),
                LakeWriter(self._lake),
                prop,
                report,
                today,
                quota=self.quota,
                before=partial(self._check_budget, prop),
                after=partial(self._record, prop),
                admit=admission,
            )
        except DefinitionError as exc:
            raise ReadError(str(exc)) from exc
        except RateLimited as exc:
            raise ReadError(f"GA4 quota protection: {exc}") from exc
        except PermissionMissing as exc:
            raise ReadError(f"GA4 refused the property: {exc}") from exc
        except AuthError as exc:
            raise ReadError(f"GA4 rejected the credential: {exc}") from exc
        except ConnectorError as exc:
            raise ReadError(f"GA4 request failed ({type(exc).__name__}): {exc}") from exc

    async def _answer(
        self,
        caller: Caller,
        project_id: str,
        report: AgentReport,
        prop: str,
        pulled: AgentPull,
        answered: tuple[date, date],
        scheduled: bool,
        saved: bool,
        budget: int | None,
        *,
        published: bool,
    ) -> tuple[Page, Ga4Run]:
        """The page of the call's own pull (P15.18): its rows as ``hist.ga4_report_rows_versions`` serves
        them, with that relation's provenance and caveats and, until published, the lake pull named."""
        start, end = answered
        record = pulled.record
        rows = await anyio.to_thread.run_sync(pull_rows, pulled.batch, RESULT_COLUMNS)
        pending = None if published else LakeAnswer(record.pull_id, record.pulled_at, RAW_RELATION)
        page = await anyio.to_thread.run_sync(
            partial(
                self._reader.rows_page,
                caller,
                project_id,
                PULL_TABLE,
                RESULT_COLUMNS,
                rows,
                budget,
                pending=pending,
            )
        )
        deferred = publish_state.PUBLISH_BACKOFF.retry_at()
        if deferred is not None:
            reason = publish_state.PUBLISH_BACKOFF.reason or publish_state.OTHER
            note = (
                f"the warehouse publish is on backoff ({reason}) until {_iso(deferred)}: read_sql returns "
                "this answer only after the next successful publish (see sync_status)"
            )
            structured = dict(page.structured)
            structured["warnings"] = [*list(structured.get("warnings") or []), note]  # type: ignore[call-overload]
            page = replace(page, text=f"{page.text}\nwarning: {note}", structured=structured)
        spent = Ga4ToolLedger(self._engine()).spent(prop, self._clock())
        run = Ga4Run(
            report_def_id=report.report_def_id,
            title=report.title,
            kind=report.kind,
            property_id=prop,
            range_start=start.isoformat(),
            range_end=end.isoformat(),
            pull_id=record.pull_id,
            saved=saved,
            scheduled=scheduled,
            tokens_spent_today=spent.today,
            tokens_budget_today=self.budget.tokens_per_day,
            tokens_spent_this_hour=spent.this_hour,
            tokens_budget_this_hour=self.budget.tokens_per_hour,
            published=published,
            read_sql=read_sql(report.report_def_id, record.pull_id),
        )
        log.info("source_query_ga4 %s on %s", report.report_def_id, agent_account(prop, report.report_def_id))
        return page, run


class _HeldLock:
    """The service's GA4 request lock for one call: taken on entry, let go by ``release`` (once GA4
    answered) or on exit, whichever comes first."""

    def __init__(self, lock: asyncio.Lock) -> None:
        self._lock, self._held = lock, False

    async def __aenter__(self) -> None:
        await self._lock.acquire()
        self._held = True

    async def __aexit__(self, *exc: object) -> None:
        self.release()

    def release(self) -> None:
        if self._held:
            self._held = False
            self._lock.release()


class _WriteAdmission:
    """The lake write's admission of one call (P17 review R3-1): entered only after GA4 answered, so the
    request overlaps a running erasure instead of waiting for it. Entering it first lets go of the service's
    GA4 request lock (the answer is in and its spending settled), so another call's request never waits for
    this call's write (P17 review round 1). The write itself still waits for the erasure without blocking the
    loop (``pull_admission``) and reads the suppression list then, so the erasure's ids are dropped; an agent
    report feeds no identity link, so the erasure's link scan has nothing to wait for while it downloads."""

    def __init__(self, data_dir: Path, request: _HeldLock) -> None:
        self.data_dir = data_dir
        self.request = request
        self.waiting = False

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[None]:
        self.request.release()
        self.waiting = True
        async with pull_admission(self.data_dir):
            self.waiting = False
            yield


def _succeeded(task: "asyncio.Future[object]") -> bool:
    """Whether a publish has already finished without error (the call never waits for it)."""
    return task.done() and not task.cancelled() and task.exception() is None


def _settled(task: "asyncio.Future[object]") -> None:
    """Retrieve a background publish's outcome so a failure nobody waits for is logged, not lost."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None and not isinstance(exc, PublishDeferredError):
        log.warning("warehouse publish after source_query_ga4 failed (%s)", publish_state.classify(exc))


# --- the warehouse refresh of the app ---------------------------------------------------------------------

REFRESH_LOCK = threading.Lock()
"""One warehouse refresh at a time in the writer; lake maintenance (compaction, retention and the release of
replaced files, P11.30) holds it too, so it never runs while a rebuild names lake files."""


def refresh_warehouse(folder: Path, engine: Engine, *, backoff: PublishBackoff | None = None) -> int:
    """Rebuild ``mia.duckdb`` from the lake with the current bindings and publish it (the writer process,
    T-01); one refresh at a time. Returns the published generation.

    P11.32: the outcome is recorded in ``state.sqlite`` (``mia.warehouse.publish_state``): a failure sets
    ``warehouse.publish_failing_since``, the classified reason and the redacted error and is raised again; a
    success clears them. While ``backoff`` (default: the writer's ``PUBLISH_BACKOFF``) holds publishing after
    repeated identical failures, nothing is built and ``PublishDeferredError`` is raised. The last good
    generation keeps serving either way.

    P11.33: the app calls it only through its ``mia.warehouse.publisher.Publisher`` (pull jobs mark the lake
    dirty and never wait on it; ``source_query_ga4``, a project deletion and the rebuild after an upgrade
    call ``Publisher.publish``)."""
    from mia.datadir import WAREHOUSE_FILE
    from mia.lake.barrier import building
    from mia.lake.compaction import release_replaced
    from mia.state.generations import GenerationStore
    from mia.warehouse.catalog import catalog_dir, load_catalog
    from mia.warehouse.generations import publish_warehouse
    from mia.warehouse.graph import load_models, models_dir
    from mia.warehouse.raw import lake_files_in_use, rebuild_warehouse

    gate = backoff if backoff is not None else publish_state.PUBLISH_BACKOFF
    with REFRESH_LOCK:
        retry_at = gate.retry_at()
        if retry_at is not None:
            raise PublishDeferredError(retry_at, gate.reason)
        started = gate.now()
        publish_state.record_attempt(engine, started)
        try:
            with building(folder):  # P17 review r1: one build of mia.duckdb at a time, across processes
                result = rebuild_warehouse(
                    folder / "lake",
                    folder / WAREHOUSE_FILE,
                    load_models(models_dir()),
                    load_catalog(catalog_dir()),
                    ProjectStore(engine).snapshot(),
                    actions=applied_changes(engine),
                    live_reads=live_reads(engine),
                )
                generation = publish_warehouse(result.path, folder, GenerationStore(engine))
        except Exception as exc:
            reason = publish_state.classify(exc)
            gate.failed(reason)
            publish_state.record_failure(engine, started, exc, reason)
            raise
        gate.succeeded()
        publish_state.record_success(engine, gate.now())
        in_use = lake_files_in_use(folder)
        if in_use is not None:
            release_replaced(folder / "lake", in_use)
        return generation.n


# --- registration -----------------------------------------------------------------------------------------


class Ga4RunInfo(BaseModel):
    report_def_id: str = Field(description="agent_<digest>: the definition's id in core.ga4_report_rows.")
    title: str
    kind: str = Field(description="report (runReport) or funnel (runFunnelReport, v1alpha).")
    property_id: str
    range_start: str
    range_end: str
    pull_id: str = Field(description="The pull of this answer; core.ga4_report_rows.pull_id.")
    saved: bool
    scheduled: bool
    tokens_spent_today: int = Field(description="GA4 quota tokens this tool spent on the property today.")
    tokens_budget_today: int
    tokens_spent_this_hour: int
    tokens_budget_this_hour: int
    published: bool = Field(
        description="true only when the warehouse publish holding this pull had finished before the page "
        "was built; false: the page is the call's own pull, read it later with read_sql."
    )
    read_sql: str = Field(
        description="The sql_query statement that reads this pull from hist.ga4_report_rows_versions once "
        "it is published (sync_status shows the warehouse state)."
    )


class Ga4Page(ResultPage):
    """A result page of ``core.ga4_report_rows`` (or the project's definitions) plus what the run did."""

    report: Ga4RunInfo | None = Field(
        default=None, description="The run: definition id, range, pull, saved/scheduled, quota spent."
    )


class FunnelStepIn(BaseModel):
    name: str = Field(description="Step name, e.g. 'Paywall shown'.")
    filter: dict[str, Any] = Field(description="GA4 FunnelFilterExpression JSON, e.g. a funnelEventFilter.")


class Definition(BaseModel):
    kind: str = Field(default="report", description="'report' (runReport) or 'funnel' (runFunnelReport).")
    title: str | None = Field(default=None, description="Short name of the definition.")
    dimensions: list[str] = Field(
        default_factory=list,
        description="GA4 dimension API names (report: up to 9, 'date' for one row a day; funnel: at most "
        "one breakdown dimension).",
    )
    metrics: list[str] = Field(
        default_factory=list,
        description="report: 1 to 10 GA4 metric API names; funnel: leave empty, GA4 returns "
        f"{', '.join(FUNNEL_METRICS)}.",
    )
    start_date: str | None = Field(default=None, description="First day, YYYY-MM-DD (with end_date).")
    end_date: str | None = Field(default=None, description="Last day, YYYY-MM-DD, before today.")
    last_days: int | None = Field(default=None, description="Instead of dates: the N days ending yesterday.")
    dimension_filter: dict[str, Any] | None = Field(
        default=None,
        description="Report only: GA4 FilterExpression JSON; a funnel filters in each step's filter.",
    )
    steps: list[FunnelStepIn] | None = Field(default=None, description="Funnel steps (2 to 10), in order.")
    open_funnel: bool | None = Field(default=None, description="Funnel: users may enter at any step.")
    limit: int | None = Field(
        default=None, description="Most rows the answer may have (10000, at most 100000)."
    )

    def raw(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True, exclude={"dimensions", "metrics"}) | {
            k: v for k, v in (("dimensions", self.dimensions), ("metrics", self.metrics)) if v
        }


def register_ga4_tool(server: MCPServer, service: Ga4QueryService) -> None:
    """Register ``source_query_ga4`` on ``server``."""

    async def call(
        fn: Callable[..., Awaitable[tuple[Page, Ga4Run | None]]], *args: Any, **kwargs: Any
    ) -> CallToolResult:
        token = get_access_token()
        try:
            if token is None:
                raise ReadError("not authenticated")
            page, run = await fn(Caller.of(token), *args, **kwargs)
        except ReadError as exc:
            raise ToolError(str(exc)) from exc
        structured: dict[str, object] = {**page.structured, "report": None}
        text = page.text
        if run is not None:
            structured["report"] = run.__dict__
            text += (
                f"\nreport_def_id: {run.report_def_id} · range {run.range_start}..{run.range_end} · pull "
                f"{run.pull_id} · saved {str(run.saved).lower()} · scheduled {str(run.scheduled).lower()} · "
                f"GA4 tokens today {run.tokens_spent_today}/{run.tokens_budget_today}"
            )
            if not run.published:
                text += "\nnot yet published: read it later with read_sql"
            text += f"\nread_sql: {run.read_sql}"
        return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=structured)

    @server.tool(
        name=TOOL,
        title="GA4 report or funnel",
        description=(
            "Run your own GA4 Data API report (runReport) or funnel (runFunnelReport, v1alpha) for one "
            "project's GA4 property, within the tool's GA4 quota budget. The answer is written to "
            "core.ga4_report_rows (report_def_id agent_*) and returned as a page with provenance and a "
            "query_id for sql_page. save keeps the definition; schedule also pulls it daily; "
            "saved_report_id reruns a saved one; with neither definition nor saved_report_id every "
            "definition the project ran or saved is listed (core.ga4_agent_report_defs) and GA4 is not "
            "called. The answer comes from the call's own pull at once, also while the warehouse publish "
            "still runs (report.published false); report.read_sql reads the same rows with sql_query once "
            "published, so do not run the definition again to read it."
        ),
        annotations=SOURCE_HINTS,
        structured_output=True,
    )
    async def source_query_ga4(
        project: Project,
        definition: Annotated[
            Definition | None, Field(default=None, description="The report or funnel to run.")
        ] = None,
        saved_report_id: Annotated[
            str | None, Field(default=None, description="Run a saved definition (agent_...) again.")
        ] = None,
        property_id: Annotated[
            str | None,
            Field(default=None, description="GA4 property id; needed when the project has several."),
        ] = None,
        save: Annotated[
            bool, Field(default=False, description="Keep the definition for the project.")
        ] = False,
        schedule: Annotated[
            bool | None,
            Field(default=None, description="true: save and pull it daily; false: take it off the schedule."),
        ] = None,
        budget: Budget = None,
    ) -> Annotated[CallToolResult, Ga4Page]:
        return await call(
            service.run,
            project,
            definition=definition.raw() if definition is not None else None,
            saved_report_id=saved_report_id,
            property_id=property_id,
            save=save,
            schedule=schedule,
            budget=budget,
        )
