# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.03: the MCP server instructions (docs/mcp/instructions.md, ADR-0011).

- ``mia/mcp/instructions.md`` ships inside the package, is English text with the ten headings of
  docs/mcp/instructions.md in order, stays within 2,500 tokens and passes ``instructions:lint``;
- the same text reaches the agent: in the 2025-11-25 ``initialize`` result and in the 2026-07-28
  ``server/discover`` result, over a real socket with a bearer token.
"""

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from mia.app import create_app
from mia.mcp.server import MCP_PATH, build_server, load_instructions
from tests.unit.test_mcp_mount import AUTH, INIT, MCP_HEADERS, OneToken, _serve

REPO = Path(__file__).resolve().parents[3]
TEXT = load_instructions()


def _lint() -> Any:
    spec = importlib.util.spec_from_file_location(
        "instructions_lint", REPO / "infra/scripts/instructions_lint.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("instructions_lint", module)
    spec.loader.exec_module(module)
    return module


def test_instructions_file_ships_in_the_package() -> None:
    packaged = Path(__file__).resolve().parents[2] / "mia/mcp/instructions.md"
    assert packaged.read_text(encoding="utf-8") == TEXT


def test_ten_headings_budget_and_lint() -> None:
    lint = _lint()
    assert tuple(lint.headings(TEXT)) == lint.HEADINGS
    assert len(lint.HEADINGS) == 10
    assert -(-len(TEXT.encode("utf-8")) // 3) <= 2500
    assert TEXT.isascii()  # English text, no stray characters for the agent
    assert lint.check(str(REPO), [lint.INSTRUCTIONS]) == []


def test_server_carries_the_instructions() -> None:
    assert build_server().instructions == TEXT


@pytest.fixture
def base_url(data_dir: Path) -> Iterator[str]:
    yield from _serve(create_app(data_dir=data_dir, token_verifier=OneToken()))


def test_initialize_returns_the_instructions(base_url: str) -> None:
    r = httpx.post(f"{base_url}{MCP_PATH}", json=INIT, headers={**MCP_HEADERS, **AUTH}, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["instructions"] == TEXT


def test_server_discover_returns_the_instructions(base_url: str) -> None:
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "p3-03-test", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    r = httpx.post(
        f"{base_url}{MCP_PATH}",
        json={"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta}},
        headers={
            **MCP_HEADERS,
            **AUTH,
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "server/discover",
        },
        timeout=10,
    )
    assert r.status_code == 200, r.text
    assert r.json()["result"]["instructions"] == TEXT
