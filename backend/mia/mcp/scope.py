# SPDX-License-Identifier: AGPL-3.0-only

"""Project scope end to end: the real entry point of ``isolation:test`` (U-09, ADR-0021, P3.11).

``make_service(fixture)`` builds a self-contained MIA site from an isolation fixture and returns a
:class:`ScopedService` whose every call runs the same code the MCP read tools run:

- the fixture's projects, **one shared account-level ad connection** and the campaign bindings are written
  to ``state.sqlite`` through ``ProjectStore``; the fixture's tokens are issued by ``TokenStore`` (hash only)
  and every call verifies the bearer token again, as the MCP auth middleware does;
- the rows are one raw pull in the lake (``raw.meta_ads__campaign_days``, written by the real lake writer,
  without ``project_id``); the warehouse is rebuilt by the real builder with the real ``link.campaign_app``
  model, so ``project_id`` is derived from the bindings (U-09) and a reassignment followed by a rebuild
  moves the campaign's history;
- the generation is published and read READ_ONLY by the real query worker process (T-01); agent SQL goes
  through ``ReadService``: the permission-aware compiler, the sandbox, the result cache with ``query_id``
  bound to token, project and permission version, and catalog samples.

The fixture is far smaller than one result page, so ``query`` reads the relation once for its rows and
once more repeated past one page (``CROSS JOIN range(n)``) to get a real ``query_id`` for that scope.
``propose`` (P9.01) runs the real ``ProposalService`` against the site's ``state.sqlite``: the shared
connection's live state comes from a fake ad API that knows every fixture campaign (one account, so a
foreign campaign is readable there), the binding check reads the state bindings and the published
``link.campaign_app``, and a fixture pause spec plans the change. A foreign campaign must be refused by the
binding check before anything is recorded.
"""

import shutil
import tempfile
import weakref
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final, Protocol

import anyio
import pyarrow as pa
from sqlalchemy import Engine

from mia.actions.proposals import ActionInput, ProposalService, Proposer
from mia.actions.spec import ActionRejectedError, Change
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.lake import LakeWriter, PullMeta
from mia.mcp.budget import MIN_BUDGET, Page
from mia.mcp.reader import PORTFOLIO, Caller, ReadError, ReadService, generation_path
from mia.mcp.tokens import TokenStore
from mia.state import SqliteRecordStore, open_state, state_path
from mia.state.action_log import applied_changes
from mia.state.connections import write_credential_record_id
from mia.state.generations import PUBLISHED_DIR, GenerationStore, generation_file
from mia.state.live_reads import live_reads
from mia.state.projects import ProjectStore
from mia.supervisor import QueryWorkerSupervisor
from mia.vault import MasterKey, Vault
from mia.warehouse import rebuild_warehouse
from mia.warehouse.graph import ModelGraph, build_graph, load_models, models_dir, parse_model

SOURCE: Final = "meta_ads"
STREAM: Final = "campaign_days"
ACCOUNT: Final = "act-shared"
CONNECTION: Final = "conn-shared-ads"
RELATION: Final = "core.campaign_days"
LINK_MODEL: Final = "link.campaign_app"
HANDLE_REPEAT: Final = 2_000
"""How often ``query`` repeats the relation to get a paged result and so a real ``query_id``."""
_PULLED_AT: Final = datetime(2026, 10, 3, tzinfo=UTC)
CAMPAIGN_DAYS_SQL: Final = """\
-- grain: one row per campaign and source day
-- keys: campaign, day
-- The isolation fixture's fact model: project_id comes from link.campaign_app, never from raw (U-09).
SELECT
    l.project_id AS project_id,
    r.campaign_id AS campaign,
    CAST(r.source_date AS VARCHAR) AS day,
    r.campaign_name AS campaign_name
FROM raw.meta_ads__campaign_days AS r
LEFT JOIN link.campaign_app AS l ON l.platform = r.source AND l.campaign_id = r.campaign_id
"""


class IsolationFixture(Protocol):
    """Two or more projects on one shared account connection (``tests/gates/test_isolation.py``)."""

    @property
    def tokens(self) -> Mapping[str, frozenset[str] | None]: ...  # name -> projects; None = all + portfolio
    @property
    def assignment(self) -> Mapping[str, str]: ...  # campaign -> project
    @property
    def names(self) -> Mapping[str, str]: ...  # campaign -> display name
    @property
    def rows(self) -> Sequence[tuple[str, str]]: ...  # (campaign, day)


@dataclass(frozen=True)
class Result:
    rows: list[dict[str, str]]
    query_id: str


def _records(columns: Sequence[str], rows: Sequence[Sequence[object]]) -> list[dict[str, str]]:
    return [{c: "" if v is None else str(v) for c, v in zip(columns, r, strict=True)} for r in rows]


def _page_rows(page: Page) -> list[dict[str, str]]:
    columns = [str(c) for c in page.structured["columns"]]  # type: ignore[attr-defined]
    rows: Sequence[Sequence[object]] = page.structured["rows"]  # type: ignore[assignment]
    return _records(columns, rows)


def _model_graph() -> ModelGraph:
    link = load_models(models_dir()).models[LINK_MODEL]
    return build_graph([link, parse_model(RELATION, CAMPAIGN_DAYS_SQL)])


def build_site(fixture: IsolationFixture, folder: Path) -> dict[str, str]:
    """Write the fixture's projects, shared connection, bindings, raw pull, tokens and the first
    generation into ``folder`` (an empty MIA data folder); return fixture token name -> bearer token."""
    engine = open_state(state_path(folder))
    try:
        store = ProjectStore(engine)
        projects = set(fixture.assignment.values())
        for allowed in fixture.tokens.values():
            projects |= set(allowed or ())
        for pid in sorted(projects):
            store.create_project(f"Project {pid}", project_id=pid)
        store.add_connection(CONNECTION, source=SOURCE, level="account", display_name="Shared ad account")
        for campaign, pid in sorted(fixture.assignment.items()):
            store.bind(pid, CONNECTION, "campaign", campaign)
        # D-13: the shared account completed "Enable writes" (a separate write credential), so the site's
        # proposals reach the binding check.
        Vault(MasterKey.generate(), SqliteRecordStore(engine)).put(
            write_credential_record_id(CONNECTION), "{}"
        )
        columns: list[tuple[str, pa.DataType]] = [
            ("campaign_id", pa.string()),
            ("campaign_name", pa.string()),
            ("source_date", pa.date32()),
        ]
        schema = pa.schema([pa.field(name, kind) for name, kind in columns])
        rows = list(fixture.rows)
        batch = pa.RecordBatch.from_arrays(
            [
                pa.array([c for c, _ in rows], pa.string()),
                pa.array([fixture.names[c] for c, _ in rows], pa.string()),
                pa.array([date.fromisoformat(d) for _, d in rows], pa.date32()),
            ],
            schema=schema,
        )
        days = sorted(date.fromisoformat(d) for _, d in rows)
        meta = PullMeta(SOURCE, STREAM, ACCOUNT, window_start=days[0], window_end=days[-1])
        LakeWriter(folder / "lake", clock=lambda: _PULLED_AT).write_pull(meta, schema, [batch])
        tokens = TokenStore(engine)
        issued = {
            name: tokens.create(
                f"isolation {name}", projects=None if allowed is None else sorted(allowed)
            ).token
            for name, allowed in sorted(fixture.tokens.items())
        }
        publish(engine, folder)
    finally:
        engine.dispose()
    return issued


def publish(engine: Engine, folder: Path) -> int:
    """Rebuild the warehouse from the lake with the current bindings and publish it as a new generation."""
    target = folder / "mia.duckdb"
    rebuild_warehouse(
        folder / "lake",
        target,
        _model_graph(),
        None,
        ProjectStore(engine).snapshot(),
        actions=applied_changes(engine),
        live_reads=live_reads(engine),
    )
    generations = GenerationStore(engine)
    n = generations.next_number()
    published = folder / PUBLISHED_DIR / generation_file(n)
    published.parent.mkdir(mode=0o700, exist_ok=True)
    shutil.copyfile(target, published)
    generations.record_and_switch(n, published.stat().st_size)
    return n


class FixturePause:
    """The isolation site's write spec: ``set_status`` (paused | active) on a campaign of the fake API."""

    source = SOURCE
    action_type = "set_status"
    params = frozenset({"status"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        wanted = {"paused": "PAUSED", "active": "ACTIVE"}.get(str(params.get("status")))
        if wanted is None:
            raise ActionRejectedError("status must be paused or active")
        back = "paused" if live.fields.get("status") == "PAUSED" else "active"
        return Change(("status",), {"status": wanted}, "set_status", {"status": back})


def _close(worker: QueryWorkerSupervisor, engine: Engine, folder: Path) -> None:
    worker.stop()
    engine.dispose()
    shutil.rmtree(folder, ignore_errors=True)


class ScopedService:
    """The isolation gate's ``Service`` over one site; every call verifies its bearer token first."""

    def __init__(self, folder: Path, tokens: Mapping[str, str]) -> None:
        self._folder = folder
        self._tokens = dict(tokens)
        self._engine = open_state(state_path(folder))
        self._worker = QueryWorkerSupervisor(
            folder / "lake", folder / "tmp" / "query", generation_path(lambda: self._engine, folder)
        )
        self.reader = ReadService(lambda: self._engine, lambda: self._worker)
        self._campaigns = {
            b.selector_value
            for b in ProjectStore(self._engine).snapshot().bindings
            if b.selector_type == "campaign"
        }
        self.proposals = ProposalService(
            lambda: self._engine,
            self._live_read,
            self.reader.campaign_assignment,
            specs={(SOURCE, "set_status"): FixturePause()},
        )
        rules = self.proposals.guardrails()  # writes are off by default (P9.02): the site turns its pause on
        rules.set_master_switch(True, actor="isolation-fixture")
        rules.set_enabled(SOURCE, "set_status", True, actor="isolation-fixture")
        self._finalizer = weakref.finalize(self, _close, self._worker, self._engine, folder)

    def close(self) -> None:
        self._finalizer()

    def _caller(self, token: str) -> Caller:
        verified = TokenStore(self._engine).verify(self._tokens[token])
        return Caller.of(verified)

    def _all_rows(self, caller: Caller, project: str, sql: str) -> list[dict[str, str]]:
        page = self.reader.sql_query(caller, project, sql)
        rows = _page_rows(page)
        while page.query_id is not None:
            page = self.reader.sql_page(caller, project, page.query_id)
            rows += _page_rows(page)
        return rows

    def query(self, token: str, project: str, relation: str) -> Result:
        caller = self._caller(token)
        rows = self._all_rows(caller, project, f"SELECT * FROM {relation}")  # noqa: S608 - compiled by the sandbox
        if not rows:
            return Result(rows, "")  # nothing to page, so no handle
        paged = self.reader.sql_query(
            caller,
            project,
            f"SELECT t.* FROM {relation} AS t CROSS JOIN range({HANDLE_REPEAT}) AS r",  # noqa: S608 - compiled
            budget=MIN_BUDGET,
        )
        if paged.query_id is None:  # pragma: no cover - HANDLE_REPEAT copies never fit one page
            raise ReadError("the result fits one page; there is no query_id to page")
        return Result(rows, paged.query_id)

    def open(self, token: str, project: str, query_id: str) -> Result:
        page = self.reader.sql_page(self._caller(token), project, query_id)
        return Result(_page_rows(page), query_id)

    def sample(self, token: str, project: str, relation: str) -> list[dict[str, str]]:
        described = self.reader.catalog_describe(self._caller(token), relation, project)
        sample = described["sample"] or {"columns": [], "rows": []}
        return _records(sample["columns"], sample["rows"])

    def entity(self, token: str, project: str, campaign: str) -> dict[str, str]:
        caller = self._caller(token)
        page = self.reader.sql_query(
            caller,
            project,
            f"SELECT campaign, campaign_name AS name FROM {RELATION} WHERE campaign = $1 LIMIT 1",  # noqa: S608
            params=[campaign],
        )
        found = _page_rows(page)
        if not found:
            raise LookupError("no such entity in this project")
        return found[0]

    async def _live_read(self, connection_id: str, source: str, entity: str) -> LiveEntity:
        kind, _, campaign = entity.partition("/")
        if (
            connection_id != CONNECTION
            or source != SOURCE
            or kind != "campaign"
            or campaign not in self._campaigns
        ):
            raise EntityNotFoundError("not a campaign of the shared account")
        return LiveEntity(entity, {"campaign_id": campaign, "status": "ACTIVE"}, datetime.now(UTC))

    def propose(self, token: str, project: str, campaign: str) -> str:
        caller = self._caller(token)
        proposer = Proposer(caller.token_id, caller.projects)
        action = ActionInput(SOURCE, f"campaign/{campaign}", "set_status", {"status": "paused"})
        result = anyio.run(
            lambda: self.proposals.propose(proposer, project, [action], "isolation fixture pause")
        )
        return str(result["proposal_id"])

    def portfolio(self, token: str, relation: str) -> Result:
        caller = self._caller(token)
        rows = self._all_rows(caller, PORTFOLIO, f"SELECT * FROM {relation}")  # noqa: S608 - compiled
        return Result(rows, "")

    def reassign(self, campaign: str, project: str) -> None:
        ProjectStore(self._engine).assign_campaign(CONNECTION, campaign, project)
        publish(self._engine, self._folder)


def make_service(fixture: IsolationFixture) -> ScopedService:
    """A fresh site for ``fixture`` in a temporary folder, removed when the service is closed or collected."""
    folder = Path(tempfile.mkdtemp(prefix="mia-isolation-"))
    try:
        tokens = build_site(fixture, folder)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return ScopedService(folder, tokens)
