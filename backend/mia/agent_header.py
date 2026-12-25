# SPDX-License-Identifier: AGPL-3.0-only

"""The light entry point of the client's header helper (P21.03, ADR-0058; P24.95).

``docker exec mia agent-header`` runs ``python -m mia.agent_header`` (the image's
``/usr/local/bin/agent-header`` shim): one JSON object ``{"Authorization": "Bearer <token>"}`` with a new
``HELPER_TOKEN_TTL`` token on stdout, errors only on stderr (exit 1: setup is complete and no agent is
approved; exit 2: no data folder or ``state.sqlite`` yet). ``mia agent-header`` runs the same ``run``.

A client runs the helper for every connection, so it starts in well under a second: this module imports only
the state database, its migrations and ``mia.mcp.tokens``, never the ``mia`` CLI with its connectors,
warehouse, sandbox and MCP SDK (P24.95, walk N14: the CLI start took 3.6 to 9 s per run).
``backend/tests/unit/test_agent_header_light.py`` bounds the imports. Host authority (whoever can
``docker exec``) is the proof, as for ``mia mcp-token create``; the token is never logged or written anywhere
else, only its SHA-256 is stored.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from sqlalchemy.exc import SQLAlchemyError

from mia.mcp.tokens import HelperRefusedError, issue_helper_token
from mia.state.db import state_path
from mia.state.migrations import MigrationError, open_state

__all__ = ["AGENT_HEADER_NOT_READY", "main", "run"]

AGENT_HEADER_NOT_READY: Final = "MIA is starting or its data folder is missing"


def run(folder: Path | None) -> int:
    """Print the header for the data folder ``folder`` (``None``: ``$MIA_DATA_DIR`` or ``/data``)."""
    path = state_path(folder)
    if not path.is_file():
        print(AGENT_HEADER_NOT_READY, file=sys.stderr)
        return 2
    try:
        engine = open_state(path)
    except (MigrationError, OSError, SQLAlchemyError):
        print(AGENT_HEADER_NOT_READY, file=sys.stderr)
        return 2
    try:
        issued = issue_helper_token(engine)
    except HelperRefusedError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    sys.stdout.write(json.dumps({"Authorization": f"Bearer {issued.token}"}) + "\n")
    sys.stdout.flush()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-header",
        description="print the MCP auth header for a local agent's header helper (Claude Code headersHelper, "
        "Codex http_headers_helper): a new 12-hour token as one JSON object; no token to copy",
    )
    parser.add_argument("--data-dir", help="data folder (default: $MIA_DATA_DIR, else /data)")
    args = parser.parse_args(argv)
    return run(Path(args.data_dir) if args.data_dir else None)


if __name__ == "__main__":
    raise SystemExit(main())
