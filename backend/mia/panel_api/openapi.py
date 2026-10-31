# SPDX-License-Identifier: AGPL-3.0-only

"""The panel API's OpenAPI document, the input of the generated TypeScript client (P2.01).

The running app serves no ``/openapi.json``, ``/docs`` or ``/redoc`` (no unauthenticated API surface beyond
the panel's own endpoints); the document is written into the repo and the panel generates its types from it:

    cd backend && uv run python -m mia.panel_api.openapi ../panel/openapi.json
    cd panel && pnpm api:generate

``--check`` exits 1 when the committed file differs from what the code produces.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from fastapi.openapi.utils import get_openapi

from mia.panel_api import router

__all__ = ["API_VERSION", "panel_openapi", "render"]

# The contract version of the panel API, not the product version: the SPA ships in the same image as the
# backend, so the document only changes when an endpoint changes.
API_VERSION = "1"


def panel_openapi() -> dict[str, Any]:
    """The OpenAPI 3.1 document of the panel routes only (the MCP endpoint is not part of it)."""
    return get_openapi(title="MIA panel API", version=API_VERSION, routes=router.routes)


def render() -> str:
    """Deterministic JSON text: sorted keys, two-space indent, trailing newline."""
    return json.dumps(panel_openapi(), indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mia.panel_api.openapi", description=__doc__)
    parser.add_argument("path", type=Path, help="the openapi.json to write (or compare with --check)")
    parser.add_argument("--check", action="store_true", help="fail when the file is out of date")
    args = parser.parse_args(argv)
    text = render()
    if args.check:
        current = args.path.read_text(encoding="utf-8") if args.path.exists() else ""
        if current != text:
            print(f"{args.path} is out of date: regenerate it (see mia.panel_api.openapi)", file=sys.stderr)
            return 1
        return 0
    args.path.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
