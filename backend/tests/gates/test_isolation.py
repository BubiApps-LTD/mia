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

from mia.demo.identity import ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID
from tests._admin_setup import setup_code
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

    from mia.build import build_id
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
            basis=current_basis(engine, "conn-play", build_id()),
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


def test_unbound_package_on_shared_play_connection_never_reaches_a_project(tmp_path: Path) -> None:
    """P14.04 (U-09): an app of the shared Play account that no project binds (known from discovery, or never
    discovered at all) is never named to project A: not in sync_status, not in sync_request."""
    import json
    from datetime import UTC, datetime

    from mia.build import build_id
    from mia.connectors.base.spec import load_spec
    from mia.mcp.reader import Caller, ReadService
    from mia.mcp.sync_tool import SyncRequestService
    from mia.repos import RepoSync
    from mia.scheduler import JobKind, JobQueue, Priority
    from mia.state import SqliteRecordStore, open_state
    from mia.state.connections import credential_record_id
    from mia.state.holds import StreamHoldStore, current_basis
    from mia.state.part_names import PartNameStore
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
        PartNameStore(engine).save(
            "conn-play", [("store_app", "pkg.a", "Alpha", None), ("store_app", "pkg.c", "Coin C", None)]
        )
        vault.put(credential_record_id("conn-play"), Secret('{"service_account_json": "{}"}'))

        reason = (
            "releases: 3 of 4 app(s) skipped (pkg.b, pkg.c, com.never.discovered); "
            "com.never.discovered: HTTP 403 on applications/com.never.discovered/edits: Coin C"
        )
        queue = JobQueue(engine)
        job_id = queue.enqueue(JobKind.PULL, "conn-play", "releases", priority=Priority.PULL, now=now)
        assert job_id is not None
        assert queue.claim(job_id, now)
        queue.fail(job_id, now, f"stopped: PermissionMissing: {reason}", error_kind="permission")
        StreamHoldStore(engine).hold(
            "conn-play",
            "releases",
            kind="permission",
            reason=reason,
            basis=current_basis(engine, "conn-play", build_id()),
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
        sync_result = json.dumps(
            sync_service.run(
                caller_a, "prj-a", repo=None, log_depth=None, source="conn-play", streams=["releases"]
            )
        )
        status = json.dumps(ReadService(lambda: engine, lambda: None).sync_status(caller_a, "prj-a"))
        for text in (sync_result, status):
            for foreign in ("pkg.b", "pkg.c", "Coin C", "com.never.discovered"):
                assert foreign not in text
        assert "3 other app(s)" in status  # the count stays, the names go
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


def test_store_raw_rows_follow_store_app_bindings_in_a_built_warehouse(tmp_path: Path) -> None:
    """P14.02 (U-09): account-level store connections bound per app (store_app). In project scope every App
    Store Connect and Google Play raw view returns exactly the bound apps' rows, also for account-wide lines
    that name their app only in fields_json (old Play headers, ASC 'App Apple ID', an in-app purchase whose
    'Parent Identifier' is the app's SKU); meta.pulls shows the store pulls of an account bound to the project
    alone. The portfolio keeps every row."""
    import json
    from datetime import date
    from typing import Any

    import duckdb
    import pyarrow as pa

    from mia.connectors.app_store_connect.connector import APPS_SCHEMA
    from mia.connectors.app_store_connect.reports import REPORT_SCHEMA
    from mia.connectors.google_play.bucket import BUCKET_SCHEMA
    from mia.connectors.google_play.connector import REVIEWS_SCHEMA
    from mia.lake import LakeWriter, PullMeta
    from mia.mcp.sandbox.compiler import LakeAccounts, Relations, Scope, compile_query
    from mia.state import open_state
    from mia.state.projects import ProjectStore
    from mia.warehouse.catalog import catalog_dir, load_catalog
    from mia.warehouse.graph import load_models, models_dir
    from mia.warehouse.raw import rebuild_warehouse

    lake = tmp_path / "lake"

    def pull(
        source: str, stream: str, account: str, schema: pa.Schema, rows: list[dict[str, Any]], **extra: Any
    ) -> None:
        filled = [{f.name: r.get(f.name) for f in schema} for r in rows]
        meta = PullMeta(source=source, stream=stream, account_id=account, api_version="v1", **extra)
        LakeWriter(lake).write_pull(meta, schema, [pa.RecordBatch.from_pylist(filled, schema=schema)])

    def bucket(package: str | None, fields: dict[str, str], line: int) -> dict[str, Any]:
        return {
            "source_date": date(2026, 10, 1), "source_tz": "UTC", "object_name": f"obj-{line}",
            "report_month": "2026-10", "package_name": package, "dimension": "overview",
            "line_number": line, "fields_json": json.dumps(fields),
        }  # fmt: skip

    def report(fields: dict[str, str], line: int, report_type: str) -> dict[str, Any]:
        return {
            "source_date": date(2026, 10, 1), "source_tz": "America/Los_Angeles", "report_type": report_type,
            "report_sub_type": "SUMMARY", "frequency": "DAILY", "report_version": "1_0",
            "line_number": line, "fields_json": json.dumps(fields),
        }  # fmt: skip

    pull("google_play", "stats_installs", "dev-1", BUCKET_SCHEMA, [
        bucket(p, {"Date": "2026-10-01", "Package Name": p, "Daily User Installs": "1"}, i)
        for i, p in enumerate(("pkg.a", "pkg.b", "pkg.c"), start=2)
    ])  # fmt: skip
    pull("google_play", "sales_reports", "dev-1", BUCKET_SCHEMA, [
        bucket(None, {"Package ID": "pkg.a"}, 2),
        bucket(None, {"Product ID": "pkg.b"}, 3),  # the header before Google's 2025-11 rename
        bucket(None, {"Package ID": "pkg.c"}, 4),
    ])  # fmt: skip
    # P14.03: per-app pulls of the shared Play account (one recorded with its app, one older bucket file whose
    # app is derived from the object name) and a third project's own Play account
    pull("google_play", "reviews", "dev-1", REVIEWS_SCHEMA, [
        {"review_id": "r-a", "package_name": "pkg.a"},
    ], store_app_ref="pkg.a")  # fmt: skip
    pull("google_play", "bucket_reviews", "dev-1", BUCKET_SCHEMA, [
        bucket("pkg.c", {"Package Name": "pkg.c"}, 2),
    ], source_revision="reviews/reviews_pkg.c_202610.csv@0000000000000001")  # fmt: skip
    pull("google_play", "earnings_reports", "dev-2", BUCKET_SCHEMA, [
        bucket(None, {"Package ID": "pkg.z"}, 2),
    ])  # fmt: skip
    pull("app_store_connect", "apps", "vendor-1", APPS_SCHEMA, [
        {"app_id": "111", "sku": "sku-111", "name": "Alpha"},
        {"app_id": "999", "sku": "sku-999", "name": "Other"},
    ])  # fmt: skip
    pull("app_store_connect", "subscription_event_daily", "vendor-1", REPORT_SCHEMA, [
        report({"App Apple ID": "111", "Event": "Renew"}, 2, "SUBSCRIPTION_EVENT"),
        report({"App Apple ID": "999", "Event": "Renew"}, 3, "SUBSCRIPTION_EVENT"),
    ])  # fmt: skip
    pull("app_store_connect", "sales_summary_daily", "vendor-1", REPORT_SCHEMA, [
        report({"Apple Identifier": "111", "SKU": "sku-111", "Units": "1"}, 2, "SALES"),
        report({"Apple Identifier": "555", "Parent Identifier": "sku-111", "Units": "1"}, 3, "SALES"),
        report({"Apple Identifier": "999", "SKU": "sku-999", "Units": "1"}, 4, "SALES"),
    ])  # fmt: skip

    engine = open_state(tmp_path / "state.sqlite")
    try:
        projects = ProjectStore(engine)
        projects.create_project("Project One", project_id="p1")
        projects.create_project("Project Two", project_id="p2")
        projects.add_connection("conn-play", source="google_play", level="account", display_name="Play")
        projects.add_connection("conn-asc", source="app_store_connect", level="account", display_name="ASC")
        projects.bind("p1", "conn-play", "store_app", "pkg.a")
        projects.bind("p2", "conn-play", "store_app", "pkg.b")
        projects.bind("p1", "conn-asc", "store_app", "111")
        projects.create_project("Project Three", project_id="p3")
        projects.add_connection("conn-play3", source="google_play", level="account", display_name="Play 3")
        projects.bind("p3", "conn-play3", "store_app", "pkg.z")
        snapshot = projects.snapshot()
    finally:
        engine.dispose()
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(lake, target, load_models(models_dir()), load_catalog(catalog_dir()), snapshot)

    with duckdb.connect(str(target), read_only=True) as conn:
        columns = conn.execute(
            "SELECT schema_name || '.' || table_name, list(column_name ORDER BY column_index) "
            "FROM duckdb_columns() WHERE schema_name IN ('core', 'hist', 'link', 'raw', 'meta') GROUP BY ALL"
        ).fetchall()
        relations = Relations.from_columns(dict(columns))
        store_views = [
            r for r in relations.rules if r.startswith(("raw.google_play__", "raw.app_store_connect__"))
        ]
        unfiltered = [
            r
            for r in store_views
            if r.split("__")[1] != "installs_daily" and "store_item_ref" not in relations.columns[r]
        ]
        assert store_views
        assert unfiltered == [], unfiltered  # every connector store stream declares its app key

        # the lake accounts each project's connections recorded (connection_lake_accounts), as the reader
        # passes them (P14.03)
        own = {
            "p1": LakeAccounts(frozenset({("google_play", "dev-1"), ("app_store_connect", "vendor-1")})),
            "p2": LakeAccounts(frozenset({("google_play", "dev-1")})),
            "p3": LakeAccounts(frozenset({("google_play", "dev-2")})),
        }

        def run(sql: str, scope: Scope) -> list[tuple[object, ...]]:
            accounts = None if scope.project is None else own[scope.project]
            compiled = compile_query(sql, scope, relations, lake_accounts=accounts)
            return sorted(conn.execute(compiled.sql).fetchall(), key=repr)

        def refs(relation: str, scope: Scope) -> list[object]:
            return [r[0] for r in run(f"SELECT store_item_ref FROM {relation}", scope)]  # noqa: S608

        p1, p2, portfolio = Scope("p1"), Scope("p2"), Scope(None, portfolio=True)
        assert refs("raw.google_play__stats_installs", p1) == ["pkg.a"]
        assert refs("raw.google_play__stats_installs", p2) == ["pkg.b"]
        assert refs("raw.google_play__sales_reports", p1) == ["pkg.a"]
        assert refs("raw.google_play__sales_reports", p2) == ["pkg.b"]
        assert refs("raw.app_store_connect__subscription_event_daily", p1) == ["111"]
        assert refs("raw.app_store_connect__sales_summary_daily", p1) == ["111", "555"]
        assert refs("raw.app_store_connect__sales_summary_daily", p2) == []
        assert refs("raw.app_store_connect__apps", p1) == ["111"]
        assert len(refs("raw.google_play__sales_reports", portfolio)) == 3
        assert len(refs("raw.app_store_connect__sales_summary_daily", portfolio)) == 3
        # meta.pulls and raw.published_pulls (P14.03): the account-wide pulls of the project's store accounts,
        # also of the Play account shared with p2, and per-app pulls of its own apps only; never another
        # project's own account
        for table in ("meta.pulls", "raw.published_pulls"):
            pulls = run(f"SELECT DISTINCT source, account_id FROM {table}", p1)  # noqa: S608
            assert pulls == [("app_store_connect", "vendor-1"), ("google_play", "dev-1")], table
            apps = run(f"SELECT DISTINCT store_app_ref FROM {table} WHERE store_app_ref IS NOT NULL", p1)  # noqa: S608
            assert apps == [("pkg.a",)], table
            assert run(f"SELECT DISTINCT store_app_ref FROM {table}", p2) == [(None,)], table  # noqa: S608
            assert run(f"SELECT DISTINCT account_id FROM {table}", Scope("p3")) == [("dev-2",)], table  # noqa: S608
            hidden = f"SELECT count(*) FROM {table} WHERE source_revision LIKE '%pkg.c%'"  # noqa: S608
            assert run(hidden, p1) == run(hidden, p2) == [(0,)], table
            assert run(hidden, portfolio) == [(1,)], table


def test_unassigned_tools_refuse_a_project_restricted_token(tmp_path: Path) -> None:
    """P17.17 (U-09): unassigned data belongs to no project and the page lists every project, so
    ``unassigned_list`` and ``unassigned_assign`` refuse a token restricted to projects before reading or
    binding anything; an all-projects token reads the same (empty) page."""
    from mia.mcp.reader import Caller, ReadError
    from mia.mcp.unassigned_tools import UnassignedToolService
    from mia.state.migrations import open_state
    from mia.state.projects import ProjectStore

    engine = open_state(tmp_path / "state.sqlite")
    store = ProjectStore(engine)
    store.create_project("One", project_id="p1")
    store.create_project("Two", project_id="p2")
    store.add_connection("conn-g", source="google_ads", level="account", display_name="G")
    reads: list[str] = []

    def worker() -> None:
        reads.append("worker")

    service = UnassignedToolService(lambda: engine, query_worker=worker)
    restricted = Caller("tok-p1", ("read", "configure"), ("p1",))
    with pytest.raises(ReadError, match="all-projects token"):
        service.list(restricted)
    with pytest.raises(ReadError, match="all-projects token"):
        service.assign(restricted, "p1", "campaign", "conn-g", "c-1")
    assert reads == []
    assert ProjectStore(engine).snapshot().bindings == ()
    page = service.list(Caller("tok-all", ("read",), None))
    assert [p.project_id for p in page.projects] == ["p1", "p2"]
    engine.dispose()


def test_audit_tools_keep_a_restricted_token_to_its_own_calls(tmp_path: Path) -> None:
    """P17.19 (U-09): ``mcp_calls`` has no project column, so ``mcp_calls_list`` gives a token restricted to
    projects only its own token's calls, never another project's token's; ``logs_get`` reads the one process
    log of every project and refuses it before reading."""
    from datetime import UTC, datetime

    from mia.mcp.admin_tools import AuditToolService
    from mia.mcp.audit import AuditLog
    from mia.mcp.reader import Caller, ReadError
    from mia.state.migrations import open_state

    engine = open_state(tmp_path / "state.sqlite")
    audit = AuditLog(engine)
    moment = datetime(2026, 12, 10, tzinfo=UTC)
    for token, project in (("tok-p1", "p1"), ("tok-p2", "p2"), ("tok-p1", "p1")):
        audit.record(
            token_id=token,
            tool="project_overview",
            arguments={"project": project},
            called_at=moment,
            duration_ms=1,
            row_count=None,
            error=None,
        )
    reads: list[str] = []

    def logs() -> None:
        reads.append("logs")

    service = AuditToolService(lambda: engine, logs=logs)
    p1 = Caller("tok-p1", ("read", "admin"), ("p1",))
    own = service.calls(p1, 100)
    assert [c.token_id for c in own.calls] == ["tok-p1", "tok-p1"]
    assert all('"p2"' not in c.arguments for c in own.calls)
    assert own.scope == "own token"
    with pytest.raises(ReadError, match="all-projects token"):
        service.logs(p1)
    assert reads == []
    every = service.calls(Caller("tok-all", ("read", "admin"), None), 100)
    assert sorted({c.token_id for c in every.calls if c.token_id}) == ["tok-p1", "tok-p2"]
    engine.dispose()


def test_activity_keeps_a_restricted_token_to_its_projects_and_access_events_to_admin(tmp_path: Path) -> None:
    """P24.03 (U-09, X-23): ``activity_list`` gives a token restricted to project A no event of project B and
    no "project unknown" call (recorded before the audit kept projects); a ``read`` token sees no sign-in,
    token, write-setting or human-link event and no argument of another token's call, an ``admin`` token all
    of them.
    """
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import insert

    from mia.mcp.admin_tools import ActivityToolService
    from mia.mcp.audit import AuditLog
    from mia.mcp.reader import Caller, ReadError
    from mia.mcp.tokens import TokenStore
    from mia.state.migrations import open_state
    from mia.state.projects import ProjectStore
    from mia.state.schema import human_links, mcp_calls, panel_sessions, write_setting_events

    engine = open_state(tmp_path / "state.sqlite")
    store = ProjectStore(engine)
    store.create_project("One", project_id="p1")
    store.create_project("Two", project_id="p2")
    audit = AuditLog(engine)
    t0 = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
    for minute, (token, project, secret) in enumerate(
        (("tok-a", "p1", "SELECT a_only"), ("tok-b", "p2", "SELECT b_only"), ("tok-c", "p1", "SELECT c_only"))
    ):
        audit.record(
            tool="sql_query",
            arguments={"project": project, "sql": secret},
            token_id=token,
            duration_ms=1,
            called_at=t0 + timedelta(minutes=20 * minute),
            project=project,
        )
    at = "2026-12-21T12:00:00Z"
    with engine.begin() as conn:  # a call recorded before revision 0044: project unknown
        conn.execute(
            insert(mcp_calls).values(
                called_at=at,
                token_id="tok-a",  # noqa: S106 - a token ID
                tool="sql_query",
                arguments='{"project": "p2"}',
                duration_ms=1,
            )
        )
        conn.execute(
            insert(write_setting_events).values(at=at, actor="panel:s1", setting="writes", value="1")
        )
        conn.execute(
            insert(panel_sessions).values(
                session_id="s1", token_hash="h" * 64, created_at=at, last_seen_at=at, expires_at=at
            )
        )
        conn.execute(
            insert(human_links).values(
                link_hash="f" * 64, purpose="credential", principal="tok-a", project_id="p1", created_at=at,
                expires_at=at, used_at=at, outcome="saved_and_tested",
            )
        )  # fmt: skip
    TokenStore(engine).create("laptop", scopes=["read"], projects=["p1"])
    service = ActivityToolService(lambda: engine)

    a_read = service.list(Caller("tok-a", ("read",), ("p1",)), limit=100)
    assert {p.project_id for e in a_read.events for p in e.projects} == {"p1"}
    assert all(e.projects for e in a_read.events)  # no "project unknown" or installation-wide event
    assert not {e.kind for e in a_read.events} & {"sign_in", "token", "write_setting", "human_link"}
    dumped = a_read.model_dump_json()
    assert "b_only" not in dumped
    assert "c_only" not in dumped  # another token's call: tool name and time only
    assert "a_only" in dumped  # its own arguments
    with pytest.raises(ReadError, match="project"):
        service.list(Caller("tok-a", ("read",), ("p1",)), project="p2")

    a_admin = service.list(Caller("tok-a", ("read", "admin"), ("p1",)), limit=100)
    assert {p.project_id for e in a_admin.events for p in e.projects} == {"p1"}
    assert "b_only" not in a_admin.model_dump_json()
    assert {"token", "human_link"} <= {e.kind for e in a_admin.events}  # its project's access events

    every_read = service.list(Caller("tok-x", ("read",), None), limit=100)
    assert not {e.kind for e in every_read.events} & {"sign_in", "token", "write_setting", "human_link"}
    assert not [w for w in ("a_only", "b_only", "c_only") if w in every_read.model_dump_json()]
    every = service.list(Caller("tok-x", ("read", "admin"), None), limit=100)
    assert {"sign_in", "token", "write_setting", "human_link", "agent"} <= {e.kind for e in every.events}
    assert all(w in every.model_dump_json() for w in ("a_only", "b_only", "c_only"))
    assert any(not e.projects for e in every.events if e.kind == "agent")  # project unknown, admin only
    engine.dispose()


def test_token_tools_refuse_a_project_restricted_token(tmp_path: Path) -> None:
    """P17.20 (U-09): agent tokens serve every project, so ``tokens_list`` and ``token_revoke`` refuse a token
    restricted to projects before reading or changing ``mcp_tokens``: it would see or revoke another
    project's token."""
    from sqlalchemy import Engine

    from mia.mcp.admin_tools import TokenToolService
    from mia.mcp.reader import Caller, ReadError
    from mia.mcp.tokens import TokenStore
    from mia.state.migrations import open_state

    engine = open_state(tmp_path / "state.sqlite")
    store = TokenStore(engine)
    other = store.create("p2 laptop", scopes=["read"], projects=None).info
    opened: list[str] = []

    def source() -> Engine:
        opened.append("engine")
        return engine

    service = TokenToolService(source)
    p1 = Caller("tok-p1", ("read", "admin"), ("p1",))
    with pytest.raises(ReadError, match="all-projects token"):
        service.list(p1)
    with pytest.raises(ReadError, match="all-projects token"):
        service.revoke(p1, other.token_id)
    assert opened == []
    assert [t.active for t in store.list()] == [True]
    listed = service.list(Caller("tok-all", ("read", "admin"), None))
    assert [t.token_id for t in listed.tokens] == [other.token_id]
    engine.dispose()


def test_oauth_tools_refuse_a_project_restricted_token(tmp_path: Path) -> None:
    """P17.22 (U-09): an OAuth client or grant serves every project, so the five OAuth tools refuse a token
    restricted to projects before reading or changing ``oauth_clients``/``oauth_grants``."""
    from sqlalchemy import Engine

    from mia.mcp.admin_tools import OAuthToolService
    from mia.mcp.reader import Caller, ReadError
    from mia.oauth.registry import ClientRegistry
    from mia.state.migrations import open_state

    engine = open_state(tmp_path / "state.sqlite")
    stored, _ = ClientRegistry(engine).register(
        name="p2 connector", redirect_uris=["https://p2.example.test/cb"], confidential=False
    )
    opened: list[str] = []

    def source() -> Engine:
        opened.append("engine")
        return engine

    service = OAuthToolService(source)
    p1 = Caller("tok-p1", ("read", "admin"), ("p1",))
    for call in (
        lambda: service.section(p1),
        lambda: service.create(p1, "x", ["https://p1.example.test/cb"], False),
        lambda: service.revoke_client(p1, stored.client_id),
        lambda: service.revoke_grant(p1, "grant-x"),
        lambda: service.set_dcr(p1, False),
    ):
        with pytest.raises(ReadError, match="all-projects token"):
            call()
    assert opened == []
    assert [c.active for c in ClientRegistry(engine).clients()] == [True]
    listed = service.section(Caller("tok-all", ("read", "admin"), None))
    assert [c.client_id for c in listed.clients] == [stored.client_id]
    engine.dispose()


def test_project_deletion_drops_the_project_from_restricted_oauth_grants(tmp_path: Path) -> None:
    """P17.23 (U-09): a deleted project leaves every OAuth grant restricted to it; a grant left without any
    project is revoked (its tokens stop), so it never turns into a grant of nothing a later project joins."""
    import base64
    import hashlib

    from mia.oauth.store import OAuthStore
    from mia.state.migrations import open_state
    from mia.state.project_deletion import delete_project
    from mia.state.projects import ProjectStore

    resource = "https://mia.example.test/mcp"
    engine = open_state(tmp_path / "state.sqlite")
    projects = ProjectStore(engine)
    projects.create_project("Gone", project_id="p-gone")
    projects.create_project("Stay", project_id="p-stay")
    store = OAuthStore(engine)
    verifier = "v" * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def grant(chosen: list[str] | None) -> str:
        code = store.issue_code(
            client_id="client",
            redirect_uri="https://client.example.test/cb",
            code_challenge=challenge,
            scopes=("read",),
            resource=resource,
            projects=chosen,
        )
        issued = store.exchange_code(
            code=code,
            client_id="client",
            redirect_uri="https://client.example.test/cb",
            code_verifier=verifier,
            resource=resource,
        )
        return issued.access_token

    gone_only = grant(["p-gone"])
    both = grant(["p-gone", "p-stay"])
    everything = grant(None)
    gone_grant = store.verify(gone_only, resource)
    assert gone_grant is not None

    deleted = delete_project(engine, "p-gone")

    assert deleted.revoked_grants == (gone_grant.token_id,)
    assert store.verify(gone_only, resource) is None
    kept = store.verify(both, resource)
    assert kept is not None
    assert kept.projects == ["p-stay"]
    assert store.verify(everything, resource).projects is None  # type: ignore[union-attr]
    engine.dispose()


async def test_project_memory_never_crosses_a_project(data_dir: Path, tmp_path: Path) -> None:
    """P18.15 (U-09): project A's restricted token cannot read, search, follow a link to, get a duplicate or a
    broken-link hint from, or write over project B's note with the same slug and words. A slug held only by
    B answers exactly like a missing slug; no answer or error names B or its words."""
    from typing import Any

    from fastapi.testclient import TestClient
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.mcpserver.exceptions import ToolError

    from mia.app import create_app
    from mia.mcp.reader import Caller
    from mia.memory.store import MemoryStore
    from mia.state.projects import ProjectStore

    a, b = "p-a", "p-b"
    everyone = Caller("tok-all", ("read", "memory"), None)
    a_only = Caller("tok-a", ("read", "memory"), (a,))
    b_word = "zebracorn"

    async def call(client: TestClient, caller: Caller, name: str, args: dict[str, Any]) -> dict[str, Any]:
        marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
        try:
            result = await client.app.state.mcp_server.call_tool(name, args)  # type: ignore[attr-defined]
        finally:
            auth_context_var.reset(marker)
        assert not result.is_error, result.content
        data: dict[str, Any] = dict(result.structured_content)
        return data

    async def refused(client: TestClient, caller: Caller, name: str, args: dict[str, Any]) -> str:
        marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
        try:
            with pytest.raises(ToolError) as error:
                await client.app.state.mcp_server.call_tool(name, args)  # type: ignore[attr-defined]
        finally:
            auth_context_var.reset(marker)
        return str(error.value)

    def note(project: str, slug: str, title: str, summary: str, body: str) -> dict[str, Any]:
        return {
            "project": project,
            "slug": slug,
            "kind": "topic",
            "title": title,
            "summary": summary,
            "body": body,
            "reason": "the owner said so",
            "sources": ["conversation"],
        }

    shared = ("Paywall price test", "The weekly paywall price test on the onboarding screen")
    with TestClient(create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")) as client:
        assert (
            client.post(
                "/api/auth/setup",
                json={"password": "correct horse battery staple", "code": setup_code(client)},
            ).status_code
            == 201
        )
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        projects = ProjectStore(engine)
        projects.create_project("Alpha", project_id=a)
        projects.create_project("Beta", project_id=b)
        # B: the same slug and title as A's note, its own words, and a note only B has
        await call(
            client, everyone, "memory_write", note(b, "price-test", *shared, f"# B\n\n{b_word} won.\n")
        )
        await call(
            client,
            everyone,
            "memory_write",
            note(
                b,
                "b-only",
                "Gnu onboarding flow",
                "The gnu onboarding flow, step by step",
                f"{b_word} gnu.\n",
            ),
        )
        # A: the same slug and title, other words
        await call(
            client, everyone, "memory_write", note(a, "price-test", *shared, "# A\n\nNo result yet.\n")
        )
        await call(
            client,
            everyone,
            "memory_write",
            note(
                a,
                "launch",
                "Launch plan",
                "How Alpha launches its first build",
                "See [[price-test]] first.\n",
            ),
        )

        answers: list[str] = []
        # read: B's project is refused; B's own slug reads like a missing one; the shared slug is A's note
        answers.append(await refused(client, a_only, "memory_read", {"project": b, "slugs": ["price-test"]}))
        answers.append(await refused(client, a_only, "memory_index", {"project": b}))
        only_b = await refused(client, a_only, "memory_read", {"project": a, "slugs": ["b-only"]})
        missing = await refused(client, a_only, "memory_read", {"project": a, "slugs": ["never-was"]})
        assert only_b == missing.replace("never-was", "b-only")
        answers.append(only_b)
        read = await call(client, a_only, "memory_read", {"project": a, "slugs": ["price-test"]})
        assert [n["body"] for n in read["notes"]] == ["# A\\n\\nNo result yet.\\n"]
        answers.append(str(read))
        answers.append(await refused(client, a_only, "memory_history", {"project": a, "slug": "b-only"}))
        # export (P19.06): B's project is refused; A's vault holds none of B's notes or words
        answers.append(await refused(client, a_only, "memory_export", {"project": b}))
        exported = await call(client, a_only, "memory_export", {"project": a})
        assert exported["next_cursor"] is None
        assert "b-only.md" not in {f["path"] for f in exported["files"]}
        assert b_word not in str(exported["files"])
        answers.append(str(exported["files"]))
        # search: B's words find nothing in A, before or after ranking
        found = await call(client, a_only, "memory_search", {"project": a, "query": b_word})
        assert found["hits"] == []
        answers.append(str(found["hits"]))  # the answer echoes the caller's own query
        answers.append(
            str(await call(client, a_only, "memory_search", {"project": a, "query": "price test"}))
        )
        # links: following [[price-test]] gives A's note; a link to B's own slug is broken in A
        followed = await call(
            client, a_only, "memory_read", {"project": a, "slugs": ["launch"], "follow_links": 1}
        )
        assert sorted(n["slug"] for n in followed["notes"]) == ["launch", "price-test"]
        answers.append(str(followed))
        link_b = note(a, "next", "Next steps", "What Alpha does after the launch", "Then [[b-only]].\n")
        link_none = note(a, "next", "Next steps", "What Alpha does after the launch", "Then [[never-was]].\n")
        broken_b = await refused(client, a_only, "memory_write", link_b)
        broken_none = await refused(client, a_only, "memory_write", link_none)
        assert broken_b == broken_none.replace("never-was", "b-only")
        answers.append(broken_b)
        # duplicates: B's title and summary are no duplicate in A (B itself refuses them as one)
        twin = ("Gnu onboarding flow", "The gnu onboarding flow, step by step", "Alpha's own gnu flow.\n")
        assert "memory_duplicate" in await refused(client, everyone, "memory_write", note(b, "gnu-2", *twin))
        written = await call(client, a_only, "memory_write", note(a, "gnu-flow", *twin))
        answers.append(str(written))
        # writes: B is refused; a write to A's same slug changes only A's note
        for name, args in (
            ("memory_write", note(b, "price-test", *shared, "overwritten\n") | {"base_revision": 1}),
            (
                "memory_edit",
                {
                    "project": b,
                    "slug": "price-test",
                    "old_text": b_word,
                    "new_text": "x",
                    "base_revision": 1,
                    "reason": "r",
                    "sources": ["conversation"],
                },
            ),
            ("memory_log", {"project": b, "text": "a line", "reason": "r", "sources": ["conversation"]}),
            ("memory_archive", {"project": b, "slug": "b-only", "base_revision": 1, "reason": "r"}),
            ("memory_delete", {"project": b, "slug": "b-only", "base_revision": 1, "reason": "r"}),
            ("memory_import", {"project": b, "files": [{"path": "x.md", "content": "# X\n"}]}),  # P19.07
        ):
            answers.append(await refused(client, a_only, name, args))
        answers.append(
            await refused(
                client,
                a_only,
                "memory_archive",
                {"project": a, "slug": "b-only", "base_revision": 1, "reason": "r"},
            )
        )
        await call(
            client,
            a_only,
            "memory_edit",
            {
                "project": a,
                "slug": "price-test",
                "old_text": "No result yet.",
                "new_text": "Still running.",
                "base_revision": 1,
                "reason": "the owner said so",
                "sources": ["conversation"],
            },
        )

        store = MemoryStore(engine)
        assert store.get(b, "price-test").body == f"# B\n\n{b_word} won.\n"
        assert store.get(b, "price-test").current_revision == 1
        assert store.get(a, "price-test").body == "# A\n\nStill running.\n"
        assert [n.slug for n in store.list(b)] == ["b-only", "price-test"]
        for answer in answers:
            assert b_word not in answer, answer
            assert b not in answer.replace("b-only", ""), answer
            assert "Beta" not in answer, answer


async def test_the_setup_principal_is_refused_once_real_data_exists(data_dir: Path) -> None:
    """P21.04 (U-09, ADR-0058 M33b): the setup principal reads the demo projects while the install holds only
    the demo (its own connections, sandbox write records included), and is refused once a credential was
    sealed for a non-demo connection, also after that credential and connection are gone."""
    from datetime import date
    from typing import Any

    from fastapi.testclient import TestClient
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.mcpserver.exceptions import ToolError
    from sqlalchemy import delete

    from mia.app import create_app
    from mia.demo.generator import write_demo
    from mia.mcp.tokens import SetupTokenStore, StateTokenVerifier
    from mia.state import open_state, state_path
    from mia.state.connections import write_credential_record_id
    from mia.state.demo import demo_connections
    from mia.state.projects import ProjectStore
    from mia.state.records import SqliteRecordStore, credential_record_id
    from mia.state.schema import connections
    from mia.state.setup import set_demo_status, set_mode
    from mia.vault import MasterKey, Vault

    engine = open_state(state_path(data_dir))
    try:
        set_mode(engine, "demo")
        write_demo(data_dir, ProjectStore(engine), end=date(2025, 11, 30), months=1)
        set_demo_status(engine, "done")
        token = SetupTokenStore(engine).issue().token
    finally:
        engine.dispose()

    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        access = await StateTokenVerifier(lambda: engine).verify_token(token)
        assert access is not None

        async def call(name: str, args: dict[str, Any]) -> Any:
            marker = auth_context_var.set(AuthenticatedUser(access))
            try:
                return await client.app.state.mcp_server.call_tool(name, args)  # type: ignore[attr-defined]
            finally:
                auth_context_var.reset(marker)

        demo = demo_connections(engine)
        vault = Vault(MasterKey.generate(), SqliteRecordStore(engine))
        vault.put(write_credential_record_id(sorted(demo)[0]), "{}")  # a sandbox write record (P22.06)
        listed = await call("projects_list", {})
        assert not listed.is_error, listed.content
        demo_projects = {p["project_id"] for p in listed.structured_content["projects"]}
        assert demo_projects == {ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID}

        # P21.11: every project is a demo project, so the portfolio answers; a fourth project the owner adds
        # (no connector, no credential: demo_only still holds) closes the portfolio, never the demo projects
        # (no warehouse is published here, so sync_status stands for the reads: it takes 'portfolio' too)
        assert not (await call("sync_status", {"project": "portfolio"})).is_error
        store = ProjectStore(engine)
        store.create_project("Own app", project_id="prj-own")
        with pytest.raises(ToolError, match="portfolio scope needs a token for all projects"):
            await call("sync_status", {"project": "portfolio"})
        for name, args in (
            ("sync_status", {"project": "prj-own"}),
            ("memory_read", {"project": "prj-own", "slugs": ["overview"]}),
        ):
            with pytest.raises(ToolError):
                await call(name, args)
        listed = await call("projects_list", {})
        assert {p["project_id"] for p in listed.structured_content["projects"]} == demo_projects
        assert not (await call("sync_status", {"project": ADS_PROJECT_ID})).is_error

        store.add_connection(
            "conn-own", source="revenuecat", level="project", display_name="Own", owner_project_id="prj-own"
        )
        vault.put(credential_record_id("conn-own"), '{"api_key": "fake"}')
        SqliteRecordStore(engine).delete(credential_record_id("conn-own"))
        with engine.begin() as conn:
            conn.execute(delete(connections).where(connections.c.connection_id == "conn-own"))
        for name, args in (
            ("projects_list", {}),
            ("sync_status", {"project": "prj-own"}),
            ("sync_status", {"project": ADS_PROJECT_ID}),
            ("sql_query", {"project": "portfolio", "sql": "SELECT 1"}),
        ):
            with pytest.raises(ToolError, match="reads only the demo data"):
                await call(name, args)


async def test_a_moved_campaigns_later_change_stays_inside_the_project_that_made_it(tmp_path: Path) -> None:
    """U-09 (P24.88 pre-merge review): p1 and p2 share one ad connection. A campaign moves from p1 to p2
    while p1's suggestion is pending, and p2's change is applied. Through ``actions_list`` and
    ``actions_get`` a token limited to p1 sees a bare flag, never the other project's action."""
    import json
    from collections.abc import Mapping
    from datetime import UTC, datetime, timedelta
    from typing import Any, cast

    from mia.actions.proposals import ActionInput, ProposalService, Proposer
    from mia.actions.spec import Change, WriteSpec
    from mia.actions.store import ProposalStore
    from mia.connectors.base.live import LiveEntity
    from mia.mcp.action_tools import ActionToolService, GetResult, ListResult
    from mia.mcp.reader import Caller, ReadService
    from mia.state import SqliteRecordStore, open_state, state_path
    from mia.state.connections import write_credential_record_id
    from mia.state.projects import ProjectStore
    from mia.vault import MasterKey, Vault

    start = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)

    class Pause:
        source = "meta_ads"
        action_type = "set_status"
        params = frozenset({"status"})

        def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
            return Change(("status",), {"status": "PAUSED"}, "set_status", {"status": "active"})

    async def live_read(connection_id: str, source: str, entity: str) -> LiveEntity:
        return LiveEntity(entity, {"campaign_id": "c1", "name": "Shared", "status": "ACTIVE"}, start)

    engine = open_state(state_path(tmp_path))
    try:
        projects = ProjectStore(engine)
        projects.create_project("Alpha", project_id="p1")
        projects.create_project("Bravo", project_id="p2")
        projects.add_connection("conn-meta", source="meta_ads", level="account", display_name="Shared Meta")
        projects.bind("p1", "conn-meta", "campaign", "c1")
        Vault(MasterKey.generate(), SqliteRecordStore(engine)).put(
            write_credential_record_id("conn-meta"), '{"token": "write-token"}'
        )
        specs: dict[tuple[str, str], WriteSpec] = {("meta_ads", "set_status"): Pause()}
        service = ProposalService(
            lambda: engine, live_read, lambda _s, _c: None, specs=specs, clock=lambda: start
        )
        rules = service.guardrails()
        rules.set_master_switch(True, actor="test")
        rules.set_enabled("meta_ads", "set_status", True, actor="test")
        tools = ActionToolService(service, cast(ReadService, object()))  # no evidence to authorize
        p1 = Caller("tok-p1", ("read", "propose"), ("p1",))
        pause = [ActionInput("meta_ads", "campaign/c1", "set_status", {"status": "paused"})]
        mine = await service.propose(Proposer("tok-p1", ("p1",)), "p1", pause, "Alpha suggests")
        assert projects.unbind("p1", "conn-meta", "campaign", "c1")
        projects.bind("p2", "conn-meta", "campaign", "c1")
        theirs = await service.propose(Proposer("tok-p2", ("p2",)), "p2", pause, "Bravo suggests")
        their_id = theirs["actions"][0]["action_id"]
        for minute, status in enumerate(("approved", "dispatching", "applied"), start=1):
            ProposalStore(engine).transition(
                their_id, status, actor="system", now=start + timedelta(minutes=minute)
            )

        listed = tools.list_actions(p1, "p1", None, None)
        got = await tools.get(p1, "p1", mine["proposal_id"])
        for answer in (listed, got):
            text = json.dumps(answer, default=str)
            assert their_id not in text
            assert "2026-10-31T09:03" not in text
            assert "p2" not in text
            assert "Bravo" not in text
        (proposal,) = ListResult.model_validate(listed).proposals
        for action in (proposal.actions[0], GetResult.model_validate(got).actions[0]):
            assert action.entity_changed_since is None
            assert action.entity_may_have_changed is True
    finally:
        engine.dispose()
