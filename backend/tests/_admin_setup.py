# SPDX-License-Identifier: AGPL-3.0-only

"""The one-time code ``POST /api/auth/setup`` needs since P16.15 (ADR-0045 M33 option 2).

The route is no longer first-come: a test that sets the admin password through the panel's step 2 types the
code ``mia setup-token`` prints, as the human does. ``setup_code`` issues that token on the app the test
client talks to (``SetupTokenStore.issue``, the code of ``mia setup-token``); ``setup_code_at`` does it for an
app running in another process over the data folder's ``state.sqlite``.
"""

from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from mia.mcp.tokens import SetupTokenStore
from mia.state import open_state, state_path

__all__ = ["setup_code", "setup_code_at"]


def _engine_of(app: Any) -> Engine:
    """The state engine of ``app``, looking through ASGI wrappers (a test's request recorder)."""
    seen = app
    for _ in range(5):
        engine = getattr(getattr(seen, "state", None), "state_engine", None)
        if isinstance(engine, Engine):
            return engine
        seen = getattr(seen, "app", None)
        if seen is None:
            break
    raise AssertionError("no state engine on the test client's app; enter the TestClient first")


def setup_code(client: Any) -> str:
    """A fresh setup token for the app behind ``client`` (a ``TestClient``); the previous one stops
    working."""
    return SetupTokenStore(_engine_of(client.app)).issue().token


def setup_code_at(data_dir: Path) -> str:
    """A fresh setup token for the app that runs over ``data_dir`` in another process."""
    engine = open_state(state_path(data_dir))
    try:
        return SetupTokenStore(engine).issue().token
    finally:
        engine.dispose()
