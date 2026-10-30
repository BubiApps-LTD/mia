# SPDX-License-Identifier: AGPL-3.0-only

"""FastAPI application factory."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

from fastapi import FastAPI

from mia import __version__
from mia.vault import DEFAULT_MASTER_KEY_PATH, install_log_redaction, load_master_key

# Overrides the master key file location (default: the Docker secret); full app settings arrive in P1.14.
MASTER_KEY_PATH_ENV: Final = "MIA_MASTER_KEY_PATH"


def _master_key_path() -> Path:
    return Path(os.environ.get(MASTER_KEY_PATH_ENV) or DEFAULT_MASTER_KEY_PATH)


def create_app(*, master_key_path: Path | None = None) -> FastAPI:
    """Build the MIA ASGI application."""
    install_log_redaction()  # S-01: every log record of the process is scrubbed of known secrets
    key_path = master_key_path if master_key_path is not None else _master_key_path()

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
