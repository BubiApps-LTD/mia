# SPDX-License-Identifier: AGPL-3.0-only

"""A project's repositories, shared by the panel and MCP (P17.14, R-MCP, docs/integrations/github.md).

``readable_repos`` is the body of ``GET /api/github/connections/{id}/repos`` (``listGitHubRepos``), shared
with the MCP tool ``github_repos_list``: the repositories the connection's token can read on GitHub, each with
the projects it is bound to. ``visible`` limits those projects to a restricted token's set (U-09).

``add_repo``, ``update_repo`` and ``remove_repo`` are the bodies of ``POST /api/projects/{id}/repos``
(``addProjectRepo``), ``PATCH /api/projects/{id}/repos/{owner}/{name}`` (``updateProjectRepo``) and ``DELETE
.../repos/{owner}/{name}`` (``removeProjectRepo``), shared with ``project_repo_add``, ``project_repo_update``
and ``project_repo_remove``. ``add_repo`` looks the repository up on GitHub through the connection for its
canonical name and default branch; malformed monorepo ``paths`` are refused before GitHub is asked.
``project_repos`` is ``GET /api/projects/{id}/repos`` (``listProjectRepos``).

Refusals are ``ProjectModelError`` (not found, conflict or invalid) with the text both surfaces show; a failed
GitHub call is ``GitHubCallError`` with the panel's readable, redacted sentence. The token is read from the
vault and registered with the redactor before every call (S-01); it is never returned (U-08). GitHub is
reached only through ``mia.connectors.github`` (T-07, U-05). Repository names come from GitHub and paths are
typed by people or agents: untrusted text (S-08). Reading a bound repository still applies the read deny
list (``mia.repos.read``, S-04): binding a repository never widens what can be read inside it.

**The read deny list (P17.15, S-04):** ``read_deny_view`` is ``GET /api/github/read-deny``
(``getRepoReadDeny``) and ``repo_read_deny_get``; ``replace_read_deny`` is ``PUT /api/github/read-deny``
(``setRepoReadDeny``, the human may also remove); ``add_read_deny`` is what ``repo_read_deny_set`` runs: it
only adds patterns, so an agent can tighten the list but never widen its own access. A malformed pattern is a
``SettingError`` with the text both surfaces show.
"""

import asyncio
import json
from collections.abc import Awaitable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC
from typing import Final

from sqlalchemy import Engine

from mia.connectors.base.errors import ConnectorError, TransientError
from mia.connectors.github import SOURCE, GitHubApi, readable
from mia.repos.read import DENY
from mia.state.connections import credential_record_id
from mia.state.projects import (
    Connection,
    ProjectConflictError,
    ProjectNotFoundError,
    ProjectSnapshot,
    ProjectStore,
    normalize_repo_paths,
)
from mia.state.settings import add_read_deny_patterns, read_deny, set_read_deny
from mia.vault import REDACTOR, Vault

__all__ = [
    "CALL_TIMEOUT_SECONDS",
    "BoundProject",
    "GitHubCallError",
    "ProjectRepoView",
    "ReadDenyView",
    "ReadableRepo",
    "add_read_deny",
    "add_repo",
    "connection_token",
    "github_call",
    "github_connection",
    "project_repos",
    "read_deny_view",
    "readable_repos",
    "remove_repo",
    "replace_read_deny",
    "update_repo",
]

CALL_TIMEOUT_SECONDS: Final = 60.0
TOKEN_FIELD: Final = "token"  # noqa: S105 - the vault record's field name, not a secret


class GitHubCallError(Exception):
    """A failed GitHub call, as the readable and redacted sentence the panel shows."""


@dataclass(frozen=True)
class BoundProject:
    project_id: str
    name: str


@dataclass(frozen=True)
class ReadableRepo:
    full_name: str
    default_branch: str
    private: bool
    archived: bool
    projects: tuple[BoundProject, ...]
    """The projects this repository is already bound to (only the visible ones)."""


@dataclass(frozen=True)
class ProjectRepoView:
    repo: str
    connection_id: str
    connection_name: str
    default_branch: str
    paths: tuple[str, ...]
    role: str
    created_at: str


async def github_call[T](awaitable: Awaitable[T]) -> T:
    """Await a GitHub call with the panel's time limit; a failure is ``GitHubCallError``."""
    try:
        return await asyncio.wait_for(awaitable, CALL_TIMEOUT_SECONDS)
    except TimeoutError:
        error: ConnectorError = TransientError(
            f"no answer from GitHub within {int(CALL_TIMEOUT_SECONDS)} seconds"
        )
    except ConnectorError as exc:
        error = exc
    raise GitHubCallError(REDACTOR.redact(readable(error)))


def github_connection(snapshot: ProjectSnapshot, connection_id: str) -> Connection:
    found = next(
        (c for c in snapshot.connections if c.connection_id == connection_id and c.source == SOURCE), None
    )
    if found is None:
        raise ProjectNotFoundError(f"GitHub connection {connection_id} does not exist")
    return found


def connection_token(vault: Vault, connection: Connection) -> str:
    """The connection's saved PAT, registered with the redactor (S-01); never returned to a caller (U-08)."""
    record = credential_record_id(connection.connection_id)
    if not vault.exists(record):
        raise ProjectConflictError("no token is saved for this connection; save one first")
    values = json.loads(vault.get(record).reveal())
    token = str(values.get(TOKEN_FIELD, "")) if isinstance(values, Mapping) else ""
    REDACTOR.register(token)
    return token


async def readable_repos(
    api: GitHubApi,
    store: ProjectStore,
    vault: Vault,
    connection_id: str,
    *,
    visible: Collection[str] | None = None,
) -> list[ReadableRepo]:
    """The repositories the connection's token can read, sorted by name, each with its bound projects.

    ``visible`` (a restricted token's projects) hides the bindings of every other project (U-09).
    """
    connection = github_connection(store.snapshot(), connection_id)
    found = await github_call(api.list_repos(connection_token(vault, connection)))
    snapshot = store.snapshot()
    names = {p.project_id: p.name for p in snapshot.projects}
    bound: dict[str, list[BoundProject]] = {}
    for r in snapshot.repos:
        if visible is not None and r.project_id not in visible:
            continue
        bound.setdefault(r.repo.lower(), []).append(
            BoundProject(project_id=r.project_id, name=names.get(r.project_id, r.project_id))
        )
    return [
        ReadableRepo(
            full_name=r.full_name,
            default_branch=r.default_branch,
            private=r.private,
            archived=r.archived,
            projects=tuple(bound.get(r.full_name.lower(), [])),
        )
        for r in found
    ]


def project_repos(snapshot: ProjectSnapshot, project_id: str) -> list[ProjectRepoView]:
    """The project's repositories in name order; an unknown project is ``ProjectNotFoundError``."""
    if snapshot.project(project_id) is None:
        raise ProjectNotFoundError(f"project {project_id} does not exist")
    names = {c.connection_id: c.display_name for c in snapshot.connections}
    return [
        ProjectRepoView(
            repo=r.repo,
            connection_id=r.connection_id,
            connection_name=names.get(r.connection_id, r.connection_id),
            default_branch=r.default_branch,
            paths=tuple(r.paths),
            role=r.role,
            created_at=r.created_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        for r in snapshot.repos
        if r.project_id == project_id
    ]


async def add_repo(
    api: GitHubApi,
    store: ProjectStore,
    vault: Vault,
    project_id: str,
    *,
    connection_id: str,
    repo: str,
    role: str,
    paths: Iterable[str] = (),
    within: Collection[str] | None = None,
) -> None:
    """Bind a repository the connection's token can read, looked up on GitHub for its canonical name.

    ``within``: a project-restricted caller's projects; the store checks them again when it saves the
    binding, after the GitHub call (``ProjectStore.bind_repo``)."""
    snapshot = store.snapshot()
    if snapshot.project(project_id) is None:
        raise ProjectNotFoundError(f"project {project_id} does not exist")
    connection = github_connection(snapshot, connection_id)
    wanted = list(paths)
    normalize_repo_paths(wanted)  # refuse a malformed path before asking GitHub
    found = await github_call(api.get_repo(connection_token(vault, connection), repo.strip()))
    store.bind_repo(
        project_id,
        connection.connection_id,
        found.full_name,
        default_branch=found.default_branch,
        role=role,
        paths=wanted,
        within=within,
    )


def update_repo(
    store: ProjectStore,
    project_id: str,
    repo: str,
    *,
    role: str | None = None,
    paths: Iterable[str] | None = None,
) -> None:
    """Change the repository's role or its monorepo paths (only those given)."""
    store.update_repo(project_id, repo, role=role, paths=paths)


def remove_repo(store: ProjectStore, project_id: str, repo: str) -> None:
    """Unbind the repository from the project, with the connection's ``repo`` part it bound."""
    store.unbind_repo(project_id, repo)


# --- the repo read deny list (P8.03, P17.15, S-04) ----------------------------------------------------------


@dataclass(frozen=True)
class ReadDenyView:
    """The deny list the repo tools apply: the built-in patterns and the owner's additions (sorted)."""

    built_in: tuple[str, ...]
    extra: tuple[str, ...]


def read_deny_view(engine: Engine) -> ReadDenyView:
    """``GET /api/github/read-deny`` (``getRepoReadDeny``) and ``repo_read_deny_get``."""
    return ReadDenyView(built_in=tuple(DENY), extra=tuple(read_deny(engine)))


def replace_read_deny(engine: Engine, extra: object) -> ReadDenyView:
    """``PUT /api/github/read-deny`` (``setRepoReadDeny``): the human's whole list of additions.

    Raises ``SettingError`` for a malformed pattern; nothing is stored then."""
    return ReadDenyView(built_in=tuple(DENY), extra=tuple(set_read_deny(engine, extra)))


def add_read_deny(engine: Engine, patterns: Iterable[str]) -> tuple[ReadDenyView, list[str]]:
    """Add ``patterns`` to the owner's additions, never removing one (``repo_read_deny_set``, tighten-only).

    Returns the list after the call and the normalized patterns that were not in it before. Raises
    ``SettingError`` for a malformed pattern or too many; nothing is stored then."""
    before, after = add_read_deny_patterns(engine, patterns)  # a concurrent addition is kept (S-04)
    known = set(before)
    return ReadDenyView(built_in=tuple(DENY), extra=tuple(after)), [p for p in after if p not in known]
