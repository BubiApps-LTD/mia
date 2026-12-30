# Risks

> Last updated: 2026-11-01 — P12.02 · Source: blueprint §27 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| # | Risk | Likelihood / Impact | Mitigation | Trigger and response |
|---|---|---|---|---|
| R-01 | External API changes (at least 4 breaking changes in the last 12 months: Meta's old Advantage+ API shutdown and attribution window removal, the end of the Google developer token, the Apple Ads v5 shutdown, the Apple age/gender attribution change) | High / Medium | T-08 single constant; contract tests; **scheduled live check on the maintainer side** (`live-check` for each connector with BubiApps accounts, a `/home/mahir/routines` routine; the result is a `connector-health` report; built in P12.02, [testing](../connectors/testing.md)); **`docs/deprecations.yaml`** (date + owner; `deprecations:check` compares it with the T-08 constants); `api_version` and the known shutdown date in `meta.streams` | A maintenance task opens automatically 60 days before a shutdown |
| R-02 | Setup friction: users get stuck at credential steps (OAuth client, ES256 keys, service account roles) | High / High | Step-by-step panel guides, the name of the missing permission in the test message, demo mode, measurement during the pilot | Additional automation for the 3 steps where users get stuck most during the pilot |
| R-03 | TikTok does not accept individual developers | Certain / Low-medium | Explicit warning on the source card; TikTok is optional | — |
| R-04 | The agent proposes a bad write based on a flawed analysis | Medium / High | Mandatory approval, guardrails, evidence queries in the panel, rollback, writes off by default | A pattern in the audit log → tighten the guardrail defaults |
| R-05 | Prompt injection (through a campaign name or comment text) | Medium / Medium | S-08, U-02 (at worst, an injection creates a proposal; it cannot execute it) | — |
| R-06 | Open source maintenance load (issues, connector requests) | Medium / Medium | Connector SDK and guide, contribution templates, an explicit "out of scope" list ([§6.2](../product/scope.md)) | Increase the number of maintainers |
| R-07 | Searchability of the "MIA" name and name collisions (e.g. Memory Intelligence Agent) | Medium / Low | Full name + getmia.download; trademark search (M-09) | Renaming ADR |
| R-08 | Scale: a large event volume in deep mode strains single-process DuckDB | Low-medium / Medium | Partition pruning, out-of-core execution, retention policy, SP-12 | The deferred ClickHouse/Quack decision |
| R-09 | Platform policy: restrictions on automated ad changes, or account risk | Low / High | Human approval, compliance with rate limits, platform restrictions hard-coded | Turn off writes per platform |
| R-10 | AGPL and the CLA slow down adoption by some companies and contributors | Medium / Low | The target audience is indie developers and small studios; self-hosted use is not affected by AGPL; the CLA text is short and clear | A commercial license if requested (possible thanks to the CLA) |
| R-11 | The GA4 Data API funnel endpoint is alpha; it may change | Medium / Low | `source_query_ga4` version constant; deep mode as an alternative | Update when the endpoint changes |
