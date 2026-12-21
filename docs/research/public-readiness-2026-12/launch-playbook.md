> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: HN Algolia + HN Firebase APIs (scores, timestamps, top-level comments in HN's ranked order), Wayback Machine snapshots of GitHub repo pages (star counts on dated snapshots), GitHub REST API (current stars, licence), public X post stats via api.fxtwitter.com, Product Hunt MCP (read-only), Reddit rules pages via Wayback snapshots (Jul–Aug 2026), official HN/PH/GitHub/X docs. Raw material is in `raw/launch-playbook/` (git-ignored). Owner item O-08; builds on `diagnosis.md`.

# MIA launch playbook: how comparable tools got their first 1–5k stars (2025–2026)

Posting is owner-only. Everything below is a draft. Nothing was posted, voted on or signed up for.

**Two rules come first.** HN asks for this, and so do the rules of r/androiddev and r/FlutterDev: the posted text must be written by a person.
- dang, 2026-03-28 edit of the Show HN tips: *"Write your text by hand. Don't use an LLM to generate any of it (not even a tiny bit, including to edit or spruce it up)."* (<https://news.ycombinator.com/item?id=22336638>).
- HN guidelines: *"Don't post generated text or AI-edited text."* (<https://news.ycombinator.com/newsguidelines.html>, raw `hn-newsguidelines.html`).

So the drafts in sections 6–7 are **fact skeletons and tone references for the owner to rewrite in his own words**. Posting them as written would break those rules, and readers would notice.

---

## 1. Cases

**Method.**
- Star counts come from Wayback snapshots of the GitHub page, read nearest to each date (raw `wayback-stars.txt`, script `script-wayback-stars.py`).
- On 2026-12-21 GitHub's stargazer-timestamp API returned 404 over REST and an empty list over GraphQL. The OSS Insight API shut down on 2026-12-04 (its own response). Daily star curves could not be measured, so "n/a" means no snapshot existed in that window.
- "Now" is the GitHub API value on 2026-12-21.
- HN comments are the first top-level comments in HN's ranked order (raw `hn-comments-*.json`).

| # | Case (kind) | Launch post: title · date (UTC) · score/comments | Stars before → +1–2 d → +7 d → +30 d · now | Lead asset | What the top comments praised / attacked |
|---|---|---|---|---|---|
| 1 | **Blender MCP** (MCP server, X-led) | X post by the author, "Built an MCP that lets Claude talk directly to Blender…" · Tue 2025-03-11 14:00 · 11,401 likes, 1.94 M views, 412 replies ([x.com/sidahuj/status/1899460492999184534](https://x.com/sidahuj/status/1899460492999184534)). Amplified by a 394k-follower account on 03-14 (598k views, [x.com/minchoi/status/1900379164454101154](https://x.com/minchoi/status/1900379164454101154)). The HN link post got only 54 pts / 1 comment ([item 43357112](https://news.ycombinator.com/item?id=43357112)). | 568 (03-12) → n/a → 7,322 (03-20) → 9,720 (04-10) · **40,313** (now `ahujasid/mcp-for-blender`, GPL-3.0) | **22.7 s 1920×1080 video**: a prompt turning into a 3D scene (raw `x/sidahuj_status_1899460492999184534.json`) | Not HN-driven. Replies (from search snippets, not opened) show people building scenes with it. The lesson is a visible result in under 25 s. |
| 2 | **WhatsApp MCP** (self-hosted MCP over personal data) | "Show HN: WhatsApp MCP Server" · Mon 2025-03-31 09:32 · 229/138 ([item 43532967](https://news.ycombinator.com/item?id=43532967)) | 659 (03-30) → 2,163 (04-01) → 2,898 (04-07) → n/a · **7,114** | README screenshot of a real chat answer (`example-use.png`). Text post explaining "stored locally in SQLite; nothing sent unless your LLM calls a tool". | Attacked: "the 7th or 8th WhatsApp MCP… just wrapping API methods" ([43532967](https://news.ycombinator.com/item?id=43532967)), account-ban risk under the vendor's terms, MCP security risk link. Praised: local storage, privacy story. |
| 3 | **GitMCP** (remote MCP, zero-install) | "Show HN: GitMCP is an automatic MCP server for every GitHub repo" · Thu 2025-04-03 18:28 · 185/60 ([item 43573539](https://news.ycombinator.com/item?id=43573539)) | 0 → 211 (04-05) → 995 (04-12) → 1,907 (05-01) · **8,575** | URL trick: change `github.com` to `gitmcp.io`. Nothing to install. | Top comment: *"The landing page tells me nothing!… How does it work?"* Also "why would we need an MCP server for a repo?" and "a Dockerfile could be helpful to get it running locally". |
| 4 | **Browser MCP** (MCP + extension) | "Show HN: Browser MCP – Automate your browser using Cursor, Claude, VS Code" · Mon 2025-04-07 16:25 · **616/217** ([item 43613194](https://news.ycombinator.com/item?id=43613194)) | n/a → 525 (04-08) → 941 (04-16) → n/a · **7,521** | Landing page with demo | **Top comment is a telemetry warning**: the extension sends telemetry to PostHog/Amplitude and its source is not published. Also: "you need Node.js… this critical detail is not in the setup instructions". Praised: "worked smoothly… less clunky than playwright". |
| 5 | **Rybbit** (self-hosted analytics, AGPL-3.0, Reddit-led) | 4 Reddit posts with one headline, *"I built an open source Google Analytics replacement"*, mainly r/selfhosted and r/SideProject; each reached #1 on hot (maker's own account, [rybbit.com/blog/5k-stars](https://rybbit.com/blog/5k-stars)). Spillover to HN: "Rybbit: Open source Google Analytics replacement", Wed 2025-05-07 17:45, 362/164, posted by HN user samdung; whether that is the maker is unknown ([item 43918620](https://news.ycombinator.com/item?id=43918620)). Product Hunt: 2025-07-01 #2 with 429 pts; 2025-10-19 #1 with 554 pts. | 819 (05-07) → 2,465 (05-08) → 4,355 (05-10) → 5,035 (05-14) → 6,516 (06-06) · **13,513** | **Live demo with no sign-up** (the landing hero is an iframe of the demo), screenshot-heavy README, custom OpenGraph image (maker's post) | Attacked: "the market for GA alternatives is crowded… how does it compare to Plausible?", "tracking is done by IP address" (privacy claim questioned against the code). Maker: own X posts and Discord #showcase "got little attention". |
| 6 | **Pangolin** (self-hosted infra, AGPL dual licence + CLA) | "Show HN: Pangolin – Open source alternative to Cloudflare Tunnels" · Thu 2025-07-10 21:50 · **500/125** ([item 44526015](https://news.ycombinator.com/item?id=44526015)) | 10,723 (07-09) → 12,029 (07-12) → 12,596 (07-18) → 13,653 (08-11) · **24,346** | Text post with use cases, "deployment takes about 5 minutes on a VPS", **a third-party YouTube demo** (Lawrence Systems) | Praised: escaping lock-in, polish, "well documented procedure". Asked: dual AGPL+commercial and how contributors react to the CLA ([44529349](https://news.ycombinator.com/item?id=44529349)), worst case if the tunnel/VPS is compromised. |
| 7 | **Apple Health MCP** ("talk to your own data", DuckDB) | "Show HN: Apple Health MCP Server" · Wed 2025-07-23 17:23 · 199/49 ([item 44661673](https://news.ycombinator.com/item?id=44661673)) | 1 (07-22) → 280 (07-26) → 400 (07-31) → n/a · **583** | Text post ("mostly a thin wrapper around duckdb") and a 21.7 s X video that got only 24 likes and 1,118 views ([x.com/realtron/status/1947710791521591514](https://x.com/realtron/status/1947710791521591514)) | Praised: chatting with your own data. A commenter offered to add it to Claude's directory of local MCP servers. Asked: why a manual CSV export instead of automatic sync. The HN post, not X, brought the stars. |
| 8 | **Ghidra MCP** (110-tool MCP) | "Show HN: Ghidra MCP Server – 110 tools for AI-assisted reverse engineering" · Wed 2026-02-04 06:51 · 298/68 ([item 46882389](https://news.ycombinator.com/item?id=46882389)) | n/a → 655 (02-05) → 752 (02-06) → 1,026 (03-03) · **6,536** (long tail after launch) | Maker's first comment with the backstory and the core idea | Praised: real stories from users. **Attacked: "MCP interfaces with high amounts of tools perform much worse… This also seems to just be vibecoded garbage."** |
| 9 | **ktx** (context layer for data agents; closest analog, YC) | "Show HN: Ktx – Open-source executable context layer for data agents" · Thu 2026-05-28 15:05 · 93/37 ([item 48309986](https://news.ycombinator.com/item?id=48309986)) | n/a → n/a → 864 (06-04) → n/a · **1,660** | Text post, prepackaged demo project and demo database | Asked: "How are you measuring the accuracy?", "how does it compare with graphene / Wren 2.0?", "does setup need Claude specifically?", "it took ~19 minutes for a postgres database with 20 tables". |
| 10 | **Graphene** (data toolkit for coding agents) | "Show HN: Graphene – Data analysis toolkit for your coding agent" · Thu 2026-10-01 21:29 · 32/12 ([item 49927295](https://news.ycombinator.com/item?id=49927295)) | n/a → 184 (10-04) · **223** | Text post | **Top comment: "Change the name"** (collides with GrapheneOS). "How much is it adding for the newest models?" |
| 11 | **Respectlytics** (self-hosted mobile analytics, MIT+AGPL) | "Show HN: Respectlytics – Open-source, privacy-first mobile analytics (MIT+AGPL)" · Sun 2026-02-15 13:14 · 26/2 ([item 47023401](https://news.ycombinator.com/item?id=47023401)) | **42** now | Text post | Almost no discussion. Mobile-dev tooling alone did not pull HN. |
| 12 | **Rejourney** (mobile revenue-leak tool) | "Show HN: Rejourney – Open-source revenue leak prediction for web and mobile apps" · Tue 2026-07-14 11:06 · 34/6 ([item 48904912](https://news.ycombinator.com/item?id=48904912)) | repo not found via API on 2026-12-21 | Video "with cats" | **"The project README reads like a first draft straight out of Claude."** |

**Context threads that set the readers' expectations:**
- "Supabase MCP can leak your entire SQL database", 2025-07-08, **848/470** ([item 44502318](https://news.ycombinator.com/item?id=44502318)). simonw's advice there: read-only by default, and be careful which other MCPs you combine with a data MCP.
- "Show HN: An MCP server for understanding AWS costs", 119/23 ([item 43794120](https://news.ycombinator.com/item?id=43794120)). A reader asked: *"What's the difference between connecting an LLM to the data through Vantage vs directly to the AWS cost and usage APIs?"* MIA will be asked the same question.
- "Show HN: I built my first MCP to manage Google Ads", 2026-09-03, 15/15 ([item 49548962](https://news.ycombinator.com/item?id=49548962)). The best question in that thread: *"How are you handling approval boundaries for campaign changes?"* That question is exactly MIA's U-02.
- "mcp-use": Show HN on 2025-07-31 got 155/74 ([item 44747229](https://news.ycombinator.com/item?id=44747229)). Product Hunt on 2025-08-13 ranked it #2 with 575 pts, but most of the top PH comments are "Congrats on the launch!" (PH MCP `list_comments` on launch 1002629). PH brings badges, not technical feedback.
- "/r/selfhosted limits vibecoded apps", 2026-01-19, 69/23 ([item 46677446](https://news.ycombinator.com/item?id=46677446)).

---

## 2. Lessons

1. **The first 72 hours decide the first month.**
   - Rybbit got +3,536 of its +5,697 thirty-day stars in 3 days, about 62%.
   - WhatsApp MCP got about +1,500 in the first ~45 h. Blender MCP got +6,754 in 8 days.
   - Ghidra MCP and GitMCP kept growing later, but slowly.
   - So the launch channels should land within one 3-day window, not spread over weeks (section 8).
2. **A result you can see in under 25 seconds beats an explanation.** Blender MCP's winning video was 22.7 s: prompt in, finished scene out. Its HN post went nowhere. For MIA the visible result is a question in plain words, the agent's tool calls, and an answer that names a cause and a file. The hero (O-07) must show that, not the architecture.
3. **A small personal X account does not launch anything.** The Apple Health MCP video got 1,118 views while its Show HN brought about 400 stars. Rybbit's maker says his own X posts "got little attention". X works when someone with reach shares it: Blender's second wave came from a 394k-follower account. Treat X as an amplifier after HN or Reddit, not as the first channel.
4. **Try it without signing up, or show a live demo.** Rybbit's maker counts the iframe demo as a key decision. HN's Show HN rules ask for it in so many words: "make it easy for users to try your thing out, ideally without barriers such as signups". GitMCP's zero-install URL trick did the same job. MIA today needs Docker, compose, a master key and a panel wizard before the first answer (diagnosis §1). That is the biggest launch risk.
5. **State plainly what it is and how it works.** GitMCP's top comment was "the landing page tells me nothing". dang: *"Include a clear statement of what your project is or does. If you don't, the discussion will consist of 'I can't tell what this is'."*
6. **Privacy and telemetry claims get audited against the code within hours.** Browser MCP's top comment exposed telemetry. Rybbit's "no cookies" claim was checked against the code. MIA's "no telemetry, egress allowlist" claim must be verifiable in one click: point readers to `egress:test` and the per-source host lists.
7. **Every data or MCP launch now gets the security question.** The Supabase leak thread (848 pts) is the reference readers have in mind. MIA has unusually good answers: no approve tool in MCP, per-action human approval, a read-only `read` token scope, untrusted-text marking, and credentials that never pass through the agent. Lead with them, and say plainly what MIA cannot protect against (section 4).
8. **The "is this vibe-coded" check is real in 2026.** Signs of it:
   - Ghidra MCP: "vibecoded garbage".
   - Rejourney: "README… straight out of Claude".
   - r/selfhosted keeps projects younger than 3 months in a megathread.
   - r/iOSProgramming requires an AI disclosure.
   - r/androiddev removes "content indicative of LLM output".
   - HN bans generated text.

   MIA was built with agents: first commit 2026-10-30, 852 commits, about 2,722 `test_` functions in `backend/tests` (counted with grep on 2026-12-21). Disclose it plainly with the evidence of rigour (tests, gates, invariants). Every word posted must sound like the owner, not like a model.
9. **The comparison question always comes.** "How does it compare to Plausible", "compare with graphene / Wren", "difference vs the AWS API directly". An honest alternatives table in the README (O-03) answers it before it is asked.
10. **Name collisions get raised.** Graphene's top comment was "change the name". The "MIA" trademark and name search is manual item M09 and should be done before launch.
11. **A big tool count is a known objection** (Ghidra's 110 tools). MIA has about 90 tools (`docs/mcp/tools.md`). Measure the `tools/list` size in tokens before launch and state it. If it is large, show how scoped tokens or guides keep context small. *Unknown today:* whether `tools/list` filters by token scope. The scope is enforced at call time (`backend/mia/mcp/server.py:33-38`); listing behaviour was not verified.
12. **Mobile-dev tooling on its own drew little interest on HN.** Respectlytics got 26 pts and Rejourney 34. The posts that worked were about "talk to your own data with an agent" (Apple Health) and "self-hosted alternative to X" (Rybbit, Pangolin). MIA's HN angle should be the agent-plus-your-own-data story; the mobile-specific angle belongs on Reddit and in newsletters. This rests on two weak data points. It is a lean, not a rule.
13. **Timing showed no clear pattern** in this sample. Winners posted on Mon, Wed and Thu, at 06:51, 09:32, 16:25, 17:45, 18:28 and 21:50 UTC. Choose the day so the maker can answer for 6–8 hours and so the Reddit day rules fall inside the 3-day window (section 8). Do not choose it by folklore.

---

## 3. What makes a repo trend on GitHub

- GitHub does not publish the formula. Third-party write-ups agree that the ranking uses recent star gain in the selected window (`since=daily|weekly|monthly`), per language, not total stars ([pagecrawl.io](https://pagecrawl.io/blog/github-trending-repository-star-velocity-alerts), [yuv.ai](https://yuv.ai/blog/github-trending)). Treat any finer claim as unverified.
- **Snapshot of today's bar** (raw `gh-trending-*.html`, fetched Mon 2026-12-21 ~00:15 UTC; "stars today/this week" as GitHub shows them):

  | List | Visible entries | Lowest | Median | Highest |
  |---|---|---|---|---|
  | All languages, daily | 14 | 42 | 511 | 1,369 |
  | Python, daily | 15 | 10 | 325 | 1,240 |
  | Python, weekly | 18 | 138 | 1,507 | 9,491 |
  | TypeScript, daily | 19 | 3 | 51 | 1,369 |

  The regex picked up fewer than the 25 entries GitHub shows, and Monday 00:15 UTC is early in the "day". Read these as rough levels.
- **MIA's GitHub language is Python** (`gh api repos/BubiApps-LTD/mia/languages`: Python 9.9 MB, TypeScript 1.7 MB). So MIA competes on the Python lists. A few hundred stars within 24 h would very likely put it on the Python daily list. About 1.5k in a week would reach the middle of the Python weekly list. Based on the cases above, a good Show HN (150–300 pts) gives roughly 200–1,500 stars in its first 1–2 days.
- Trending is itself a channel. People who watch the trending page and newsletters built on it add a second wave; Blender MCP's README carries Trendshift badges. This is the reason to stack channels inside 3 days.
- Do not buy stars or ask for votes. HN: "Please don't ask friends to upvote or comment". PH: "'Please upvote!' breaks our rules". r/ClaudeAI rule 10 bans vote manipulation.

---

## 4. Objections and the README/FAQ answers that pre-empt them

Every answer must be true today, on the demo data or on a real install. Where it is not yet true, that is marked, with the dependency. Existing FAQ: `site/src/content/docs/faq.md`.

| # | Expected objection (evidence it comes) | Answer for README / FAQ (draft wording; owner edits) | True today? |
|---|---|---|---|
| 1 | **"Why not just use the vendors' own MCP servers?"** (AWS cost thread: "difference vs the API directly"; WhatsApp: "the 8th wrapper") | "Use them too. Each vendor MCP sees one vendor, live, today. MIA keeps history from every source in one SQL store. That lets the agent join Apple Ads spend with RevenueCat trials and Play installs for the same app and day, read the numbers as they stood last Tuesday (`as_of`), see what changed in a restated report, and read the app's code, all through one token scoped to one project." | Yes. `sql_query` has `as_of`, repo tools exist, isolation is U-09 (`docs/mcp/tools.md:15`; diagnosis §2). Vendor MCP list from `docs/product/market.md`; re-check before launch. |
| 2 | **"AGPL? And a CLA, so you can relicense later?"** (Pangolin thread; HN "Rug pulls… CLAs" [45148071](https://news.ycombinator.com/item?id=45148071)) | "AGPL-3.0 only. Running MIA for yourself or your company asks nothing of you. The AGPL matters only if you modify MIA and offer it to others over a network. Contributors sign a CLA, which lets BubiApps also offer MIA under a commercial licence later ([ADR-0017](../../architecture/adr/0017-agpl-plus-cla.md)). Code released under the AGPL stays AGPL." | Yes, it matches ADR-0017. Do not promise "never relicense" unless the owner decides it. |
| 3 | **"It doesn't compute metrics? Then what does it do?"** | Keep the existing FAQ answer. Add one concrete line: "Ask for day-7 ROAS by campaign. Your agent writes the SQL and shows it to you, so the definition is visible and yours, not hidden in a dashboard. Values a source computed itself (an MMP's LTV) are kept and marked `vendor_computed`." | Yes (faq.md:6-14, U-01). |
| 4 | **"Giving an agent access to my ad accounts is insane."** (Supabase thread 848 pts; Google Ads MCP thread: "approval boundaries?") | "Your agent cannot change anything by itself. MCP has no approve or execute tool. The agent can only propose, and you approve each change on MIA's page, within guardrails. The master switch is off by default, and MIA re-reads the account after the change. Tokens are read-only unless you add a scope. Credentials are entered on MIA's own page and never pass through the agent. Text from sources (campaign names, reviews, repo files) is marked as untrusted data. **What MIA cannot stop:** if your agent also has a tool that sends data out (web fetch, email), data it read from MIA can leave through that tool. Combine MCPs carefully." | Yes (U-02, S-05, scopes `docs/mcp/server.md:32-39`, `docs/security/threat-model.md:7-10`). The per-action approval link over MCP waits on M31. |
| 5 | **"Why DuckDB?"** (DuckDB has a warm HN audience: Duck-UI thread "the single-most impressive piece of software I've used") | "One file, no database server, one container. Raw pulls are kept as write-once Parquet, and the DuckDB file can be rebuilt from them at any time, so a bad model never loses data. Columnar SQL fits 'last 90 days by country and campaign', and agents already write DuckDB SQL well. Agent SQL runs in a sandboxed worker, never in the writer." | Yes (ADR-0003, U-04, T-01). The "agents write it well" part is a belief, not a measurement; drop it or soften it. |
| 6 | **"90 tools will flood my context."** (Ghidra thread) | State the measured `tools/list` size in tokens and how to keep it small. | **Unknown.** Not measured. Action: measure before launch. |
| 7 | **"Vibe-coded?" / "README written by Claude."** (Ghidra, Rejourney, r/selfhosted, r/androiddev rule 5) | One honest line in the README or CONTRIBUTING: built with heavy agent assistance under human review, ~2.7k tests, invariant gates (`gate verify:batch`). Write the README by hand, or edit it hard, so it does not read like a model. | Facts are true (counts as of 2026-12-21). The tone is a writing task. |
| 8 | **"Self-hosted means I need a server."** | "Runs on your laptop too: 2 vCPU, 2 GB RAM, Docker. On a server it listens on 127.0.0.1 only; reach it over SSH, Tailscale or HTTPS." | Yes (README install section). |
| 9 | **"Does it phone home?"** (Browser MCP top comment) | "No telemetry. The only outbound calls are to the API hosts of the sources you connect, listed per source and enforced by a test (`egress:test`). The optional update check is off unless you turn it on." | Yes (U-05, faq.md:20-22, `docs/development/commands.md:26`). |
| 10 | **"Is sending my store/ads data to an LLM allowed by the platforms' terms?"** (WhatsApp thread on vendor terms) | No answer yet. Legal review M12 is open. | **Open (M12).** Do not claim compliance. |
| 11 | **"Name collides with X."** (Graphene) | n/a | **Open (M09).** |
| 12 | **"How long does setup take?"** (ktx: "~19 minutes") | Measure the time from zero to the first demo answer and state it. | **Unknown.** M20 fresh-install run is open; P17.32 scenario not done. |
| 13 | **"Show me it actually finds something."** | The hero question (O-07) on demo data. | **Not true today.** The demo has no planted story, no GA4, no repo, no versions (C-03). It must be built before any post shows it. |

---

## 5. Launch assets and per-channel specs

| Asset | Spec | Where it is used | Source of the spec |
|---|---|---|---|
| **README hero, animated** (O-07) | SVG with CSS/SMIL only, no script or external refs, shown through `<img>`, a light and a dark version via `<picture>`. Width ~1280 at 2x. Keep it small (the existing `demo-session.svg` is under 48 KB). Static frame under reduced motion. | GitHub README, site | Project brand rules (`docs/product/launch.md`); GitHub renders SVG via `<img>` (render helper in the brief) |
| **15 s loop** | MP4 H.264, 1280×720 (16:9), 30 fps, no audio needed. Keep under 10 MB for a GitHub attachment; the free-plan video limit is 10 MB, paid plans 100 MB, and the BubiApps-LTD plan is unknown. GIF fallback ≤ 10 MB for GitHub and ≤ 15 MB for X chunked upload (≤ 5 MB simple), ≤ 1280×1080, ≤ 350 frames. | README "see it work" block, X post 1, Reddit image or video post | [GitHub attachments](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/attaching-files); [X media best practices](https://docs.x.com/x-api/media/quickstart/best-practices) |
| **20–30 s hero video for X** | One continuous result: question typed → tool calls → answer naming the cause. Blender's 22.7 s 1920×1080 cut is the reference length. X API: 0.5 s–20 min for default accounts, 512 MB, ≤ 1280×1024 via API (1280×720 recommended), ≤ 60 fps, H.264 High + AAC LC, YUV 4:2:0. The web upload took 1920×1080 in the Blender case. The X help center page returned 403; third-party pages cite 140 s for free accounts, so stay under 2:20. | X post 1, PH gallery | docs.x.com (above); raw `x/*.json` |
| **60–90 s demo video** | 1920×1080 master, captions burned in (no voice needed), 16:9. Chapters: install (sped up, honest time on screen) → connect agent → 2 everyday questions → hero question → approval page. Host on YouTube for PH and the site; upload natively to X (≤ 2:20). Reddit native video: third-party sources cite 15 min / 1 GB (Reddit help center not reachable; unverified). | Site, PH, X thread, YouTube | As above |
| **Social preview** | 1280×640 PNG, < 1 MB (minimum 640×320) | GitHub repo settings → shown on X, Slack, HN-linked previews | [GitHub docs](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/customizing-your-repositorys-social-media-preview) |
| **Thread stills (4)** | 1280×720 or 1080×1080 PNG. (a) a question with its answer and the cause, (b) all sources → one MCP, (c) the per-action approval page, (d) a memory note with backlinks. | X thread, Reddit gallery, PH gallery | X recommended ratios (above) |
| **Product Hunt kit** | Thumbnail 240×240 JPG/PNG/GIF ≤ 2 MB (animated GIF plays on hover). Gallery: at least 1, 3 or more recommended, 1270×760. Name ≤ 40 chars, tagline ≤ 60, description ≤ 500, maker comment ≤ 5,000 ("like a person, not a press release"). Launch day starts at midnight PT. Never ask for upvotes. | PH | [PH help: build your product page](https://help.producthunt.com/en/articles/17834537-4-build-your-product-page) |
| **HN** | Text only, no media. Title + URL (the repo) + text. Tag `[video]` if the link itself is a video. | HN | [newsguidelines](https://news.ycombinator.com/newsguidelines.html) |
| **No-install demo** (strongly advised) | (a) The recorded real session SVG (`site/public/recordings/demo-session.svg` exists), **and/or** (b) a hosted read-only demo with synthetic data only: panel view plus a public demo MCP URL with a read-only demo token. (b) needs hosting and a domain (owner: M02) and its own security review. | README, HN text, site | Rybbit and GitMCP lesson; HN Show HN rules |

All provider logos in these assets wait on M08. No real ad account, customer figure or credential may appear in any asset (AGENTS.md prohibitions).

---

## 6. Show HN: titles and first comment

### Title rules
- Start with "Show HN:".
- No uppercase or exclamation marks, no "AI-powered", no adjectives.
- Keep it under about 80 characters. This is the commonly cited HN form limit, not verified this round. Lengths below are counted.
- Do not use the expansion "Mobile Intelligence Agent" in the title; it reads like branding.
- Never use the name or initials of any real intelligence agency anywhere.
- Post from the owner's personal account, not a "mia"/company handle (dang's tips).

### 5 draft titles
1. `Show HN: MIA – Self-hosted MCP server for your app's ads, revenue and store data` (80)
2. `Show HN: MIA – App Store, Play, RevenueCat and ad data in one MCP, self-hosted` (78)
3. `Show HN: MIA – A DuckDB + Parquet store of your mobile app data for AI agents` (77)
4. `Show HN: MIA – Your app's growth data and code, readable by Claude or Codex` (75)
5. `Show HN: MIA – Ask your agent why your app earns less, from your own server` (75). Use only once C-03 (planted demo story) is done and reproducible.

Recommendation: **#2** for HN (concrete nouns HN readers recognise, honest scope). Keep #5's question form for X and the README hero, where the video can prove it.

### First comment: fact skeleton (the owner writes the sentences himself)
Order follows dang's tips: what it is → backstory → what is different → how to try it → limits → a question.
1. **What it is**, in one sentence: a self-hosted service that pulls ad, store, revenue, analytics and MMP data into DuckDB + Parquet on your machine and serves it, together with your app's GitHub repo and a per-project memory, to any agent over one MCP server.
2. **Backstory, personal:** BubiApps runs about 12 apps. The owner's real routine was opening N dashboards to answer one question. Give one real example question, with no real figures.
3. **What is different (3 points max):** history and restatements (`as_of`), cross-source joins per project, the code next to the data. MIA computes no metrics; the agent writes the SQL and you can read it.
4. **Safety model, briefly:** read-only by default; ad changes only by proposal plus per-action human approval; credentials never pass through the agent; no telemetry, egress allowlist.
5. **How to try it in N minutes without any account:** the one command plus the demo data, or the hosted demo if it exists. Give an honest time.
6. **Limits, honestly:** which connectors are verified on real accounts and which only against the docs (README list); AGPL + CLA in one line; built with heavy agent assistance, with N tests.
7. **One question for HN**, e.g. which source you would connect first, or whether the per-action approval model is enough.
8. Links to related earlier HN threads, if any (dang: "readers like those").

### Reference draft (tone only: do not post this text; HN forbids generated text)
> I run a small studio with about a dozen mobile apps. Every growth question meant opening App Store Connect, Play Console, RevenueCat, two ad dashboards and Firebase, then copying numbers into a sheet. MIA is my attempt to stop doing that. It pulls those sources into DuckDB + Parquet on my own server, keeps the history (including when a source restates a day), links each app to its GitHub repo, and exposes all of it to whatever agent I use through one MCP server.
>
> It deliberately computes no metrics. The agent writes SQL against the raw tables, and I can see the query. It can propose ad changes, but there is no approve tool on the MCP side: each change waits for me on MIA's own page. Tokens are read-only unless I add scopes, credentials are typed on MIA's page and never go through the agent, and there is no telemetry.
>
> You can try it with synthetic demo data and no accounts: [command]. About [N] minutes on my machine.
>
> Caveats: [n] connectors are tested on real accounts, the rest only against the docs. It's AGPL-3.0 with a CLA. I built it with a lot of help from coding agents; there are ~2.7k tests and a set of invariant checks in CI, but I'd love more eyes on the sandbox and the approval flow.
>
> What would you connect first, and is per-action approval the right line for ad changes?

---

## 7. Draft posts: 3 subreddits and an X thread

### Subreddit rules (from Wayback snapshots of `old.reddit.com/r/<sub>/about/rules`, Jul–Aug 2026; re-check on launch day)

| Subreddit | Self-promotion and format rules (quoted or paraphrased) | Fit for MIA | Raw |
|---|---|---|---|
| r/selfhosted | Rule 2: promoted apps "must be production ready and have docs". **Rule 6: projects younger than 3 months (from first public presence) only in the current "New Project Megathread".** Rule 5: dashboards/tools allowed on Wednesdays with flair. Since 2026-01 mods also restrict AI-assisted/vibe-coded projects ([HN 46677446](https://news.ycombinator.com/item?id=46677446), linking the mod announcement `r/selfhosted/comments/1qfp2t0`). | Good audience, but **for the first ~3 months after going public, only the megathread** (MIA's first public presence will be launch day). | `reddit/rules-selfhosted.html.txt` |
| r/iOSProgramming | Rule 4: self-promotion "to some extent", no blatant ads. **Rule 7: post your app only on Saturday, one app per year**, with previous activity. App Saturday posts need three sections: tech stack, a development challenge and how you solved it, and **AI disclosure** (Self-built / AI-assisted / Mostly or fully AI-generated). | OK as a Saturday post in that format. | `reddit/rules-iOSProgramming.html.txt`, `reddit/ios-app-saturday.html.txt` |
| r/androiddev | **Rule 2: no app promotion.** Rule 5: "Content indicative of LLM output… will be removed." | **Do not post a launch.** At most a later, genuinely technical article (e.g. Play reporting API quirks) written by hand. | `reddit/rules-androiddev.html.txt` |
| r/FlutterDev | Rule 1: must be directly related to Flutter. Rule 8: no AI-generated articles. Rule 9: no app ads unless you share source or specific insights. | **Off-topic** (MIA is not a Flutter project). Skip. | `reddit/rules-FlutterDev.html.txt` |
| r/SideProject | Rules page was empty in the snapshot. Sidebar format: "[Project name] - [Short description]". A pinned mod announcement asks people to "Share your ***Not-AI*** projects". | Weak fit (MIA is a dev tool, not a side project), but Rybbit's best spillover came from here. Optional. | `reddit/sideproject-front.html.txt` |
| r/mcp | No waitlists. **No AI-generated slop** ("usually disguised as sensational topics like MCP security" → ban). Self-promotion allowed **with disclosure**. Use the **Showcase** tag. | **Best fit.** | `reddit/rules-mcp.html.txt` |
| r/ClaudeAI | Rule 7: say it was built with or for Claude **by you**, what was built, how Claude helped, **free to try and say so**, minimal promotional language, no referral links; **OP karma > 50**. Use flair. | Good fit if the owner's account has the karma. | `reddit/rules-ClaudeAI.html.txt` |

### Draft A: r/mcp (Showcase flair). Rewrite in the owner's voice.
**Title:** `MIA: a self-hosted MCP server over your mobile app's ads, store and revenue data (I built it)`

> Disclosure: I'm the author. Free and open source (AGPL), no hosted version, nothing to sign up for.
>
> MIA pulls App Store Connect, Google Play, RevenueCat, GA4 and ad platforms (Apple, Google, Meta, TikTok) into DuckDB + Parquet on your own machine and serves it over one MCP server, together with read access to the app's GitHub repo and a per-project memory the agent can write notes into.
>
> MCP-specific bits that might interest this sub:
> - scoped bearer tokens (`read` by default; `sync`, `propose`, `memory` … are opt-in), OAuth for claude.ai/ChatGPT over HTTPS
> - credentials go through a single-use page via URL elicitation, never through the agent
> - no approve/execute tool exists: the agent can only propose ad changes, and a human approves each one
> - every result carries provenance; source free text is served as untrusted data
> - [tools/list size: N tokens — measure first]
>
> Demo data works without any account: [command]. Feedback on the tool surface is very welcome.

### Draft B: r/iOSProgramming (Saturday only, App Saturday format)
**Title:** `I built a self-hosted MCP server so my coding agent can read App Store Connect, RevenueCat and ad data next to my code`

> **Tech stack:** Python (FastAPI, DuckDB, Parquet, SQLite), React + Vite panel, one Docker container. Connectors for App Store Connect, Apple Ads, RevenueCat, Google Play, GA4, ad networks.
>
> **Development challenge:** [the owner picks ONE real one and writes it himself, e.g. App Store Connect analytics reports arrive late and get restated, so MIA keeps every pull write-once and the agent can query "as it was on date X"; or how Apple Ads attribution joins to RevenueCat events without guessing (only source-reported keys).]
>
> **AI disclosure:** AI-assisted. Written with coding agents under my review; [n] tests and invariant checks.
>
> Free, AGPL, self-hosted, demo data without an account: [link].

### Draft C: r/selfhosted (New Project Megathread comment while MIA is younger than 3 months)
> **MIA**: self-hosted data layer for mobile app developers. Pulls App Store Connect, Google Play, RevenueCat, GA4 and ad platforms into DuckDB + Parquet on your box, and lets any MCP-capable agent (Claude, Codex, Cursor…) query it. One container, one volume, binds to 127.0.0.1, no telemetry (outbound calls only to the source APIs, enforced by a test). Ad changes need per-action approval in the panel. AGPL-3.0. Docs: [link]. Demo data with no accounts: [command].
> AI involvement: built with coding agents under review; [n] tests. Happy to answer install questions.

After the 3-month window, a full post in the same plain style, with screenshots, on a weekday (rules re-checked first).

### X thread outline (owner's account; video first)
1. **Post 1:** the 20–30 s video (question → tool calls → answer with the cause), with one plain line: "I gave my coding agent my app's App Store, RevenueCat and ad data, plus the repo. On my own server." Put the link in a reply, not in post 1. (The link-in-reply habit is a common X practice, not verified as an algorithm rule.)
2. The problem: N dashboards for one question (still image (b)).
3. How it works: sources → MIA (DuckDB + Parquet, history) → one MCP → any agent.
4. It does not compute metrics: the agent writes the SQL and you can read it (screenshot of a real query).
5. Safety: no approve tool in MCP; per-action approval page (still image (c)).
6. Memory: the agent keeps project notes; Obsidian-compatible export (still image (d)).
7. Try it: one command, demo data, no account; repo link; AGPL.
8. Ask: which source should be next?

Tag nobody for reach. If a larger account shares it on its own, that is the Blender pattern.

---

## 8. Sequencing: what must be true before each step

| Step | Must be true first (gate) | Owner items / tasks |
|---|---|---|
| **0. Go public** | History scanned and purged (M07); provider marks cleared or swapped (M08); name search (M09); CLA bot (M13); isolated runner (M14); conduct contact (M18). | M07, M08, M09, M13, M14, M18 |
| **1. Launch-ready product** (before any post) | (a) **Published, signed image** and a one-command start (M19; diagnosis C-01). (b) **Agent-first first run**: setup token or equivalent so the first MCP token does not need the panel (M33 → P16.14, P17.21). (c) Credential link works on the default 127.0.0.1 install (C-02). (d) **Planted demo story** that reproduces the hero question end to end (C-03), including a demo repo, GA4 and versions. (e) Fresh-install run by a new person, timed (M20/P12.09). (f) `tools/list` token size measured. (g) Login hint bug fixed (C-06). | M19, M33, M20; C-01…C-06 |
| **2. Assets ready** | Hero SVG, 15 s loop, 20–30 s X video, 60–90 s demo, social preview, 4 stills, README with alternatives table and the section 4 FAQ answers. All recorded on demo data. | O-02, O-03, O-06, O-07 |
| **3. Quiet week** | Repo public with no announcement. Listings in MCP directories (official MCP registry, Glama, PulseMCP, mcp.so, Smithery, per `docs/product/launch.md`; current submission rules not re-verified). 3–5 outside developers install from the README (no booster comments later). Fix what they hit. | — |
| **4. Day 1 (Thu)** | Owner free for 6–8 h to answer. Show HN posted from the personal account, text written by hand. | Owner |
| **5. Day 1–2** | X thread with video (after HN, so replies can point to the HN thread or repo). r/mcp Showcase post (any day). | Owner |
| **6. Day 2–3 (Sat)** | r/iOSProgramming App Saturday post. r/selfhosted megathread comment. r/ClaudeAI if karma > 50. | Owner |
| **7. Week 2–4** | Product Hunt, for the badge and reach; little technical feedback expected (mcp-use pattern). Needs a scheduled launch day and the gallery. RevenueCat community and indie newsletters. The "12 apps on one agent" post (`docs/product/launch.md`), with no real figures unless the owner chooses to share them. | Owner |
| **8. Month 3+** | Full r/selfhosted post once out of the 3-month window. A second Show HN only for a major change (dang: once or twice a year at most, linking the first). | Owner |

**Why Thursday:** it puts Saturday (r/iOSProgramming) inside the 3-day window (lesson 1). The HN data gives no better reason to choose any particular day (lesson 13).

---

## 9. First 10 minutes for a visitor from HN

| Minute | The visitor needs | Status today (diagnosis) |
|---|---|---|
| 0:00–0:20 | Above the fold: one plain sentence of what it is, the animated hero showing a question → cause, and a "Try it with demo data (no account)" command. | ✗ README has a logo, tagline and install SVG; no hero or value story (diagnosis §3). |
| 0:20–1:00 | A 15 s loop or a screenshot of a real agent answer on demo data; a list of supported sources and agents. | ✗ No such visual; ✓ source list exists. |
| 1:00–2:00 | Why trust it: no telemetry (with the test), per-action approval, read-only by default, AGPL. A short "what it does not do" line. | ✓ Facts exist; the README states four promises (partly). |
| 2:00–4:00 | **One command** that starts it with demo data. No master-key file, no `chown`, no build from source. | ✗ Compose + key + chown + build from source; no published image (C-01). The master key is auto-generated when missing (`backend/mia/vault/master.py:5-6,123-124`), so the manual key step could go. |
| 4:00–6:00 | Connect the agent **without** opening the panel first, or with one printed token or setup link. | ✗ First token needs the panel or a host shell (diagnosis §1; M33). |
| 6:00–8:00 | Ask 2–3 suggested everyday questions that work on demo data (installs by country, trial → paid, spend vs revenue last 30 days). | Partial: demo data exists; question list not in the README. |
| 8:00–10:00 | The hero question reproduces: the agent joins revenue + analytics + code and names a cause. | ✗ No planted story, GA4, repo or versions in demo (C-03). |
| Any time | Nothing to sign up for. Nothing loads from third-party hosts. Honest time-to-first-answer stated. | ✓ No sign-up / ✓ U-05; time unknown (M20). |

**Alternative for visitors who will not run Docker:** the recorded real session (`site/public/recordings/demo-session.svg`). Optionally a hosted read-only demo (owner decision: hosting/domain M02, plus its own security review).

---

## 10. Unknowns and limits of this research
- Daily star curves are unavailable: the GitHub stargazer API returned 404 and OSS Insight is closed. Wayback snapshots give dated points only, with gaps (n/a).
- Reddit upvote counts for Rybbit's posts were not verified. Reddit blocked direct fetches (HTTP 403). Third-party figures (~1,800 upvotes) conflict with others.
- The X help center (403) and the Reddit help center (not reachable) were not read. Limits come from docs.x.com and third-party pages, as marked.
- Subreddit rules are as of the Jul–Aug 2026 snapshots. Re-check on the day.
- The HN title length limit and the posting-time effect were not verified.
- Whether MIA's `tools/list` is filtered by token scope, its size in tokens, and the real time-to-first-answer are not known.

## Sources (primary first)
- HN API: `https://hn.algolia.com/api/v1/search`, `https://hacker-news.firebaseio.com/v0/item/<id>.json`; items listed in section 1. Raw: `raw/launch-playbook/hn-comments-{a,b,c,d}.json`.
- HN rules: <https://news.ycombinator.com/showhn.html>, <https://news.ycombinator.com/newsguidelines.html>, <https://news.ycombinator.com/newsfaq.html>, dang's tips <https://news.ycombinator.com/item?id=22336638>. Raw: `hn-*.html`.
- Wayback snapshots: `https://web.archive.org/web/<ts>id_/https://github.com/<repo>`. Results in `raw/launch-playbook/wayback-stars.txt`.
- GitHub API (`gh api repos/<repo>`), 2026-12-21. Trending pages raw `gh-trending-*.html`.
- X posts via `https://api.fxtwitter.com/<user>/status/<id>`. Raw `x/*.json`.
- Rybbit maker post <https://rybbit.com/blog/5k-stars>; Indie Hackers copy <https://www.indiehackers.com/post/how-rybbit-reached-5k-github-stars-in-9-days-OYYoRYin6Ee1elj2XLXR>.
- Product Hunt MCP (search_products, list_comments; read-only); PH help <https://help.producthunt.com/en/articles/17834537-4-build-your-product-page>.
- Reddit rules via Wayback: `raw/launch-playbook/reddit/*.txt`.
- GitHub docs: social preview, attachments (links in section 5). X API media best practices <https://docs.x.com/x-api/media/quickstart/best-practices>.
- Trending mechanics (secondary): <https://pagecrawl.io/blog/github-trending-repository-star-velocity-alerts>, <https://yuv.ai/blog/github-trending>.
- Repo facts: `diagnosis.md`, `docs/product/launch.md`, `docs/product/market.md`, `site/src/content/docs/faq.md`, `docs/architecture/adr/0017-agpl-plus-cla.md`, `docs/architecture/adr/0003-duckdb-parquet-sqlite-storage.md`, `docs/mcp/server.md`, `docs/security/threat-model.md`, `TODO.md` (M-items), `git log` / `grep` counts on 2026-12-21.
