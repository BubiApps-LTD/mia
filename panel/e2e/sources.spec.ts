// SPDX-License-Identifier: AGPL-3.0-only

import { expect, type Page, test } from "@playwright/test";

import { blockingFindings } from "./axe";

// P13.07: the SourceCatalog in a real browser. Sources used to be ~16,000 px of open provider forms
// (E-13, U-03); the catalog must fit one screen (≤ 1.2 viewport heights while no provider dialog is
// open) on the project's Sources tab and on the wizard's Sources step, and a tile opens a dialog with
// exactly one provider form. The panel API is a page.route fixture with the 16 shipped sources, so
// the spec runs on the static build and on the smoke container alike. axe audits both themes.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: [],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [],
};

// [id, name, category, level, auth type, minutes]
const SOURCES: [string, string, string, "account" | "project", string, number][] = [
  ["adapty", "Adapty", "revenue", "project", "api_key", 2],
  ["revenuecat", "RevenueCat", "revenue", "project", "api_key", 2],
  ["superwall", "Superwall", "revenue", "project", "api_key", 2],
  ["app_store_connect", "App Store Connect", "store", "account", "jwt_es256", 5],
  ["google_play", "Google Play", "store", "account", "service_account", 15],
  ["apple_ads", "Apple Ads", "ads", "account", "jwt_es256", 10],
  ["google_ads", "Google Ads", "ads", "account", "oauth2_user", 15],
  ["meta_ads", "Meta Ads", "ads", "account", "api_key", 10],
  ["tiktok_ads", "TikTok Ads", "ads", "account", "oauth2_user", 15],
  [
    "bigquery_bridge",
    "Firebase raw events (BigQuery)",
    "analytics",
    "account",
    "service_account",
    20,
  ],
  ["ga4", "Google Analytics 4", "analytics", "account", "service_account", 10],
  ["admob", "AdMob", "ad_revenue", "account", "oauth2_user", 15],
  ["applovin_max", "AppLovin MAX", "ad_revenue", "account", "api_key", 2],
  ["adjust", "Adjust", "mmp", "project", "api_key", 5],
  ["appsflyer", "AppsFlyer", "mmp", "project", "api_key", 2],
  ["tenjin", "Tenjin", "mmp", "project", "api_key", 2],
];

function field(name: string, title: string, required: boolean) {
  return {
    name,
    title,
    description: null,
    required,
    multiline: false,
    secret: true,
    options: null,
  };
}

const CARDS = SOURCES.map(([source, display_name, category, level, auth_type, minutes], i) => ({
  source,
  display_name,
  category,
  connection_level: level,
  auth_type,
  notice: null,
  setup_minutes: minutes,
  guide: [{ text: "Open the console and create a read-only key.", url: "https://example.com/" }],
  guides: [{ title: "Example docs: setup", url: "https://example.com/docs" }],
  credential_fields: [
    field("key", "API key", true),
    field("account", "Account ID", true),
    field("prefix", "Folder inside the bucket", false),
  ],
  // RevenueCat is connected with a token that expires soon; the rest are not connected
  connections:
    i === 1
      ? [
          {
            connection_id: "conn-rc",
            display_name: "RevenueCat",
            level: "project",
            owner_project_id: "p-1",
            status: "active",
            credential_set: true,
            expires_at: new Date(Date.now() + 3 * 86_400_000).toISOString(),
          },
        ]
      : [],
}));

const API: Record<string, unknown> = {
  "/api/auth/status": {
    setup_required: false,
    authenticated: true,
    totp_enabled: false,
    csrf_token: "csrf-e2e",
  },
  "/api/system": { name: "MIA", version: "0.0.0-e2e" },
  "/api/projects": [PROJECT],
  "/api/projects/p-1": { project: PROJECT, bindings: [], connections: [] },
  "/api/sources": CARDS,
  "/api/connections": [],
  "/api/actions": { pending_approval: 0, proposals: [] },
  "/api/unassigned": {
    campaigns: [],
    store_apps: [],
    ad_units: [],
    projects: [],
    generation: null,
    published_at: null,
    truncated: false,
  },
};

async function fakeApi(page: Page, setup: unknown): Promise<void> {
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = path === "/api/setup" ? setup : API[path];
    await route.fulfill({
      status: body === undefined ? 404 : 200,
      contentType: "application/json",
      body: JSON.stringify(body ?? { detail: `not in the e2e fixture: ${path}` }),
    });
  });
}

const DONE = { completed: true };
const AT_SOURCES = {
  master_key: {
    key_id: "mk_e2e",
    generated: true,
    served_at: "2026-11-05T12:00:00Z",
    downloadable: false,
    downloaded_at: "2026-11-05T12:01:00Z",
  },
  mode: "connect",
  demo: { status: "none", error: null },
  project_id: "p-1",
  completed: false,
  completed_at: null,
};

async function expectOneScreen(page: Page, where: string): Promise<void> {
  // a string, so the spec needs no DOM typings (like contrast-rendered.spec.ts)
  const [scroll, viewport] = await page.evaluate<[number, number]>(
    "[document.documentElement.scrollHeight, window.innerHeight]",
  );
  expect(
    scroll,
    `${where}: ${String(scroll)} px for a ${String(viewport)} px viewport`,
  ).toBeLessThanOrEqual(1.2 * viewport);
}

async function expectOneProviderForm(page: Page, tile: string): Promise<void> {
  await page.getByRole("button", { name: tile }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("form")).toHaveCount(1);
  await expect(page.locator("form[data-provider-form]")).toHaveCount(1);
  // only the required fields show; "(optional)" waits under More options and never doubles
  await expect(dialog.getByLabel("Folder inside the bucket (optional)")).toHaveCount(0);
  await dialog.getByRole("button", { name: "More options" }).click();
  await expect(dialog.getByLabel("Folder inside the bucket (optional)")).toBeVisible();
  await expect(dialog).not.toContainText(/\(optional\)\s*\(optional\)/);
}

for (const scheme of ["light", "dark"] as const) {
  test(`the project's Sources tab fits one screen and opens one provider form (${scheme})`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await fakeApi(page, DONE);
    await page.goto("/projects/p-1/sources");
    const catalog = page.getByRole("region", { name: "Source catalog" });
    // 16 sources, the ECB tile and the GitHub tile (P13.20: "Code")
    await expect(catalog.getByRole("listitem")).toHaveCount(18);
    await expect(catalog.getByRole("button", { name: "Manage RevenueCat" })).toContainText(
      /Connected, Expires in [34] days/,
    );
    await expect(catalog.getByText("ECB exchange rates")).toBeVisible();
    await expectOneScreen(page, `project Sources tab (${scheme})`);
    expect(await blockingFindings(page), `axe on the catalog (${scheme})`).toEqual([]);

    // "/" focuses the search; the search narrows the tiles
    await page.locator("body").press("/");
    const search = catalog.getByRole("searchbox", { name: "Search sources" });
    await expect(search).toBeFocused();
    await search.fill("ads");
    await expect(catalog.getByRole("button", { name: "Connect Meta Ads" })).toBeVisible();
    await expect(catalog.getByRole("button", { name: "Connect Adjust" })).toHaveCount(0);
    await search.fill("");

    await expectOneProviderForm(page, "Connect Adjust");
    expect(await blockingFindings(page), `axe on the provider dialog (${scheme})`).toEqual([]);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);

    // a connected source opens in Manage mode, never a second Connect
    await catalog.getByRole("button", { name: "Manage RevenueCat" }).click();
    await expect(page.getByRole("heading", { name: "Manage RevenueCat" })).toBeVisible();
    await expect(page.locator("form[data-provider-form]")).toHaveCount(0);
  });
}

test("the wizard's Sources step fits one screen and opens one provider form", async ({ page }) => {
  await fakeApi(page, AT_SOURCES);
  await page.goto("/setup?step=6");
  await expect(page.getByRole("heading", { level: 1, name: "Sources" })).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Source catalog" }).getByRole("listitem"),
  ).toHaveCount(17);
  await expectOneScreen(page, "wizard Sources step");
  expect(await blockingFindings(page), "axe on the wizard's catalog").toEqual([]);
  await expectOneProviderForm(page, "Connect App Store Connect");
});

test("Connections opens the catalog in a dialog that Esc closes", async ({ page }) => {
  await fakeApi(page, DONE);
  await page.goto("/connections");
  await page.getByRole("button", { name: "Connect a source" }).first().click();
  const catalog = page.getByRole("dialog", { name: "Connect a source" });
  await expect(catalog.getByRole("listitem")).toHaveCount(18);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});
