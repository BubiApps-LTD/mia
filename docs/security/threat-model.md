# Threat model

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §15.1 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Threat | Mitigation |
|---|---|
| The agent or a prompt injection making unauthorized ad changes | U-02: no approval tool in MCP; panel approval, staleness protection, guardrails |
| The agent accessing the file system or secrets through SQL | S-02 sandbox; `state.sqlite` kept separate; external access disabled |
| Prompt injection through malicious text in source data (reviews, campaign names) | Marked as data; a separate "untrusted data" field in tool outputs; a warning in the instructions |
| Credential leakage (logs, backups, MCP) | S-01 envelope encryption, redaction, U-08 |
| The MCP endpoint being exposed to the internet without authentication | S-03 |
| Secrets being read through a repo | S-04 read deny list |
| Panel session hijacking | S-06 |
| Malicious update or dependency | Signed image (cosign), SBOM, locked dependencies, Dependabot (alerts only) |
