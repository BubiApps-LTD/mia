# Launch kit

> Last updated: 2026-12-26 — P24.85 pre-merge review (the measured `tools/list` size); 2026-12-25 — P24.88 pre-merge review (tools/list size re-measured); 2026-12-25 — P25.23 (which sources can be connected today); 2026-12-25 — P24.88 (tools/list size re-measured); 2026-12-25 — P24.79 (tools/list size re-measured); 2026-12-24 — P25.09 (description, topics, About box, social preview, directory checklist, fact skeletons, objection answers) · Source: [discoverability](../research/public-readiness-2026-12/discoverability.md), [launch playbook](../research/public-readiness-2026-12/launch-playbook.md), [README](../../README.md), [launch](launch.md)

Everything the owner needs to launch MIA, in one place. **Nothing here has been sent, set, submitted or posted.** Every step below is an owner action (TODO manual table, M16; going public is P12.10). The repository settings may be staged with `gh repo edit` only after the owner approves. Checked by `infra/scripts/test_launch_kit.py`: the description length, the topics, the owner-only marks, and that every number on this page has an entry in [readme-claims.json](../assets/readme-claims.json).

## Repository description

At most 350 characters (the commonly reported limit; check it in the edit box). Entity first, so the page title and the search snippet name MIA, mobile apps and MCP:

```text
MIA (Mobile Intelligence Agent) is a self-hosted MCP server for mobile apps. It keeps your App Store Connect, Google Play, RevenueCat, Firebase/GA4, AdMob, MMP, Google Ads and Apple Ads data, your repos and a project memory on your own server, and serves them to the AI agent you use. No telemetry.
```

The registry description lives in [`server.json`](../../server.json) (at most 100 characters, checked by `container:check`).

## Topics

The 20 topics, in this order (lowercase, digits and hyphens only). Why each one, and the swap candidates: [discoverability, topics](../research/public-readiness-2026-12/discoverability.md#3-twenty-topics-in-priority-order). Never `adjust`, `selfhosted`, `claude` or `chatgpt`.

```text
mcp-server
mcp
model-context-protocol
app-store-connect
revenuecat
google-play
mobile-analytics
self-hosted
duckdb
google-ads
apple-search-ads
meta-ads
ga4
admob
appsflyer
user-acquisition
mobile-marketing
agent-memory
ai-agents
parquet
```

## About box and social preview

Owner only, in the repository settings, when the repository goes public:

- [ ] **Description:** the text above.
- [ ] **Website:** `https://getmia.download` only once it resolves (M02, P12.08); until then the docs map (`docs/README.md`) or empty.
- [ ] **Topics:** the list above, in order.
- [ ] **Releases and Packages** shown in the sidebar once the first tagged release and its ghcr image exist (M19).
- [ ] **License** detected as AGPL-3.0; SECURITY, CONTRIBUTING and CODE_OF_CONDUCT present (they are).
- [ ] **Discussions** on, with "Q&A" and "Show your setup" (P12.10).
- [ ] **Social preview:** upload [`mia-social.png`](../assets/brand/mia-social.png): a 1280 × 640 PNG under 1 MB on a solid ground (`brand_build.py --check` fails on another size or a heavier file). Before the upload, check by eye that text and mark sit inside the central 1160 × 560 safe area, that it reads as a small thumbnail and that nothing looks like a seal or crest.
- [ ] **Organisation avatar:** [`mia-avatar.png`](../assets/brand/mia-avatar.png).
- [ ] After the upload, check the link preview with an Open Graph debugger.

## Directory and registry checklist

Order matters: the official registry feeds Glama, and Glama's listing is required by awesome-mcp-servers. Each row is the owner's own act (a public listing, an org-owner login, a payment or a human-written pull request). Already prepared in the repository: `server.json` and the Dockerfile label `io.modelcontextprotocol.server.name` (P25.08).

| Step | Directory | Before it | Who |
|---|---|---|---|
| Publish `server.json` with `mcp-publisher` (org namespace: GitHub Actions OIDC or a PAT with members read) | Official MCP registry | Repository public, first release and a public ghcr image (P12.10, M19) | **Owner only** |
| Add `glama.json` with the owner's GitHub login, then claim the listing | Glama | The registry entry; check that `tools/list` can be read with the setup token | **Owner only** |
| Nothing to submit; check that the listing appears | PulseMCP | The registry entry (submissions are paused) | **Owner only** |
| One line in "Data Platforms", Glama link in the pull request body | punkpeye/awesome-mcp-servers | The Glama listing | **Owner only** (opens the pull request) |
| One factual line at the bottom of its subgroup, affiliation disclosed | awesome-duckdb | Repository public | **Owner only** (opens the pull request) |
| Paid listing, $69 or $99 once | mcp.so | Repository public; a payment decision | **Owner only** |
| Human-written pull request; machine-written ones are banned | awesome-selfhosted | The first release at least 4 months old | **Owner only** |
| Not now: needs a hosted HTTPS URL, OAuth and the Verified label | Claude Connectors Directory | A hosted demo MIA does not have | **Owner only** (decision) |
| Not now: needs a public HTTPS URL | Smithery | The same | **Owner only** (decision) |
| Skip: AGPL is likely refused | Docker MCP Catalog | — | **Owner only** (decision) |
| Check the submission rules by hand | Cursor directory | Repository public | **Owner only** |

## Fact skeletons per channel

Facts only. **The owner writes every post himself**: Hacker News forbids generated or AI-edited text, and r/mcp, r/androiddev and r/FlutterDev ban machine-written posts. Rules and titles: [launch playbook](../research/public-readiness-2026-12/launch-playbook.md#6-show-hn-titles-and-first-comment). Every number below has a claims entry; re-check each one on launch day.

### Show HN

- **Title idea:** `Show HN: MIA – App Store, Play, RevenueCat and ad data in one MCP, self-hosted`. No adjectives, never the expansion in the title, posted from the owner's own account.
- **What it is:** a self-hosted service that pulls ad, store, revenue, analytics and attribution data into DuckDB + Parquet on your own machine and serves it, with your app's GitHub repository and a per-project memory, to any agent over one MCP server.
- **Backstory:** the owner's own routine and one real question he could not answer from one console. No real figures.
- **What is different:** history and restatements (`as_of`), joins across sources inside one project, the code next to the data. MIA computes no metric; the agent writes the SQL.
- **Safety:** read-only by default; ad changes only as a proposal approved per action on MIA's own page; keys typed on MIA's page, never through the agent; no telemetry, one egress allowlist per connector.
- **Try it:** build from source today ([quick start](../quickstart.md)); the throwaway demo waits for the first release. Hardware: 2 vCPU, 2 GB RAM, 10 GB disk. Setup time: not measured yet (M20).
- **Limits:** 12 of 16 sources can be connected today, 7 checked on a real account, 5 only against the vendors' API documentation; Meta Ads, TikTok Ads, Adapty and Firebase raw events (BigQuery) cannot be connected yet (no scheduled sync in this version); AGPL-3.0 with a CLA; `tools/list` is 509,912 bytes, about 169,971 tokens (measured 2026-12-25); built with heavy coding-agent help under review (the owner's own words).
- **One question** for readers, for example which source they would connect first.

### r/mcp (Showcase flair, disclosure)

- Author disclosure; free and AGPL; no hosted version, nothing to sign up for.
- Scoped tokens (`read` by default; `sync`, `propose`, `memory` opt-in); OAuth for claude.ai and ChatGPT over HTTPS ([remote access](../operations/remote-access.md)).
- Keys go through MIA's own page, never through the agent; no MCP tool approves or executes.
- Every result names its tables and when each source was last pulled; source free text is served as untrusted data.
- The `tools/list` size above, and that which clients load it whole is not tested yet ([context cost](../mcp/server.md#context-cost)).

### r/iOSProgramming (Saturday, App Saturday format)

- **Tech stack:** Python (FastAPI, DuckDB, Parquet, SQLite), a React + Vite panel, one Docker container.
- **Development challenge:** one real one, written by the owner (for example restated App Store Connect reports kept as write-once pulls, read with `as_of`).
- **AI disclosure:** the owner's own label.

### r/selfhosted (New Project Megathread while MIA is young)

- One container, two volumes (`mia-data`, `mia-keys`), listens on `127.0.0.1` only; no telemetry; the `api.github.com` update check is off by default.
- Remote access only over HTTPS ([remote access](../operations/remote-access.md)).

### X thread (owner's account, video first)

- Post one: the loop (`site/public/media/loop15.mp4`) and one plain line; the link in a reply.
- Then: the problem, how it works ([how it works figure](../assets/readme/how-it-works.svg)), no computed metrics, the approval card (REC-4), the memory, how to try it, a question.

### Product Hunt (weeks after the quiet week)

- Name at most 40 characters, tagline at most 60, description at most 500; gallery from the panel stills and the hero; never ask for upvotes.

## Objection answers

Draft facts for the owner's replies; each links the page that answers it. Every answer is true today or marked open.

| Objection | Facts for the answer | Read |
|---|---|---|
| Why not the vendors' own MCP servers? | Use them too. Each sees one vendor, live. MIA keeps history from every source in one SQL store per project, reads it as it stood on a date (`as_of`) and serves the code next to it, through one scoped token. | [alternatives](../alternatives.md) |
| AGPL, and a CLA? | AGPL-3.0 only. Running MIA for yourself asks nothing; the AGPL matters when you modify it and offer it over a network. The CLA lets BubiApps also offer a commercial licence; released code stays AGPL. Never promise "no relicensing" unless the owner decides it. | [FAQ](../faq.md#why-do-contributors-sign-a-cla), [ADR-0017](../architecture/adr/0017-agpl-plus-cla.md) |
| It computes no metrics, so what does it do? | The agent writes the SQL and shows it, so the definition is visible. Values a source computed itself are kept and marked `vendor_computed`. | [FAQ](../faq.md#does-mia-calculate-roas-ltv-or-churn) |
| An agent on my ad accounts? | No MCP tool approves or executes. The agent proposes; you approve each change on MIA's page with your password, within guardrails; writes are off until you turn them on; MIA re-reads before and after. What MIA cannot stop: another tool of your agent that sends data out. | [security model](../security-model.md#what-an-agent-cannot-do), [approval engine](../writes/approval-engine.md) |
| Why DuckDB? | One file, no database server, one container. Raw pulls are write-once Parquet and the store rebuilds from them. Agent SQL runs read-only in a sandboxed worker. | [storage](../data/storage.md), [sandbox](../mcp/sandbox.md) |
| So many tools will flood my context. | The measured `tools/list` size above; which clients load the whole list is not tested yet. | [context cost](../mcp/server.md#context-cost) |
| Does it phone home? | No telemetry. Each connector reaches only its own source's API domains (`egress:test`); the update check is opt-in. | [where your data goes](../security-model.md#where-does-my-data-go) |
| Self-hosted means I need a server. | It runs on a laptop with Docker, on `127.0.0.1` only; reach a server over SSH, Tailscale or HTTPS. | [quick start](../quickstart.md), [remote access](../operations/remote-access.md) |
| Show me it finds something. | A recorded session on fictional demo apps with a planted cause: the agent finds the pull request behind the drop. | [why revenue dropped](../use-cases/why-revenue-dropped.md) |
| Is the name taken? | Here MIA stands for Mobile Intelligence Agent. The trademark search is open (M09). | [FAQ](../faq.md#is-this-related-to-other-projects-called-mia) |
| Is sending store and ad data to an LLM allowed by the platforms' terms? | Open: legal review M12. Do not claim compliance. | — |
| Vibe-coded? | Open: the owner writes the disclosure line himself. | [CONTRIBUTING](../../CONTRIBUTING.md) |
| How long does setup take? | Open: not measured until the fresh-install run (M20). | [quick start](../quickstart.md) |
