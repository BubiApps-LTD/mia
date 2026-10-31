# ADR-0029: BigQuery Storage Read API over its REST mapping through the base client; no gRPC SDK

> Last updated: 2026-10-31 — P5.03 · Status: Accepted · Amends the HTTP row of [stack](../../development/stack.md) (blueprint §18.1)

## Context
The C-07 BigQuery bridge ([bigquery bridge](../../connectors/bigquery-bridge.md), [ADR-0008](0008-firebase-ga4-and-bigquery-bridge.md)) reads the GA4 export's daily tables with the BigQuery Storage Read API in Arrow format. The blueprint's stack names the official gRPC SDK (`google-cloud-bigquery-storage`) for it. That SDK brings `grpcio`, `protobuf` and the Google API core into the one image (U-06, ADR-0028's 600 MB limit) and opens its own connections outside the connector base client, so the egress allowlist (U-05), the SSRF policy and the network path inventory (S-11, `egress:test`) would need a second, gRPC-specific enforcement. The API publishes a REST mapping of both calls: `CreateReadSession` (`POST /v1/{table}`) and `ReadRows` (`GET /v1/{readStream}?offset=N`, a JSON array of responses whose Arrow record batches are base64 bytes).

## Decision
- C-07 calls the Storage Read API `v1` over its REST mapping through the allowlisted base client (`mia.connectors.base`), like every other connector. Arrow schemas and record batches are decoded with PyArrow, which the backend already ships (ADR-0028).
- A stream is read again from its row offset until `stats.progress.atResponseEnd` reaches 1, so an answer cut short by the server loses no rows.
- No gRPC dependency is added; `grpc` stays outside the network path inventory.
- When the Storage Read API is refused (403), the extract → Cloud Storage path (BigQuery `v2` extract job, Parquet, Cloud Storage JSON API `v1`) is the fallback, through the same client.

## Alternatives
- **The official gRPC SDK:** rejected for now: image size, a second network path to police for U-05/S-11, and no gain for one daily read per table.
- **Extract → GCS as the only path:** rejected: it needs a bucket and the `bigquery` scope for every pull; it stays the fallback (and the default if SP-05 shows Storage Read egress costs too much).

## Consequences
- One network path for all connectors; `connector:contract` and `egress:test` cover C-07 unchanged.
- REST answers are base64 JSON, about a third larger on the wire than gRPC frames; the HTTP transport buffers a whole answer, so very large tables are read in up to four streams per session. SP-05 measures the real cost and may move the default to the extract path.
- If Google stops serving `ReadRows` over REST, the connector falls back to the extract path where a bucket is set; the SDK route would then need a new ADR.

## Enforcement
`connector:contract` (the API version `v1` on every request, pagination by offset, egress refusal), `egress:test` (no network import outside `mia.connectors.base`), `tests/unit/test_bigquery_bridge.py`.
