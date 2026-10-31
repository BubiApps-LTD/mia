# SPDX-License-Identifier: AGPL-3.0-only

"""The ``.mcpb`` package for Claude Desktop (P3.13, docs/mcp/server.md).

An MCP Bundle is a zip with a ``manifest.json`` and the server files. MIA's bundle carries one file, the
stdio bridge (``mia.mcp.bridge``, standard library only), started with the local ``python3``. Claude Desktop
asks for two settings on install: the MCP URL (default ``http://127.0.0.1:8790/mcp``, so MIA stays on
loopback) and the token, which is marked ``sensitive`` so Claude Desktop keeps it in the OS keychain and
passes it to the bridge as ``MIA_MCP_TOKEN``. The bundle holds no token and no user data.

The zip is deterministic: fixed entry order and timestamps, so the same MIA version builds the same bytes.
"""

import json
import zipfile
from importlib.resources import files
from pathlib import Path
from typing import Any

from mia import __version__
from mia.mcp.bridge import DEFAULT_URL, ENV_TOKEN, ENV_URL

MANIFEST_VERSION = "0.3"
ENTRY_POINT = "server/mia_bridge.py"
_ZIP_TIME = (2026, 1, 1, 0, 0, 0)


def bridge_source() -> bytes:
    """The bridge module's source, shipped unchanged as the bundle's server."""
    return files("mia.mcp").joinpath("bridge.py").read_bytes()


def manifest() -> dict[str, Any]:
    return {
        "manifest_version": MANIFEST_VERSION,
        "name": "mia",
        "display_name": "MIA",
        "version": __version__,
        "description": "Your MIA data layer (ads, revenue, store, analytics, code) over a stdio bridge.",
        "long_description": (
            "Connects Claude Desktop to your self-hosted MIA server through a small stdio bridge. The bridge "
            "forwards every MCP message to the MIA endpoint with your MIA bearer token. Keep the default "
            "loopback URL to use MIA without exposing it to the internet; a remote MIA needs an https URL."
        ),
        "author": {"name": "MIA contributors"},
        "license": "AGPL-3.0-only",
        "server": {
            "type": "python",
            "entry_point": ENTRY_POINT,
            "mcp_config": {
                "command": "python3",
                "args": ["${__dirname}/" + ENTRY_POINT],
                "env": {ENV_URL: "${user_config.mcp_url}", ENV_TOKEN: "${user_config.mcp_token}"},
            },
        },
        "user_config": {
            "mcp_url": {
                "type": "string",
                "title": "MIA MCP URL",
                "description": "http on loopback, or the https URL of a remote MIA (ends in /mcp).",
                "default": DEFAULT_URL,
                "required": True,
            },
            "mcp_token": {
                "type": "string",
                "title": "MIA MCP token",
                "description": "A token created in the MIA panel (MCP tab) or with `mia mcp-token create`.",
                "sensitive": True,
                "required": True,
            },
        },
        "tools_generated": True,
        "prompts_generated": True,
        "compatibility": {"platforms": ["darwin", "win32", "linux"], "runtimes": {"python": ">=3.10"}},
    }


def build_mcpb(out: Path) -> Path:
    """Write the bundle to ``out`` (parent folders created) and return the path."""
    out.parent.mkdir(parents=True, exist_ok=True)
    entries = [
        ("manifest.json", (json.dumps(manifest(), indent=2, sort_keys=True) + "\n").encode("utf-8")),
        (ENTRY_POINT, bridge_source()),
    ]
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            bundle.writestr(info, data)
    return out
