# Connector test infrastructure

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §9.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Recorded responses (fixtures):** For each stream, recordings of responses taken from the real API, with secrets and personal data removed (`tests/fixtures/<connector>/…`). The recording tool (`mia dev record`) enforces redaction.
- **Contract tests** (`connector:contract`): Schema mapping, pagination, window splitting, idempotency (T-02), error mapping, rejection of calls outside `egress_domains`.
- **Golden file tests:** `core` rows produced from the fixture are compared with the expected file.
- **Demo generator:** `mia demo` produces synthetic data in the same raw format: 3 projects, 4 ad networks, 12 months, consistent IDs and attribution claims, deliberate matching gaps. It also produces a **known truths** file (actual spend, installs, cohort revenue). Traps are added on purpose: late refunds, missing IDs, privacy suppression, reinstalls, mixed time zones and currencies, rows that disappear in a restatement, measurement products that overlap with each other. It is the input for J-01, for the MCP/panel E2E tests and for the agent evaluation suite ([§19.2](../development/gates.md)). **MIA does not compute** the known truths; the generator writes them as the seed of the synthetic data.
- **Live smoke test** (optional, manual): `mia dev live-check <connector>` pulls a single window with the developer's own credential. It does not run in CI.
