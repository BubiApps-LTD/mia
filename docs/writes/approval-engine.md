# Write actions and approval engine

> Last updated: 2026-10-31 — P9.09 · Source: blueprint §12.1, §12.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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

- **Code:** `backend/mia/actions/`: `catalog.py` (v1 action types × platform × entity kinds, fixed platform constraints, guardrail defaults for display), `state_machine.py`, `spec.py` (`WriteSpec`: per platform and action type, a pure `plan(kind, params, live) -> Change` with touched fields, expected values, inverse and warnings, or `ActionRejectedError`; the connectors define their specs in `mia.connectors.<source>.writes` and `platforms.py` collects them as `WRITE_SPECS`; Google Ads since P9.06, Meta since P9.07, Apple Ads since P9.08, TikTok since P9.09), `store.py` (`state.sqlite` revision `0014`, [storage](../data/storage.md#state-database-statesqlite)) and `proposals.py` (`ProposalService`). MCP side: [proposal tools](../mcp/tools.md#proposal-tools-as-built-p901).
- **Propose (all or nothing):** catalog check (action type, platform, entity kind `<kind>/<id>`; campaign creation, creatives, strategy changes and audiences are never in the catalog) → a write spec exists → the connection is one of the project's active connections of that platform (bound to it or owned by it; `connection_id` picks one of several) → **binding (U-09):** a campaign is checked before any API call; a sub-entity's campaign comes from its live read and is checked before the read is used; the state campaign binding of that connection decides, else the published `link.campaign_app` must assign the campaign to the project (status `assigned`); a refusal says only "not assigned to this project or does not exist" → no action of the entity is `dispatching`/`unknown` (checked again in the write transaction) → `live_get` through the connector with the connection's vault credential → `spec.plan` → evidence queries through the query sandbox. Then the proposal, every action in `pending_approval` and one `action_events` row each are written in one transaction.
- **Recorded per action:** `params`, `before_state` (the touched live fields plus `status`, nothing else), `after_state`, the diff, `inverse` (`{action_type, params}`; undo is a new proposal), platform `warnings`, `live_read_at` and `payload_digest` (SHA-256 of the canonical JSON of project, connection, source, entity, action type, params, before and after; the P9.03 approval is bound to it).
- **State machine:** `pending_approval → approved | rejected | expired | cancelled`; `approved → dispatching | stale | failed | manual_required`; `dispatching → applied | failed | partially_applied | unknown | manual_required`; `unknown → reconciled_applied | reconciled_failed | reconciled_partially_applied`; `manual_required → applied | failed | cancelled | expired`; every other status is final. `cancelled` is the agent's `actions_cancel` of a pending action. `ProposalStore.transition` checks the move, applies it only from the status it read and appends the event in the same transaction.
- **Expiry:** pending actions become `expired` (actor `system`) once 24 hours have passed since the proposal; every proposal call expires the due ones first, and pending counts ignore expired proposals.
- **Immutable records:** SQLite triggers refuse deleting a proposal or an action, changing an action's payload columns and changing or deleting an audit event.
- **Guardrails (P9.02):** after the catalog and spec checks the master switch and the action type's enablement are checked before any API call; after the live read the plan runs the [guardrails](guardrails.md#as-built-p902) with the reservation, and again inside the write transaction. Each action stores its checks, its reserved budget increase and `reauth_required`.
- **Platform write specs:** Google Ads landed with P9.06 ([Google Ads](../connectors/google-ads.md#implementation-p906-writes)), Meta with P9.07 ([Meta](../connectors/meta-ads.md#implementation-p907-writes)), Apple Ads with P9.08 ([Apple Ads](../connectors/apple-ads.md#implementation-p908-writes); the undo of an added keyword pauses it, as the catalog has no keyword delete), TikTok with P9.09 ([TikTok](../connectors/tiktok-ads.md#implementation-p909-writes); the budget level follows the CBO rule). The panel review page at `/actions/<proposal_id>` arrived with P9.04.
- Acceptance: `backend/tests/unit/test_action_proposals.py` (fake platform, real `state.sqlite`; the isolation site's real service through the tool layer with sandboxed evidence).

## As built (P9.03)

- **Code:** `backend/mia/actions/approval.py` (`ApprovalService`), `executor.py` (one call, no retry), `dispatch.py` (`DispatchRequest`, the `Dispatcher` the platform write tasks provide, `DispatchRejectedError`, `ManualRequiredError`), `recovery.py` (`recover` and the `writes:recovery` harness `make_engine`). State revision `0016` adds `action_approvals` and `action_dispatches` ([storage](../data/storage.md#state-database-statesqlite)).
- **Approve (panel, P9.04 calls it):** `approve(action_id, session_id, reauthenticated)` accepts only a `pending_approval` action (expired ones are expired first); a `reauth_required` action needs `reauthenticated=True`. The approval stores the action's payload digest (recomputed from the stored payload and compared with the recorded one), the panel session, the approval time and `signature` = HMAC-SHA256 over these under the installation's approval key (32 random bytes, vault record `writes.approval_key`, created on first use). The action moves to `approved` (actor `panel:<session>`). `reject` moves a pending action to `rejected`.
- **Execute:** `execute(approval_id)` verifies the signature and that the stored payload still hashes to the bound digest (else nothing changes); refuses without using the approval while another action on the entity is `dispatching`/`unknown`; consumes the approval (`consumed_at`, set once; a second call returns the status and calls nothing); checks again the project, the connection (exists, still bound or owned, `active`), the campaign binding (U-09), the master switch, the enablement and that a write spec exists; reads the live state and compares only the touched fields plus `status` with `before_state` (a sub-entity in another campaign or a difference is `stale`); the spec re-plans on the fresh state (a different plan is `stale`, a constraint breach `failed`); then in one transaction the guardrails run with the reservation of every other action, and the **dispatch intent** (`action_dispatches`: approval, entity, idempotency key `mia-<action_id>`, `intent_at`) is written with the move to `dispatching`. A refusal at any of these steps is `failed` or `stale` with "nothing was sent".
- **Entity lock:** an unreleased dispatch intent is the entity's lock (partial unique index on source, connection and entity while `released_at` is NULL); it is released with the final outcome and kept while the outcome is `unknown`.
- **Executor and outcome:** `ApprovalService.execute` is the only caller of `executor.execute`, which calls the dispatcher once. A platform refusal is `failed`, an API-locked change `manual_required`; any other error (timeout, lost response) is `unknown` and never retried. After a sent request the touched fields are read back: all expected values → `applied`, some → `partially_applied`, none → `failed`; a failed read-back is `unknown`. Platform messages are redacted (S-01) before they reach the audit detail.
- **Reconciliation:** `reconcile()` (the app runs it on startup and every 5 minutes) moves `dispatching` actions of a stopped process to `unknown`, settles each `unknown` action with a live read (`reconciled_applied`, `reconciled_partially_applied`, `reconciled_failed`) and releases its lock, and fails an `approved` action whose approval was consumed but which has no dispatch intent (nothing was sent). An approved action that was not executed yet is left alone. Nothing is sent again.
- **Immutable audit:** every move is an `action_events` row; triggers refuse deleting approvals or dispatch intents, changing anything but a single `consumed_at` / `released_at` (+ `outcome`) set.
- **Sent once:** a connector sends a write with `HttpClient.send_once` (P9.06): egress-checked and paced, but never retried, never redirected, and the transport moves to another address only when no connection was made; a lost connection is `TransientError` → `unknown`.
- **App wiring:** the dispatcher calls the connector's `async apply_write(request)` (Google Ads since P9.06, Meta since P9.07, Apple Ads since P9.08; a legacy Advantage+ campaign is `manual_required` before any request); until the other platform write tasks add it, a dispatch is refused as "no write support in this version" (and no proposal can exist without a write spec anyway). `hist.ad_entity_changes` rows and the targeted re-pull arrive with the platform writes.
- Acceptance: `backend/tests/unit/test_approval_service.py`, `writes:recovery` against the real engine, `writes:guard` (executor only from `ApprovalService.execute`).

## As built (P9.05)

- **Write credentials (D-13):** a connection is read-only until the user completes **Enable writes** on its Connections page ([panel](../panel/panel.md#connections), `backend/mia/panel_api/write_credentials.py`): a pasted write credential (Meta `ads_management` token, Apple Ads "API Read & Write" key) is tested with the connector's `test_connection` and sealed only when the source accepts it; an OAuth source (Google Ads, TikTok Ads) signs in a second time (`oauth/start` with `purpose: "write"`). The result is the separate vault record `connection_write.<connection_id>`; the read credential `connection.<connection_id>` is never used for a write. "Disable writes" deletes the record.
- **Checks:** `writes_enabled(engine, connection_id)` (`mia.state.connections`: the record exists) is part of the proposal's connection check (refused before any live read: "writes are not enabled for this connection") and of the execute re-check ("writes are no longer enabled", `failed`, nothing sent). `actions_capabilities` lists per platform `writes_enabled_connections`.
- **Dispatch:** the app's dispatcher builds the connector with the write credential only (none → refused, nothing sent); live reads, the staleness check and the read-back keep using the read credential.
- **Enforcement:** `writes:guard` allows the name of the write record only in its owners (the state helper, the Enable writes routes, the OAuth write sign-in, the Connections summary, the app's dispatcher and the two gate harnesses) and turns red on a planted user.
- Acceptance: `backend/tests/unit/test_write_credentials.py` (real app, fake Meta and Google Ads: no write credential before enablement, tested and separate, write only with it, disable stops sending), `panel/src/connections/connections.test.tsx`.

## As built (P9.04)

- **Panel:** the [Actions page](../panel/panel.md#actions) (`backend/mia/panel_api/actions.py`) is the only caller of `approve` and `execute`: one approval per action and its execution in the same request; `reauthenticated` is true only after the password or a TOTP code was checked in that request (required for `reauth_required` actions). Approve all checks the documented rules on the server (exact expanded list, pending, no re-authentication, every guardrail passed, at most 10) and writes a separate approval per action.
- **Undo:** `POST /api/actions/{id}/undo` turns an applied action's `inverse` into a new proposal through `ProposalService.propose` (proposer `panel`, audit actor `panel:<session>`, idempotency key `undo:<action>:<n>`); it meets the master switch, enablement, binding, live read and guardrails like any proposal and needs its own approval.
