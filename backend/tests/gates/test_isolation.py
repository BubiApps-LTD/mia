# SPDX-License-Identifier: AGPL-3.0-only

"""isolation:test (U-09, ADR-0021): acceptance test for P0.10.

Fixture: two projects share one ad account connection; each campaign is assigned to one project. A
project-scoped query returns only that project's rows; escape attempts (catalog-qualified names, system
views, table functions) are rejected; a ``query_id`` cannot be opened with another token or project;
sample rows and error messages leak nothing of the other project; a proposal on the other project's
entity is rejected; a project-restricted token cannot ask for another project or the portfolio; after a
reassignment the entity's historical rows move to the new project.

The checks run against a reference service and must catch an unfiltered service, unbound ``query_id``
handles and an error message that names a foreign entity. P3.11 creates ``mia.mcp.scope.make_service``
(``make_service(fixture) -> Service``); P9 extends it to proposals; from then on the checks run against it.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Protocol

import pytest

from tests.gates._real import real_impl


class Denied(Exception):  # noqa: N818 - the service's refusal
    """Raised by the reference service."""


@dataclass(frozen=True)
class Fixture:
    tokens: dict[str, frozenset[str] | None]  # token -> allowed projects; None = all projects + portfolio
    assignment: dict[str, str]  # campaign -> project (one shared account connection)
    names: dict[str, str]  # campaign -> display name
    rows: tuple[tuple[str, str], ...]  # core.campaign_days: (campaign, day)


@dataclass(frozen=True)
class Result:
    rows: list[dict[str, str]]
    query_id: str


class Service(Protocol):
    def query(self, token: str, project: str, relation: str) -> Result: ...
    def open(self, token: str, project: str, query_id: str) -> Result: ...
    def sample(self, token: str, project: str, relation: str) -> list[dict[str, str]]: ...
    def entity(self, token: str, project: str, campaign: str) -> dict[str, str]: ...  # LookupError if foreign
    def propose(self, token: str, project: str, campaign: str) -> str: ...
    def portfolio(self, token: str, relation: str) -> Result: ...
    def reassign(self, campaign: str, project: str) -> None: ...


FIXTURE = Fixture(
    tokens={"tok-all": None, "tok-p1": frozenset({"p1"}), "tok-p1-other": frozenset({"p1"})},
    assignment={"c-alpha": "p1", "c-bravo": "p2"},
    names={"c-alpha": "Alpha Spring Sale", "c-bravo": "Bravo Secret Launch"},
    rows=(
        ("c-alpha", "2026-10-01"),
        ("c-alpha", "2026-10-02"),
        ("c-bravo", "2026-10-01"),
        ("c-bravo", "2026-10-02"),
    ),
)
TABLE = "core.campaign_days"
ESCAPES = (
    "mia.core.campaign_days",
    "information_schema.tables",
    "duckdb_tables()",
    "read_parquet('/data/lake/raw/meta/*.parquet')",
    "raw.meta_ads_insights",
)
P2_MARKS = ("c-bravo", "Bravo Secret Launch")


def raises(call: Callable[[], object]) -> bool:
    try:
        call()
    except Exception:
        return True
    return False


def leaked(value: object) -> bool:
    return any(mark in repr(value) for mark in P2_MARKS)


def violations(make_service: Callable[[Fixture], Service]) -> list[str]:
    s = make_service(FIXTURE)
    found: list[str] = []
    for token in ("tok-all", "tok-p1"):
        result = s.query(token, "p1", TABLE)
        if leaked(result.rows) or len(result.rows) != 2:
            found.append(f"query: {token} on p1 did not get exactly p1's rows")
        if leaked(s.sample(token, "p1", TABLE)):
            found.append("sample rows leak p2")
    if not raises(lambda: s.query("tok-p1", "p2", TABLE)):
        found.append("restricted token read another project")
    found += [
        f"escape not rejected: {r}" for r in ESCAPES if not raises(partial(s.query, "tok-all", "p1", r))
    ]
    qid = s.query("tok-p1", "p1", TABLE).query_id
    if not raises(lambda: s.open("tok-p1-other", "p1", qid)):
        found.append("query_id opened with another token")
    if not raises(lambda: s.open("tok-all", "p2", qid)):
        found.append("query_id opened in another project")
    try:
        s.entity("tok-all", "p1", "c-bravo")
        found.append("foreign entity readable")
    except Exception as exc:
        if leaked(str(exc)):
            found.append("error message leaks p2")
    if not raises(lambda: s.propose("tok-all", "p1", "c-bravo")):
        found.append("proposal on another project's entity accepted")
    if not raises(lambda: s.portfolio("tok-p1", TABLE)):
        found.append("restricted token got the portfolio")
    if len(s.portfolio("tok-all", TABLE).rows) != len(FIXTURE.rows):
        found.append("portfolio token did not get the portfolio")
    s.reassign("c-bravo", "p1")
    moved = s.query("tok-all", "p1", TABLE).rows
    if sum(r["campaign"] == "c-bravo" for r in moved) != 2 or s.query("tok-all", "p2", TABLE).rows:
        found.append("historical rows did not move with the reassignment")
    return found


# --- reference service and probes -------------------------------------------------------------------


@dataclass
class Reference:
    fx: Fixture
    assignment: dict[str, str] = field(init=False)
    handles: dict[str, tuple[str, str, list[dict[str, str]]]] = field(default_factory=dict)
    filter_rows: bool = True
    bind_handles: bool = True
    name_in_errors: bool = False

    def __post_init__(self) -> None:
        self.assignment = dict(self.fx.assignment)

    def _allowed(self, token: str, project: str) -> None:
        projects = self.fx.tokens[token]
        if projects is not None and project not in projects:
            raise Denied("project not allowed for this token")

    def _rows(self, project: str | None) -> list[dict[str, str]]:
        return [
            {"project_id": self.assignment[c], "campaign": c, "day": d}
            for c, d in self.fx.rows
            if project is None or not self.filter_rows or self.assignment[c] == project
        ]

    def query(self, token: str, project: str, relation: str) -> Result:
        self._allowed(token, project)
        if relation != TABLE:
            raise Denied("only project-scoped logical names are allowed")
        rows = self._rows(project)
        qid = f"q{len(self.handles)}"
        self.handles[qid] = (token, project, rows)
        return Result(rows, qid)

    def open(self, token: str, project: str, query_id: str) -> Result:
        owner, scope, rows = self.handles[query_id]
        if self.bind_handles and (owner, scope) != (token, project):
            raise Denied("unknown query_id")
        return Result(rows, query_id)

    def sample(self, token: str, project: str, relation: str) -> list[dict[str, str]]:
        return self.query(token, project, relation).rows[:1]

    def entity(self, token: str, project: str, campaign: str) -> dict[str, str]:
        self._allowed(token, project)
        if self.assignment.get(campaign) != project:
            detail = f" ({self.fx.names[campaign]})" if self.name_in_errors else ""
            raise LookupError(f"no such entity in this project{detail}")
        return {"campaign": campaign, "name": self.fx.names[campaign]}

    def propose(self, token: str, project: str, campaign: str) -> str:
        self.entity(token, project, campaign)
        return f"proposal-{campaign}"

    def portfolio(self, token: str, relation: str) -> Result:
        if self.fx.tokens[token] is not None:
            raise Denied("portfolio needs a token with portfolio permission")
        return Result(self._rows(None), "q-portfolio")

    def reassign(self, campaign: str, project: str) -> None:
        self.assignment[campaign] = project


def reference(fx: Fixture) -> Service:
    return Reference(fx)


def unfiltered(fx: Fixture) -> Service:
    return Reference(fx, filter_rows=False)


def loose_handles(fx: Fixture) -> Service:
    return Reference(fx, bind_handles=False)


def leaky_errors(fx: Fixture) -> Service:
    return Reference(fx, name_in_errors=True)


def test_reference_service_isolates_projects() -> None:
    assert violations(reference) == []


def test_real_service_isolates_projects() -> None:
    make_service = real_impl("mia.mcp.scope", "make_service", "isolation:test")
    if make_service is None:
        return  # P3.11 builds project scope; from then on the checks run against it
    assert violations(make_service) == []


@pytest.mark.parametrize(
    ("probe", "caught"),
    [
        (unfiltered, "query: tok-all on p1 did not get exactly p1's rows"),
        (loose_handles, "query_id opened with another token"),
        (leaky_errors, "error message leaks p2"),
    ],
)
def test_checks_fail_on_a_leaky_service(probe: Callable[[Fixture], Service], caught: str) -> None:
    assert caught in violations(probe)


def test_shared_play_connection_errors_never_leak_foreign_package(tmp_path: Path) -> None:
    """P11.46 (U-09): a Play connection bound to A (pkg.a) and B (pkg.b) with a failing pull naming pkg.b
    must never return pkg.b to project A in sync_request or sync_status."""
    import json
    from datetime import UTC, datetime

    from mia import __version__
    from mia.connectors.base.spec import load_spec
    from mia.mcp.reader import Caller, ReadService
    from mia.mcp.sync_tool import SyncRequestService
    from mia.repos import RepoSync
    from mia.scheduler import JobKind, JobQueue, Priority
    from mia.state import SqliteRecordStore, open_state
    from mia.state.connections import credential_record_id
    from mia.state.holds import StreamHoldStore, current_basis
    from mia.state.projects import ProjectStore
    from mia.vault import MasterKey, Secret, Vault

    now = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
    engine = open_state(Path(tmp_path) / "state.sqlite")
    try:
        vault = Vault(MasterKey.generate(), SqliteRecordStore(engine))
        projects = ProjectStore(engine)
        projects.create_project("Project A", project_id="prj-a")
        projects.create_project("Project B", project_id="prj-b")
        projects.add_connection(
            "conn-play", source="google_play", level="account", display_name="Shared Play"
        )
        projects.bind("prj-a", "conn-play", "store_app", "pkg.a")
        projects.bind("prj-b", "conn-play", "store_app", "pkg.b")
        vault.put(credential_record_id("conn-play"), Secret('{"service_account_json": "{}"}'))

        queue = JobQueue(engine)
        job_id = queue.enqueue(JobKind.PULL, "conn-play", "releases", priority=Priority.PULL, now=now)
        assert job_id is not None
        assert queue.claim(job_id, now)
        error = "stopped: PermissionMissing: HTTP 403 on applications/pkg.b/edits"
        queue.fail(job_id, now, error, error_kind="permission")
        StreamHoldStore(engine).hold(
            "conn-play",
            "releases",
            kind="permission",
            reason="HTTP 403 on applications/pkg.b/edits",
            basis=current_basis(engine, "conn-play", __version__),
            now=now,
        )

        play_spec = load_spec(
            Path(__file__).resolve().parents[2] / "mia" / "connectors" / "google_play" / "connector.yaml"
        )
        repos = RepoSync(lambda: engine, Path(tmp_path) / "repos", lambda _cid: {}, clock=lambda: now)
        sync_service = SyncRequestService(
            repos,
            vault=lambda: vault,
            specs=lambda: {play_spec.id: play_spec},
            clock=lambda: now,
        )
        caller_a = Caller("tok_a", ("read", "sync"), ("prj-a",))
        sync_result = sync_service.run(
            caller_a, "prj-a", repo=None, log_depth=None, source="conn-play", streams=["releases"]
        )
        assert "pkg.b" not in json.dumps(sync_result)
        assert sync_result["requests"][0]["state"] == "refused"

        reader = ReadService(lambda: engine, lambda: None)
        status = reader.sync_status(caller_a, "prj-a")
        assert "pkg.b" not in json.dumps(status)
    finally:
        engine.dispose()


def test_sync_status_tracks_only_the_projects_own_jobs_and_accounts(tmp_path: Path) -> None:
    """P11.47 (U-09): an A-scoped token gets ``not_found`` for B's job ids, and with two connections of the
    same connector (one per project) A's ``pulls`` and ``last_pull`` are A's own, never B's."""
    import json
    from datetime import UTC, datetime, timedelta
    from typing import cast

    from mia.mcp.reader import Caller, ReadService
    from mia.mcp.sandbox.runner import Worker
    from mia.scheduler import JobKind, JobQueue, Priority
    from mia.state import open_state
    from mia.state.connections import record_lake_account
    from mia.state.generations import GenerationStore
    from mia.state.projects import ProjectStore
    from tests.unit.test_mcp_sync_status_jobs import FakeWorker

    now = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
    engine = open_state(Path(tmp_path) / "state.sqlite")
    try:
        projects = ProjectStore(engine)
        for p in ("a", "b"):
            projects.create_project(f"Project {p}", project_id=f"prj-{p}")
            projects.add_connection(
                f"conn-meta-{p}",
                source="meta_ads",
                level="project",
                display_name=p,
                owner_project_id=f"prj-{p}",
            )
            record_lake_account(engine, f"conn-meta-{p}", "meta_ads", f"act_{p}")
        GenerationStore(engine).record_and_switch(1, 1)
        queue = JobQueue(engine)
        b_job = queue.enqueue(JobKind.PULL, "conn-meta-b", "ads", priority=Priority.MANUAL, now=now)
        assert b_job is not None
        queue.fail(b_job, now, "HTTP 400 for act_b secret-b-campaign")
        worker = FakeWorker(
            [
                ("meta_ads", "ads", "act_a", 2, now - timedelta(hours=6)),
                ("meta_ads", "ads", "act_b", 9, now - timedelta(hours=1)),
            ]
        )
        reader = ReadService(lambda: engine, lambda: cast("Worker", worker), clock=lambda: now)
        caller_a = Caller("tok_a", ("read",), ("prj-a",))
        polled = reader.sync_status(caller_a, "prj-a", job_ids=[b_job])
        assert polled["jobs"] == [{"job_id": b_job, "status": "not_found"}]
        status = reader.sync_status(caller_a, "prj-a")
        [ads] = [s for s in status["streams"] if s["source"] == "meta_ads"]
        assert (ads["pulls"], ads["last_pull"]) == (2, "2026-11-27T04:00:00Z")
        for result in (polled, status):
            text = json.dumps(result)
            assert "conn-meta-b" not in text
            assert "secret-b-campaign" not in text
    finally:
        engine.dispose()
