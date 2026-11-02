# SPDX-License-Identifier: AGPL-3.0-only

"""Serve the built panel SPA (``panel/dist``) from FastAPI on the same origin (ADR-0005, U-06).

A request for an existing file under the build folder gets that file; any other GET of a client route (a path
whose last segment has no dot) gets ``index.html`` so the router can render it. Reserved prefixes never fall
back to the SPA: ``/api`` stays the API's (unknown endpoints are JSON 404) and ``/mcp`` stays exact (no
``/mcp/`` or ``/mcp/mcp``, ADR-0027 amendment). Paths are resolved inside the build folder only; a path
that cannot be resolved (an embedded NUL byte) is a 404.
"""

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from starlette.responses import FileResponse, Response

__all__ = ["PANEL_DIR_ENV", "mount_spa", "panel_dir"]

PANEL_DIR_ENV = "MIA_PANEL_DIR"
_RESERVED = ("api", "mcp")
# Vite fingerprints everything under assets/; the shell itself must be revalidated on every load.
_IMMUTABLE = "public, max-age=31536000, immutable"
_NO_CACHE = "no-cache"


def panel_dir() -> Path | None:
    """The built SPA folder from ``$MIA_PANEL_DIR`` (set in the image); ``None`` when unset."""
    value = os.environ.get(PANEL_DIR_ENV, "").strip()
    return Path(value) if value else None


def _inside(root: Path, relative: str) -> Path | None:
    try:
        candidate = (root / relative).resolve()
    except (OSError, ValueError):  # e.g. an embedded NUL byte: not a path inside the root
        return None
    if candidate != root and root not in candidate.parents:
        return None
    return candidate if candidate.is_file() else None


def mount_spa(app: FastAPI, folder: Path) -> None:
    """Add the catch-all SPA route; call it after every other route so it only sees the leftovers."""
    root = folder.resolve()
    index = root / "index.html"
    if not index.is_file():
        raise RuntimeError(
            f"panel build not found: {index} (run `pnpm build` in panel/ or unset {PANEL_DIR_ENV})"
        )

    async def spa(path: str) -> Response:
        first = path.split("/", 1)[0]
        if first in _RESERVED or "\x00" in path:
            raise HTTPException(status_code=404)  # a NUL byte can name neither a file nor a client route
        if path:
            found = _inside(root, path)
            if found is not None:
                cache = _IMMUTABLE if path.startswith("assets/") else _NO_CACHE
                return FileResponse(found, headers={"Cache-Control": cache})
            if "." in path.rsplit("/", 1)[-1]:
                raise HTTPException(status_code=404)  # a missing file is not a client route
        return FileResponse(index, headers={"Cache-Control": _NO_CACHE})

    app.add_api_route("/{path:path}", spa, methods=["GET", "HEAD"], include_in_schema=False)
