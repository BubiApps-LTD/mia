# SPDX-License-Identifier: AGPL-3.0-only

"""The single-use credential page an agent sends the human to (P16.11, ADR-0043, docs/panel/panel.md).

MCP ``connection_credential_link`` makes a ``credential`` link (``mia.state.human_links``) and asks the human
to open ``/connect/<link>``. The key is typed there, in the human's browser on the MIA origin, and never
passes through the agent or the LLM (U-08/S-01).

- ``GET /connect/{link_id}``: the page shell, public (``auth.PUBLIC_ROUTES``). It is the panel SPA's
  ``index.html`` (or a plain notice when the panel is not built) and carries nothing of the link: no form, no
  connection. The SPA shows the panel sign-in (password, plus TOTP when on) first when there is no session.
- ``GET /api/connect/{link_id}``: the form, behind ``require_session``: the connection, its project and the
  connector's credential fields from ``connector.yaml``. The link is checked (unused, unexpired, purpose
  ``credential``) and so is its binding (the connection is still bound to or owned by the link's project,
  U-09); it is not used up.
- ``POST /api/connect/{link_id}``: the submit, behind ``require_session`` with the CSRF header. The values are
  validated first (a refused form leaves the link usable), then the link is used up by a compare-and-set, the
  key is saved with ``mia.manage.connections.replace_credential`` (the code of ``PUT
  /api/connections/{id}/credential``) and tested with ``run_connection_test`` (the panel's Test, P16.04). The
  outcome (``saved_and_tested`` or ``saved_test_failed`` with the redacted reason) is recorded on the link for
  the agent's retry.

Every answer carries ``Cache-Control: no-store`` and ``Referrer-Policy: no-referrer``; no answer echoes a
value. An unknown, used, expired or unbound link is a 404 with one message, so the page never says which.
"""

from pathlib import Path
from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import Response as StarletteResponse

from mia.manage.connections import load_credential, replace_credential, run_connection_test
from mia.panel_api.auth import require_session
from mia.panel_api.connections import (
    connector_specs,
    panel_now,
    source_connectors,
    state_engine,
    vault_of,
)
from mia.panel_api.forms import CredentialField, credential_fields, validate_credential
from mia.state.connections import credential_record_id
from mia.state.human_links import HumanLink, HumanLinkStore
from mia.state.projects import Connection, ProjectNotFoundError, ProjectSnapshot, ProjectStore

__all__ = ["CONNECT_HEADERS", "router", "shell_router"]

CONNECT_HEADERS: Final = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_GONE: Final = "this link is unknown, used or expired; ask your agent for a new one"
_NOT_BUILT: Final = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>MIA</title></head><body>'
    "<p>The MIA panel is not built on this server, so this page cannot open. Enter the key in the MIA panel "
    "instead.</p></body></html>"
)

LinkId = Annotated[str, PathParam(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConnectForm(_Body):
    """What the page shows before the key is typed: never a saved value (U-08)."""

    connection_id: str
    display_name: str
    source: str
    source_name: str
    project_id: str
    project_name: str
    credential_set: bool
    """Whether a key is saved already (the new one replaces it)."""
    fields: list[CredentialField]
    expires_at: str


class ConnectSubmit(_Body):
    values: dict[str, str] = Field(max_length=32)


class ConnectOutcome(_Body):
    """What the human sees after the submit; the agent learns only ``outcome`` (and the reason)."""

    outcome: str
    """``saved_and_tested`` or ``saved_test_failed``."""
    status: str
    reason: str | None
    """Why the test failed, from the source (redacted)."""
    fix_url: str | None


# --- the public shell ------------------------------------------------------------------------------------

shell_router = APIRouter(tags=["connect"])


@shell_router.get("/connect/{link_id}", operation_id="connectPageShell", response_model=None)
async def connect_shell(link_id: LinkId, request: Request) -> StarletteResponse:
    """The page shell: the panel SPA, which signs the human in before it asks for the form."""
    del link_id  # the shell is the same for every link; the form comes from the session-guarded API
    folder = getattr(request.app.state, "panel_dir", None)
    index = Path(folder) / "index.html" if folder is not None else None
    if index is not None and index.is_file():
        return FileResponse(index, headers=CONNECT_HEADERS, media_type="text/html")
    return HTMLResponse(_NOT_BUILT, headers=CONNECT_HEADERS)


# --- the session-guarded form ----------------------------------------------------------------------------

router = APIRouter(prefix="/connect", tags=["connect"], dependencies=[Depends(require_session)])


def _bound(snapshot: ProjectSnapshot, link: HumanLink) -> Connection | None:
    """The link's connection while it is still bound to or owned by the link's project (U-09)."""
    project = link.project_id
    if project is None or link.subject is None or snapshot.project(project) is None:
        return None
    bound = {b.connection_id for b in snapshot.bindings if b.project_id == project}
    bound |= {c.connection_id for c in snapshot.connections if c.owner_project_id == project}
    return next(
        (c for c in snapshot.connections if c.connection_id == link.subject and c.connection_id in bound),
        None,
    )


def _open(request: Request, link_id: str) -> tuple[HumanLink, Connection, ProjectSnapshot]:
    link = HumanLinkStore(state_engine(request)).live(link_id, purpose="credential", now=panel_now(request))
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    snapshot = ProjectStore(state_engine(request)).snapshot()
    connection = _bound(snapshot, link)
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    return link, connection, snapshot


@router.get("/{link_id}", operation_id="getConnectForm")
async def connect_form(link_id: LinkId, request: Request, response: Response) -> ConnectForm:
    """The connection and its credential form; the link is checked, not used up."""
    response.headers.update(CONNECT_HEADERS)
    link, connection, snapshot = _open(request, link_id)
    spec = connector_specs(request).get(connection.source)
    if spec is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"the connector for {connection.source} has not shipped"
        )
    project = snapshot.project(link.project_id or "")
    return ConnectForm(
        connection_id=connection.connection_id,
        display_name=connection.display_name,
        source=connection.source,
        source_name=spec.display_name,
        project_id=link.project_id or "",
        project_name=project.name if project is not None else "",
        credential_set=vault_of(request).exists(credential_record_id(connection.connection_id)),
        fields=credential_fields(spec),
        expires_at=link.expires_at,
    )


@router.post("/{link_id}", operation_id="submitConnectForm")
async def connect_submit(
    link_id: LinkId, body: ConnectSubmit, request: Request, response: Response
) -> ConnectOutcome:
    """Save the typed key once and test it; the link is used up and its outcome kept for the agent."""
    response.headers.update(CONNECT_HEADERS)
    _, connection, _ = _open(request, link_id)
    spec = connector_specs(request).get(connection.source)
    if spec is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"the connector for {connection.source} has not shipped"
        )
    values = validate_credential(spec, body.values)  # a 422 names fields, never values, and keeps the link
    engine = state_engine(request)
    links = HumanLinkStore(engine)
    if links.consume(link_id, purpose="credential", now=panel_now(request)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)  # used in between: single use
    vault = vault_of(request)
    try:
        replace_credential(engine, vault, connection.connection_id, values)
    except ProjectNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE) from None
    connector = source_connectors(request).get(connection.source)
    credential = load_credential(vault, connection.connection_id)  # registers each value with the redactor
    saved = next(
        c for c in ProjectStore(engine).snapshot().connections if c.connection_id == connection.connection_id
    )
    if connector is None or credential is None:
        reason = f"MIA cannot test {spec.display_name} in this build"
        links.record_outcome(link_id, "saved_test_failed", reason=reason)
        return ConnectOutcome(outcome="saved_test_failed", status=saved.status, reason=reason, fix_url=None)
    outcome = await run_connection_test(
        engine,
        connector,
        saved,
        credential,
        pulls_connectors=getattr(request.app.state, "pulls_connectors", False) is True,
        now=panel_now(request),
        recovery=getattr(request.app.state, "auth_recovery", None),
    )
    error = outcome.error
    if error is None:
        links.record_outcome(link_id, "saved_and_tested")
        return ConnectOutcome(outcome="saved_and_tested", status=outcome.status, reason=None, fix_url=None)
    reason = f"{error.kind}: {error.reason}"
    links.record_outcome(link_id, "saved_test_failed", reason=reason)
    return ConnectOutcome(
        outcome="saved_test_failed", status=outcome.status, reason=reason, fix_url=error.fix_url
    )
