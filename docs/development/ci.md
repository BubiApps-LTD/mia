# CI/CD

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §18.6 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- Self-hosted runner only: `runs-on: [self-hosted, linux, mia-ci]`. The only trigger is `workflow_dispatch` (blueprint-system v3 K3). The runner's location is decided in M-03.
- **Security note for when the repo becomes public:** GitHub states that running a self-hosted runner with code from fork PRs is risky in public repos. Therefore a PR/push trigger is **never** added, `workflow_dispatch` is run only by maintainers, and the runner lives in an isolated VM (D-16).
- **Release:** `v*` tag → `release` workflow triggered manually by a maintainer → image build (buildx), cosign signature, SBOM, GitHub Release notes.

## Setup decisions (2026-10-30)

- **Runner location:** this Ubuntu machine, labels `[self-hosted, linux, mia-ci]`, run as a service. Registering it is manual task M03; the first dispatch run is P0.13. Before the repo goes public the runner moves to an isolated VM (M14).
- **Merge gate:** local K2 (`verify:batch` + `verify:smoke`), never CI. When no runner is online or a check stays queued, the PR notes "CI: runner offline, local checks PASS".
- **Enforcement:** `ci:guard` (every job self-hosted with literal labels; no `${{ … }}` fallback to hosted labels; no hosted label anywhere; no reusable workflow from another repo; no mobile/Apple builds) and the trigger check in `invariants:check` (only `workflow_dispatch`/`workflow_call`). Use `concurrency: { group: ci-${{ github.ref }}, cancel-in-progress: true }` and `retention-days` ≤ 3 for artifacts.
- **Hosted consumers outside the workflow files** (CodeQL default setup, Copilot code review, Pages "build with Actions") stay off, with a $0 Actions budget as a safety net (M15).
