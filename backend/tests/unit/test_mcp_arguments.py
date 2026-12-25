# SPDX-License-Identifier: AGPL-3.0-only

"""P24.86: ``mia.mcp.arguments`` names what a tool expects instead of raw validation text.

``refuse_unknown`` refuses an argument the tool does not take, by name, with the closest name and the
arguments the tool takes; ``explain`` turns a pydantic ``ValidationError`` from argument validation into one
English sentence per error (missing, wrong type, out of range, a nested list item), never the pydantic URL
and never a value that looks like a secret (U-08, S-01).
"""

from typing import Annotated, Any

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.tools.base import Tool
from pydantic import Field, ValidationError

from mia.mcp.arguments import explain, refuse_unknown

# A planted canary, not a key. The marker is split so the repository's secret scan does not read this file
# as holding one; the value at run time is the whole PEM block.
_MARK = "PRIVATE " + "KEY"
PEM = f"-----BEGIN {_MARK}-----\nMIGTAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBHkwdwIBAQQg\n-----END {_MARK}-----"


def _tool() -> Tool:
    server = MCPServer("t")

    @server.tool()
    def repo_search(
        project: str,
        pattern: str,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        slugs: list[str] | None = None,
        exact: bool = False,
    ) -> dict[str, Any]:
        return {}

    tool = server._tool_manager.get_tool("repo_search")
    assert tool is not None
    return tool


def _error(arguments: dict[str, Any]) -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        _tool().fn_metadata.validate_arguments(arguments)
    return caught.value


def _explain(arguments: dict[str, Any]) -> str:
    tool = _tool()
    return explain(tool.name, _error(arguments), tool.parameters, arguments)


def _assert_clean(text: str) -> None:
    assert "pydantic" not in text
    assert "validation error for" not in text
    assert "errors.pydantic.dev" not in text
    assert "input_value" not in text


def test_a_missing_argument_is_named_with_its_type() -> None:
    text = _explain({"project": "p"})
    assert text.startswith("repo_search: ")
    assert "`pattern` is missing (string, required)" in text
    _assert_clean(text)


def test_a_missing_argument_names_the_argument_sent_instead() -> None:
    text = _explain({"project": "p", "query": "paywall"})
    assert "`pattern` is missing (string, required); you sent `query`, which this tool does not take" in text
    _assert_clean(text)


def test_a_wrong_type_names_the_type_and_what_was_sent() -> None:
    text = _explain({"project": "p", "pattern": "x", "limit": "ten"})
    assert '`limit` must be an integer (you sent "ten")' in text
    _assert_clean(text)
    text = _explain({"project": "p", "pattern": "x", "exact": "maybe"})
    assert '`exact` must be a boolean (you sent "maybe")' in text


def test_an_out_of_range_value_names_the_bound() -> None:
    assert "`limit` must be at most 200 (you sent 1000)" in _explain(
        {"project": "p", "pattern": "x", "limit": 1000}
    )
    assert "`limit` must be at least 1 (you sent 0)" in _explain({"project": "p", "pattern": "x", "limit": 0})


def test_a_nested_list_item_is_named_by_its_position() -> None:
    text = _explain({"project": "p", "pattern": "x", "slugs": ["a", 7]})
    assert "`slugs[1]` must be a string (you sent 7)" in text
    _assert_clean(text)


def test_several_errors_give_one_sentence_each() -> None:
    text = _explain({"limit": "ten"})
    assert "`project` is missing (string, required)" in text
    assert "`pattern` is missing (string, required)" in text
    assert '`limit` must be an integer (you sent "ten")' in text
    assert text.count("; ") >= 2


def test_a_secret_shaped_value_is_never_echoed() -> None:
    text = _explain({"project": "p", "pattern": "x", "limit": PEM})
    assert "`limit` must be an integer" in text
    assert "BEGIN" not in text
    assert "MIGT" not in text
    token = "mia_" + "Ab3" * 15
    text = _explain({"project": "p", "pattern": "x", "exact": token})
    assert token not in text
    assert "mia_" not in text


def test_a_long_value_is_cut_short() -> None:
    text = _explain({"project": "p", "pattern": "x", "limit": "9" * 500 + "x"})
    assert len(text) < 300


def test_an_unknown_argument_is_refused_by_name_with_what_the_tool_takes() -> None:
    tool = _tool()
    text = refuse_unknown(tool.name, tool.parameters, {"project": "p", "pattern": "x", "since": "2025-01-01"})
    assert text == (
        "repo_search: unknown argument `since`; this tool takes: exact, limit, pattern (required), "
        "project (required), slugs"
    )


def test_an_unknown_argument_names_the_closest_and_the_missing_one() -> None:
    tool = _tool()
    text = refuse_unknown(tool.name, tool.parameters, {"project": "p", "patern": "x"})
    assert text is not None
    assert "unknown argument `patern` (closest: `pattern`)" in text
    assert "`pattern` is missing (string, required)" in text
    assert "this tool takes: " in text
    several = refuse_unknown(tool.name, tool.parameters, {"project": "p", "pattern": "x", "b": 1, "a": 2})
    assert several is not None
    assert "unknown arguments `a`, `b`;" in several


def test_known_arguments_pass() -> None:
    tool = _tool()
    assert refuse_unknown(tool.name, tool.parameters, {"project": "p", "pattern": "x", "limit": 3}) is None
    assert refuse_unknown(tool.name, tool.parameters, {}) is None
