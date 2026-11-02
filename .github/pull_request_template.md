<!-- SPDX-License-Identifier: AGPL-3.0-only -->
## What and why

<!-- One topic per pull request. Link the issue: Closes #123 -->

## How it was tested

<!-- The test that fails without this change, and the commands you ran. -->

- [ ] `infra/scripts/gate verify:task <touched tests>` passes
- [ ] `infra/scripts/gate verify:batch` passes (or explain what could not run and why)
- [ ] On a critical path (see the AGENTS.md table): the area's gate passes

## Checklist

- [ ] No business metric, score or forecast is computed (MIA does not compute metrics; source-computed values stay raw and `vendor_computed`)
- [ ] No ad-account write outside the per-action approval flow; no new outbound host outside a connector's `egress_domains`
- [ ] No real credential or personal data in code, fixtures, logs or this description (fixtures only via `mia dev record`)
- [ ] English everywhere; new source files carry the SPDX header
- [ ] Docs updated per the doc protocol; a `CHANGELOG.md` line under `[Unreleased]` for a user-visible change
- [ ] Maintainers only: TODO checkbox and RUNLOG row for a planned task
- [ ] I signed the CLA (the CLA Assistant bot asks on the first pull request)
