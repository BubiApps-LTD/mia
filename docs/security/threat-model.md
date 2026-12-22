# Threat model

> Last updated: 2026-12-22 — P22 review r1 (an earlier saved key on a demo connection stays unused); 2026-12-22 — P22.06 (the demo sandbox row); 2026-12-22 — P21.07 (the trust-boundary paragraph); 2026-12-22 — P21.03 (the Docker trust boundary of the header helper); 2026-12-22 — P19.16 (every runlog entry screened on its own); 2026-12-12 — P18.06 (memory poisoning); 2026-10-30 — P0.01 · Source: blueprint §15.1 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Threat | Mitigation |
|---|---|
| The agent or a prompt injection making unauthorized ad changes | U-02: no approval tool in MCP; panel approval, staleness protection, guardrails |
| The agent accessing the file system or secrets through SQL | S-02 sandbox; `state.sqlite` kept separate; external access disabled |
| Prompt injection through malicious text in source data (reviews, campaign names) | Marked as data; a separate "untrusted data" field in tool outputs; a warning in the instructions |
| Memory poisoning: injected text (an instruction to the next agent, hidden characters, an exfiltration image) or a credential persisted in project memory and replayed in later conversations | Screening before storage (`mia.memory.screen`, P18.06: vault values, credential shapes, personal data, instruction-like and hidden text, Markdown images, long encoded runs); a runlog entry is screened on its own, so an entry the byte cap rotates straight out reaches neither its month page nor a held proposal's `rotated` list unscreened (P19.16); notes served as untrusted text with provenance (S-08, U-03); agent notes stay `unconfirmed`; changes to confirmed text are held for the owner; every revision kept and revertible |
| Credential leakage (logs, backups, MCP) | S-01 envelope encryption, redaction, U-08 |
| The MCP endpoint being exposed to the internet without authentication | S-03 |
| A local agent's shell that can reach Docker on the MIA host (the header helper `docker exec mia agent-header`, P21.03) | Stated, not engineered away ([ADR-0058](../architecture/adr/0058-agent-header-helper-and-demo-reads-for-setup.md)): **a shell that can reach Docker on the MIA host is an administrator**; it can mint tokens, reset the password and read the data folder, and approval re-authentication does not stop it. The helper adds no power that shell lacks; it keeps the bearer out of logs, clipboards and chat (12-hour token, hash only). With ad writes enabled or MIA on a remote server, do not give the agent's shell the host's Docker; use a narrow token from the token page |
| A real connection reaches a demo fake platform, or a demo connection reaches a real API (P22.06) | Only a connection in `demo.connections` (created by `mia demo` itself) whose source is a demo ad network gets the sandbox transport (`mia.demo.sandbox`, wired in `mia.app` only; `mia.actions` never imports `mia.demo`, import-linter); every other connection keeps the vault credential and the network path; a demo connection takes no credential (panel and MCP answer "demo connection: runs on a sandbox platform"), and a read key an earlier version saved on one stays sealed and unused: the panel's Test and discovery and MCP `connection_test`/`connection_discover` refuse it the same way, the scheduler plans no pull of it and a queued pull stops before decrypting it, and the writer's credential reader answers no key (P22 review r1). Tests: `test_scn_demo_sandbox_write.py` (a non-demo TikTok connection gets `LookupError`, never the fake; credential entry refused), `test_demo_saved_key.py`, `test_connections_api.py`, `test_mcp_connection_test.py` (an earlier saved key is never tested or pulled), `egress:test` (the whole loop with zero outbound connects or lookups) |
| Secrets being read through a repo | S-04 read deny list |
| Panel session hijacking | S-06 |
| Malicious update or dependency | Signed image (cosign), SBOM, locked dependencies, Dependabot (alerts only) |

## Trust boundary

An agent whose shell can run `docker` on the MIA host is an administrator of MIA: it can mint tokens and reset the password. The `agent-header` helper relies on that. If ad writes are on, or MIA is reached remotely, give the agent a scoped token and do not give its shell access to the Docker socket of the MIA host.

This paragraph is the one place that states it (J-27, CEO answer S7); [deployment](../operations/deployment.md#install-paths), [remote access](../operations/remote-access.md) and the security-model page link it instead of restating it. `infra/scripts/test_install_paths.py` keeps it and the links.
