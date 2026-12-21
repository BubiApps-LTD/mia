# ADR-0044: An MCP tool may open a per-action human approval channel bound to the panel credentials; it never approves or executes

> Last updated: 2026-12-21 — P16.01 (owner decision M31 recorded); 2026-12-09 — P16 plan (review r1) · Status: Accepted (M31 option 1, owner decision 2026-12-21) · Touches U-02 and S-05 ([invariants](../invariants.md), [approval engine](../../writes/approval-engine.md)); uses the page pattern of [ADR-0043](0043-secret-entry-through-url-elicitation.md)

## Context
U-02 says nothing is written to an ad account without a human approval recorded in the panel per action, and MCP has no approval tool. The owner's MCP/panel parity goal (P16–P17, [task specs](../../product/mcp-panel-parity-tasks.md)) asks for every panel capability to be reachable from an agent, which collides with U-02 for approvals.

How it is enforced today:
- The panel approves through `POST /api/actions/{id}/approve` (`backend/mia/panel_api/actions.py:473-492`), which calls `reauthenticate` (password or TOTP, rate-limited, `backend/mia/panel_api/auth.py:180-200`) when the action is `reauth_required` or a password/code was sent, then `ApprovalService.approve(action_id, session_id=..., reauthenticated=...)` (`backend/mia/actions/approval.py:236-280`), which signs the approval with an HMAC bound to the payload digest and the panel session. `execute` (:305) consumes it once and rechecks binding, connection, D-13 write enablement, master switch, staleness, guardrails, then reads back (S-05).
- `writes:guard`: the import contracts `writes-executor-only-from-approval` and `writes-mcp-no-approval` (`backend/pyproject.toml:104-120`), the static tool-name check `test_mcp_tool_list_has_no_approve_or_execute_tool` over `mia.mcp.tools.TOOLS` with `FORBIDDEN_WORDS` (`backend/mia/mcp/tools.py:41-66`, `backend/tests/gates/test_writes_guard.py:105-128`), and the live list in `mcp:conformance`.

The purpose of U-02 is that **a human, not the proposing agent, decides each write**. Research findings that matter:
- Elicitation is not human approval. Codex CLI auto-accepts empty-schema form requests when the session auto-approves permission prompts (`codex-rs/codex-mcp/src/elicitation.rs:578-584, 723-737`); Claude Code Elicitation hooks can answer without a person. A form `accept` proves nothing about who pressed it.
- URL mode: the spec says servers MUST NOT rely on URL elicitation to authorize users for themselves and MUST verify the identity of whoever opens the URL. So a URL can only lead to a page where MIA authenticates the human itself.

## Alternatives (options considered)
- **(A) MCP tool that only starts an approval: URL-mode elicitation (or a printed link) to the MIA approval page where the human approves with the panel password or TOTP.** Pros: the decision happens out of band in a browser the client and LLM cannot inspect; the same `approve` path, HMAC binding, re-authentication and `execute` checks run; the agent only learns the outcome. Cons: the agent can still pester the user to approve; a user who approves reflexively is not protected by any design; needs a careful page (per action, no batch from a link) and a change of the U-02 wording and of `writes:guard`.
- **(B) Form-mode elicitation `accept` as approval.** Pros: no browser switch, simplest for the user. Rejected for writes: the client or an automation can accept without a human (see Context), and the answer travels through the client and agent.
- **(C) The human types a TOTP code into chat and an MCP tool approves with it.** Pros: no browser; reuses TOTP. Rejected: the code passes through the LLM and its logs, has a replay window within its time step (MIA refuses reuse of a step, `security.py:346-397`, but the agent holding a fresh code could use it for a different action than the human believed), and the agent could ask for the code under a false description of the action.
- **(D) A separate `approve` scope token held only by a human-operated client.** Pros: standard OAuth scoping; no new page. Rejected for v1: MIA cannot tell which client holds a token; a token in any agent's config is an agent approving; it also needs an approval tool in MCP, which is exactly what U-02 forbids.
- **(E) Keep approval panel-only (status quo).** Pros: simplest, strongest. Cons: the agent cannot even guide the user to the right action; parity gap stays. A plain "open the panel's Actions page" text is still allowed under (E).

## Decision
**Accepted (M31 option 1, owner decision 2026-12-21):** (A) with step-up re-authentication on every approval, per action, out of band. The tool, the pending review entry, the review page and the `writes:guard` additions below land in [P17.27](../../product/mcp-panel-parity-tasks.md#p1727).
- **Tool `actions_review_link(project, action_id)`** (final name checked against `FORBIDDEN_WORDS`; it must not contain approve/execute/apply/dispatch). Scope `propose` (the same agent that proposed may open the channel; it cannot pass it). It returns, on a 2026-07-28 call that declares `elicitation.url`, an `InputRequiredResult` with one URL request to `/review/<pending-id>`; otherwise a plain result with the same link. It never returns an approval ID, a signature or anything `execute` accepts.
- **Pending review entry:** in `state.sqlite`, single use, TTL 15 minutes, bound to the action ID, the action's payload digest and the MCP principal; the ID is a random 256-bit value stored hashed.
- **Review page:** on the MIA origin, not pre-authenticated (panel session required, login first if needed), shows the one action with the same content as the panel's action detail (proposal text marked untrusted, S-08), and approves only after `reauthenticate` with password or TOTP, **always**, not only for `reauth_required` actions. It calls the same `ApprovalService.approve` with the panel session and `reauthenticated=True`, then the existing execute path. No approve-all from a link; a payload digest that changed since the link was made refuses the review.
- **Agent's view:** on retry the tool answers `approved_and_applied`, `rejected`, `failed` (redacted), `pending` or `expired`; nothing else.
- **New U-02 wording (in force since P16.01):** "Nothing is written to any ad account without a human approval that is recorded in the panel and given per action, after panel re-authentication. No MCP tool approves or executes; an MCP tool may only open a human approval channel bound to the panel credentials, per action."
- **writes:guard change (built in P17.27):** keep both import contracts (`mia.mcp` still may not import `mia.actions.approval` or the executor; the review page lives in `mia.panel_api`); keep `FORBIDDEN_WORDS`; add a contract that the review page module calls `reauthenticate` before `approve` (AST check like the executor check), a test that `ApprovalService.approve` refuses a call from the review route without `reauthenticated=True`, and a test that no MCP tool result schema contains an approval ID.

## Consequences
- U-02 changes in wording; AGENTS.md, `docs/architecture/invariants.md` and the approval-engine doc carry the new wording since P16.01.
- Every approval from a link costs one re-authentication; that is the price of the out-of-band guarantee.
- A user who approves without reading is not protected; the page shows the change, guardrails and the read-back as the panel does.
- If the owner rejects (A), (E) stays and the parity map records approvals as "panel only by design".

## Enforcement
Planned: `writes:guard` (contracts above, AST check of `reauthenticate` before `approve` in the review route, planted-violation tests), `writes:recovery` unchanged, `mcp:conformance` (the review tool returns only the outcome set; no approval ID in any output schema; `InputRequiredResult` only when URL mode is declared), a scenario test: agent proposes, opens the review link, a browser session without re-authentication cannot approve, with it the action applies once; a second use of the link is refused.

## Owner decision (M31)
Decided 2026-12-21: **option 1**, the link-based review page, per action, with re-authentication every time; U-02 reworded as above; no approve or execute tool in MCP.

Question: "Should an agent be able to send you a single-use link to approve one proposed ad change in MIA's own page (you re-enter your panel password or TOTP each time), or should approvals stay reachable only by opening the panel yourself?"
Options: (1) **recommended** link-based review page, per action, with re-authentication every time, U-02 reworded as above; (2) panel only, the agent may just say "open Actions in the panel"; (3) link-based review page without re-authentication for actions below the guardrails. Tracked as M31 → P16.01 (done); the tool lands in P17.27.

## Sources
- [MCP 2026-07-28 elicitation](https://modelcontextprotocol.io/specification/2026-07-28/client/elicitation) (URL mode is not authorization; identity verification), [MRTR pattern](https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/mrtr).
- [Codex elicitation.rs](https://github.com/openai/codex/blob/main/codex-rs/codex-mcp/src/elicitation.rs) (auto-accept of empty-schema forms), [Claude Code MCP docs](https://code.claude.com/docs/en/mcp) (Elicitation hooks, `requiresUserInteraction`).
