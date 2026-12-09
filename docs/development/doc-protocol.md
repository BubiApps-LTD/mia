# Documentation protocol — which files change with which change

> Last updated: 2026-12-09 — P16 plan (R-MCP panel parity rule); 2026-10-30 — P0.01

Docs live next to the decisions they describe and change in the same commit as the code. One fact lives in one file; others link to it. The frozen blueprint never changes; a deviation is an ADR.

| Change | Update in the same commit |
|---|---|
| New or changed invariant | [invariants](../architecture/invariants.md), the one-line row in `AGENTS.md`, the enforcing gate, an ADR |
| Architecture decision or blueprint deviation | New ADR in `docs/architecture/adr/`, its row in the `ARCHITECTURE.md` index |
| Deferred decision triggered | ADR + remove it from "Deferred decisions" in `ARCHITECTURE.md` |
| New/changed connector or stream | The connector's file in `docs/connectors/`, [source catalog](../connectors/README.md) table, `connector.yaml`, catalog YAML |
| New/changed `core`/`hist`/`link`/`meta` table or column | `warehouse/catalog/<table>.yaml`, the matching file in `docs/data/` |
| New/changed MCP tool, resource or prompt | [tools](../mcp/tools.md) or [instructions](../mcp/instructions.md), schemas, `mcp:conformance` expectations |
| New/changed write action or guardrail | [action catalog](../writes/action-catalog.md) or [guardrails](../writes/guardrails.md), `actions_capabilities` |
| Panel page or flow | [panel](../panel/panel.md), plus everything in the next row |
| Panel route, setup wizard step or other user-facing system capability (added, changed or removed) — R-MCP, [ADR-0046](../architecture/adr/0046-agent-first-setup-and-mcp-parity-rule.md) | The MCP tool (or a documented human-page exception) in the same PR, its row in [panel parity](../mcp/panel-parity.md), [tools](../mcp/tools.md), [instructions](../mcp/instructions.md) and the guide resources; `mcp:parity` from P16.18 |
| Security-relevant change | [threat model](../security/threat-model.md) or [secrets](../security/secrets.md), the related S invariant |
| New gate or command | `infra/scripts/gate`, [commands](commands.md), [gates](gates.md); prove it red once (RUNLOG) |
| Critical path added/changed | `AGENTS.md` critical-path table + `.claude/rules/<area>.md` |
| Spike finished | ADR or the connector/doc it informs; the spike row in [spikes](../reference/spikes.md) gets the outcome |
| API version or deprecation date | T-08 constant, `docs/deprecations.yaml`, the connector doc |
| Deployment, backup, upgrade, performance | The file in `docs/operations/` |
| Task done | Checkbox `[x]` + one `RUNLOG.md` row (same commit) |
| Phase done | TODO status summary row + RUNLOG phase row; `doc_budget.py --archive-phases` when the phase is closed |

Every edited living doc gets its stamp updated: `> Last updated: YYYY-MM-DD — <task ID>`. `docs:check` enforces links, stamps, the blueprint map, the ADR index, the command list and the root file budgets. When the same drift happens twice, write a check for it.
