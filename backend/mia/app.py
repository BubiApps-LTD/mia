# SPDX-License-Identifier: AGPL-3.0-only

"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from mia import __version__
from mia.vault import MASTER_KEY_PATH_ENV, install_log_redaction, load_master_key
from mia.vault import master_key_path as configured_master_key_path

__all__ = ["MASTER_KEY_PATH_ENV", "create_app"]


def create_app(*, master_key_path: Path | None = None) -> FastAPI:
    """Build the MIA ASGI application."""
    install_log_redaction()  # S-01: every log record of the process is scrubbed of known secrets
    key_path = master_key_path if master_key_path is not None else configured_master_key_path()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # S-01: load the master key on startup; the key file is generated on first start. A missing,
        # unreadable or malformed key stops startup instead of running without a vault.
        app.state.master_key = load_master_key(key_path)
        yield

    app = FastAPI(title="MIA", version=__version__, lifespan=lifespan)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
