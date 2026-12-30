# Contributing to MIA

Thank you for helping. MIA is a self-hosted data layer: it pulls a mobile developer's ad, revenue, store, analytics and code data into one versioned store and serves it to AI agents over MCP. Three promises shape every contribution:

- **MIA does not compute metrics.** No ROAS, LTV, score, signal or forecast anywhere in the code. A value the source computed is stored raw and marked `vendor_computed`. The agent does the analysis ([ADR-0002](docs/architecture/adr/0002-mia-does-not-compute.md)).
- **No ad-account write without a per-action human approval** in the panel, and no approve or execute tool in MCP.
- **No telemetry.** Every outbound call goes through the connector's domain allowlist.

The full list of invariants and the gate that enforces each one: [docs/architecture/invariants.md](docs/architecture/invariants.md).

## Before you start

- **CLA:** contributions are accepted under a [Contributor License Agreement](CLA.md). The CLA Assistant bot asks you to sign it on your first pull request; an unsigned pull request is not merged.
- **Code of Conduct:** [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- **Security issues** never go into a public issue or pull request: [SECURITY.md](SECURITY.md).
- **A larger change** (a new connector, a new MCP tool, a schema change) starts with an issue, so the design is agreed before the code.
- **Plan and log:** agents and maintainers start with [AGENTS.md](AGENTS.md); the plan and status are in [TODO.md](TODO.md), the work log in [RUNLOG.md](RUNLOG.md), the documentation map in [docs/README.md](docs/README.md). Every gate runs through `infra/scripts/gate <command>` ([commands](docs/development/commands.md)).

## Development setup

You need `git`, Python 3.13 with [uv](https://docs.astral.sh/uv/), Node with pnpm (or `corepack`) and Docker with Compose v2 ([setup](docs/development/setup.md), [stack](docs/development/stack.md)).

```bash
cd backend && uv sync                 # backend and the `mia` CLI: uv run mia --help
cd panel && pnpm install && pnpm dev  # panel
docker build -t mia:dev .             # the image, from the repository root
```

No credential is needed for development: `mia demo` writes a synthetic world (3 projects, 12 months) and every connector test runs against recorded fixtures or a fake API.

## Code rules

- **English everywhere** (code, comments, docs, commit messages).
- **License header:** every source file starts with `SPDX-License-Identifier: AGPL-3.0-only` in its first five lines, as a comment in the file's syntax. The project is AGPL-3.0-only.
- **Money** is `Decimal` / `DECIMAL(38,9)` plus a currency, never `float`. **Time** is UTC `TIMESTAMPTZ` plus `source_date` and `source_tz`.
- **External HTTP** only from connectors, only through `backend/mia/connectors/base` (`make_client`); never open `httpx.AsyncClient()` yourself.
- **Raw data is write-once.** Models are deterministic and rebuildable from the lake.
- **Fixtures** contain no real credential and no personal data; record them only with `mia dev record`, which redacts and refuses a leak.
- More: [conventions](docs/development/conventions.md), [architecture](ARCHITECTURE.md).

## Gates and tests

Every check runs through one entry point ([commands](docs/development/commands.md)):

```bash
infra/scripts/gate verify:task backend/tests/unit/test_x.py   # the narrow tests of what you touched + lint
infra/scripts/gate verify:batch                               # everything (lint, types, tests, every gate)
infra/scripts/gate verify:smoke                               # the container end to end in demo mode
```

A pull request comes with a test that fails without the change. Do not skip tests, lower thresholds or delete invariant tests. Some paths are critical (writes, the query sandbox, secrets, the lake and warehouse SQL, the MCP contract, repo reading, OAuth): read the rule file the [AGENTS.md](AGENTS.md#critical-paths) table names before touching them, and run that area's gate.

## Adding a connector

A connector turns one source API into raw, provenance-tagged rows. It never computes anything on top. Start with an issue using the "Connector request" template and read the [connector framework](docs/connectors/framework.md) and [connector testing](docs/connectors/testing.md).

1. **Document the source first.** Add `docs/connectors/<id>.md` and a row in the [source catalog](docs/connectors/README.md) (`docs/connectors/README.md`): credential type, streams, history depth, restatement window, rate limits, retention, each fact verified against the official documentation.
2. **Declare it.** Create `backend/mia/connectors/<id>/` with `connector.yaml` and the connector class. `connector.yaml` declares `id`, `display_name`, `category`, `connection_level`, `api_version` (equal to the class's single `API_VERSION` constant), `auth` (type, credential JSON schema, links to the official setup guides), `egress_domains` (the only hosts it may call), `rate_limit` and every stream with its `cursor`, `max_window_days`, `backfill_depth_days`, `restatement_days`, `replacement` (`append`, `keyed_upsert` or `replace_scope` with its scope), `schedule` and `retention_window_days`. The schema is validated strictly; unknown keys are rejected.
3. **Implement it on the base.** Use `backend/mia/connectors/base` for HTTP, windows, retries and rate limits. Implement `test_connection()` and `discover()` for the panel's source card, and the stream pulls. Pulls must be idempotent: the same window twice gives the same raw files. Add a fake API (`fake.py`) that answers like the real one, and register the connector in `backend/mia/connectors/registry.py`.
4. **Record a fixture.** `uv run mia dev record <id> --start YYYY-MM-DD --end YYYY-MM-DD --secret-env MY_TOKEN` pulls one window with your own credential and writes a redacted fixture to `backend/tests/fixtures/connectors/<id>/` (run it in `backend/`). Without account access, record the fake API and mark the file `fixture_origin: docs`. Review the file before committing it.
5. **Pass the contract.** `infra/scripts/gate connector:contract` (`backend/tests/gates/test_connector_contract.py`) drives every registered connector against its fake API: schema mapping, pagination, window splitting, idempotency, error mapping and refusal of any host outside `egress_domains`. Add a golden test that compares the rows built from your fixture with an expected file under `backend/tests/fixtures/golden/<id>/`.
6. **Catalog the data.** Every table or column the connector adds to the warehouse gets a catalog file in `warehouse/catalog` (`warehouse/catalog/<layer>/<table>.yaml`: description, grain, keys, sources, pitfalls and every column, with `mcp_exposure` on a personal column and `vendor_computed` on a value the source computed); `infra/scripts/gate catalog:check` and `infra/scripts/gate metrics:guard` must pass. API version and deprecation dates go into `docs/deprecations.yaml`.

Write actions (pause, budget, bid) are a separate, critical path with their own rules ([approval engine](docs/writes/approval-engine.md), [guardrails](docs/writes/guardrails.md)); open an issue before starting one.

## Pull requests

- One topic per pull request; fill in the [template](.github/pull_request_template.md).
- Commit titles in English: `<type>(<scope>): <summary>` (types: feat, fix, refactor, chore, docs, perf, test).
- Update the docs your change touches in the same pull request ([doc protocol](docs/development/doc-protocol.md)) and add a line under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md) for a user-visible change.
- CI runs only on the maintainers' self-hosted runner and only by manual dispatch, so a maintainer starts it; run `verify:batch` locally first.
