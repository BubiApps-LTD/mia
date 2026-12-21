> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: GitHub REST search API and repo pages (queried 2026-12-21), docs.github.com, modelcontextprotocol.io registry docs + live registry API, claude.com connector docs, glama.ai, pulsemcp.com, mcp.so, smithery docs, docker/mcp-registry, awesome-list CONTRIBUTING files, Google autocomplete, Hacker News (Algolia API), Stack Overflow API, dev.to, RevenueCat community, llmstxt.org, Google Search Central, arXiv 2311.09735, npm / PyPI / Docker Hub registries. Raw captures: `raw/discoverability/`. Builds on `diagnosis.md` (owner item O-08).

# Discoverability plan: GitHub search, Google and LLM answers

**Bottom line.** People search for this kind of tool as **"<source> mcp"**: "app store connect mcp", "revenuecat mcp claude", "google ads mcp", "appsflyer mcp", "duckdb mcp", "mcp memory server" (Google autocomplete, section 3). No one types "mobile intelligence agent". So MIA should be found through **source names + "MCP"**, a clear one-sentence definition of what it is, and listings in the MCP registry and the directories that copy from it. The short name "MIA" collides with an AI *agent-memory* project, an enterprise platform that has its own MCP server, and a well-known ML attack acronym. Always write the full name **"MIA (Mobile Intelligence Agent)"** on first use, and put "mobile apps" and "MCP" next to it.

Two things block most of this plan, and both come from `diagnosis.md`: the repo is private (`gh repo view` → `"visibility":"PRIVATE"`, raw `own_repo.json`), and there is no published image (C-01). The official MCP registry, Glama, awesome-mcp-servers and mcp.so all need a public repo, and most also need a public package.

---

## 1. Findings with sources

### 1.1 How GitHub repository search works (what is documented, what is not)

| Fact | Source |
|---|---|
| Without an `in:` qualifier, repo search looks **only at the name, description and topics**. The README is searched only with `in:readme`. | docs.github.com/en/search-github/searching-on-github/searching-for-repositories |
| The default order is "best match": "Multiple factors are combined to boost the most relevant item to the top." GitHub does **not** publish those factors. | docs.github.com/en/rest/search/search (Ranking search results) |
| Other sort options are stars, forks, help-wanted issues and recently updated. Forks are hidden by default. | same + sorting-search-results doc |
| Topics: at most **20**, lowercase letters, numbers and hyphens, **≤50 characters** each. Clicking a topic opens a topic page listing repos. | docs.github.com/…/classifying-your-repository-with-topics |
| Topic pages sort by **Most stars** by default. Other sorts: fewest stars, forks, recently updated. A new repo shows near the top only on small topics, or under "Recently updated". | github.com/topics/app-store-connect (fetched 2026-12-21: "Here are 433 public repositories matching this topic") |
| The description limit is commonly reported as **350 characters**. I could not find this in GitHub's official docs (one R package's source comment and several blogs say 350). | rdrr.io r-hub/cranatgh `description.R`; slategit.com blog. Treat as unverified; the brief also asks for ≤350. |
| **The description becomes the page `<title>`, the meta description, `og:title`, `og:description` and the og image alt text**, in the form `GitHub - owner/repo: <description>`. This is the text Google and link unfurls show. | `curl` of github.com/rorkai/App-Store-Connect-CLI, raw `gh_page_asc_cli.html` |
| GitHub's auto-generated OG image is **1200×600**. A custom social preview should be **PNG/JPG/GIF under 1 MB, at least 640×320, 1280×640 for best display**. A solid background is the safe default. The image "can only be shared from a public repository". | same page (`og:image:width/height`); docs.github.com/…/customizing-your-repositorys-social-media-preview |
| GitHub Trending: there is no current official documentation. The 2013 launch post cites stars, forks, commits, follows and page views, weighted by recency. Everything newer is third-party guesswork. | github.blog 2013 "Explore what is Trending on GitHub"; dev.to observations (unverified) |
| Releases are "deployable software iterations" based on tags, and people can watch **releases only**. The docs say nothing about search ranking. Ranking effect of releases: **unknown**. Releases still matter because awesome-selfhosted needs a release that is 4+ months old, and the MCP registry and Glama need a versioned package (1.5). | docs.github.com/…/about-releases; awesome-selfhosted CONTRIBUTING |
| Search API rate limit: 30 requests/minute when authenticated. Each query returns at most 1,000 results. | REST search docs |

What we saw in practice (not documented): for the query "app store connect mcp", the top results all have those words in the **repo name** (blitz-mac, app-store-connect-mcp-server, play-store-mcp, magaza-mcp, asc-mcp; raw `kw_searches.txt`). The name seems to carry a lot of weight. MIA's repo name `mia` will never match a source-name query, so the **description and topics have to carry those words**.

### 1.2 Topic pages (repo counts and top repos, GitHub API, 2026-12-21)

Full list: raw `topic_counts.txt`. Star counts are as the API returned them.

| Topic | Repos | Top repos (stars) | Notes for MIA |
|---|---:|---|---|
| `mcp` | 161,920 | morluto/rea, affaan-m/ECC, n8n-io/n8n, AutoGPT, dify | Huge; get there via search, not the topic page |
| `mcp-server` | 59,489 | n8n, gemini-cli, Scrapling | Core category label |
| `model-context-protocol` | 58,602 | HKUDS/nanobot, DeusData/codebase-memory-mcp, fastmcp | Core |
| `mcp-servers` | 1,608 | fastmcp, Portkey gateway, fastapi_mcp | Plural variant, smaller |
| `app-store-connect` | 432 | mjmirza/app-store-compliance (12.2k), rorkai/App-Store-Connect-CLI (8.7k), appeeky/aso-skills | **Small and directly relevant** |
| `revenuecat` | 353 | RevenueCat/placeholder-compose, swiftui-indie-stack, sereisoglu/Kedi | **Small, relevant, read by indie devs** |
| `mobile-analytics` | 114 | aws-amplify/amplify-js, Countly | Small, relevant |
| `google-play` | 1,323 | app-store-compliance, Pixiv-Shaft, google-play-scraper | Relevant |
| `app-store` | 1,969 | komi-store, mas-cli | Mixed meaning (also app-store clones) |
| `self-hosted` | 74,728 | awesome-selfhosted (348k), n8n, open-webui, immich | Use this spelling (`selfhosted` has only 3,453) |
| `duckdb` | 11,151 | pathwaycom/serviette, WrenAI, perspective | Relevant to data people |
| `parquet` | 3,613 | questdb, apache/arrow | Secondary |
| `google-ads` | 1,291 | AgriciDaniel/claude-ads (11.9k), irinabuht12-oss/google-ads-meta-ads-mcp (9.8k) | Agent + ads repos already rank here |
| `meta-ads` | 975 | same ad-agent repos, pipeboard-co/meta-ads-mcp | Relevant |
| `apple-search-ads` | 57 | fivetran/dbt_ad_reporting, apple-ads-cli, apple-search-ads-mcp | Tiny, very targeted |
| `ga4` | 953 | google-ads-meta-ads-mcp, googleanalytics/google-analytics-mcp (4.0k) | Relevant |
| `admob` | 627 | googleads-mobile-unity, react-native-google-mobile-ads | Mobile devs |
| `appsflyer` | 48 | AppsFlyer SDK repos | Tiny |
| `adjust` | 43 | photo editors, LaTeX adjustbox | **Ambiguous: do not use** |
| `user-acquisition` | 49 | deepone SDKs, apple-search-ads-mcp | Tiny, right audience |
| `mobile-marketing` | 53 | asobeast, appgoblin | Tiny, right audience |
| `mobile-growth` | 8 | — | Too small to matter |
| `subscription-analytics` | 73 | MRRDock | Small |
| `ai-agents` | 556,969 | ECC, deepseek-harness, hermes-agent | Huge; adds little |
| `agent-memory` | 7,191 | MiroFish, ruflo, OpenViking | Fits the second-brain story |
| `text-to-sql` | 3,070 | Chat2DB, pandas-ai, vanna, WrenAI | MIA does not translate text to SQL; the agent does. Fit is borderline. |
| `marketing-analytics` | 3,144 | snowplow | Mostly web/e-commerce |
| `roas` | 195 | marketing-skills repos | E-commerce-heavy |

### 1.3 Who MIA sits next to (adjacent repos, raw `adjacent_repos.txt`, `kw_searches.txt`)

- Single-source MCPs with traction: irinabuht12-oss/google-ads-meta-ads-mcp ★9,816 (20 topics; the description repeats keywords: "Google Ads MCP server + Meta Ads MCP (Facebook Ads MCP) + Google Analytics MCP (GA4)…"), googleanalytics/google-analytics-mcp ★4,024, pipeboard-co/meta-ads-mcp ★1,418, googleads/google-ads-mcp ★1,331, blitzdotdev/blitz-mac ★1,772, JoshuaRileyDev/app-store-connect-mcp-server ★331.
- Same idea, very early: inzention-team/indie-metrics-mcp ★0 ("Ask Claude how your apps are doing. Read-only MCP server for your own App Store Connect, RevenueCat and PostHog numbers."), Crossdeckhq/crossdeck-prism ★1, fload-ai/mcp ★0, zeisoft/heymetra-mcp ★0, iosdevmax/mobile-ads-agent ★50 (named as a demand signal in `docs/product/market.md:7`).
- There is a niche list, bubbleye-ai/awesome-mobile-user-acquisition-mcp, but it has ★1.
- RevenueCat's official MCP (as connected in this session's tool list on 2026-12-21) now has analytics tools (`get-chart-data`, `get-overview-metrics`, `get-benchmarks`). An April dev.to post saying "it has zero analytics tools" is out of date. Do not repeat that claim.

### 1.4 Name collision: "MIA"

| Where | What exists | Source |
|---|---|---|
| GitHub | 74,524 repos match `mia in:name`, mostly Chinese "miao…" names. Exact or near-exact "mia" repos: **ECNU-SII/MIA "Memory Intelligence Agent" ★796** (an AI agent-memory project, created 2026-03); spring-epfl/mia ★152 (membership inference attacks); tdunning/MiA ★343; microbiome/mia ★62. "mia agent" returns 333 repos. | raw `name_mia_gh.json`, `name_mia_30.json`, `ecnu_mia.json` |
| GitHub, exact phrase | `"mobile intelligence agent"` matches only **BubiApps-LTD/mia**. The full name is free. | raw `name_mobileintelligenceagent_gh.json` |
| npm | `mia` is taken (a 2022 documentation generator). **Mia-Platform** (an Italian enterprise PaaS company) publishes `@mia-platform/console-mcp-server` v1.4.0 (updated 2026-12-14), so "mia mcp" searches will surface it. Free: `mia-mcp`, `getmia`, `@getmia/cli`, `mia-agent`. Taken: `mia-cli` (an unrelated Chinese scaffold tool). | raw `npm_mia.json`, `npm_search_mia_mcp.json` |
| PyPI | `mia` = membership-inference-attack library (spring-epfl). `mia-agent` = "FastAPI and LangGraph service for Mia personal AI agent". Free: `mia-mcp`, `mia-server`, `getmia`, `mobile-intelligence-agent`. | raw `pypi_mia.json` |
| Docker Hub | 4,840 repos match "mia"; the biggest is `biocontainers/mia` (16k pulls). `library/mia`, `mia/mia` and `getmia/mia` do not exist. The planned image is `ghcr.io/bubiapps-ltd/mia` (`deploy/compose.yaml:13`). | raw `dockerhub_mia.json` |
| MCP registry | No "mia" mobile server. Near names: `ai.miak/miak`, `com.getmial/mial`. | raw `registry_search_mia.json` |
| Domain | `getmia.dev` did not resolve on 2026-12-21 (curl exit 6). Registering it is owner item M02. | curl |

**Risk for LLM answers:** "MIA" + "agent" + "memory" is exactly the ECNU-SII project's name and topic. "MIA" in an ML context means membership inference attack. An assistant may merge these entities unless every public text ties MIA to *mobile apps + MCP*.

**Recommended disambiguating string (use everywhere):**
- First mention: **"MIA (Mobile Intelligence Agent)"**, followed in the same sentence by "for mobile apps" and "MCP server".
- Short form after the first mention: "MIA".
- Handle and slug where a bare "mia" is taken or ambiguous: **`getmia`** (domain getmia.dev, npm/PyPI `getmia` if a CLI or shim is ever published, Docker Hub `getmia/mia` if Docker Hub is ever used). The MCP registry name: `io.github.BubiApps-LTD/mia` now, or `dev.getmia/mia` once the domain is verified.
- Never "Mia" (mixed case), never only "M.I.A." in plain text (the dotted form is fine as a logo treatment), and no agency references (owner brief item 2).
- Brand-tone note for discoverability: words like "spy", "surveillance", "tracking users" will draw privacy-alarm reactions to a data tool. The "intelligence" tone should be about reading *your own* data deeply, never about watching people.

### 1.5 MCP registries and directories

| Directory | Requirement (verified) | Fits MIA? | Who does it | Source |
|---|---|---|---|---|
| **Official MCP Registry** (registry.modelcontextprotocol.io; still "preview", API frozen at v0.1) | Publish a `server.json` with the `mcp-publisher` CLI (not a PR). Name in reverse-DNS form (`io.github.<org>/…`, or a domain after DNS/HTTP verification). `description` ≤100 chars, `title` ≤100. At least one `packages` entry, one `remotes` entry, or an HTTPS `websiteUrl` (manual-setup servers may give only `websiteUrl`). An OCI image must be on ghcr.io/Docker Hub/… and carry `LABEL io.modelcontextprotocol.server.name="<name>"`. Package transport may be `streamable-http` with a URL template. Org namespace: the **org Owner** must publish through GitHub Actions OIDC or a PAT with org-members read (`mcp-publisher login github` cannot publish to an org, issue #1468). No private servers. | Yes, once the image is public. `Dockerfile:45-47` has OCI labels but not the registry label. | **Owner-only** (a public act, needs org-owner rights). CI can automate it later through OIDC. | raw `registry-official-requirements.md`, `registry-package-types.mdx`, `registry-authentication.md`, `registry-about.md`, `server.schema.2025-12-11.json` |
| **Glama** (149,027 servers listed on 2026-12-21) | Ingests the official registry automatically. A maintainer can also add a server through GitHub OAuth. Ownership is claimed with a root `glama.json` (`maintainers`: GitHub usernames). Glama builds a Dockerfile in a Firecracker VM and introspects `tools/list`, `resources/list` and `prompts/list`. "Listings only become discoverable once a reproducible build succeeds." The quality score is per-tool description quality (TDQS, six dimensions) plus coherence. | Partly. **Unknown:** MIA's MCP answers 401 without a token (`backend/mia/mcp/server.py:185,318`), so Glama's introspection may fail unless a demo or setup-token mode exists (P16.14). | `glama.json` in the repo: agent can prepare it. Claim flow: **owner** (GitHub login). | glama.ai/mcp/servers, glama.ai/mcp/methodology, glama.ai blog "what is glama.json" |
| **PulseMCP** | "We are not accepting new MCP server or client submissions right now." Advice: publish to the official registry; "we will pick it up automatically once we are back." | Through the registry | Nothing to do beyond the registry | pulsemcp.com/submit |
| **mcp.so** | Public GitHub repo URL; it reads the description and install config from the README. **Paid**: $69 Standard / $99 Launch Boost, one-time. | Optional | **Owner-only** (payment; AGENTS.md lists payments as owner-only) | mcp.so/submit |
| **Smithery** | Public HTTPS URL, Streamable HTTP, OAuth if auth is needed (smithery.ai/new or `smithery mcp publish <url>`). | **No.** MIA runs on each user's own server; there is no shared public URL. It would need a public demo instance. | — | smithery.ai/docs/build/publish (via search; direct fetch 404) |
| **Cursor directory** (cursor.directory) | **Unknown.** Every fetch got HTTP 429 / Vercel security checkpoint. Note: cursor.com MCP docs now redirect to docs.grok.com ("Grok Build"). The deeplink format there is `cursor://anysphere.cursor-deeplink/mcp/install?name=$NAME&config=$BASE64_ENCODED_CONFIG`. | A deeplink "Add to Cursor" button in the docs works without any listing | Owner checks the directory by hand | raw `cursor_directory_mcp.html`; docs.grok.com/build/agents-window/mcp/install-links |
| **Claude Connectors Directory** | Separate from the MCP registry ("Publishing to those doesn't surface your server in Claude"). Needs a remote **HTTPS** URL, OAuth 2.0 for account data, a `title` plus `readOnlyHint`/`destructiveHint` on every tool, a privacy-policy URL, a support contact, an icon, and a paid Claude plan. Per-tenant URL patterns can be published only with the **Verified** label. | **Not now.** It is a self-hosted, per-user URL; MCP OAuth exists (ADR-0018) but the listing route is the Verified one. Use the documented **custom-connector install link** instead: `https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=MIA&connectorUrl=<encoded>` | Owner-only (submission, policy agreement) | raw `claude_directory-vs-custom.md:96-112`, `claude_submission.md:29-34` |
| **Docker MCP Catalog** (docker/mcp-registry ★603) | PR plus Docker team review. "Make sure that the license … allows people to consume it. (MIT or Apache 2 are great, GPL is not)". The catalog runs servers as containers it builds or pulls. | **Likely no:** AGPL-3.0 and a stateful one-container service with a data volume. | Owner decision if ever | raw `docker-mcp-registry-CONTRIBUTING.md:38,44` |
| **modelcontextprotocol/servers** README | Now only holds reference servers. It points to the registry for listings. | No PR | — | raw `mcp-servers-README.md:6` |
| Aggregators (mcpservers.org, lobehub, claudemarketplaces, glama) | Seen indexing small ASC/RevenueCat MCPs (search results in 1.6). They seem to pull from GitHub or the registry. How they ingest is **unknown** per site. | Passive | — | WebSearch results 2026-12-21 |

Tool annotations: MIA already sets `readOnlyHint` and write/delete hints in several modules (`backend/mia/mcp/read_tools.py:6`, `ga4_tool.py:7`, `memory_write_tools.py:98-101`). Whether all ~90 tools have them was **not verified** here. Directories (Claude review, Glama TDQS) score exactly this.

### 1.6 Awesome lists worth a PR

| List | Stars / activity | Entry rules (verified) | Fit and section | Who does it |
|---|---|---|---|---|
| punkpeye/awesome-mcp-servers | ★99,412, pushed 2026-12-16, 5,083 entries | "PRs must include a backlink to your glama.ai/mcp/servers listing" (checked before merge). Scope: "servers with a public GitHub repository — something you install and run yourself". Alphabetical within the category, one line each. Legend: 🐍 Python, 🏠 local / ☁️ cloud service, 🍎🪟🐧 OS. | Yes, after the Glama listing. Section "📊 Data Platforms" (or "🎯 Marketing"); 🐍 ☁️ 🏠 🐧 🍎 🪟 (it is local software that calls cloud APIs; by the list's own note, "cloud" means "talking to remote APIs"). | Agent drafts the line; **owner opens the PR** (public post) |
| awesome-selfhosted/awesome-selfhosted (via awesome-selfhosted-data) | ★348,195 | **First release more than 4 months old**, actively maintained, working install instructions. Descriptions must not use "open-source/free/self-hosted"; short form. "Machine/LLM-generated contributions are not allowed and will result in a ban." Excluded: software that "depends on a specific cloud provider". | Later: earliest about 4 months after the first tagged release. Category probably "Analytics". MIA connects to many SaaS APIs, so a reviewer may argue cloud dependency; **unknown** how they would rule. | **Owner only, written by a human** (the LLM ban) |
| davidgasquez/awesome-duckdb | ★2,574, pushed 2026-12-17 | `- [Name](url) - A concise, factual description.` "Avoid promotional claims", "disclose your affiliation", **append to the bottom** of the relevant licensing subgroup; no re-sorting. | Yes. "Tools Powered by DuckDB → Data APIs, Integration & AI Access" (other MCP/DuckDB tools are there) or "Product, Web & Application Analytics → Free & Open Source". | Agent drafts; owner opens the PR |
| wong2/awesome-mcp-servers | ★4,436, last push 2026-07-13 | Not checked in detail | Low priority | Owner |
| appcypher/awesome-mcp-servers | **Archived** | — | Skip | — |
| bubbleye-ai/awesome-mobile-user-acquisition-mcp | ★1 | — | Exact niche but almost no reach; optional | Owner |
| Mobile growth lists | "awesome mobile growth" search finds only KaiOelfke/awesome-mobile-growth ★0, last push 2020 | — | **No useful mobile-growth awesome list exists** | — |
| vsouza/awesome-ios ★54k, JStumpp/awesome-android ★12.5k, Solido/awesome-flutter ★62k | Rules not checked | Probably a poor fit (they list libraries for building apps, not growth tooling). **Unknown**; check their CONTRIBUTING before trying. | Owner |

### 1.7 What mobile developers actually type (search terms)

**Limits of this research.** Reddit refused every route from this machine (JSON API HTTP 403, WebFetch blocked, `site:reddit.com` searches returned no Reddit threads), so there are **no verified Reddit quotes** here. X was not searched. The real phrasing below comes from Google autocomplete (US English, 2026-12-21, raw `autocomplete/summary.txt`), Stack Overflow titles (raw `so/*.json`), Hacker News (raw `hn/*.json`), dev.to and the RevenueCat community. Autocomplete shows that a query is common; it gives **no volumes**. Keyword Planner is not available (brain note `aso-anahtar-kelime-populerligi`).

Evidence:
- Autocomplete, "<source> mcp" pattern: "app store connect mcp", "… mcp server", "… claude mcp", "… mcp github", "app store connect analytics mcp", "claude code app store connect mcp"; "revenuecat mcp", "revenuecat mcp claude", "… cursor", "… claude code", "install revenuecat mcp"; "google ads mcp", "… for claude", "… chatgpt", "… github"; "apple ads mcp", "apple search ads mcp"; "appsflyer mcp", "appsflyer mcp claude"; "firebase analytics mcp"; "duckdb mcp", "duckdb mcp claude code"; "mcp for app store connect".
- Autocomplete, category: "self hosted mcp server", "self hosted mcp server docker", "mcp server for google analytics", "mcp server for data analytics", "mcp server for mobile app development", "best mcp servers for mobile app development", "mcp memory server", "mcp memory github", "talk to your data agent", "talk to your data github", "alternative to supermetrics", "free alternative to supermetrics".
- Autocomplete, metrics: "ltv roas", "ltv roas meaning", "roas ltv cpi", "apple search ads roas", "how to calculate roas for meta ads / google ads / in excel", "app store revenue dashboard", "app store connect analytics api", "app store connect analytics reports api", "revenuecat vs adapty / superwall / storekit".
- Autocomplete returned **nothing** for "roas for subscription", "revenuecat roas", "subscription app roas", "app profitability", "mobile marketing data warehouse", "combine app store connect and", "why is my app revenue". These phrasings are rare on Google; they suit FAQ wording, not headings.
- Stack Overflow titles: "How do I track the subscription revenue for my Apple Search Ads correctly?" (2019), "How to automate Apple App Store analytics?" (2021), "Is there any way to get the number of downloads of my iOS app?" (13,961 views), "Google APIs to get app revenue of all apps", "How to Track revenues … from Google AdMob through an API", "Using AppStoreConnect API with RevenueCat".
- dev.to (indie dev, Mar 12): "am I actually making money this week, or just moving money around?" They opened Google Play Console, App Store Connect, AdMob, Google Ads and Apple Search Ads each week, had to "do the math manually to get to one number", and ended up "flying blind on profitability".
- RevenueCat community (2026-11-03): "How do you monitor multiple RevenueCat projects alongside Stripe?" The poster wanted to track revenue "without switching dashboards".
- dev.to, questions developers want to ask an AI: "What's my current MRR?", "Show me monthly revenue for the last year.", "What's my churn rate by country?"
- Hacker News: "Talk to your data" is an established phrase (650 story hits; e.g. "Talk to Your Data: One Model, Any Relational Database", 67 pts). Related Show HNs: "I threw away my analytics dashboard and replaced it with 42 MCP tools" (2026-05-22), "Apple Developer MCP, App Store Connect via your AI assistants" (2026-10-02).
- Many paid or closed tools already target the "all revenue in one place" pain: RevStash, RevenueHub, App Revenue Hub, Yieldwatch, Apps Finboard (profit per app from Play + App Store + AdMob + Google Ads + Apple Search Ads), AppSkale (keyword-level ROAS from Apple Ads + RevenueCat). This pain is real and other tools already compete for it.

### 1.8 What gets a repo cited or recommended by assistants

| Lever | Evidence | Confidence |
|---|---|---|
| **Unique, first-hand content**, not commodity text. Google: "Creating content that people find unique, compelling, and useful"; build on "your own knowledge and experience". | developers.google.com/search/docs/fundamentals/ai-optimization-guide | Primary source |
| Google Search **ignores llms.txt**: "Google Search itself doesn't use them… will neither harm nor help". Structured data "isn't required for generative AI search" but stays good SEO practice. | same page | Primary source |
| llms.txt still helps **agents that fetch docs**. Anthropic's own docs (claude.com/docs/llms.txt) and modelcontextprotocol.io/llms.txt publish one, and their pages tell agents to fetch it (raw `claude_*.md:10`, `registry-about.md`). Format: H1 (required), a blockquote summary, H2 link lists; optional `.md` copies of pages. | llmstxt.org; raw files | Primary source for the format; real effect on assistant recommendations is **unknown** |
| GEO study (KDD 2024): adding **quotations, statistics and source citations** raised visibility in generative-engine answers (best methods +41% / +28% on its two metrics; "Cite Sources" +115% for 5th-ranked sites). **Keyword stuffing scored below baseline** (Perplexity: about 10% worse). The effect depends on the domain. | arxiv.org/abs/2311.09735, html version | Peer-reviewed; lab benchmark, not GitHub-specific |
| Directory presence: the registry feeds Glama and later PulseMCP. Claude Suggested Connectors come only from the Anthropic directory. | 1.5 | Primary source |
| A consistent entity sentence ("X is a … for …") and a consistent name across README, site, registry, Glama and package metadata. | Inference from 1.4 (collision) and Google's guide (no special markup; clear content). **No direct study found** | Reasoned recommendation |

### 1.9 Docs site facts that matter for LLM SEO

- Site: Astro 7.4.1 + Starlight 0.42.8 (`site/package.json`), `site: "https://getmia.dev"` (`site/astro.config.mjs:23`). Per-source pages exist: `site/src/content/docs/sources/*.md`, all titled "<Source>" with "How to connect <Source> to MIA."
- `starlight-llms-txt` (community plugin, v0.11.0) generates `llms.txt`, `llms-full.txt` and `llms-small.txt` at build time. Its peer dependencies are astro ^7.0.0 and @astrojs/starlight >=0.41.0, so it is compatible with the site's versions (unpkg `types.ts`/CHANGELOG via search). The output is a static file with no third-party load, so it fits U-05.

---

## 2. Recommended repository description (≤350 chars, 2 variants)

Both are true today per `diagnosis.md` §2 (sources, memory, repo reading, no telemetry, human-approved writes). The first ~120 characters carry the entity definition, because that is what the `<title>` and Google snippet show (1.1).

**Variant A: entity-first (recommended; best for Google titles and LLM entity matching), 303 chars**

> MIA (Mobile Intelligence Agent) is a self-hosted MCP server that gives your AI agent all your mobile app data: App Store Connect, Google Play, RevenueCat, Google, Meta, Apple and TikTok Ads, Firebase/GA4, AdMob, MMPs, plus your repo and a project memory. Ask in plain English. Data stays on your server.

**Variant B: question-first (more curiosity in link unfurls; entity name at character 60), 277 chars**

> Ask your AI agent why your app earns less than last month. MIA (Mobile Intelligence Agent) is an open-source, self-hosted MCP data layer for mobile apps: ad spend, store, RevenueCat, GA4 and your code in one place, with agent memory and human-approved ad changes. No telemetry.

Registry `server.json` description (limit 100), 95 chars:
> Self-hosted MCP data layer for mobile apps: ads, stores, RevenueCat, GA4, code and agent memory

Registry `title`: `MIA (Mobile Intelligence Agent)`.

## 3. Twenty topics, in priority order

Picked for (a) relevance, (b) small or medium topic pages where a new repo can be seen, (c) the exact terms people search with (1.7). Counts are from 1.2.

| # | Topic | Repos | Why |
|---|---|---:|---|
| 1 | `mcp-server` | 59,489 | Category label people and directories filter on |
| 2 | `mcp` | 161,920 | Same; most common spelling |
| 3 | `model-context-protocol` | 58,602 | Full form |
| 4 | `app-store-connect` | 432 | Small, exact search term ("app store connect mcp") |
| 5 | `revenuecat` | 353 | Small, exact search term ("revenuecat mcp claude") |
| 6 | `google-play` | 1,323 | Second store |
| 7 | `mobile-analytics` | 114 | Small, names the category |
| 8 | `self-hosted` | 74,728 | Key differentiator; the hyphenated spelling is 20× bigger |
| 9 | `duckdb` | 11,151 | Data audience, awesome-duckdb, "duckdb mcp" queries |
| 10 | `google-ads` | 1,291 | "google ads mcp" queries |
| 11 | `apple-search-ads` | 57 | Tiny, exact ("apple search ads mcp") |
| 12 | `meta-ads` | 975 | Ads source |
| 13 | `ga4` | 953 | "firebase analytics mcp" / GA4 |
| 14 | `admob` | 627 | Ad-revenue source, mobile audience |
| 15 | `appsflyer` | 48 | MMP, "appsflyer mcp" |
| 16 | `user-acquisition` | 49 | Right audience, small |
| 17 | `mobile-marketing` | 53 | Right audience, small |
| 18 | `agent-memory` | 7,191 | Second-brain value (O-02) |
| 19 | `ai-agents` | 556,969 | Generic, but it is the term people browse |
| 20 | `parquet` | 3,613 | Storage format; data-engineer audience |

Swap candidates (only if a source above is removed or the positioning changes): `tiktok-ads`, `subscription-analytics` (73), `ios`, `android`, `flutter` (huge, weak intent), `text-to-sql` (borderline: MIA does not translate text to SQL). **Do not use** `adjust` (means photo/LaTeX "adjust") or `selfhosted` (smaller duplicate). Do not add agent or vendor brand topics like `claude`/`chatgpt`: MIA is client-neutral, and those topics are dominated by unrelated repos.

## 4. About box, website and social preview checklist

About box (owner applies the settings when the repo goes public; an agent can stage them with `gh repo edit` only after owner approval):
- [ ] **Description**: Variant A (section 2). Check that it stays ≤350 characters in the edit box (the limit is unverified, 1.1).
- [ ] **Website**: `https://getmia.dev` once M02 is done. Until then, link the docs index on GitHub (`docs/README.md`) or leave it empty. Never link a domain that does not resolve (getmia.dev does not resolve today).
- [ ] **Topics**: the 20 in section 3, in that order.
- [ ] Sidebar sections (Releases / Packages / Deployments): show Releases and Packages (ghcr image) once they exist. Exact toggle label and location **unverified**; check in Settings.
- [ ] A first **tagged release** with notes and a published image (prerequisite for the registry, Glama and awesome-selfhosted's 4-month clock, 1.5/1.6). C-01 blocks this.
- [ ] LICENSE detected as AGPL-3.0 (sidebar), SECURITY.md, CONTRIBUTING.md, CODE_OF_CONDUCT.md: already present per README:72-75.
- [ ] Discussions on, with categories "Q&A" and "Show your setup" (optional; gives searchable Q&A in the users' own words).

Social preview (owner uploads; Settings → Social preview):
- [ ] **1280×640 PNG, <1 MB, solid background**, no transparency (GitHub doc).
- [ ] **Safe area** (derived, not a published GitHub spec): LinkedIn shows 1.91:1 (1200×627) and X large cards show 2:1. At 640 px height, a 1.91:1 frame is 1,222 px wide, so ~29 px is cut on each side. Keep all text and the mark inside the **central 1160×560** (≥60 px left/right, ≥40 px top/bottom).
- [ ] Legible as a ~400 px wide thumbnail (Slack, Discord): only the wordmark, "Mobile Intelligence Agent", and one value line of ≤7 words (e.g. "Talk to your app data. On your server."). No paragraph, no small source logos (illegible at that size and they raise the M08 logo-permission question).
- [ ] No agency seal, badge or crest look (C-07), and no reference to any real agency.
- [ ] The same image as `og:image` on getmia.dev (Starlight `head` meta), 1200×630-ish, so all links preview the same way.
- [ ] Check the preview after upload with the LinkedIn Post Inspector (needs login, owner) or any OG debugger.

## 5. Keyword map

Intent: **N** = navigational/tool-seeking, **I** = informational/how-to, **C** = comparison. "README" means a heading or sentence in the root README; "docs" = `docs/`; "site" = getmia.dev page title/description. Evidence column → section 1.7.

| Term | Intent | Evidence | README | docs/ | site |
|---|---|---|---|---|---|
| app store connect mcp (server) | N | autocomplete ×10 variants | In the sources list: "App Store Connect: sales, subscriptions, installs, builds" (one line per source, no repetition) | `docs/connectors/` ASC page intro | Title of `sources/app-store-connect`: "App Store Connect MCP server (self-hosted) — MIA"; description: "Give your AI agent your App Store Connect sales, installs and subscriptions over MCP, from your own server." |
| revenuecat mcp / revenuecat mcp claude | N | autocomplete | Source list line + FAQ "How is this different from the official RevenueCat MCP?" | connector doc | `sources/revenuecat` title "RevenueCat data for your AI agent (MCP)" |
| google ads mcp / apple ads mcp / apple search ads mcp / appsflyer mcp / firebase analytics mcp / admob | N | autocomplete | Source list (grouped: Ads, Revenue, Stores, Analytics, Ad revenue, MMPs; already in README:15-21) | per connector | Same pattern for every `sources/*` page. This is the long tail that matches real queries |
| mcp server for mobile app (development) / best mcp servers for mobile app development | N/C | autocomplete | Tagline area: "One MCP server for your mobile app's ads, revenue, stores and analytics" | — | Home `description` |
| self hosted mcp server (docker) | N | autocomplete | Install heading: "Run it on your own server (Docker)" | `docs/operations/deployment.md` | `install/` title "Install MIA with Docker" |
| talk to your data / talk to your data agent | I | autocomplete; HN 650 stories | **H2: "Talk to your app data"** (owner's own wording, O-02) | — | Home section heading |
| mcp memory server / agent memory | N | autocomplete | **H2: "Your agent remembers"**: notes, run log, Obsidian-compatible export (all real: diagnosis §2) | `docs/mcp/` memory page | `memory/` page title "Project memory for AI agents" |
| duckdb mcp | N | autocomplete | One line in "How it works": "versioned DuckDB + Parquet store" | data dictionary | `reference/data-dictionary` |
| ad spend and revenue in one place / all app revenue in one place | I | dev.to, RevenueCat community, RevStash/RevenueHub pitches | "Why MIA exists": one short paragraph in the developer's words ("ten dashboards, one question") | — | Home "The problem" (already there) |
| how do I track subscription revenue for Apple Search Ads / apple search ads roas / ltv roas | I | Stack Overflow, autocomplete | **Example question** in "What you can ask" (the agent computes; MIA serves the data; U-01) | `docs/product/core-questions.md` | A FAQ entry, not a page; MIA does not publish metric formulas (U-01) |
| how to automate App Store analytics / app store connect analytics api / number of downloads of my iOS app | I | Stack Overflow (13,961 views), autocomplete | Example question ("How many installs did my iOS app get last week, by country?") | — | FAQ |
| why does my app earn less (than median / last month) | I | owner hero question (O-07); autocomplete empty, so use as story, not keyword | Hero caption and first example | demo story doc | Home hero |
| alternative to supermetrics / free alternative to supermetrics | C | autocomplete | "How MIA compares" table row (fair, dated) | `docs/product/market.md` | `compare/` page "MIA vs Supermetrics and other marketing-data MCPs" |
| official MCP servers (Google Ads, GA4, RevenueCat) vs MIA | C | adjacent repos ★1.3k–9.8k | Compare table row: "single source vs joined sources + code + memory" | market.md | `compare/` page |
| mobile analytics / user acquisition / mobile marketing | N | topics | Topics only; at most one natural use in prose | — | Home meta keywords not needed |
| ai agent for app growth | I | brief; autocomplete gives nothing for it | Don't force it; "your agent" wording covers it | — | — |

## 6. README heading and FAQ phrasing suggestions

Rule: each heading answers "would a developer want to read this?" (owner brief item 6). Each heading uses a phrase people actually type, at most once, never stacked.

Proposed H1/H2 order (concepts first, details linked out):
1. `# MIA (Mobile Intelligence Agent)`. The first line under the hero is the entity sentence: "MIA is a self-hosted MCP server that gives your AI agent all your mobile app data, your code and a memory, on your own server."
2. `## Talk to your app data`: 4–6 real questions with a GIF/screenshot (O-02).
3. `## What you can ask`, or merged into 2. Phrase questions the way developers asked them (1.7): "Am I actually making money this week?", "Which campaign's day-7 revenue covers its spend?", "Why did revenue drop after the last release?", "How many installs did the iOS app get last week, by country?"
4. `## Set it up with your agent`: agent-first setup (O-01). Show the real, working flow only (C-01/C-02 must be fixed first).
5. `## Your agent remembers`: memory, run log, Obsidian export.
6. `## One MCP server for every source`: the grouped source list (the long-tail keywords live here naturally).
7. `## Who it is for` / `## Why MIA exists`: short, in developer language.
8. `## How MIA compares`: table vs single-source official MCPs, marketing-data SaaS with MCP, ETL tools, MMP dashboards. Dated, fair, linked to `docs/product/market.md`.
9. `## Your data stays on your server`: no telemetry, approved writes, project isolation (the existing four promises, README:27-30).
10. `## FAQ`
11. `## Install` (short; full guide on the site) · `## Contributing` · `## License`

FAQ in question form (questions people ask, taken from 1.7; answers must be true today):
- "Is there an MCP server for App Store Connect and RevenueCat together?"
- "Can Claude, ChatGPT, Cursor or Codex read my app's ad spend and revenue?"
- "How is MIA different from the official RevenueCat, Google Ads or GA4 MCP servers?" (Answer: those serve one source; MIA keeps all sources, history, code and memory in one place. RevenueCat's own MCP now has charts, so do not claim it lacks analytics.)
- "Does MIA calculate ROAS or LTV?" (No; your agent does, from complete raw data: U-01. This also catches "apple search ads roas" and "ltv roas" queries honestly.)
- "Is MIA a free alternative to Supermetrics?" (Answer with facts: self-hosted, AGPL, mobile sources, no per-seat fee. Supermetrics prices are not verified in this research; do not quote them.)
- "Can I run it with Docker on my own server?"
- "Does my data leave my server?" / "Does MIA have telemetry?"
- "Can the agent change my ad campaigns?" (Only with per-action human approval in the panel: U-02.)
- "Can my agent remember what we found last week?"
- "Is MIA related to other projects called MIA?" (One line: "No. MIA here means Mobile Intelligence Agent, a data layer for mobile apps.") This deals with the collision in plain sight.

## 7. llms.txt outline (getmia.dev/llms.txt; plus llms-full.txt via `starlight-llms-txt`)

```markdown
# MIA (Mobile Intelligence Agent)

> MIA is a self-hosted, open-source (AGPL-3.0) MCP server for mobile app developers. It pulls ad,
> revenue, store, analytics, ad-revenue and attribution data into a versioned DuckDB + Parquet store on
> the developer's own server, links each project to its GitHub repos, keeps a per-project memory for the
> agent, and serves it all to any AI agent over one MCP endpoint. MIA does not compute metrics; the
> agent does. Ad-account changes need per-action human approval. No telemetry.

Not to be confused with other projects named MIA (agent-memory research code, membership-inference
libraries, Mia-Platform). MCP endpoint on a default install: http://127.0.0.1:8790/mcp (bearer token).

## Start
- [Install with Docker](https://getmia.dev/install/): one container, one data folder
- [Connect your agent](https://getmia.dev/connect-agents/): Claude Code, Cursor, Codex, Gemini CLI, claude.ai, ChatGPT
- [Agent-first setup](…): create a project and connect sources over MCP

## Sources
- [App Store Connect](https://getmia.dev/sources/app-store-connect/): sales, subscriptions, installs, builds
- [Google Play](…) · [RevenueCat](…) · [Adapty](…) · [Superwall](…) · [Google Ads](…) · [Meta Ads](…) · [Apple Ads](…) · [TikTok Ads](…) · [GA4 / Firebase](…) · [AdMob](…) · [AppLovin MAX](…) · [AppsFlyer](…) · [Adjust](…) · [Tenjin](…)
  (one line each, stating real-account-verified vs docs-verified, as README:23 does)

## MCP reference
- [Tools](https://getmia.dev/reference/mcp-tools/): every tool, its read/write hint
- [Data dictionary](https://getmia.dev/reference/data-dictionary/): raw, core, hist, link, meta layers
- [Project memory](…): notes, wikilinks, run log, Obsidian import/export

## Trust
- [Privacy and egress](…): no telemetry, per-connector domain allowlist
- [Approved writes](https://getmia.dev/writes/): proposals, guardrails, read-back
- [Secrets](…): envelope encryption, never shown again

## Compare
- [MIA vs single-source MCP servers and marketing-data tools](…)

## Optional
- [FAQ](https://getmia.dev/faq/) · [Changelog](…) · [Contributing a connector](https://getmia.dev/connector-development/) · [GitHub](https://github.com/BubiApps-LTD/mia)
```

Notes: keep it short (llms.txt is an index; `llms-full.txt` holds the full text). Use the plugin's `promote: ['index*', 'install*', 'connect-agents*']`. Serve `.md` copies of pages if the plugin or Starlight supports it (llmstxt.org recommends them). Add a JSON-LD `SoftwareApplication` block (name "MIA (Mobile Intelligence Agent)", `applicationCategory: DeveloperApplication`, `license`, `codeRepository`, `operatingSystem: Linux, macOS, Windows (Docker)`, `offers.price: 0`) inline in Starlight `head`. Google calls it "not required" but good SEO practice. It is inline, so U-05 holds.

## 8. Directory and registry submission checklist

Order matters: the registry feeds Glama (and later PulseMCP), and Glama is required by awesome-mcp-servers.

| # | Step | Requirement | Prerequisite | Automatic? |
|---|---|---|---|---|
| 1 | Repo public, first tagged release, image on `ghcr.io/bubiapps-ltd/mia:<version>` | — | P12 accepted, C-01 | **Owner-only** (going public) |
| 2 | Add `LABEL io.modelcontextprotocol.server.name="io.github.BubiApps-LTD/mia"` to `Dockerfile` (runtime stage, next to line 45) | Must equal `server.json` `name` exactly | 1 | Agent (code change, normal task) |
| 3 | `server.json` in the repo: name, title, description ≤100, `version`, `repository`, `websiteUrl`, `icons`, `packages: [{registryType: "oci", identifier: "ghcr.io/bubiapps-ltd/mia:<ver>", transport: {type: "streamable-http", url: "http://127.0.0.1:8790/mcp"}}]` (plus headers input for the bearer token) | Schema `2025-12-11`; ≤128 KiB; strings ≤4,096 bytes | 2 | Agent drafts; validate with `mcp-publisher` |
| 4 | Publish to the official registry | Org Owner through a GitHub Actions OIDC job (dispatch-only, self-hosted runner per D-16) or a PAT with Members:read; `mcp-publisher login github` **cannot** publish org names today | 1–3 | **Owner-only** the first time (public act + org owner); later automatic from the release job |
| 5 | Glama: add `glama.json` (`maintainers: [<owner GitHub login>]`), then the claim flow | Reproducible Dockerfile build, introspectable `tools/list` | 1; **check** whether introspection works without a token (P16.14 setup token or demo mode). Unknown today | `glama.json`: agent. Claim: **owner** |
| 6 | README "Glama" badge/backlink | Required by awesome-mcp-servers | 5 | Agent |
| 7 | awesome-mcp-servers PR: one line, alphabetical, Glama backlink in the PR body | Category Data Platforms (or Marketing) | 6 | Agent drafts; **owner opens the PR** |
| 8 | awesome-duckdb PR, appended to the bottom of the subgroup, affiliation disclosed | Factual, no promotion | 1 | Agent drafts; owner opens |
| 9 | "Add to Cursor" deeplink and claude.ai custom-connector link in `site/.../connect-agents.md` | Cursor: `cursor://anysphere.cursor-deeplink/mcp/install?name=MIA&config=<base64>`; Claude: needs a public HTTPS URL, so only the "remote access" path | O-01 work | Agent |
| 10 | PulseMCP | Paused; picks up from the registry later | 4 | Automatic (later) |
| 11 | mcp.so | $69 / $99 one-time | 1 | **Owner decision** (payment) |
| 12 | awesome-selfhosted | Release ≥4 months old; **human-written PR** (LLM-generated contributions are banned) | 1 + 4 months | **Owner only** |
| 13 | Claude Connectors Directory | HTTPS remote + OAuth + tool annotations + privacy policy; per-tenant URL only with Verified | A hosted/demo URL MIA does not have | Not now; owner decision |
| 14 | Smithery | Public HTTPS URL | Same | Not now |
| 15 | Docker MCP Catalog | License: "GPL is not" great; AGPL most likely refused | — | Skip unless the owner asks |
| 16 | Cursor directory | **Unknown** (site blocked automated fetch) | 1 | Owner checks by hand |

## 9. What NOT to do (spam signals)

- **No star campaigns, star-for-star, bought stars or automated starring.** GitHub's Acceptable Use Policy bans "rank abuse, such as automated starring or following" and "coordinated inauthentic activity" (docs.github.com/…/github-acceptable-use-policies §4).
- **No advertising in other people's issues or PRs** ("You may not advertise in other Users' Accounts, such as by posting … excessive bulk content in issues", §10). Do not drop MIA links into RevenueCat/ASC/MCP repos' issues.
- **No keyword stuffing.** It scored *below* the unoptimized baseline in the GEO study (Perplexity: ~10% worse), and readers spot it. irinabuht12-oss's description style ("Google Ads MCP server + Meta Ads MCP (Facebook Ads MCP) + …") works for that repo, but it reads as a keyword list; MIA's brief asks for "natural, not spammy". Each source name appears once in the source list, not in every heading.
- **No LLM-written PRs to lists that ban them** (awesome-selfhosted: ban). For every list, the owner opens the PR and discloses the affiliation (awesome-duckdb requires it).
- **No duplicate registry entries** or many near-identical servers (registry moderation; the "ai.trendsmcp/app-store" entries in the registry search show repeated rows, which we should not copy).
- **No claims that the demo cannot reproduce** (owner brief; C-03). Examples: no "finds the bug in your code" promise until the demo story exists, and no "official" wording on source logos (M08).
- **No metric formulas or "MIA computes ROAS" phrasing** to capture ROAS queries (U-01). Write it as "your agent computes ROAS from MIA's raw data".
- **No unrelated trending topics** (`chatgpt`, `claude`, `llm`, `gpt`, `ai`) just to borrow traffic. Same for the ambiguous `adjust`.
- **No paid listings, domain or public posts without the owner** (AGENTS.md prohibitions; brief "explicit approval list").
- **No reference to any real intelligence agency**, seal-like logo or "spy/surveillance" framing (owner brief item 2; C-07). It is also a privacy red flag for a data tool.
- **No inflated badge wall.** Badges that only repeat facts already in the sidebar (license, stars) add noise; keep it to things a developer checks (release, Glama score once it exists, docs).

## 10. Unknowns and open questions

- How GitHub weighs name vs description vs stars in best-match search: undocumented (1.1).
- The 350-character description limit: not in official docs; check in the edit box.
- Whether Glama can introspect MIA without a token (depends on P16.14 / demo mode).
- Cursor directory and mcp.so listing details beyond the submit form; the Cursor docs domain move to docs.grok.com (seen, not investigated).
- Reddit and X phrasing: not collected (access blocked). If the owner wants it, a human can skim r/iOSProgramming, r/androiddev, r/FlutterDev and r/indiehackers for "ad spend", "ROAS", "RevenueCat dashboard". The keyword map stands without it.
- Search volumes: none (no Keyword Planner); autocomplete only proves that a phrase is common.
- Whether awesome-selfhosted would count MIA as "depends on a specific cloud provider": a reviewer decision.
