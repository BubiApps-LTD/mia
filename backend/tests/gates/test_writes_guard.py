# SPDX-License-Identifier: AGPL-3.0-only

"""writes:guard (U-02, S-05): acceptance test for P0.08.

Two checks, each proven to turn red on a planted violation:

1. import-linter contracts in ``pyproject.toml``: only ``mia.actions.approval`` (``ApprovalService``) may
   import ``mia.actions.executor``, and ``mia.mcp`` may not reach the approval service or the executor.
   The real tree is checked by ``lint-imports``; here the same contracts run against a throwaway package
   tree that contains a forbidden import, and must fail.
2. The MCP tool list contains no approve/execute tool, and no MCP or OAuth scope is named with an
   approve/execute word (P16.06, ADR-0045: there is never an ``approve`` scope).
3. Inside ``mia.actions.approval`` the executor is used only by ``ApprovalService.execute`` (P9.03), which
   runs after the signed, single-use approval was verified and consumed.
4. D-13 (P9.05): the write credential record is named only where it belongs: stored by the panel's
   "Enable writes" step (``write_credentials``, the OAuth write sign-in), read only by the app's dispatcher,
   checked by the state helper; the gate harnesses that stand in for the step are listed by name.
"""

import ast
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from mia.mcp.reader import SCOPE_IMPLIED_BY
from mia.mcp.tokens import SCOPES as TOKEN_SCOPES
from mia.mcp.tools import forbidden_tool_names, tool_names
from mia.oauth.store import SCOPES as OAUTH_SCOPES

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


def test_no_scope_is_named_for_approval_or_execution() -> None:
    """P16.06: a scope named with a ``FORBIDDEN_WORDS`` token would be an approval channel over MCP (U-02)."""
    implied = [s for wider in SCOPE_IMPLIED_BY.values() for s in wider]
    scopes = [*TOKEN_SCOPES, *OAUTH_SCOPES, *SCOPE_IMPLIED_BY, *implied]
    assert forbidden_tool_names(scopes) == []
    assert forbidden_tool_names([*scopes, "approve"]) == ["approve"]  # the check sees a planted scope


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


# --- 3. the executor is called only from ApprovalService.execute (P9.03) -----------------------------------

APPROVAL_MODULE = BACKEND / "mia" / "actions" / "approval.py"


def executor_uses_outside_execute(source: str) -> list[str]:
    """Places in the approval module that use ``executor`` outside ``ApprovalService.execute``."""
    tree = ast.parse(source)
    allowed: set[int] = set()
    for top in tree.body:
        if isinstance(top, ast.ClassDef) and top.name == "ApprovalService":
            for item in top.body:
                if isinstance(item, ast.AsyncFunctionDef | ast.FunctionDef) and item.name == "execute":
                    allowed |= {id(n) for n in ast.walk(item)}
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "executor" and id(node) not in allowed:
            found.append(f"line {node.lineno}")
        if isinstance(node, ast.Attribute) and node.attr == "executor" and id(node) not in allowed:
            found.append(f"line {node.lineno}")
        if isinstance(node, ast.ImportFrom) and node.module == "mia.actions.executor":
            found.append(f"line {node.lineno}: imports names from the executor")
    return found


def test_the_executor_is_used_only_by_approval_service_execute() -> None:
    source = APPROVAL_MODULE.read_text(encoding="utf-8")
    assert "executor.execute(" in source
    assert executor_uses_outside_execute(source) == []


@pytest.mark.parametrize(
    "planted",
    [
        "def shortcut(d, r):\n    return executor.execute(d, r)\n",
        "class ApprovalService:\n    async def run_now(self, d, r):\n"
        "        return await executor.execute(d, r)\n",
        "from mia.actions.executor import execute\n",
        "RUN = executor\n",
    ],
)
def test_executor_check_fails_on_a_planted_caller(planted: str) -> None:
    source = APPROVAL_MODULE.read_text(encoding="utf-8") + "\n\n" + planted
    assert executor_uses_outside_execute(source) != []


# --- 4. the write credential: stored only by "Enable writes", read only by the dispatcher (D-13) -----------

MIA_PACKAGE = BACKEND / "mia"
WRITE_RECORD_NAME = "write_credential_record_id"
WRITE_RECORD_USERS = {
    "mia.state.connections": "defines the record and the writes_enabled check",
    "mia.panel_api.write_credentials": "the Enable/Disable writes step stores and deletes it",
    "mia.manage.write_credentials": "Disable writes and Disconnect delete it, panel and MCP (P17.09)",
    "mia.panel_api.user_oauth": "the OAuth write sign-in stores its token there",
    "mia.panel_api.connections": "shows whether writes are enabled, never the value",
    "mia.state.project_deletion": "a project delete removes its own connections' records (P12.17)",
    "mia.app": "the dispatcher reads it to send an approved write",
    "mia.actions.recovery": "the writes:recovery harness enables writes for its fake connection",
    "mia.mcp.scope": "the isolation fixture site enables writes for its fake shared account",
}


def write_record_users(modules: dict[str, str]) -> set[str]:
    """Modules (dotted name -> source) that name the write credential record."""
    found: set[str] = set()
    for dotted, source in modules.items():
        for node in ast.walk(ast.parse(source)):
            if (isinstance(node, ast.Name) and node.id == WRITE_RECORD_NAME) or (
                isinstance(node, ast.Attribute) and node.attr == WRITE_RECORD_NAME
            ):
                found.add(dotted)
            if isinstance(node, ast.alias) and node.name == WRITE_RECORD_NAME:
                found.add(dotted)
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "connection_write." in node.value
            ):
                found.add(dotted)
    return found


def _mia_modules() -> dict[str, str]:
    out = {}
    for path in sorted(MIA_PACKAGE.rglob("*.py")):
        dotted = ".".join(path.relative_to(BACKEND).with_suffix("").parts)
        out[dotted.removesuffix(".__init__")] = path.read_text(encoding="utf-8")
    return out


def test_the_write_credential_is_named_only_by_its_owners() -> None:
    users = write_record_users(_mia_modules())
    assert {"mia.panel_api.write_credentials", "mia.app"} <= users
    assert users <= set(WRITE_RECORD_USERS), sorted(users - set(WRITE_RECORD_USERS))


@pytest.mark.parametrize(
    ("module", "planted"),
    [
        ("mia.mcp.action_tools", "from mia.state.connections import write_credential_record_id\n"),
        ("mia.actions.proposals", "import mia.state.connections as c\nX = c.write_credential_record_id\n"),
        ("mia.connectors.meta_ads.connector", "RECORD = 'connection_write.conn-1'\n"),
    ],
)
def test_write_credential_check_fails_on_a_planted_user(module: str, planted: str) -> None:
    modules = {**_mia_modules(), module: planted}
    assert module in write_record_users(modules) - set(WRITE_RECORD_USERS)
