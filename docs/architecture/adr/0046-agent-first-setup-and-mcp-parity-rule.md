# ADR-0046: Agents learn MIA from generated MCP instructions, resources and prompts, and no panel or system change merges without its MCP counterpart (`mcp:parity`)

> Last updated: 2026-12-10 — P16.18 (accepted, `mcp:parity` built); 2026-12-09 — P16 plan (review r1) · Status: Accepted (owner instruction 2026-12-09) · Touches U-03, S-08 and the MCP contract ([MCP server](../../mcp/server.md), [MCP tools](../../mcp/tools.md), [MCP instructions](../../mcp/instructions.md)); extends [ADR-0011](0011-mcp-prompts-are-method-templates.md) (D-11) and [ADR-0007](0007-chat-only-through-mcp.md) (D-07)

## Context
The owner's goal for P16–P17 ([task specs](../../product/mcp-panel-parity-tasks.md)) is that an agent can set MIA up and run it through MCP alone. Today an agent knows MIA only from:
- **Hand-written server instructions:** `backend/mia/mcp/instructions.md`, loaded by `load_instructions` (`backend/mia/mcp/server.py:94-97`, set at :207). It is 5,918 bytes. `instructions:lint` allows 2,500 tokens at 3 bytes per token (`infra/scripts/instructions_lint.py:36-37`), but Claude Code cuts server instructions at 4,096 characters by default and Codex and ChatGPT ask that the first 512 characters stand alone, so the tail is dropped on the most used client.
- **Three resources:** `mia://catalog`, `mia://caveats`, `mia://projects/{project_id}` (`backend/mia/mcp/resources.py:34-36`); none explains setup or a source.
- **Six method prompts** (`resources.py:37-63`), all about analysis.
- **Docs kept by hand:** `docs/mcp/tools.md` (as-built tool sections), `docs/mcp/instructions.md` (spec of the headings). `mia.mcp.tools.TOOLS` (`backend/mia/mcp/tools.py:12-35`) is a static name list for the guard, not the registry. The site's tool reference is generated from `build_server(...).list_tools()` (`backend/mia/sitegen.py:236-242`).
- **The panel API** has about 96 operations (`operation_id` in `backend/mia/panel_api/*.py`, exported to `panel/openapi.json` by `backend/mia/panel_api/openapi.py`), and nothing maps them to MCP. New panel features (P13, P14) shipped with no MCP path and no instruction change, which is how the parity gap grew.

## Alternatives (options considered)
- **(A) Generated guidance plus a repo rule enforced by a gate (recommended).** Pros: one source of truth (code, `connector.yaml`, the warehouse catalog); drift is caught at K1; agents get the same facts the panel shows. Cons: a generator and a gate to maintain; every panel task gets an MCP part.
- **(B) Longer hand-written instructions.** Pros: no generator. Rejected: already over the Claude Code cap; drifts as soon as a connector changes.
- **(C) Rule by review only, no gate.** Pros: no gate to maintain. Cons: the P13/P14 history shows review alone did not hold parity.
- **(D) Generate MCP tools automatically from the OpenAPI document.** Pros: parity by construction. Rejected: would expose approval routes (U-02), credential routes (U-08) and session routes as tools; tool design needs scopes, U-09 and provenance (U-03) per tool.

## Decision
**Proposed:** (A).
- **Instructions:** a short generated `instructions.md` under 4,000 characters whose first 512 characters say what MIA is, that it does not compute (U-01), that writes need human approval (U-02) and to read `mia://guide/setup` or `mia://guide/tools` first. The ten headings checked by `instructions:lint` stay, shortened; detail moves to resources. `instructions:lint` gains a 4,000-character cap and a 512-character first-paragraph check.
- **Resources (Markdown, provenance line first, U-03):**
  - `mia://guide/setup`: the setup state machine from `state/setup.py` (current step, what is missing, which tool or link does it) for the caller's project.
  - `mia://guide/source/<id>`: one page per connector generated from its `connector.yaml` (credential field names and where to get them, required permissions, streams, scopes, D-13 write split, known limits); vendor text marked untrusted (S-08).
  - `mia://guide/tools`: every registered tool with scope, project rule and one-line purpose, generated from the live registry.
- **Prompts:** add setup prompts (`connect_source`, `first_question`) as method templates without formulas or thresholds (D-11, `instructions:lint` rules).
- **Repo rule (AGENTS.md, workflow doc, `.claude/rules/mcp.md` and a new rule for `backend/mia/panel_api/**`):** "A panel or system change does not merge without the matching MCP tool (or a documented `panel-only` reason), the MCP docs and the generated instructions/resources update."
- **Gate `mcp:parity`** (pytest under `backend/tests/gates/`, entry in `infra/scripts/gate`, row in `docs/development/commands.md` and `docs/development/gates.md`, K1 trigger on `backend/mia/(mcp|panel_api|app)` and the suite, member of the K2 loop in `infra/scripts/verify.sh`):
  1. every `operation_id` in the OpenAPI document has a row in `docs/mcp/panel-parity.md` mapping it to an MCP tool or resource, or to `panel-only` with a reason from a closed list (`approval` per ADR-0044, `session`, `secret-entry page` per ADR-0043, `static asset`), and every CLI command to a tool or to `shell only` with `host authority` or `developer tool`; each exception names its ADR and human path;
  2. every registered MCP tool (live `list_tools`) has a section in `docs/mcp/tools.md` and is named in `mia://guide/tools` and in the generated instructions or guide;
  3. each tool's input and output JSON schema equals the schema recorded in the docs (generated block, checked byte for byte);
  4. `mia.mcp.tools.TOOLS` equals the live list, so `writes:guard` checks the real names.
- **Scenario test `scn_mcp_only_setup`:** with fake providers and fake source APIs only, an MCP client goes from a fresh data folder and the bootstrap token (ADR-0045) to the first answered question: read the guide, create a project and app, open the admin-setup and credential links (a test browser fills them), test the connection, request a sync, wait on `sync_status`, run `sql_query` and get a result with provenance. No panel API call is made by the agent side.

## Consequences
- Every panel task in TODO gains an MCP sub-item; the parity doc is the review checklist.
- The instructions shrink; analysis detail lives in resources, which clients load on demand (Claude Code `@server:uri`, Codex resource handlers).
- `mcp:budget` applies to the new resources.
- The first run of the gate will be red on the current tree (unmapped operations); the implementing phase maps them before turning the gate on.

## Enforcement
`mcp:parity` (built in P16.18, `backend/tests/gates/test_mcp_parity.py`; deliberate-red proof: an unmapped operation, an undocumented tool, a stale planned row and a registry drift each fail, recorded in RUNLOG; the schema-drift check follows in P16.19), `instructions:lint` (4,000-character cap, first 512 characters), `mcp:conformance` (new resources carry the provenance line; guide resources respect U-09), `scn_mcp_only_setup`, `site:check` (tool reference still generated from the live list).

## Sources
- [Claude Code MCP docs](https://code.claude.com/docs/en/mcp) (4,096-character instruction cap, resources via `@`, prompts as commands), [OpenAI MCP server guide](https://developers.openai.com/plugins/build/mcp-server) and [Codex MCP docs](https://learn.chatgpt.com/docs/extend/mcp.md) (first 512 characters), [claude.ai connector building](https://claude.com/docs/connectors/building/index) (tools, prompts and resources supported).
