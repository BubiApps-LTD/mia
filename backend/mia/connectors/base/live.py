# SPDX-License-Identifier: AGPL-3.0-only

"""``live_get`` (docs/connectors/framework.md): the shared result and error of a live entity read.

An ad network connector's ``async live_get(entity) -> LiveEntity`` reads one entity's current state from
the source API with the fields the write actions touch. The approval engine reads it when an action is
proposed and again right before it is executed (staleness check); ``read_back`` compares with it after a
write. An entity outside the connection is ``EntityNotFoundError``.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any


class EntityNotFoundError(LookupError):
    """The entity is not one of the connection's account (or does not exist)."""


@dataclass(frozen=True, slots=True)
class LiveEntity:
    """The live state of one entity: ``fields`` are the source's values at ``read_at`` (UTC)."""

    entity: str
    fields: Mapping[str, Any]
    read_at: datetime
