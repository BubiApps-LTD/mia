# Write actions and approval engine

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §12.1, §12.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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
