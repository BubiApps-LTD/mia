# SPDX-License-Identifier: AGPL-3.0-only

"""MIA's own small OAuth 2.1 authorization server for remote MCP clients (P10, ADR-0018, docs/mcp/server.md).

``mia.oauth.server``: metadata (RFC 9728, RFC 8414), the authorization and token endpoints (PKCE, RFC 8707,
RFC 9207) and the MCP resource side; ``mia.oauth.store``: codes, grants and tokens in ``state.sqlite``;
``mia.oauth.clients``: the client model (registration is P10.02).
"""
