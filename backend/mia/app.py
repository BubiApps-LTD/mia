# SPDX-License-Identifier: AGPL-3.0-only

"""FastAPI application factory: the panel API routes plus the MCP endpoint at ``/mcp`` (P3.01, ADR-0027)."""

import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from mcp.server.auth.provider import TokenVerifier
from sqlalchemy import Engine
from starlette.routing import Route

from mia import __version__
from mia.mcp.audit import AuditLog
from mia.mcp.reader import ReadService, generation_path
from mia.mcp.server import MCP_PATH, apply_public_url, build_server, mount_app
from mia.mcp.tokens import StateTokenVerifier
from mia.state import data_dir as configured_data_dir
from mia.state import open_state, state_path
from mia.state.settings import public_url
from mia.supervisor import QueryWorkerSupervisor
from mia.vault import MASTER_KEY_PATH_ENV, install_log_redaction, load_master_key
from mia.vault import master_key_path as configured_master_key_path

__all__ = ["MASTER_KEY_PATH_ENV", "create_app"]


def create_app(
    *,
    master_key_path: Path | None = None,
    data_dir: Path | None = None,
    token_verifier: TokenVerifier | None = None,
) -> FastAPI:
    """Build the MIA ASGI application; ``data_dir`` defaults to ``$MIA_DATA_DIR`` or ``/data``.

    ``token_verifier`` checks MCP bearer tokens (S-03); the default checks the panel-issued tokens hashed in
    ``state.sqlite`` (P3.02) and admits nothing before the state is open.
    """
    install_log_redaction()  # S-01: every log record of the process is scrubbed of known secrets
    key_path = master_key_path if master_key_path is not None else configured_master_key_path()
    app_state: dict[str, Engine] = {}
    verifier = (
        token_verifier if token_verifier is not None else StateTokenVerifier(lambda: app_state.get("engine"))
    )
    folder = data_dir if data_dir is not None else configured_data_dir()
    workers: dict[str, QueryWorkerSupervisor] = {}
    workers_lock = threading.Lock()

    def worker() -> QueryWorkerSupervisor | None:
        # The query worker (T-01) starts on the first warehouse read and stops with the app.
        if "engine" not in app_state:
            return None
        with workers_lock:
            if "query" not in workers:
                workers["query"] = QueryWorkerSupervisor(
                    folder / "lake",
                    folder / "tmp" / "query",
                    generation_path(lambda: app_state.get("engine"), folder),
                )
            return workers["query"]

    reader = ReadService(lambda: app_state.get("engine"), worker)

    def audit() -> AuditLog | None:
        # P3.12: every MCP tool call is written to state.sqlite -> mcp_calls once the state is open.
        engine = app_state.get("engine")
        return AuditLog(engine) if engine is not None else None

    mcp_server = build_server(verifier, reader, audit)
    mcp_app = mount_app(mcp_server)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # S-01: load the master key on startup; the key file is generated on first start. A missing,
        # unreadable or malformed key stops startup instead of running without a vault.
        app.state.master_key = load_master_key(key_path)
        # T-05: state.sqlite is created or upgraded to the head revision before serving; a database
        # written by a newer version stops startup (no downgrade).
        app.state.state_engine = open_state(state_path(data_dir))
        app_state["engine"] = app.state.state_engine
        try:
            # Host/Origin validation admits the configured public URL next to the loopback hosts.
            apply_public_url(mcp_server, public_url(app.state.state_engine))
            # A mounted app's own lifespan never runs: the MCP session manager runs here (ADR-0027).
            async with mcp_server.session_manager.run():
                yield
        finally:
            app_state.pop("engine", None)
            running = workers.pop("query", None)
            if running is not None:
                running.stop()
            app.state.state_engine.dispose()

    app = FastAPI(title="MIA", version=__version__, lifespan=lifespan)
    app.state.mcp_server = mcp_server

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # The MCP app is routed for the exact path /mcp only (no /mcp/mcp, no /mcp/ redirect; ADR-0027 amendment):
    # its bearer middleware wraps only the MCP route, and routes added later and unknown paths stay FastAPI's.
    app.router.routes.append(Route(MCP_PATH, endpoint=mcp_app))
    return app
