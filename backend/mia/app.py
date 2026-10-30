# SPDX-License-Identifier: AGPL-3.0-only

"""FastAPI application factory."""

from fastapi import FastAPI

from mia import __version__
from mia.vault import install_log_redaction


def create_app() -> FastAPI:
    """Build the MIA ASGI application."""
    install_log_redaction()  # S-01: every log record of the process is scrubbed of known secrets
    app = FastAPI(title="MIA", version=__version__)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
