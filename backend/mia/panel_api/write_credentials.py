# SPDX-License-Identifier: AGPL-3.0-only

"""The "Enable writes" step of an ad network connection (P9.05, D-13; docs/writes/approval-engine.md).

Reading and writing use separate credentials. A connection starts read-only: no write-scoped credential is
asked for or stored until the user completes this step on the connection's page. Every route needs a
session.

- ``PUT /api/connections/{id}/writes``: a pasted write credential (the same form as the read credential,
  filled with a token or key that has the write role: Meta ``ads_management``, the Apple Ads "API Read &
  Write" role). It is tested with the connector's smallest call first and sealed as the vault record
  ``connection_write.<id>`` only when the source accepts it; it is never shown again (U-08).
- A source that signs in with the user's own OAuth client (Google Ads, TikTok Ads) enables writes with a
  separate sign-in: ``POST /api/connections/{id}/oauth/start`` with ``purpose: "write"``
  (``mia.panel_api.user_oauth``); its token becomes the write record, never the read credential.
- ``DELETE /api/connections/{id}/writes``: disable writes; the write credential is deleted. Approved actions
  that were not sent yet then fail at execution with nothing sent. The step is
  ``mia.manage.connections.disable_writes``, shared with the MCP tool ``connection_writes_disable`` (P17.09).

Only the ad networks of the action catalog have the step. The read credential is never used for a write.
"""

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field

from mia.actions.catalog import PLATFORMS
from mia.connectors.base.card import CardConnector, readable_error
from mia.connectors.base.errors import ConnectorError, TransientError
from mia.connectors.base.spec import AuthType
from mia.manage.connections import SettingsRefusedError
from mia.manage.connections import disable_writes as manage_disable_writes
from mia.panel_api.auth import require_session
from mia.panel_api.connections import (
    ConnectionDetail,
    connection_detail,
    connector_specs,
    source_connectors,
    state_engine,
    vault_of,
)
from mia.panel_api.forms import validate_credential
from mia.state.connections import write_credential_record_id
from mia.state.projects import Connection, ProjectStore
from mia.vault import REDACTOR, Secret

__all__ = ["CALL_TIMEOUT_SECONDS", "router", "write_source"]

CALL_TIMEOUT_SECONDS = 60.0


class WritesEnable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, str] = Field(max_length=50)
    """The write credential's fields (the connector's credential form) with a write-scoped token or key."""


def write_source(request: Request, connection_id: str) -> Connection:
    """The connection, if it exists and its source has write actions (an ad network of the catalog)."""
    snapshot = ProjectStore(state_engine(request)).snapshot()
    found = next((c for c in snapshot.connections if c.connection_id == connection_id), None)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"connection {connection_id} does not exist")
    if found.source not in PLATFORMS:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{found.source} has no write actions")
    return found


router = APIRouter(prefix="/connections", tags=["connections"], dependencies=[Depends(require_session)])

ConnectionId = Annotated[str, Path(min_length=1, max_length=64)]


@router.put("/{connection_id}/writes", operation_id="enableConnectionWrites")
async def enable_writes(
    connection_id: ConnectionId, body: WritesEnable, request: Request
) -> ConnectionDetail:
    """Save a separate, tested write credential; until then the connection is read-only (D-13)."""
    connection = write_source(request, connection_id)
    spec = connector_specs(request).get(connection.source)
    if spec is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"the connector for {connection.source} has not shipped yet"
        )
    if (
        spec.auth.type is AuthType.OAUTH2_USER
        and not str(body.values.get("service_account_json") or "").strip()
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{spec.display_name} enables writes with a separate sign-in (oauth/start, purpose write)",
        )
    values = validate_credential(spec, body.values)
    for value in values.values():
        REDACTOR.register(value)  # each field (S-01)
    connector = source_connectors(request).get(connection.source)
    if isinstance(connector, CardConnector):
        try:
            await asyncio.wait_for(connector.test_connection(values), CALL_TIMEOUT_SECONDS)
        except TimeoutError:
            failure: ConnectorError | None = TransientError(
                f"no answer from {spec.display_name} within {int(CALL_TIMEOUT_SECONDS)} seconds"
            )
        except ConnectorError as exc:
            failure = exc
        else:
            failure = None
        if failure is not None:
            readable = readable_error(failure, spec)
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"the write credential was not saved: {REDACTOR.redact(readable.reason)}",
            )
    vault_of(request).put(
        write_credential_record_id(connection_id), Secret(json.dumps(values, sort_keys=True))
    )
    return connection_detail(request, connection_id)


@router.delete("/{connection_id}/writes", operation_id="disableConnectionWrites")
async def disable_writes(connection_id: ConnectionId, request: Request) -> ConnectionDetail:
    """Delete the write credential: the connection is read-only again and no approved action is sent."""
    write_source(request, connection_id)
    try:
        manage_disable_writes(state_engine(request), vault_of(request), connection_id)
    except SettingsRefusedError as exc:  # pragma: no cover - write_source refused it first
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return connection_detail(request, connection_id)
