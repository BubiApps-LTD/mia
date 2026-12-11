# SPDX-License-Identifier: AGPL-3.0-only

"""Irreversible CLI jobs an agent may start but only the human confirms (P16.22, docs/mcp/server.md).

An operation that loses data for good and has no panel screen (erasure, version-drop compaction) is asked
for by an MCP tool through ``mia.mcp.elicit.need_human_confirm`` and runs only from MIA's single-use confirm
page (``mia.panel_api.confirm_page``), behind the panel session and a re-authentication.

- ``CONFIRMED_OPERATIONS`` maps an operation name to its writer job; only names in it are accepted, by the
  helper and by the page. The tools that fill it come with P17.29 (``lake_compact``) and P17.30
  (``person_purge``).
- ``seal_request`` keeps what the human will decide on (operation, summary, payload) sealed in the vault
  under the link's record (``human_link.<hash>``, swept with the link), so a payload such as a user key never
  sits in clear in ``state.sqlite`` (U-08/S-01). The link stores only its digest (``request_digest``).
- ``open_request`` reads it back on the page; ``None`` when it is missing or no longer matches the link's
  digest (a changed payload is refused, never run). The page gets ``ConfirmedOperation.view`` of the
  payload, never a field the operation keeps server-side (P17 review: ``person_purge`` shows only the key's
  hash prefix).
- ``run_confirmed`` runs the job in the writer process (T-01), one confirmed job at a time.
"""

import hashlib
import json
import threading
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Engine

from mia.state.human_links import sealed_record_id
from mia.vault import Vault, VaultError

__all__ = [
    "CONFIRMED_OPERATIONS",
    "MAX_REQUEST_BYTES",
    "ConfirmRequest",
    "ConfirmRun",
    "ConfirmedOperation",
    "check_request",
    "open_request",
    "request_digest",
    "run_confirmed",
    "seal_request",
]

MAX_REQUEST_BYTES: Final = 4 * 1024
"""The sealed request (operation, summary, payload) stays small: it is shown in full on the page."""


@dataclass(frozen=True)
class ConfirmRun:
    """What a confirmed job gets: the confirmed payload and the writer's state."""

    payload: Mapping[str, Any]
    engine: Engine
    app_state: Any
    """The writer app's ``app.state`` (lake paths, vault), for jobs that need more than ``state.sqlite``."""
    now: datetime


@dataclass(frozen=True)
class ConfirmedOperation:
    name: str
    title: str
    """What the page says the job does, written by MIA (trusted)."""
    cli: str
    """The CLI command that does the same, for a client that cannot open MIA's page."""
    run: Callable[[ConfirmRun], None]
    """The writer job; an exception is the ``failed`` outcome with its redacted reason."""
    shown: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None
    """What the page gets of the payload; ``None`` shows it whole. An operation whose payload holds what
    must never reach a browser (``person_purge``'s user key, U-08) shows a stand-in such as its hash
    prefix; the job still gets the sealed payload, which stays server-side."""

    def view(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """The payload as the confirm page shows it."""
        return dict(payload) if self.shown is None else self.shown(payload)


CONFIRMED_OPERATIONS: Final[MutableMapping[str, ConfirmedOperation]] = {}


@dataclass(frozen=True)
class ConfirmRequest:
    operation: str
    summary: str
    """Written by the tool from the agent's arguments: untrusted on the page (S-08)."""
    payload: Mapping[str, Any]
    """The job's arguments as the agent gave them: untrusted on the page (S-08)."""


def _canonical(operation: str, summary: str, payload: Mapping[str, Any]) -> str:
    return json.dumps(
        {"operation": operation, "summary": summary, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def request_digest(operation: str, summary: str, payload: Mapping[str, Any]) -> str:
    """The hex SHA-256 of the canonical request: what the human sees is what was asked."""
    return hashlib.sha256(_canonical(operation, summary, payload).encode()).hexdigest()


def seal_request(
    vault: Vault, link_hash: str, operation: str, summary: str, payload: Mapping[str, Any]
) -> None:
    """Seal the request under the link's vault record."""
    vault.put(sealed_record_id(link_hash), _canonical(operation, summary, payload))


def check_request(operation: str, summary: str, payload: Mapping[str, Any]) -> str:
    """Validate a request before a link is made; returns its digest."""
    if operation not in CONFIRMED_OPERATIONS:
        raise ValueError(f"{operation!r} is not a confirmed operation")
    if not summary.strip():
        raise ValueError("a confirm needs a summary the human can read")
    text = _canonical(operation, summary, payload)  # raises TypeError for a value JSON cannot hold
    if len(text.encode()) > MAX_REQUEST_BYTES:
        raise ValueError("a confirm request is at most 4 KiB")
    return request_digest(operation, summary, payload)


def open_request(vault: Vault, link_hash: str, digest: str | None) -> ConfirmRequest | None:
    """The sealed request while it still matches ``digest``; ``None`` when missing, unreadable or changed."""
    record = sealed_record_id(link_hash)
    if digest is None or not vault.exists(record):
        return None
    try:
        data = json.loads(vault.get(record).reveal())
    except (VaultError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("payload"), dict):
        return None
    operation, summary, payload = data.get("operation"), data.get("summary"), data["payload"]
    if not isinstance(operation, str) or not isinstance(summary, str):
        return None
    if request_digest(operation, summary, payload) != digest:
        return None
    return ConfirmRequest(operation=operation, summary=summary, payload=payload)


_WRITER_JOBS: Final = threading.Lock()


def run_confirmed(operation: ConfirmedOperation, run: ConfirmRun) -> None:
    """Run one confirmed job in the writer process (T-01), never two at once."""
    with _WRITER_JOBS:
        operation.run(run)
