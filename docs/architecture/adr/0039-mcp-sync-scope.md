# ADR-0039: A `sync` MCP scope for sync requests

> Last updated: 2026-11-27 — P11.58 · Status: Accepted · Amends the scopes of [ADR-0018](0018-mcp-auth-bearer-then-oauth.md) (S-03); keeps U-02

## Context
The owner wants the agent to start a sync when it needs fresh data. `sync_request` needed the `propose` scope, and the pilot's only MCP token has `["read"]`. Giving the agent `propose` would also let it record ad proposals (`actions_propose`, `actions_cancel`), which it does not need to sync (pilot sync investigation, 2026-11-27).

## Decision
- **A third scope, `sync`**, allows `sync_request` only: the repository mode now, the data-source mode from P11.46. It never reaches a proposal, approval or write path (U-02).
- **`propose` implies `sync`:** a token or grant with `propose` may still call `sync_request`, so existing `propose` tokens keep working. `sync` does not imply `read` or `propose`.
- Scopes are `read`, `sync`, `propose` in that canonical order, any non-empty subset: panel and CLI tokens (`mia.mcp.tokens.SCOPES`), OAuth grants (`mia.oauth.store.SCOPES`), and the OAuth protected-resource and authorization-server metadata (`scopes_supported`). An OAuth request without `scope` still gets `read` only.
- The panel's token form offers it as "Request syncs"; a read-only token is refused with "no sync scope".

## Alternatives
- **(A) Keep `propose` for `sync_request`** (the blueprint contract): safe only while the write master switch is off (S-05), and it gives a syncing agent more than it needs.
- **`read` allows `sync_request`:** a read-only token would change MIA's own state and start long, quota-governed pulls; the remote-client scenario requires a read-only token to reach no tool that is not read-only.

## Consequences
- An agent that only reads and syncs gets a token with `read` + `sync` (M27).
- A metadata-driven OAuth client that asks for every supported scope now gets `read sync propose`.

## Revisit when
- Another non-read-only tool that is not an ad proposal appears (decide whether `sync` covers it or it gets a scope of its own).

## Enforcement
`backend/tests/gates/test_mcp_conformance.py::test_the_sync_scope_allows_sync_request_only` (a `sync`-only token reaches `sync_request`, not `actions_propose`, `actions_cancel` or read tools; a read token reaches neither; `propose` implies `sync`), `backend/tests/unit/test_repo_sync.py` (a `sync`-only token syncs a repository), `backend/tests/gates/test_oauth.py` (`oauth:test`: metadata lists the scope; a client can request it), `scn_oauth_remote_client` (read-only tokens are refused by every write tool), `backend/tests/unit/test_mcp_tokens.py`, `panel/src/mcp/mcp.test.tsx` (the token form offers the scope).
