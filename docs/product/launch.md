# getmia.dev and launch

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §21.1, §21.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Site

- **Technology:** Astro Starlight; `site/` in the repo; static build. Hosting: Cloudflare Pages or GitHub Pages (M-02).
- **Landing structure:**
  1. Hero section: one sentence + "self-hosted · open source · MCP" badges + install command
  2. Problem: the data is in 10 different dashboards, and the agent cannot see any of them together
  3. How it works: a simplified version of the [§7.1](../architecture/overview.md) diagram
  4. Talk to your agent: a short recording of a real Claude Code session (demo data)
  5. Source logos (17 sources). Brand usage guidelines are followed (M-08).
  6. Security: your data stays with you, approved writes, no telemetry
  7. Installation (3 steps)
  8. GitHub star button
- **Documentation:**
  - Installation (Docker, VPS, macOS, Windows)
  - Remote access (Caddy, Cloudflare Tunnel, Tailscale)
  - Credential guide for each source (an expanded version of the panel guide)
  - Connecting agents (each client)
  - Data dictionary (generated automatically from the catalog)
  - MCP tool reference (generated automatically from the schemas)
  - Write actions and guardrails
  - Backup and upgrade
  - Connector development
  - FAQ: "Why doesn't it compute metrics?"
- **Analytics:** The site may use a cookieless, privacy-friendly counter (e.g. Plausible or Cloudflare Web Analytics). This decision is made in M-02. **It is not product telemetry** (U-05).

## Launch sequence (undated)

1. Pilot acceptance (P11) → repo public (P12)
2. Show HN, r/iOSProgramming, r/androiddev, r/FlutterDev, r/SideProject, Indie Hackers
3. MCP directories: the official MCP registry, Glama, PulseMCP, mcp.so, Smithery (listing only)
4. RevenueCat community, indie developer newsletters
5. A post about BubiApps's own experience: "With MIA, we opened the growth data of 12 apps to a single agent"
