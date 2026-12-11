---
paths:
  - "backend/mia/mcp/**"
  - "backend/mia/panel_api/**"
  - "panel/openapi.json"
  - "panel/src/routes/**"
---
# MCP contract — critical path

- Extra K1 gate: `mcp:conformance` + `instructions:lint` + `mcp:budget` + `isolation:test` + `mcp:parity`.
- Invariants: U-02 (no approve/execute tool), U-03 (provenance first in every result), U-09 (every data tool except `catalog_*` takes `project`; portfolio only with permission), S-03 (no unauthenticated access), S-08 (untrusted data marked), S-10 (`mcp_exposure`).
- Spec 2026-07-28 with 2025-11-25 compatibility; Python SDK `mcp` 2.x `MCPServer`; streamable HTTP only at `/mcp`.
- Every tool has `inputSchema` and `outputSchema`; `structuredContent` plus its text form; read tools carry `readOnlyHint`; `tools/list` is deterministic.
- `instructions.md` and prompts give method only: no formulas, thresholds, rule tables or "turn off/scale" decisions (D-11).
- Responses stay within the token budget (~8k default, ~20k max); larger results page by `query_id`.
- **Panel parity (R-MCP, [ADR-0046](../../docs/architecture/adr/0046-agent-first-setup-and-mcp-parity-rule.md)):** a new or changed panel route, setup wizard step or system capability merges only together with (1) its MCP tool, or an exception row that names the human page an MCP tool opens (secrets: [ADR-0043](../../docs/architecture/adr/0043-secret-entry-through-url-elicitation.md); approvals: [ADR-0044](../../docs/architecture/adr/0044-human-approval-over-mcp.md)), (2) its row in [panel-parity](../../docs/mcp/panel-parity.md), (3) [tools](../../docs/mcp/tools.md) and the instructions/guide resources. `mcp:parity` (P16.18, `backend/tests/gates/test_mcp_parity.py`) enforces it: a missing or stale row, an undocumented tool or a `TOOLS` drift fails K1.
- Secrets never pass through the LLM (U-08/S-01) and no MCP tool approves or executes a write (U-02, until the M31 decision); new tools state scope, `project` (U-09) and untrusted fields (S-08).
- Details: [server](../../docs/mcp/server.md), [tools](../../docs/mcp/tools.md), [instructions](../../docs/mcp/instructions.md), [sandbox](../../docs/mcp/sandbox.md).
