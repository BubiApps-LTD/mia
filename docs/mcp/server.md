# MCP server: protocol, authentication, audit

> Last updated: 2026-10-30 — P0.17 · Source: blueprint §11.1, §11.2, §11.7 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Protocol and connection

- **Spec:** MCP 2026-07-28 (stateless; `server/discover` mandatory) + 2025-11-25 backward compatibility. Python SDK `mcp` 2.x, with the `MCPServer` class (the old `FastMCP` name was removed in v2).
- **Local bridge:** `mia mcp-stdio` (P3): a small stdio bridge for clients that support only stdio and for Claude Desktop; it connects to the local HTTP endpoint with the same bearer token; later a `.mcpb` package. This way Claude Desktop uses MIA over `127.0.0.1` without exposing MIA to the internet. Exposing it to the internet is needed only for claude.ai web and ChatGPT, and it is optional.
- **Transport:** Streamable HTTP only, `/mcp`. The old HTTP+SSE transport is not supported. It is mounted into FastAPI with `mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)` via `app.mount("/", …)` after the FastAPI routes; `session_manager.run()` runs inside the FastAPI lifespan (a mounted app's own lifespan never runs). One endpoint serves the 2025-06-18/2025-11-25 `initialize` handshake and the 2026-07-28 stateless envelope ([ADR-0027](../architecture/adr/0027-sp08-mcp-sdk-2-fastapi-mount-and-bearer-hook.md)).
- **Host/Origin:** DNS-rebinding protection always on with explicit settings: loopback hosts (`127.0.0.1:*`, `localhost:*`, `[::1]:*`) plus the configured public host and its `https://` origin. Foreign Host → 421, foreign Origin → 403; authentication is checked first.
- **Statelessness and handles:** State between calls is carried only through explicit IDs: `proposal_id`, `query_id` (pages of a large result), `report_run_id`. This matches the stateless spec exactly.
- **List order:** `tools/list` is deterministically ordered, and cache hints (`ttlMs`) are provided.

## Authentication

| Path | For whom | Details |
|---|---|---|
| **Bearer token** (default, v1 P3) | Claude Code, Cursor, Codex CLI, Gemini CLI | Tokens are created and revoked in the panel. Scopes: `read` (read tools) and `propose` (proposals and sync requests). Project restriction: "all projects" (default; includes portfolio scope) or selected projects. Only the token's hash is stored. Validation goes through the SDK `TokenVerifier` hook with `AuthSettings(resource_server_url=None)`, so no OAuth metadata is published before P10 ([ADR-0027](../architecture/adr/0027-sp08-mcp-sdk-2-fastapi-mount-and-bearer-hook.md)). The panel generates a ready-to-use configuration line for each client (e.g. `claude mcp add --transport http mia https://…/mcp --header "Authorization: Bearer …"`). |
| **OAuth 2.1** (P10) | claude.ai / Claude Desktop custom connectors, ChatGPT developer mode | MIA ships its own small authorization server: RFC 9728 protected resource metadata, `401 + WWW-Authenticate`, PKCE, RFC 8707 resource indicator, RFC 9207 `iss`. Client registration: Client ID Metadata Documents (CIMD) + pre-registration. DCR is deprecated in the spec; it can optionally be enabled for compatibility. Consent screen = panel login (single user). Requires a public HTTPS URL ([§7.5](../architecture/overview.md)). |

**Rule (S-03):** The MCP endpoint is never exposed without authentication, in any configuration. This includes local installations.

## Audit and observability

- Each MCP call is written to `state.sqlite` → the `mcp_calls` table: time, token ID, tool, argument summary (including the full SQL text), duration, row count, error. No field contains secrets.
- Recent calls are visible in the "MCP" tab of the panel. The user can watch what the agent asks.
