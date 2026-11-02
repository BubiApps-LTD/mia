// SPDX-License-Identifier: AGPL-3.0-only
// getmia.dev (P12.05, docs/product/launch.md): a static Starlight site. No analytics script and no
// third-party embed: the site counter is an owner decision (M-02) and is never product telemetry (U-05).
import { copyFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import starlight from "@astrojs/starlight";
import { defineConfig } from "astro/config";
import starlightLinksValidator from "starlight-links-validator";

const REPO = "https://github.com/BubiApps-LTD/mia";

// https://getmia.download/install.sh is the repository's deploy/install.sh, copied at build time (never edited here).
const installScript = {
  name: "mia-install-script",
  hooks: {
    "astro:build:done": async ({ dir }) => {
      await copyFile(new URL("../deploy/install.sh", import.meta.url), fileURLToPath(new URL("install.sh", dir)));
    },
  },
};

export default defineConfig({
  site: "https://getmia.dev",
  integrations: [
    starlight({
      title: "MIA",
      description:
        "Self-hosted, open source data layer that gives your AI agent all your app growth data through one MCP server.",
      social: [{ icon: "github", label: "GitHub", href: REPO }],
      editLink: { baseUrl: `${REPO}/edit/main/site/` },
      customCss: ["./src/styles/custom.css"],
      plugins: [starlightLinksValidator()],
      sidebar: [
        { label: "Install", items: [{ autogenerate: { directory: "install" } }] },
        { label: "Connect", items: ["connect-agents", "remote-access"] },
        { label: "Sources", collapsed: true, items: [{ autogenerate: { directory: "sources" } }] },
        {
          label: "Reference",
          items: [
            {
              label: "Data dictionary",
              collapsed: true,
              items: [{ autogenerate: { directory: "reference/data-dictionary" } }],
            },
            "reference/mcp-tools",
          ],
        },
        { label: "Operate", items: ["writes", "backup-upgrade"] },
        { label: "Contribute", items: ["connector-development"] },
        { label: "FAQ", items: ["faq"] },
      ],
    }),
    installScript,
  ],
});
