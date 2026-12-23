// SPDX-License-Identifier: AGPL-3.0-only

import { type BrowserContext, expect, type Locator, type Page, test } from "@playwright/test";

import { type OfflineFake, expectOffline, fakeProviderApi, tripped } from "./provider-fake";
import { fillSetupCode } from "./setup-code";

// P20.01: the capture walk's RevenueCat connect step makes no real API call (U-05, C-05). It runs with
// the capture harness (`pnpm capture`, MIA_CAPTURE=1) on a fresh instance of its own (port 4177), so the
// walk's own fresh instance (4175) keeps its unfinished setup. It drives only the connect step through
// the same fake as the walk (e2e/provider-fake.ts): "Test and save" is answered from the backend's
// no-test routes, a key replacement goes to the credential route, every other provider-bound route is
// aborted by the tripwire, and a request to any host other than this machine never leaves.

const OFFLINE_URL = "http://127.0.0.1:4177";
const CLOCK = new Date("2026-11-05T14:00:00Z");
const PASSWORD = "capture-fixture-password-0001";
// synthetic, matches RevenueCat's key pattern; it only ever reaches the local vault of the fresh instance
const RC_KEY = "sk_capturefixture0001";
const RC_KEY_NEW = "sk_capturefixture0002";
const RC_PROJECT = { id: "proj1a2b3c4d", label: "Snap Notes (RevenueCat)" };

function discovered() {
  return {
    ok: true,
    parts: [
      {
        selector_type: "rc_project",
        selector_value: RC_PROJECT.id,
        label: RC_PROJECT.label,
        project_id: null,
        project_name: null,
      },
    ],
    error: null,
  };
}

/** The `<METHOD> <path>` of every panel API request the page sent. */
function sent(page: Page): string[] {
  const out: string[] = [];
  page.on("request", (r) => {
    const url = new URL(r.url());
    if (url.pathname.startsWith("/api/")) out.push(`${r.method()} ${url.pathname}`);
  });
  return out;
}

async function heading(page: Page, name: string): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

/** The wizard from Welcome to its Sources step, the shortest way. */
async function toSources(page: Page): Promise<void> {
  await page.goto("/");
  await heading(page, "Welcome");
  await page.getByRole("button", { name: "Start setup" }).click();
  await heading(page, "Admin password");
  await fillSetupCode(page);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Repeat the password").fill(PASSWORD);
  await page.getByRole("button", { name: "Save password" }).click();
  await heading(page, "Secure your account");
  await page.getByRole("button", { name: "Skip for now" }).click();
  await heading(page, "Encryption key");
  await page.getByRole("button", { name: "Skip backup…" }).click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: "Continue without a backup" })
    .click();
  await heading(page, "Let your agent set up MIA");
  await page.getByText("Set up by hand", { exact: true }).click(); // P24.11: the by-hand steps sit collapsed
  await page.getByRole("button", { name: "Set up my apps" }).click();
  await heading(page, "First project");
  await page.getByLabel("Project name", { exact: true }).fill("Snap Notes");
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("button", { name: "Add app" }).click();
  const app = page.getByRole("dialog", { name: "Add app" });
  await app.getByLabel("App name").fill("Snap Notes");
  await app.getByLabel("Bundle ID").fill("com.example.snapnotes");
  await app.getByRole("button", { name: "Add app" }).click();
  await expect(app).toHaveCount(0);
  await page.getByRole("button", { name: "Continue" }).click();
  await heading(page, "Sources");
}

async function testAndSave(dialog: Locator, key: string): Promise<void> {
  await dialog.getByLabel(/^Secret API key \(v2\)/).fill(key);
  await dialog.getByRole("button", { name: "Test and save" }).click();
}

test.describe.configure({ mode: "serial" });

let context: BrowserContext | undefined;
let page: Page;
let fake: OfflineFake;
let requests: string[];

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext({ baseURL: OFFLINE_URL });
  context.setDefaultTimeout(30_000);
  page = await context.newPage();
  fake = await fakeProviderApi(page, { clock: CLOCK, discovered });
  requests = sent(page);
  await toSources(page);
});

test.afterAll(async () => {
  await context?.close();
});

test("RevenueCat's Test and save reaches only the fake, and a refused key sends nothing out", async () => {
  await page.getByRole("button", { name: /^Connect RevenueCat/ }).click();
  const dialog = page.getByRole("dialog", { name: "Connect RevenueCat" });

  // an empty key: the form refuses it before any request
  await dialog.getByRole("button", { name: "Test and save" }).click();
  await expect(dialog.getByRole("alert")).toContainText("Enter Secret API key (v2)");
  expect(requests.filter((r) => r.endsWith("/connect"))).toEqual([]);

  // a wrong prefix and non-ASCII characters: refused by the backend's own form check (422), with
  // nothing saved and nothing sent to RevenueCat
  for (const wrong of ["pk_capturefixture0001", "sk_c\u00e4pture0001"]) {
    await testAndSave(dialog, wrong);
    await expect(dialog.getByRole("alert")).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Test and save" })).toBeEnabled();
  }
  expect(fake.sources.size).toBe(0);
  expectOffline(fake);

  await testAndSave(dialog, RC_KEY);
  await expect(dialog.getByText("Connected · key works")).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Manage RevenueCat/ })).toBeVisible();
  // the two refused keys and the saved one went to the backend's no-test create, never to /connect's test
  expect(fake.forwarded).toEqual(Array(3).fill("POST /api/sources/revenuecat/connections"));
  expect(fake.sources.size).toBe(1);
  expect(fake.tested.size).toBe(1);
  expectOffline(fake);
});

test("Replace key goes to the credential route, never to the provider", async () => {
  const id = [...fake.tested].at(0);
  if (id === undefined) throw new Error("no RevenueCat connection was saved");
  await page.getByRole("button", { name: /^Manage RevenueCat/ }).click();
  const manage = page.getByRole("dialog", { name: "Manage RevenueCat" });
  await manage.getByRole("button", { name: "Replace key" }).click();
  const dialog = page.getByRole("dialog", { name: "Connect RevenueCat" });
  await testAndSave(dialog, RC_KEY_NEW);
  await page.getByRole("alertdialog").getByRole("button", { name: "Replace key" }).click();
  await expect(dialog.getByText("Connected · key works")).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(fake.forwarded).toContain(`PUT /api/connections/${id}/credential`);
  expect(fake.sources.size).toBe(1);
  expectOffline(fake);
});

test("a provider-bound route the fake does not answer, or another host, never leaves", async () => {
  const id = [...fake.tested].at(0) ?? "none";
  const live = `/api/connections/${id}/live`;
  const refused = await page.evaluate(async (path) => {
    try {
      await fetch(path, { method: "POST" });
      return false;
    } catch {
      return true;
    }
  }, live);
  expect(refused).toBe(true);
  expect(fake.blocked).toEqual([tripped("POST", live)]);
  expect(() => {
    expectOffline(fake);
  }).toThrow(tripped("POST", live));
  fake.blocked.length = 0;

  const outside = await page.evaluate(async () => {
    try {
      await fetch("https://api.revenuecat.com/v2/projects", { mode: "no-cors" });
      return false;
    } catch {
      return true;
    }
  });
  expect(outside).toBe(true);
  expect(fake.egress).toEqual(["GET https://api.revenuecat.com/v2/projects"]);
  expect(() => {
    expectOffline(fake);
  }).toThrow("this step would leave the machine: GET https://api.revenuecat.com/v2/projects");
  fake.egress.length = 0;
});
