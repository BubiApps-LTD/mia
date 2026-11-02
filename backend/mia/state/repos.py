# SPDX-License-Identifier: AGPL-3.0-only

"""What repo sync (P8.02) keeps in ``state.sqlite`` (``repo_syncs``).

One row per local shallow clone, keyed by the canonical ``owner/name``: projects that bind the same
repository share one clone. ``log_depth`` is how many commits of the default branch the clone keeps for
``repo_log`` (default 500, 1 = the tip only); the other columns are the outcome of the last sync. The error
text comes from git (redacted by the caller) and is untrusted data (S-08).
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Engine, delete, select
from sqlalchemy.dialects.sqlite import insert as upsert

from mia.state.schema import repo_syncs

__all__ = ["DEFAULT_LOG_DEPTH", "MAX_LOG_DEPTH", "RepoSyncRecord", "RepoSyncStore", "check_log_depth"]

DEFAULT_LOG_DEPTH: Final = 500
MAX_LOG_DEPTH: Final = 10_000
ERROR_MAX: Final = 2_000


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class RepoSyncRecord:
    repo: str
    log_depth: int
    status: str  # never / ok / failed
    connection_id: str | None
    branch: str | None
    head_commit: str | None
    commits: int | None
    synced_at: str | None
    attempted_at: str | None
    error: str | None


def check_log_depth(depth: int) -> int:
    if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= MAX_LOG_DEPTH:
        raise ValueError(f"log_depth must be a whole number from 1 to {MAX_LOG_DEPTH}")
    return depth


class RepoSyncStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, repo: str) -> RepoSyncRecord | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(repo_syncs).where(repo_syncs.c.repo == repo)).first()
        return None if row is None else RepoSyncRecord(**row._mapping)

    def all(self) -> list[RepoSyncRecord]:
        with self._engine.connect() as conn:
            rows = conn.execute(select(repo_syncs).order_by(repo_syncs.c.repo)).all()
        return [RepoSyncRecord(**r._mapping) for r in rows]

    def log_depth(self, repo: str) -> int:
        found = self.get(repo)
        return DEFAULT_LOG_DEPTH if found is None else int(found.log_depth)

    def set_log_depth(self, repo: str, depth: int) -> None:
        depth = check_log_depth(depth)
        stmt = upsert(repo_syncs).values(repo=repo, log_depth=depth)
        with self._engine.begin() as conn:
            conn.execute(stmt.on_conflict_do_update(index_elements=["repo"], set_={"log_depth": depth}))

    def _write(self, repo: str, values: dict[str, object]) -> None:
        stmt = upsert(repo_syncs).values(repo=repo, **values)
        with self._engine.begin() as conn:
            conn.execute(stmt.on_conflict_do_update(index_elements=["repo"], set_=values))

    def record_success(
        self,
        repo: str,
        *,
        connection_id: str,
        branch: str,
        head_commit: str,
        commits: int,
        now: datetime,
    ) -> None:
        when = _iso(now)
        self._write(
            repo,
            {
                "status": "ok",
                "connection_id": connection_id,
                "branch": branch,
                "head_commit": head_commit,
                "commits": commits,
                "synced_at": when,
                "attempted_at": when,
                "error": None,
            },
        )

    def record_failure(self, repo: str, *, connection_id: str, error: str, now: datetime) -> None:
        """A failed sync keeps the last good clone and its commit; only the status and error change."""
        self._write(
            repo,
            {
                "status": "failed",
                "connection_id": connection_id,
                "attempted_at": _iso(now),
                "error": error[:ERROR_MAX],
            },
        )

    def forget(self, repo: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(delete(repo_syncs).where(repo_syncs.c.repo == repo))
