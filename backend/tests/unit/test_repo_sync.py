# SPDX-License-Identifier: AGPL-3.0-only

"""P8.02: repo sync into ``<data>/repos`` (ADR-0019, docs/integrations/github.md).

A bound repository is cloned shallow and blob-less, deepened to ``log_depth`` commits (default 500) for
``repo_log``, fetched hourly by the scheduler and at once by ``sync_request`` (``sync`` or ``propose`` scope,
one project, U-09). A failed fetch keeps the last good clone; an unbound repository's clone is removed. The
remote is a local bare repository: tests allow the ``file`` protocol, production allows only https to
github.com (the policy itself is probed in ``egress:test``).
"""

import shutil
import subprocess
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine

from mia.mcp.reader import Caller
from mia.mcp.server import build_server
from mia.mcp.sync_tool import SYNC_HINTS, TOOL, SyncRequestService
from mia.mcp.tools import forbidden_tool_names, tool_names
from mia.repos import REPO_BUCKET, GitError, GitRunner, RepoSync, RepoSyncError, stream_of
from mia.repos.git import GitAuthError
from mia.scheduler import JobKind, JobQueue, JobStatus, Priority, Scheduler, StopJob
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from mia.state.repos import DEFAULT_LOG_DEPTH, RepoSyncStore

GIT = shutil.which("git") or "/usr/bin/git"
T0 = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)
TOKEN = "github_pat_11ACME0000000000000000_acmeacmeacmeacmeacmeacme"  # noqa: S105 - synthetic
NOTES = "acme/notes-ios"
MONO = "acme/mono"
CONN = "gh-acme"
NOTES_PRJ = "prj-notes"
OTHER_PRJ = "prj-other"
PROPOSER = Caller("tok-notes", ("read", "propose"), (NOTES_PRJ,))
READER = Caller("tok-read", ("read",), (NOTES_PRJ,))
SYNCER = Caller("tok-sync", ("sync",), (NOTES_PRJ,))
EVERYONE = Caller("tok-all", ("read", "propose"), None)


def git(*args: str, cwd: Path) -> str:
    done = subprocess.run(  # noqa: S603 - test helper, fixed git binary
        [GIT, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "protocol.file.allow=always",
         *args],
        cwd=cwd, capture_output=True, text=True, check=True,
    )  # fmt: skip
    return done.stdout.strip()


@dataclass
class Remote:
    bare: Path
    work: Path

    @property
    def url(self) -> str:
        return self.bare.as_uri()

    def commit(self, name: str, text: str, *, n: int = 1) -> str:
        for i in range(n):
            (self.work / name).write_text(f"{text} {i}\n", encoding="utf-8")
            git("add", name, cwd=self.work)
            git("commit", "-q", "-m", f"{name} {i}", cwd=self.work)
        git("push", "-q", "origin", "main", cwd=self.work)
        return git("rev-parse", "HEAD", cwd=self.work)


def make_remote(root: Path, name: str) -> Remote:
    bare = root / "remotes" / f"{name}.git"
    bare.mkdir(parents=True)
    git("init", "-q", "--bare", "-b", "main", cwd=bare)
    git("config", "uploadpack.allowFilter", "true", cwd=bare)
    git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=bare)
    work = root / "work" / name
    work.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=work)
    git("remote", "add", "origin", bare.as_uri(), cwd=work)
    return Remote(bare, work)


@dataclass
class Site:
    engine: Engine
    data: Path
    remotes: dict[str, Remote]
    clock: list[datetime]

    def sync(self, *, credential: dict[str, str] | None = None) -> RepoSync:
        values = {"token": TOKEN} if credential is None else credential

        def lookup(connection_id: str) -> dict[str, str]:
            assert connection_id == CONN
            return values

        return RepoSync(
            lambda: self.engine,
            self.data / "repos",
            lookup,
            runner=GitRunner(self.data / "tmp" / "git-home", protocols=("file",)),
            remote=lambda repo: self.remotes[repo].url,
            clock=lambda: self.clock[0],
        )

    def head(self, repo: str) -> str:
        return git("rev-parse", "HEAD", cwd=self.data / "repos" / repo)

    def count(self, repo: str) -> int:
        return int(git("rev-list", "--count", "HEAD", cwd=self.data / "repos" / repo))


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    data = tmp_path / "data"
    (data / "repos").mkdir(parents=True)
    engine = open_state(state_path(data))
    store = ProjectStore(engine, clock=lambda: T0)
    store.create_project("Notes", project_id=NOTES_PRJ)
    store.create_project("Other", project_id=OTHER_PRJ)
    store.add_connection(CONN, source="github", level="account", display_name="Acme")
    store.bind_repo(NOTES_PRJ, CONN, NOTES, default_branch="main", role="app")
    store.bind_repo(OTHER_PRJ, CONN, MONO, default_branch="main", role="shared", paths=["apps/x"])
    remotes = {NOTES: make_remote(tmp_path, "notes"), MONO: make_remote(tmp_path, "mono")}
    remotes[NOTES].commit("README.md", "notes", n=8)
    remotes[MONO].commit("a.txt", "mono", n=2)
    try:
        yield Site(engine, data, remotes, [T0])
    finally:
        engine.dispose()


# --- clone, history depth, fetch -------------------------------------------------------------------------


def test_first_sync_clones_shallow_and_blobless_then_keeps_log_depth_commits(site: Site) -> None:
    sync = site.sync()
    record = sync.sync(NOTES)
    clone = site.data / "repos" / "acme" / "notes-ios"
    assert (clone / ".git").is_dir()
    assert (clone / "README.md").read_text() == "notes 7\n"
    assert git("config", "remote.origin.partialclonefilter", cwd=clone) == "blob:none"
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "main"
    assert not list((site.data / "repos" / ".partial").iterdir())  # renamed into place when complete
    assert record.status == "ok"
    assert record.error is None
    assert record.log_depth == DEFAULT_LOG_DEPTH == 500
    assert record.head_commit == git("rev-parse", "HEAD", cwd=site.remotes[NOTES].work)
    assert record.commits == 8  # the whole (short) history: under the 500-commit default
    assert record.branch == "main"
    assert record.connection_id == CONN
    assert record.synced_at == "2026-10-31T09:00:00Z"

    # log_depth 1 = the tip only (the shallow clone as it was cloned); 3 = the last three commits
    assert sync.sync(NOTES, log_depth=1).commits == 1
    assert (clone / ".git" / "shallow").is_file()
    assert sync.sync(NOTES, log_depth=3).commits == 3 == site.count("acme/notes-ios")
    assert RepoSyncStore(site.engine).log_depth(NOTES) == 3
    with pytest.raises(ValueError, match="log_depth"):
        sync.sync(NOTES, log_depth=0)


def test_fetch_updates_the_clone_in_place_and_discards_local_changes(site: Site) -> None:
    sync = site.sync()
    sync.sync(NOTES, log_depth=4)
    clone = site.data / "repos" / "acme" / "notes-ios"
    (clone / "README.md").write_text("edited", encoding="utf-8")
    (clone / "stray.txt").write_text("x", encoding="utf-8")
    new_head = site.remotes[NOTES].commit("CHANGELOG.md", "release", n=2)
    record = sync.sync(NOTES)
    assert record.head_commit == new_head == site.head("acme/notes-ios")
    assert record.commits == 4  # the depth stays what was set
    assert (clone / "README.md").read_text() == "notes 7\n"
    assert (clone / "CHANGELOG.md").read_text() == "release 1\n"
    assert not (clone / "stray.txt").exists()


def test_a_symlink_in_the_repository_is_checked_out_as_a_plain_file(site: Site) -> None:
    work = site.remotes[NOTES].work
    (work / "escape").symlink_to("/etc/passwd")
    git("add", "escape", cwd=work)
    git("commit", "-q", "-m", "link", cwd=work)
    git("push", "-q", "origin", "main", cwd=work)
    site.sync().sync(NOTES)
    planted = site.data / "repos" / "acme" / "notes-ios" / "escape"
    assert not planted.is_symlink()
    assert planted.read_text() == "/etc/passwd"  # the link's target as text, never the file it names


def test_a_failed_fetch_keeps_the_last_good_clone_and_records_the_error(site: Site) -> None:
    sync = site.sync()
    good = sync.sync(NOTES)
    site.remotes[NOTES].bare.rename(site.remotes[NOTES].bare.with_name("moved.git"))
    site.clock[0] = T0 + timedelta(hours=1)
    with pytest.raises(GitError):
        sync.sync(NOTES)
    record = RepoSyncStore(site.engine).get(NOTES)
    assert record is not None
    assert record.status == "failed"
    assert record.error
    assert record.head_commit == good.head_commit
    assert record.synced_at == good.synced_at
    assert record.attempted_at == "2026-10-31T10:00:00Z"
    assert site.head("acme/notes-ios") == good.head_commit


def test_a_failed_first_clone_leaves_no_half_clone(site: Site) -> None:
    site.remotes[NOTES].bare.rename(site.remotes[NOTES].bare.with_name("gone.git"))
    with pytest.raises(GitError):
        site.sync().sync(NOTES)
    assert not (site.data / "repos" / "acme" / "notes-ios").exists()
    assert not list((site.data / "repos" / ".partial").iterdir())


def test_without_a_saved_token_the_sync_is_refused_as_an_auth_failure(site: Site) -> None:
    with pytest.raises(GitAuthError, match="no token"):
        site.sync(credential={}).sync(NOTES)
    record = RepoSyncStore(site.engine).get(NOTES)
    assert record is not None
    assert record.status == "failed"


def test_the_token_never_lands_in_the_clone(site: Site) -> None:
    site.sync().sync(NOTES)
    git_dir = site.data / "repos" / "acme" / "notes-ios" / ".git"
    for path in git_dir.rglob("*"):
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes(), path


# --- hourly fetch through the scheduler -----------------------------------------------------------------


async def test_the_scheduler_fetches_every_bound_repository_hourly(site: Site) -> None:
    sync = site.sync()
    queue = JobQueue(site.engine)
    scheduler = Scheduler(
        queue,
        {JobKind.REPO_SYNC: sync.handle},
        planners=[sync.plan],
        buckets={CONN: REPO_BUCKET},
        clock=lambda: site.clock[0],
    )
    assert await scheduler.run_once() == 2  # both bound repositories, first clone
    done = queue.jobs(kind=JobKind.REPO_SYNC, status=JobStatus.DONE)
    assert sorted(j.stream for j in done) == [stream_of(MONO), stream_of(NOTES)]
    assert {j.source_id for j in done} == {CONN}
    assert {j.priority for j in done} == {Priority.PULL}
    assert queue.next_due(CONN, stream_of(NOTES)) == "2026-10-31T10:00:00.000000Z"

    new_head = site.remotes[NOTES].commit("NEWS.md", "news")
    site.clock[0] = T0 + timedelta(minutes=30)
    assert await scheduler.run_once() == 0  # not due yet
    site.clock[0] = T0 + timedelta(minutes=61)
    assert await scheduler.run_once() == 2
    assert site.head("acme/notes-ios") == new_head


async def test_a_refused_token_stops_the_job_instead_of_retrying(site: Site) -> None:
    sync = site.sync(credential={})
    queue = JobQueue(site.engine)
    job_id = queue.enqueue(JobKind.REPO_SYNC, CONN, stream_of(NOTES), priority=Priority.PULL, now=T0)
    assert job_id is not None
    job = next(j for j in queue.jobs() if j.job_id == job_id)
    with pytest.raises(StopJob, match="no token"):
        await sync.handle(job)


def test_an_unbound_repository_loses_its_clone_and_record(site: Site) -> None:
    sync = site.sync()
    sync.sync(MONO)
    assert (site.data / "repos" / "acme" / "mono" / ".git").is_dir()
    ProjectStore(site.engine).unbind_repo(OTHER_PRJ, MONO)
    sync.plan(JobQueue(site.engine), T0)
    assert not (site.data / "repos" / "acme" / "mono").exists()
    assert RepoSyncStore(site.engine).get(MONO) is None


def test_planning_never_waits_for_a_running_sync_of_an_unbound_repository(site: Site) -> None:
    """P8 review r2: the planner runs on the app's event loop. A repository unbound while its clone or fetch
    holds the repo lock is skipped by this tick's prune instead of blocking the loop until git finishes; the
    next tick removes it."""
    import threading

    sync = site.sync()
    sync.sync(MONO)
    ProjectStore(site.engine).unbind_repo(OTHER_PRJ, MONO)
    clone = site.data / "repos" / "acme" / "mono"
    queue = JobQueue(site.engine)
    lock = sync._lock(MONO)  # held the way sync() holds it during git clone or fetch
    lock.acquire()
    try:
        planner = threading.Thread(target=sync.plan, args=(queue, T0), daemon=True)
        planner.start()
        planner.join(timeout=5)
        assert not planner.is_alive(), "plan() blocked on the lock of a running sync"
        assert (clone / ".git").is_dir()
        assert RepoSyncStore(site.engine).get(MONO) is not None
    finally:
        lock.release()
    sync.plan(queue, T0 + timedelta(minutes=1))
    assert not clone.exists()
    assert RepoSyncStore(site.engine).get(MONO) is None


def test_the_app_runs_the_repo_sync_planner_and_handler(data_dir: Path) -> None:
    """P8 review r1: the running app plans and handles ``repo_sync`` jobs on its own, prunes unbound clones
    and leaves the queued jobs of kinds it does not handle alone. No token is saved, so the first sync stops
    before git runs (no network in the test)."""
    import time

    from fastapi.testclient import TestClient

    from mia.app import create_app

    engine = open_state(state_path(data_dir))
    store = ProjectStore(engine, clock=lambda: T0)
    store.create_project("Notes", project_id=NOTES_PRJ)
    store.add_connection(CONN, source="github", level="account", display_name="Acme")
    store.bind_repo(NOTES_PRJ, CONN, NOTES, default_branch="main", role="app")
    RepoSyncStore(engine).record_success(
        MONO, connection_id=CONN, branch="main", head_commit="0" * 40, commits=1, now=T0
    )
    stale = data_dir / "repos" / "acme" / "mono"
    (stale / ".git").mkdir(parents=True)
    # since P11.30 the app handles every job kind, lake maintenance included: a queued one is run, not
    # left waiting or failed with "no handler"
    other = JobQueue(engine).enqueue(
        JobKind.LAKE_MAINTENANCE, "conn-x", "stream", priority=Priority.MAINTENANCE, now=T0
    )
    engine.dispose()

    with TestClient(create_app(scheduler=True)) as client:
        queue = JobQueue(client.app.state.state_engine)  # type: ignore[attr-defined]
        deadline = time.monotonic() + 20
        failed: list[Any] = []
        while time.monotonic() < deadline and not failed:
            failed = queue.jobs(kind=JobKind.REPO_SYNC, status=JobStatus.FAILED)
            time.sleep(0.05)
        assert [(j.source_id, j.stream) for j in failed] == [(CONN, stream_of(NOTES))]
        assert queue.next_due(CONN, stream_of(NOTES)) is not None  # the hourly clock runs
        record = RepoSyncStore(client.app.state.state_engine).get(NOTES)  # type: ignore[attr-defined]
        assert record is not None
        assert "no token" in (record.error or "")
        assert RepoSyncStore(client.app.state.state_engine).get(MONO) is None  # type: ignore[attr-defined]
        assert not stale.exists()
        [stray] = [j for j in queue.jobs(kind=JobKind.LAKE_MAINTENANCE) if j.source_id == "conn-x"]
        assert stray.job_id == other
        assert stray.status is not JobStatus.FAILED


# --- sync_request -----------------------------------------------------------------------------------------


def test_sync_request_runs_now_as_a_manual_job_and_restarts_the_hourly_clock(site: Site) -> None:
    sync = site.sync()
    queue = JobQueue(site.engine)
    sync.plan(queue, T0)  # the hourly job is queued; the request takes it over
    site.clock[0] = T0 + timedelta(minutes=5)
    record = sync.request(NOTES_PRJ, "ACME/Notes-iOS", log_depth=2)
    assert record.status == "ok"
    assert record.commits == 2
    notes_jobs = [j for j in queue.jobs(kind=JobKind.REPO_SYNC) if j.stream == stream_of(NOTES)]
    assert [(j.status, j.attempts) for j in notes_jobs] == [(JobStatus.DONE, 1)]
    assert queue.next_due(CONN, stream_of(NOTES)) == "2026-10-31T10:05:00.000000Z"
    again = sync.request(NOTES_PRJ, NOTES)  # idempotent: the same answer, a new manual job
    assert again.head_commit == record.head_commit
    manual = [j for j in queue.jobs(kind=JobKind.REPO_SYNC) if j.priority == Priority.MANUAL]
    assert len(manual) == 1
    assert manual[0].status is JobStatus.DONE


def test_sync_request_stays_inside_the_project(site: Site) -> None:
    sync = site.sync()
    with pytest.raises(RepoSyncError, match="not bound to this project"):
        sync.request(NOTES_PRJ, MONO)  # bound to the other project only (U-09)
    with pytest.raises(RepoSyncError, match="not bound"):
        sync.request(NOTES_PRJ, "acme/unknown")
    assert not (site.data / "repos" / "acme" / "mono").exists()


def test_a_failed_sync_request_fails_its_job_with_the_error(site: Site) -> None:
    sync = site.sync()
    site.remotes[NOTES].bare.rename(site.remotes[NOTES].bare.with_name("gone.git"))
    with pytest.raises(RepoSyncError, match="the sync failed"):
        sync.request(NOTES_PRJ, NOTES)
    failed = JobQueue(site.engine).jobs(kind=JobKind.REPO_SYNC, status=JobStatus.FAILED)
    assert len(failed) == 1
    assert JobQueue(site.engine).error_of(failed[0].job_id)


async def test_the_sync_request_tool_needs_sync_or_propose_and_one_project(site: Site) -> None:
    server = build_server(None, None, None, None, SyncRequestService(site.sync()))
    tools = {t.name: t for t in await server.list_tools()}
    assert TOOL in tools
    assert TOOL in tool_names()
    assert forbidden_tool_names([TOOL]) == []
    tool = tools[TOOL].model_dump(mode="json", by_alias=True)
    for schema in (tool["inputSchema"], tool["outputSchema"]):
        Draft202012Validator.check_schema(schema)
    assert tool["inputSchema"]["required"] == ["project", "repo"]
    assert tool["outputSchema"]["required"][0] == "provenance"
    hints = SYNC_HINTS.model_dump(by_alias=True, exclude_none=True)
    assert hints == {
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    }
    assert {k: tool["annotations"][k] for k in hints} == hints

    with pytest.raises(ToolError, match="not authenticated"):
        await server.call_tool(TOOL, {"project": NOTES_PRJ, "repo": NOTES})

    async def call(caller: Caller, args: Mapping[str, Any]) -> Any:
        marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
        try:
            return await server.call_tool(TOOL, dict(args))
        finally:
            auth_context_var.reset(marker)

    refusals = [
        (READER, {"project": NOTES_PRJ, "repo": NOTES}, "no sync scope"),
        (SYNCER, {"project": "portfolio", "repo": NOTES}, "one project"),
        (PROPOSER, {"project": "portfolio", "repo": NOTES}, "one project"),
        (EVERYONE, {"project": "portfolio", "repo": NOTES}, "one project"),
        (PROPOSER, {"project": OTHER_PRJ, "repo": MONO}, "may not use that project"),
        (PROPOSER, {"project": NOTES_PRJ, "repo": MONO}, "not bound to this project"),
        (EVERYONE, {"project": "prj-nope", "repo": NOTES}, "unknown project"),
    ]
    for caller, args, message in refusals:
        with pytest.raises(ToolError, match=message):
            await call(caller, args)
    assert not (site.data / "repos" / "acme").exists()  # nothing was fetched for a refused call

    answer = await call(PROPOSER, {"project": NOTES_PRJ, "repo": NOTES, "log_depth": 5})
    assert not answer.is_error
    data = answer.structured_content
    Draft202012Validator(tool["outputSchema"]).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]
    assert data["provenance"].startswith(f"provenance: MIA's local clone of {NOTES}")
    assert data["untrusted"]["fields"] == ["repo.error"]
    assert data["repo"]["status"] == "ok"
    assert data["repo"]["commits"] == 5
    assert data["repo"]["log_depth"] == 5
    assert answer.content[0].text.lstrip("{ \n").startswith('"provenance": "provenance: ')

    # ADR-0039: a sync-only token may sync too (least privilege; it cannot propose)
    synced = await call(SYNCER, {"project": NOTES_PRJ, "repo": NOTES, "log_depth": 3})
    assert not synced.is_error
    assert synced.structured_content["repo"]["status"] == "ok"
    assert synced.structured_content["repo"]["log_depth"] == 3


async def test_git_error_text_reaches_the_agent_on_one_line(site: Site) -> None:
    server = build_server(None, None, None, None, SyncRequestService(site.sync()))
    site.remotes[NOTES].bare.rename(site.remotes[NOTES].bare.with_name("gone.git"))
    marker = auth_context_var.set(AuthenticatedUser(PROPOSER.access_token()))
    try:
        with pytest.raises(ToolError) as caught:
            await server.call_tool(TOOL, {"project": NOTES_PRJ, "repo": NOTES})
    finally:
        auth_context_var.reset(marker)
    assert "\n" not in str(caught.value)
    assert "the sync failed" in str(caught.value)
