# Open source governance, versioning, release

> Last updated: 2026-11-02 — P12.03 · Source: blueprint §20 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Visibility:** The repo is private throughout P0-P11. It becomes public after P12 acceptance (D-15).
- **License:** AGPL-3.0-only. An SPDX header in every source file (`SPDX-License-Identifier: AGPL-3.0-only`).
- **Contribution:** CLA (CLA Assistant bot; an unsigned PR is not merged). `CONTRIBUTING.md`: new connector guide (contract, fixture recording, contract test, catalog file), code rules, PR template.
- **Security policy:** `SECURITY.md` and GitHub private vulnerability reporting.
- **Versioning:** SemVer; `CHANGELOG.md` (Keep a Changelog). API version transitions of connectors get a separate heading in the changelog.
- **Support channel:** GitHub Discussions (Q&A, Ideas, Show and tell). Issue templates: bug, connector request, docs.
- **Roadmap:** GitHub Projects (public). Deferred decisions ([§23.2](../../ARCHITECTURE.md)) are roadmap candidates.
- **Brand assets:** Logo, color and typography in P12. `site/` and the README use the same assets.

## Public repo files as built (P12.01)

- [README](../../README.md): the demo animation (`docs/assets/readme-install.svg`, an animated SVG until the brand assets of P12.06), the three-step install (master key file → `docker compose up -d --build --wait` → setup wizard in demo mode and the Claude Code `claude mcp add` command), links to the operations docs. Step 2 builds from the checkout until the release image is published (P12.04); [`deploy/install.sh`](../../deploy/install.sh) (P12.03) does steps 1-2 in one command once the image is published; the README names it as a shortcut with a "read it first" note ([deployment](../operations/deployment.md)).
- [CONTRIBUTING](../../CONTRIBUTING.md): the three product promises, CLA, setup, code rules, gates, the six-step connector guide (doc → `connector.yaml` → base client and fake API → `mia dev record` fixture → `connector:contract` and golden test → catalog file) and pull request rules.
- [CODE_OF_CONDUCT](../../CODE_OF_CONDUCT.md) (Contributor Covenant 2.1; the reporting contact is M18), [SECURITY](../../SECURITY.md) (private vulnerability reporting, supported versions, scope), [CHANGELOG](../../CHANGELOG.md) (Keep a Changelog, `[Unreleased]` until the first tag).
- `.github/ISSUE_TEMPLATE/`: issue forms `bug.yml` (asks for the redacted `mia doctor` report), `connector-request.yml`, `docs.yml`; `config.yml` turns blank issues off and points questions to Discussions and vulnerabilities to private reporting. `.github/pull_request_template.md`: tests, gates and the invariant checklist.
- Acceptance: `infra/scripts/test_public_repo.py` (run by `gates:test`): the files exist, the README install matches `deploy/compose.yaml` and the MCP client snippet, the issue forms parse, links resolve.
