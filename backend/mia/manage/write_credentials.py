# SPDX-License-Identifier: AGPL-3.0-only

"""A connection's write credential, shared by the panel, MIA's credential page and MCP (P17.09-P17.10, D-13).

Reading and writing use separate credentials; the write credential is the vault record
``connection_write.<id>``, and the read credential is never touched here.

- ``write_key_refusal`` says why a connection has no write-key form (not an ad network of the action catalog,
  or a source that enables writes with a separate OAuth sign-in), or ``None``.
- ``check_write_credential`` tests a typed write credential with the connector's smallest call and raises
  ``WriteCredentialRefusedError`` (redacted, readable reason) when the source refuses it; nothing is saved.
- ``store_write_credential`` seals the tested values as the write record. The callers are the panel's
  ``PUT /api/connections/{id}/writes`` (``enableConnectionWrites``) and the single-use credential page
  ``mia.panel_api.connect_page`` that ``connection_credential_link(purpose="write")`` sends the human to
  (P17.10): the key is typed by the human on a MIA page and never passes through MCP.
- ``delete_write_credential`` deletes the record: the one step of ``DELETE /api/connections/{id}/writes``
  (``disableConnectionWrites``) and of "Disconnect", which the MCP tools ``connection_writes_disable`` and
  ``connection_disconnect`` run too (P17.09). It only reduces what can happen; an approved action that was
  not sent yet then fails at execution with nothing sent.

The only other modules that name the record are the ones ``writes:guard`` lists
(``test_the_write_credential_is_named_only_by_its_owners``); nothing under ``mia.mcp`` does.
"""

import asyncio
import json
from collections.abc import Mapping
from typing import Final

from mia.actions.catalog import PLATFORMS
from mia.connectors.base.card import CardConnector, readable_error
from mia.connectors.base.errors import ConnectorError, TransientError
from mia.connectors.base.spec import AuthType, ConnectorSpec
from mia.state.connections import write_credential_record_id
from mia.vault import REDACTOR, Secret, Vault

__all__ = [
    "CALL_TIMEOUT_SECONDS",
    "WriteCredentialRefusedError",
    "check_write_credential",
    "delete_write_credential",
    "store_write_credential",
    "write_key_refusal",
]

CALL_TIMEOUT_SECONDS: Final = 60.0


class WriteCredentialRefusedError(Exception):
    """The source refused the typed write credential; the message is readable and redacted."""


def write_key_refusal(source: str, spec: ConnectorSpec | None) -> str | None:
    """Why ``source`` has no write-key form, or ``None`` when its write key is typed like its read key."""
    if source not in PLATFORMS:
        return f"{source} has no write actions"
    if spec is None:
        return f"the connector for {source} has not shipped yet"
    if spec.auth.type is AuthType.OAUTH2_USER:
        return f"{spec.display_name} enables writes with a separate sign-in on the connection's panel page"
    return None


async def check_write_credential(connector: object, spec: ConnectorSpec, values: Mapping[str, str]) -> None:
    """Test the write credential with the connector's smallest call; raise when the source refuses it."""
    for value in values.values():
        REDACTOR.register(value)  # each field (S-01)
    if not isinstance(connector, CardConnector):
        return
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
        raise WriteCredentialRefusedError(
            f"the write credential was not saved: {REDACTOR.redact(readable.reason)}"
        )


def store_write_credential(vault: Vault, connection_id: str, values: Mapping[str, str]) -> None:
    """Seal the tested write credential as the connection's write record; the read credential stays."""
    vault.put(write_credential_record_id(connection_id), Secret(json.dumps(dict(values), sort_keys=True)))


def delete_write_credential(vault: Vault, connection_id: str) -> bool:
    """Delete the connection's write credential; ``True`` when one was saved. Repeating it changes nothing."""
    record = write_credential_record_id(connection_id)
    existed = vault.exists(record)
    vault.delete(record)
    return existed
