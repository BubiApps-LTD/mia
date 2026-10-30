---
paths:
  - "backend/mia/repos/**"
---
# Repo reading — critical path

- Extra K1 gate: `repo:test`.
- Invariants: S-04 (registered repos only, path normalization, no `..`/symlink escape, deny list for `.env`, keys and certificates), S-08 (repo content is untrusted data), S-11 (git subprocesses are inventoried egress).
- MIA never writes to a repo: no commit, PR or issue.
- Clone with `git clone --depth 1 --filter=blob:none`; search with ripgrep; never the GitHub code search API (D-19).
- Limits on read size and search results; binary files rejected.
- Details: [github](../../docs/integrations/github.md).
