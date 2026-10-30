---
paths:
  - "backend/mia/actions/**"
  - "backend/mia/connectors/*/writes.py"
---
# Write and approval engine — critical path

- Extra K1 gate: `writes:guard` + `writes:recovery` + the write scenario tests (`scn_propose_approve_execute`).
- Invariants: U-02 (no write without a per-action panel approval; no approve/execute tool over MCP), S-05 (guardrails, staleness check and read-back before "applied"; master switch off by default), U-09 (only entities bound to the proposal's project), D-13 (write credentials only after "enable writes").
- The executor is callable only from `ApprovalService.execute(approval_id)`; approvals are HMAC-signed, single-use and bound to the payload digest.
- Timeout, lost response or crash → status `unknown` → reconcile with a live read. Never retry before the outcome is known; never send a new action to an entity with an `unknown` action.
- Re-read only the fields the action touches plus status; unrelated platform automation is not staleness.
- Reserve account limits including pending and unknown actions before dispatch; write the dispatch intent before calling the API.
- Platform rules are fixed code, not settings: Meta 4 budget changes per set per hour; Google App campaign strategy type locked; TikTok CBO rule; Apple Ads `MAX_CONVERSIONS` warning.
- Tests use fake platform APIs only. A real account write is a K4 manual verification row.
- Details: [approval engine](../../docs/writes/approval-engine.md), [action catalog](../../docs/writes/action-catalog.md), [guardrails](../../docs/writes/guardrails.md).
