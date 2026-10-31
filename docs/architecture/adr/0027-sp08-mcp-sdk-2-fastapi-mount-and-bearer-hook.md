# ADR-0027: SP-08 result — MCP SDK 2.x mounted into FastAPI with the SDK bearer hook and Host/Origin validation

> Last updated: 2026-10-31 — P3.01 · Status: Accepted · Spike SP-08 ([spikes](../../reference/spikes.md)); builds on [ADR-0018](0018-mcp-auth-bearer-then-oauth.md)

## Context
The MCP endpoint must live inside the one FastAPI app (U-06), speak the 2026-07-28 spec while staying compatible with 2025-11-25 clients ([server](../../mcp/server.md)), never answer without authentication (S-03) and check Host/Origin against DNS rebinding. SP-08 asked whether the Python SDK `mcp` 2.x does this as shipped: FastAPI mount, a bearer validation hook for MIA's own panel-issued tokens before the P10 OAuth server exists, host validation, and real local clients. Success criterion: the clients connect and call tools. Fallback: our own ASGI bearer middleware.

Harness: `backend/spikes/sp08.py` (`python -m spikes.sp08 serve --port N --token-file F`), `mcp==2.3.0` pinned in `backend/pyproject.toml`. One read-only tool `spike_echo` with `inputSchema`, `outputSchema`, `readOnlyHint` and `structuredContent` (provenance first). Acceptance suite: `backend/tests/spikes/test_sp08_mcp.py` (uvicorn on a real socket; runs in `verify:batch`).

## Results

| Question | Result |
|---|---|
| FastAPI mount | `MCPServer.streamable_http_app(streamable_http_path="/mcp")` mounted with `app.mount("/", …)` **after** the FastAPI routes. Mounting at `/mcp` gives `/mcp/mcp` or a `307` from `/mcp` to `/mcp/`. A mounted Starlette app's lifespan never runs: `server.session_manager.run()` must be entered in the FastAPI lifespan, otherwise every MCP request fails (`RuntimeError: Task group is not initialized`). |
| Bearer hook | `MCPServer(token_verifier=…, auth=AuthSettings(issuer_url=<own URL>, resource_server_url=None))`. The SDK wraps only `/mcp` with its bearer backend: missing, wrong, non-bearer or malformed credentials get `401` + `WWW-Authenticate: Bearer …` before any MCP processing, on POST, GET and DELETE. `resource_server_url=None` keeps the SDK from publishing `/.well-known/oauth-protected-resource*` and `resource_metadata` for an authorization server MIA does not have until P10. The verifier compares SHA-256 hashes with `hmac.compare_digest` over every stored entry; the tool sees the token through `get_access_token()`. |
| Host/Origin validation | `TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=[local hosts…, public host], allowed_origins=[local origins…, https://public host])`: foreign Host → `421`, foreign Origin → `403`, configured public host admitted. Auth runs first, so an unauthenticated caller gets `401` whatever the Host. The SDK only turns the check on by itself when `host` is a loopback name, so MIA passes the settings explicitly. Entries match the Host header literally (`name:*` for any port): a Host without a port (default 443 behind a proxy) needs the bare name in the list. |
| Protocol versions | One endpoint (`stateless_http=True`, `json_response=True`) serves the `initialize` handshake (2025-06-18, 2025-11-25) and the 2026-07-28 stateless envelope (`server/discover`); the SDK client negotiates 2025-11-25 in `legacy` mode and 2026-07-28 when pinned. A 2025-06-18 client that omits `MCP-Protocol-Version` after the handshake is still served. |

Local clients against the prototype on `127.0.0.1` with a bearer header (2026-10-30):

| Client | Configuration | Negotiated | Tool call |
|---|---|---|---|
| Claude Code 2.1.312 | `--mcp-config` JSON, `type: http`, `headers.Authorization` | 2026-07-28 | `spike_echo` called by the model, structured JSON returned |
| Codex CLI 0.165.0 | `mcp_servers.mia.url` + `bearer_token_env_var` | 2025-06-18 (handshake) | `spike_echo` called by the model, structured JSON returned |
| Gemini CLI 0.62.0 | `.gemini/settings.json` `httpUrl` + `headers`, trusted folder | 2025-06-18 (handshake, no version header afterwards) | Connected and listed tools (`gemini mcp list` → Connected); a model-driven call was NOT RUN: no Gemini auth on this machine → MV-02 |
| Cursor | — | — | Not installed here → MV-01 |

## Decision
- Use the SDK as shipped (`mcp` 2.x, pinned exactly; `deps:check` keeps the major at 2): `MCPServer` + `streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)` mounted at `/` after the FastAPI routes, with `session_manager.run()` in `create_app`'s lifespan.
- Bearer tokens (P3) go through the SDK `TokenVerifier` hook with `AuthSettings(resource_server_url=None)`; the verifier looks up hashed panel tokens and returns their token ID and scopes. P10 sets `resource_server_url` and the authorization server on the same hook (ADR-0018).
- Host/Origin validation is always on with explicit settings: loopback hosts plus the configured public host (`https://` origin only, S-09).
- No own ASGI bearer middleware (the spike fallback is not needed).

## Amendment (P3.01)
`mia.app.create_app` routes the exact path `/mcp` to the MCP app (`Route("/mcp", endpoint=<MCP app>)`) instead of `app.mount("/", …)`. The behaviour is the same (no `/mcp/mcp`, no `307`, bearer middleware only on `/mcp`), but a root mount also caught every route added after it and turned unknown paths into the MCP app's 404; with the exact route they stay FastAPI's. `backend/tests/unit/test_mcp_mount.py` keeps it.

## Alternatives
- **Own ASGI bearer middleware** (fallback): not needed; it would duplicate the SDK's 401 and `WWW-Authenticate` handling that P10 extends.
- **Mount at `/mcp`**: rejected, path doubling or a `307` redirect on every call to the documented URL.
- **Stateful sessions** (`stateless_http=False`): rejected, the 2026-07-28 spec is stateless and MIA carries state only in explicit IDs ([server](../../mcp/server.md)).
- **SSE responses**: not needed while tools return one result; `json_response=False` stays available if a tool ever streams progress.

## Consequences
- `mia.app.create_app()` (P3) owns the MCP lifespan; tests must run it through a real lifespan (uvicorn or a lifespan-aware client), not a bare ASGI transport.
- The SDK brings `httpx2`, `sse-starlette` and `pydantic-settings` into the image; the T-07 `import-linter` contract now forbids `httpx2` next to `httpx` (P1.11 opens the `connectors/base` exception for both).
- Codex CLI and Gemini CLI still use the 2025-06-18 handshake: the handshake path stays in `mcp:conformance` until no supported client uses it.

## Revisit when
- An SDK release changes `streamable_http_app`, `AuthSettings` or `TransportSecuritySettings` (the acceptance suite fails): adapt or pin.
- A supported client stops sending the bearer header on the handshake-era path or needs SSE responses.

## Enforcement
`backend/tests/spikes/test_sp08_mcp.py` (pytest, part of `verify:batch`): SDK pin, FastAPI + `/mcp` in one app, 401 for five bad credentials and for GET/DELETE, no OAuth metadata routes, 421/403 for foreign Host/Origin, public host admitted, auth before host check, 2025-11-25 and 2026-07-28 clients list and call the tool with `outputSchema`/`readOnlyHint`/`structuredContent`, 2025-06-18 handshake without the version header. `mcp:conformance` (P3) takes these over for the real server.
