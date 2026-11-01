# GitHub integration

> Last updated: 2026-10-31 — P8.01 · Source: blueprint §13 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Connection:** Fine-grained PAT (Contents: read, Metadata: read). It is scoped to a single owner or organization; multiple tokens can be added for multiple organizations. The expiry date is shown in the panel.
- **GitHub App** (for longer-lived and multi-organization use): Deferred decision.
- **Project → repo binding:** Multiple repos can be connected to one project (app, backend, shared package). For a monorepo, subpaths (`paths`) are defined.
- **Sync:** A shallow copy is taken under `/data/repos` with `git clone --depth 1 --filter=blob:none`. Hourly `fetch`, or immediately with `sync_request`. For `repo_log`, the history depth can optionally be increased (default 500 commits).
- **Read tools:** [§11.5](../mcp/tools.md). Search is done with ripgrep; the GitHub code search API is not used (10 requests per minute, default branch only, 384 KB file limit).
- **Security (S-04):**
  - Only registered repos are read. Paths are normalized, and `..`/symlink escapes are blocked.
  - A read deny list is applied to `.env`, key and certificate files (the user can extend it).
  - Code is not sent anywhere outside MCP.
  - MIA **does not write** to the repo: it does not create commits, PRs or issues. Proposing code changes is the agent's own job.

## Implementation

- **Connection (P8.01):** `backend/mia/connectors/github/` calls the GitHub REST API through the base client (T-07): `api.github.com` only (U-05), `X-GitHub-Api-Version: 2022-11-28` (`API_VERSION`, T-08, `docs/deprecations.yaml`). GitHub is not a lake source and has no `connector.yaml` streams: the API proves a token (`GET /user`; the expiry comes from the `GitHub-Authentication-Token-Expiration` header), lists the repositories it reads (`GET /user/repos`, all pages) and looks one up when a project binds it (`GET /repos/{owner}/{repo}`). Only fine-grained tokens (`github_pat_`) are accepted. The token is the connection's vault record and is never shown again (U-08, S-01). Panel routes and UI: [Repos tab](../panel/panel.md#repos-tab).
- **Binding (P8.01):** `state.sqlite` `project_repos` → `core.project_repos`: `repo` (canonical `owner/name`), `default_branch`, `paths` (normalized; no absolute path or `..`, S-04), `role`, `connection_id`. The connection's `repo` part is also a project binding, so `core.connections` scoping counts it as the project's (U-09).
