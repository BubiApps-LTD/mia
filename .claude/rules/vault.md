---
paths:
  - "backend/mia/vault/**"
---
# Secrets vault — critical path

- Extra K1 gate: `secrets:test` (log redaction, API and MCP response scans) + gitleaks.
- Invariants: S-01 (envelope encryption: per-record data key, AES-256-GCM, wrapped by the master key with `key_id`), U-08 (never shown again).
- The master key is a separate file (`/run/secrets/mia_master_key`, `0400`), never in the backup archive; an environment variable only with an explicit warning.
- Secrets never reach logs, exceptions, MCP output, panel responses or fixtures. Redact at the boundary, test with a planted canary secret.
- `mia rotate-key` re-wraps every data key; keep the old key only when the user chooses to.
- Use `cryptography` (AESGCM) and `argon2-cffi`; no home-made crypto.
- Details: [secrets](../../docs/security/secrets.md), [threat model](../../docs/security/threat-model.md).
