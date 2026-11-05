// SPDX-License-Identifier: AGPL-3.0-only

import { defineConfig, devices } from "@playwright/test";

// Browsers are not installed by default; run `pnpm exec playwright install chromium` once, then `pnpm e2e`.
//
// Projects:
// - "shell": the static panel build under `vite preview` (no backend).
// - "navigation" (P13.04): the app shell, every page and its navigation, axe in both themes, on the
//   static build with a page.route API fixture, or on the smoke container when MIA_E2E_BASE_URL is set.
// - "contrast" (P13.01): the rendered-contrast check (e2e/contrast-rendered.spec.ts) on the static
//   build, or on the smoke container when MIA_E2E_BASE_URL is set; it sets its own DPR per test.
// - "sources" (P13.07): the SourceCatalog fits one screen and opens one provider form per dialog, with
//   a page.route API fixture, on the static build or the smoke container.
// - "wizard" (P2.11): the setup wizard end to end in demo mode against the real backend. Locally
//   scripts/e2e-server.sh starts it on a fresh data folder; verify:smoke sets MIA_E2E_BASE_URL to the
//   smoke container and runs only this project (`--project wizard`), so no local server starts.
const external = process.env["MIA_E2E_BASE_URL"];
const SHELL_URL = "http://127.0.0.1:4173";
const WIZARD_URL = external ?? "http://127.0.0.1:4174";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env["CI"],
  retries: 0,
  reporter: "list",
  use: { trace: "retain-on-failure" },
  projects: [
    {
      name: "shell",
      testMatch: "shell.spec.ts",
      use: { ...devices["Desktop Chrome"], baseURL: SHELL_URL },
    },
    {
      name: "contrast",
      testMatch: "contrast-rendered.spec.ts",
      use: { baseURL: external ?? SHELL_URL },
    },
    {
      // P13.04: the app shell with a page.route API fixture, on the static build or the smoke container.
      // Full Chromium in new headless mode, so axe judges colour contrast.
      name: "navigation",
      testMatch: "navigation.spec.ts",
      use: { ...devices["Desktop Chrome"], channel: "chromium", baseURL: external ?? SHELL_URL },
    },
    {
      name: "sources",
      testMatch: "sources.spec.ts",
      use: { ...devices["Desktop Chrome"], channel: "chromium", baseURL: external ?? SHELL_URL },
    },
    {
      name: "wizard",
      testMatch: "wizard.spec.ts",
      // The demo load builds the warehouse in the background: allow it minutes, not seconds.
      timeout: 300_000,
      // Full Chromium in new headless mode: axe's colour-contrast rule never returns in the headless shell.
      use: {
        ...devices["Desktop Chrome"],
        channel: "chromium",
        baseURL: WIZARD_URL,
        acceptDownloads: true,
      },
    },
  ],
  webServer:
    external === undefined
      ? [
          {
            command: "pnpm build && pnpm preview --host 127.0.0.1 --port 4173 --strictPort",
            url: SHELL_URL,
            reuseExistingServer: false,
          },
          {
            // Its own build folder, so the two servers never build into the same place at once.
            command:
              "pnpm exec vite build --outDir node_modules/.e2e/dist && bash scripts/e2e-server.sh 4174",
            url: `${WIZARD_URL}/healthz`,
            reuseExistingServer: false,
            timeout: 180_000,
          },
        ]
      : undefined,
});
