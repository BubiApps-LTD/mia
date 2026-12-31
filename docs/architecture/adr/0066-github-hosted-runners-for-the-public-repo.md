# ADR-0066: CI and releases run on GitHub's standard hosted runner

> Last updated: 2026-12-31 — P12.10 · Status: Accepted (owner instruction of 2026-12-31) · Replaces the runner part of [ADR-0016](0016-self-hosted-ci-dispatch-only.md) (D-16); its trigger rule stays

## Context
ADR-0016 allowed only a self-hosted runner, because hosted minutes cost money in a private repository. The repository is public since 2026-12-30: GitHub's standard hosted runners are free for it, and a self-hosted runner would put fork code near one of the owner's machines. No self-hosted runner was ever registered.

## Decision
- Every job runs on the literal `ubuntu-24.04`, or `ubuntu-24.04-arm` (also free for a public repository) for the arm64 smoke test: the image is published for both architectures, so both are built and run before a release. No larger runner (always billed), no self-hosted label, no expression in `runs-on`.
- The triggers stay `workflow_dispatch` and `workflow_call`; the merge gate stays local K2.
- `ci.yml` runs K2 in parts, one machine each (`VERIFY_PART`, `infra/scripts/verify.sh`), plus `verify:smoke`. One part stays local: `perf` (`perf:bench`), whose targets need a known quiet machine. On hosted machines the idle memory of the same commit read 327 MB in two runs and stayed under the 300 MB target in others. The backend suite is split by test file (`MIA_PYTEST_SHARD`).
- `release.yml` publishes only after `ci.yml` passed on the tag.
- Tools come from actions of a few allowed owners, each pinned to a full commit SHA. The workflow token is read-only by default; only the release job may write.

## Alternatives
Rejected: a self-hosted runner on an isolated VM (a machine to patch and guard, for nothing the free runner lacks); one hosted job for all of K2 (four cores need hours).

## Consequences
Runs start from an empty machine, so they also prove that a clean checkout builds. Logs are public: no step may print a credential. Manual tasks M03 and M14 (register and isolate a runner) are closed.

## Enforcement
`ci:guard` (`infra/scripts/hosted_ci_guard.py`), the trigger check in `invariants:check`, `test_ci_workflow.py` (the matrix names every part), `test_gates.py` (the parts run each K2 step once), `test_xdist_groups.py` (each test file is in one shard).
