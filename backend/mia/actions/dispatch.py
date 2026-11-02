# SPDX-License-Identifier: AGPL-3.0-only

"""What the write executor sends and how a platform answers (P9.03, docs/writes/approval-engine.md).

A :class:`Dispatcher` is the connector side of one approved action: it sends the change to the ad platform
(with ``idempotency_key`` where the provider supports one) and returns once the platform accepted it. The
platform write tasks (P9.06-P9.09) provide one per platform; only ``mia.actions.executor`` calls it.

How the answer maps to the action's status:

- the call returns: the platform accepted the request; the read-back decides ``applied`` /
  ``partially_applied`` / ``failed``;
- :class:`DispatchRejectedError`: the platform refused the request and changed nothing (a validation error);
  ``failed``;
- :class:`ManualRequiredError`: the platform does not allow this change over its API; ``manual_required``;
- anything else (timeout, lost connection, a server error after the request was sent): the outcome is not
  known; ``unknown`` until a live read reconciles it. Nothing is retried.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class DispatchRejectedError(RuntimeError):
    """The platform refused the request and applied nothing; the message is the platform's reason."""


class ManualRequiredError(RuntimeError):
    """The platform does not accept this change over its API; the user applies it in the platform UI."""


@dataclass(frozen=True)
class DispatchRequest:
    action_id: str
    connection_id: str
    source: str
    entity: str
    entity_kind: str
    action_type: str
    params: Mapping[str, Any]
    after: Mapping[str, Any]
    """The expected live values after the change."""
    idempotency_key: str


class Dispatcher(Protocol):
    async def __call__(self, request: DispatchRequest) -> None:
        """Send ``request`` to the platform; raise as described in the module docstring."""
        ...
