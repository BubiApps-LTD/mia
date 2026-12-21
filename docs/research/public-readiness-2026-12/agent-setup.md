> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: owner brief of 2026-12-21, kept outside the repo (O-01); `diagnosis.md`; repo files cited as `path:line`; web sources checked 2026-12-21 (list at the end; raw copies in `raw/agent-setup/`)

# Agent-first setup (O-01): design

The owner's flow: **one command starts MIA → paste one line into your agent → the agent does the rest (demo or a real project, sources, repositories); the human only types secrets on MIA's own pages and approves.**

## 0. Summary

**Target flow (local install, Claude Code or Codex):**

1. Human: `docker run …` (one line: named volumes, key created automatically).
2. Human: one `claude mcp add-json …` line, copied from the README. It contains no token: a header helper (`docker exec mia mia agent-header`) gives the client a fresh, short-lived token each time it connects.
3. Human: "Set up MIA with the demo data." The agent loads the demo and answers. Goal: **3 human actions, first answer within 3 minutes of the container starting.**
4. Later, "Connect my RevenueCat". The agent creates the project and the connection. MIA opens **one** page of its own where the human sets the admin password, saves the key file and approves the agent's access. A second page takes the source key. The agent then tests the connection, binds it, syncs it and answers.

**What changes compared with the current plan (P16.14/P16.15/P17.21/P17.32):**

| # | Finding (evidence) | Consequence |
|---|---|---|
| F1 | Claude Code (`headersHelper`, re-run on every connect and after a 401/403) and Codex (`http_headers_helper`) both run a **local command that prints the auth header** (raw `claude-code-mcp.md:1311-1350`, `codex-mcp.md:296-306`; Codex schema: string) | A local install needs **no token copy and no token swap**. The helper runs `docker exec`, which requires host access, already the owner's proof under ADR-0045. M33 option 2 ("never in the log") then costs nothing for these two clients |
| F2 | MCP authorization: "All authorization server endpoints **MUST** be served over HTTPS" (raw `mcp-auth-security.md`, "Communication Security") | OAuth on the loopback install cannot be used to avoid a pasted token; bearer (or helper) stays the local path |
| F3 | The loopback credential refusal is a 3-line bug, not a design gap: `connection_tools.py:1217-1222` and `:1269` (and `elicit.py:260-264` for confirm pages) need `public_url(...)`, while `human_tools.py:170-171`, `action_tools.py:818`, `admin_tools.py:400` already fall back to `LOOPBACK_ORIGIN`; `elicit.py:89` already admits loopback origins; the spec says only "SHOULD use HTTPS URLs for non-development environments" (raw `mcp` elicitation page, "Safe URL Handling") | Fix C-02 now, independent of M31-M33 |
| F4 | `LOOPBACK_ORIGIN`/`LOCAL_ENDPOINT` hard-code port 8790 (`human_tools.py:51`, `tokens.py:52-53`) | `-p 127.0.0.1:8791:8790` (port taken) breaks every link and client line; needs a `MIA_LOCAL_URL` setting |
| F5 | Demo is one-way: "The choice can change until the demo data starts loading; then the other mode is refused", and "No 'remove demo data' exists yet" (`docs/panel/panel.md:50`, `:65` table row `POST /api/setup/mode`; `manage/setup.py:235-249`) | "Demo first, then real sources" on the same install leaves the 3 synthetic projects beside the real ones. A product decision is needed (AS-8) |
| F6 | The bootstrap token never reaches synced data (ADR-0045 Decision; P16.14 allow-list) | Under the current spec the **first demo answer needs the admin password and a long-lived token first**. Recommendation (4): let the bootstrap principal read the demo while the install holds only demo data |
| F7 | `complete_setup` needs no admin password (`manage/setup.py:274-286`) | The agent could kill its own bootstrap token before any password exists, which locks MCP out. A new precondition is required (AS-3) |
| F8 | claude.ai chat **does** render URL elicitation on 2026-07-28 (web, desktop and mobile chat); Cowork does not (issue 1085, open, Cowork only). claude.ai custom connectors take a **static bearer header on every plan** (`static_headers`) | ADR-0043's table is out of date for claude.ai. For claude.ai, MIA's existing bearer tokens work over public HTTPS without OAuth |
| F9 | Gemini CLI elicitation: issue 28074 closed **not_planned** (2026-09-06), PR 28089 closed unmerged | Gemini users need M32's printed link permanently |
| F10 | Portainer (39,022★) ships the M33 pattern: a 256-bit `setup_token` printed in a log banner, required by the init endpoints (`api/http/security/setuptoken/setuptoken.go`), plus a 5-minute admin-init timeout | Precedent for M33 option 1 and for closing the first-come `POST /api/auth/setup` |
| F11 | The server instructions are at 3,997 of 4,000 characters (`backend/mia/mcp/instructions.md`, `wc -c`); about 1,700 of them are the per-scope tool list | Room for the setup sentence comes from replacing that list with `mia://guide/tools` |

## 1. Client support, December 2026 (verified 2026-12-21)

ADR-0043 (2026-12-09) holds the repo's last check. Changes since then are marked **Δ**. The current MCP revision is **2026-07-28** (raw `modelcontextprotocol.io_specification_versioning.html`).

| Client | How a user adds MIA | Auth it can send | Reaches a loopback MIA | URL elicitation | MCP prompts | Header helper |
|---|---|---|---|---|---|---|
| Claude Code | `claude mcp add --transport http mia <url> --header "Authorization: Bearer …"`; `claude mcp add-json` | header, `headersHelper`, OAuth | yes | **yes**: declares `{form, url}` on 2026-07-28, and on 2025-11-25 for user-configured servers from v2.1.287 (`claude-code-mcp.md:1940-1947`); URL cap about 8,000 characters (`:1923`) | yes, as `/mia:<prompt>` (`:2318`) | **yes** (`:1311-1350`) |
| Codex CLI / IDE / ChatGPT desktop app (one Codex host config) | `codex mcp add mia --url <url> --bearer-token-env-var MIA_TOKEN` or `~/.codex/config.toml` | env bearer, `http_headers_helper`, OAuth (CIMD/DCR) | yes | advertised: feature `auth_elicitation` is Stable and on by default (`openai/codex` `codex-rs/features/src/lib.rs:2910-2915`; PR 22188 merged 2026-05-11). The flag is described as "Codex Apps connector auth failures", so **rendering for third-party servers is unverified**; the MRTR client exists (`rmcp-client/tests/mcp_2026_mrtr.rs`) | not documented; a code search for `list_prompts` found nothing → **treat as no** | **yes** (`codex-mcp.md:298-306`) |
| Cursor (docs now at docs.grok.com, "Grok Build") **Δ** | `.cursor/mcp.json`; deeplink `cursor://anysphere.cursor-deeplink/mcp/install?name=…&config=<base64>` (unchanged) | headers with `${env:VAR}`, OAuth | yes | "Elicitation: Supported", mode **not stated** (`grokbuild-mcp.md:36-47`) | yes | not documented |
| VS Code + Copilot | `code --add-mcp '{…}'`; `vscode:mcp/install?<json>` behind the `https://vscode.dev/redirect?url=` badge wrapper | headers/inputs, OAuth | yes | "form and URL requests … during an active turn" (`vscode-ai-mcp.md:75,129-131`); **support for the 2026-07-28 revision (MRTR) not stated**: ADR-0043 found 2025-11-25 only, and a repo code search for "2026-07-28" found nothing → MIA's stateless MRTR elicitation probably does not reach it (unverified) | **not exposed** in Copilot sessions (`vscode-ai-mcp.md:80`) | not documented |
| Gemini CLI **Δ** | `gemini mcp add --transport http --header "Authorization: Bearer …" mia <url>` (`gemini-mcp-server.md:1208-1214`) | header | yes | **none**, not planned (issue 28074, PR 28089) | yes, as slash commands (`:1071`) | no |
| claude.ai chat, Claude desktop/mobile chat (custom connector) **Δ** | Settings → Connectors → custom URL | OAuth (DCR/CIMD) **or a static bearer header on every plan** (`claudeai-auth.md:44-61`) | **no**: Claude connects from Anthropic's infrastructure and needs a public URL (`claudeai-testing.md:36`) | **yes** in chat (`claudeai-elicitation.md:65-69`); links must be `https`; not in Cowork (`:77`, issue 1085) | yes (`claudeai-mcp.md:43-49`) | n/a |
| Claude Desktop, local `.mcpb` (`mia mcp-stdio` bridge) | `mia mcp-bundle` (`backend/mia/cli.py:688-691`) | token in the OS keychain (`backend/mia/mcp/mcpb.py:7-8`) | yes | unknown | unknown | n/a |
| ChatGPT web (custom MCP server as a plugin) **Δ** | chatgpt.com/plugins → Add custom MCP server; or **Secure MCP Tunnel** (`tunnel-client`, outbound only) | **OAuth or none only**; "cannot present custom API keys" (`openai-build-auth.md:266`, `openai-developer-mode.md:33-36`) | only via public HTTPS or Secure MCP Tunnel | not documented; OpenAI says "do not use [elicitation] to collect secrets" (`openai-build-mcp-server.md:1145-1148`) | unknown | n/a |
| Plan availability (ChatGPT) | developer mode / custom servers per plan: **unknown**; sources disagree | | | | | |

Server-instruction caps: Claude Code cuts at 4,096 characters (`claude-code-mcp.md:2186-2188`), and Codex and ChatGPT read the first 512 characters as the standalone part (`codex-mcp.md:199`, `openai-build-mcp-server.md:299-305`).

## 2. How strong projects handle first run (inspiration only, nothing copied)

| Project (★ on 2026-12-21) | First run | Lesson for MIA |
|---|---|---|
| n8n (214,790) | `docker volume create n8n_data` + one `docker run … -v n8n_data:…` (README:29-30); owner account in the browser | Named volumes and one line in the README, with no host files to chmod |
| Open WebUI (161,598) | one `docker run -d … -v open-webui:… --name open-webui` (README:60) | A fixed `--name` makes every later `docker exec` line predictable (fixes C-06) |
| Portainer (39,022) | `setup_token=` banner in the log, required on the init endpoints, `--no-setup-token` opt-out, 5-minute init timeout (source files above) | A first-come race is closed by a log-printed code; a time box limits exposure |
| Jupyter Server | a random token in the logged URL; a cookie after the first visit (jupyter-server docs, Security) | A link plus a code printed by the host is a well-known pattern for developers |
| Context7 (66,739) | `npx ctx7 setup`: OAuth, generates the key, writes the client config; manual path = URL + bearer header (README:44-61) | One setup command that writes client config is the most-loved path; MIA's equivalent is the client line with a helper |
| GitHub MCP server (35,432) | "Install in VS Code / Visual Studio" badges (README:32), remote OAuth, docker stdio with a PAT env (README:229) | Install badges are standard in the README |
| Playwright MCP (41,275) | one "standard config" JSON, then a collapsible section per client, generated by a script (README:28-40) | Generate per-client snippets from one source (`client_snippets`, `tokens.py:327`) |
| Supabase MCP (supabase/mcp, 3,067) | remote URL + OAuth; `read_only` / `project_ref` as URL options (README:31,95) | Scope narrowing is visible in the install line |
| RFC 8628 device flow | the device shows a code; the person approves on a second device | The same split as MIA's pages: the agent asks, a browser on the human's side decides |

## 3. Design

Tasks are proposals named **AS-n** (agent setup). Real task IDs are assigned when they enter `TODO.md`. Every AS item follows the repo DoD: K1 green, MCP parity row, `docs/mcp/tools.md`, instructions.

### 3.1 Shortest safe install variants and the first-start banner

**(a) One-line `docker run` (the README default after release):**

```bash
docker run -d --name mia --restart unless-stopped -p 127.0.0.1:8790:8790 \
  -v mia-data:/data -v mia-keys:/keys ghcr.io/bubiapps-ltd/mia:latest
```

- Two named volumes: data and key stay apart (S-01). The key is generated on first start, as today (`vault/master.py:5-6`, `app.py:604-606`), but into `/keys`.
- **Hardened variant** (the same flags `deploy/compose.yaml:18-37` enforces): add `--user 10001:10001 --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true --ulimit nofile=65536:65536`. The README shows the short line and links the hardened line and compose.

**(b) Compose** (`deploy/compose.yaml`): `container_name: mia`, a `mia-keys:/keys` volume by default, and the file secret kept as a documented alternative. `docker compose up -d --wait`. The manual `head -c 32` and `sudo chown` steps (`README.md:43-46`) are no longer needed.

**(c) `install.sh`**: keeps its checks (`deploy/install.sh:20-25`). It drops the host key file and the chown container (`:32-44`, `:59-61`), picks a free loopback port when 8790 is taken (passed as `MIA_LOCAL_URL`), and ends with `docker logs mia | sed -n '/MIA is running/,/^$/p'` to show the banner (replacing `:66-75`).

**First-start banner** (the writer prints it once per start while setup is open, after `/healthz` is green). With M33 option 2 + AS-5 (recommended) it contains **no secret**:

```
MIA is running. Setup is open.
  Panel:     http://127.0.0.1:8790
  Your agent (on this machine), one line:
    Claude Code  claude mcp add-json mia '{"type":"http","url":"http://127.0.0.1:8790/mcp","headersHelper":"docker exec mia mia agent-header"}'
    Codex        add to ~/.codex/config.toml:
                 [mcp_servers.mia]
                 url = "http://127.0.0.1:8790/mcp"
                 http_headers_helper = "docker exec mia mia agent-header"
    Others       docker exec mia mia setup-token   (Cursor, Gemini CLI, VS Code: prints a 60-minute token and your line)
  Then tell your agent: "Set up MIA with the demo data."
  Remote server? ssh -L 8790:127.0.0.1:8790 <server> first. claude.ai / ChatGPT: docs/operations/remote-access.md
```

If the owner picks **M33 option 1**, the "Others" line becomes `Setup token (60 min, setup only): mia_setup_…` plus ready lines for Cursor, Gemini and VS Code, and the logs must be treated as sensitive while setup is open (ADR-0045 Consequences).

**File-level changes and acceptance:**

| AS | Change | Files | Acceptance (red before the change) |
|---|---|---|---|
| AS-1 | Key fallback: `/run/secrets/mia_master_key` if present, else `/keys/mia_master_key`. Generate under `/keys` **only if `/keys` is a mount point** (else stop: "mount a volume at /keys: -v mia-keys:/keys"). No `VOLUME /keys` in the Dockerfile, so the key never lands silently in an anonymous volume. Dockerfile creates `/keys` 0700 owned by 10001 (copied into a fresh named volume, as `/data` already is, `Dockerfile:65-67`) | `backend/mia/vault/master.py` (`master_key_path` :97-102), `Dockerfile`, `deploy/compose.yaml`, `infra/scripts/container_check.py`, `docs/security/secrets.md`, `docs/operations/deployment.md` | Unit: with no secret and `/keys` a mount, the key is created 0400 there; with `/keys` not a mount, startup stops with that message; an existing `/run/secrets` file wins. Smoke: the (a) line starts healthy, and `docker rm -f mia` + the same line reuses the key |
| AS-2 | First-start banner, printed once per start while `setup.completed_at` is unset. The URL comes from `MIA_LOCAL_URL` (default `http://127.0.0.1:8790`), and the client lines come from `client_snippets` (`tokens.py:327`), extended with a `headersHelper` form | `backend/mia/app.py` (lifespan, after layout), `backend/mia/mcp/tokens.py`, `docs/operations/deployment.md` | Captured log: the banner appears exactly once, contains no `mia_` token shape (M33 opt. 2) and is absent after setup completes |
| AS-3 | `MIA_LOCAL_URL` replaces the hard-coded 8790 in `LOOPBACK_ORIGIN` (`human_tools.py:51`) and `LOCAL_ENDPOINT` (`tokens.py:53`); loopback only (`http://127.0.0.1:<port>` / `localhost` / `[::1]`) | the two modules + `server.py` host allowlist check | Links and snippets use 8791 when it is set; a non-loopback value is refused at startup |
| AS-4 | `container_name: mia` in compose; the login page's hint `docker exec -it mia mia reset-password` (`panel/src/routes/login.tsx:15`) then becomes true (C-06) | `deploy/compose.yaml`, `container_check.py` | container:check fails without the name |
| — | Release prerequisites (already P12): a published `ghcr.io/bubiapps-ltd/mia` image and a public repo; until then the "true today" README stays | `release.yml` (dispatch) | `docker pull` works anonymously |

### 3.2 The first-run conversation

The user's single sentence is plain text, so it works on clients without prompts (Codex, VS Code Copilot). Clients with prompts also get `/mia:setup`.

**Server instructions, new first paragraph (460 characters, inside the 512 that Codex/ChatGPT read first):**

> MIA holds a mobile app's ad, revenue, store, analytics and code data and serves source values; it does not compute metrics (you do) and never applies an ad change without the human's approval on MIA's own page. Start with `setup_status`: if setup is open, run the `setup` method (`mia://guide/setup`) and do every step yourself; the human only opens MIA's pages for passwords, keys and approvals. Never ask for a secret in chat. Tool list: `mia://guide/tools`.

To fit the 4,000-character cap (F11), the per-scope tool list in `instructions.md.j2` (`{{ tools_by_scope }}`) is replaced by the pointer to `mia://guide/tools`, which already lists every live tool with its scope (P16.16).

**New MCP prompt `setup`** (`backend/mia/mcp/prompts/setup.md`, a D-11 method template with no numbers or formulas):

```markdown
# Set up MIA

Goal: take this MIA from a fresh install to a first answered question. You do every step yourself; the human
only opens MIA's own pages (password, encryption key, a source key, an approval) and answers in plain words.

Method:

1. Call `setup_status`. It lists each open step with the tool that does it, or the MIA page the human opens.
2. Ask one question: "Start with demo data, or with your own apps?" With no preference, start with the demo:
   it needs no account and no key.
3. Demo: `setup_step(step="mode", mode="demo")`. Say it takes about a minute, then poll `setup_status` until
   the demo is done. Use `projects_list`, pick one project and answer one everyday question with
   `sql_query` (revenue by app yesterday, or ad spend against revenue for the last 30 days), with its
   provenance. Offer two more questions the demo can answer.
4. Own apps: ask for the app's name and store links. `setup_step(step="mode", mode="connect")`,
   `setup_step(step="first_project", name=...)`, then `app_add` for each store link.
5. Before the first key: if `setup_status` says the admin password or the key backup is missing, call
   `setup_admin_link`. Tell the human what the page does (admin password, optional two-factor sign-in,
   saving the encryption key file, allowing this agent) and to come back here when done.
6. Sources: ask which tools they use for revenue, stores, ads, analytics, ad revenue and attribution. For
   each, follow the `connect_source` method: `sources_catalog`, `connection_create` (MIA opens its key
   page; if your client cannot open it, show the printed link exactly as given), `connection_test`,
   `connection_discover`, `bindings_set`. Never ask for a key, password or token in chat. If one is
   pasted, say it must be rotated at the source.
7. Code: if they use GitHub, connect `github` the same way, then `github_repos_list` and
   `project_repo_add`.
8. `setup_step(step="complete")`, then `sync_request` and `sync_status` until the first data is published,
   and follow `first_question` on their own data.
9. Say what is still missing and which source would fill it. Writes stay off: ad changes are proposals
   that the human approves on MIA's page.
```

| AS | Change | Files | Acceptance |
|---|---|---|---|
| AS-6 | The instructions paragraph above, with the tool list moved to the guide; a `setup` prompt; `mia://guide/setup` names the `setup` prompt | `backend/mia/mcp/instructions.md.j2`, `instructions.md` (regenerated), `backend/mia/mcp/prompts/setup.md`, `backend/mia/mcp/resources.py`/`guide.py` (register), `infra/scripts/instructions_lint.py` (if heading rules change), `docs/mcp/instructions.md` | `test_instructions_fit_the_cap_and_match_the_render` stays green; new test: the first 512 characters contain `setup_status`, "does not compute" and `mia://guide/setup`; `prompts/list` has `setup`; `instructions:lint` PASS (no formulas); `mcp:parity` PASS |

### 3.3 The credential path on loopback, and on clients without URL elicitation

**Loopback fix (C-02, no owner decision needed):**

- In `connection_credential_link` (`connection_tools.py:1217-1222`), `connection_create` (`:1269-1283`) and `need_human_confirm` (`elicit.py:260-264`), build the page link from `public_url(engine) or LOOPBACK_ORIGIN`, exactly as `human_step_link` does (`human_tools.py:170-171`).
- Safety holds:
  - The page needs a panel session (P16.11).
  - The session cookie is not `Secure` on plain loopback, so the browser accepts it there (`panel_api/auth.py:139-146`).
  - `_ORIGIN` already admits only loopback for `http` (`elicit.py:89`).
  - Nothing leaves the machine; S-09 governs remote access only.
- A remote MIA reached through `ssh -L` also works, because the human's browser opens `127.0.0.1` through the tunnel.
- Acceptance (red today): `test_credential_link_works_on_a_loopback_install`. With no public URL, a URL-mode call returns one `http://127.0.0.1:<port>/connect/<id>` request. The page shows the login without a session. The retry reports `saved_and_tested`. The existing HTTPS assertions stay.

**Clients without URL elicitation (Gemini CLI permanently; VS Code and ChatGPT probably; Claude Desktop `.mcpb` unknown):**

- With M32 option 1 (P16.10), the tool returns `link`, `expires_at` and one sentence. The agent shows it exactly as given.
- The page is the same; it is not pre-authenticated and is single-use. A later call reports `outcome`.
- Without M32, these clients end at "open the panel at /connections/<id>" (`elicit.py:115-119`).

**Order dependency:** every credential page needs a panel session, so the admin password must exist before the first real key. Section 3.4 uses this as the natural gate.

### 3.4 When the admin password, TOTP and key backup must happen (`setup_admin_link`)

| Moment | Needed for safety? | Reason |
|---|---|---|
| Before the demo loads | **No** | The demo is synthetic (`backend/mia/demo/generator.py`). No credential is sealed under the master key, so a lost key loses nothing. `setup_step(mode=demo)` has no key precondition (`manage/setup.py:235-249`) |
| Before the first **demo answer** | No, if the owner accepts AS-7 | The current spec says the bootstrap token never reads synced data (ADR-0045). Demo rows are not the user's data |
| Before the first **real credential** | **Yes (hard gate)** | The credential page needs a panel session (P16.11). From here on, the master key protects real secrets (U-08, S-01), so the key backup must be confirmed here |
| Before the first long-lived token, repo binding, public URL or `setup_step(complete)` | **Yes** | A long-lived token outlives the bootstrap. `complete` kills the bootstrap and must not leave an install without a password (F7) |

**Recommendation (least friction, S-03 and U-08 kept):**

- The demo and the first demo answer run on the bootstrap principal.
- The single `setup_admin_link` page (P16.15) appears when the agent first needs a real key, a long-lived token or `complete`. On that page the human does four things:
  - set the admin password;
  - optionally turn on TOTP, which is pre-selected when the request did not come from loopback;
  - download and confirm the key file (ADR-0034 contract B unchanged);
  - approve "this agent may read and set up MIA" (the scopes for AS-5).
- S-03 holds because every MCP request still carries a bearer and every page still authenticates. U-08 holds because no credential exists before the page.

| AS | Change | Files | Acceptance |
|---|---|---|---|
| AS-7 (needs owner OK, amends ADR-0045; proposed as sub-question **M33b**) | The bootstrap principal may also call the read tools (`projects_list`, `project_overview`, `catalog_*`, `sql_query`, `sql_page`, `sync_status`, `memory_index/read`) **only while** `setup.mode == "demo"` and no credential has ever been saved (vault empty, no repo connection) | `backend/mia/mcp/tokens.py` (bootstrap allow-list), `backend/mia/mcp/server.py`, ADR-0045, `docs/mcp/server.md` | Bootstrap + demo: `sql_query` returns rows. The moment a credential is saved (or in connect mode), the same call is refused. `sync_request` and the action tools are always refused |
| AS-3b | `setup_step(complete)` is refused while no admin password exists or the key backup is unconfirmed (only when a key was generated) | `backend/mia/manage/setup.py:274-286`, panel wizard unchanged (it sets the password first) | `complete` before `setup_admin_link` is done → 409 "set the admin password first (setup_admin_link)" |
| P16.15 (exists) | Add one section to the admin page: approve the agent's scopes (feeds AS-5) | `backend/mia/panel_api/admin_setup_page.py` | As specified, plus: the approved scopes are stored as the local agent grant |

If the owner rejects AS-7, the admin page moves before the demo answer. That costs +1 human action and about 60-90 seconds (estimate, not measured).

### 3.5 The first long-lived token, and how the setup token is replaced

**A. Local installs, Claude Code and Codex (recommended; AS-5, needs an ADR amending ADR-0045):**

- `mia agent-header` (run by the client's helper through `docker exec`, or `ssh <host> docker exec …` for a remote MIA) prints `{"Authorization": "Bearer <token>"}` for a **newly minted, short-lived token** (proposal: 12 hours). It is never re-shown, because tokens are stored as hashes only (`state/schema.py:365-379`). This needs an `expires_at` column (migration, critical path).
- Which scopes:
  - **setup open, no grant yet:** the bootstrap scopes (P16.14 allow-list, plus AS-7 demo reads);
  - **after the human approved the agent on the admin page:** that grant's scopes and projects;
  - **after setup, with no grant:** exit 1 with "approve this agent on MIA's page" (Claude Code then shows the server as failed with that text).
- Claude Code re-runs the helper on every connect and after any 401/403 (`claude-code-mcp.md:1350`); Codex refreshes once after a 401/403 (`codex-mcp.md:303-306`). Expiry and the bootstrap-to-grant change are therefore invisible to the human. **No token swap and no copy.**
- Security: `docker exec` already lets anyone create tokens (`mia mcp-token create`, `cli.py:387-410`) or reset the password (`cli.py:634`). The helper adds no new power to host access. It removes the bearer from logs (better than M33 option 1).
- Honest limit for the threat model doc: **an agent whose shell can run `docker` on the MIA host has host authority** today already. For ad writes (U-02), document "do not give the agent's shell access to the Docker socket of the MIA host". The approval page re-auth does not protect against an agent that can reset the password.

**B. Every other client (Cursor, Gemini CLI, VS Code, Claude Desktop `.mcpb`, remote claude.ai):**

- `mcp_token_create` (P17.21) returns a reveal page (panel session required). It shows the token **and the exact replacement line for the client the human picks** (e.g. `gemini mcp remove mia && gemini mcp add …`, Cursor deeplink with the new header), once.
- The setup token dies at `complete`, at 60 minutes or when a newer one is printed (P16.14). The agent then asks the human to reconnect (Claude Code: `/mcp` → Reconnect).
- Cost: +1 human action (paste the line) and +1 reconnect.

| AS | Change | Files | Acceptance |
|---|---|---|---|
| AS-5 | `mia agent-header` CLI; `mcp_tokens.expires_at` (migration); `TokenStore.create(ttl=…)`; the local agent grant (new table or a setting) written by the admin page; banner/README lines | `backend/mia/cli.py`, `backend/mia/mcp/tokens.py`, `backend/migrations/versions/00xx_token_expiry.py`, `backend/mia/state/schema.py`, `backend/mia/panel_api/admin_setup_page.py`, `docs/mcp/server.md`, `docs/security/secrets.md`, ADR (new, amends 0045) | (1) Fresh install: the helper output authenticates and reaches only bootstrap tools. (2) After the admin page grant: the next helper output reaches the granted scopes; the old token still works until expiry. (3) An expired token gets 401 with `WWW-Authenticate`. (4) The helper refuses (exit 1) after setup with no grant. (5) `mcp_calls` and logs contain no token. (6) `mcp:parity` row: `agent-header` = `shell only: host authority` |

### 3.6 Time-to-first-answer: target and scenario test

**Definition.** A *human action* is one of three things: a line the human types or pastes in a terminal; a sentence typed to the agent; one completed MIA page (opening it and submitting its forms counts as one). Docker installed is a precondition and is not counted.

| Path | Today (counted from `README.md:43-66`, `docs/panel/panel.md:47-56`) | Target |
|---|---|---|
| Clean machine → first answer on **demo** | about 14 actions: clone, key, chown, compose build, open the panel, password, TOTP skip, key download + confirm, mode, token create, copy line, paste line, ask; wall-clock unknown (image built from source) | **3 actions** (run line, client line, one sentence); **≤ 3 minutes** from container start (demo load is "about a minute", `panel.md:77`); image pull excluded (image ≤ 600 MB by `image:size`) |
| Same, if the owner rejects AS-7 | — | 4 actions (+ admin page) |
| Demo → first answer on **own RevenueCat data** | panel only (C-02 blocks MCP on loopback) | +3 actions: one sentence, the admin page, the key page. Vendor console time excluded; sync time depends on the source |

**Scenario test** (`backend/tests/scenarios/test_scn_time_to_first_answer.py`, extends the P16.20 harness and P17.32). With fake providers:

1. `mia init` on a temporary folder.
2. A `HumanLedger` counts actions. Each step the harness does "as the human" (start, configure the client, the sentence) calls `ledger.act(kind)`, and each `HumanBrowser` page completion counts automatically.
3. Through `McpAgent`, the scripted agent follows the `setup` prompt: `setup_status` → `setup_step(mode=demo)` → poll → `sql_query`.
4. **Asserts:**
   - `ledger.count <= 3` on the demo path (≤ 4 without AS-7);
   - the agent made ≤ 12 tool calls before the first `sql_query` with rows;
   - the agent client never called `/api/*`;
   - no secret appears in MCP output or the audit;
   - the RevenueCat continuation adds exactly 3 actions.

**Where it runs:**

- **K1/K2:** demo load is stubbed to a small fixture.
- **`verify:smoke`** (marker `slow`): the real demo load runs, and the wall-clock must stay ≤ 180 s.
- **K4 manual:** a clean Ubuntu VM with Docker; stopwatch from `docker run` to the first answer in Claude Code, recorded in RUNLOG. The screen recording doubles as the README GIF, so the README claim is proven on the same run.

### 3.7 Remote / VPS install, and the claude.ai and ChatGPT connectors

| Way | Who | Works for | Notes |
|---|---|---|---|
| **SSH tunnel** `ssh -L 8790:127.0.0.1:8790 <server>` (no exposure) | human, once | Claude Code, Codex, Cursor, Gemini, VS Code on the laptop | The helper becomes `ssh -o BatchMode=yes <server> docker exec mia mia agent-header` (within Claude Code's 10 s helper limit, `claude-code-mcp.md:1344`). MIA's loopback links open through the tunnel |
| **Caddy**, compose profile `public` + `MIA_DOMAIN` (`compose.yaml:49-77`, remote-access.md Path 1) | human (DNS, ports 80/443) | everything, including claude.ai and ChatGPT | Public HTTPS. The public URL is set by the human (a widening change: `settings_set` returns the panel page, `docs/mcp/tools.md` `settings_set` row) |
| **Tailscale Funnel** `tailscale funnel 8790` | human | everything | All plans; ports 443/8443/10000; automatic `*.ts.net` certificates (tailscale.com/kb/1223) |
| **Cloudflare Tunnel**, named (remote-access.md Path 2) | human | everything | Needs a domain on Cloudflare. **Quick Tunnel** (`cloudflared tunnel --url …`, no account) gives a new hostname every start and a 200 in-flight request limit, with no SSE. MIA answers JSON, not SSE (`server.py:5-6`), so quick tunnels may work, but they are for a test only: the public URL setting would change every start |
| **OpenAI Secure MCP Tunnel** | human (OpenAI platform tunnel + runtime API key + `tunnel-client` on the host) | ChatGPT, Codex, Responses API | No inbound port. MIA's pages still need the human's browser to reach MIA (loopback or SSH), because the tunnel carries MCP only. ChatGPT still needs OAuth or none: MIA has OAuth only with a public HTTPS URL, so **this path does not fit MIA without an ADR** |

**claude.ai / Claude Desktop chat:**

- Use a custom connector with URL `https://<host>/mcp`.
- Auth is either (a) a **static bearer header** (supported on every plan per `claudeai-auth.md:54-61`), carrying a token from `mcp_token_create` scoped to read, or (b) MIA's OAuth (P10).
- URL elicitation renders in chat, with `https` links only. MIA's links use the public URL once it is set.
- Do not put Cloudflare Access or another login wall in front of `/mcp` (`remote-access.md:11`).

**ChatGPT:** add it as a custom MCP server plugin at chatgpt.com/plugins, using **OAuth** (MIA's own authorization server, DCR off by default; CIMD supported by both). Static keys are not possible. Elicitation support for ChatGPT is undocumented, so the agent falls back to the printed link (M32).

**Agent's role remotely:** it detects the missing public URL (`settings_get`). Then it explains the four paths and opens `human_step_link(step="settings")`. It cannot set the URL itself, by design.

Recommended docs change: `docs/operations/remote-access.md` gets a first row "No public exposure: SSH tunnel + helper" and a claude.ai static-header section (AS-9).

### 3.8 Failure paths

| Failure | What the human sees | Design |
|---|---|---|
| Docker missing / daemon unreachable / no Compose v2 | `install.sh` stops with a link (`deploy/install.sh:20-24`) | Keep. README prerequisites line. A shell-capable agent may run `install.sh`, but MIA cannot help before it runs |
| Port 8790 taken | `docker run`: "port is already allocated" | README: change only the host port (`-p 127.0.0.1:8791:8790 -e MIA_LOCAL_URL=http://127.0.0.1:8791`). `install.sh` picks a free port itself. Needs AS-3, otherwise links point to 8790 (F4) |
| `/keys` not mounted | startup stops with the fix | AS-1 (never a silent anonymous-volume key) |
| Image not pullable (private repo, unpublished image) | pull error | Today's reality: the README "true today" text builds from source |
| Setup token expired (60 min) | 401 | With AS-5 the helper mints a new one on the 401 retry. Otherwise the 401 body says `run: docker exec mia mia setup-token` |
| Admin, credential or reveal link expired | tool `outcome: expired` | The agent calls the tool again for a new link (never repeats the old one; claude.ai rule `claudeai-elicitation.md:59`) |
| Client lacks URL elicitation | tool error naming the panel page (today) | M32 option 1: printed single-use link |
| Client lacks MCP prompts (Codex, VS Code Copilot) | — | Instructions' first paragraph carries the method. The user's plain sentence triggers it |
| claude.ai refuses an `http` link | "Claude refuses the link" | Set a public HTTPS URL first. claude.ai cannot reach loopback anyway |
| Key pasted into chat | refusal + rotate advice | Built (P16.12) |
| Container name in use (second install) | `--name` conflict | README note: another name, the same name in the helper line |
| Demo then real apps | demo projects stay beside the real ones (F5) | AS-8: owner decision. Options: (a) a "Remove demo data" step (synthetic raw data only, so U-04's "never deleted" needs an ADR exception), (b) hide demo projects from `portfolio`/`projects_list` after the first real project, (c) demo in a throwaway install (`docker run --rm` without volumes). Recommended: (c) for the README "try it" line, (a) later |
| Demo load fails | `setup_status` shows `demo_error` | `setup_step(mode=demo)` is idempotent and retryable (`panel.md:65`) |
| Credential test fails | `saved_test_failed` + redacted reason | The agent follows `connect_source` steps 4-6 (vendor permissions) and opens a new link |
| Remote host name refused | 421 with the fix text (`docs/mcp/server.md:17`) | Keep |

## 4. Step × who × today × target

| # | Step | Who | Today | Target |
|---|---|---|---|---|
| 1 | Install Docker | human | prerequisite | prerequisite |
| 2 | Start MIA | human | clone + key + chown + `compose up --build` (4 commands, `README.md:43-53`) or `install.sh` once the image exists | one `docker run` line (or `install.sh`) |
| 3 | Master key | MIA | human creates it (`README.md:44`) unless `install.sh` | MIA, into the `mia-keys` volume (AS-1) |
| 4 | Connect the agent | human | only after panel wizard steps 1-8 (`panel.md:47-56`); the token is copied from the panel | first, one static line with a helper (AS-5), or a setup token (M33) |
| 5 | Start the setup conversation | human | n/a | one sentence or `/mia:setup` (AS-6) |
| 6 | Choose demo, load it | agent (`setup_step`) | human, wizard step 4 | agent |
| 7 | First answer on demo | agent | after the full wizard | right after the demo load (AS-7) |
| 8 | Admin password, TOTP, key backup | human on MIA's page | panel wizard steps 2-3, first | one `setup_admin_link` page when the first real key or token is needed (P16.15) |
| 9 | Long-lived agent token | MIA / human | wizard step 8 or `mia mcp-token create` | helper mints it (AS-5); other clients: reveal page + 1 line (P17.21) |
| 10 | Project and apps | agent (`project_create`/`setup_step(first_project)`, `app_add`) | built (panel or MCP) | same |
| 11 | Source connection | agent (`connection_create`) | built | same |
| 12 | Source key | human on MIA's page | refused on loopback (C-02) → panel | credential page via URL elicitation (loopback fix) or printed link (M32) |
| 13 | Test, discover, bind | agent | built | same |
| 14 | GitHub repo | agent + human key page | built, except the loopback key page | same, after the fix |
| 15 | First sync and real answer | agent (`sync_request`, `sync_status`, `sql_query`) | built | same |
| 16 | Remote access / public URL | human (DNS/Funnel/Tunnel + Settings) | docs only | the agent guides it with `human_step_link(settings)` |
| 17 | Approve an ad change | human | panel only | per M31 (review link with re-auth) |

## 5. Owner decisions M31, M32, M33 (not decided here)

Decided 2026-12-21 by the owner: M31 option 1, M32 option 1, M33 option 2 with the token-less header helper, and M33b yes (the setup principal may read demo data while the install holds only demo data). Tasks: P16.10, P16.14, P16.15, P17.27, P21.03, P21.04 ([decisions.md](decisions.md)).

**M31: approval link (ADR-0044)**
- Needs: nothing for setup or the first answer; only the "propose → approve" loop, which otherwise sends the human to open the panel.
- Recommended: option 1 (per-action single-use review page, re-authentication every time, payload-digest bound).
- Trade-off: the agent can nudge a reflexive click. Re-authentication + per action + no batch keeps U-02's purpose; option 3 (no re-auth below guardrails) is faster but lets a stolen panel session approve small writes.

**M32: printed link fallback (ADR-0043)**
- Needs: required for Gemini CLI (no elicitation, not planned), and probably VS Code (2026-07-28 unverified), ChatGPT (URL mode undocumented) and the `.mcpb` path. Without it these clients dead-end at "open the panel".
- Recommended: option 1 (15 min, single use, panel sign-in required).
- Trade-off: the link (never the secret) passes through the LLM and the provider's logs. It is harmless alone, because it is not pre-authenticated, but a prompt-injected agent could show a lookalike link; the page must show MIA's origin clearly.

**M33: bootstrap before the password (ADR-0045)**
- Needs: the agent must reach MCP before any password exists, otherwise the human does wizard steps 1-3 first (+5-6 actions).
- Recommended: **option 2 (on-demand `mia setup-token`, never in the log) combined with the header helper AS-5**, which gives Claude Code and Codex the zero-copy flow of option 1 without a bearer in logs. If AS-5 is not wanted: option 1 (Portainer precedent, F10).
- Trade-off: option 1 puts a 60-minute bearer into container logs (risky if logs are shipped elsewhere); option 2 and the helper rely on host access, which already equals ownership; option 3 is the safest wording but kills "agent first".
- **Sub-question M33b (new, proposed):** may the bootstrap principal read the demo while the install holds only demo data (AS-7)? It saves one page before the first answer and exposes only synthetic rows.

## 6. README "Quick start" (copy-paste ready)

**A. True today** (pre-release: builds from source; the repo is private until P12):

```bash
git clone https://github.com/BubiApps-LTD/mia.git && cd mia/deploy
head -c 32 /dev/urandom > mia_master_key && chmod 0400 mia_master_key
sudo chown 10001:10001 mia_master_key     # the container runs as uid 10001
docker compose up -d --build --wait       # panel + MCP on 127.0.0.1:8790
```
Open <http://127.0.0.1:8790>, set the admin password, save the key file, and pick **Try with demo data**. The **Connect your agent** step prints your line, for example:
```bash
claude mcp add --transport http mia http://127.0.0.1:8790/mcp --header "Authorization: Bearer mia_…"
```
Then ask: *"Using MIA, compare ad spend with revenue after refunds per campaign for the last 30 days."*

(The question is the wizard's own, `panel.md:56`. It must be re-checked on the demo data before the README ships (C-03).)

**B. After AS-1…AS-7, P16.10/P16.14/P16.15/P17.21 and the release ship** (assumes M33 option 2 + AS-5; with option 1, line 2 becomes "paste the line `docker logs mia` prints"):

```bash
docker run -d --name mia -p 127.0.0.1:8790:8790 -v mia-data:/data -v mia-keys:/keys ghcr.io/bubiapps-ltd/mia
claude mcp add-json mia '{"type":"http","url":"http://127.0.0.1:8790/mcp","headersHelper":"docker exec mia mia agent-header"}'
```
Then tell your agent: **"Set up MIA with the demo data."** It loads three sample apps and answers from them in about a minute.
For your own apps, say **"Connect my RevenueCat"**. MIA opens its own page for the key (keys never pass through the chat) and asks you once for an admin password and a key backup.
Codex, Cursor, Gemini CLI, VS Code: `docker logs mia` prints your line. claude.ai and ChatGPT: [remote access](../../operations/remote-access.md).

## 7. Proposed work, in order (not yet in TODO)

1. **Loopback credential fix** (3.3), with no decision needed. It unblocks the agent path to real sources today.
2. **AS-3** `MIA_LOCAL_URL`, **AS-4** container name, **AS-3b** the `complete` precondition.
3. **AS-1** key volume + **AS-2** banner, which give the `docker run` line (needs the P12 image).
4. **AS-6** instructions paragraph + `setup` prompt.
5. Owner decisions M31/M32/M33 (+ M33b), then P16.10, P16.14, P16.15, P17.21, **AS-5**, **AS-7**.
6. **Scenario** `scn_time_to_first_answer` (3.6) + P17.32. K4 clean-VM run → README GIF and README B.
7. **AS-8** demo removal decision; **AS-9** remote-access doc update (SSH + helper, claude.ai static header).

## 8. Unknowns (not guessed)

- Whether Codex renders URL elicitation for third-party servers (the flag text names Codex Apps connectors).
- Which elicitation mode Cursor supports.
- Whether VS Code speaks 2026-07-28.
- Elicitation in the Claude Desktop `.mcpb` path.
- ChatGPT: plan availability of custom MCP servers, and MCP prompts support.
- Real demo-load time on a small VPS ("about a minute" is the panel's copy, not a measurement).
- Today's wall-clock to the first answer: never measured.

## Sources

**Spec and clients:**
- MCP versioning <https://modelcontextprotocol.io/specification/versioning>
- MCP elicitation 2026-07-28 <https://modelcontextprotocol.io/specification/2026-07-28/client/elicitation>
- MCP authorization security <https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/security-considerations>
- Claude Code MCP <https://code.claude.com/docs/en/mcp>
- claude.ai connectors: elicitation <https://claude.com/docs/connectors/building/elicitation>, auth <https://claude.com/docs/connectors/building/authentication>, testing <https://claude.com/docs/connectors/building/testing>
- Claude issue <https://github.com/anthropics/claude-ai-mcp/issues/1085>
- Codex MCP <https://developers.openai.com/codex/mcp>
- Codex code: `openai/codex` `codex-rs/features/src/lib.rs`, `codex-rs/core/config.schema.json`, PR <https://github.com/openai/codex/pull/22188>
- Cursor / Grok Build <https://docs.grok.com/build/agents-window/mcp>, <https://docs.grok.com/build/agents-window/mcp/install-links>
- VS Code `microsoft/vscode-docs` `api/extension-guides/ai/mcp.md`, `docs/agents/reference/mcp-configuration.md`
- Gemini CLI `google-gemini/gemini-cli` `docs/tools/mcp-server.md`, issue <https://github.com/google-gemini/gemini-cli/issues/28074>, PR 28089
- ChatGPT <https://developers.openai.com/api/docs/guides/developer-mode>, <https://developers.openai.com/plugins/build/auth>, <https://developers.openai.com/plugins/build/mcp-server>, <https://developers.openai.com/api/docs/guides/secure-mcp-tunnels>

**Tunnels:** <https://tailscale.com/kb/1223/funnel>, <https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/>

**First-run patterns:**
- READMEs of `n8n-io/n8n`, `open-webui/open-webui`, `github/github-mcp-server`, `microsoft/playwright-mcp`, `upstash/context7`, `supabase/mcp` (star counts via GitHub API 2026-12-21)
- Portainer `api/http/security/setuptoken/setuptoken.go`, `api/adminmonitor/admin_monitor.go`
- Jupyter Server security <https://jupyter-server.readthedocs.io/en/latest/operators/security.html>
- RFC 8628 <https://www.rfc-editor.org/rfc/rfc8628>

**Repo:** `docs/product/mcp-panel-parity-tasks.md` (P16.09-P16.15, P17.21, P17.27, P17.32, P17.33), ADR-0043…0046, and the files cited inline.
