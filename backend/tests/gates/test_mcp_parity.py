# SPDX-License-Identifier: AGPL-3.0-only

"""mcp:parity gate (P16.18, R-MCP, ADR-0046): the panel ⇄ MCP parity table is checked against the real tree.

``docs/mcp/panel-parity.md`` maps every panel API operation, setup wizard step and ``mia`` CLI command to
its MCP tool, a planned task or a documented exception. This suite fails when:

1. the first table's (method, path) set differs from the app's OpenAPI (live and the committed
   ``panel/openapi.json``), a route is listed twice, or a Note does not start with its ``operationId``;
2. a row's status breaks its rule: ``covered`` names a tool that is not live, ``planned`` links no open
   P16/P17 task (a checked task with a ``planned`` row is stale), ``exception`` lacks ``panel-only:`` /
   ``shell only:`` with a reason from the closed list and an ADR link;
3. the second table misses a ``mia`` subcommand of ``mia.cli._parser`` or a wizard step of
   ``docs/panel/panel.md``, or names a command that does not exist (unless ``(new)`` with an open task);
4. a live tool has no row in the ``docs/mcp/tools.md`` tool table or is missing from ``mia://guide/tools``;
5. ``mia.mcp.tools.TOOLS`` differs from the live ``tools/list`` names (``writes:guard`` reads ``TOOLS``);
6. ``docs/mcp/tool-schemas.md`` differs by one byte from ``mia.mcp.docgen.render`` of the live tools
   (P16.19; refresh with ``uv run mia dev mcp-docs --write``);
7. strict since P17.33: any row of either table still says ``planned`` (new panel work lands with its tool
   or an exception row in the same change), or a live tool is named neither in the generated
   ``mia/mcp/instructions.md`` snapshot nor in ``mia://guide/tools``. Since P21.05 the instructions name the
   tools through their pointer to ``mia://guide/tools`` (ADR-0046: "in the generated instructions or
   guide"), so the snapshot must hold that pointer.
"""

import argparse
import json
import math
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi.openapi.utils import get_openapi
from mcp.types import Tool

from mia.app import create_app
from mia.cli import _parser
from mia.mcp import docgen
from mia.mcp.guide import TOOLS_GUIDE_URI, tools_markdown
from mia.mcp.tools import TOOLS

ROOT = Path(__file__).resolve().parents[3]
PARITY = ROOT / "docs" / "mcp" / "panel-parity.md"
TOOLS_DOC = ROOT / "docs" / "mcp" / "tools.md"
PANEL_DOC = ROOT / "docs" / "panel" / "panel.md"
TODO = ROOT / "TODO.md"
TODO_ARCHIVE = ROOT / "docs" / "todo" / "archive.md"
"""Closed tasks move here from TODO.md; a task found in both counts as TODO.md says."""
COMMITTED_OPENAPI = ROOT / "panel" / "openapi.json"
INSTRUCTIONS = ROOT / "backend" / "mia" / "mcp" / "instructions.md"

STATUSES = frozenset({"covered", "planned", "exception"})
REASONS = ("approval", "session", "secret-entry page", "static asset", "host authority", "developer tool")
METHODS = frozenset({"get", "post", "put", "patch", "delete"})
_EXCEPTION = re.compile(r"(panel-only|shell only): (" + "|".join(map(re.escape, REASONS)) + r")\b")
_TASK = re.compile(r"\[(P1[67]\.\d{2})\]")
_TICKED = re.compile(r"^- \[([ x])\] .*?\*\*(P\d+\.\d{2}) —", re.MULTILINE)
_CODE = re.compile(r"`([^`]+)`")


@dataclass(frozen=True)
class Row:
    cells: dict[str, str]
    line: int

    def __getitem__(self, column: str) -> str:
        return self.cells[column]


@dataclass(frozen=True)
class Tree:
    """The facts the gate compares the docs with (paths overridable so a test can plant a drift)."""

    parity: str
    tools_doc: str
    panel_doc: str
    todo: str
    """The archive of closed tasks, then TODO.md (so a task still in TODO.md wins)."""
    tool_schemas: str
    instructions: str


def _split(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def tables(markdown: str) -> list[list[Row]]:
    """Every pipe table of a Markdown page, as rows keyed by the header cells."""
    found: list[list[Row]] = []
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        if (
            lines[i].startswith("|")
            and i + 1 < len(lines)
            and re.fullmatch(r"\|(\s*:?-+:?\s*\|)+", lines[i + 1])
        ):
            header = _split(lines[i])
            rows: list[Row] = []
            i += 2
            while i < len(lines) and lines[i].startswith("|"):
                cells = _split(lines[i])
                assert len(cells) == len(header), (
                    f"line {i + 1}: {len(cells)} cells, header has {len(header)}"
                )
                rows.append(Row(dict(zip(header, cells, strict=True)), i + 1))
                i += 1
            found.append(rows)
        else:
            i += 1
    return found


def ticked(todo: str) -> dict[str, bool]:
    return {task: mark == "x" for mark, task in _TICKED.findall(todo)}


def _code(cell: str) -> list[str]:
    return _CODE.findall(cell)


def _tool_names(cell: str) -> list[str]:
    """Backticked tool names of an MCP column: ``name``, ``name(arg=…)``; resource URIs are skipped."""
    return [
        token.split("(")[0] for token in _code(cell) if "://" not in token and re.match(r"^[a-z_]+", token)
    ]


def live_operations() -> dict[tuple[str, str], str]:
    """(METHOD, path) → operationId of the app's panel API, from FastAPI's own route walk."""
    app = create_app()
    document = get_openapi(title="probe", version="0", routes=app.routes)
    return _operations(document)


def _operations(document: dict[str, Any]) -> dict[tuple[str, str], str]:
    return {
        (method.upper(), path): operation.get("operationId", "")
        for path, item in document["paths"].items()
        if path.startswith(("/api/", "/connect/", "/confirm/", "/admin-setup/", "/reveal/", "/review/"))
        for method, operation in item.items()
        if method in METHODS
    }


def live_tools(tmp: Path) -> list[Tool]:
    """The tools ``tools/list`` serves, from the server the app mounts at /mcp."""
    app = create_app(data_dir=tmp)
    server = app.state.mcp_server

    async def listing() -> list[Tool]:
        return list(await server.list_tools())

    return anyio.run(listing)


def cli_commands() -> set[str]:
    """Every ``mia`` subcommand, nested ones as ``group sub`` (``mcp-token create``)."""

    def walk(parser: argparse.ArgumentParser, prefix: str) -> Iterator[str]:
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, sub in action.choices.items():
                    nested = list(walk(sub, f"{prefix}{name} "))
                    yield from nested or [f"{prefix}{name}"]

    return set(walk(_parser(), ""))


def wizard_steps(panel_doc: str) -> dict[int, str]:
    section = panel_doc.split("## Setup wizard", 1)[1].split("\n## ", 1)[0]
    return {int(n): name for n, name in re.findall(r"^(\d+)\. \*\*([^*]+?):?\*\*", section, re.MULTILINE)}


# --- the checks -------------------------------------------------------------------------------------------


def check_operations(
    rows: list[Row], live: dict[tuple[str, str], str], committed: dict[tuple[str, str], str]
) -> list[str]:
    problems: list[str] = []
    listed = Counter((r["Method"], r["Route"].strip("`")) for r in rows)
    problems += [f"route listed {n} times: {m} {p}" for (m, p), n in sorted(listed.items()) if n > 1]
    problems += [f"unmapped operation (no parity row): {m} {p}" for m, p in sorted(set(live) - set(listed))]
    problems += [
        f"parity row for a route the app does not serve: {m} {p}" for m, p in sorted(set(listed) - set(live))
    ]
    problems += [
        f"panel/openapi.json differs from the app at: {m} {p}"
        for m, p in sorted({k for k in live if k[1].startswith("/api/")} ^ set(committed))
    ]  # the committed document is the panel router only; the /connect/, /confirm/, /admin-setup/, /reveal/
    # and /review/ page shells are not
    for row in rows:
        key = (row["Method"], row["Route"].strip("`"))
        if key in live and not row["Note"].startswith(f"`{live[key]}`:"):
            problems.append(f"line {row.line}: Note must start with `{live[key]}`:")
    return problems


def check_status(rows: list[Row], tool_column: str, live: set[str], tasks: dict[str, bool]) -> list[str]:
    problems: list[str] = []
    for row in rows:
        status, where = row["Status"], f"line {row.line}"
        linked = _TASK.findall(row["Task"])
        if status not in STATUSES:
            problems.append(f"{where}: status {status!r} is not one of {sorted(STATUSES)}")
        elif status == "covered":
            names = _tool_names(row[tool_column])
            missing = [n for n in names if n not in live]
            if missing:
                problems.append(f"{where}: covered row names tools that are not live: {missing}")
            if not names and "mia://" not in row[tool_column]:
                problems.append(f"{where}: covered row names no live tool or resource")
        elif status == "planned":
            if not linked:
                problems.append(f"{where}: planned row links no P16/P17 task")
            elif unknown := [t for t in linked if t not in tasks]:
                problems.append(f"{where}: planned row links tasks missing from TODO.md: {unknown}")
            elif all(tasks[t] for t in linked):
                problems.append(f"{where}: stale planned row: {', '.join(linked)} checked in TODO.md")
        else:
            note = row["Note"]
            if not _EXCEPTION.search(note):
                problems.append(
                    f"{where}: exception Note needs `panel-only:`/`shell only:` + one of {REASONS}"
                )
            if "architecture/adr/" not in note:
                problems.append(f"{where}: exception Note needs an ADR link")
    return problems


def check_second_table(
    rows: list[Row], commands: set[str], steps: dict[int, str], tasks: dict[str, bool]
) -> list[str]:
    problems: list[str] = []
    named: set[str] = set()
    wizard: set[int] = set()
    for row in rows:
        item = row["Item"]
        if row["Kind"] == "CLI command":
            words = [w for w in _code(item)[0].split() if not w.startswith("-")]
            assert words[0] == "mia", f"line {row.line}: CLI item must start with `mia`"
            command = " ".join(words[1:])
            named.add(command)
            linked = _TASK.findall(row["Task"])
            if command not in commands and not (
                "(new)" in item and any(not tasks.get(t, True) for t in linked)
            ):
                problems.append(f"line {row.line}: `mia {command}` is not a subcommand of mia.cli._parser")
        elif row["Kind"] == "wizard step":
            match = re.match(r"Wizard (\d+) ", item)
            assert match, f"line {row.line}: wizard item must read 'Wizard N …'"
            wizard.add(int(match[1]))
        else:
            problems.append(f"line {row.line}: unknown kind {row['Kind']!r}")
    problems += [f"CLI command without a parity row: mia {c}" for c in sorted(commands - named)]
    problems += [f"wizard step without a parity row: {n} {steps[n]}" for n in sorted(set(steps) - wizard)]
    problems += [
        f"parity row for a wizard step panel.md does not have: {n}" for n in sorted(wizard - set(steps))
    ]
    return problems


def check_tool_docs(live: list[Tool], tools_doc: str) -> list[str]:
    documented = {name for row in tables(tools_doc)[0] for name in _code(row["Tool"])}
    guide = tools_markdown(live)
    problems = [
        f"undocumented tool (no docs/mcp/tools.md row): {t.name}" for t in live if t.name not in documented
    ]
    problems += [
        f"tool missing from mia://guide/tools: {t.name}" for t in live if f"- `{t.name}`:" not in guide
    ]
    return problems


def check_registry(live: list[Tool]) -> list[str]:
    names = [t.name for t in live]
    problems = [f"mia.mcp.tools.TOOLS lists {n} twice" for n, c in Counter(TOOLS).items() if c > 1]
    problems += [f"live tool missing from mia.mcp.tools.TOOLS: {n}" for n in sorted(set(names) - set(TOOLS))]
    problems += [
        f"mia.mcp.tools.TOOLS names a tool that is not live: {n}" for n in sorted(set(TOOLS) - set(names))
    ]
    return problems


def check_tool_schemas(live: list[Tool], committed: str) -> list[str]:
    # P21.06: rendered with the committed size line's date, so only a changed size or schema differs
    rendered = docgen.render(live, docgen.measured_on(committed))
    if committed == rendered:
        return []
    old, new = committed.splitlines(), rendered.splitlines()
    first = next(
        (i for i, (a, b) in enumerate(zip(old, new, strict=False)) if a != b), min(len(old), len(new))
    )
    return [
        f"docs/mcp/tool-schemas.md differs from the live tool schemas at line {first + 1}; "
        "run `uv run mia dev mcp-docs --write` in backend/"
    ]


def check_strict(first: list[Row], second: list[Row]) -> list[str]:
    """P17.33: no ``planned`` row is left in either table; a new route or command needs its tool now."""
    return [
        f"line {row.line}: planned row (strict since P17.33): land the tool or an exception row"
        for row in [*first, *second]
        if row["Status"] == "planned"
    ]


def check_instructions(live: list[Tool], instructions: str, guide: str | None = None) -> list[str]:
    """Every live tool is named in the instructions or in ``mia://guide/tools``, and the instructions point
    to that guide (P21.05: the per-scope tool list left the instructions for the pointer)."""
    guide = tools_markdown(live) if guide is None else guide
    problems = []
    if f"`{TOOLS_GUIDE_URI}`" not in instructions:
        problems.append(
            f"the generated instructions (mia/mcp/instructions.md) do not point to {TOOLS_GUIDE_URI}"
        )
    problems += [
        f"tool missing from the generated instructions and {TOOLS_GUIDE_URI}: {t.name}"
        for t in live
        if f"`{t.name}`" not in instructions and f"`{t.name}`" not in guide
    ]
    return problems


def parity_problems(
    tree: Tree,
    tools: list[Tool],
    operations: dict[tuple[str, str], str],
    committed: dict[tuple[str, str], str],
) -> list[str]:
    first, second = tables(tree.parity)
    tasks = ticked(tree.todo)
    live = {t.name for t in tools}
    return [
        *check_operations(first, operations, committed),
        *check_status(first, "MCP tool", live, tasks),
        *check_status(second, "MCP path", live, tasks),
        *check_second_table(second, cli_commands(), wizard_steps(tree.panel_doc), tasks),
        *check_tool_docs(tools, tree.tools_doc),
        *check_registry(tools),
        *check_tool_schemas(tools, tree.tool_schemas),
        *check_strict(first, second),
        *check_instructions(tools, tree.instructions),
    ]


# --- tests ------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def facts(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return {
        "tools": live_tools(tmp_path_factory.mktemp("parity")),
        "operations": live_operations(),
        "committed": _operations(json.loads(COMMITTED_OPENAPI.read_text(encoding="utf-8"))),
        "tree": Tree(
            parity=PARITY.read_text(encoding="utf-8"),
            tools_doc=TOOLS_DOC.read_text(encoding="utf-8"),
            panel_doc=PANEL_DOC.read_text(encoding="utf-8"),
            todo=TODO_ARCHIVE.read_text(encoding="utf-8") + "\n" + TODO.read_text(encoding="utf-8"),
            tool_schemas=(
                docgen.TOOL_SCHEMAS_DOC.read_text(encoding="utf-8")
                if docgen.TOOL_SCHEMAS_DOC.is_file()
                else ""
            ),
            instructions=INSTRUCTIONS.read_text(encoding="utf-8"),
        ),
    }


def _problems(facts: dict[str, Any], tree: Tree | None = None) -> list[str]:
    return parity_problems(tree or facts["tree"], facts["tools"], facts["operations"], facts["committed"])


def test_every_operation_and_tool_is_mapped(facts: dict[str, Any]) -> None:
    assert _problems(facts) == []


def test_a_deleted_operation_row_fails(facts: dict[str, Any]) -> None:
    tree: Tree = facts["tree"]
    parity = re.sub(r"^\| POST \| `/api/projects` \|.*\n", "", tree.parity, count=1, flags=re.MULTILINE)
    assert parity != tree.parity
    problems = _problems(facts, replace(tree, parity=parity))
    assert "unmapped operation (no parity row): POST /api/projects" in problems


def test_an_undocumented_tool_fails(facts: dict[str, Any]) -> None:
    tree: Tree = facts["tree"]
    tools_doc = re.sub(r"^\| `connection_test` \|.*\n", "", tree.tools_doc, count=1, flags=re.MULTILINE)
    assert tools_doc != tree.tools_doc
    problems = _problems(facts, replace(tree, tools_doc=tools_doc))
    assert "undocumented tool (no docs/mcp/tools.md row): connection_test" in problems


def test_a_planned_row_whose_task_is_checked_fails(facts: dict[str, Any]) -> None:
    # P17.21 built the last planned row's tool, so the probe plants one: its row back on `planned` while
    # its task is checked
    tree: Tree = facts["tree"]
    covered = "| `mia mcp-token create` | CLI command | `mcp_token_create` | admin | covered |"
    assert covered in tree.parity
    parity = tree.parity.replace(covered, covered.replace("| covered |", "| planned |"), 1)
    todo = re.sub(r"^- \[ \] (.*?\*\*P17\.21 —)", r"- [x] \1", tree.todo, count=1, flags=re.MULTILINE)
    assert re.search(r"^- \[x\] .*?\*\*P17\.21 —", todo, flags=re.MULTILINE)
    problems = _problems(facts, replace(tree, parity=parity, todo=todo))
    assert any("stale planned row: P17.21" in p for p in problems), problems


def test_a_drifted_tool_registry_fails(facts: dict[str, Any]) -> None:
    live = [t for t in facts["tools"] if t.name != "setup_step"]
    assert "mia.mcp.tools.TOOLS names a tool that is not live: setup_step" in check_registry(live)


def test_an_exception_without_reason_or_adr_fails(facts: dict[str, Any]) -> None:
    tree: Tree = facts["tree"]
    parity = tree.parity.replace(
        "`logout`: panel-only: session ([ADR-0046](../architecture/adr/", "`logout`: no reason (", 1
    )
    assert parity != tree.parity
    problems = _problems(facts, replace(tree, parity=parity))
    assert sum("exception Note needs" in p for p in problems) == 2, problems


def test_a_missing_cli_command_row_fails(facts: dict[str, Any]) -> None:
    tree: Tree = facts["tree"]
    parity = re.sub(r"^\| `mia restore` \|.*\n", "", tree.parity, count=1, flags=re.MULTILINE)
    assert parity != tree.parity
    problems = _problems(facts, replace(tree, parity=parity))
    assert "CLI command without a parity row: mia restore" in problems


def test_tool_schema_docs_match_the_live_schemas(facts: dict[str, Any]) -> None:
    tools: list[Tool] = facts["tools"]
    committed: str = facts["tree"].tool_schemas
    assert check_tool_schemas(tools, committed) == []
    # `mia dev mcp-docs --write` renders from build_server with every service; it must list the same tools
    assert docgen.render(docgen.list_tools()) == docgen.render(tools)
    for tool in tools:
        assert committed.count(docgen.begin_marker(tool.name)) == 1
        assert committed.count(docgen.end_marker(tool.name)) == 1


def test_a_new_input_field_makes_the_schema_docs_stale(facts: dict[str, Any]) -> None:
    tools: list[Tool] = facts["tools"]
    schema = json.loads(json.dumps(next(t for t in tools if t.name == "sync_status").input_schema))
    schema["properties"]["planted_field"] = {"type": "string", "description": "test only"}
    drifted = [t.model_copy(update={"input_schema": schema}) if t.name == "sync_status" else t for t in tools]
    problems = check_tool_schemas(drifted, facts["tree"].tool_schemas)
    assert len(problems) == 1, problems
    assert "docs/mcp/tool-schemas.md differs" in problems[0]
    assert check_tool_schemas(drifted, docgen.render(drifted)) == []


def test_a_new_tool_changes_the_measured_size_and_makes_the_schema_docs_stale(facts: dict[str, Any]) -> None:
    """P21.06 (J-28): the header's `tools/list` size follows the live list; a stale number fails the check."""
    tools: list[Tool] = facts["tools"]
    committed: str = facts["tree"].tool_schemas
    measured = docgen.measured_on(committed)
    assert measured is not None, "docs/mcp/tool-schemas.md has no `tools/list` size line"
    size = docgen.tools_list_bytes(tools)
    assert f"`tools/list`: {size:,} bytes, about {math.ceil(size / 3):,} tokens" in committed
    stub = Tool(name="zz_stub_tool", description="test only", input_schema={"type": "object"})
    grown = [*tools, stub]
    assert docgen.tools_list_bytes(grown) > size
    planted = committed + f"\n## {stub.name}\n"  # even with the tool's own section, the size line is stale
    assert check_tool_schemas(grown, planted) != []
    rewritten = docgen.render(grown, measured)
    assert check_tool_schemas(grown, rewritten) == []
    assert docgen.size_line(grown, measured) in rewritten
    # the committed page does not change from one day to the next
    assert docgen.render(tools, measured) == committed


def test_no_planned_rows_remain(facts: dict[str, Any]) -> None:
    first, second = tables(facts["tree"].parity)
    planned = [row.line for row in [*first, *second] if row["Status"] == "planned"]
    assert planned == [], f"planned rows at lines {planned}"
    assert check_instructions(facts["tools"], facts["tree"].instructions) == []


def test_a_planned_row_with_an_open_task_fails_strict(facts: dict[str, Any]) -> None:
    # P17.33 deliberate red: a new route row on `planned` whose task is still open passed before strict mode
    tree: Tree = facts["tree"]
    covered = "| `mia mcp-token create` | CLI command | `mcp_token_create` | admin | covered |"
    assert covered in tree.parity
    parity = tree.parity.replace(covered, covered.replace("| covered |", "| planned |"), 1)
    todo = re.sub(r"^- \[x\] (.*?\*\*P17\.21 —)", r"- [ ] \1", tree.todo, count=1, flags=re.MULTILINE)
    assert re.search(r"^- \[ \] .*?\*\*P17\.21 —", todo, flags=re.MULTILINE)
    problems = _problems(facts, replace(tree, parity=parity, todo=todo))
    assert any("planned row (strict since P17.33)" in p for p in problems), problems
    assert not any("stale planned row" in p for p in problems), problems


def test_a_tool_missing_from_the_instructions_fails(facts: dict[str, Any]) -> None:
    tools = facts["tools"]
    instructions = facts["tree"].instructions
    # P21.05: the instructions name the tools through mia://guide/tools; without the pointer the gate fails
    unpointed = instructions.replace(f"`{TOOLS_GUIDE_URI}`", "the tools guide")
    assert check_instructions(tools, unpointed) == [
        "the generated instructions (mia/mcp/instructions.md) do not point to mia://guide/tools"
    ]
    # a live tool named neither in the instructions nor in the guide fails
    guide = tools_markdown(tools).replace("`sync_status`", "`sync_state`")
    renamed = instructions.replace("`sync_status`", "`sync_state`")
    assert check_instructions(tools, renamed, guide) == [
        "tool missing from the generated instructions and mia://guide/tools: sync_status"
    ]
    # named in either one is enough
    assert check_instructions(tools, instructions, guide) == []
    assert check_instructions(tools, renamed) == []
