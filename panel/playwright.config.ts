// SPDX-License-Identifier: AGPL-3.0-only

import { defineConfig, devices, type PlaywrightTestConfig } from "@playwright/test";

// Browsers are not installed by default; run `pnpm exec playwright install chromium` once, then `pnpm e2e`.
//
// Projects:
// - "shell": the static panel build under `vite preview` (no backend).
// - "navigation" (P13.04): the app shell, every page and its navigation, axe in both themes, on the
//   static build with a page.route API fixture, or on the smoke container when MIA_E2E_BASE_URL is set.
// - "brand" (P23.01): the nameplate files as rendered pixels (e2e/brand.spec.ts), no server needed.
// - "contrast" (P13.01): the rendered-contrast check (e2e/contrast-rendered.spec.ts) on the static
//   build, or on the smoke container when MIA_E2E_BASE_URL is set; it sets its own DPR per test.
// - "sources" (P13.07): the SourceCatalog fits one screen and opens one provider form per dialog, with
//   a page.route API fixture, on the static build or the smoke container.
// - "data-explorer" (P20.05): the Data page at 1440x900 fits in two screens on every tab, keeps the
//   sidebar's width and passes axe, with a demo-sized page.route API fixture.
// - "human-pages" (P24.07): the single-use pages an agent sends the human to (credential entry, review,
//   confirm, admin setup) in every state at 390x844 and 320x640, both themes: no sideways scroll, the
//   "M.I.A" lockup and the way back visible, axe clean; a page.route fixture on the static build.
// - "readme" (P25.04): the README panel stills in light and dark from the same routed state, on the static
//   build; `pnpm readme-stills` writes them to docs/assets/readme/, a plain run to captures/readme.
// - "wizard" (P2.11): the setup wizard end to end in demo mode against the real backend. Locally
//   scripts/e2e-server.sh starts it on a fresh data folder; verify:smoke sets MIA_E2E_BASE_URL to the
//   smoke container and runs only this project (`--project wizard`), so no local server starts.
// - "capture" (P13.15): the screen capture harness (e2e/capture.spec.ts). Not in the default run: it
//   exists only with MIA_CAPTURE=1 (`pnpm capture`), and then it is the only project and its fresh
//   instance (scripts/e2e-server.sh on port 4175, its own build folder) the only server; P13.24 adds a
//   second fresh instance on port 4176 (its own build folder too) for the demo path. P20.01: it also runs
//   e2e/capture-offline.spec.ts (the RevenueCat connect step makes no real API call) on a third fresh
//   instance on port 4177, served from the 4175 build once that one is up (the servers start in order),
//   so the walk's own instance keeps its unfinished setup. P20 review r2: Playwright starts all three
//   servers whatever spec is selected, so every one runs "offline" (no scheduler): no built-in ECB pull, no
//   pull of a connection the walk saves, no update check; the backend makes no outbound call (U-05).
const external = process.env["MIA_E2E_BASE_URL"];
const capture = process.env["MIA_CAPTURE"] === "1";
const SHELL_URL = "http://127.0.0.1:4173";
const WIZARD_URL = external ?? "http://127.0.0.1:4174";
const CAPTURE_URL = "http://127.0.0.1:4175";
const CAPTURE_DEMO_URL = "http://127.0.0.1:4176";
const CAPTURE_OFFLINE_URL = "http://127.0.0.1:4177";

type Run = Pick<PlaywrightTestConfig, "projects" | "webServer">;

const DEFAULT_RUN: Run = {
  projects: [
    {
      name: "shell",
      testMatch: "shell.spec.ts",
      use: { ...devices["Desktop Chrome"], baseURL: SHELL_URL },
    },
    {
      // P23.01: the nameplate files from docs/assets/brand as rendered pixels (16 px favicon, 20 px plate,
      // white edge, circular avatar crop); it draws them itself at DPR 1 and needs no server.
      name: "brand",
      testMatch: "brand.spec.ts",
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
      // P20.05: the Data page fits in two screens at 1440x900 on every tab, with a page.route fixture
      name: "data-explorer",
      testMatch: "data-explorer.spec.ts",
      use: { ...devices["Desktop Chrome"], channel: "chromium", baseURL: external ?? SHELL_URL },
    },
    {
      name: "human-pages",
      testMatch: "human-pages.spec.ts",
      use: { ...devices["Desktop Chrome"], channel: "chromium", baseURL: external ?? SHELL_URL },
    },
    {
      // P25.04: the README panel stills (Home, the Approvals card, Memory) in both themes from one state, on
      // the static build with the demo-and-recordings fixture (e2e/readme-fixture.ts); `pnpm readme-stills`
      // writes them to docs/assets/readme/
      name: "readme",
      testMatch: "readme.spec.ts",
      use: { ...devices["Desktop Chrome"], channel: "chromium", baseURL: SHELL_URL },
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
};

const CAPTURE_RUN: Run = {
  projects: [
    {
      name: "capture",
      testMatch: ["capture.spec.ts", "capture-offline.spec.ts"],
      // per test: the walk, and the demo path with its real demo load
      timeout: 600_000,
      // 1440x900 CSS pixels at DPR 1, never scaled into a smaller frame
      // (docs/research/panel-ux-2026-11/followup/rendered-contrast.md).
      use: {
        ...devices["Desktop Chrome"],
        channel: "chromium",
        baseURL: CAPTURE_URL,
        viewport: { width: 1440, height: 900 },
        deviceScaleFactor: 1,
        acceptDownloads: true,
        // a step that is missing fails in seconds, not at the end of the 10-minute test
        actionTimeout: 30_000,
      },
    },
  ],
  webServer: [
    {
      // a fresh data folder and key on every run, and a build folder of its own; "offline": no scheduler
      command:
        "vite build --outDir node_modules/.e2e/capture-dist && bash scripts/e2e-server.sh 4175 node_modules/.e2e/capture-dist offline",
      url: `${CAPTURE_URL}/healthz`,
      reuseExistingServer: false,
      timeout: 180_000,
    },
    {
      // the demo path (P13.24) on a second fresh instance, so the setup can choose demo data; the demo
      // load runs on the loader's own thread, not the scheduler, so "offline" keeps it
      command:
        "vite build --outDir node_modules/.e2e/capture-demo-dist && bash scripts/e2e-server.sh 4176 node_modules/.e2e/capture-demo-dist offline",
      url: `${CAPTURE_DEMO_URL}/healthz`,
      reuseExistingServer: false,
      timeout: 180_000,
    },
    {
      // P20.01: the offline check of the connect step on a third fresh instance, served from the 4175
      // build (built by the first server, which is up before this one starts); "offline" runs no scheduler,
      // so the backend pulls nothing either (no built-in ECB, no pull of the saved RevenueCat connection)
      command: "bash scripts/e2e-server.sh 4177 node_modules/.e2e/capture-dist offline",
      url: `${CAPTURE_OFFLINE_URL}/healthz`,
      reuseExistingServer: false,
      timeout: 180_000,
    },
  ],
};

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env["CI"],
  retries: 0,
  reporter: "list",
  use: { trace: "retain-on-failure" },
  ...(capture ? CAPTURE_RUN : DEFAULT_RUN),
});
