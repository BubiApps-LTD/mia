# Secrets and keys

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §15.3 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Master key:** A 32-byte random value, `/run/secrets/mia_master_key` (Docker secret or bind mount, `0400`). An environment variable is accepted only if the user insists, and with a warning.
- **Rotation:** `mia rotate-key` rewraps all data keys with the new key. The old key is kept, if the user chooses, so that old backups can be opened.
- **DuckDB encryption (optional, D-12):** AES-256-GCM with `ATTACH … (ENCRYPTION_KEY …)` (file, WAL and temporary files). Parquet lake files are not encrypted by DuckDB; disk encryption (LUKS/FileVault) is recommended. Note: DuckDB encryption is not NIST-compliant yet.
