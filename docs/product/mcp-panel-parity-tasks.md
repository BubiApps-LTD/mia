# P16–P17 task specs: MCP and panel parity, agent-first setup

> Last updated: 2026-12-21 — P17.32 (built note); 2026-12-21 — P17.27 (built note, ⛓P20.02); 2026-12-21 — P17.21 (built note, ⛓P20.02); 2026-12-21 — P16.15 (built note); 2026-12-21 — P16.03 (M33 option 2 recorded; P16.14, P16.15 and P17.32 sections corrected); 2026-12-21 — public-readiness plan (amendment note); 2026-12-09 — P16.00 (adversarial review r1) · Source: owner instruction 2026-12-09; parity inventory [docs/mcp/panel-parity.md](../mcp/panel-parity.md); ADR-0043…0047
> Kept here so TODO stays within its budget. Each task names one acceptance test (red before the change), the docs it updates and its paths, and fits one K1 session.
> **Amended 2026-12-21:** the owner decided M31 (option 1), M32 (option 1) and M33 (option 2 plus the token-less header helper). Where a section below still describes another option, or builds a page link without `page_origin`, [the amendments](public-readiness-setup-tasks.md#released-amendments) win (P16.02, P16.03, P16.10, P16.14, P16.15, P17.21, P17.27, P17.32); the executor of each task corrects its own section here.

## Why these phases

On 2026-12-09 a pilot App Store Connect connection fell into `auth_error` after one transient HTTP 401. The agent saw the status through `sync_status` but had no tool to test the connection again; the owner had to open the panel and press Test. The connector side of that defect (re-sign and retry, strikes before `auth_error`, the periodic re-test) is **P15.01–P15.03** ([P15 specs](pilot-leftovers-tasks.md#p1501), [ADR-0047](../architecture/adr/0047-transient-auth-failures-and-auth-recovery.md)); P16 does not repeat it. What P16 adds is the agent side: MCP today has 22 tools in three scopes (`backend/mia/mcp/tools.py:12-35`, `backend/mia/mcp/tokens.py:45`), while the panel API has 96 operations. An agent cannot test a connection, create a project, add an app, enter a credential, bind a connection, manage tokens or change settings. The setup wizard is panel-only. Elicitation is unused (`backend/mia/mcp/server.py:315-325` mounts stateless JSON). The server instructions are 5,918 bytes, over Claude Code's 4,096-character cap.

P16 builds the infrastructure: owner decisions, `connection_test`, the auth recovery fields, new scopes, the single-use human link pages with URL elicitation, setup over MCP, the bootstrap token, generated agent guidance, the `mcp:parity` gate and the scenario harness. P17 builds the remaining tool groups so that every panel operation is covered or is a documented human-only exception, and ends with an MCP-only zero-to-first-answer scenario.

**Order.** P16 starts after P15's phase close (K2). Where a P16 task edits a file a P15 task also edits, it names that P15 task with ⛓ as well, so the DAG holds even if P15 is closed out of order. Migration numbers: P15.05 takes `0032`; P16.08 took `0034` (P15.05 had taken `0033`) and P17.23 takes `0035` (take the next free number if that changed).

## Owner decisions (2026-12-09)

- Everything must be doable over MCP. The person installing MIA must not be forced to use the panel: they connect MCP and set up and finish everything together with the agent.
- Agents must know the system. When the system changes, the MCP docs and the agent guidance change with it; this is a repo rule (enforced by `mcp:parity`, [ADR-0046](../architecture/adr/0046-agent-first-setup-and-mcp-parity-rule.md)).
- The user must be able to use everything the panel offers, 1:1, through MCP. Where a step must stay with the human (approval, secrets, sign-in, irreversible data loss), MCP opens the exact single-use page for it, and the agent sees only the outcome.
- One transient 401 must never leave a connection stuck until someone opens the panel (connector side: P15.01–P15.03; agent side: P16.04, P16.05, P16.21).

## Decisions waiting for the owner

Each decision is a manual row in `TODO.md`, gated by a decision task at the start of P16, so the chain runs everything else meanwhile. Implementation tasks that need an answer depend on the decision task with ⛓. The 401 thresholds are not asked again here: P15 already runs the recommended default of ADR-0047 (owner may override there).

- **M31 → P16.01 (ADR-0044, changes U-02).** Question: "Should an agent be able to send you a single-use link to approve one proposed ad change on MIA's own page (you re-enter your panel password or TOTP each time), or should approvals stay reachable only by opening the panel yourself?" Options: (1) **recommended:** a link-based review page, per action, with re-authentication every time; U-02 is reworded to "No MCP tool approves or executes; an MCP tool may only open a human approval channel bound to the panel credentials, per action." (2) Panel only; the agent may only say "open Actions in the panel". (3) A link-based review page without re-authentication for actions below the guardrails. Blocks P17.27.
- **M32 → P16.02 (ADR-0043, accepts a risk under U-08/S-01).** Question: "When your agent's app cannot open MIA's secure page by itself (no URL elicitation support), may MIA give the agent a single-use link to show you as plain text, so you open it in your browser, sign in to MIA and type the key there?" Options: (1) **recommended:** yes, a printed single-use link (15 minutes, panel sign-in required, the key never passes through chat). (2) No: on such clients the agent tells you to open the panel. (3) Option 1 plus a TTY-only `mia connection set-credential` command on the server. Blocks P16.10.
- **M33 → P16.03 (ADR-0045, changes the S-03 wording for one page, accepts a bearer secret in the log, and changes the panel's first-launch step).** Question: "May MIA print a one-time setup token (valid 60 minutes, setup tools only, dead when setup completes) in the container log on first start, so your agent can start setup before you have set the admin password? The password, TOTP and key backup are then done on a single-use MIA page that the agent sends you, never in chat. The panel's own first step then also asks for that printed token, so nobody else can claim a fresh install first." Options: (1) **recommended:** yes; printed by `mia init`, on first start and by `mia setup-token`; `POST /api/auth/setup` needs the token's one-time code. (2) Print it only on demand with `mia setup-token`, never in the log. (3) Panel first: you set the password in the panel and create the agent token there; agent-first setup starts after wizard step 3. Blocks P16.14. **Decided 2026-12-21: option 2** plus the token-less header helper and demo reads for the setup principal ([ADR-0058](../architecture/adr/0058-agent-header-helper-and-demo-reads-for-setup.md)); recorded by P16.03.

## Defaults taken where docs and ADRs were silent

The plan uses these defaults; the owner may override any of them (record a change as an ADR):

- **Tool names follow the ADRs, not the inventory.** `connection_credential_link` (ADR-0043), `actions_review_link` (ADR-0044) and `mcp_token_create` returning a reveal link (ADR-0045). `connection_test` has scope `sync` as ADR-0047 says. OAuth sources start through `connection_credential_link`, so there is no separate `connection_sign_in` tool. Every name passes `forbidden_tool_names` (`backend/mia/mcp/tools.py:41-66`).
- **`human_step_link(step, project?, connection?)`** (scope `read`) is the only tool for human steps that already have a panel screen: `security`, `key_backup`, `guardrails`, `repos`, `oauth`, `actions`, `settings`, `project_settings`, `connection`. It returns the panel URL as a URL elicitation (or text) and performs nothing. When `project` or `connection` is given, U-09 applies.
- **Who confirms what.** Form-mode elicitation is not proof that a human answered (Codex auto-accepts empty-schema forms, Claude Code hooks can answer; ADR-0044 Context). So:
  - Reversible destructive changes that lose no synced data (project delete with a typed name, disconnect, app or schema removal) may use a form confirm (`need_confirm`, P16.09). Without form mode the tool returns `human_step_link` to the panel screen.
  - Widening changes (guardrail loosening, master switch on, action enablement, read-deny removal, DCR on, update check on, public URL change) never apply from MCP: the tool changes nothing and returns `human_step_link` to the panel screen that has them.
  - Irreversible data loss (shorter retention, lower backup keep) returns `human_step_link(step=settings)`. CLI-only irreversible jobs with no panel screen (erasure, version-drop compaction) use the single-use confirm page of P16.22, which needs the panel session.
  - An agent never confirms its own call through an argument. Narrowing changes apply at once and are audited with actor `mcp:<token_id>`.
- **Shared service layer.** Route logic moves into a new package `backend/mia/manage/` (created by P16.04) that both `mia.panel_api` and `mia.mcp` call. A new import-linter contract forbids `mia.mcp` from importing `mia.panel_api`. Because `writes-mcp-no-approval` has `allow_indirect_imports = false` (`backend/pyproject.toml:113-120`), nothing reachable from `mia.mcp` (so nothing in `mia.manage`) may import `mia.actions.approval` or `mia.actions.executor`; reject, dismiss and verify of manual steps live on `ApprovalService` today (`backend/mia/actions/approval.py:282`, `:630`, `:673`) and must move out first (P17.25, P17.26).
- **Parts of Proposed ADRs that no KR touches proceed.** These are the scopes, the link store, URL elicitation where declared, the pasted-secret refusal and the generated guidance. ADR status flips happen in the decision tasks (0043, 0044, 0045) and in P16.18 (0046, which the owner instructed directly); 0047 flips when P15.01 lands.
- **The tool list stays identical for every token** (`backend/tests/gates/test_mcp_conformance.py:278-291`). Scope is enforced per call, and the guide lists each tool's scope.
- **U-09 for installation-wide tools.** A tool with no `project` argument (settings, logs, tokens, OAuth, doctor, backups, rebuild, compaction, erasure, read-deny) needs an all-projects token; a restricted token gets "needs a token for all projects". `mcp_calls_list` is the one exception: a restricted token sees only its own token's calls, because `mcp_calls` has no project column (`backend/mia/state/schema.py:384-397`).
- **`mcp:parity` is a pytest gate**, because it needs the live tool registry and the app's OpenAPI, so it is not added to `infra/scripts/invariants_check.py` (static scans only, :61-73). The invariants table gets an enforcement cell.
- **ADR-0043 option C** (`mia connection set-credential`) is built only if M32 picks option 3; it is not needed for MCP parity.
- **Tool annotations** (R read-only, D destructive, I idempotent, O open world; `y`/`n`). Existing tools keep theirs. The expected hints go into `test_schemas_are_valid_and_annotations_correct` (`test_mcp_conformance.py`, hint sets at :84-103).

| Tools | R | D | I | O |
|---|---|---|---|---|
| `setup_status`, `human_step_link`, `sources_catalog`, `connections_list`, `connection_get`, `repo_read_deny_get`, `cv_schemas_list`, `unassigned_list`, `settings_get`, `logs_get`, `mcp_calls_list`, `tokens_list`, `mcp_bundle_get`, `oauth_clients_list`, `guardrails_get`, `system_doctor`, `backups_list` | y | n | y | n |
| `github_repos_list` | y | n | y | y |
| `connection_test`, `connection_discover`, `project_repo_add`, `action_verify_manual` | n | n | y | y |
| `actions_undo_propose` | n | n | n | y |
| `setup_step`, `connection_update`, `stream_set`, `stream_history_retry`, `bindings_set`, `project_update`, `app_update`, `project_repo_update`, `repo_read_deny_set`, `unassigned_assign`, `settings_set`, `oauth_dcr_set`, `guardrails_set`, `backup_create`, `warehouse_rebuild`, `lake_compact` | n | n | y | n |
| `setup_admin_link`, `connection_credential_link`, `connection_create`, `project_create`, `app_add`, `cv_schema_add`, `mcp_token_create`, `oauth_client_create`, `actions_review_link` | n | n | n | n |
| `connection_disconnect`, `connection_writes_disable`, `project_delete`, `app_remove`, `project_repo_remove`, `cv_schema_remove`, `token_revoke`, `oauth_client_revoke`, `oauth_grant_revoke`, `person_purge` | n | y | y | n |

- **Standard tool checklist (every P17 tool task, P16.04 and P16.13):**
  - The route's logic moves to `backend/mia/manage/<group>.py`, and the panel route calls it. Panel behaviour and its tests are unchanged.
  - The tool lives in `backend/mia/mcp/<group>_tools.py` and is registered in `build_server` (`backend/mia/mcp/server.py:191-227`).
  - Its name goes into `mia.mcp.tools.TOOLS`, into `TOOL_SCOPES` (P16.07) and into the expected list of `test_lists_are_deterministic_and_name_ordered` (`test_mcp_conformance.py:288-290`).
  - Annotations from the table above. The scope check uses `Caller.require(scope)` (P16.06).
  - U-09: a project tool takes `project` and refuses projects outside the caller's set; configuration tools refuse `portfolio`; installation-wide tools need an all-projects token.
  - Results put `provenance` first (U-03). Agent-written names are length-limited and served back escaped and marked untrusted (S-08); source and repo text is marked untrusted (S-08/S-10).
  - No input schema has a secret field (P16.12 asserts it).
  - **Docs:** a `docs/mcp/tools.md` row plus an "as built" note, and the rows in `docs/mcp/panel-parity.md` turn `covered`. The generated guide and instructions pick the tool up.
  - **K1 gates:** `mcp:conformance`, `isolation:test`, `instructions:lint`, `mcp:budget`, `mcp:parity` (from P16.18), `writes:guard` for action tools, and `panel:security` when `panel_api` changes.

<a id="p1601"></a>
## P16.01 — Decision: human approval channel over MCP (U-02).

**Goal:** The owner's M31 answer is recorded and ADR-0044 says which approval path MCP may open. **Depends on:** ⏸M31.

### Design
- Record the M31 answer with its date in [ADR-0044](../architecture/adr/0044-human-approval-over-mcp.md) and flip its status to `Accepted (M31 option N)`, or to `Rejected` with option 2 recorded as "panel only by design".
- With option 1 or 3, replace the U-02 text in `docs/architecture/invariants.md` (rows at :10 and :29) and the U-02 row of the `AGENTS.md` table with the chosen wording. Keep `AGENTS.md` within its `doc_budget`.
- With option 2, mark `/api/actions/{action_id}/approve` and `/execute` in `docs/mcp/panel-parity.md` as `panel-only: approval` with `human_step_link(step=actions)` as the human path, and skip P17.27 with a RUNLOG note.
- **Acceptance test (red before the change):** decision task, no code test. Evidence: the ADR status line names M31 and the option; `infra/scripts/gate docs:check` and `invariants:check` PASS; the RUNLOG row cites the answer.
- **Docs:** ADR-0044, `docs/architecture/invariants.md`, `AGENTS.md` (U-02 row), `docs/writes/approval-engine.md` (one line pointing to ADR-0044).
- **Paths:** `docs/architecture/adr/0044-human-approval-over-mcp.md`, `docs/architecture/invariants.md`, `AGENTS.md`, `docs/writes/approval-engine.md`, `docs/mcp/panel-parity.md`

<a id="p1602"></a>
## P16.02 — Decision: printed-link fallback for clients without URL elicitation.

**Goal:** The owner's M32 answer says what happens on a client that cannot open a URL elicitation. **Depends on:** ⏸M32.

### Design
- Record the answer and flip [ADR-0043](../architecture/adr/0043-secret-entry-through-url-elicitation.md) to `Accepted (M32 option N)`.
- With option 2, mark P16.10 skipped. The behaviour of P16.09 (a tool error that names the panel page) then stays the final fallback.
- With option 3, add a P17 follow-up row to `TODO.md` for `mia connection set-credential` (TTY only, no echo).
- U-08 and S-01 keep their wording (ADR-0043 Consequences). If the owner adds a condition, update `docs/security/secrets.md`.
- **Acceptance test (red before the change):** decision task, no code test. Evidence: the ADR status line names M32; `docs:check` PASS.
- **Docs:** ADR-0043, `docs/security/secrets.md` (only if the wording changes).
- **Paths:** `docs/architecture/adr/0043-secret-entry-through-url-elicitation.md`, `docs/security/secrets.md`

<a id="p1603"></a>
## P16.03 — Decision: bootstrap setup token and the single-use admin setup page.

**Goal:** The owner's M33 answer says how an agent starts setup before an admin password exists, and S-03 says which single page is authenticated by a link. **Depends on:** ⏸M33.

**Outcome (2026-12-21):** option 2. ADR-0045 is `Accepted (M33 option 2)`, amended by ADR-0058; S-03 carries the admin setup page sentence (the `AGENTS.md` one-liner is unchanged); the P16.14, P16.15 and P17.32 sections below follow option 2; the `mia init` and `mia setup-token` parity rows say no token is printed to a log.

### Design
- Record the answer and flip [ADR-0045](../architecture/adr/0045-mcp-bootstrap-and-admin-scopes.md) to `Accepted (M33 option N)`. The scope part (`configure`, `secrets`, `admin`) is implemented by P16.06 whatever the answer.
- With option 1 or 2, add to the S-03 text in `docs/architecture/invariants.md` (:70): "The one exception is the single-use admin setup page, authenticated by its link and the bootstrap token until the admin password exists." Update the `AGENTS.md` S-03/S-09 row if its one-liner changes.
- With option 3, mark P16.14 and P16.15 skipped and give the wizard steps 2–3 and 8 rows in `docs/mcp/panel-parity.md` "panel first" notes.
- **Acceptance test (red before the change):** decision task, no code test. Evidence: the ADR status line names M33; `docs:check` and `invariants:check` PASS.
- **Docs:** ADR-0045, `docs/architecture/invariants.md`, `AGENTS.md`.
- **Paths:** `docs/architecture/adr/0045-mcp-bootstrap-and-admin-scopes.md`, `docs/architecture/invariants.md`, `AGENTS.md`, `docs/mcp/panel-parity.md`

<a id="p1604"></a>
## P16.04 — An agent can test a connection over MCP (`connection_test`).

**Goal:** The agent can press the panel's Test itself: the pilot incident (one stray 401, `auth_error`, the owner had to open the panel) is fixable from chat. **Depends on:** ⛓P15.05 (it changes the same route). **Critical path.**

### An auth_error connection can only be tested from the panel; no MCP tool runs the connection test

- **Symptom:** After a transient 401 the pilot ASC connection stayed on `auth_error`. The agent saw it in `sync_status` but had no tool to run the test, so the owner had to press Test in the panel.
- **Root cause:** The test exists only as the route handler `test_connection` in `backend/mia/panel_api/sources.py:540-578`. That handler releases the stream holds (:547), calls `connector.test_connection` with a timeout (:549), records the field names (:556), sets the identity hash (:558) and plans the first sync (:563-566). No MCP module registers an equivalent (`backend/mia/mcp/tools.py:12-35`).
- **Fix design:**
  - Move the body of `test_connection` into `backend/mia/manage/connections.py::run_connection_test(engine, connector, connection, credential, *, pulls_connectors)`. The route calls it.
  - Add the tool `connection_test(project, connection)` in `backend/mia/mcp/connection_tools.py`. Scope: `sync` (or `propose`, which implies it; `SYNC_SCOPES`, `backend/mia/mcp/sync_tool.py:69-72`); the check reuses `SYNC_SCOPES` until P16.06 adds `Caller.require`.
  - U-09: the connection must be bound to the project or owned by it, otherwise "not found". It returns `ok`, the new `status` and a redacted reason marked untrusted (S-01, S-08). It never returns credential values (U-08).
  - Create the `mia.manage` package and add the import-linter contract `mcp-not-panel-api` (`mia.mcp` must not import `mia.panel_api`).
  - Follow the standard tool checklist.
- **Regression test (red before the fix):** `backend/tests/unit/test_mcp_connection_test.py`, new `test_connection_test_tool_lifts_auth_error_like_the_panel`.
  - **Fixture:** `create_app` on a temp data folder with the App Store Connect fake (`mia.connectors.app_store_connect.fake`). Two projects; one connection bound to project A, set to `auth_error`, with a held stream. A `sync`-scope token restricted to A, and a `read`-only token.
  - **Asserts:** the `sync` token's call returns `ok: true` and `status: active`; the hold is released; a first sync is planned. Called for project B, or with the `read` token, it returns a tool error and the status does not change. Neither the result nor the `mcp_calls` row contains the fake key.
  - **Red today:** `tools/call connection_test` answers "unknown tool".
- **Docs:** `docs/mcp/tools.md` (row + as-built), `docs/mcp/panel-parity.md` (`testConnection` → covered), `docs/connectors/framework.md` ("Credential error": the agent can test), `docs/product/user-journeys.md` J-09.
- **Paths:** `backend/mia/manage/__init__.py`, `backend/mia/manage/connections.py`, `backend/mia/panel_api/sources.py`, `backend/mia/mcp/connection_tools.py`, `backend/mia/mcp/server.py`, `backend/mia/mcp/tools.py`, `backend/pyproject.toml`, `backend/tests/unit/test_mcp_connection_test.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/connectors/framework.md`, `docs/product/user-journeys.md`

<a id="p1605"></a>
## P16.05 — sync_status says why a connection stopped and when it is tested next.

**Goal:** An agent that sees a stopped connection also sees its cause, the last test and the next automatic test, so it can tell the human whether to wait or act. **Depends on:** ⛓P15.03, ⛓P15.07, ⛓P16.04. **Critical path.**

### sync_status has no cause, last test or next test for a stopped connection

- **Symptom:** After P15.07 a row says `connection_status: auth_error`, but not whether a 401 or a required 403 stopped it, nor whether MIA will re-test by itself (P15.03) or only a human can (required 403).
- **Root cause:** P15.03 keeps the backoff in writer memory and exposes nothing; `stream_health` (`backend/mia/mcp/status.py:238-358`) and the `SyncStream` model (`backend/mia/mcp/read_tools.py:158`) have no such fields. Unconfirmed: whether the MCP reader runs in the writer process so it can read that memory; check the wiring in `backend/mia/app.py` (`recheck_auth_errors`, :262-267, :514-518). If not, persist `next_test_at` in `state.sqlite` next to P15.05's `credential_checked_at`.
- **Fix design:**
  - `sync_status` gains per connection `auth_error_cause` (`rejected_401` or `permission_403`, from `last_stopping_job`, `backend/mia/connectors/stale_auth.py`), `last_test_at` (P15.05's checked time), `last_test_result` (redacted, untrusted), `next_test_at` (null for a required 403: "needs a human; run `connection_test` after fixing the permission") and `auth_strikes` while below the P15.02 threshold.
  - `connection_get` (P17.03) shows the same fields when it lands.
- **Regression test (red before the fix):** `backend/tests/unit/test_mcp_failure_state.py`, new `test_sync_status_names_the_stop_cause_and_the_next_test`.
  - **Fixture:** a connection on `auth_error` whose last stop is a 401 and a second whose last stop is a required 403; the P15.03 loop with a manual clock after one failed round.
  - **Asserts:** the first row has `auth_error_cause: rejected_401` and `next_test_at` 15 minutes after the failed round; the second has `permission_403` and `next_test_at: null`; no credential text appears; a project-B token does not see either connection.
  - **Red today:** none of the fields exist.
- **Docs:** `docs/mcp/tools.md` (`sync_status` fields), `docs/product/user-journeys.md` J-09, `docs/panel/panel.md` (connection detail shows the next test).
- **Paths:** `backend/mia/mcp/status.py`, `backend/mia/mcp/reader.py`, `backend/mia/mcp/read_tools.py`, `backend/mia/connectors/stale_auth.py`, `backend/tests/unit/test_mcp_failure_state.py`, `docs/mcp/tools.md`, `docs/product/user-journeys.md`, `docs/panel/panel.md`

<a id="p1606"></a>
## P16.06 — MCP scopes `configure`, `secrets` and `admin`.

**Goal:** Bearer tokens, OAuth grants, the CLI and the panel token form can grant the three new scopes, and every tool checks its scope through one helper. **Critical path.**

### Design
- Make `SCOPES` `("read", "sync", "propose", "configure", "secrets", "admin")` in `backend/mia/mcp/tokens.py:45` and `backend/mia/oauth/store.py:41`.
  - `DEFAULT_SCOPES` stays `("read",)` (`store.py:42`).
  - Scopes are stored as JSON text (`backend/mia/state/schema.py:366`, `:674`), so no migration is needed; fix the two column comments.
  - The panel form's `Scope` literal (`backend/mia/panel_api/agents.py:39`) gains the three scopes, and `max_length=3` (:80) becomes 6.
- Add `Caller.require(scope)` to `backend/mia/mcp/reader.py` (next to `require_read`, :243-245), with the implication `propose ⇒ sync` (ADR-0039) and no other implication. Never an `approve` scope.
- OAuth metadata lists all six scopes (`backend/mia/oauth/server.py:129`, `:142`). The consent page shows each requested scope with one plain line (`server.py:296-307`).
- `mia mcp-token create --scope` accepts the new scopes.
- `writes:guard` gains a test that no scope string contains a `FORBIDDEN_WORDS` token.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_scopes.py`, new `test_new_scopes_are_issued_and_checked_per_call`.
  - **Asserts:**
    - `TokenStore.create` with `configure`, `secrets` and `admin` round-trips through `verify`.
    - An OAuth authorization with `scope=configure admin` issues a grant with those scopes, and the well-known metadata lists the six scopes.
    - `Caller.require("admin")` refuses a `configure` token. `require("sync")` admits `propose`.
    - The tool list is identical for a `read` token and an `admin` token.
  - **Red today:** `TokenError` for an unknown scope.
- **Docs:** `docs/mcp/server.md` (Authentication: the scope table), `docs/panel/panel.md` (token form), ADR-0045 Enforcement line (built).
- **Paths:** `backend/mia/mcp/tokens.py`, `backend/mia/oauth/store.py`, `backend/mia/oauth/server.py`, `backend/mia/mcp/reader.py`, `backend/mia/panel_api/agents.py`, `backend/mia/state/schema.py`, `backend/mia/cli.py`, `backend/tests/unit/test_mcp_scopes.py`, `backend/tests/gates/test_writes_guard.py`, `backend/tests/gates/test_oauth.py`, `panel/src/**` (token form scope checkboxes), `docs/mcp/server.md`, `docs/panel/panel.md`

<a id="p1607"></a>
## P16.07 — A call without the needed scope gets a step-up answer.

**Goal:** A client whose token lacks a scope learns which scope to ask for: HTTP 403 `insufficient_scope` where the transport allows it, the same text as a tool error otherwise. **Depends on:** ⛓P16.06. **Critical path.**

### Design
- Before SDK dispatch, inspect the 2026-07-28 `Mcp-Method`/`Mcp-Name` headers in `mount_app`'s wrapper (`backend/mia/mcp/server.py:315-325`). For `tools/call` of a tool whose required scope the token lacks, answer 403 with `WWW-Authenticate: Bearer error="insufficient_scope", scope="<required>", resource_metadata="..."`.
- The required scope per tool comes from one table, `mia.mcp.tools.TOOL_SCOPES`, which the guide (P16.16) also reads.
- Unconfirmed: whether a 2025-11-25 request (no `Mcp-Name` header) can be classified without parsing the JSON body before the SDK. Check the transport in `.venv/.../mcp/server/streamable_http_manager.py`. If not, keep the tool error for those requests only.
- **Acceptance test (red before the change):** `backend/tests/gates/test_oauth.py`, new `test_a_call_without_its_scope_gets_insufficient_scope`.
  - **Asserts:** a `read` OAuth token calling `sync_request` with `Mcp-Method: tools/call` and `Mcp-Name: sync_request` gets 403 with `error="insufficient_scope"` and `scope="sync"`. Without the headers, it gets a tool error naming `sync`. `TOOL_SCOPES` has a key for every live tool.
  - **Red today:** HTTP 200 with a tool error.
- **Docs:** `docs/mcp/server.md` (Authentication), ADR-0045 (feasibility note).
- **Paths:** `backend/mia/mcp/server.py`, `backend/mia/mcp/tools.py`, `backend/mia/oauth/server.py`, `backend/tests/gates/test_oauth.py`, `docs/mcp/server.md`

<a id="p1608"></a>
## P16.08 — Single-use human links live in state.sqlite.

**Goal:** One durable store for every single-use link MIA sends a human: credential entry, OAuth sign-in, admin setup, token reveal, action review and irreversible-operation confirm. It survives a writer restart. **Critical path.**

### Design
- Migration `0034_human_links` (as built; `0033` went to P15.05). Columns:
  - `link_hash` (SHA-256 of a random 256-bit ID), `purpose` (`credential`, `oauth`, `admin_setup`, `token_reveal`, `review`, `confirm`).
  - `subject` (connection, action, token or operation ID), `payload_digest` (review and confirm), `principal` (token ID, OAuth grant or `setup`).
  - `project_id`, `created_at`, `expires_at` (15 minutes; 60 minutes for `admin_setup`), `used_at`, `outcome` (`pending`, `saved_and_tested`, `saved_test_failed`, `approved_and_applied`, `rejected`, `failed`, `done`, `expired`), `outcome_reason` (redacted).
- Add `backend/mia/state/human_links.py`. `create` returns the clear ID once. `consume` is a compare-and-set on `used_at IS NULL AND expires_at > now`. `outcome` reads the outcome, and `sweep` removes expired rows and deletes any vault record sealed for them (S-01).
- The OAuth PKCE pending map moves into this store in P17.08, where it is needed.
- **Acceptance test (red before the change):** `backend/tests/unit/test_human_links.py`, new `test_a_link_is_single_use_scoped_and_survives_a_restart`.
  - **Asserts:**
    - A created link is consumed once; a second `consume` returns `None`; an expired link returns `None`.
    - Only the hash is stored, never the clear ID.
    - A link created before an engine dispose and re-open is still consumable.
    - `sweep` deletes a sealed record tied to an expired link.
  - **Red today:** the module and the table do not exist.
- **Docs:** `docs/architecture/overview.md` (state.sqlite tables), `docs/data/storage.md`.
- **Paths:** `backend/migrations/versions/0034_human_links.py`, `backend/mia/state/schema.py`, `backend/mia/state/human_links.py`, `backend/tests/unit/test_human_links.py`, `docs/architecture/overview.md`, `docs/data/storage.md`

<a id="p1609"></a>
## P16.09 — Tools can ask the human through URL and form elicitation.

**Goal:** One helper lets a tool return an MCP 2026-07-28 `InputRequiredResult` (URL or form mode) when the call declares the capability. Retries carry only a sealed reference, never data. **Depends on:** ⛓P16.08. **Critical path.**

### Design
- Add `backend/mia/mcp/elicit.py`:
  - `need_url(context, link_url, message)` and `need_confirm(context, schema, message)` return `InputRequiredResult` with one request when the call's `_meta` client capabilities declare `elicitation.url` or `elicitation.form`. `MiaMCPServer.call_tool` already types that return (`backend/mia/mcp/server.py:139`).
  - `need_confirm` never carries a secret field (the spec forbids secrets in form mode) and is used only for the reversible changes listed in the defaults.
  - `requestState` holds only the link ID, sealed by the SDK's `RequestStateSecurity` (`.venv/.../mcp/server/request_state.py:94`) with a key derived from the master key, so a restart keeps it valid.
  - A client that declares neither mode gets a tool error naming the panel page path and saying the client cannot open MIA's secure page. P16.10 replaces this with the printed link if M32 allows it.
  - The claude.ai limits from ADR-0043 apply: one request per result, link under 8 KiB, and `isError` instead of repeating the same link.
- The audit row (`server.py:150-176`) records `input_required` with the link purpose, never the link.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_elicit.py`, new `test_a_tool_asks_by_url_only_when_the_client_declares_it`.
  - **Fixture:** a test tool registered on `build_server` that calls `need_url`.
  - **Asserts:**
    - A call declaring `elicitation.url` gets `InputRequiredResult` with one URL request whose URL starts with the public origin.
    - The retry with the returned `requestState` reaches the tool with the link ID.
    - A tampered `requestState` is refused.
    - A call without the capability gets a tool error and no link.
    - The `mcp_calls` row has no link text.
  - **Red today:** the module does not exist.
- **Docs:** `docs/mcp/server.md` (new "Asking the human" section).
- **Paths:** `backend/mia/mcp/elicit.py`, `backend/mia/mcp/server.py`, `backend/mia/app.py`, `backend/tests/unit/test_mcp_elicit.py`, `docs/mcp/server.md`

<a id="p1610"></a>
## P16.10 — Clients without URL elicitation get a printed single-use link.

**Goal:** On a 2025-era client, or one that does not render URL requests, the human still finishes the step on MIA's page: the agent shows them a single-use link. **Depends on:** ⛓P16.02, ⛓P16.09. **Critical path.**

### Design
- In `need_url`, when the call declares no URL mode, return an ordinary result with `link` (single use, TTL from P16.08), `expires_at` and one sentence for the user. On later calls, the tool reports the link's `outcome` from `human_links`.
- The link is not pre-authenticated: every page behind it asks for the panel session (the admin setup page uses its bootstrap binding, P16.15). The link is never repeated after it is used or expired; the tool then makes a new one.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_elicit.py`, new `test_a_client_without_url_mode_gets_a_printed_single_use_link`.
  - **Asserts:** a call without the capability returns `structuredContent.link`. Opening it twice consumes it once. After use, the next call returns `outcome` and a fresh link only on request.
  - **Red today:** a tool error, no link.
- **Docs:** `docs/mcp/server.md`, ADR-0043 (built note).
- **Paths:** `backend/mia/mcp/elicit.py`, `backend/tests/unit/test_mcp_elicit.py`, `docs/mcp/server.md`
- **As built (2026-12-21, M32 option 1):** links come from `page_origin` (P20.02). "Only on request" is the `new_link` argument of `connection_credential_link`; a link that ran out unused is replaced on the next call. The earlier link is found by its binding (`HumanLinkStore.latest`), since such a client sends no `requestState`. `need_human_confirm` keeps its CLI fallback. See [server](../mcp/server.md#asking-the-human).

<a id="p1611"></a>
## P16.11 — A source credential is entered on a single-use MIA page (`connection_credential_link`).

**Goal:** An agent sends the human to a MIA page where the key is typed; the secret never passes through the LLM, and the agent sees only the outcome. **Depends on:** ⛓P16.04, ⛓P16.06, ⛓P16.09. **Critical path.**

### Design
- **Tool:** `connection_credential_link(project, connection, purpose="read")`, scope `secrets`, in `backend/mia/mcp/connection_tools.py`. `purpose="write"` is refused until P17.10.
  - U-09: the connection must be bound to or owned by the project.
  - It creates a `credential` link bound to the connection, the project and the caller's principal, and returns `need_url`. On retry it returns the outcome only: `saved_and_tested`, `saved_test_failed` (redacted reason, untrusted), `pending` or `expired`.
- **Page:** `GET /connect/{link}` and `POST /api/connect/{link}` in a new `backend/mia/panel_api/connect_page.py`.
  - The page requires a panel session and shows the login (password, plus TOTP when on) first if there is none; the link alone never shows the form.
  - It is styled like the panel, with the connector's credential form from `connector.yaml`, the CSRF header, `Cache-Control: no-store` and `Referrer-Policy: no-referrer`.
  - Submit consumes the link and runs `manage.connections.replace_credential`, which is the code of `PUT /api/connections/{id}/credential` (`backend/mia/panel_api/connections.py:805-830`), and then `run_connection_test` (P16.04).
- `PUBLIC_ROUTES` (`backend/mia/panel_api/auth.py:36-43`) gains only the `GET /connect/{link}` shell; `panel:security` covers it.
- **Acceptance test (red before the change):** `backend/tests/gates/test_secrets.py`, new `test_credential_link_keeps_the_secret_out_of_mcp`.
  - **Fixture:** app with the RevenueCat fake; a `secrets` token restricted to project A.
  - **Asserts:**
    - The agent calls the tool, and a TestClient browser signs in and posts the form.
    - The retry reports `saved_and_tested`.
    - The fake key appears in none of: the tool results, `requestState`, the `mcp_calls` rows, the captured logs.
    - The link opened without a session shows the login, not the form. A reused, expired or project-B link is refused.
  - **Red today:** unknown tool, and `/connect/*` is 404.
- **Docs:** `docs/mcp/tools.md`, `docs/mcp/server.md`, `docs/security/secrets.md`, `docs/panel/panel.md`, `docs/mcp/panel-parity.md` (credential rows: the human path is built; new rows for the `/api/connect/{link}` route as `panel-only: secret-entry page`).
- **Paths:** `backend/mia/mcp/connection_tools.py`, `backend/mia/manage/connections.py`, `backend/mia/panel_api/connect_page.py`, `backend/mia/panel_api/connections.py`, `backend/mia/panel_api/auth.py`, `backend/mia/app.py`, `panel/src/**` (connect page), `backend/tests/gates/test_secrets.py`, `backend/tests/gates/test_panel_security.py`, `docs/mcp/tools.md`, `docs/mcp/server.md`, `docs/security/secrets.md`, `docs/panel/panel.md`, `docs/mcp/panel-parity.md`

<a id="p1612"></a>
## P16.12 — A secret pasted into a tool argument is refused and kept out of the audit.

**Goal:** If a user pastes a key into chat and the agent passes it to a tool, MIA refuses the call, stores no trace of the value and tells the user to rotate it (ADR-0043 risk analysis). **Critical path.**

### Design
- In `MiaMCPServer.call_tool` (`backend/mia/mcp/server.py:137-148`), before dispatch, scan every string argument (nested lists and objects included) against the credential shapes declared in every `connector.yaml` (a new optional `secret_pattern` per credential field), a PEM private-key block, and MIA's own secret shapes: `mia_` bearer tokens (`_TOKEN_SHAPE`, `backend/mia/mcp/tokens.py:49`), `mia_at_`, `mia_rt_`, `mia_ac_` (`backend/mia/oauth/store.py:43-45`), `mia_cs_` (`backend/mia/oauth/registry.py:44`) and `mia_setup_` (P16.14).
- On a match:
  - Refuse with a tool error: "this looks like a secret; MIA never takes secrets in chat. Rotate it and use `connection_credential_link`."
  - Replace the argument by `[redacted]` in the audit row, on both audit paths (`_audit` calls at :145 and :147, body :150-176), and register the value with the log redactor (`backend/mia/vault/redact.py`).
- No tool input schema has a secret field; `mcp:conformance` asserts this.
- **Acceptance test (red before the change):** `backend/tests/gates/test_secrets.py`, new `test_a_pasted_secret_is_refused_and_never_audited`.
  - **Asserts:** `sql_query` with a fake ASC private key block (or a `mia_` token) inside the SQL text returns the refusal. The `mcp_calls` row and the captured logs do not contain the value. A `project_overview` call with an ordinary project name is not refused.
  - **Red today:** the query runs (or fails in SQL), and the audit row stores the full argument.
- **Docs:** `docs/security/secrets.md`, `docs/mcp/server.md` (Audit).
- **Paths:** `backend/mia/mcp/server.py`, `backend/mia/connectors/*/connector.yaml` (secret patterns only), `backend/mia/connectors/base/spec.py`, `backend/mia/vault/redact.py`, `backend/tests/gates/test_secrets.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/security/secrets.md`, `docs/mcp/server.md`

<a id="p1613"></a>
## P16.13 — Setup over MCP: `setup_status` and `setup_step`.

**Goal:** The agent knows where setup stands and performs the wizard steps that carry no secret (mode, first project, complete). **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `setup_status()`, scope `read` (or bootstrap, P16.14):
  - From `setup_progress` (`backend/mia/state/setup.py:154`): key backup state without key material, mode, demo status, first project, completion, the "finish setting up" checklist.
  - Plus the auth subset of `GET /api/auth/status`: whether a password is set and whether TOTP is on.
  - Each open step names its tool or link and whether it needs the human.
- `setup_step(step, ...)`, scope `configure` (or bootstrap), where `step` is `mode` (demo/connect), `first_project` or `complete`. It runs `manage.setup` with the same preconditions as `backend/mia/panel_api/setup.py:322-370`. A demo load runs in the writer (T-01), and progress shows in `setup_status`. Installation-wide: an all-projects token.
- Standard tool checklist.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_setup_tools.py`, new `test_setup_steps_over_mcp_match_the_wizard`.
  - **Asserts:**
    - `setup_status` on a fresh state lists the open steps with their tools and contains no key bytes.
    - `setup_step(mode=connect)`, then `first_project`, then `complete` give the same `SetupState` as the panel calls do.
    - `complete` before a mode is chosen is refused with the panel's reason. `first_project` in demo mode is refused. A project-restricted token is refused.
  - **Red today:** unknown tools.
- **Docs:** standard; `docs/panel/panel.md` (wizard: MCP equivalent).
- **Paths:** `backend/mia/manage/setup.py`, `backend/mia/panel_api/setup.py`, `backend/mia/mcp/setup_tools.py`, `backend/mia/mcp/server.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_setup_tools.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/panel/panel.md`

<a id="p1614"></a>
## P16.14 — A fresh install prints a short-lived setup token that reaches only the setup tools.

**Goal:** An agent can connect to a fresh install with a one-time setup token that `mia setup-token` prints; the token reaches only an allow-list of setup tools and dies when setup completes. **Depends on:** ⛓P16.03, ⛓P16.06, ⛓P16.13. **Critical path.**

### Design
- **Printing (M33 option 2):** only `mia setup-token` prints `MIA setup token: mia_setup_<43 chars>`, on its own stdout. `mia init`, the first writer start, the banner ([P21.02](public-readiness-setup-tasks.md#p2102)) and every log line never contain it.
- **Lifetime:** only the token's SHA-256 is stored. One live token at a time: printing a new one revokes the old one. It is valid until the first of: 60 minutes after it was printed (never extended by use), `setup.completed_at` set (`backend/mia/state/setup.py:35`), or a newer token printed. The one-live rule covers `mia setup-token` tokens only; helper setup tokens of [P21.03](public-readiness-setup-tasks.md#p2103) stand outside it.
- **Verification:** `StateTokenVerifier` (`backend/mia/mcp/tokens.py:299-309`) admits it as `MiaAccessToken(token_id="setup", scopes=["configure", "secrets"], projects=None)` with a `bootstrap=True` flag.
  - Only the tools in `BOOTSTRAP_TOOLS` admit it, whatever their usual scope: `setup_status`, `setup_step`, `setup_admin_link`, `project_create`, `app_add`, `sources_catalog`, `connection_create`, `connection_credential_link`, `connection_test`, `connection_discover`, `bindings_set`, `mcp_token_create`. Every other tool answers a tool error; tools not built yet simply do not exist.
  - It never reaches `sql_query`, `sync_request`, any read of synced data, any action tool or any admin tool other than `mcp_token_create` (whose reveal page needs the human's panel session, P17.21).
- `mia_setup_` joins the P16.12 secret shapes.
- **Acceptance test (red before the change):** `backend/tests/unit/test_setup_bootstrap.py`, new `test_bootstrap_token_reaches_only_setup_and_dies_after_setup`.
  - **Fixture:** `mia init` on a temp folder (it prints no token), then `mia setup-token`, whose stdout gives the token; captured logs; a manual clock.
  - **Asserts:**
    - `mia init` stdout and the captured logs hold no `mia_setup_` shape.
    - The printed token calls `setup_status` and `setup_step(mode=connect)`; `sql_query` and `projects_list` are refused.
    - After `mia setup-token`, the old token gets 401 and the new one works.
    - At +61 minutes the token gets 401.
    - After `setup_step(step=complete)` (preconditions met through the panel API) the token gets 401.
  - **Red today:** `mia setup-token` does not exist, and the verifier admits nothing before a token is created.
- **Docs:** `docs/mcp/server.md`, `docs/operations/deployment.md` (the log never holds a token), `docs/security/secrets.md`, `docs/mcp/panel-parity.md` (`mia init`, `mia setup-token` rows).
- **Paths:** `backend/mia/cli.py`, `backend/mia/app.py`, `backend/mia/mcp/tokens.py`, `backend/mia/mcp/setup_tools.py`, `backend/mia/state/setup.py`, `backend/tests/unit/test_setup_bootstrap.py`, `docs/mcp/server.md`, `docs/operations/deployment.md`, `docs/security/secrets.md`, `docs/mcp/panel-parity.md`

<a id="p1615"></a>
## P16.15 — The human sets the admin password, TOTP and key backup on a single-use setup page (`setup_admin_link`).

**Goal:** The admin password, TOTP and the master-key backup are done by the human on one single-use MIA page that the agent opens; the first-come `POST /api/auth/setup` is closed. **Depends on:** ⛓P16.08, ⛓P16.09, ⛓P16.14. **Critical path.**

**Built (2026-12-21):** the page sets the password itself (`POST /api/admin-setup/{link_id}`, public until the password exists) and signs the browser in; TOTP and the key backup then use the panel's own session routes, so contract B is unchanged. `POST /api/auth/setup` takes `code`: the `mia setup-token` token or a live link's ID. The link is bound to the live setup token's hash; helper setup tokens (P21.03) are not built yet, so only the `mia setup-token` token opens it today ([as built](../mcp/tools.md#setup_admin_link-as-built-p1615)).

### Design
- **Tool `setup_admin_link()`**, bootstrap only: returns `need_url` for an `admin_setup` link (P16.08, 60 minutes) bound to the bootstrap principal. On retry it returns `pending`, `done` or `expired`.
- **Page** (`backend/mia/panel_api/admin_setup_page.py`): the only page authenticated by its link and a live setup-principal token (the `mia setup-token` token or a helper setup token of [P21.03](public-readiness-setup-tasks.md#p2103)), never by the link alone after the password exists. It sets the admin password (`AuthService.set_initial_password`), offers TOTP enrolment, and serves the master-key download and confirm. ADR-0034 contract B is unchanged: the first serve needs no re-authentication, a later one does (`backend/mia/panel_api/setup.py:282-319`). It then signs the browser in. Nothing it handles is returned to MCP.
- **First-come closed:** `POST /api/auth/setup` (`backend/mia/panel_api/auth.py:242-257`) now requires the one-time code of a live `admin_setup` link or of a live `mia setup-token` token. The panel wizard's step 2 asks for the code `mia setup-token` printed (M33 option 2). Its links come from `page_origin` ([P20.02](public-readiness-setup-tasks.md#p2002)). A loopback exception is not added: `_client` reads only the socket peer (`auth.py:115-116`), so a reverse proxy on the same host would look like loopback. `PUBLIC_ROUTES` keeps the route, and `panel:security` checks the new rule.
- **Acceptance test (red before the change):** `backend/tests/unit/test_setup_bootstrap.py`, new `test_admin_setup_page_sets_the_password_and_closes_first_come`.
  - **Asserts:**
    - Through the bootstrap token, `setup_admin_link` returns one URL; a TestClient browser sets the password and TOTP, downloads the key once and confirms it; the retry returns `done`.
    - A second open of the link is refused; the key is never in an MCP result or audit row.
    - `POST /api/auth/setup` without a code is 403, with a wrong code 403.
  - **Red today:** unknown tool, and `/api/auth/setup` is first-come.
- **Docs:** `docs/panel/panel.md` (wizard steps 2–3: token prompt and the MCP path), `docs/security/secrets.md`, `docs/mcp/server.md`, `docs/mcp/panel-parity.md` (rows for the admin setup page routes).
- **Paths:** `backend/mia/mcp/setup_tools.py`, `backend/mia/panel_api/auth.py`, `backend/mia/panel_api/setup.py`, `backend/mia/panel_api/admin_setup_page.py`, `backend/mia/app.py`, `panel/src/**` (admin setup page, token prompt in step 2), `backend/tests/unit/test_setup_bootstrap.py`, `backend/tests/gates/test_panel_security.py`, `docs/panel/panel.md`, `docs/security/secrets.md`, `docs/mcp/server.md`, `docs/mcp/panel-parity.md`

<a id="p1616"></a>
## P16.16 — Agent guide resources and setup prompts are generated from code.

**Goal:** An agent can read how to set MIA up, how to connect each source and which tool does what. The text comes from the code, so it cannot drift. **Depends on:** ⛓P16.07. **Critical path.**

### Design
- New resources in `backend/mia/mcp/guide.py`. All are Markdown with the provenance line first (U-03), registered outside the `if reader is not None` block (`backend/mia/mcp/server.py:216-218`), scope `read` or bootstrap.
  - `mia://guide/setup`: the setup state machine from `setup_progress` (`backend/mia/state/setup.py:154`), naming the current step, what is missing and which tool or link does it.
  - `mia://guide/source/{source_id}`: one page per `connector.yaml`: credential field names and where to get them, required permissions, streams, the D-13 write split and known limits. Vendor-supplied text is marked untrusted (S-08).
  - `mia://guide/tools`: every live tool with its scope (`TOOL_SCOPES`), project rule and one-line purpose, generated from the live registry.
- New prompts `connect_source` and `first_question` under `backend/mia/mcp/prompts/` (method templates only, D-11; `instructions:lint` rules).
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_guide.py`, new `test_guide_resources_and_setup_prompts_follow_the_code`.
  - **Asserts:**
    - `resources/list` contains the three URIs, and each body starts with the provenance line.
    - `mia://guide/tools` names exactly the live tools.
    - Registering an extra test tool makes it appear without a docs edit.
    - `mia://guide/source/revenuecat` lists exactly the `connector.yaml` credential field names and no values.
    - `prompts/list` contains `connect_source` and `first_question`.
  - **Red today:** none of these exist; the conformance resource set is `{catalog, caveats}` (`test_mcp_conformance.py:292`).
- **Docs:** `docs/mcp/instructions.md` (Prompts and resources), `docs/mcp/tools.md` (intro).
- **Paths:** `backend/mia/mcp/guide.py`, `backend/mia/mcp/resources.py`, `backend/mia/mcp/server.py`, `backend/mia/mcp/tools.py`, `backend/mia/mcp/prompts/connect_source.md`, `backend/mia/mcp/prompts/first_question.md`, `backend/tests/unit/test_mcp_guide.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/instructions.md`, `docs/mcp/tools.md`

<a id="p1617"></a>
## P16.17 — Server instructions are short, generated and point to the guide.

**Goal:** The instructions fit every client's cap (under 4,000 characters, first 512 self-contained) and are regenerated whenever a tool changes. **Depends on:** ⛓P16.16, ⛓P15.15, ⛓P15.16 (the last P15 edits of `instructions.md`; P15.11 and P15.14 edit it too). **Critical path.**

### The instructions are 5,918 bytes, over Claude Code's 4,096-character cap, and hand-written

- **Symptom:** Clients that cap instructions cut MIA's text, so the rules at the end are lost. The text names tools by hand.
- **Root cause:** `backend/mia/mcp/instructions.md` is a static 5,918-byte file loaded by `load_instructions` (`backend/mia/mcp/server.py:94-97`). `instructions:lint` budgets 2,500 tokens at 3 bytes per token (`infra/scripts/instructions_lint.py:36-37`) and does not cap characters.
- **Fix design:**
  - Keep a template `instructions.md.j2` with the ten headings (`HEADINGS`, `instructions_lint.py:38-40`), shortened. The P15.11, P15.14, P15.15 and P15.16 rules keep their meaning; detail that does not fit moves to `mia://guide/*` or the catalog.
  - `load_instructions` renders it with the live tool names per scope, and `mia dev instructions --write` refreshes the committed `instructions.md` snapshot that the lint reads.
  - The first paragraph (≤512 characters) says: what MIA is, that it does not compute (U-01), that writes need human approval (U-02), and to read `mia://guide/setup` or `mia://guide/tools` first.
  - `instructions:lint` gains `CHAR_CAP = 4000` and a first-paragraph check. `test_mcp_instructions.py` checks that the snapshot equals the render.
- **Regression test (red before the fix):** `backend/tests/unit/test_mcp_instructions.py`, new `test_instructions_fit_the_cap_and_match_the_render`.
  - **Asserts:** `len(load_instructions()) < 4000`; the first 512 characters contain `mia://guide/setup` and "does not compute"; the committed file equals the render; every backticked tool exists; the P15 instruction tests still pass.
  - **Red today:** 5,918 bytes, and no guide URI.
- **Docs:** `docs/mcp/instructions.md`, `docs/development/commands.md` (`instructions:lint` row).
- **Paths:** `backend/mia/mcp/instructions.md`, `backend/mia/mcp/instructions.md.j2`, `backend/mia/mcp/server.py`, `backend/mia/cli.py`, `infra/scripts/instructions_lint.py`, `infra/scripts/test_instructions_lint.py`, `backend/tests/unit/test_mcp_instructions.py`, `docs/mcp/instructions.md`, `docs/development/commands.md`

<a id="p1618"></a>
## P16.18 — The parity table becomes a machine gate (`mcp:parity`).

**Goal:** No panel operation, wizard step, CLI command or MCP tool can change without its parity row, tool docs and guide entry; the repo rule is written down and enforced. **Depends on:** ⛓P16.16. **Critical path.**

### Design
- **Suite:** `backend/tests/gates/test_mcp_parity.py` parses `docs/mcp/panel-parity.md` and checks:
  1. The set of (method, path) in the first table equals the app's OpenAPI, each exactly once. Build it with `get_openapi(routes=create_app(...).routes)`, as `test_panel_security.py:182` does, and also compare against the committed `panel/openapi.json`. Each row's Note starts with the right `operationId`.
  2. Status is `covered`, `planned` or `exception`:
     - `covered`: every backticked tool in the MCP tool column is live.
     - `planned`: the Task cell links a P16/P17 task, and that task is unchecked in `TODO.md`. A checked task with a `planned` row fails.
     - `exception`: the Note has `panel-only:` or `shell only:` plus a reason from the closed list (`approval`, `session`, `secret-entry page`, `static asset`, `host authority`, `developer tool`) and an ADR link.
  3. The second table names every `mia` subcommand of `backend/mia/cli.py::_parser` (:512) and every wizard step of `docs/panel/panel.md` "Setup wizard".
  4. Every live tool has a row in the `docs/mcp/tools.md` tool table and appears in `mia://guide/tools`.
  5. `mia.mcp.tools.TOOLS` equals the live `list_tools` names, so `writes:guard` (`test_writes_guard.py:105-106`) checks the real list.
- **Gate wiring:**
  - `infra/scripts/gate` gets the entry `  mcp:parity)  cd backend || exit 1` + `exec uv run pytest -q tests/gates/test_mcp_parity.py "$@" ;;`.
  - `docs/development/commands.md` gets a row (the `docs:check` commands rule, `infra/scripts/docs_check.py:108-117`), and its K1/K2 prose rows (:10-11) are updated; `infra/scripts/test_gates.py` runs in K1.
  - `docs/development/gates.md` gets a row.
  - `infra/scripts/verify.sh` `task` gets the trigger `^backend/(mia/(mcp|panel_api|app|cli|state/setup)|tests/gates/test_mcp_parity)|^docs/mcp/(panel-parity|tools)\.md|^panel/openapi\.json`, next to `mcp:conformance` (:89-90). `batch` adds `mcp:parity` to the backend loop (:146-147).
  - The rule file `.claude/rules/mcp.md` adds the gate.
  - A new rule file `.claude/rules/panel-api.md` (paths `backend/mia/panel_api/**`, `panel/src/**`) says: "No panel or system change merges without the matching MCP tool or a documented exception, the MCP docs and the regenerated guidance (ADR-0046)."
  - Add `mcp:parity` to the Enforcement cell of U-02 and S-03 in `docs/architecture/invariants.md`, and a new row "MCP parity (ADR-0046)" to the `AGENTS.md` invariants table (within `doc_budget`).
  - Flip ADR-0046 to Accepted (owner instruction 2026-12-09).
- **Deliberate red, once, recorded in RUNLOG:** delete one row (`createProject`): unmapped operation; remove the `connection_test` row from `tools.md`: undocumented tool; mark a planned row's task `[x]`: stale planned row. Each must fail; then restore.
- **Acceptance test (red before the change):** `backend/tests/gates/test_mcp_parity.py::test_every_operation_and_tool_is_mapped`.
  - **Asserts:** the five checks above against the real tree.
  - **Red today:** the suite and the gate entry do not exist, and `TOOLS` drift is unchecked.
- **Docs:** `docs/development/commands.md`, `docs/development/gates.md`, `docs/development/workflow.md` (Definition of Done: parity row), `docs/architecture/invariants.md`, `AGENTS.md`, `.claude/rules/mcp.md`, `.claude/rules/panel-api.md`, ADR-0046.
- **Paths:** `backend/tests/gates/test_mcp_parity.py`, `backend/mia/mcp/tools.py`, `infra/scripts/gate`, `infra/scripts/verify.sh`, `docs/development/commands.md`, `docs/development/gates.md`, `docs/development/workflow.md`, `docs/architecture/invariants.md`, `AGENTS.md`, `.claude/rules/mcp.md`, `.claude/rules/panel-api.md`, `docs/mcp/panel-parity.md`, `docs/architecture/adr/0046-agent-first-setup-and-mcp-parity-rule.md`

<a id="p1619"></a>
## P16.19 — Tool schemas in the docs are generated and checked byte for byte.

**Goal:** Each tool's input and output JSON schema is in a generated docs block, and `mcp:parity` fails on any drift. **Depends on:** ⛓P16.18. **Critical path.**

### Design
- `backend/mia/mcp/docgen.py` renders each tool's `inputSchema` and `outputSchema` (from `build_server(...).list_tools()`, the way `sitegen.py:236-240` does) between markers `<!-- schema:<tool>:begin -->` and `<!-- schema:<tool>:end -->`, in `docs/mcp/tool-schemas.md`. That file is linked from `tools.md`, so `tools.md` stays readable.
- `mia dev mcp-docs --write` refreshes it. `mcp:parity` adds check 6: the file equals the render.
- **Acceptance test (red before the change):** `backend/tests/gates/test_mcp_parity.py::test_tool_schema_docs_match_the_live_schemas`.
  - **Asserts:** the generated file equals the committed file. Adding a field to a test tool's input model makes the check fail.
  - **Red today:** the file does not exist.
- **Docs:** `docs/mcp/tools.md`, `docs/mcp/tool-schemas.md` (new), `docs/development/gates.md`.
- **Paths:** `backend/mia/mcp/docgen.py`, `backend/mia/cli.py`, `backend/tests/gates/test_mcp_parity.py`, `docs/mcp/tool-schemas.md`, `docs/mcp/tools.md`, `docs/development/gates.md`

<a id="p1620"></a>
## P16.20 — Scenario harness: an MCP agent with a test browser that completes MIA's pages.

**Goal:** Scenario tests drive MIA only through MCP. When a tool asks the human, a scripted test browser completes the page, as a person would. **Depends on:** ⛓P16.09.

### Design
- `backend/tests/scenarios/_mcp_agent.py`:
  - `McpAgent(client, token, capabilities)` speaks JSON-RPC to `/mcp` through the `TestClient` of `create_app`, the pattern of `test_scn_expired_credential_recovery.py`. It declares `elicitation.url` and `elicitation.form` (switchable), and on `InputRequiredResult` hands each request to a `HumanBrowser` and retries with `requestState`.
  - `HumanBrowser(script)` opens the URL with its own cookie jar, signs in if asked, fills the form from a script keyed by link purpose, and submits.
  - The harness asserts that the agent side never calls `/api/*` (an ASGI middleware in the test app records paths by client).
- **Acceptance test (red before the change):** `backend/tests/scenarios/test_mcp_agent_harness.py`, new `test_harness_completes_a_url_page_and_retries`.
  - **Fixture:** a test tool that asks `need_url` for a page that records a posted value.
  - **Asserts:** the tool's final result reports the outcome; the browser posted once; the agent client made no `/api` call; with URL mode off, the printed link path is followed instead (when P16.10 is done; skipped with a reason otherwise).
  - **Red today:** the harness does not exist.
- **Docs:** `docs/development/verification.md` (scenario layer: MCP-only scenarios).
- **Paths:** `backend/tests/scenarios/_mcp_agent.py`, `backend/tests/scenarios/test_mcp_agent_harness.py`, `docs/development/verification.md`

<a id="p1621"></a>
## P16.21 — Scenario: an agent recovers an auth_error connection without the panel.

**Goal:** The 2026-12-09 incident is a scenario test. An agent sees the `auth_error` in `sync_status`, runs `connection_test` and gets the connection back, all over MCP. **Depends on:** ⛓P15.02, ⛓P16.04, ⛓P16.20.

### Design
- Use the App Store Connect fake: three 401 strikes from two jobs (P15.02) set `auth_error`. The fake then accepts again.
- The `McpAgent` (sync scope) reads `sync_status`, calls `connection_test`, requests a sync and sees the window filled by the gap scan.
- **Acceptance test (red before the change):** `backend/tests/scenarios/test_scn_agent_recovers_auth_error.py::test_scn_agent_recovers_auth_error`.
  - **Asserts:** the status goes from `auth_error` to `active` through MCP calls only; the stream hold is gone; the next pull covers the missed days; no `/api` call came from the agent client.
  - **Red today:** the scenario file does not exist (the tool lands in P16.04; this proves the whole path).
- **Docs:** `docs/product/user-journeys.md` J-09 (agent path).
- **Paths:** `backend/tests/scenarios/test_scn_agent_recovers_auth_error.py`, `docs/product/user-journeys.md`

<a id="p1622"></a>
## P16.22 — Irreversible CLI jobs are confirmed on a single-use MIA page (`need_human_confirm`).

**Goal:** An operation that loses data irreversibly and has no panel screen (erasure, version-drop compaction) can be started by an agent but runs only after the human confirms on a MIA page with the panel session. **Depends on:** ⛓P16.08, ⛓P16.09. **Critical path.**

### Design
- `need_human_confirm(context, operation, summary, payload)` in `backend/mia/mcp/elicit.py` creates a `confirm` link (P16.08) with the payload digest and returns `need_url`. The operation runs only from the page.
- **Page** `backend/mia/panel_api/confirm_page.py`: panel session required (login first), shows the operation and its summary as plain text (agent-written parts marked untrusted, S-08), refuses if the digest changed, re-authenticates (`reauthenticate`, `backend/mia/panel_api/auth.py:180-200`), then queues the job in the writer (T-01) and records `done` or `failed`.
- A registry `CONFIRMED_OPERATIONS` maps an operation name to its writer job; only names in it are accepted.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_confirm_page.py`, new `test_an_irreversible_job_runs_only_after_the_page_confirm`.
  - **Fixture:** a test operation that records its runs.
  - **Asserts:** the tool call runs nothing; a browser without a session sees the login; with a session but without re-authentication nothing runs; with it, the job runs once; a second submit and a changed payload are refused; the retry reports `done`.
  - **Red today:** the helper and the page do not exist.
- **Docs:** `docs/mcp/server.md` ("Asking the human"), `docs/security/secrets.md` (page rules).
- **Paths:** `backend/mia/mcp/elicit.py`, `backend/mia/panel_api/confirm_page.py`, `backend/mia/panel_api/auth.py`, `backend/mia/app.py`, `panel/src/**` (confirm page), `backend/tests/unit/test_mcp_confirm_page.py`, `backend/tests/gates/test_panel_security.py`, `docs/mcp/server.md`, `docs/security/secrets.md`

<a id="p1701"></a>
## P17.01 — `human_step_link` opens the exact panel page for human-only steps.

**Goal:** For each human step that already has a panel screen (password, sessions, TOTP, a later key download, loosening a guardrail, removing a read-deny pattern, a confidential OAuth client, settings that widen or lose data, a project's or connection's danger zone), the agent can hand the human the exact panel page. **Depends on:** ⛓P16.06, ⛓P16.09. **Critical path.**

### Design
- `human_step_link(step, project?, connection?)`, scope `read`, where `step` is one of the steps listed in the defaults. It returns `need_url` to the panel route on the public origin (or loopback) and performs nothing. Annotations: read-only, idempotent, closed world. A given `project` or `connection` must be in the caller's set (U-09).
- The tool name and description avoid every `FORBIDDEN_WORDS` token.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_human_step_link.py`, new `test_human_step_link_only_points_at_the_panel`.
  - **Asserts:** each step returns a URL on the configured origin with the documented path. State, settings and audit rows other than `mcp_calls` are unchanged. An unknown step, or a project-B `project_settings` link for a project-A token, is a tool error.
  - **Red today:** unknown tool.
- **Docs:** standard.
- **Paths:** `backend/mia/mcp/human_tools.py`, `backend/mia/mcp/server.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_human_step_link.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1702"></a>
## P17.02 — Source catalog over MCP (`sources_catalog`).

**Goal:** The agent can show the human which sources exist, what each needs and how to get it. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `sources_catalog(project?)`, scope `read`: the same cards as `GET /api/sources` (`backend/mia/panel_api/sources.py:369`), through `manage.sources.cards`.
  - Each card has level, auth type, notice, guide steps with official links, credential field names (never values), the syncs flag and the existing connections the caller can see (U-09).
  - Each card links `mia://guide/source/<id>`.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_source_tools.py`, new `test_sources_catalog_matches_the_panel_cards`.
  - **Asserts:** the same source IDs and field names as the panel route. No credential value appears. A project-restricted token sees only its projects' connections.
  - **Red today:** unknown tool.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/sources.py`, `backend/mia/panel_api/sources.py`, `backend/mia/mcp/source_tools.py`, `backend/mia/mcp/server.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_source_tools.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1703"></a>
## P17.03 — Connections over MCP: `connections_list` and `connection_get`.

**Goal:** The agent sees every connection it may see, with the status, streams, bindings, writes flags and auth recovery state the panel shows. **Depends on:** ⛓P16.05, ⛓P16.06. **Critical path.**

### Design
- `connections_list(project)` and `connection_get(project, connection)`, scope `read`, through `manage.connections`, which is the logic of `backend/mia/panel_api/connections.py:760` and `:799`. `connections_list` also covers GitHub connections (`backend/mia/panel_api/github.py:229`) with expiry.
- They show credential field names, never values (U-08), and the P16.05 auth fields.
- A restricted token sees only connections bound to its projects (U-09); `portfolio` needs an all-projects token.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_connection_read_tools.py`, new `test_connections_over_mcp_match_the_panel_without_secrets`.
  - **Asserts:** the same IDs, statuses and stream counts as `GET /api/connections`. The fake key is absent. A project-B connection is invisible to a project-A token.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/connections.py`, `backend/mia/panel_api/connections.py`, `backend/mia/panel_api/github.py`, `backend/mia/mcp/connection_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_connection_read_tools.py`, `backend/tests/gates/test_mcp_conformance.py`, `backend/tests/gates/test_isolation.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1704"></a>
## P17.04 — The agent creates a connection; the human enters its key on the MIA page (`connection_create`).

**Goal:** A new source connection, including a GitHub token connection, is started by the agent; its credential is entered only on the single-use page. **Depends on:** ⛓P16.11, ⛓P16.20, ⛓P17.02. **Critical path.**

### Design
- `connection_create(project, source, display_name)`, scope `configure`. It creates the connection without a credential (status `untested`), through `manage.sources.create_connection`, the logic of `POST /api/sources/{source}/connections` (`backend/mia/panel_api/sources.py:425`) minus the credential. It then returns `connection_credential_link`'s URL request in the same result when the caller also has `secrets`; otherwise it names that tool.
- The page seals the key in one step and tests it (P16.11). `source=github` uses the PAT form, and `PUT /api/github/connections/{id}/token` renewals go through the same link.
- `display_name` is length-limited and served back marked untrusted (S-08).
- **Acceptance test (red before the change):** `backend/tests/scenarios/test_mcp_connection_create.py`, new `test_connection_create_hands_the_key_to_the_page`.
  - **Asserts:**
    - Through `McpAgent` and `HumanBrowser` (P16.20), a RevenueCat fake connection ends `active` and owned by the project.
    - A GitHub connection ends with `credential_set: true`.
    - The input schema has no secret field, and no secret is in any MCP output or audit row.
  - **Red today:** unknown tool.
- **Docs:** standard; `docs/panel/panel.md` (provider dialog: MCP path).
- **Paths:** `backend/mia/manage/sources.py`, `backend/mia/panel_api/sources.py`, `backend/mia/panel_api/github.py`, `backend/mia/panel_api/connect_page.py`, `backend/mia/mcp/connection_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/scenarios/test_mcp_connection_create.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/panel/panel.md`

<a id="p1705"></a>
## P17.05 — Connection and stream settings over MCP: `connection_update` and `stream_set`.

**Goal:** The agent sets sync intervals, pauses history and turns streams on or off within the freshness floor. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `connection_update(project, connection, sync_every?, history_paused?)` and `stream_set(project, connection, stream, enabled?, every?)`, scope `configure`, idempotent. They go through `manage.connections`, the logic of `backend/mia/panel_api/connections.py:833` and `:876`. The ADR-0038 freshness floor is enforced the same way.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_connection_settings.py`, new `test_connection_and_stream_settings_match_the_panel`.
  - **Asserts:** the same state after the MCP calls as after the panel PATCH. An `every` below the floor is the panel's error text. A project-B connection is refused.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/connections.py`, `backend/mia/panel_api/connections.py`, `backend/mia/mcp/connection_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_connection_settings.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1706"></a>
## P17.06 — Sync now and retry failed history over MCP.

**Goal:** The agent can queue a connection-wide sync and re-queue failed history parts, as the panel does. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- Extend `sync_request` (`backend/mia/mcp/sync_tool.py`; scope check at :289-290) with `connection` alone, meaning every enabled stream of a connection the caller can see, the logic of `backend/mia/panel_api/connections.py:911`. Restricted tokens keep U-09.
- Add `stream_history_retry(project, connection, stream)`, scope `sync`, idempotent, the logic of `connections.py:944`.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_sync_request.py`, new `test_connection_wide_sync_and_history_retry_match_the_panel`.
  - **Asserts:** the queued jobs equal those of the panel routes for the same connection. A second call queues nothing new. A project-B connection is refused.
  - **Red today:** `sync_request` narrows to one project's part, and `stream_history_retry` is unknown.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/connections.py`, `backend/mia/panel_api/connections.py`, `backend/mia/mcp/sync_tool.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_sync_request.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1707"></a>
## P17.07 — Discover and bind connection parts over MCP: `connection_discover` and `bindings_set`.

**Goal:** The agent lists what a credential sees and marks which part belongs to the project. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `connection_discover(project, connection)`, scope `configure`, open world: the logic of `backend/mia/panel_api/sources.py:580`. Part names are untrusted (S-08), and no warehouse write is made (T-01).
- `bindings_set(project, op, connection, selector_type, selector_value)`, scope `configure`: the logic of `backend/mia/panel_api/projects.py:502` and `:513`. U-09 conflicts come from `ProjectStore` as tool errors with the panel's text.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_binding_tools.py`, new `test_discover_and_bind_match_the_panel`.
  - **Asserts:**
    - Discover returns the fake account's parts, marked untrusted.
    - Binding a part makes `project_overview` list it.
    - Binding a part already owned by project B is refused with the 409 text. Removing a binding works and is idempotent.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/bindings.py`, `backend/mia/panel_api/sources.py`, `backend/mia/panel_api/projects.py`, `backend/mia/mcp/connection_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_binding_tools.py`, `backend/tests/gates/test_mcp_conformance.py`, `backend/tests/gates/test_isolation.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1708"></a>
## P17.08 — OAuth sources sign in through the credential link, and the pending sign-in survives a restart.

**Goal:** For `oauth2_user` sources (Google), the agent's credential link starts the provider sign-in in the human's browser; the code and state never reach the agent, and a restart does not lose the pending sign-in. **Depends on:** ⛓P16.11, ⛓P16.20. **Critical path.**

### Design
- `connection_credential_link` with an OAuth source creates an `oauth` link (P16.08).
- The OAuth PKCE pending map moves out of process memory (`backend/mia/panel_api/user_oauth.py:97`, `:179-187`, `PENDING_TTL` :55) into `oauth` rows of `human_links`. The verifier is sealed in the vault under a per-link record ID and deleted when consumed or swept (S-01).
- The page calls `manage.user_oauth.start` (the logic of `user_oauth.py:163-188`) and redirects to the provider. The provider returns to `/oauth/callback`, and `POST /api/oauth/complete` (:191-240) finishes as today under the human's panel session, then records the link outcome.
- **Acceptance test (red before the change):** `backend/tests/scenarios/test_mcp_oauth_source.py`, new `test_oauth_source_sign_in_through_the_link`.
  - **Asserts:**
    - With the GA4 fake provider, `McpAgent` gets the link and `HumanBrowser` follows the redirect and callback, with the app re-created between start and callback.
    - The retry reports `saved_and_tested`.
    - No authorization code, state or refresh token appears in MCP outputs or audit rows.
  - **Red today:** the link page has no OAuth branch, and the pending entry is lost on re-create.
- **Docs:** standard; `docs/security/secrets.md` (PKCE verifier sealed).
- **Paths:** `backend/mia/manage/user_oauth.py`, `backend/mia/panel_api/user_oauth.py`, `backend/mia/panel_api/connect_page.py`, `backend/mia/mcp/connection_tools.py`, `backend/tests/scenarios/test_mcp_oauth_source.py`, `backend/tests/unit/test_user_oauth_api.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/security/secrets.md`

<a id="p1709"></a>
## P17.09 — Disconnect and write-key removal over MCP.

**Goal:** The agent can disconnect a connection after a human confirm and delete a write key; both only reduce what can happen. **Depends on:** ⛓P16.04, ⛓P16.09, ⛓P17.01. **Critical path.**

### Design
- `connection_disconnect(project, connection)`, scope `admin`, destructive. It uses `need_confirm`, naming the connection and the affected projects. Without form mode it returns `human_step_link(step=connection)`. Logic: `backend/mia/panel_api/connections.py:966`. Synced data stays (U-04).
- `connection_writes_disable(project, connection)`, scope `configure`: the logic of `backend/mia/panel_api/write_credentials.py:121`.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_connection_admin_tools.py`, new `test_disconnect_needs_a_confirm_and_writes_disable_reduces`.
  - **Asserts:**
    - Disconnect with form mode declined changes nothing; accepted, it removes both keys and keeps the lake files.
    - Without form mode it returns the link and changes nothing.
    - `connection_writes_disable` removes the write record and leaves the read credential.
    - A project-B connection is refused.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/connections.py`, `backend/mia/panel_api/connections.py`, `backend/mia/panel_api/write_credentials.py`, `backend/mia/mcp/connection_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_connection_admin_tools.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1710"></a>
## P17.10 — The write key is entered by the human on the credential page (D-13).

**Goal:** The agent can send the human to enter a write key; enabling writes stays a human act on a MIA page and never reaches MCP. **Depends on:** ⛓P16.11. **Critical path.**

### Design
- `connection_credential_link(purpose="write")` is accepted only for ad networks in `PLATFORMS` (`backend/mia/actions/catalog.py`). The page stores into `connection_write.<id>` through the logic of `backend/mia/panel_api/write_credentials.py:75`, never touching the read record.
- `writes:guard`'s write-record users check (`test_the_write_credential_is_named_only_by_its_owners`, `test_writes_guard.py:221-224`) gains `mia.panel_api.connect_page` (and `mia.manage.write_credentials` if the logic moves) as allowed modules, and nothing under `mia.mcp`.
- **Acceptance test (red before the change):** `backend/tests/gates/test_writes_guard.py`, new `test_write_key_link_stores_only_the_write_record`.
  - **Asserts:** the link page stores `connection_write.<id>` and the read credential is unchanged; `purpose="write"` for a non-ad source is refused; the write key is in no MCP output, audit row or log; a planted reference to the write record in `mia.mcp.connection_tools` fails the users check.
  - **Red today:** `purpose="write"` is refused (P16.11).
- **Docs:** standard; `docs/writes/approval-engine.md` (write key from the link page).
- **Paths:** `backend/mia/manage/write_credentials.py`, `backend/mia/panel_api/write_credentials.py`, `backend/mia/panel_api/connect_page.py`, `backend/mia/mcp/connection_tools.py`, `backend/tests/gates/test_writes_guard.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/writes/approval-engine.md`

<a id="p1711"></a>
## P17.11 — Projects over MCP: `project_create`, `project_update` and a fuller `project_overview`.

**Goal:** The agent creates and edits projects and sees bindings, usable connections and the publish state the panel shows. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `project_create(name, aliases?, description?, currency_hint?)`, scope `configure`, needs an all-projects token (U-09). Logic: `backend/mia/panel_api/projects.py:346`.
- `project_update(project, ...)`, scope `configure`, idempotent. Logic: `projects.py:368`.
- `project_overview` gains bindings with selector and method, usable connections and the warehouse publish state, like `projects.py:362`.
- Names are length-limited and served back marked untrusted (S-08).
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_project_tools.py`, new `test_project_create_update_and_overview_match_the_panel`.
  - **Asserts:**
    - The created project equals one made through the panel.
    - A restricted token is refused on create, and on update of another project.
    - `project_overview` has `bindings` and `publish` fields.
    - A name with a control character is served escaped.
  - **Red today:** unknown tools, and missing fields.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/projects.py`, `backend/mia/panel_api/projects.py`, `backend/mia/mcp/project_tools.py`, `backend/mia/mcp/read_tools.py`, `backend/mia/mcp/reader.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_project_tools.py`, `backend/tests/gates/test_mcp_conformance.py`, `backend/tests/gates/test_isolation.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1712"></a>
## P17.12 — Project deletion over MCP after a human confirm (`project_delete`).

**Goal:** A project can be deleted from chat only after the human types its name in a form elicitation; the raw lake stays. **Depends on:** ⛓P16.09, ⛓P17.01, ⛓P17.11. **Critical path.**

### Design
- `project_delete(project)`, scope `admin`, destructive, idempotent. `need_confirm` asks for the exact project name; without form mode it returns `human_step_link(step=project_settings)`. Logic: `backend/mia/panel_api/projects.py:410` (the P12.17 rules for bindings and project-only connections). U-04: the lake is untouched, so a form confirm is acceptable here (see the defaults).
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_project_tools.py`, new `test_project_delete_needs_the_typed_name`.
  - **Asserts:** a wrong name or a declined confirm changes nothing; the right name deletes exactly what the panel deletes; lake files are unchanged; without form mode, a link is returned.
  - **Red today:** unknown tool.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/projects.py`, `backend/mia/panel_api/projects.py`, `backend/mia/mcp/project_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_project_tools.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1713"></a>
## P17.13 — Apps over MCP: `app_add`, `app_update` and `app_remove`.

**Goal:** The agent adds a project's apps from a store link or IDs, edits them and removes them; store links are parsed, never fetched. **Depends on:** ⛓P17.11. **Critical path.**

### Design
- The three tools, scope `configure`, use the logic of `backend/mia/panel_api/projects.py:436`, `:455` and `:491`, including the store-link parsing, the optional store connection (which binds `store_app`) and store-key uniqueness (U-09). No outbound call (U-05).
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_app_tools.py`, new `test_apps_over_mcp_match_the_panel`.
  - **Asserts:**
    - An App Store link and a Play link parse to the same keys as in the panel.
    - The egress recorder sees no request.
    - A duplicate store key in another project is refused.
    - Remove deletes the `store_app` binding.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/projects.py`, `backend/mia/panel_api/projects.py`, `backend/mia/mcp/project_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_app_tools.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1714"></a>
## P17.14 — Project repositories over MCP.

**Goal:** The agent lists the repositories a GitHub token can read and adds, edits or removes a project's repositories. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `github_repos_list(project, connection)`, scope `read`, open world. Logic: `backend/mia/panel_api/github.py:277`. Names are untrusted, and bindings are filtered to the caller's projects.
- `repo_list` gains role, paths and connection ID (`github.py:302`).
- `project_repo_add`, `project_repo_update` and `project_repo_remove`, scope `configure`. Logic: `github.py:309`, `:338` and `:351`. The read-deny list still applies (S-04).
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_repo_admin_tools.py`, new `test_project_repos_over_mcp_match_the_panel`.
  - **Asserts:**
    - With the fake GitHub API, the listed repos equal the panel's.
    - An added repo becomes readable by `repo_tree`, while a denied path stays unreadable.
    - A project-B binding is invisible.
  - **Red today:** unknown tools.
- **Docs:** standard; `docs/integrations/github.md`.
- **Paths:** `backend/mia/manage/repos.py`, `backend/mia/panel_api/github.py`, `backend/mia/mcp/repo_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_repo_admin_tools.py`, `backend/tests/gates/test_repo.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/integrations/github.md`

<a id="p1715"></a>
## P17.15 — The repo read-deny list over MCP, tighten-only.

**Goal:** The agent can read the deny list and add patterns. Removing a pattern widens its own access, so that goes to the human. **Depends on:** ⛓P16.04, ⛓P17.01. **Critical path.**

### Design
- `repo_read_deny_get()`, scope `read`, and `repo_read_deny_set(add?, remove?)`, scope `admin`; both installation-wide (all-projects token). Logic: `backend/mia/panel_api/github.py:376` and `:382`.
- `add` applies. Any `remove` changes nothing and returns `human_step_link(step=repos)`.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_repo_admin_tools.py`, new `test_read_deny_is_tighten_only_over_mcp`.
  - **Asserts:** an added pattern makes `repo_read` refuse a file; a remove request leaves the list unchanged and returns the link; a restricted token is refused.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/repos.py`, `backend/mia/panel_api/github.py`, `backend/mia/mcp/repo_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_repo_admin_tools.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1716"></a>
## P17.16 — SKAN conversion value schemas over MCP.

**Goal:** The agent lists, adds and removes a project's conversion value schemas, stored as the owner gives them. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `cv_schemas_list(project)` (scope `read`), plus `cv_schema_add` and `cv_schema_remove` (scope `configure`). Logic: `backend/mia/panel_api/projects.py:528`, `:534` and `:553`. MIA computes nothing (U-01); agent-written meanings are served back marked untrusted (S-08).
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_cv_schema_tools.py`, new `test_cv_schemas_over_mcp_match_the_panel`.
  - **Asserts:** the same rows and IDs as the panel. Remove is idempotent. A project-B schema is refused.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/projects.py`, `backend/mia/panel_api/projects.py`, `backend/mia/mcp/project_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_cv_schema_tools.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1717"></a>
## P17.17 — Unassigned parts over MCP: `unassigned_list` and `unassigned_assign`.

**Goal:** The agent sees data that belongs to no project, with the panel's reason, and assigns a part to a project. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `unassigned_list()`, scope `read`, all-projects token only (U-09). Logic: `backend/mia/panel_api/unassigned.py:283`, with the same reasons (`unbound`, `conflict`, `no_app`, `unmatched`, `unsupported`) and kinds. Rows are untrusted text (S-08), and the fixed SQL runs through the query worker (T-01).
- `unassigned_assign(project, ...)`, scope `configure`, all-projects token only. Logic: `unassigned.py:366`.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_unassigned_tools.py`, new `test_unassigned_over_mcp_matches_the_panel`.
  - **Asserts:** the same groups as the panel. A restricted token is refused. An assignment moves the part on the next warehouse run.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/unassigned.py`, `backend/mia/panel_api/unassigned.py`, `backend/mia/mcp/project_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_unassigned_tools.py`, `backend/tests/gates/test_isolation.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1718"></a>
## P17.18 — Settings over MCP: `settings_get` and `settings_set`, safe changes only.

**Goal:** The agent reads the settings and applies the changes that neither lose data nor widen access; the rest goes to the panel's Settings screen. **Depends on:** ⛓P16.04, ⛓P17.01. **Critical path.**

### Design
- `settings_get()`, scope `admin`, all-projects token: the logic of `backend/mia/panel_api/settings.py:351`, without key material. It shows the `mia rotate-key` command.
- `settings_set(public_url?, backups_keep?, retention?, update_check?)`, scope `admin`, all-projects token. Logic: `settings.py:357`, `:373`, `:387` and `:400`.
  - Applying at once: a higher backup keep, a longer retention, and turning the update check off.
  - Changing nothing and returning `human_step_link(step=settings)`: a public URL change (it changes the OAuth audience; HTTPS only, S-09), turning the update check on (U-05 outbound call), a lower backup keep and a shorter retention (irreversible).
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_settings_tools.py`, new `test_settings_over_mcp_apply_only_safe_changes`.
  - **Asserts:**
    - A longer retention applies.
    - A shorter retention, `update_check=true` and a new public URL change nothing and return the link.
    - A restricted token is refused.
    - `settings_get` has no key bytes.
  - **Red today:** unknown tools.
- **Docs:** standard; `docs/operations/backup-restore.md`.
- **Paths:** `backend/mia/manage/settings.py`, `backend/mia/panel_api/settings.py`, `backend/mia/mcp/admin_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_settings_tools.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/operations/backup-restore.md`

<a id="p1719"></a>
## P17.19 — Logs and the call audit over MCP: `logs_get` and `mcp_calls_list`.

**Goal:** The agent can read the redacted process log and the MCP call audit to diagnose problems itself. **Depends on:** ⛓P16.04, ⛓P16.06, ⛓P16.12. **Critical path.**

### Design
- `logs_get(limit?)`, scope `admin`, all-projects token: the logic of `backend/mia/panel_api/settings.py:408`. It is redacted (S-01), and message text is untrusted (S-08).
- `mcp_calls_list(limit?, tool?)`, scope `admin`: the logic of `backend/mia/panel_api/agents.py:220`. An all-projects token sees every call; a restricted token sees only its own token's calls (`mcp_calls` has no project column). Arguments are untrusted, and P16.12 redaction applies.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_audit_tools.py`, new `test_logs_and_calls_over_mcp_are_redacted_and_scoped`.
  - **Asserts:** a planted secret in a log line comes back redacted; a restricted admin token sees only its own calls and is refused on `logs_get`; hostile text is marked untrusted.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/manage/audit.py`, `backend/mia/panel_api/settings.py`, `backend/mia/panel_api/agents.py`, `backend/mia/mcp/admin_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_audit_tools.py`, `backend/tests/gates/test_isolation.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1720"></a>
## P17.20 — Agent token list and revoke, and the bundle, over MCP.

**Goal:** The agent lists and revokes tokens and can hand over the Claude Desktop bundle. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `tokens_list()` and `token_revoke(token_id)`, scope `admin`, all-projects token. Logic: `backend/mia/panel_api/agents.py:157` and `:189`. Metadata only, never a token or hash (U-08).
- `mcp_bundle_get()`, scope `read`: the bytes of `agents.py:202` as an embedded blob resource; no token or user data inside.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_token_admin_tools.py`, new `test_token_list_revoke_and_bundle_over_mcp`.
  - **Asserts:** the list equals the panel's metadata with no `mia_` token shape or hash; a revoked token gets 401 on its next request; the bundle bytes equal the panel download; a restricted token is refused on list and revoke.
  - **Red today:** unknown tools.
- **Docs:** standard; `docs/mcp/server.md` (Authentication).
- **Paths:** `backend/mia/manage/tokens.py`, `backend/mia/panel_api/agents.py`, `backend/mia/mcp/admin_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_token_admin_tools.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/server.md`, `docs/mcp/panel-parity.md`

<a id="p1721"></a>
## P17.21 — A new agent token is shown once on a MIA page (`mcp_token_create`).

**Goal:** The agent can create a token whose value the human sees once on a MIA page, never in chat. **Depends on:** ⛓P16.08, ⛓P16.09, ⛓P16.14, ⛓P20.02. **Critical path.**

**Built (2026-12-21):** the reveal link comes from `page_origin` ([P20.02](public-readiness-setup-tasks.md#p2002), [amendments](public-readiness-setup-tasks.md#released-amendments)); a client without URL elicitation gets the printed link of P16.10 (`new_link`). The vault seals the checked *request*, not a token: the token is created on the page with the scopes and projects the human kept, so a link nobody opens never leaves a live token behind ([as built](../mcp/tools.md#mcp_token_create-as-built-p1721)).

### Design
- `mcp_token_create(name, scopes, projects?, tables?)`, scope `admin` (or bootstrap):
  - For a normal caller, scopes and projects may never be wider than the caller's own; otherwise the call is refused (S-03).
  - It creates the token through `TokenStore.create` (`backend/mia/mcp/tokens.py:142-201`), seals the clear value under a `token_reveal` link (P16.08) and returns `need_url`.
- **Reveal page** `backend/mia/panel_api/reveal_page.py`: panel session required (the link alone reveals nothing, per the URL elicitation rule against pre-authenticated links). It shows the requested scopes and projects; the human may narrow them, and under the bootstrap principal the human's confirmation there replaces the "not wider than the caller" rule. It then shows the token and the client snippets (`client_snippets`, `tokens.py:317-333`) once, deletes the sealed value and records `done`.
- The human puts the token into the client's configuration, never into chat (P16.12 refuses it there).
- **Acceptance test (red before the change):** `backend/tests/gates/test_secrets.py`, new `test_token_create_over_mcp_returns_a_reveal_link_not_a_token`.
  - **Asserts:**
    - No `mia_` token shape is in any MCP output or audit row.
    - The reveal page without a session shows the login; with one it shows the token once; a second open is refused.
    - A `configure`+`admin` token cannot create a `propose` token. A restricted caller cannot create an all-projects token.
    - Under the bootstrap token, the created scopes are those the human confirmed on the page.
  - **Red today:** unknown tool.
- **Docs:** standard; `docs/mcp/server.md` (Authentication), `docs/security/secrets.md`.
- **Paths:** `backend/mia/manage/tokens.py`, `backend/mia/panel_api/reveal_page.py`, `backend/mia/app.py`, `backend/mia/mcp/admin_tools.py`, `backend/mia/mcp/tools.py`, `panel/src/**` (reveal page), `backend/tests/gates/test_secrets.py`, `backend/tests/gates/test_panel_security.py`, `docs/mcp/tools.md`, `docs/mcp/server.md`, `docs/security/secrets.md`, `docs/mcp/panel-parity.md`

<a id="p1722"></a>
## P17.22 — OAuth clients, grants and DCR over MCP.

**Goal:** The agent lists OAuth clients and grants, creates public clients and revokes clients and grants. Confidential clients and turning DCR on go to the human. **Depends on:** ⛓P16.04, ⛓P17.01. **Critical path.**

### Design
- `oauth_clients_list`, `oauth_client_create` (public only; `confidential=true` returns `human_step_link(step=oauth)`), `oauth_client_revoke`, `oauth_grant_revoke` and `oauth_dcr_set` (off applies; on returns the link), all scope `admin`, all-projects token. Logic: `backend/mia/panel_api/oauth_clients.py:132-170`. Never a secret or hash (U-08).
- **Acceptance test (red before the change):** `backend/tests/gates/test_oauth.py`, new `test_oauth_admin_over_mcp_is_tighten_only`.
  - **Asserts:**
    - A public client created over MCP can run the authorization flow.
    - A revoked grant's token gets 401.
    - `oauth_dcr_set(true)` leaves `/oauth/register` at 404 and returns the link.
    - No `client_secret` appears.
  - **Red today:** unknown tools.
- **Docs:** standard; `docs/mcp/server.md`.
- **Paths:** `backend/mia/manage/oauth_clients.py`, `backend/mia/panel_api/oauth_clients.py`, `backend/mia/mcp/admin_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/gates/test_oauth.py`, `docs/mcp/tools.md`, `docs/mcp/server.md`, `docs/mcp/panel-parity.md`

<a id="p1723"></a>
## P17.23 — An OAuth grant can be restricted to projects.

**Goal:** A remote client authorized by OAuth can be limited to chosen projects on the consent page, as a bearer token can (U-09). **Depends on:** ⛓P16.06. **Critical path.**

### OAuth grants always get every project and table

- **Symptom:** A user who connects claude.ai through OAuth cannot keep it away from other projects.
- **Root cause:** `OAuthStore.verify` builds `MiaAccessToken(..., projects=None, tables=None)` (`backend/mia/oauth/store.py:288-298`). The module docstring states it (`store.py:9-10`), and the consent page (`backend/mia/oauth/server.py:296-307`) has no project choice.
- **Fix design:**
  - The consent page adds an optional project selection (default: all projects).
  - Migration `0035_oauth_grant_projects`: a `oauth_grant_projects` table, like `mcp_token_projects`. `verify` fills `projects`, and refresh rotation keeps it.
  - Configuration tools then refuse other projects through the same `Caller` check.
- **Regression test (red before the fix):** `backend/tests/gates/test_oauth.py`, new `test_a_grant_restricted_to_one_project_cannot_read_another`.
  - **Asserts:** a grant consented for project A reads A, gets "not found" for B, and cannot use `portfolio`; after a refresh the restriction holds.
  - **Red today:** B is readable.
- **Docs:** `docs/mcp/server.md`, ADR-0045 (built).
- **Paths:** `backend/migrations/versions/0035_oauth_grant_projects.py`, `backend/mia/state/schema.py`, `backend/mia/oauth/store.py`, `backend/mia/oauth/server.py`, `backend/tests/gates/test_oauth.py`, `backend/tests/gates/test_isolation.py`, `docs/mcp/server.md`

<a id="p1724"></a>
## P17.24 — Guardrails over MCP, tighten-only: `guardrails_get` and `guardrails_set`.

**Goal:** The agent sees every write setting the panel shows and can only tighten them. Every loosening goes to the human. **Depends on:** ⛓P16.04, ⛓P17.01. **Critical path.**

### Design
- `guardrails_get(project)`, scope `read`: the logic of `backend/mia/panel_api/actions.py:845`. It covers per-platform enablement, numeric limits with defaults and ranges, budget ceilings, account limits and the newest setting changes from `write_setting_events`.
- `guardrails_set(project, change)`, scope `admin`, through `manage.guardrails`, the logic of `actions.py:851-887` on `backend/mia/actions/guardrails.py` (which imports neither `approval` nor `executor`).
  - Applying: master switch off, disabling an action type, lowering a limit, ceiling or account limit.
  - Changing nothing and returning `human_step_link(step=guardrails)`: switch on (the default is off, `guardrails.py:115`), enabling, raising, removing a ceiling.
  - Events record actor `mcp:<token_id>`.
- **Acceptance test (red before the change):** `backend/tests/gates/test_writes_guard.py`, new `test_guardrails_over_mcp_only_tighten`.
  - **Asserts:**
    - Lowering a limit writes one event with actor `mcp:`.
    - Raising it, enabling a type and switching on change no setting and return the link.
    - Switching off takes effect, and a later proposal is refused by `actions_propose`.
    - The import contracts still pass.
  - **Red today:** unknown tools.
- **Docs:** standard; `docs/writes/approval-engine.md` (guardrails from MCP).
- **Paths:** `backend/mia/manage/guardrails.py`, `backend/mia/panel_api/actions.py`, `backend/mia/actions/guardrails.py`, `backend/mia/mcp/action_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/gates/test_writes_guard.py`, `backend/tests/gates/test_mcp_conformance.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/writes/approval-engine.md`

<a id="p1725"></a>
## P17.25 — Proposal review detail, a cancel reason and manual-step dismissal over MCP.

**Goal:** `actions_get` shows what the panel review shows, and `actions_cancel` takes a reason and can close a manual step; both only reduce what can happen. **Depends on:** ⛓P16.06. **Critical path.**

### Design
- `actions_get` (`backend/mia/mcp/action_tools.py:537`) gains guardrail results, `reauthentication_required`, `approve_all_eligible`, `undo_available` and `manual_link`, read-only, as `backend/mia/panel_api/actions.py:409` builds them. `manual_link` today comes from `ApprovalService.manual_link` (`backend/mia/actions/approval.py:620`); it moves to the new module below.
- `actions_cancel` (`action_tools.py:584-598`) already cancels per action (`action_ids`; `ProposalService.cancel`, `backend/mia/actions/proposals.py:516-541`, pending actions only). It gains `reason` (stored in the event detail) and closes `manual_required` actions too, like the panel's dismiss.
- Dismissal lives on `ApprovalService.dismiss_manual` (`approval.py:673`), which `mia.mcp` may not reach. Move `_manual`, `manual_link`, `dismiss_manual` and `_close_manual` (`approval.py:608-690`) into a new `backend/mia/actions/manual.py` that imports neither `approval` nor `executor`; `ApprovalService` delegates to it, and the panel routes are unchanged. Audit actor `mcp:<token_id>`.
- The panel's human `reject` (status `rejected`) stays a panel act; the agent's equivalent is `cancelled`.
- **Acceptance test (red before the change):** `backend/tests/unit/test_action_tools_checks.py`, new `test_actions_get_matches_the_review_and_cancel_takes_a_reason_and_manual_steps`.
  - **Asserts:**
    - `actions_get` has the five fields equal to the panel review.
    - `actions_cancel(action_ids=[a], reason=r)` cancels only `a` and records `r`.
    - A `manual_required` action is closed `cancelled` and the fake platform gets no request.
    - `writes:guard` contracts pass (no import of `approval` from `mia.mcp`, indirect included).
  - **Red today:** missing fields, no `reason`, and `cancel` skips `manual_required` actions (`proposals.py:531`).
- **Docs:** standard; `docs/writes/approval-engine.md`.
- **Paths:** `backend/mia/actions/manual.py`, `backend/mia/actions/approval.py`, `backend/mia/actions/proposals.py`, `backend/mia/panel_api/actions.py`, `backend/mia/mcp/action_tools.py`, `backend/tests/unit/test_action_tools_checks.py`, `backend/tests/gates/test_writes_guard.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/writes/approval-engine.md`

<a id="p1726"></a>
## P17.26 — Undo proposals and manual-step verification over MCP.

**Goal:** The agent turns an applied action's inverse into a new proposal and verifies a manual step by reading it back; neither writes to the ad account. **Depends on:** ⛓P17.25. **Critical path.**

### Design
- `actions_undo_propose(project, action_id)`, scope `propose`, open world. It creates a new proposal from the stored inverse (logic of `backend/mia/panel_api/actions.py:602`) with the token as proposer; it still needs per-action approval (U-02).
- `action_verify_manual(project, action_id)`, scope `propose`, open world, idempotent. It reads back the fields and marks the action applied only when every field holds. Nothing is sent. The logic is `ApprovalService.verify_manual` (`backend/mia/actions/approval.py:630`) with `_verdict` (:584); it moves to `mia.actions.manual` (P17.25) on the read-only live path, without `approval` or `executor`.
- **Acceptance test (red before the change):** `backend/tests/unit/test_action_tools_checks.py`, new `test_undo_proposes_and_verify_reads_back_without_writing`.
  - **Asserts:**
    - Undo creates a `pending` proposal whose payload is the inverse, with no approval.
    - Verify with matching fake state marks the action applied, and with a mismatch it stays `manual_required`.
    - The fake platform records no write request; `writes:guard` contracts pass.
  - **Red today:** unknown tools.
- **Docs:** standard.
- **Paths:** `backend/mia/actions/manual.py`, `backend/mia/actions/approval.py`, `backend/mia/actions/proposals.py`, `backend/mia/panel_api/actions.py`, `backend/mia/mcp/action_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_action_tools_checks.py`, `backend/tests/gates/test_writes_guard.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`

<a id="p1727"></a>
## P17.27 — The human approves one action on a single-use review page (`actions_review_link`).

**Goal:** As decided in M31, the agent can open a per-action review page. The human approves there after re-authentication, and MCP never approves or executes. **Depends on:** ⛓P16.01, ⛓P16.08, ⛓P16.09, ⛓P20.02. **Critical path.**

**Built (2026-12-21):** the review link comes from `page_origin` ([P20.02](public-readiness-setup-tasks.md#p2002), [amendments](public-readiness-setup-tasks.md#released-amendments)); a client without URL elicitation gets the printed link of P16.10 (`new_link`). `ApprovalService.approve` takes the link's `review_digest` (it refuses without `reauthenticated=True`); the page can also reject; a payload change is simulated in the scenario by dropping the payload trigger, since the stored payload is otherwise immutable ([as built](../mcp/tools.md#actions_review_link-as-built-p1727)).

### Design
- `actions_review_link(project, action_id)`, scope `propose`. It creates a `review` link (P16.08) bound to the action ID, its payload digest and the principal, and returns `need_url`. On retry it returns only `approved_and_applied`, `rejected`, `failed` (redacted), `pending` or `expired`. It never returns an approval ID or signature.
- The review page `backend/mia/panel_api/review_page.py`:
  - It needs a panel session and shows the action as the panel detail does, with untrusted text marked.
  - It always calls `reauthenticate` (`backend/mia/panel_api/auth.py:180-200`) before `ApprovalService.approve(..., reauthenticated=True)` (`backend/mia/actions/approval.py:236`), then the existing execute path (:305).
  - It refuses if the payload digest changed. There is no approve-all from a link.
- `writes:guard` adds:
  - an AST check that `review_page` calls `reauthenticate` before `approve`;
  - a test that `approve` from the review route without `reauthenticated=True` is refused;
  - a test that no MCP output schema has an approval ID field.
- The two import contracts are unchanged (`mia.mcp` still cannot reach `approval`).
- With M31 option 3, the re-authentication condition follows the guardrail rule the owner chose. With option 2, this task is skipped (P16.01).
- **Acceptance test (red before the change):** `backend/tests/scenarios/test_scn_propose_approve_execute.py`, new `test_review_link_approves_once_after_reauthentication`.
  - **Asserts:**
    - The agent proposes and opens the link. `HumanBrowser` without re-authentication cannot approve; with the password it can, and the fake platform gets exactly one write.
    - A second use of the link is refused.
    - A payload changed after the link was created is refused.
    - The MCP outputs contain no approval ID.
  - **Red today:** unknown tool.
- **Docs:** standard; `docs/writes/approval-engine.md`, `docs/architecture/invariants.md` (U-02 enforcement).
- **Paths:** `backend/mia/mcp/action_tools.py`, `backend/mia/panel_api/review_page.py`, `backend/mia/app.py`, `panel/src/**` (review page), `backend/tests/scenarios/test_scn_propose_approve_execute.py`, `backend/tests/gates/test_writes_guard.py`, `backend/tests/gates/test_panel_security.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/writes/approval-engine.md`, `docs/architecture/invariants.md`

<a id="p1728"></a>
## P17.28 — Installation report and backups over MCP: `system_doctor`, `backup_create` and `backups_list`.

**Goal:** The agent can read the redacted installation report and run or list backups without a shell. **Depends on:** ⛓P16.04, ⛓P16.06. **Critical path.**

### Design
- `system_doctor()`, scope `admin`, all-projects token, read-only: the report of `mia doctor --json` (`backend/mia/doctor.py`), redacted.
- `backup_create()`, scope `admin`, all-projects token, idempotent per generation: queues a writer-process job at a generation boundary (T-01, U-06), the same code as `mia backup` (`backend/mia/backup.py`). Progress shows in `backups_list`.
- `backups_list()`, scope `admin`, all-projects token.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_ops_tools.py`, new `test_doctor_and_backup_over_mcp_match_the_cli`.
  - **Asserts:** the doctor output equals `mia doctor --json` minus timing fields, with no secret. `backup_create` writes one backup that `mia restore --dry-run` accepts. A second call in the same generation queues nothing. A restricted token is refused.
  - **Red today:** unknown tools.
- **Docs:** standard; `docs/operations/backup-restore.md`, `docs/operations/upgrade-diagnostics.md`.
- **Paths:** `backend/mia/manage/ops.py`, `backend/mia/doctor.py`, `backend/mia/backup.py`, `backend/mia/mcp/admin_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_ops_tools.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/operations/backup-restore.md`, `docs/operations/upgrade-diagnostics.md`

<a id="p1729"></a>
## P17.29 — Warehouse rebuild and lake compaction over MCP.

**Goal:** The CLI's rebuild and compaction run as writer jobs from MCP; the version-drop option runs only after the human confirms on the MIA page. **Depends on:** ⛓P16.04, ⛓P16.06, ⛓P16.22. **Critical path.**

### Design
- `warehouse_rebuild()`, scope `admin`, all-projects token, idempotent (T-04): a writer job, the same code as `mia rebuild-warehouse`.
- `lake_compact(drop_invisible_versions=false)`, scope `admin`, all-projects token: a writer job, the same code as `mia compact`. `drop_invisible_versions=true` loses old versions for good (U-04), so it goes through `need_human_confirm` (P16.22) and runs nothing from the call.
- **Acceptance test (red before the change):** `backend/tests/unit/test_mcp_ops_tools.py`, new `test_rebuild_and_compact_over_mcp_run_as_writer_jobs`.
  - **Asserts:** `warehouse_rebuild` twice yields one job and `warehouse:rebuild` stays green; `lake_compact()` compacts like the CLI; `lake_compact(drop_invisible_versions=true)` changes nothing and returns the confirm link; after the page confirm the versions drop once.
  - **Red today:** unknown tools.
- **Docs:** standard; `docs/operations/backup-restore.md` (maintenance commands).
- **Paths:** `backend/mia/manage/ops.py`, `backend/mia/lake/**` (job entry points only), `backend/mia/mcp/admin_tools.py`, `backend/mia/mcp/tools.py`, `backend/tests/unit/test_mcp_ops_tools.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/operations/backup-restore.md`

<a id="p1730"></a>
## P17.30 — Erasure over MCP after a human confirm on the MIA page (`person_purge`).

**Goal:** A user's data can be erased from chat, but only after the human confirms on MIA's page; the key never sits in the audit in clear. **Depends on:** ⛓P16.04, ⛓P16.06, ⛓P16.12, ⛓P16.22. **Critical path.**

### Design
- `person_purge(user_key)`, scope `admin`, all-projects token, destructive. It returns `need_human_confirm` showing a hash prefix of the key, never the key, and runs nothing from the call. The page runs the code of `mia purge` (the V-01 erasure exception).
- The audit row and the logs store only that hash prefix (P16.12 redaction extended to this argument).
- **Acceptance test (red before the change):** `backend/tests/gates/test_erasure.py`, new `test_person_purge_over_mcp_confirms_and_never_audits_the_key`.
  - **Asserts:**
    - The call alone removes nothing.
    - The page confirm removes the user's rows as `mia purge` does, and `warehouse:rebuild` stays green.
    - The `mcp_calls` row and the logs do not contain the key.
  - **Red today:** unknown tool.
- **Docs:** standard; `docs/operations/backup-restore.md`, `docs/security/secrets.md`.
- **Paths:** `backend/mia/manage/ops.py`, `backend/mia/lake/**` (job entry points only), `backend/mia/mcp/admin_tools.py`, `backend/mia/mcp/server.py`, `backend/mia/mcp/tools.py`, `backend/tests/gates/test_erasure.py`, `docs/mcp/tools.md`, `docs/mcp/panel-parity.md`, `docs/operations/backup-restore.md`, `docs/security/secrets.md`

<a id="p1731"></a>
## P17.31 — Data screens and MCP give the same answers.

**Goal:** The `covered` Data rows are proved, not assumed: the panel's catalog, column dictionary, preview, SQL and freshness return the same content as the MCP tools.

### Design
- A parity test calls each `/api/data/*` route (`backend/mia/panel_api/data.py:244-349`) and the matching MCP tool on the demo generation, then compares the relation names, column names, row values and freshness entries. Differences that are only MCP presentation (provenance, paging) are normalized.
- **Acceptance test (red before the change):** `backend/tests/unit/test_data_parity.py`, new `test_panel_data_routes_and_mcp_tools_agree`.
  - **Asserts:** the five pairs agree on the demo data.
  - **Red before the change:** the test does not exist. If it shows a real difference, fix the service, not the test.
- **Docs:** `docs/mcp/panel-parity.md` (the Data rows cite the test).
- **Paths:** `backend/tests/unit/test_data_parity.py`, `docs/mcp/panel-parity.md`

<a id="p1732"></a>
## P17.32 — Scenario: zero install to the first answer over MCP only (`scn_mcp_only_setup`).

**Goal:** With fake providers only, an agent takes a fresh install to an answered question without anyone touching the panel API. The human only completes MIA's single-use pages. **Depends on:** ⛓P16.13, ⛓P16.15, ⛓P16.20, ⛓P17.04, ⛓P17.07, ⛓P17.11, ⛓P17.13, ⛓P17.21.

### Design
- `backend/tests/scenarios/test_scn_mcp_only_setup.py::test_scn_mcp_only_setup`, using `McpAgent` (URL and form modes on) and `HumanBrowser`:
  1. `mia init` on a temp folder, then `mia setup-token`; read the bootstrap token from that command's stdout.
  2. Read `mia://guide/setup`, then `setup_status`.
  3. `setup_admin_link`: the browser sets the password, downloads and confirms the key backup.
  4. `setup_step(mode=connect)`, then `setup_step(first_project)`, then `app_add` with an App Store link.
  5. `sources_catalog`, then `connection_create(source=revenuecat)`: the browser signs in and types the fake key on the credential page; the outcome is `saved_and_tested`.
  6. `connection_test`, `connection_discover`, then `bindings_set(add)`.
  7. `mcp_token_create`: the browser confirms the scopes and reads the token on the reveal page, and the test configures a second `McpAgent` with it (as a person sets it in the client configuration, never in chat). Then `setup_step(complete)`; the bootstrap token now gets 401.
  8. With the new token: `sync_request`, polling `sync_status` until published.
  9. `sql_query` on a core relation returns rows with provenance first.
- The test middleware asserts that the agent client never called `/api/*`, and that no secret (fake key, admin password, master key, tokens) appears in any MCP output, audit row or log.
- **Acceptance test (red before the change):** `backend/tests/scenarios/test_scn_mcp_only_setup.py::test_scn_mcp_only_setup`; it asserts the nine steps and the two invariants above.
  - **Red today:** the bootstrap token and the setup tools do not exist.
- **Docs:** `docs/product/user-journeys.md` (J-01 agent-first path), `README.md` quick start (connect your agent first), `docs/development/verification.md` (scenario list).
- **Paths:** `backend/tests/scenarios/test_scn_mcp_only_setup.py`, `docs/product/user-journeys.md`, `README.md`, `docs/development/verification.md`

**Built (2026-12-21):** the app runs its scheduler; the writer's pulls get the fake RevenueCat API as their transport, and a socket guard proves no request leaves. Two fixes the scenario needed: the guide resources admit the setup token (P16.27: the instructions send it to `mia://guide/setup` first, and the guides hold no synced data), and `JobQueue.enqueue_manual` begins `IMMEDIATE` (it reads, then writes, and failed with "database is locked" when the scheduler committed in between; `backend/tests/unit/test_manual_enqueue_write_lock.py`). `HumanBrowser` handles the admin setup page and the reveal page, and `McpAgent.read_resource` reads a resource.

<a id="p1733"></a>
## P17.33 — No planned parity row remains.

**Goal:** Close the phases: every panel operation, wizard step and CLI command is `covered` or a documented `exception`, and the gate enforces this from now on. **Depends on:** ⛓P16.18, ⛓P16.19, ⛓P17.01–P17.32.

### Design
- `mcp:parity` gains `--strict`, the default in K2, which fails on any `planned` row. New panel work must then land with its tool or an exception row in the same change.
- Deliberate red: add a test route with a `planned` row; it must fail. Record this in RUNLOG.
- **Acceptance test (red before the change):** `backend/tests/gates/test_mcp_parity.py`, new `test_no_planned_rows_remain`.
  - **Asserts:** zero `planned` rows in both tables.
  - **Red until:** the last P17 tool task lands.
- **Docs:** `docs/mcp/panel-parity.md` (stamp; intro says strict), `docs/development/gates.md`.
- **Paths:** `backend/tests/gates/test_mcp_parity.py`, `infra/scripts/verify.sh`, `docs/mcp/panel-parity.md`, `docs/development/gates.md`
