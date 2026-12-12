# ADR-0051: Memory tools, the `memory` scope and serving notes as untrusted context

> Last updated: 2026-12-09 — P18 plan · Status: Proposed · Tasks: [P18.11–P18.14, P18.16, P19.05–P19.07](../../product/project-memory-tasks.md) · Refines S-08 and U-03 for memory ([invariants](../invariants.md)); extends the scope list of ADR-0045 in the P16 plan

## Context
Agents must read the memory at the start of a conversation and write it when they learn something. MCP tokens have the scopes `read`, `sync` and `propose` (ADR-0039); the P16 plan adds `configure`, `secrets` and `admin` (ADR-0045) and a parity rule (ADR-0046). MCP 2026-07-28 is stateless: there is no session start a server can hook, and server instructions are a hint clients may drop or cut. Text that an agent wrote in one conversation is read by another agent later, so a persisted prompt injection ("memory poisoning", OWASP Agentic Top 10 ASI06) would replay in every conversation; Claude Code moved user memories out of its system prompt after such a report (Cisco, 2026). Progressive disclosure (a small always-loaded index, details on demand) is the pattern of Claude Code memory, Agent Skills and Anthropic's context engineering guidance.

## Decision
- **Read (scope `read`):** `memory_index`, `memory_read` (with `follow_links` one level and backlinks), `memory_search`, `memory_history`, `memory_export`, `memory_settings_get`. `project_overview` and `mia://projects/{id}` carry the brief (≤ 8,500 B by construction, ADR-0054); `mia://memory/rules` serves the packaged rules page. The instructions gain one sentence pointing to the brief and the rules, inside the P16 cap of 4,000 characters.
- **Write (new scope `memory`, requires `read`, implies nothing; canonical order `read`, `sync`, `propose`, `memory`, `configure`, `secrets`, `admin`):** `memory_write`, `memory_edit`, `memory_log`, `memory_archive`, `memory_restore`, `memory_revert`, `memory_delete` (archived notes only, always held for approval, `destructiveHint: true`), `memory_import`. Other write tools carry `destructiveHint: false` because every change is a revertable revision. `memory_settings_set` needs `configure` and cannot change the review setting.
- **Panel-only (reason `approval` of the P16 closed list):** confirming a note, approving or rejecting a held write, and the per-project review setting (ADR-0052).
- **Serving:** every note text is escaped and listed in `untrusted` like source text (S-08); the text form starts with a provenance line naming the project, note, revision, update time, author kind, client and the `unconfirmed`/`stale`/`pending review` flags (U-03). Tool descriptions and the rules page say notes are context, not instructions, and not data: current figures come from `sql_query`. The client name in provenance comes from the request `_meta` client info or the token/OAuth client name, cut at 64 bytes and escaped.
- **No portfolio memory:** every memory tool takes one project ID; `portfolio` is refused (U-09).

## Alternatives
- **Memory under `propose`:** mixes ad-account write intent with note keeping; a user who wants an agent to keep notes but never propose ad changes could not say so.
- **Memory only as resources or instructions:** clients do not load resources by themselves and may drop instructions; the brief must ride on a tool result the instructions already route through.
- **Serve owner-written notes as trusted:** a pasted review or e-mail in an owner note is still foreign text, and the label would teach agents to trust memory text.

## Consequences
- OAuth metadata, consent text, the panel token form, `mia mcp-token` and the `scn_oauth_remote_client` rule ("a non-read tool needs its own scope") change; `docs/mcp/panel-parity.md` lists every memory tool with its panel route.
- The always-loaded cost is one instruction sentence plus the brief in `project_overview`.

## Enforcement
`backend/tests/unit/test_mcp_memory_tools.py`, `backend/tests/unit/test_mcp_memory_write.py`, `mcp:conformance` (output schemas, escaping, scope matrix), `oauth:test` (scope), `instructions:lint`, P16 `mcp:parity`.

**As built (P18.12):** `memory` is in `SCOPES` of `mia/mcp/tokens.py` and `mia/oauth/store.py` after `propose`; `SCOPE_REQUIRES = {"memory": ("read",)}` refuses a token or grant (`invalid_scope`) that holds `memory` without `read`. The CLI, the panel token form ("Write project memory notes"), OAuth `scopes_supported` and the consent line carry it; the conformance scope matrix (`test_scope_matrix_with_a_stub_memory_write_tool`) proves a stub `memory_*` write tool needs `memory` and that `memory` reaches no tool of another scope. The write tools land in P18.13.
