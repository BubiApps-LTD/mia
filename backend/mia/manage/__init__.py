# SPDX-License-Identifier: AGPL-3.0-only

"""Shared management logic that both the panel API and the MCP server call (P16.04, R-MCP, ADR-0046).

A panel route's logic lives here so its MCP tool runs the very same steps. This package never imports
``mia.panel_api`` (the panel calls it, not the other way round) and, because it is reachable from ``mia.mcp``,
never imports the approval service or the executor (``writes-mcp-no-approval``, U-02).
"""
