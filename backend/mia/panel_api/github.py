# SPDX-License-Identifier: AGPL-3.0-only

"""GitHub connection and project ↔ repo binding (P8.01, docs/integrations/github.md). Every route needs a
session.

- ``GET /api/github/connections``: the GitHub connections (fine-grained PATs) with their expiry; never the
  token (U-08).
- ``POST /api/github/connections``: test a token against GitHub, then save it as an account-level connection.
  A fine-grained PAT reaches one owner or organization; several organizations take several connections.
- ``PUT /api/github/connections/{id}/token``: replace an expiring token; the new one is tested first.
  An agent's ``connection_create(source=github)`` makes the connection without a token, and the human pastes
  it on MIA's single-use page (``mia.panel_api.connect_page``), which tests it with ``tested_token`` and saves
  it like this renewal (P17.04, ADR-0043); later renewals go through the same page.
- ``GET /api/github/connections/{id}/repos``: the repositories the token can read, each with the projects it
  is bound to.
- ``GET /api/projects/{id}/repos``: the project's repositories.
- ``POST /api/projects/{id}/repos``: bind a repository (looked up on GitHub through the connection for its
  canonical name and default branch) with its role and monorepo ``paths``.
- ``PATCH /api/projects/{id}/repos/{owner}/{name}``: change the role or the paths.
- ``DELETE /api/projects/{id}/repos/{owner}/{name}``: unbind it.
- ``GET /api/github/read-deny``: the built-in repo read deny list and the owner's additions (P8.03, S-04).
- ``PUT /api/github/read-deny``: replace the owner's additions; the built-in list cannot be shortened.

The setup wizard's step 7 uses these same routes (skippable). GitHub is reached only through
``mia.connectors.github`` (T-07, U-05); the token is registered with the redactor before every call (S-01).
"""

import asyncio
import json
import secrets
from collections.abc import Awaitable, Mapping
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.connectors.base.errors import ConnectorError, TransientError
from mia.connectors.github import SOURCE, GitHubApi, TokenCheck, readable
from mia.panel_api.auth import require_session
from mia.panel_api.connections import state_engine, vault_of
from mia.repos.read import DENY
from mia.state.connections import credential_record_id
from mia.state.projects import (
    Connection,
    ProjectConflictError,
    ProjectModelError,
    ProjectNotFoundError,
    ProjectRepo,
    ProjectStore,
    normalize_repo_paths,
)
from mia.state.settings import SettingError, read_deny, set_read_deny
from mia.vault import REDACTOR, Secret

__all__ = ["router", "seal_token", "tested_token"]

CALL_TIMEOUT_SECONDS = 60.0
_TOKEN_FIELD = "token"  # noqa: S105 - the vault record's field name, not a secret


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GitHubConnectionInfo(_Body):
    """A GitHub connection without its token (U-08)."""

    connection_id: str
    display_name: str
    status: str
    expires_at: str | None
    """When GitHub stops accepting the token (ISO 8601 UTC); ``None`` when it has no expiry."""
    credential_set: bool


class GitHubConnect(_Body):
    token: str = Field(min_length=1, max_length=300)
    display_name: str | None = Field(default=None, max_length=200)
    """Defaults to ``GitHub (<user>)``."""


class GitHubTokenRenew(_Body):
    token: str = Field(min_length=1, max_length=300)


class GitHubRepoProject(_Body):
    project_id: str
    name: str


class GitHubRepoInfo(_Body):
    full_name: str
    default_branch: str
    private: bool
    archived: bool
    projects: list[GitHubRepoProject]
    """The projects this repository is already bound to."""


class ProjectRepoInfo(_Body):
    repo: str
    connection_id: str
    connection_name: str
    default_branch: str
    paths: list[str]
    role: Literal["app", "backend", "shared"]
    created_at: str


class ProjectRepoCreate(_Body):
    connection_id: str = Field(min_length=1, max_length=64)
    repo: str = Field(min_length=3, max_length=200)
    """``owner/name``."""
    role: Literal["app", "backend", "shared"]
    paths: list[str] = Field(default_factory=list, max_length=50)
    """Monorepo subpaths of the project; empty for the whole repository."""


class ProjectRepoUpdate(_Body):
    role: Literal["app", "backend", "shared"] | None = None
    paths: list[str] | None = Field(default=None, max_length=50)


# --- helpers ---------------------------------------------------------------------------------------------


def _api(request: Request) -> GitHubApi:
    configured = getattr(request.app.state, "github_api", None)
    return configured if isinstance(configured, GitHubApi) else GitHubApi()


def _store(request: Request) -> ProjectStore:
    engine: Engine = state_engine(request)
    return ProjectStore(engine)


def _refused(exc: ProjectModelError) -> HTTPException:
    if isinstance(exc, ProjectNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    if isinstance(exc, ProjectConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


def _github_failure(error: ConnectorError) -> HTTPException:
    """A failed GitHub call as the panel shows it: 422 with the readable, redacted reason."""
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, REDACTOR.redact(readable(error)))


async def _github[T](awaitable: Awaitable[T]) -> T:
    try:
        return await asyncio.wait_for(awaitable, CALL_TIMEOUT_SECONDS)
    except TimeoutError:
        raise _github_failure(
            TransientError(f"no answer from GitHub within {int(CALL_TIMEOUT_SECONDS)} seconds")
        ) from None
    except ConnectorError as exc:
        raise _github_failure(exc) from None


async def tested_token(request: Request, token: str) -> TokenCheck:
    """Prove a pasted PAT on GitHub (registered with the redactor first); a refusal is the panel's 422 with
    the readable, redacted reason. Shared by the routes below and the single-use page (P17.04)."""
    REDACTOR.register(token)
    return await _github(_api(request).check_token(token))


def seal_token(request: Request, connection_id: str, token: str) -> None:
    """Seal a tested PAT as the connection's credential (never shown again, U-08)."""
    _seal(request, connection_id, token)


def _github_connection(store: ProjectStore, connection_id: str) -> Connection:
    found = next(
        (c for c in store.snapshot().connections if c.connection_id == connection_id and c.source == SOURCE),
        None,
    )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"GitHub connection {connection_id} does not exist")
    return found


def _token(request: Request, connection: Connection) -> str:
    vault = vault_of(request)
    record = credential_record_id(connection.connection_id)
    if not vault.exists(record):
        raise HTTPException(status.HTTP_409_CONFLICT, "no token is saved for this connection; save one first")
    values = json.loads(vault.get(record).reveal())
    token = str(values.get(_TOKEN_FIELD, "")) if isinstance(values, Mapping) else ""
    REDACTOR.register(token)
    return token


def _seal(request: Request, connection_id: str, token: str) -> None:
    vault_of(request).put(credential_record_id(connection_id), Secret(json.dumps({_TOKEN_FIELD: token})))


def _iso(moment: datetime | None) -> str | None:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if moment is not None else None


def _connection_info(request: Request, c: Connection) -> GitHubConnectionInfo:
    return GitHubConnectionInfo(
        connection_id=c.connection_id,
        display_name=c.display_name,
        status=c.status,
        expires_at=_iso(c.expires_at),
        credential_set=vault_of(request).exists(credential_record_id(c.connection_id)),
    )


def _repo_info(r: ProjectRepo, names: Mapping[str, str]) -> ProjectRepoInfo:
    return ProjectRepoInfo(
        repo=r.repo,
        connection_id=r.connection_id,
        connection_name=names.get(r.connection_id, r.connection_id),
        default_branch=r.default_branch,
        paths=list(r.paths),
        role=r.role,  # type: ignore[arg-type]  # the store admits only REPO_ROLES
        created_at=r.created_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _project_repos(store: ProjectStore, project_id: str) -> list[ProjectRepoInfo]:
    snapshot = store.snapshot()
    if snapshot.project(project_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"project {project_id} does not exist")
    names = {c.connection_id: c.display_name for c in snapshot.connections}
    return [_repo_info(r, names) for r in snapshot.repos if r.project_id == project_id]


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(tags=["github"], dependencies=[Depends(require_session)])

ConnectionId = Annotated[str, Path(min_length=1, max_length=64)]
ProjectId = Annotated[str, Path(min_length=1, max_length=64)]
Owner = Annotated[str, Path(min_length=1, max_length=39)]
RepoName = Annotated[str, Path(min_length=1, max_length=100)]


@router.get("/github/connections", operation_id="listGitHubConnections")
async def list_github_connections(request: Request) -> list[GitHubConnectionInfo]:
    """Every GitHub connection with its token's expiry, in connection id order."""
    snapshot = _store(request).snapshot()
    return [_connection_info(request, c) for c in snapshot.connections if c.source == SOURCE]


@router.post(
    "/github/connections", operation_id="createGitHubConnection", status_code=status.HTTP_201_CREATED
)
async def create_github_connection(body: GitHubConnect, request: Request) -> GitHubConnectionInfo:
    """Test the token on GitHub, then save it (sealed in the vault, never shown again)."""
    token = body.token.strip()
    check = await tested_token(request, token)
    store = _store(request)
    connection_id = f"github-{secrets.token_hex(4)}"
    name = (body.display_name or "").strip() or f"GitHub ({check.login})"
    try:
        store.add_connection(
            connection_id,
            source=SOURCE,
            level="account",
            display_name=name,
            status="active",
            expires_at=check.expires_at,
        )
    except ProjectModelError as exc:
        raise _refused(exc) from None
    _seal(request, connection_id, token)
    return _connection_info(request, _github_connection(store, connection_id))


@router.put("/github/connections/{connection_id}/token", operation_id="renewGitHubToken")
async def renew_github_token(
    connection_id: ConnectionId, body: GitHubTokenRenew, request: Request
) -> GitHubConnectionInfo:
    """Replace the connection's token with a tested new one; its expiry follows the new token."""
    store = _store(request)
    _github_connection(store, connection_id)
    token = body.token.strip()
    check = await tested_token(request, token)
    store.renew_connection(connection_id, status="active", expires_at=check.expires_at)
    _seal(request, connection_id, token)
    return _connection_info(request, _github_connection(store, connection_id))


@router.get("/github/connections/{connection_id}/repos", operation_id="listGitHubRepos")
async def list_github_repos(connection_id: ConnectionId, request: Request) -> list[GitHubRepoInfo]:
    """The repositories the connection's token can read, each with the projects it is bound to."""
    store = _store(request)
    connection = _github_connection(store, connection_id)
    found = await _github(_api(request).list_repos(_token(request, connection)))
    snapshot = store.snapshot()
    names = {p.project_id: p.name for p in snapshot.projects}
    bound: dict[str, list[GitHubRepoProject]] = {}
    for r in snapshot.repos:
        bound.setdefault(r.repo.lower(), []).append(
            GitHubRepoProject(project_id=r.project_id, name=names.get(r.project_id, r.project_id))
        )
    return [
        GitHubRepoInfo(
            full_name=r.full_name,
            default_branch=r.default_branch,
            private=r.private,
            archived=r.archived,
            projects=bound.get(r.full_name.lower(), []),
        )
        for r in found
    ]


@router.get("/projects/{project_id}/repos", operation_id="listProjectRepos")
async def list_project_repos(project_id: ProjectId, request: Request) -> list[ProjectRepoInfo]:
    """The project's repositories, in name order."""
    return _project_repos(_store(request), project_id)


@router.post(
    "/projects/{project_id}/repos", operation_id="addProjectRepo", status_code=status.HTTP_201_CREATED
)
async def add_project_repo(
    project_id: ProjectId, body: ProjectRepoCreate, request: Request
) -> list[ProjectRepoInfo]:
    """Bind a repository the connection's token can read, with its role and monorepo paths."""
    store = _store(request)
    if store.snapshot().project(project_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"project {project_id} does not exist")
    connection = _github_connection(store, body.connection_id)
    try:  # refuse a malformed path before asking GitHub
        normalize_repo_paths(body.paths)
    except ProjectModelError as exc:
        raise _refused(exc) from None
    found = await _github(_api(request).get_repo(_token(request, connection), body.repo.strip()))
    try:
        store.bind_repo(
            project_id,
            connection.connection_id,
            found.full_name,
            default_branch=found.default_branch,
            role=body.role,
            paths=body.paths,
        )
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _project_repos(store, project_id)


@router.patch("/projects/{project_id}/repos/{owner}/{name}", operation_id="updateProjectRepo")
async def update_project_repo(
    project_id: ProjectId, owner: Owner, name: RepoName, body: ProjectRepoUpdate, request: Request
) -> list[ProjectRepoInfo]:
    """Change the repository's role or its monorepo paths."""
    store = _store(request)
    try:
        store.update_repo(project_id, f"{owner}/{name}", role=body.role, paths=body.paths)
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _project_repos(store, project_id)


@router.delete("/projects/{project_id}/repos/{owner}/{name}", operation_id="removeProjectRepo")
async def remove_project_repo(
    project_id: ProjectId, owner: Owner, name: RepoName, request: Request
) -> list[ProjectRepoInfo]:
    """Unbind the repository from the project."""
    store = _store(request)
    try:
        store.unbind_repo(project_id, f"{owner}/{name}")
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _project_repos(store, project_id)


# --- repo read deny list (P8.03, S-04) ----------------------------------------------------------------------


class ReadDenyInfo(_Body):
    built_in: list[str] = Field(description="Always denied: environment files, keys, certificates.")
    extra: list[str] = Field(description="The owner's additions (a name glob, or a path glob with '/').")


class ReadDenyUpdate(_Body):
    extra: list[Annotated[str, Field(max_length=200)]] = Field(max_length=100)


@router.get("/github/read-deny", operation_id="getRepoReadDeny")
async def get_repo_read_deny(request: Request) -> ReadDenyInfo:
    """The repo read deny list the repo tools apply: built-in patterns plus the owner's additions."""
    return ReadDenyInfo(built_in=list(DENY), extra=read_deny(state_engine(request)))


@router.put("/github/read-deny", operation_id="setRepoReadDeny")
async def set_repo_read_deny(body: ReadDenyUpdate, request: Request) -> ReadDenyInfo:
    """Replace the owner's additions to the deny list (the built-in list stays)."""
    engine = state_engine(request)
    try:
        extra = set_read_deny(engine, body.extra)
    except SettingError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return ReadDenyInfo(built_in=list(DENY), extra=extra)
