# SPDX-License-Identifier: AGPL-3.0-only

"""Removing a connection's write credential, shared by the panel and MCP (P17.09, D-13, R-MCP).

``delete_write_credential`` deletes the vault record ``connection_write.<id>``: it is the one step of the
panel's ``DELETE /api/connections/{id}/writes`` (``disableConnectionWrites``) and of "Disconnect"
(``mia.manage.connections.disconnect_connection``), which the MCP tools ``connection_writes_disable`` and
``connection_disconnect`` run too. It only reduces what can happen: the record is never read here, and an
approved action that was not sent yet then fails at execution with nothing sent. Saving a write credential
stays with the human on MIA's own page (``mia.panel_api.write_credentials``, P17.10).

The only other modules that name the record are the ones ``writes:guard`` lists
(``test_the_write_credential_is_named_only_by_its_owners``); nothing under ``mia.mcp`` does.
"""

from mia.state.connections import write_credential_record_id
from mia.vault import Vault

__all__ = ["delete_write_credential"]


def delete_write_credential(vault: Vault, connection_id: str) -> bool:
    """Delete the connection's write credential; ``True`` when one was saved. Repeating it changes nothing."""
    record = write_credential_record_id(connection_id)
    existed = vault.exists(record)
    vault.delete(record)
    return existed
