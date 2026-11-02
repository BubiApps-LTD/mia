# SPDX-License-Identifier: AGPL-3.0-only

"""Repo reading (ADR-0019, docs/integrations/github.md): local shallow clones of the repositories bound to
projects (P8.02 sync) and, from P8.03, the read tools over them. Critical path: .claude/rules/repos.md."""

from mia.repos.git import GitAuthError, GitError, GitRemoteRejectedError, GitRunner, github_remote
from mia.repos.sync import REPO_BUCKET, SYNC_EVERY, RepoSync, RepoSyncError, RepoTarget, stream_of

__all__ = [
    "REPO_BUCKET",
    "SYNC_EVERY",
    "GitAuthError",
    "GitError",
    "GitRemoteRejectedError",
    "GitRunner",
    "RepoSync",
    "RepoSyncError",
    "RepoTarget",
    "github_remote",
    "stream_of",
]
