# Verification layers

> Last updated: 2026-12-31 — P12.10 (hosted CI); 2026-12-25 — P24.76 (`verify:task panel`); 2026-12-22 — P21.07 (`verify:smoke` runs the pinned one-liner path and the throwaway demo line); 2026-12-21 — P17.32 (`scn_mcp_only_setup`); 2026-12-21 — P16.02 (M32 decided); 2026-12-12 — phase-end speed-up (K2 lanes, one fix round for non-critical findings); 2026-12-11 — P17 review (K1 lanes); 2026-12-09 — P16.20 · Source: blueprint §19.1 ([frozen copy](../blueprint/mia-blueprint-v1.md)) · Decision: [ADR-0024](../architecture/adr/0024-blueprint-system-setup.md)

Every task closes with a real test; expensive checks run once per phase. Code leaves the machine only after the full set and a real run are green.

| Layer | When | What | Who | Then |
|---|---|---|---|---|
| **K1 — task** | End of every task | Narrow tests of the touched unit (unit, contract, golden), lint of changed files, `docs:check` when docs changed, the area gate on a critical path: `gate verify:task [pytest targets]`; independent steps run in parallel lanes (`VERIFY_JOBS`), `perf:bench` is left to K2 ([commands](commands.md)) | Implementing agent | Checkbox + RUNLOG row + local commit |
| **K2 — phase end** | Once, when the phase's tasks are done | `gate verify:batch` (all lint/type/test, every gate; parallel lanes like K1, `perf:bench` alone at the end) + `gate verify:smoke` | Test agent (does not fix code) | Review → bounded fix loop (one round for non-critical findings) → decision layer |
| **K3 — CI** | Only by manual dispatch | The same set in parts on GitHub's hosted runner ([ci](ci.md)) | Whoever wants a clean-environment run | Never a merge gate |
| **K4 — human** | When the owner is available | Pilot acceptance (P11), panel usability, real clients and real accounts | Product owner | Manual verification queue in `TODO.md` |

## K1 — the narrowest meaningful test
| Change | K1 |
|---|---|
| Backend module | Its pytest file(s): `gate verify:task backend/tests/unit/test_x.py` |
| Connector | Its contract + golden tests and `scn_connect_source_fixture` |
| Warehouse model | `warehouse:rebuild` for the model + `metrics:guard` + `catalog:check` |
| Panel screen | Its component test (not the whole suite) |
| Panel receipt with no panel file changed | `gate verify:task panel` (lint, typecheck, test, budget; P24.76) |
| Docs only | `docs:check` |
| `.github/` | `invariants:check` (`ci:guard`, triggers) |
| Critical path | The area gate from the [AGENTS.md table](../../AGENTS.md#critical-paths) |

## K2 — `verify:smoke`
A deterministic script (`infra/smoke/run.sh`, built in P0.06): start the container in demo mode → panel health check → call every read tool with an MCP client → create a proposal, approve it through the panel API, execute it against a fake connector and read it back → stop and remove the stack. Steps are added as the phases deliver the features. Since P3.14 it runs `mia init`, `mia demo`, `mia rebuild-warehouse` and `mia mcp-token create` in the container and calls every read tool with an MCP client inside it (`infra/smoke/mcp_read_tools.py`). Since P2.11 Playwright first drives the setup wizard end to end in demo mode against the container, with axe on every step (`panel/e2e/wizard.spec.ts`); since P13.01 it also checks the rendered contrast of the container's panel CSS at DPR 1, 1.25 and 2 in both themes (`panel/e2e/contrast-rendered.spec.ts`), and since P13.04 the app shell of the container's panel: every sidebar item from every signed-in page, project tabs, redirects, the drawer and axe in both themes (`panel/e2e/navigation.spec.ts`). It never makes paid calls, touches real accounts or publishes anything.

Harness (P0.06): `run.sh` uses one compose project per worktree (`mia-smoke-<hash of the worktree path>`), `deploy/compose.yaml` plus the overlay `infra/smoke/compose.smoke.yaml` (ephemeral `127.0.0.1` port, fast first health probe, `t3.project=mia` label; S-07 settings unchanged), the local image `mia:dev` (`MIA_IMAGE` overrides) and a throwaway master key in a temp folder. A trap runs `docker compose down -v --remove-orphans` on every exit path. Steps today: `up --build --wait` (container health) → `GET /healthz` on the published port → `infra/smoke/runtime_check.py` inside the container (uid 10001, read-only `/` and `/app` mount, writable `/data` and `/tmp`, secret mounted, `NoNewPrivs`, no effective capabilities). At the end (P21.01, P21.07) the one-line `docker run` with two named volumes starts healthy without a hand-made key and reuses the key after `docker rm -f`, and the throwaway demo line (`--rm -v /data -v /keys -e MIA_TRY=demo`) starts healthy, its banner suggests the demo sentence, `agent-header` prints one `Authorization` header, and `docker stop` removes the container and both anonymous volumes. Exit `0` PASS, `1` FAIL (with the last 60 container log lines), `3` NOT RUN when no Docker daemon is reachable. `gates:test` drives the script with a fake `docker` CLI.

If K2 is red: find the breaking task with `git log --oneline <phase-start>..HEAD` or `git bisect run`; fix in a separate commit with a RUNLOG row. No merge while K2 is red.

## Scenario layer: MCP-only scenarios
Since P16.20 a scenario can drive MIA the way a real agent and its human do: only through `/mcp`, with a scripted browser for the pages a tool sends the human to. The harness is `backend/tests/scenarios/_mcp_agent.py`:

- `McpAgent(client, token)` calls tools with JSON-RPC (protocol 2026-07-28) over the `TestClient` of `create_app`. It declares `elicitation.url` and `elicitation.form` (`url_mode`/`form_mode` switch them off). On an `InputRequiredResult` it gives each request to its `HumanBrowser` and retries with the returned `requestState`.
- `HumanBrowser(client, script, password=...)` has its own cookie jar on MIA's origin. It follows a page link `/<page>/<link>` the way the panel SPA does: shell, then `GET /api/<page>/<link>` (signing in to the panel on a 401), then one `POST` with the session's CSRF token. `script` is keyed by the request key (the link purpose, or `confirm` for a form).
- `Recorder` wraps the test app and records request paths by client, so a scenario asserts that the agent made no `/api/*` call and held no panel session.

- `HumanBrowser` also completes the admin setup page (sets the password, downloads and confirms the key backup) and the reveal page (confirms the shown scopes and keeps the token in `revealed`); `McpAgent.read_resource` reads a resource such as `mia://guide/setup`.
- `HumanLedger` (P21.06) counts the human's actions: one terminal line, one sentence to the agent or one completed MIA page (opened and submitted counts once; opened only counts 0; submitted twice counts 1). A `HumanBrowser` with `ledger=` records its pages there. `McpAgent.get_prompt` reads a prompt such as `setup`.

Scenarios on it: `scn_mcp_only_setup` (P17.32, `backend/tests/scenarios/test_scn_mcp_only_setup.py`: `mia init`, `mia setup-token`, then over MCP alone the guide, the admin setup page, the first project and app, a RevenueCat connection with the key typed on MIA's page, discovery and binding, an agent token from the reveal page, the setup token dead after `setup_step(complete)`, `sync_request` until published and a `sql_query` answer), `scn_default_token_sets_up`, `scn_agent_recovers_auth_error`, `scn_local_url`, `scn_time_to_first_answer` (P21.06, J-28, `backend/tests/scenarios/test_scn_time_to_first_answer.py`: the throwaway demo path in 3 human actions, at most 12 tool calls before the first `sql_query` with rows; "Connect my RevenueCat." adds 3 more). Its real-load case carries the `slow` marker: `pytest` deselects `slow` by default (`addopts`), so K1 and K2 run the one-month stub, and `verify:smoke` runs `-m slow`, fails above 180 s from the start to the first answer and prints the measured seconds for RUNLOG.

The harness's own test is `backend/tests/scenarios/test_mcp_agent_harness.py`. Without URL mode a tool names its panel page and gives no link; P16.10 (M32 option 1, decided) turns that into a printed link that the harness follows.

## Gates
The gate list, what each one enforces, and the scenario registry: [gates.md](gates.md). Rule: every gate is proven **once** when it is created or its logic changes, by a deliberate violation that turns it red (recorded in RUNLOG). A command that "does not fail" is not proof that it checks anything.

## K4 — manual verification queue
Rows are added by agents and closed by the owner: `| MV-01 | P3.16 | Connect Claude Code, Cursor, Codex CLI | desktop | OPEN |`. A row does not block its task; it blocks the phase closing (or the owner accepts it explicitly). Anything `verify:smoke` can prove on the machine does not go to K4.
