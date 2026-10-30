---
paths:
  - "backend/mia/oauth/**"
---
# OAuth — critical path

- Extra K1 gate: `oauth:test` (spec conformance) + `ssrf:test`.
- Invariants: S-03 (always authenticated), S-09 (HTTPS for remote access), S-11 (CIMD documents fetched through a separate restricted fetcher; private and link-local addresses blocked; credentials never forwarded on redirect).
- Required pieces: RFC 9728 protected resource metadata, `401` + `WWW-Authenticate`, PKCE, RFC 8707 resource indicators, RFC 9207 `iss`; client registration via CIMD + pre-registration; DCR only as an opt-in.
- Consent is the panel login (single user). A read-only token never reaches write tools (`scn_oauth_remote_client`).
- Details: [server](../../docs/mcp/server.md), [ADR-0018](../../docs/architecture/adr/0018-mcp-auth-bearer-then-oauth.md).
