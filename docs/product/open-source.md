# Open source governance, versioning, release

> Last updated: 2026-12-21 — public-readiness plan; 2026-11-02 — P12.06 · Source: blueprint §20 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Visibility:** The repo is private throughout P0-P11. It becomes public after P12 acceptance (D-15). 2026-12-21: the owner-approved public-readiness round (TODO phases P20–P25, [specs](public-readiness-setup-tasks.md)) comes before the switch (P12.10).
- **License:** AGPL-3.0-only. An SPDX header in every source file (`SPDX-License-Identifier: AGPL-3.0-only`).
- **Contribution:** CLA (CLA Assistant bot; an unsigned PR is not merged). `CONTRIBUTING.md`: new connector guide (contract, fixture recording, contract test, catalog file), code rules, PR template.
- **Security policy:** `SECURITY.md` and GitHub private vulnerability reporting.
- **Versioning:** SemVer; `CHANGELOG.md` (Keep a Changelog). API version transitions of connectors get a separate heading in the changelog.
- **Support channel:** GitHub Discussions (Q&A, Ideas, Show and tell). Issue templates: bug, connector request, docs.
- **Roadmap:** GitHub Projects (public). Deferred decisions ([§23.2](../../ARCHITECTURE.md)) are roadmap candidates.
- **Brand assets:** Logo, color and typography in P12. `site/` and the README use the same assets.

## Public repo files as built (P12.01)

- [README](../../README.md): the brand logo for light and dark color schemes and the demo animation (`docs/assets/readme-install.svg`, an animated SVG in the brand palette; [brand](launch.md#brand), P12.06), the three-step install (master key file → `docker compose up -d --build --wait` → setup wizard in demo mode and the Claude Code `claude mcp add` command), links to the operations docs. Step 2 builds from the checkout until the first release image is published (the [release workflow](#release-workflow), P12.04); [`deploy/install.sh`](../../deploy/install.sh) (P12.03) does steps 1-2 in one command once the image is published; the README names it as a shortcut with a "read it first" note ([deployment](../operations/deployment.md)).
- [CONTRIBUTING](../../CONTRIBUTING.md): the three product promises, CLA, setup, code rules, gates, the six-step connector guide (doc → `connector.yaml` → base client and fake API → `mia dev record` fixture → `connector:contract` and golden test → catalog file) and pull request rules.
- [CODE_OF_CONDUCT](../../CODE_OF_CONDUCT.md) (Contributor Covenant 2.1; the reporting contact is M18), [SECURITY](../../SECURITY.md) (private vulnerability reporting, supported versions, scope), [CHANGELOG](../../CHANGELOG.md) (Keep a Changelog, `[Unreleased]` until the first tag).
- `.github/ISSUE_TEMPLATE/`: issue forms `bug.yml` (asks for the redacted `mia doctor` report), `connector-request.yml`, `docs.yml`; `config.yml` turns blank issues off and points questions to Discussions and vulnerabilities to private reporting. `.github/pull_request_template.md`: tests, gates and the invariant checklist.
- Acceptance: `infra/scripts/test_public_repo.py` (run by `gates:test`): the files exist, the README install matches `deploy/compose.yaml` and the MCP client snippet, the issue forms parse, links resolve.

## Release workflow

- **Trigger (D-16):** [`.github/workflows/release.yml`](../../.github/workflows/release.yml) has only `workflow_dispatch`; a maintainer runs it on a `v*` tag ("Use workflow from" → Tags). One job on `[self-hosted, linux, mia-ci]`; `contents: read` at the top, the job alone gets `contents: write` (release), `packages: write` (ghcr.io) and `id-token: write` (keyless signing). Concurrency `release-<ref>`, never cancelled midway.
- **Cutting a release:** set the same SemVer in `backend/pyproject.toml`, `backend/mia/__init__.py` and `panel/package.json`; move `[Unreleased]` in `CHANGELOG.md` under `## [X.Y.Z] - <date>`; merge, tag `vX.Y.Z` on `main`, push the tag, dispatch the workflow on it.
- **Steps:** `infra/scripts/release_prep.py` (the ref is a `v`+SemVer tag without build metadata, the three version files agree with it, the changelog section is not empty; writes the release notes and the image tags) → `gate verify:batch` (K2) → `docker buildx build --platform linux/amd64,linux/arm64 --push` to `ghcr.io/bubiapps-ltd/mia:<version>`, plus `<major>.<minor>` and `latest` for a stable version (a pre-release such as `-rc.1` gets only its own tag) → `cosign sign` of the pushed digest (keyless, GitHub OIDC) → `syft` SPDX JSON SBOM, attested to the digest with `cosign attest` and attached to the release → `gh release create --verify-tag` with the changelog section, the pull line and the `cosign verify` command as notes.
- **Runner requirements:** `docker` with buildx and arm64 emulation (binfmt/QEMU), `cosign`, `syft`, `gh` installed on the runner; no setup action downloads a tool. The workflow creates a `docker-container` builder named `mia-release` once and stops with an error when a tool or arm64 is missing (manual task M19). Untrusted values reach the shell only through `env`, never as `${{ }}` inside `run`.
- **Acceptance:** `infra/scripts/test_release_workflow.py` (`gates:test`): dispatch-only trigger, literal labels, step order, digest signing, no `${{ }}` in shell, shellcheck of every step, `ci:guard` and the D-16 trigger check pass and catch a planted tag push trigger and a hosted runner; `release_prep.py` refuses a branch ref, a malformed tag, a version mismatch and a missing or empty changelog section.
