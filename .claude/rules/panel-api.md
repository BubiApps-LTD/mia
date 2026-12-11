---
paths:
  - "backend/mia/panel_api/**"
  - "panel/src/**"
---
# Panel API and panel — MCP parity

- No panel or system change merges without the matching MCP tool or a documented exception, the MCP docs and the regenerated guidance ([ADR-0046](../../docs/architecture/adr/0046-agent-first-setup-and-mcp-parity-rule.md)).
- A new, moved or removed route updates its row in [panel-parity](../../docs/mcp/panel-parity.md) (Note starts with the `operationId`), and `panel/openapi.json` is regenerated (`uv run python -m mia.panel_api.openapi ../panel/openapi.json`).
- Extra K1 gate: `mcp:parity`, plus `panel:security` for `backend/mia/panel_api/**`. Details: [.claude/rules/mcp.md](mcp.md).
