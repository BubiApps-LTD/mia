# SPDX-License-Identifier: AGPL-3.0-only

"""writes:guard (U-02, S-05): acceptance test for P0.08.

Two checks, each proven to turn red on a planted violation:

1. import-linter contracts in ``pyproject.toml``: only ``mia.actions.approval`` (``ApprovalService``) may
   import ``mia.actions.executor``, ``mia.mcp`` may not reach the approval service or the executor, and
   ``mia.memory`` (project memory, P18.13) reaches neither ``mia.actions`` nor a connector's ``writes``.
   The real tree is checked by ``lint-imports``; here the same contracts run against a throwaway package
   tree that contains a forbidden import, and must fail.
2. The MCP tool list contains no approve/execute tool, and no MCP or OAuth scope is named with an
   approve/execute word (P16.06, ADR-0045: there is never an ``approve`` scope).
3. Inside ``mia.actions.approval`` the executor is used only by ``ApprovalService.execute`` (P9.03), which
   runs after the signed, single-use approval was verified and consumed.
3b. P17.27 (ADR-0044): the single-use review page an agent's ``actions_review_link`` opens calls
   ``reauthenticate`` before every ``approve`` and passes ``reauthenticated=True`` with the link's digest (an
   AST check, red on planted violations); ``ApprovalService.approve`` refuses a review-link approval without
   re-authentication; no MCP tool's output schema has an approval ID or signature field.
3c. P24.04: the Approvals inbox reaches ``ApprovalService.approve`` only through the review page: only the
   proposal review and the single-use review page name an approving route, the inbox's Apply leads to the
   proposal review, and only the review routes of the panel API call ``approvals.approve`` (red on planted
   violations).
4. D-13 (P9.05, P17.10): the write credential record is named only where it belongs: stored by the
   "Enable writes" step (``mia.manage.write_credentials``, which the panel and MIA's single-use credential
   page run; the OAuth write sign-in), read only by the app's dispatcher,
   checked by the state helper; the gate harnesses that stand in for the step are listed by name.
"""

import ast
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any, Final

import pytest

from mia.mcp.reader import SCOPE_IMPLIED_BY
from mia.mcp.tokens import SCOPES as TOKEN_SCOPES
from mia.mcp.tools import forbidden_tool_names, tool_names
from mia.oauth.store import SCOPES as OAUTH_SCOPES
from tests._admin_setup import setup_code
from tests.unit import test_approval_service as approval_tests
from tests.unit.test_approval_service import site  # noqa: F401 - the fixture (P17.27)

BACKEND = Path(__file__).resolve().parents[2]
WRITES_CONTRACTS = (
    "writes-executor-only-from-approval",
    "writes-mcp-no-approval",
    "writes-memory-no-actions",
)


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
    "mia.actions.proposals": "PROPOSALS = ()\n",
    "mia.connectors.meta.writes": "WRITES = ()\n",
    "mia.memory.service": "from mia.memory import store\n",
    "mia.memory.store": "STORE = ()\n",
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
        ("mia.memory.service", "from mia.actions import proposals\n"),  # P18.13
        ("mia.memory.store", "import mia.connectors.meta.writes\n"),  # P18.13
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


@pytest.mark.parametrize(
    "name",
    [
        "actions_propose",
        "actions_cancel",
        "actions_capabilities",
        "actions_get",
        "actions_undo_propose",  # P17.26: a new proposal, approved in the panel
        "action_verify_manual",  # P17.26: a read-back, nothing is sent
    ],
)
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


# --- 3b. the single-use review page approves only after re-authentication (P17.27, ADR-0044) ---------------

REVIEW_PAGE = BACKEND / "mia" / "panel_api" / "review_page.py"


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    """Calls of ``name`` as a function or a method in ``node``, in source order."""
    found = [
        n
        for n in ast.walk(node)
        if isinstance(n, ast.Call)
        and (
            (isinstance(n.func, ast.Name) and n.func.id == name)
            or (isinstance(n.func, ast.Attribute) and n.func.attr == name)
        )
    ]
    return sorted(found, key=lambda c: (c.lineno, c.col_offset))


def review_approvals_without_reauthentication(source: str) -> list[str]:
    """Places in the review page module where ``approve`` runs without a ``reauthenticate`` call before it
    in the same function, or without ``reauthenticated=True`` and the link's ``review_digest``."""
    tree = ast.parse(source)
    found: list[str] = []
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        own = [c for c in _calls(func, "approve")]
        if not own:
            continue
        guards = _calls(func, "reauthenticate")
        for call in own:
            if not any((g.lineno, g.col_offset) < (call.lineno, call.col_offset) for g in guards):
                found.append(f"line {call.lineno}: approve without reauthenticate before it in {func.name}")
            keywords = {k.arg: k.value for k in call.keywords}
            flag = keywords.get("reauthenticated")
            if not (isinstance(flag, ast.Constant) and flag.value is True):
                found.append(f"line {call.lineno}: approve without reauthenticated=True")
            if "review_digest" not in keywords:
                found.append(f"line {call.lineno}: approve without the link's review_digest")
    for node in ast.walk(tree):  # a bound method handed on is an approve the check cannot follow
        if isinstance(node, ast.Attribute) and node.attr in ("approve", "approve_all"):
            parent_calls = {id(c.func) for c in _calls(tree, node.attr)}
            if id(node) not in parent_calls:
                found.append(f"line {node.lineno}: {node.attr} used without being called")
    return found


def test_the_review_page_reauthenticates_before_every_approval() -> None:
    source = REVIEW_PAGE.read_text(encoding="utf-8")
    assert ".approve(" in source
    assert review_approvals_without_reauthentication(source) == []
    assert "approve_all" not in source  # no approve-all from a link


@pytest.mark.parametrize(
    "planted",
    [
        "async def shortcut(request, approvals, action_id, digest):\n"
        "    return approvals.approve(\n"
        "        action_id, session_id='s', reauthenticated=True, review_digest=digest\n"
        "    )\n",
        "async def late(request, approvals, action_id, digest):\n"
        "    approvals.approve(action_id, session_id='s', reauthenticated=True, review_digest=digest)\n"
        "    reauthenticate(request, None, None)\n",
        "async def unflagged(request, approvals, action_id, digest):\n"
        "    reauthenticate(request, None, None)\n"
        "    approvals.approve(action_id, session_id='s', review_digest=digest)\n",
        "async def unbound(request, approvals, action_id):\n"
        "    reauthenticate(request, None, None)\n"
        "    approvals.approve(action_id, session_id='s', reauthenticated=True)\n",
        "RUN = ApprovalService.approve\n",
    ],
)
def test_review_page_check_fails_on_a_planted_approval(planted: str) -> None:
    source = REVIEW_PAGE.read_text(encoding="utf-8") + "\n\n" + planted
    assert review_approvals_without_reauthentication(source) != []


# --- 3c. the Approvals inbox reaches an approval only through the review page (P24.04, ADR-0044) ------------

PANEL_SRC = BACKEND.parent / "panel" / "src"
PANEL_API = BACKEND / "mia" / "panel_api"
INBOX = ("actions/actions-page.tsx", "actions/inbox-detail.tsx")
"""The Approvals inbox (`/actions`): its list and its detail pane with the decision bar."""
DECISION_BAR = "actions/inbox-detail.tsx"
"""The inbox file whose Apply opens the confirm dialog that leads to the proposal review."""
REVIEW_PAGES: Final = frozenset({"actions/proposal-page.tsx", "review/review-page.tsx"})
"""The two pages that may post an approval: the proposal review and the single-use review page; both ask
for re-authentication where the engine requires it (the link page every time)."""
APPROVING_ROUTES = re.compile(
    r"POST\(\s*[\"'`](/api/actions/\{action_id\}/(approve|execute)"
    r"|/api/actions/proposals/\{proposal_id\}/approve-all|/api/review/\{link_id\})"
)
"""A post to an approving route (the toast wording map of ``api/confirmations.ts`` names them, posts none)."""
APPROVING_FUNCTIONS: Final = frozenset(
    {("actions.py", "approve_action"), ("actions.py", "approve_all"), ("review_page.py", "review_submit")}
)
"""The panel API functions that may call ``ApprovalService.approve``: the review routes."""
REVIEW_LINK = '"/actions/$proposalId"'


def _approves(node: ast.AST) -> bool:
    """``approvals.approve`` (called or handed on, e.g. to ``partial``): the ApprovalService's approve."""
    return (
        isinstance(node, ast.Attribute)
        and node.attr in ("approve", "approve_all")
        and isinstance(node.value, ast.Name)
        and node.value.id == "approvals"
    )


def inbox_approval_paths(backend: dict[str, str], panel: dict[str, str]) -> list[str]:
    """Ways the inbox could approve without the review page: a panel file outside the review pages that
    names an approving route, an inbox file that does not lead Apply to the review page, or a panel API
    function outside the review routes that reaches ``ApprovalService.approve``."""
    found: list[str] = []
    for path, source in sorted(panel.items()):
        if path not in REVIEW_PAGES and APPROVING_ROUTES.search(source):
            found.append(f"panel/src/{path}: names an approving route outside the review pages")
    for path in INBOX:
        if path not in panel:
            found.append(f"panel/src/{path}: the inbox file is missing")
    if REVIEW_LINK not in panel.get(DECISION_BAR, REVIEW_LINK):
        found.append(f"panel/src/{DECISION_BAR}: Apply does not lead to the review page")
    for name, source in sorted(backend.items()):
        for func in ast.walk(ast.parse(source)):
            if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if any(_approves(n) for n in ast.walk(func)) and (name, func.name) not in APPROVING_FUNCTIONS:
                found.append(f"panel_api/{name}: {func.name} reaches ApprovalService.approve")
    return found


def _panel_sources() -> dict[str, str]:
    return {
        str(p.relative_to(PANEL_SRC)): p.read_text(encoding="utf-8")
        for p in PANEL_SRC.rglob("*.ts*")
        if ".test." not in p.name and p.name != "schema.d.ts"
    }


def _panel_api_sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in PANEL_API.glob("*.py")}


def test_the_inbox_reaches_an_approval_only_from_the_review_page() -> None:
    panel = _panel_sources()
    assert {"actions/proposal-page.tsx", "review/review-page.tsx"} <= set(panel)
    assert inbox_approval_paths(_panel_api_sources(), panel) == []


@pytest.mark.parametrize(
    "planted",
    [
        ("panel", "actions/inbox-detail.tsx", 'client.POST("/api/actions/{action_id}/approve", path);\n'),
        (
            "panel",
            "actions/actions-page.tsx",
            'client.POST("/api/actions/proposals/{proposal_id}/approve-all");\n',
        ),
        ("panel", "home/home-page.tsx", 'client.POST("/api/review/{link_id}", body);\n'),
        (
            "backend",
            "actions.py",
            "\n\nasync def inbox_apply(approvals, action_id):\n"
            "    return approvals.approve(action_id, session_id='s')\n",
        ),
        ("backend", "inbox.py", "def handed(approvals):\n    return partial(approvals.approve, 'a')\n"),
    ],
)
def test_inbox_check_fails_on_a_planted_approval(planted: tuple[str, str, str]) -> None:
    side, name, text = planted
    backend, panel = _panel_api_sources(), _panel_sources()
    target = panel if side == "panel" else backend
    target[name] = target.get(name, "") + text
    assert inbox_approval_paths(backend, panel) != []


def test_inbox_check_fails_when_apply_skips_the_review_page() -> None:
    panel = _panel_sources()
    panel["actions/inbox-detail.tsx"] = panel.get("actions/inbox-detail.tsx", "").replace(REVIEW_LINK, '"/"')
    assert inbox_approval_paths(_panel_api_sources(), panel) != []


async def test_an_approval_from_a_review_link_needs_reauthentication(
    site: approval_tests.Site,  # noqa: F811 - the approval service fixture
) -> None:
    """``ApprovalService.approve`` refuses a review-page approval without ``reauthenticated=True`` even for a
    low-risk action, and one whose digest is not the link's; nothing is approved either time."""
    from mia.actions.approval import ApprovalError
    from mia.actions.store import ProposalStore

    (action_id,) = await approval_tests.proposed(site, approval_tests.PAUSE_C1)
    action = ProposalStore(site.engine).action(action_id)
    assert action is not None
    assert action.reauth_required is False  # the panel would approve it without re-authentication
    with pytest.raises(ApprovalError, match="needs re-authentication"):
        site.approvals.approve(action_id, session_id="sess", review_digest=action.payload_digest)
    with pytest.raises(ApprovalError, match="changed after the review link"):
        site.approvals.approve(action_id, session_id="sess", reauthenticated=True, review_digest="0" * 64)
    still = ProposalStore(site.engine).action(action_id)
    assert still is not None
    assert still.status == "pending_approval"
    approval = site.approvals.approve(
        action_id, session_id="sess", reauthenticated=True, review_digest=action.payload_digest
    )
    assert approval.startswith("apr_")


APPROVAL_FIELD = re.compile(r"^approvals?($|_)|approval_id|signature", re.IGNORECASE)
"""An approval record, its ID or its HMAC signature: what ``execute`` accepts. A count such as
``pending_approval`` is not one."""


def _schema_keys(schema: Any, path: str = "") -> list[str]:
    """Every property name in a JSON schema, with its path."""
    found: list[str] = []
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                for name, sub in value.items():
                    found.append(f"{path}.{name}")
                    found += _schema_keys(sub, f"{path}.{name}")
            else:
                found += _schema_keys(value, path)
    elif isinstance(schema, list):
        for item in schema:
            found += _schema_keys(item, path)
    return found


def approval_fields(tools: list[Any]) -> list[str]:
    """Output schema fields of MCP tools that name an approval or a signature (``execute`` input)."""
    return [
        f"{tool.name}{key}"
        for tool in tools
        for key in _schema_keys(tool.output_schema or {})
        if APPROVAL_FIELD.search(key.rsplit(".", 1)[-1])
    ]


def test_no_mcp_output_schema_has_an_approval_id_field() -> None:
    import anyio
    from mcp.types import Tool

    from mia.app import create_app

    tools = anyio.run(create_app().state.mcp_server.list_tools)
    assert "actions_review_link" in {t.name for t in tools}
    assert approval_fields(tools) == []
    planted = Tool(
        name="probe",
        input_schema={"type": "object"},
        output_schema={"type": "object", "properties": {"result": {"properties": {"approval_id": {}}}}},
    )
    assert approval_fields([*tools, planted]) == ["probe.result.approval_id"]


REJECT_SETTER: Final = re.compile(
    r"reject|reason_code|decision_code|decide|approv|apply|execut", re.IGNORECASE
)
"""P24.12: what a tool needs to decide on an action over MCP: a reject/decide name, a reason-code input."""


def decision_setters(tools: list[Any]) -> list[str]:
    """MCP tools that could reject, approve or apply an action, or set a rejection's reason code: a tool named
    for it, or an input schema field naming a reason code or a decision (U-02, ADR-0044)."""
    found = [t.name for t in tools if REJECT_SETTER.search(t.name)]
    found += [
        f"{tool.name}{key}"
        for tool in tools
        for key in _schema_keys(tool.input_schema or {})
        if REJECT_SETTER.search(key.rsplit(".", 1)[-1])
    ]
    return found


def test_no_mcp_tool_sets_a_reject_reason_code_and_the_agent_only_reads_it() -> None:
    """P24.12: only the human sets a rejection's code in the panel; ``actions_get`` reads it back."""
    import anyio
    from mcp.types import Tool

    from mia.app import create_app

    tools = anyio.run(create_app().state.mcp_server.list_tools)
    assert decision_setters(tools) == []
    (get,) = [t for t in tools if t.name == "actions_get"]
    keys = {k.rsplit(".", 1)[-1] for k in _schema_keys(get.output_schema or {})}
    assert {"reject_reason_code", "reject_reason"} <= keys
    planted = [
        Tool(name="actions_reject", input_schema={"type": "object"}),
        Tool(
            name="actions_note",
            input_schema={"type": "object", "properties": {"reason_code": {"type": "string"}}},
        ),
        Tool(name="actions_apply", input_schema={"type": "object"}),
    ]
    assert decision_setters([*tools, *planted]) == [
        "actions_reject",
        "actions_apply",
        "actions_note.reason_code",
    ]


# --- 4. the write credential: stored only by "Enable writes", read only by the dispatcher (D-13) -----------

MIA_PACKAGE = BACKEND / "mia"
WRITE_RECORD_NAME = "write_credential_record_id"
WRITE_RECORD_USERS = {
    "mia.state.connections": "defines the record and the writes_enabled check",
    "mia.panel_api.write_credentials": "the panel's Enable/Disable writes (mia.manage.write_credentials)",
    "mia.panel_api.connect_page": "MIA's credential page saves a write key there (P17.10)",
    "mia.manage.write_credentials": (
        "stores it for Enable writes and MIA's credential page (P17.10); Disable writes and Disconnect "
        "delete it, panel and MCP (P17.09)"
    ),
    "mia.panel_api.user_oauth": "the OAuth write sign-in stores its token there",
    "mia.panel_api.connections": "shows whether writes are enabled, never the value",
    "mia.state.project_deletion": "a project delete removes its own connections' records (P12.17)",
    "mia.app": "the dispatcher reads it to send an approved write",
    "mia.actions.recovery": "the writes:recovery harness enables writes for its fake connection",
    "mia.mcp.scope": "the isolation fixture site enables writes for its fake shared account",
    "mia.memory.screen": "screening matches a saved write key so no note holds it (P18.06); reads only",
    "mia.state.records": (
        "a sealed write key of a non-demo connection sets setup.real_data_seen (P21.04); matches the record "
        "ID only, never reads the value"
    ),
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
    assert {"mia.manage.write_credentials", "mia.app"} <= users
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


# --- 5. the write key comes only from the human on MIA's credential page (P17.10, D-13) --------------------


def test_write_key_link_stores_only_the_write_record(
    caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    """``connection_credential_link(purpose="write")`` sends the human to MIA's page for the write key.

    The page stores ``connection_write.<id>`` only (the read credential stays as it was), a non-ad source
    is refused, the write key is in no tool result, audit row or log, and a planted reference to the write
    record in ``mia.mcp.connection_tools`` fails the users check."""
    import logging

    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from mia.app import create_app
    from mia.connectors.meta_ads import MetaAdsConnector
    from mia.connectors.meta_ads.fake import DOCS_ACCOUNT, FakeMetaApi
    from mia.connectors.revenuecat.connector import RevenueCatConnector
    from mia.connectors.revenuecat.fake import FakeRevenueCatApi
    from mia.manage.connections import load_credential, replace_credential
    from mia.mcp.server import apply_public_url
    from mia.mcp.tokens import TokenStore
    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
    from mia.state import SqliteRecordStore
    from mia.state.connections import writes_enabled
    from mia.state.projects import ProjectStore
    from mia.state.schema import mcp_calls
    from mia.state.settings import set_public_url
    from mia.vault import Vault
    from tests.gates.test_secrets import leaks, new_canary

    origin = "https://mia.example.test"
    password = "a panel password for the gate"  # noqa: S105 - a test password
    read_key = "READ" + new_canary()
    write_key = "WRITE" + new_canary()
    account = f"act_{DOCS_ACCOUNT}"
    tool = "connection_credential_link"
    app = create_app()
    app.state.source_connectors = {
        "meta_ads": MetaAdsConnector(transport=FakeMetaApi(token=write_key)),
        "revenuecat": RevenueCatConnector(transport=FakeRevenueCatApi()),
    }
    caplog.set_level(logging.DEBUG)
    texts: list[str] = []
    with TestClient(app, base_url=origin) as client:
        engine = app.state.state_engine
        assert (
            client.post(
                "/api/auth/setup", json={"password": password, "code": setup_code(client)}
            ).status_code
            == 201
        )
        client.cookies.clear()
        set_public_url(engine, origin)
        apply_public_url(app.state.mcp_server, origin)
        vault = Vault(app.state.master_key.key, SqliteRecordStore(engine))
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id="prj-a")
        store.add_connection("conn-meta", source="meta_ads", level="account", display_name="Meta")
        store.bind("prj-a", "conn-meta", "ad_account", account)
        store.add_connection("conn-rc", source="revenuecat", level="account", display_name="RC")
        store.bind("prj-a", "conn-rc", "rc_project", "proj-a")
        read_credential = {"access_token": read_key, "ad_account_id": account}
        replace_credential(engine, vault, "conn-meta", read_credential)
        agent = TokenStore(engine).create("setup agent", scopes=["secrets"], projects=["prj-a"]).token

        def call(
            arguments: dict[str, object], state: str | None = None, *, refused: bool = False
        ) -> dict[str, object]:
            meta = {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "gate", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"url": {}}},
            }
            params: dict[str, object] = {"name": tool, "arguments": arguments, "_meta": meta}
            if state is not None:
                params["requestState"] = state
                params["inputResponses"] = {"credential": {"action": "accept"}}
            reply = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Authorization": f"Bearer {agent}",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": tool,
                },
            )
            texts.append(reply.text)
            if refused and reply.status_code == 400:
                return {"isError": True}  # the request state is bound to the arguments it was made for
            assert reply.status_code == 200, reply.text
            result: dict[str, object] = reply.json()["result"]
            return result

        # a source without write actions gets no write-key link
        refused = call({"project": "prj-a", "connection": "conn-rc", "purpose": "write"})
        assert refused.get("isError") is True, refused
        assert "write" in json.dumps(refused["content"])

        # the agent asks for the write key: one URL request on MIA's origin
        mine: dict[str, object] = {"project": "prj-a", "connection": "conn-meta", "purpose": "write"}
        asked = call(mine)
        assert asked["resultType"] == "input_required", asked
        [request] = asked["inputRequests"].values()  # type: ignore[attr-defined]
        link = request["params"]["url"].rsplit("/", 1)[1]
        state = str(asked["requestState"])
        assert call(mine, state)["structuredContent"]["outcome"] == "pending"  # type: ignore[index]
        # the read-key purpose cannot answer for the write link
        assert call({**mine, "purpose": "read"}, state, refused=True).get("isError") is True

        # the human signs in and the page asks for the write key
        assert client.post("/api/auth/login", json={"password": password}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        form = client.get(f"/api/connect/{link}")
        assert form.status_code == 200, form.text
        assert form.json()["write_key"] is True
        assert "access_token" in [f["name"] for f in form.json()["fields"]]
        # a key the source refuses is not saved and keeps the link
        wrong = client.post(
            f"/api/connect/{link}",
            json={"values": {"access_token": "NOPE" + new_canary(), "ad_account_id": account}},
            headers=headers,
        )
        texts.append(wrong.text)
        assert wrong.status_code == 422, wrong.text
        assert not writes_enabled(engine, "conn-meta")
        saved = client.post(
            f"/api/connect/{link}",
            json={"values": {"access_token": write_key, "ad_account_id": account}},
            headers=headers,
        )
        texts.append(saved.text)
        assert saved.status_code == 200, saved.text
        assert saved.json()["outcome"] == "saved_and_tested"
        assert (
            client.post(
                f"/api/connect/{link}",
                json={"values": {"access_token": write_key, "ad_account_id": account}},
                headers=headers,
            ).status_code
            == 404
        )  # single use

        # the write record holds the write key; the read credential is unchanged
        assert writes_enabled(engine, "conn-meta")
        assert load_credential(vault, "conn-meta") == read_credential
        done = call(mine, state)
        assert done["structuredContent"]["outcome"] == "saved_and_tested", done  # type: ignore[index]

        with engine.connect() as conn:
            rows = conn.execute(select(mcp_calls)).fetchall()
        assert rows
        texts += [json.dumps([str(v) for v in r]) for r in rows]
    texts += [r.getMessage() for r in caplog.records]
    texts += list(capfd.readouterr())
    assert leaks(texts, [write_key]) == []

    # a planted reference to the write record in the MCP tools fails the users check
    planted = "from mia.state.connections import write_credential_record_id\n"
    modules = _mia_modules()
    modules["mia.mcp.connection_tools"] += "\n" + planted
    assert "mia.mcp.connection_tools" in write_record_users(modules) - set(WRITE_RECORD_USERS)


# --- 6. guardrails over MCP only tighten (P17.24, S-05) ----------------------------------------------------


def _real_tree_contracts() -> str:
    """``lint-imports`` on the real tree for the two writes contracts: empty when they hold."""
    lint_imports = Path(sys.executable).with_name("lint-imports")
    contracts = [arg for c in WRITES_CONTRACTS for arg in ("--contract", c)]
    result = subprocess.run(  # noqa: S603 - fixed local executable
        [str(lint_imports), "--no-cache", *contracts],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    return "" if result.returncode == 0 else result.stdout + result.stderr


async def test_guardrails_over_mcp_only_tighten() -> None:
    """``guardrails_get`` shows the Guardrails page; ``guardrails_set`` applies only stricter values.

    Lowering a limit writes one ``write_setting_events`` row with the actor ``mcp:<token_id>``; raising it,
    enabling an action type and switching on change no setting, record no event and return the
    ``human_step_link(step=guardrails)`` page. Switching off takes effect: a later ``actions_propose`` is
    refused. A restricted token changes no installation-wide setting and no limit of a shared account (U-09).
    The writes contracts still hold on the real tree (the new code reaches neither approval nor executor)."""
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import CallToolResult

    from mia.actions.guardrails import LIMIT_DEFAULTS, GuardrailSettings
    from mia.mcp.action_tools import ActionToolService
    from mia.mcp.reader import Caller
    from mia.mcp.scope import CONNECTION, SOURCE, make_service
    from mia.mcp.server import build_server
    from tests.gates.test_isolation import FIXTURE

    admin = Caller("tok-admin", ("read", "propose", "admin"), None)
    restricted = Caller("tok-admin-p1", ("read", "propose", "admin"), ("p1",))
    reader = Caller("tok-reader", ("read",), ("p1",))
    page = "/actions/guardrails"
    site = make_service(FIXTURE)  # noqa: F811 - a local service, not the approval fixture
    try:
        server = build_server(actions=ActionToolService(site.proposals, site.reader))
        rules = site.proposals.guardrails()

        async def call(caller: Caller, tool: str, args: dict[str, Any]) -> dict[str, Any]:
            marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
            try:
                result = await server.call_tool(tool, args)
            finally:
                auth_context_var.reset(marker)
            assert isinstance(result, CallToolResult)
            assert not result.is_error, result.content
            data: dict[str, Any] = dict(result.structured_content or {})
            assert list(data)[:2] == ["provenance", "untrusted"]  # U-03, S-08
            return data

        async def refused(caller: Caller, tool: str, args: dict[str, Any]) -> str:
            marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
            try:
                with pytest.raises(ToolError) as info:
                    await server.call_tool(tool, args)
            finally:
                auth_context_var.reset(marker)
            return str(info.value)

        def state() -> tuple[GuardrailSettings, int]:
            return rules.settings(), len(rules.events())

        # the page as the panel shows it, for a read-only token of the project
        got = await call(reader, "guardrails_get", {"project": "p1"})
        assert got["master_switch"] is True  # the fixture turned writes on
        limits = {item["name"]: item for item in got["limits"]}
        assert limits["actions_applied_per_day"] == {
            "name": "actions_applied_per_day",
            "value": LIMIT_DEFAULTS["actions_applied_per_day"],
            "default": LIMIT_DEFAULTS["actions_applied_per_day"],
            "min": 1,
            "max": 1000,
            "percent": False,
        }
        assert str(got["guardrails_page"]).endswith(page)
        # P24.43: guardrails_get says what the panel body says about connecting and the demo sandbox
        from mia.manage.guardrails import write_settings

        body = write_settings(site.proposals, None)
        assert [(p["platform"], p["connectable"], p["demo"]) for p in got["platforms"]] == [
            (p.platform, p.connectable, p.demo) for p in body.platforms
        ]
        assert {p["platform"]: p["connectable"] for p in got["platforms"]} == {
            "google_ads": True,
            "meta_ads": False,
            "apple_ads": True,
            "tiktok_ads": False,
        }
        assert "no admin scope" in await refused(
            reader, "guardrails_set", {"project": "p1", "change": {"setting": "master_switch", "on": False}}
        )

        # lowering a limit applies: one event with the MCP actor
        _, events = state()
        lowered = await call(
            admin,
            "guardrails_set",
            {"project": "p1", "change": {"setting": "limit", "name": "actions_applied_per_day", "value": 20}},
        )
        assert lowered["outcome"] == "applied"
        assert rules.settings().limits["actions_applied_per_day"] == 20
        new = rules.events()[events:]
        assert len(new) == 1
        assert new[0]["actor"] == "mcp:tok-admin"
        assert new[0]["setting"] == "writes.limits:actions_applied_per_day"
        assert lowered["events"][0]["actor"] == "mcp:tok-admin"

        # raising it, enabling an action type and a first account limit change nothing and give the page
        for change in (
            {"setting": "limit", "name": "actions_applied_per_day", "value": 40},
            {"setting": "enablement", "platform": SOURCE, "action_type": "set_daily_budget", "on": True},
            {"setting": "account_limit", "connection_id": CONNECTION, "amount": "10.00", "currency": "USD"},
        ):
            before = state()
            answer = await call(admin, "guardrails_set", {"project": "p1", "change": change})
            assert answer["outcome"] == "human", change
            step = answer["human_step"]
            assert step["step"] == "guardrails", change
            assert str(step["url"]).endswith(page), change
            assert state() == before, change

        # a bad value is a tool error naming the rule, and changes nothing
        before = state()
        bad = {"setting": "limit", "name": "actions_applied_per_day", "value": 0}
        assert "from 1 to 1000" in await refused(admin, "guardrails_set", {"project": "p1", "change": bad})
        assert state() == before

        # a restricted token changes no installation-wide setting and no limit of the shared account
        off = {"setting": "master_switch", "on": False}
        assert "all-projects token" in await refused(
            restricted, "guardrails_set", {"project": "p1", "change": off}
        )
        shared = {
            "setting": "account_limit",
            "connection_id": CONNECTION,
            "amount": "1.00",
            "currency": "USD",
        }
        assert "all-projects token" in await refused(
            restricted, "guardrails_set", {"project": "p1", "change": shared}
        )
        assert state() == before

        # switching off takes effect at once; a later proposal is refused
        _, events = state()
        switched = await call(admin, "guardrails_set", {"project": "p1", "change": off})
        assert switched["outcome"] == "applied"
        assert switched["master_switch"] is False
        assert rules.settings().master_switch is False
        assert [e["actor"] for e in rules.events()[events:]] == ["mcp:tok-admin"]
        # P24.09: the switch history names the change, newest first (time, from, to, actor)
        history = (await call(reader, "guardrails_get", {"project": "p1"}))["switch_history"]
        newest = history[0]
        assert (newest["from_on"], newest["to_on"], newest["actor"]) == (True, False, "mcp:tok-admin")
        assert history[0]["at"] == rules.events()[-1]["at"]
        assert switched["switch_history"] == history
        pause = {"source": SOURCE, "entity": "campaign/c-alpha", "action_type": "set_status"}
        proposal = {"project": "p1", "actions": [{**pause, "params": {"status": "paused"}}], "rationale": "x"}
        assert "master switch is off" in await refused(admin, "actions_propose", proposal)

        # switching on again is the human's step
        before = state()
        on = await call(
            admin, "guardrails_set", {"project": "p1", "change": {"setting": "master_switch", "on": True}}
        )
        assert on["outcome"] == "human"
        assert on["master_switch"] is False
        assert state() == before
    finally:
        site.close()

    # the writes contracts still hold on the real tree
    assert _real_tree_contracts() == ""
