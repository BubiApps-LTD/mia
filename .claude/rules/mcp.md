---
paths:
  - "backend/mia/mcp/**"
---
# MCP contract — critical path

- Extra K1 gate: `mcp:conformance` + `instructions:lint` + `mcp:budget` + `isolation:test`.
- Invariants: U-02 (no approve/execute tool), U-03 (provenance first in every result), U-09 (every data tool except `catalog_*` takes `project`; portfolio only with permission), S-03 (no unauthenticated access), S-08 (untrusted data marked), S-10 (`mcp_exposure`).
- Spec 2026-07-28 with 2025-11-25 compatibility; Python SDK `mcp` 2.x `MCPServer`; streamable HTTP only at `/mcp`.
- Every tool has `inputSchema` and `outputSchema`; `structuredContent` plus its text form; read tools carry `readOnlyHint`; `tools/list` is deterministic.
- `instructions.md` and prompts give method only: no formulas, thresholds, rule tables or "turn off/scale" decisions (D-11).
- Responses stay within the token budget (~8k default, ~20k max); larger results page by `query_id`.
- Details: [server](../../docs/mcp/server.md), [tools](../../docs/mcp/tools.md), [instructions](../../docs/mcp/instructions.md), [sandbox](../../docs/mcp/sandbox.md).
