# SPDX-License-Identifier: AGPL-3.0-only

"""Panel REST API (P2.01): every panel endpoint lives under ``/api``; the SPA calls it through the TypeScript
client generated from this API's OpenAPI document (``panel/openapi.json`` -> ``src/api/schema.d.ts``)."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from mia import __version__

__all__ = ["API_PREFIX", "SystemInfo", "router"]

API_PREFIX = "/api"

router = APIRouter(prefix=API_PREFIX, tags=["panel"])


class SystemInfo(BaseModel):
    """What the panel shows before anything is configured: the product and its version."""

    model_config = ConfigDict(extra="forbid")

    name: str
    version: str


@router.get("/system", operation_id="getSystemInfo")
async def system_info() -> SystemInfo:
    """The product name and the running version (no secret, no project data)."""
    return SystemInfo(name="MIA", version=__version__)
