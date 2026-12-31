# CI/CD

> Last updated: 2026-12-31 — P12.10 (hosted runners, [ADR-0066](../architecture/adr/0066-github-hosted-runners-for-the-public-repo.md)); 2026-11-02 — P12.04 · Source: blueprint §18.6 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Runner:** GitHub's standard hosted Linux runner, `runs-on: ubuntu-24.04`, free for a public repository. Never a self-hosted machine (fork code must not reach it) and never a larger runner (billed).
- **Trigger:** only `workflow_dispatch` (a maintainer) and `workflow_call`; never push, `pull_request` or `pull_request_target`.
- **Merge gate:** local K2 (`verify:batch` + `verify:smoke`), never CI.
- **`ci.yml`:** the job `verify` runs K2 in parts, one machine each, all but `perf`: its targets need a known quiet machine, so only local K2 measures them. A part is named by `VERIFY_PART` (`VERIFY_PARTS` and `part_of` in `infra/scripts/verify.sh`); a step no line names lands in `gates-3`, so a new step is never left out. `pytest-1` to `pytest-6` split the backend suite by test file (`MIA_PYTEST_SHARD`, `backend/tests/conftest.py`). The jobs `smoke` and `smoke-arm64` run `verify:smoke` on both architectures of the published image. A caller of the `workflow_call` entry must not use the same `ci-<ref>` concurrency group, or it cancels itself.
- **`release.yml`:** see [release workflow](../product/open-source.md#release-workflow).
- **Enforcement:** `ci:guard` (`infra/scripts/hosted_ci_guard.py`): the literal label in every job, no reusable workflow of another repository, actions only from allowed owners and pinned to a commit SHA, a read-only top-level token, artifacts kept at most 3 days. `invariants:check` holds the triggers. Tests: `test_ci_workflow.py`, `test_release_workflow.py`, `test_gates.py` (the parts run each step once).
- **Repository settings:** only GitHub's own actions and the allowed owners may run; workflows of outside contributors need a maintainer's approval; the default token is read-only.
- **Run one part locally:** `VERIFY_PART=static infra/scripts/gate verify:batch`.
