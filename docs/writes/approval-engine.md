# Write actions and approval engine

> Last updated: 2026-10-31 — P9.02 · Source: blueprint §12.1, §12.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Flow

```
Agent: actions_propose (project = P, idempotency_key)
  → MIA: is the entity bound to project P? If not → reject (U-09)
  → MIA: reads the live state (live_get)
  → platform constraint validation + guardrails
  → proposal record: status = pending_approval
      (payload, before/after diff, rationale, evidence queries and result snapshot, inverse action)
Panel: the user reviews → approval or rejection per action
  (the proposal rationale is shown as PLAIN TEXT, BELOW the before/after diff read from the platform; S-08)
  (re-authentication with password or TOTP for high-risk actions)
  → the approval is consumed as single-use; the payload digest is bound to the approval
  → MIA: guardrails, the write master switch and the project binding are checked AGAIN;
         the account limit is RESERVED, including pending and unknown-outcome actions
  → MIA: reads the live state AGAIN (only the fields the action touches + status)
      → if it changed since the proposal time → status = stale (not executed)
  → a durable dispatch intent is written → per-entity lock (no concurrent actions on the same entity)
  → execution (connector.apply; with an idempotency key if the provider supports it)
      → response lost / timeout / crash → status = unknown → RECONCILIATION (live read);
        NO retry until the outcome is clear
  → read-back (read_back) → comparison with the expected value → status = applied | failed | partially_applied (per-action outcome)
  → hist.ad_entity_changes (observed_by = mia_action:<id>) + audit log
  → targeted re-pull for the related streams
```

- **Proposal lifetime:** 24 hours by default; then `expired`.
- **Batch proposal:** The agent can propose multiple actions in one "plan". In the panel, each action is approved or rejected separately. "Approve all" can be used only for actions that stay below the guardrails and do not require re-authentication, for at most 10 actions, and only after the list has been expanded and seen; it creates a separate approval record for each action.
- **State machine:** `pending_approval → approved → dispatching → applied | failed | partially_applied | unknown → reconciled_* | stale | expired | rejected | manual_required`. No new action is sent to the same entity until an action in the `unknown` state has been reconciled.
- **Manual application fallback (`manual_required`):** If the platform API rejects the action (e.g. legacy Advantage+ campaigns for which Meta disabled updates through the API, [§10.11](../connectors/meta-ads.md)), the proposal turns into an "apply manually in the platform UI" step: the panel shows the change and a direct link, the user applies it, and MIA verifies it by reading back and writes it to the audit log.
- **Undo:** An inverse action (`inverse()`) is stored for each applied action. "Undo" in the panel creates a new proposal, which goes through the same approval flow.

## Security properties

- **Executor isolation:** `mia/actions/executor.py` can be called only by `ApprovalService.execute(approval_id)`. The approval record carries the ID of the panel session and an HMAC signature of the approval time. The `writes:guard` gate statically forbids any other caller.
- **Write credential separation** (D-13): A write-scoped credential is not requested or stored until the user completes the "enable writes" step.
- **Staleness protection:** After approval, if the fields the action touches or the status differ from those at proposal time, the action is not executed. Unrelated fields changed by platform automation do not count as staleness.
- **Recovery tests:** Crash scenarios before dispatch, and after remote application but before local acknowledgement, are proven in the `writes:recovery` test; the same action cannot be applied twice.
- **Audit:** Every proposal and outcome is kept as an immutable record. It cannot be deleted; it is only archived according to the retention period.

## As built (P9.01)

- **Code:** `backend/mia/actions/`: `catalog.py` (v1 action types × platform × entity kinds, fixed platform constraints, guardrail defaults for display), `state_machine.py`, `spec.py` (`WriteSpec`: per platform and action type, a pure `plan(kind, params, live) -> Change` with touched fields, expected values, inverse and warnings, or `ActionRejectedError`; `WRITE_SPECS` is filled by P9.06-P9.09, so until then every platform answers "not supported by this version yet"), `store.py` (`state.sqlite` revision `0014`, [storage](../data/storage.md#state-database-statesqlite)) and `proposals.py` (`ProposalService`). MCP side: [proposal tools](../mcp/tools.md#proposal-tools-as-built-p901).
- **Propose (all or nothing):** catalog check (action type, platform, entity kind `<kind>/<id>`; campaign creation, creatives, strategy changes and audiences are never in the catalog) → a write spec exists → the connection is one of the project's active connections of that platform (bound to it or owned by it; `connection_id` picks one of several) → **binding (U-09):** a campaign is checked before any API call; a sub-entity's campaign comes from its live read and is checked before the read is used; the state campaign binding of that connection decides, else the published `link.campaign_app` must assign the campaign to the project (status `assigned`); a refusal says only "not assigned to this project or does not exist" → no action of the entity is `dispatching`/`unknown` (checked again in the write transaction) → `live_get` through the connector with the connection's vault credential → `spec.plan` → evidence queries through the query sandbox. Then the proposal, every action in `pending_approval` and one `action_events` row each are written in one transaction.
- **Recorded per action:** `params`, `before_state` (the touched live fields plus `status`, nothing else), `after_state`, the diff, `inverse` (`{action_type, params}`; undo is a new proposal), platform `warnings`, `live_read_at` and `payload_digest` (SHA-256 of the canonical JSON of project, connection, source, entity, action type, params, before and after; the P9.03 approval is bound to it).
- **State machine:** `pending_approval → approved | rejected | expired | cancelled`; `approved → dispatching | stale | failed | manual_required`; `dispatching → applied | failed | partially_applied | unknown | manual_required`; `unknown → reconciled_applied | reconciled_failed | reconciled_partially_applied`; `manual_required → applied | failed | cancelled | expired`; every other status is final. `cancelled` is the agent's `actions_cancel` of a pending action. `ProposalStore.transition` checks the move, applies it only from the status it read and appends the event in the same transaction.
- **Expiry:** pending actions become `expired` (actor `system`) once 24 hours have passed since the proposal; every proposal call expires the due ones first, and pending counts ignore expired proposals.
- **Immutable records:** SQLite triggers refuse deleting a proposal or an action, changing an action's payload columns and changing or deleting an audit event.
- **Guardrails (P9.02):** after the catalog and spec checks the master switch and the action type's enablement are checked before any API call; after the live read the plan runs the [guardrails](guardrails.md#as-built-p902) with the reservation, and again inside the write transaction. Each action stores its checks, its reserved budget increase and `reauth_required`.
- **Not yet:** approval and execution (P9.03), the panel review page at `/actions/<proposal_id>` (P9.04), the platform write specs (P9.06-P9.09).
- Acceptance: `backend/tests/unit/test_action_proposals.py` (fake platform, real `state.sqlite`; the isolation site's real service through the tool layer with sandboxed evidence).
