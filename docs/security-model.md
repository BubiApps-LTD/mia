# Security model

> Last updated: 2026-12-23 — P25.05 · Source: [threat model](security/threat-model.md), [secrets](security/secrets.md), [deployment](operations/deployment.md#install-paths), [update check](operations/upgrade-diagnostics.md), `backend/mia/connectors/base/releases.py`, `backend/mia/repos/git.py`, [invariants](architecture/invariants.md)

## Trust boundary

An agent with Docker access is an administrator. An agent whose shell can run `docker` on the MIA host can mint tokens and reset the password, and the `agent-header` helper relies on that. The full rule, and what to do with ad writes on or a remote MIA, is stated once in the [threat model](security/threat-model.md#trust-boundary).

## Where does my data go?

- **Two volumes on your machine.** `mia-data` holds everything MIA collects and keeps (the write-once pulls, the warehouse, the settings, the memory). `mia-keys` holds the master key that encrypts your saved keys; with compose, the key is the file `mia_master_key` instead. Keep a backup of the key somewhere else.
- **No telemetry.** Each connector reaches only its own source's API domains, enforced in the one HTTP client every connector uses and checked by a test.
- **One opt-in update check**, off by default. When you turn it on, MIA asks `api.github.com` for the newest release, with no version, instance ID or credential in the request. MIA never updates itself.
- **Repositories.** MIA only reads the repository, never pushes: it clones with a fine-grained GitHub token that can read contents and metadata only.
- **Keys** are typed on MIA's own page, encrypted at rest and never shown again, in the panel or over MCP.
- **Memory history.** Every revision of a note is kept; the pruning rule that may drop old revisions is on the [memory page](memory.md#revisions).
- **Every agent query is logged** with its full SQL; `mia mcp-calls` lists them.
- **Your agent's model provider sees what your agent reads**, as with any tool you connect. If your agent also has a tool that sends data out, such as web fetch or email, what it read from MIA can leave through that tool. Text from sources and repositories reaches the agent marked as untrusted.

## What an agent cannot do

- **Approve an ad change.** No MCP tool approves or executes; each change waits for you on MIA's own page, with your password, and writes are off until you turn them on ([approval engine](writes/approval-engine.md)).
- **See a saved key.** No tool and no page shows it again ([secrets](security/secrets.md)).
- **Leave its projects.** A token limited to a project sees only that project's data, notes and errors ([project isolation](product/project-isolation.md)).
- **Write to the warehouse.** Agent SQL runs read-only in a sandbox ([sandbox](mcp/sandbox.md)).

Report a vulnerability privately: [SECURITY.md](../SECURITY.md).
