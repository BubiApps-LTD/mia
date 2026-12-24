// SPDX-License-Identifier: AGPL-3.0-only

import { existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { type Browser, expect, type Page, test } from "@playwright/test";

import { decodePng } from "./png";
import {
  CAMPAIGN_NAME,
  CARD_LINES,
  CLOCK,
  DECISION_LINE,
  MEMORY_PROJECT,
  PROPOSAL_ID,
  readmeApi,
} from "./readme-fixture";

// P25.04 (ADR-0061): the README panel stills, Home, the Approvals card and the Memory page, each in light and
// dark from the same state. The state is the demo's and the recordings' (e2e/readme-fixture.ts: the demo
// projects, REC-4's proposal and approval card, REC-3's decision note), routed on the static build, so both
// themes show exactly the same thing. `pnpm readme-stills` writes them to docs/assets/readme/panel-<name>-
// <theme>.png (media.json entries of kind "screenshot"); a plain run writes to captures/readme (git-ignored).
const OUT =
  process.env["MIA_README_STILLS_DIR"] ||
  join(dirname(fileURLToPath(import.meta.url)), "..", "captures", "readme");
const VIEWPORT = { width: 1280, height: 800 };
const THEMES = ["light", "dark"] as const;
const API = readmeApi();

const SCREENS: { name: string; path: string; ready: (page: Page) => Promise<void> }[] = [
  {
    name: "home",
    path: "/",
    ready: async (page) => {
      await expect(page.getByText(/items? needs? you\./).first()).toBeVisible();
    },
  },
  {
    name: "approvals",
    path: `/actions/${PROPOSAL_ID}`,
    ready: async (page) => {
      // the card REC-4 ends on: the project, the campaign and the status change it asks for
      const project = (CARD_LINES[0] ?? "").split(" · ").pop() ?? "";
      expect(project).not.toBe("");
      await expect(page.getByText(project).first()).toBeVisible();
      await expect(page.getByText(CAMPAIGN_NAME).first()).toBeVisible();
      await expect(page.getByRole("button", { name: /Approve/ }).first()).toBeVisible();
      // P24.54: the demo TikTok change says it never reaches TikTok Ads
      await expect(
        page.getByText("Demo sandbox: nothing is sent to TikTok Ads.").first(),
      ).toBeVisible();
    },
  },
  {
    name: "memory",
    path: `/projects/${MEMORY_PROJECT}/memory?note=decisions`,
    ready: async (page) => {
      await expect(page.getByRole("article", { name: "Decisions" })).toBeVisible();
      await expect(page.getByText(DECISION_LINE).first()).toBeVisible();
    },
  },
];

async function open(browser: Browser, theme: (typeof THEMES)[number], path: string) {
  const context = await browser.newContext({
    viewport: VIEWPORT,
    deviceScaleFactor: 1,
    colorScheme: theme,
    timezoneId: "UTC",
    locale: "en-US",
    reducedMotion: "reduce",
  });
  const page = await context.newPage();
  await page.clock.setFixedTime(CLOCK);
  await page.addInitScript((value) => {
    (
      globalThis as unknown as { localStorage: { setItem: (k: string, v: string) => void } }
    ).localStorage.setItem("mia.theme", value);
  }, theme);
  const unrouted: string[] = [];
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const kind = url.searchParams.get("kind");
    const keyed = kind === null ? undefined : API[`${url.pathname}?kind=${kind}`];
    const body = keyed ?? API[url.pathname];
    if (body === undefined) unrouted.push(url.pathname);
    await route.fulfill({
      status: body === undefined ? 404 : 200,
      contentType: "application/json",
      body: JSON.stringify(body ?? { detail: `not in the readme fixture: ${url.pathname}` }),
    });
  });
  await page.goto(path);
  return { context, page, unrouted };
}

for (const screen of SCREENS) {
  test(`README still ${screen.name}: light and dark from the same state`, async ({ browser }) => {
    const texts: string[] = [];
    const sizes: string[] = [];
    mkdirSync(OUT, { recursive: true });
    for (const theme of THEMES) {
      const { context, page, unrouted } = await open(browser, theme, screen.path);
      await screen.ready(page);
      await page.waitForTimeout(400); // past the 300 ms skeleton delay
      await expect(page.locator("[aria-busy='true']")).toHaveCount(0);
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      expect(unrouted, `${screen.name}: every API call is answered by the fixture`).toEqual([]);
      texts.push(await page.locator("body").innerText());
      const file = join(OUT, `panel-${screen.name}-${theme}.png`);
      const png = await page.screenshot({ path: file });
      const { width, height } = decodePng(png);
      sizes.push(`${String(width)}x${String(height)}`);
      expect(existsSync(file)).toBe(true);
      await context.close();
    }
    // the same state: the same visible text in both themes, and the same frame
    expect(texts[1]).toBe(texts[0]);
    expect(sizes[1]).toBe(sizes[0]);
    expect(sizes[0]).toBe(`${String(VIEWPORT.width)}x${String(VIEWPORT.height)}`);
  });
}
