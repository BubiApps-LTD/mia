# SPDX-License-Identifier: AGPL-3.0-only

"""The warehouse publish state as the panel shows it (P11.50); the logic is ``mia.manage.publish`` (shared
with MCP, P17.03). The error text is shown only to the signed-in owner, never to an agent (U-09)."""

from fastapi import Request

from mia.manage.publish import Published, WarehousePublish, published_of, warehouse_publish

__all__ = ["Published", "WarehousePublish", "published_view", "warehouse_publish"]


def published_view(request: Request) -> Published:
    """The published generation's number, time, per-source days and accounts; empty before one."""
    return published_of(getattr(request.app.state, "read_service", None))
