# SPDX-License-Identifier: AGPL-3.0-only

"""Repo sync (P8.02, ADR-0019, docs/integrations/github.md): local shallow clones under ``<data>/repos``.

- **Clone:** ``git clone --depth 1 --filter=blob:none --single-branch --no-tags --branch <default branch>``
  of every repository bound to a project, into ``<data>/repos/<owner>/<name>``. The clone is made in
  ``<data>/repos/.partial`` and renamed into place only when complete, so a failed first sync leaves no
  half clone. Projects that bind the same repository share one clone (reads stay scoped to bindings, P8.03).
- **History:** ``repo_log`` reads the commits the clone holds. After the depth-1 clone the default branch is
  fetched to ``log_depth`` commits (default 500, 1 = the tip only, at most 10,000; ``sync_request`` changes
  it). With ``--filter=blob:none`` the history costs commits and trees only.
- **Hourly fetch:** ``plan`` is a scheduler planner: every bound repository gets a ``repo_sync`` job an hour
  after its last one (source = the GitHub connection, stream ``repo:<owner>/<name>``, so ``sync_status``
  shows it). A fetch updates the clone in place: ``fetch --depth <log_depth>``, a forced checkout of the
  fetched branch and ``clean``; a failed fetch keeps the last good clone and records the error.
- **sync_request:** ``request`` runs one repository's sync now as a manual-priority job (an hourly job already
  queued for it is taken over), records the job like the scheduler does and restarts the hourly clock.
- **Unbound repositories:** a clone whose repository no project binds any more is removed with its record.
- **The demo repository (P22.05):** a repository in ``demo.repositories`` is a local copy ``mia demo`` wrote
  (``mia.demo.repo``). It has no remote: the planner never queues it, ``prune`` keeps it while it is bound,
  ``sync`` refuses it and ``request`` answers ``DEMO_NOTE`` without queueing a job.

Every git command goes through ``mia.repos.git.GitRunner`` (S-11). MIA never writes to a repository it syncs;
the demo writes its own local copy.
"""

import secrets
import shutil
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

import anyio.to_thread
from sqlalchemy import Engine

from mia.repos.git import GitAuthError, GitError, GitRunner, check_repo_name, github_remote
from mia.scheduler.buckets import BucketPolicy
from mia.scheduler.model import Job, JobKind, JobStatus, Priority, to_text, utc_now
from mia.scheduler.queue import JobQueue
from mia.scheduler.runner import StopJob
from mia.state.demo import demo_repositories
from mia.state.projects import ProjectStore
from mia.state.repos import RepoSyncRecord, RepoSyncStore, check_log_depth

__all__ = [
    "DEMO_NOTE",
    "DEMO_SYNC",
    "REPO_BUCKET",
    "SYNC_EVERY",
    "DemoRepositoryError",
    "RepoSync",
    "RepoSyncError",
    "RepoTarget",
    "stream_of",
]

SYNC_EVERY: Final = timedelta(hours=1)
REPO_BUCKET: Final = BucketPolicy(capacity=10.0, refill_per_second=1.0 / 6.0, max_concurrent=2)
"""Dispatch bucket for a GitHub connection's ``repo_sync`` jobs: a burst of ten fetches, two at a time."""
STREAM_PREFIX: Final = "repo:"
PARTIAL_DIR: Final = ".partial"
TOKEN_FIELD: Final = "token"  # noqa: S105 - the vault record's field name (P8.01), not a secret

DEMO_NOTE: Final = "demo repository: a local copy written by `mia demo`, nothing to fetch"
"""What ``sync_request`` answers for the demo repository (``mia.demo.repo`` imports it)."""
DEMO_SYNC: Final = "demo (local, no sync)"
"""How ``sync_status`` and ``sync_request`` name the demo repository's sync."""
GITHUB_SYNC: Final = "hourly fetch from github.com"

Credential = Callable[[str], Mapping[str, str]]


class RepoSyncError(Exception):
    """A sync that could not run or failed; the message is safe to show (git text in it is untrusted)."""


class DemoRepositoryError(RepoSyncError):
    """The repository is the demo's local copy: there is nothing to fetch (P22.05)."""


@dataclass(frozen=True)
class RepoTarget:
    repo: str
    """``owner/name`` as GitHub reports it."""
    connection_id: str
    """The GitHub connection whose token syncs it."""
    branch: str
    projects: tuple[str, ...]


def stream_of(repo: str) -> str:
    return f"{STREAM_PREFIX}{repo}"


class RepoSync:
    def __init__(
        self,
        state: Callable[[], Engine | None],
        repos_dir: Path,
        credential: Credential,
        *,
        runner: GitRunner | None = None,
        remote: Callable[[str], str] = github_remote,
        clock: Callable[[], datetime] = utc_now,
        every: timedelta = SYNC_EVERY,
    ) -> None:
        self._state = state
        self.repos_dir = repos_dir
        self._credential = credential
        self._runner = runner or GitRunner(repos_dir.parent / "tmp" / "git-home")
        self._remote = remote
        self._clock = clock
        self._every = every
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def engine(self) -> Engine:
        engine = self._state()
        if engine is None:
            raise RepoSyncError("MIA is starting; try again in a moment")
        return engine

    def _lock(self, repo: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(repo.lower(), threading.Lock())

    # --- targets ------------------------------------------------------------------------------------------

    def is_demo(self, repo: str) -> bool:
        """``repo`` is the demo's local copy (``demo.repositories``, P22.05): never fetched, never pruned."""
        return repo.strip().lower() in demo_repositories(self.engine())

    def sync_mode(self, repo: str) -> str:
        return DEMO_SYNC if self.is_demo(repo) else GITHUB_SYNC

    def targets(self, *, include_demo: bool = False) -> list[RepoTarget]:
        """Every bound repository once, with the connection that syncs it; the demo's local copy only with
        ``include_demo`` (it has nothing to fetch, P22.05).

        The connection is one of its bindings' connections: a working one (not ``auth_error``) first, then
        the oldest binding, then the connection ID, so every caller picks the same one.
        """
        engine = self.engine()
        demo = frozenset() if include_demo else demo_repositories(engine)
        snapshot = ProjectStore(engine).snapshot()
        status = {c.connection_id: c.status for c in snapshot.connections}
        grouped: dict[str, list[tuple[bool, datetime, str, str, str]]] = {}
        for b in snapshot.repos:
            if b.repo.lower() in demo:
                continue
            grouped.setdefault(b.repo, []).append(
                (status.get(b.connection_id) == "auth_error", b.created_at, b.connection_id, b.default_branch,
                 b.project_id)
            )  # fmt: skip
        out = []
        for repo in sorted(grouped):
            rows = sorted(grouped[repo])
            _, _, connection_id, branch, _ = rows[0]
            out.append(RepoTarget(repo, connection_id, branch, tuple(sorted({r[4] for r in rows}))))
        return out

    def target(self, repo: str, project_id: str | None = None) -> RepoTarget:
        """The bound repository named ``repo`` (case-insensitive), within ``project_id`` when given; the
        demo's local copy raises ``DemoRepositoryError``."""
        for t in self.targets(include_demo=True):
            if t.repo.lower() == repo.strip().lower() and (project_id is None or project_id in t.projects):
                if self.is_demo(t.repo):
                    raise DemoRepositoryError(DEMO_NOTE)
                return t
        where = "this project" if project_id is not None else "any project"
        raise RepoSyncError(f"repository {repo[:120]!r} is not bound to {where}; see project_overview")

    def target_name(self, repo: str, project_id: str) -> str:
        """The bound name (GitHub's spelling) of ``repo`` in ``project_id``, the demo's copy included."""
        for t in self.targets(include_demo=True):
            if t.repo.lower() == repo.strip().lower() and project_id in t.projects:
                return t.repo
        raise RepoSyncError(f"repository {repo[:120]!r} is not bound to this project; see project_overview")

    def clone_path(self, repo: str) -> Path:
        owner, _, name = check_repo_name(repo).partition("/")
        return self.repos_dir / owner / name

    # --- sync ---------------------------------------------------------------------------------------------

    def sync(self, repo: str, *, log_depth: int | None = None) -> RepoSyncRecord:
        """Clone or fetch one bound repository now; records the outcome. Raises ``GitError`` on failure."""
        target = self.target(repo)
        store = RepoSyncStore(self.engine())
        with self._lock(target.repo):
            if log_depth is not None:
                store.set_log_depth(target.repo, check_log_depth(log_depth))
            depth = store.log_depth(target.repo)
            try:
                token = self._token(target.connection_id)
                head, commits = self._git_sync(target, depth, token)
            except GitError as exc:
                store.record_failure(
                    target.repo, connection_id=target.connection_id, error=str(exc), now=self._clock()
                )
                raise
            store.record_success(
                target.repo,
                connection_id=target.connection_id,
                branch=target.branch,
                head_commit=head,
                commits=commits,
                now=self._clock(),
            )
            found = store.get(target.repo)
            assert found is not None  # noqa: S101 - just written
            return found

    def _token(self, connection_id: str) -> str:
        try:
            values = self._credential(connection_id)
        except LookupError as exc:
            raise GitAuthError("no token is saved for the GitHub connection; the owner saves one") from exc
        token = str(values.get(TOKEN_FIELD, ""))
        if not token:
            raise GitAuthError("no token is saved for the GitHub connection; the owner saves one")
        return token

    def _git_sync(self, target: RepoTarget, depth: int, token: str) -> tuple[str, int]:
        url = self._remote(target.repo)
        dest = self.clone_path(target.repo)
        run = self._runner.run
        if not (dest / ".git").is_dir():
            partial = self.repos_dir / PARTIAL_DIR
            partial.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = partial / f"{target.repo.replace('/', '__')}-{secrets.token_hex(4)}"
            try:
                run(
                    ["clone", "--depth", "1", "--filter=blob:none", "--single-branch", "--no-tags",
                     "--branch", target.branch, "--", url, str(tmp)],
                    cwd=partial, remote=url, token=token,
                )  # fmt: skip
                if depth > 1:
                    self._fetch(tmp, url, target.branch, depth, token)
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                if dest.exists():  # a leftover without .git: never a clone MIA finished
                    shutil.rmtree(dest)
                tmp.rename(dest)
            finally:
                if tmp.exists():
                    shutil.rmtree(tmp, ignore_errors=True)
        else:
            run(["remote", "set-url", "origin", url], cwd=dest)
            self._fetch(dest, url, target.branch, depth, token)
        head = run(["rev-parse", "HEAD"], cwd=dest).strip()
        commits = int(run(["rev-list", "--count", "HEAD"], cwd=dest).strip() or 0)
        return head, commits

    def _fetch(self, clone: Path, url: str, branch: str, depth: int, token: str) -> None:
        run = self._runner.run
        ref = f"refs/remotes/origin/{branch}"
        run(
            ["fetch", "--depth", str(depth), "--filter=blob:none", "--no-tags", "--", "origin",
             f"+refs/heads/{branch}:{ref}"],
            cwd=clone, remote=url, token=token,
        )  # fmt: skip
        # The checkout fetches the new tip's blobs lazily from the promisor remote: pinned and authorized
        # like the fetch itself (S-11), so it works for a private repository too.
        run(["checkout", "--quiet", "--force", "-B", branch, ref], cwd=clone, remote=url, token=token)
        run(["clean", "-ffdxq"], cwd=clone)

    # --- scheduler ----------------------------------------------------------------------------------------

    def plan(self, queue: JobQueue, now: datetime) -> int:
        """Scheduler planner: queue the hourly ``repo_sync`` of every bound repository that is due; the demo's
        local copy is bound, so it is kept, but never queued (P22.05)."""
        self.prune({t.repo for t in self.targets(include_demo=True)})
        targets = self.targets()
        queued = 0
        for t in targets:
            stream = stream_of(t.repo)
            due = queue.next_due(t.connection_id, stream)
            if due is not None and due > to_text(now):
                continue
            job = queue.enqueue(JobKind.REPO_SYNC, t.connection_id, stream, priority=Priority.PULL, now=now)
            queued += job is not None
            queue.set_next_due(t.connection_id, stream, now + self._every)
        return queued

    async def handle(self, job: Job) -> None:
        """Scheduler handler of ``repo_sync`` jobs: a refused token or an unbound repo is not retried."""
        repo = job.stream.removeprefix(STREAM_PREFIX)
        try:
            await anyio.to_thread.run_sync(lambda: self.sync(repo))
        except (GitAuthError, RepoSyncError) as exc:
            raise StopJob(str(exc)) from exc

    def prune(self, bound: set[str]) -> list[str]:
        """Remove the clones and records of repositories no project binds any more.

        The planner runs on the app's event loop, so a repository whose sync holds its lock (a git clone or
        fetch can take minutes) is skipped instead of waited for; the next tick removes it.
        """
        store = RepoSyncStore(self.engine())
        removed = []
        for record in store.all():
            if record.repo in bound:
                continue
            lock = self._lock(record.repo)
            if not lock.acquire(blocking=False):
                continue
            try:
                path = self.clone_path(record.repo)
                if path.exists():
                    shutil.rmtree(path)
                if path.parent.is_dir() and not any(path.parent.iterdir()):
                    path.parent.rmdir()
                store.forget(record.repo)
            finally:
                lock.release()
            removed.append(record.repo)
        return removed

    # --- sync_request -------------------------------------------------------------------------------------

    def request(
        self,
        project_id: str,
        repo: str,
        *,
        log_depth: int | None = None,
        requested_by: str | None = None,
    ) -> RepoSyncRecord:
        """``sync_request`` for a repository of ``project_id``: run its sync now as a manual job.

        The demo's local copy raises ``DemoRepositoryError`` (``DEMO_NOTE``) before any job is queued."""
        if log_depth is not None:
            try:
                check_log_depth(log_depth)
            except ValueError as exc:
                raise RepoSyncError(str(exc)) from exc
        target = self.target(repo, project_id)
        queue = JobQueue(self.engine())
        stream = stream_of(target.repo)
        now = self._clock()
        job_id = queue.enqueue(
            JobKind.REPO_SYNC,
            target.connection_id,
            stream,
            priority=Priority.MANUAL,
            now=now,
            requested_by=requested_by,
        )
        if job_id is None:
            active = queue.active(JobKind.REPO_SYNC, target.connection_id, stream)
            if active is None or active.status is JobStatus.RUNNING:
                raise RepoSyncError("a sync of this repository is running now; check repo status shortly")
            job_id = active.job_id
            if requested_by is not None:
                queue.set_requested_by(job_id, requested_by)
        if not queue.claim(job_id, now):
            raise RepoSyncError("a sync of this repository is running now; check repo status shortly")
        try:
            record = self.sync(target.repo, log_depth=log_depth)
        except (GitError, RepoSyncError) as exc:
            queue.fail(job_id, self._clock(), str(exc))
            raise RepoSyncError(f"the sync failed: {exc}") from exc
        except BaseException:
            queue.fail(job_id, self._clock(), "the sync was interrupted")
            raise
        queue.complete(job_id, self._clock())
        queue.set_next_due(target.connection_id, stream, self._clock() + self._every)
        return record
