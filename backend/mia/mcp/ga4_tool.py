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
3. **Lake and core:** the answer is one ``ga4/agent_reports`` pull (write-once, V-01), the warehouse is
   rebuilt and published, and the result page is read back from ``core.ga4_report_rows`` through the query
   worker and compiler like ``sql_query``: provenance first, the MCP token budget (8k default, 20k max)
   and ``query_id`` paging (U-03), the exposure policy (S-10).
4. **Definitions:** every definition the tool runs is recorded for the project (``ga4_saved_reports``, with
   ``saved`` = false unless saved, P14.24); ``save`` keeps it, ``schedule`` also puts it on the daily
   ``agent_reports`` pull; ``saved_report_id`` runs a saved one again. Without a definition or a saved id the
   tool lists every definition of the project (``core.ga4_agent_report_defs``: saved/scheduled, kind,
   dimensions, metrics, filters and the ranges with pulls) and sends nothing to GA4.
5. **Call budget (P14.24):** a call answers within ``CALL_BUDGET`` from its start, below the 60 s default
   request timeout of MCP clients: the GA4 request gets the remaining time, then the publish wait the rest;
   past it the call returns a ``publish_pending`` handle.

Refusals reach the agent as tool errors with a safe message. When the publish after the pull fails (P11.32),
the result is a structured "pulled, not yet published" error with the classified reason only.
"""

import asyncio
import json
import logging
import threading
from collections.abc import Awaitable, Callable, Mapping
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
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter
from mia.mcp.budget import Page
from mia.mcp.read_tools import Budget, Project, ResultPage
from mia.mcp.reader import Caller, ReadError, ReadService
from mia.mcp.untrusted import field_mark
from mia.state.action_log import applied_changes
from mia.state.ga4 import Ga4ToolLedger, SavedReportStore
from mia.state.live_reads import live_reads
from mia.state.projects import ProjectStore
from mia.warehouse import publish_state
from mia.warehouse.publish_state import PublishBackoff, PublishDeferredError
from mia.warehouse.reportdefs import GA4_AGENT_REPORT_DEFS, definition_parts

log = logging.getLogger(__name__)

TOOL: Final = "source_query_ga4"
TABLE: Final = "core.ga4_report_rows"
PULL_TABLE: Final = "hist.ga4_report_rows_versions"
"""Where a call reads its own pull: core keeps only the newest pull of a definition and range, so a pull a
concurrent call of the same definition overtook would read as empty there (P11 review r1)."""
SOURCE_HINTS: Final = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)
"""Reads only, but every call spends GA4 quota and writes a new pull (not idempotent), and it reaches
Google (open world)."""
PROPERTY_SELECTOR: Final = "ga4_property"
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
"""How long one call may take from its start (P14.24): below the 60 s default request timeout of MCP clients
(the TypeScript SDK's ``DEFAULT_REQUEST_TIMEOUT_MSEC``). The GA4 request gets the time left; the warehouse
publish after the pull (minutes on a large data folder, pilot: 4 to 7) gets what remains, and past it the call
returns a ``publish_pending`` handle while the publish goes on (P11.73)."""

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


class PulledNotPublishedError(ReadError):
    """The answer is in the lake, but the warehouse publish after it failed or is on backoff (P11.32): the
    agent gets a structured error naming the pull, never the raw error text (it can name another project's
    lake path, U-09)."""

    def __init__(self, report: AgentReport, pull_id: str, reason: str, retry_at: datetime | None) -> None:
        super().__init__(
            f"pulled, not yet published: the GA4 answer is pull {pull_id}, but the warehouse publish after "
            f"it failed ({reason}); it becomes readable with the next successful publish (see sync_status)"
        )
        self.report_def_id = report.report_def_id
        self.pull_id = pull_id
        self.reason = reason
        self.retry_at = retry_at

    def structured(self) -> dict[str, object]:
        return {
            "provenance": "provenance: MIA warehouse publish state (state.sqlite); the GA4 answer is in the "
            f"lake as pull {self.pull_id}",
            "untrusted": field_mark([]),
            "error": {
                "code": "pulled_not_published",
                "message": str(self),
                "report_def_id": self.report_def_id,
                "pull_id": self.pull_id,
                "reason": self.reason,
                "retry_after": None if self.retry_at is None else _iso(self.retry_at),
            },
        }


class PublishPendingError(PulledNotPublishedError):
    """The answer is in the lake and the warehouse publish that holds it is still running after the call's
    wait (P11.73): the agent gets a handle (the pull, its row count and the SQL that reads it) instead of an
    answer that arrives after its client stopped waiting."""

    def __init__(self, report: AgentReport, pull_id: str, rows: int, waited: timedelta) -> None:
        ReadError.__init__(
            self,
            f"pulled, publish still running: the GA4 answer is pull {pull_id} ({rows} rows); the warehouse "
            f"publish that makes it readable did not finish within {int(waited.total_seconds())} s and goes "
            "on. Read it later with sql_query and read_sql; fewer rows than row_count means the publish has "
            "not finished yet (sync_status shows the warehouse state). Do not run the definition again.",
        )
        self.report_def_id = report.report_def_id
        self.pull_id = pull_id
        self.rows = rows
        self.reason = "publish_running"
        self.retry_at = None

    def structured(self) -> dict[str, object]:
        return {
            "provenance": "provenance: MIA warehouse publish state (state.sqlite); the GA4 answer is in the "
            f"lake as pull {self.pull_id}",
            "untrusted": field_mark([]),
            "error": {
                "code": "publish_pending",
                "message": str(self),
                "report_def_id": self.report_def_id,
                "pull_id": self.pull_id,
                "row_count": self.rows,
                "read_sql": (
                    f"SELECT {', '.join(RESULT_COLUMNS)} FROM {PULL_TABLE} "  # noqa: S608 - ids from MIA
                    f"WHERE report_def_id = '{self.report_def_id}' AND pull_id = '{self.pull_id}' "
                    "ORDER BY source_date, dimensions, metric"
                ),
                "reason": self.reason,
                "retry_after": None,
            },
        }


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
        """``(connection_id, property_id)`` of the project's GA4 property; refuses any other property."""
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
        connection = next(c for c in snapshot.connections if c.connection_id == found)
        if connection.status == "auth_error":
            raise ReadError(
                "GA4 rejected this connection's credential; the owner renews it in the panel before the tool "
                "can run"
            )
        return found, property_id.removeprefix("properties/")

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
        report, was_scheduled = self._definition(project_id, prop, definition, saved_report_id)
        today = self._clock().astimezone(UTC).date()
        start, end = report.date_range(today)
        if end >= today or end < start:
            raise ReadError("the saved definition's fixed range is not a past range")
        loop = asyncio.get_running_loop()
        deadline = began + self.call_budget.total_seconds()
        try:
            connector = self._connector(self._credential(connection_id))
        except LookupError as exc:
            raise ReadError("no credential is saved for the GA4 connection; the owner saves one") from exc
        record: PullRecord | None = None
        try:
            # one GA4 request at a time (the ledger is checked against settled spending); the wait for the
            # lock and the request share the call's budget, and an expiry stores nothing (P14.24)
            async with asyncio.timeout_at(deadline), self._lock:
                record = await self._pull(connector, prop, report, today)
        except TimeoutError:
            if record is None:  # an expiry after the lake write (no await left) still keeps the pull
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
        # the publish runs outside the lock: a second call never waits for this call's rebuild (P11.73), and
        # it gets only what is left of the call's budget
        publishing = self._publish_after_pull()
        left = max(0.0, deadline - loop.time())
        done, _ = await asyncio.wait({publishing}, timeout=left)
        if not done:
            raise PublishPendingError(report, record.pull_id, record.rows, self.call_budget)
        try:
            publishing.result()
        except PublishDeferredError as exc:
            raise PulledNotPublishedError(
                report, record.pull_id, exc.reason or publish_state.OTHER, exc.retry_at
            ) from None
        except Exception as exc:
            # the answer is in the lake (write-once, V-01) and its quota spending is recorded; the next
            # successful publish makes it readable (P11.32)
            log.warning("warehouse publish failed after source_query_ga4 (the pull itself succeeded)")
            reason = publish_state.classify(exc)
            raise PulledNotPublishedError(report, record.pull_id, reason, None) from None
        return await self._answer(
            caller, project_id, report, prop, record.pull_id, (start, end), saved and scheduled, saved, budget
        )

    async def _pull(self, connector: Ga4Connector, prop: str, report: AgentReport, today: date) -> PullRecord:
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
        pull_id: str,
        answered: tuple[date, date],
        scheduled: bool,
        saved: bool,
        budget: int | None,
    ) -> tuple[Page, Ga4Run]:
        start, end = answered
        page = await anyio.to_thread.run_sync(
            partial(
                self._reader.sql_query,
                caller,
                project_id,
                _RESULT_SQL,
                params=[report.report_def_id, pull_id],
                budget=budget,
            )
        )
        spent = Ga4ToolLedger(self._engine()).spent(prop, self._clock())
        run = Ga4Run(
            report_def_id=report.report_def_id,
            title=report.title,
            kind=report.kind,
            property_id=prop,
            range_start=start.isoformat(),
            range_end=end.isoformat(),
            pull_id=pull_id,
            saved=saved,
            scheduled=scheduled,
            tokens_spent_today=spent.today,
            tokens_budget_today=self.budget.tokens_per_day,
            tokens_spent_this_hour=spent.this_hour,
            tokens_budget_this_hour=self.budget.tokens_per_hour,
        )
        log.info("source_query_ga4 %s on %s", report.report_def_id, agent_account(prop, report.report_def_id))
        return page, run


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
        except PulledNotPublishedError as exc:
            structured_error = exc.structured()
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps(structured_error, ensure_ascii=True))],
                structured_content=structured_error,
                is_error=True,
            )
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
            f"called. A call answers within {int(CALL_BUDGET.total_seconds())} s; an error with code "
            "publish_pending means the answer is "
            "stored: read it later with its read_sql in sql_query, do not run it again."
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
