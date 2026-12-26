# ADR-0065: `tools/list` follows the token's scopes

> Last updated: 2026-12-25 — P25.22 · Status: Accepted · Source: P25.22 ([spec](../../product/public-readiness-panel-readme-tasks.md#p2522)), the live list measured 2026-12-25 · Touches U-09, S-03, R-MCP

## Context
- `tools/list` returned all 98 tools to every token (P3.09 left per-token lists for later; `docs/mcp/server.md` said "Every token sees the same list"). A `read` token could call 39 of them; the rest were refused at call time.
- Most of a `tools/list` result is output schemas. What a client hands to a model is the name, description and input schema of each tool: about 107 KB for all 98 tools, about 39 KB for a `read` token. Some clients cap the tool count near 40, and a model that sees a tool it cannot call wastes turns on refusals.
- The README quoted the full 506 KB result as the cost per turn, which is not what most clients send.

## Decision
- **The list is what the token can call.** `MiaMCPServer` serves `tools/list` from `tools_for(token)`: the registry's tools `Caller.may_call` admits. `may_call` is `Caller.admits` with the tool's scope from `TOOL_SCOPES`; `admits` is also behind `Caller.require`, the step-up 403 (`ScopeStepUp`) and the new pre-dispatch check in `call_tool`, so the list and the call-time check are one decision and cannot drift. A tool without a `TOOL_SCOPES` entry is never listed (fail closed); no token lists nothing.
- **The setup principal** lists `BOOTSTRAP_TOOLS`, plus `BOOTSTRAP_DEMO_READS` while `demo_only` holds (P21.04). A token with every scope lists the whole registry. An unknown scope string grants nothing.
- **A call outside the list** answers the scope refusal that names the missing scope (the propose tools: the human-page refusal of P24.79), before its arguments are read; never "unknown tool".
- **An agent still learns what exists:** the server instructions and `mia://guide/tools` say the list follows the token's access, keep the whole catalogue by scope and say how to ask the human for wider access (`mcp_token_create`, the Agents page).
- **No `listChanged`:** a token's scopes are fixed for its life; the `cacheScope: private` hint stays.
- **Measured per preset:** `mia dev mcp-docs --write` writes a table per token (`read`, `analyst`, `setup`, every scope) into [tool schemas](../../mcp/tool-schemas.md): tools, bytes of the full result and bytes given to a model, tokens = bytes ÷ 3 rounded up. `mcp:parity` keeps it equal to the live lists, `mcp:budget` bounds the model-facing size per preset (first measurement plus 10 %), `readme:truth` keeps the README line equal to the table.
- **U-09 is unchanged:** the project restriction is checked when a tool is called; a token restricted to projects lists the same tools as one for all projects.

## Alternatives
- **One list for every token (as before):** rejected; most tokens were shown tools they are refused, and clients with a tool cap drop tools at random.
- **Filter by project as well:** rejected; the project restriction is an argument check (U-09), and hiding tools by project would leak nothing and help nothing.
- **Drop output schemas from the list:** rejected; the spec and the conformance gate want `outputSchema` on every tool, and clients that validate results need it.

## Consequences
- `mcp:parity` and the docs still compare the whole registry (`MiaMCPServer.list_tools`), not one token's list.
- A client that cached a list for one token never reuses it for another (`cacheScope: private`).

## Enforcement
- `backend/tests/unit/test_mcp_tools_list_scope.py`: read, analyst, every scope, an unknown scope string, a project restriction, the setup principal on a fresh install, a demo install and after real data; a call outside the list answers the scope refusal; the per-preset table follows the registry.
- `mcp:conformance` (the served list for a read token and an every-scope token), `mcp:parity` (byte-for-byte page), `mcp:budget` (`MODEL_BOUNDS`), `readme:truth` (the README's context-cost paragraph).
