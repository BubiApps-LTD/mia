# SPDX-License-Identifier: AGPL-3.0-only

"""FastAPI application factory."""

from fastapi import FastAPI

from mia import __version__


def create_app() -> FastAPI:
    """Build the MIA ASGI application."""
    app = FastAPI(title="MIA", version=__version__)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
