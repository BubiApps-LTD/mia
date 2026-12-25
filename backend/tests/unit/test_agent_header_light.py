# SPDX-License-Identifier: AGPL-3.0-only

"""P24.95 (walk N14): the ``agent-header`` helper starts from a light entry point.

A client runs ``docker exec mia agent-header`` for every connection; through the ``mia`` CLI each run
loaded the connectors, the warehouse, the query sandbox and the MCP SDK and took 3.6 to 9 s. The image's shim
now runs ``python -m mia.agent_header``, which imports only the state database, its migrations and the token
store.
This test bounds those imports in a fresh interpreter and checks the helper still prints its one header.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from mia import agent_header, cli
from mia.mcp.tokens import TokenStore
from mia.state.db import state_path
from mia.state.migrations import open_state

REPO = Path(__file__).resolve().parents[3]
FORBIDDEN = (
    "mcp",
    "mcp_types",
    "mia.cli",
    "mia.app",
    "mia.connectors",
    "mia.warehouse",
    "mia.supervisor",
    "mia.mcp.sandbox",
    "mia.mcp.server",
    "mia.mcp.access",
    "mia.panel_api",
    "mia.demo",
    "duckdb",
    "pyarrow",
    "fastapi",
    "starlette",
    "httpx",
    "uvicorn",
)
MIA_MODULES_MAX = 20


def _loaded(statement: str) -> list[str]:
    code = f"import json, sys\n{statement}\nprint(json.dumps(sorted(sys.modules)))"
    done = subprocess.run(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )
    loaded = json.loads(done.stdout)
    assert isinstance(loaded, list)
    return [str(m) for m in loaded]


def test_the_helper_entry_point_imports_no_heavy_module() -> None:
    loaded = _loaded("import mia.agent_header")
    heavy = sorted(m for m in loaded for f in FORBIDDEN if m == f or m.startswith(f + "."))
    assert heavy == [], f"the agent-header entry point loads {heavy}"
    mia = [m for m in loaded if m == "mia" or m.startswith("mia.")]
    assert len(mia) <= MIA_MODULES_MAX, mia


def test_the_image_shim_runs_the_light_entry_point() -> None:
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    shim = next(line for line in dockerfile.splitlines() if "> /usr/local/bin/agent-header" in line)
    assert 'exec python -m mia.agent_header "$@"' in shim
    assert "exec mia agent-header" not in shim


def test_the_light_entry_point_prints_one_header(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert agent_header.main([]) == 2  # no state.sqlite yet
    assert capsys.readouterr().err.strip() == agent_header.AGENT_HEADER_NOT_READY
    open_state(state_path(data_dir)).dispose()
    assert agent_header.main(["--data-dir", str(data_dir)]) == 0
    out = capsys.readouterr()
    assert out.err == ""
    header = json.loads(out.out)
    assert list(header) == ["Authorization"]
    token = header["Authorization"].removeprefix("Bearer ")
    engine = open_state(state_path(data_dir))
    try:
        assert TokenStore(engine).verify(token) is not None
    finally:
        engine.dispose()
    # ``mia agent-header`` runs the same helper
    assert cli.main(["agent-header"]) == 0
    assert list(json.loads(capsys.readouterr().out)) == ["Authorization"]
