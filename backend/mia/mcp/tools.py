# SPDX-License-Identifier: AGPL-3.0-only

"""MCP tool registry and the U-02 tool-name check used by writes:guard.

The server (P3) registers every tool here; ``tools/list`` is built from this registry. Approval and
execution happen only in the panel, so no tool name may contain an approve/execute word
(docs/mcp/tools.md: ``actions_approve`` / ``actions_execute`` are deliberately absent).
"""

import re

TOOLS: tuple[str, ...] = (
    "mia_overview",
    "projects_list",
    "project_resolve",
    "project_overview",
    "catalog_list",
    "catalog_describe",
    "sql_query",
    "sql_page",
    "sync_status",
    "entity_history",
    "source_query_ga4",
    "sync_request",
    "repo_list",
    "repo_tree",
    "repo_search",
    "repo_read",
    "repo_log",
    "actions_capabilities",
    "actions_list",
    "actions_get",
    "live_entity_get",
    "actions_propose",
    "actions_cancel",
    "connection_test",
)
"""Registered tool names: the read tools (P3.07, ``mia.mcp.read_tools.READ_TOOLS``),
``source_query_ga4`` (P5.02, ``mia.mcp.ga4_tool``), ``sync_request`` (P8.02, ``mia.mcp.sync_tool``) and the
repo tools (P8.03, ``mia.mcp.repo_tools.REPO_TOOLS``) and the proposal tools (P9.01,
``mia.mcp.action_tools.ACTIONS_TOOLS``, with ``live_entity_get``, P9.18) and ``connection_test`` (P16.04,
``mia.mcp.connection_tools``)."""

FORBIDDEN_WORDS = frozenset(
    {
        "approve",
        "approved",
        "approval",
        "approvals",
        "apply",
        "execute",
        "executes",
        "execution",
        "executor",
        "dispatch",
    }
)

_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


def tool_names() -> list[str]:
    """Names of the registered MCP tools, in registration order."""
    return list(TOOLS)


def forbidden_tool_names(names: list[str]) -> list[str]:
    """Return the tool names that contain an approve/execute word token (snake_case or camelCase)."""
    return [n for n in names if {w.lower() for w in _WORD.findall(n)} & FORBIDDEN_WORDS]
