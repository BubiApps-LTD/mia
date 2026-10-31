# SPDX-License-Identifier: AGPL-3.0-only

"""writes:guard (U-02, S-05): acceptance test for P0.08.

Two checks, each proven to turn red on a planted violation:

1. import-linter contracts in ``pyproject.toml``: only ``mia.actions.approval`` (``ApprovalService``) may
   import ``mia.actions.executor``, and ``mia.mcp`` may not reach the approval service or the executor.
   The real tree is checked by ``lint-imports``; here the same contracts run against a throwaway package
   tree that contains a forbidden import, and must fail.
2. The MCP tool list contains no approve/execute tool.
"""

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from mia.mcp.tools import forbidden_tool_names, tool_names

BACKEND = Path(__file__).resolve().parents[2]
WRITES_CONTRACTS = ("writes-executor-only-from-approval", "writes-mcp-no-approval")


def _writes_contracts() -> list[dict[str, object]]:
    config = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    contracts: list[dict[str, object]] = config["tool"]["importlinter"]["contracts"]
    return [c for c in contracts if c.get("id") in WRITES_CONTRACTS]


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value)  # strings and lists of strings are valid TOML in JSON form


def _lint_fake_tree(root: Path, modules: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run the writes contracts from pyproject.toml against a fake ``mia`` package under ``root``."""
    for dotted, source in modules.items():
        path = root.joinpath(*dotted.split(".")).with_suffix(".py")
        path.parent.mkdir(parents=True, exist_ok=True)
        for parent in (path.parent, *path.parent.parents):
            if parent == root:
                break
            (parent / "__init__.py").touch()
        path.write_text(source, encoding="utf-8")
    lines = ["[tool.importlinter]", 'root_packages = ["mia"]', ""]
    for contract in _writes_contracts():
        lines.append("[[tool.importlinter.contracts]]")
        lines += [f"{key} = {_toml_value(value)}" for key, value in contract.items()]
        lines.append("")
    (root / "pyproject.toml").write_text("\n".join(lines), encoding="utf-8")
    lint_imports = Path(sys.executable).with_name("lint-imports")
    return subprocess.run(  # noqa: S603 - fixed local executable, temporary config
        [str(lint_imports), "--no-cache", "--config", str(root / "pyproject.toml")],
        cwd=root,
        env={"PYTHONPATH": str(root), "PATH": str(lint_imports.parent)},
        capture_output=True,
        text=True,
        check=False,
    )


CLEAN_TREE = {
    "mia.actions.executor": "def execute(approval_id: str) -> None: ...\n",
    "mia.actions.approval": "from mia.actions import executor\n",
    "mia.mcp.tools": "TOOLS = ()\n",
}


def test_pyproject_declares_both_writes_contracts() -> None:
    assert sorted(str(c["id"]) for c in _writes_contracts()) == sorted(WRITES_CONTRACTS)


def test_contracts_keep_a_clean_tree(tmp_path: Path) -> None:
    result = _lint_fake_tree(tmp_path, CLEAN_TREE)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("module", "source"),
    [
        ("mia.mcp.server", "from mia.actions import executor\n"),
        ("mia.actions.proposals", "from mia.actions.executor import execute\n"),
        ("mia.connectors.meta.writes", "import mia.actions.executor\n"),
        ("mia.mcp.tools", "from mia.actions.approval import executor\n"),
        ("mia.mcp.tools", "from mia.actions import approval\n"),
    ],
)
def test_contracts_fail_on_a_planted_import(tmp_path: Path, module: str, source: str) -> None:
    result = _lint_fake_tree(tmp_path, {**CLEAN_TREE, module: source})
    assert result.returncode == 1, result.stdout + result.stderr
    assert "BROKEN" in result.stdout


def test_mcp_tool_list_has_no_approve_or_execute_tool() -> None:
    assert forbidden_tool_names(tool_names()) == []


@pytest.mark.parametrize(
    "name",
    [
        "actions_approve",
        "actions_execute",
        "approve",
        "proposal_approval",
        "executeAction",
        "actions_apply",
        "actions_dispatch",
        "Approve_All",
    ],
)
def test_tool_check_fails_on_a_planted_tool(name: str) -> None:
    assert forbidden_tool_names(["actions_propose", name]) == [name]


@pytest.mark.parametrize("name", ["actions_propose", "actions_cancel", "actions_capabilities", "actions_get"])
def test_tool_check_allows_proposal_tools(name: str) -> None:
    assert forbidden_tool_names([name]) == []
