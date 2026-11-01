# ADR-0031: CIMD documents come through a restricted fetcher, outside any connector allowlist

> Last updated: 2026-10-31 — P10.02 · Status: Accepted · Clarifies U-05 for S-11's CIMD fetch ([invariants](../invariants.md), [MCP server](../../mcp/server.md#authentication))

## Context
U-05 says every outbound HTTP request passes the domain allowlist its connector declares. OAuth client registration through Client ID Metadata Documents (CIMD, [ADR-0018](0018-mcp-auth-bearer-then-oauth.md)) means MIA's authorization server fetches the metadata document at the URL a client presents as its `client_id`. That host is the client's (claude.ai, ChatGPT or any other MCP client), not a source, and no connector declares it. S-11 names this path ("OAuth/CIMD metadata fetches") and asks for a separate, restricted fetcher.

## Decision
- CIMD documents are fetched only by `RestrictedFetcher` (`mia.connectors.base.fetch`), never by a connector client and never by another module. It has no domain allowlist; instead it is narrower than the connector client: `GET` only, https on port 443, the SSRF policy with pinned addresses, no redirect followed, no credential or header beyond `Accept`, 5 seconds, 5 KB, JSON only.
- The fetch happens only when OAuth is on (a public HTTPS URL is set) and only in answer to an inbound authorization or token request that names the client. MIA never starts one on its own, so it is not telemetry or phone-home.
- Results are cached and fetches are bounded (4 at once, refusals cached for a minute) so an anonymous caller cannot use the server as a fetch amplifier.

## Alternatives
- **An owner-maintained allowlist of client metadata hosts:** rejected: every new client would need a settings change before its first connection, which defeats CIMD; pre-registration already covers clients the owner wants to name by hand.
- **No CIMD (pre-registration and DCR only):** rejected: the blueprint makes CIMD a registration path, and DCR is deprecated in the MCP specification.

## Consequences
- U-05 holds for every source call; the CIMD fetch is the one documented exception, bounded by S-11 instead of an allowlist.
- `egress:test` keeps the network path inventory unchanged (the fetcher lives in `mia.connectors.base`); `ssrf:test` runs the hostile corpus through the fetcher.

## Enforcement
`ssrf:test` (the hostile URL and redirect corpus through `RestrictedFetcher` over the real transport), `oauth:test` (only `Accept` is sent, documents are validated and cached), import-linter T-07 (no HTTP library outside `mia.connectors.base`).
