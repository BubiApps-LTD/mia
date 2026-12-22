# Threat model

> Last updated: 2026-12-22 — P19.16 (every runlog entry screened on its own); 2026-12-12 — P18.06 (memory poisoning); 2026-10-30 — P0.01 · Source: blueprint §15.1 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Threat | Mitigation |
|---|---|
| The agent or a prompt injection making unauthorized ad changes | U-02: no approval tool in MCP; panel approval, staleness protection, guardrails |
| The agent accessing the file system or secrets through SQL | S-02 sandbox; `state.sqlite` kept separate; external access disabled |
| Prompt injection through malicious text in source data (reviews, campaign names) | Marked as data; a separate "untrusted data" field in tool outputs; a warning in the instructions |
| Memory poisoning: injected text (an instruction to the next agent, hidden characters, an exfiltration image) or a credential persisted in project memory and replayed in later conversations | Screening before storage (`mia.memory.screen`, P18.06: vault values, credential shapes, personal data, instruction-like and hidden text, Markdown images, long encoded runs); a runlog entry is screened on its own, so an entry the byte cap rotates straight out reaches neither its month page nor a held proposal's `rotated` list unscreened (P19.16); notes served as untrusted text with provenance (S-08, U-03); agent notes stay `unconfirmed`; changes to confirmed text are held for the owner; every revision kept and revertible |
| Credential leakage (logs, backups, MCP) | S-01 envelope encryption, redaction, U-08 |
| The MCP endpoint being exposed to the internet without authentication | S-03 |
| Secrets being read through a repo | S-04 read deny list |
| Panel session hijacking | S-06 |
| Malicious update or dependency | Signed image (cosign), SBOM, locked dependencies, Dependabot (alerts only) |
