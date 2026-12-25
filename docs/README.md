# Documentation map

> Last updated: 2026-12-25 — P25.22 (ADR-0065); 2026-12-24 — P25.09 (launch kit); 2026-12-23 — P24.22 (ADR-0064); 2026-12-23 — P24.17 (ADR-0063); 2026-12-23 — P25.05 (linked public pages); 2026-12-23 — P23.04 (brand guidelines page); 2026-12-22 — P21.09 (ADR-0062 rewritten); 2026-12-22 — P21 root cause (ADR-0062); 2026-12-21 — public-readiness plan (ADR range 0001–0061; P20–P25 specs, research pack, TODO status notes); 2026-12-12 — P18.04 (project memory doc); 2026-12-09 — P16 plan (ADR range 0001–0047); 2026-12-09 — P18 plan (project memory); 2026-11-05 — P13 registration

If you are asking …, read … . Every file traces back to a section of the frozen blueprint ([blueprint map](reference/blueprint-map.md)).

## Product
| Question | File |
|---|---|
| What is MIA, for whom, what is it not, license? | [product/overview.md](product/overview.md) |
| Which owner decisions shaped it, and how was the blueprint made? | [product/owner-decisions.md](product/owner-decisions.md) |
| Where does normalization end and computation begin? | [product/philosophy.md](product/philosophy.md) |
| How do projects, connections and bindings isolate data? | [product/project-isolation.md](product/project-isolation.md) |
| What are the end-to-end user journeys (J-01…J-12)? | [product/user-journeys.md](product/user-journeys.md) |
| Which questions must the data answer (Q-01…Q-08)? | [product/core-questions.md](product/core-questions.md) |
| Which apps are proposed for the P11 pilot? | [product/pilot-apps.md](product/pilot-apps.md) |
| What does P14 fix so an agent can chat with real app data? | [product/chat-readiness-tasks.md](product/chat-readiness-tasks.md) |
| What does P15 fix after the P14 re-run and the 2026-12-09 pilot findings? | [product/pilot-leftovers-tasks.md](product/pilot-leftovers-tasks.md) |
| How do P16–P17 make every panel action doable over MCP? | [product/mcp-panel-parity-tasks.md](product/mcp-panel-parity-tasks.md), [mcp/panel-parity.md](mcp/panel-parity.md) |
| How will each project keep a memory that agents write and read (P18–P19)? | [product/project-memory-tasks.md](product/project-memory-tasks.md) |
| Which note kinds, slugs, links and templates does project memory have? | [product/project-memory.md](product/project-memory.md) |
| What does the public-readiness round build before MIA goes public (P20 UX blockers, P21 agent-first setup)? | [product/public-readiness-setup-tasks.md](product/public-readiness-setup-tasks.md) |
| Which demo story and brand system does the public-readiness round build (P22–P23)? | [product/public-readiness-demo-brand-tasks.md](product/public-readiness-demo-brand-tasks.md) |
| Which panel console, README, media and launch files does the public-readiness round build (P24–P25)? | [product/public-readiness-panel-readme-tasks.md](product/public-readiness-panel-readme-tasks.md) |
| Which fixes came out of the judge round on the built panel (P24.22–P24.43)? | [product/public-readiness-panel-polish-tasks.md](product/public-readiness-panel-polish-tasks.md) |
| Which fixes came out of the clean-install walkthrough and the README, hero and logo judges (P24.78–P24.91, P25.24–P25.37)? | [product/public-readiness-launch-polish-tasks.md](product/public-readiness-launch-polish-tasks.md) |
| What is in and out of v1? | [product/scope.md](product/scope.md) |
| Market and competitors? | [product/market.md](product/market.md) |
| Governance, versioning, release; site and launch? | [product/open-source.md](product/open-source.md), [product/launch.md](product/launch.md) |
| What does the owner set, submit and post at launch (description, topics, social preview, directories, fact skeletons, objection answers; nothing sent)? | [product/launch-kit.md](product/launch-kit.md) |
| How do I use the name, the nameplate, the colours, the voice and the source marks? | [product/brand.md](product/brand.md) |
| The public pages the README links (sourced; every number in [assets/readme-claims.json](assets/readme-claims.json)) | [quickstart.md](quickstart.md), [questions.md](questions.md), [memory.md](memory.md), [alternatives.md](alternatives.md), [security-model.md](security-model.md), [faq.md](faq.md), [use-cases/why-revenue-dropped.md](use-cases/why-revenue-dropped.md) |

## Architecture and data
| Question | File |
|---|---|
| Rules, trust boundaries, ADR index, deferred decisions | [../ARCHITECTURE.md](../ARCHITECTURE.md) |
| Every invariant (U, T, V, S) and how it is enforced | [architecture/invariants.md](architecture/invariants.md) |
| Components, processes, data flows, ports, data volume | [architecture/overview.md](architecture/overview.md) |
| Decisions and their reasons | [architecture/adr/](architecture/adr/0001-product-name-mia.md) (0001–0048, 0050–0065; 0043–0045 and 0050–0054 proposed; 0036 superseded by 0057) |
| Storage choice, layers, retention | [data/storage.md](data/storage.md) |
| `core` tables and common columns | [data/core-tables.md](data/core-tables.md) |
| `hist`, `link`, `meta` layers; catalog | [data/hist-layer.md](data/hist-layer.md), [data/link-layer.md](data/link-layer.md), [data/meta-layer.md](data/meta-layer.md), [data/catalog.md](data/catalog.md) |

## Sources (connectors)
| Question | File |
|---|---|
| Connector contract, pull loop, errors, auth types | [connectors/framework.md](connectors/framework.md) |
| Fixtures, contract/golden tests, demo generator | [connectors/testing.md](connectors/testing.md) |
| All 17 sources at a glance | [connectors/README.md](connectors/README.md) |
| One source in detail | [revenuecat](connectors/revenuecat.md) · [adapty](connectors/adapty.md) · [superwall](connectors/superwall.md) · [app-store-connect](connectors/app-store-connect.md) · [google-play](connectors/google-play.md) · [ga4](connectors/ga4.md) · [bigquery-bridge](connectors/bigquery-bridge.md) · [google-ads](connectors/google-ads.md) · [meta-ads](connectors/meta-ads.md) · [apple-ads](connectors/apple-ads.md) · [tiktok-ads](connectors/tiktok-ads.md) · [admob](connectors/admob.md) · [applovin-max](connectors/applovin-max.md) · [appsflyer](connectors/appsflyer.md) · [adjust](connectors/adjust.md) · [tenjin](connectors/tenjin.md) · [ecb-fx](connectors/ecb-fx.md) |

## Agent interface, writes, integrations
| Question | File |
|---|---|
| MCP protocol, auth, audit | [mcp/server.md](mcp/server.md) |
| Server instructions, prompts, resources | [mcp/instructions.md](mcp/instructions.md) |
| Tool list and annotations | [mcp/tools.md](mcp/tools.md) |
| Which MCP tool covers each panel route and setup step (R-MCP)? | [mcp/panel-parity.md](mcp/panel-parity.md) |
| Query sandbox and project scoping | [mcp/sandbox.md](mcp/sandbox.md) |
| Proposal → approval → execution flow | [writes/approval-engine.md](writes/approval-engine.md) |
| Which write actions exist per platform | [writes/action-catalog.md](writes/action-catalog.md) |
| Guardrail defaults | [writes/guardrails.md](writes/guardrails.md) |
| GitHub repos | [integrations/github.md](integrations/github.md) |
| Panel pages and setup wizard | [panel/panel.md](panel/panel.md) |
| Why the panel looks and flows the way it does (P13 research: competitors, UX audit, UI stack, copy, persona, judging) | [research/panel-ux-2026-11/](research/panel-ux-2026-11/README.md) |
| Why project memory is designed the way it is (2026 research: agent memory systems, context files, Obsidian, memory poisoning) | [research/project-memory-2026-12/](research/project-memory-2026-12/README.md) |
| Why the public-readiness round is planned the way it is (2026-12 research: setup, demo story, brand, panel, README, media, launch; owner decisions of 2026-12-21; judge defects J-01…J-40) | [research/public-readiness-2026-12/](research/public-readiness-2026-12/README.md), [decisions](research/public-readiness-2026-12/decisions.md) |

## Security and operations
| Question | File |
|---|---|
| Threats and mitigations | [security/threat-model.md](security/threat-model.md) |
| Master key, rotation, encryption | [security/secrets.md](security/secrets.md) |
| Image, compose, install, hardware | [operations/deployment.md](operations/deployment.md) |
| Remote access over HTTPS: Caddy, Cloudflare Tunnel, Tailscale Funnel | [operations/remote-access.md](operations/remote-access.md) |
| Backup and restore; upgrade and diagnostics | [operations/backup-restore.md](operations/backup-restore.md), [operations/upgrade-diagnostics.md](operations/upgrade-diagnostics.md) |
| Performance targets | [operations/performance.md](operations/performance.md) |

## Development
| Question | File |
|---|---|
| How phases are executed (`/isler`, `/faz`), TODO format | [development/workflow.md](development/workflow.md) |
| Verification layers K1–K4 | [development/verification.md](development/verification.md) |
| Gates and scenario registry | [development/gates.md](development/gates.md) |
| Commands (`infra/scripts/gate`) | [development/commands.md](development/commands.md) |
| Which docs change with which change | [development/doc-protocol.md](development/doc-protocol.md) |
| Stack and repo structure; code conventions; local setup; CI | [development/stack.md](development/stack.md), [development/conventions.md](development/conventions.md), [development/setup.md](development/setup.md), [development/ci.md](development/ci.md) |

## Reference
| Question | File |
|---|---|
| ID prefixes; glossary | [reference/ids.md](reference/ids.md), [reference/glossary.md](reference/glossary.md) |
| Spikes, risks, bibliography | [reference/spikes.md](reference/spikes.md), [reference/risks.md](reference/risks.md), [reference/bibliography.md](reference/bibliography.md) |
| Blueprint section → doc | [reference/blueprint-map.md](reference/blueprint-map.md) |
| The frozen blueprint and its drafts | [blueprint/README.md](blueprint/README.md) |
| Tasks, manual tasks, status | [../TODO.md](../TODO.md); closed phases and tasks: [todo/archive.md](todo/archive.md); longer status history: [todo/status-notes.md](todo/status-notes.md); log: [../RUNLOG.md](../RUNLOG.md) |
