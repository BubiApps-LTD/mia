# Open source governance, versioning, release

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §20 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Visibility:** The repo is private throughout P0-P11. It becomes public after P12 acceptance (D-15).
- **License:** AGPL-3.0-only. An SPDX header in every source file (`SPDX-License-Identifier: AGPL-3.0-only`).
- **Contribution:** CLA (CLA Assistant bot; an unsigned PR is not merged). `CONTRIBUTING.md`: new connector guide (contract, fixture recording, contract test, catalog file), code rules, PR template.
- **Security policy:** `SECURITY.md` and GitHub private vulnerability reporting.
- **Versioning:** SemVer; `CHANGELOG.md` (Keep a Changelog). API version transitions of connectors get a separate heading in the changelog.
- **Support channel:** GitHub Discussions (Q&A, Ideas, Show and tell). Issue templates: bug, connector request, docs.
- **Roadmap:** GitHub Projects (public). Deferred decisions ([§23.2](../../ARCHITECTURE.md)) are roadmap candidates.
- **Brand assets:** Logo, color and typography in P12. `site/` and the README use the same assets.
