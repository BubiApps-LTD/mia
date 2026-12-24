// SPDX-License-Identifier: AGPL-3.0-only

import { expect, type Page, test } from "@playwright/test";

import { blockingFindings } from "./axe";
import { primaryMarksOutsideActions } from "./primary-fill";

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
  verification: "account",
  syncs: true,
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
            needs_sign_in: false,
            demo: false,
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
  starter_questions: [],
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

/** R-15 (P13.28): every tile in a grid row is as tall as the row, so the tiles line up. */
async function expectEqualRows(page: Page, where: string): Promise<void> {
  const rows = await page.evaluate<[number, number][]>(
    "[...document.querySelectorAll('[aria-label=Sources] > li')].map((li) => [Math.round(li.getBoundingClientRect().top), Math.round(li.firstElementChild.getBoundingClientRect().height)])",
  );
  const byRow = new Map<number, Set<number>>();
  for (const [top, height] of rows) byRow.set(top, (byRow.get(top) ?? new Set()).add(height));
  expect(byRow.size, `${where}: more than one row`).toBeGreaterThan(1);
  for (const [top, heights] of byRow) {
    expect([...heights], `${where}: tile heights in the row at ${String(top)} px`).toHaveLength(1);
  }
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
      /Key verified, Expires in [34] days/,
    );
    await expect(catalog.getByText("ECB exchange rates")).toBeVisible();
    // P24.67 (ADR-0057): in the dark theme (brass primary; the light theme's ink primary is also the
    // foreground and the sidebar), with 'All' pressed, no chip or tile takes the primary fill
    await expect(catalog.getByRole("button", { name: /^All/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    if (scheme === "dark") {
      expect(await primaryMarksOutsideActions(page), "primary marks (dark)").toEqual([]);
    }
    await expectOneScreen(page, `project Sources tab (${scheme})`);
    await expectEqualRows(page, `project Sources tab (${scheme})`);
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
  await expectEqualRows(page, "wizard Sources step");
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

// P13.24: the Google Ads assignment path on a project's Sources tab, with the provider faked: connect the
// shared account, sign in, discover two customer accounts, assign one to the project. The fixture keeps
// state, so the project's "Connected to this project" list reads what the dialog saved and assigned. Like
// the real connector, discovery fails until the Google sign-in brought a token (P13 review r1).
const CUSTOMERS = [
  {
    id: "1234567890",
    label: "Snap Notes Ads (1234567890, USD)",
    name: "Snap Notes Ads",
    detail: "USD",
  },
  {
    id: "9876543210",
    label: "Other Studio Ads (9876543210, EUR)",
    name: "Other Studio Ads",
    detail: "EUR",
  },
];

async function fakeGoogleAdsApi(
  page: Page,
): Promise<{ bound: string[]; signedIn: boolean; discoveries: number }> {
  const state = { connected: false, signedIn: false, discoveries: 0, bound: [] as string[] };
  const summary = () => ({
    connection_id: "conn-gads",
    source: "google_ads",
    display_name: "Google Ads",
    level: "account",
    owner_project_id: null,
    status: "untested",
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    writes_available: false,
    writes_enabled: false,
    projects: state.bound.length === 0 ? [] : [{ project_id: "p-1", name: "Snap Notes", parts: 1 }],
    streams_on: 1,
    streams_total: 1,
    last_sync_at: null,
    sync: {
      activity: "idle",
      has_data: false,
      feeds_total: 1,
      feeds_done: 0,
      feeds_failed: 0,
      feeds_retrying: 0,
      feeds_attention: 0,
      next_run_at: null,
      covered_through: null,
      can_sync_now: false,
    },
  });
  const card = () => ({ connection_id: "conn-gads", display_name: "Google Ads", level: "account" });
  const detail = () => ({
    project: PROJECT,
    bindings: state.bound.map((id) => ({
      connection_id: "conn-gads",
      source: "google_ads",
      selector_type: "ad_account",
      selector_value: id,
      method: "manual",
    })),
    connections: [],
  });
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (request.method() === "POST") {
      if (path === "/api/sources/google_ads/connections") {
        state.connected = true;
        return json({ connection: { ...card(), status: "untested", credential_set: true } }, 201);
      }
      if (path === "/api/connections/conn-gads/discover") {
        state.discoveries += 1;
        if (!state.signedIn) {
          return json({
            ok: false,
            parts: [],
            error: { kind: "auth", reason: "Sign in with Google first.", fix_url: null },
          });
        }
        return json({
          ok: true,
          error: null,
          parts: CUSTOMERS.map((c) => ({
            selector_type: "ad_account",
            selector_value: c.id,
            label: c.label,
            name: c.name,
            detail: c.detail,
            project_id: state.bound.includes(c.id) ? "p-1" : null,
            project_name: state.bound.includes(c.id) ? "Snap Notes" : null,
          })),
        });
      }
      if (path === "/api/projects/p-1/bindings") {
        const body = request.postDataJSON() as { selector_value: string };
        state.bound.push(body.selector_value);
        return json(detail(), 201);
      }
      return json({ detail: `not in the e2e fixture: POST ${path}` }, 404);
    }
    if (path === "/api/projects/p-1") return json(detail());
    if (path === "/api/connections") return json(state.connected ? [summary()] : []);
    if (path === "/api/sources") {
      return json(
        CARDS.map((c) =>
          c.source === "google_ads" && state.connected
            ? {
                ...c,
                connections: [
                  {
                    ...card(),
                    owner_project_id: null,
                    status: "untested",
                    credential_set: true,
                    needs_sign_in: false,
                    demo: false,
                    expires_at: null,
                  },
                ],
              }
            : c,
        ),
      );
    }
    const body = API[path];
    return body === undefined
      ? json({ detail: `not in the e2e fixture: ${path}` }, 404)
      : json(body);
  });
  return state;
}

test("Google Ads: connect the shared account, sign in, discover two customers, assign one to the project", async ({
  page,
}) => {
  const state = await fakeGoogleAdsApi(page);
  await page.goto("/projects/p-1/sources");
  const catalog = page.getByRole("region", { name: "Source catalog" });
  await catalog.getByRole("button", { name: "Connect Google Ads" }).click();
  const dialog = page.getByRole("dialog", { name: "Connect Google Ads" });
  // an OAuth source signs in before it can discover anything, so the dialog has no Assign step
  await expect(dialog.getByRole("list", { name: "Steps" })).not.toContainText("Assign");
  await dialog.getByLabel(/^API key/).fill("fixture-client-id");
  await dialog.getByLabel(/^Account ID/).fill("123-456-7890");
  await dialog.getByRole("button", { name: "Save and continue" }).click();

  // Done: the sign-in comes first; nothing waits on an assignment it could not make yet
  await expect(
    dialog.getByText(
      "Google Ads is saved. Sign in to finish. Then assign what belongs to this project.",
    ),
  ).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Sign in with Google" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Continue" })).toHaveCount(0);
  expect(state.discoveries).toBe(0);
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);

  // back from the Google sign-in (the redirect itself is not part of the fixture): assign in Manage
  state.signedIn = true;
  await catalog.getByRole("button", { name: /^Manage Google Ads/ }).click();
  const manage = page.getByRole("dialog", { name: "Manage Google Ads" });
  await manage.getByRole("button", { name: "Find apps and campaigns" }).click();
  const table = manage.getByRole("table");
  await expect(table.getByRole("row")).toHaveCount(1 + CUSTOMERS.length);
  // R-10: the account name with a muted "123-456-7890 · USD" line, no Part or ID column
  for (const c of CUSTOMERS) await expect(table).toContainText(c.name);
  await expect(table).toContainText("123-456-7890 · USD");
  expect(await blockingFindings(page), "axe on the Manage dialog").toEqual([]);
  await manage
    .getByRole("button", { name: `Add to Snap Notes: ${CUSTOMERS[0]?.name ?? ""}` })
    .click();
  await expect(table.getByRole("row", { name: /Snap Notes Ads/ })).toContainText("This project");
  await expect(
    manage.getByRole("button", { name: `Add to Snap Notes: ${CUSTOMERS[1]?.name ?? ""}` }),
  ).toBeVisible();
  expect(state.bound).toEqual([CUSTOMERS[0]?.id]);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  const connected = page.getByRole("list", { name: "Connected to this project" });
  await expect(connected.getByRole("listitem")).toHaveCount(1);
  await expect(connected).toContainText("Google Ads");
  await expect(connected).toContainText(/123-456-7890/);
  await expect(connected).not.toContainText("987-654-3210");
});

// P11.17 (pilot friction): the owner pasted a RevenueCat key, saw a toast and an empty form in a dialog
// that stayed open, and pasted the key twice more. One click on "Test and save" must close the dialog
// onto a list that shows the source, on the wizard's Sources step and on the project's Sources tab.
// Adapty stands in for any project-only key source; the fixture keeps what the dialog saved.
async function fakeKeySourceApi(page: Page, setup: unknown): Promise<{ creates: number }> {
  const state = { creates: 0, connected: false, tested: false };
  const status = () => (state.tested ? "active" : "untested");
  const summary = () => ({
    connection_id: "conn-adapty",
    source: "adapty",
    display_name: "Adapty",
    level: "project",
    owner_project_id: "p-1",
    status: status(),
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    writes_available: false,
    writes_enabled: false,
    projects: [],
    streams_on: 1,
    streams_total: 1,
    last_sync_at: null,
    sync: {
      activity: "idle",
      has_data: false,
      feeds_total: 1,
      feeds_done: 0,
      feeds_failed: 0,
      feeds_retrying: 0,
      feeds_attention: 0,
      next_run_at: null,
      covered_through: null,
      can_sync_now: false,
    },
  });
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const json = (body: unknown, code = 200) =>
      route.fulfill({ status: code, contentType: "application/json", body: JSON.stringify(body) });
    if (request.method() === "POST") {
      // P11.17 review: one call tests the key and saves it only once it works
      if (path === "/api/sources/adapty/connect") {
        state.creates += 1;
        state.connected = true;
        state.tested = true;
        return json({
          ok: true,
          message: "Reached 1 app.",
          error: null,
          connection_id: "conn-adapty",
        });
      }
      return json({ detail: `not in the e2e fixture: POST ${path}` }, 404);
    }
    if (path === "/api/setup") return json(setup);
    if (path === "/api/connections") return json(state.connected ? [summary()] : []);
    if (path === "/api/sources") {
      return json(
        CARDS.map((c) =>
          c.source === "adapty" && state.connected
            ? {
                ...c,
                connections: [
                  {
                    connection_id: "conn-adapty",
                    display_name: "Adapty",
                    level: "project",
                    owner_project_id: "p-1",
                    status: status(),
                    credential_set: true,
                    needs_sign_in: false,
                    demo: false,
                    expires_at: null,
                  },
                ],
              }
            : c,
        ),
      );
    }
    const body = API[path];
    return body === undefined
      ? json({ detail: `not in the e2e fixture: ${path}` }, 404)
      : json(body);
  });
  return state;
}

async function connectInOneClick(page: Page): Promise<void> {
  const catalog = page.getByRole("region", { name: "Source catalog" });
  await catalog.getByRole("button", { name: "Connect Adapty" }).click();
  const dialog = page.getByRole("dialog", { name: "Connect Adapty" });
  await dialog.getByLabel(/^API key/).fill("fixture-key");
  await dialog.getByLabel(/^Account ID/).fill("fixture-account");
  await dialog.getByRole("button", { name: "Test and save" }).click();
  await expect(dialog.getByRole("status")).toContainText("Connected · key works");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(catalog.getByRole("button", { name: /^Manage Adapty/ })).toContainText(
    "Key verified",
  );
}

test("setup Sources: one click on Test and save closes the dialog and lists the source", async ({
  page,
}) => {
  const state = await fakeKeySourceApi(page, AT_SOURCES);
  await page.goto("/setup?step=6");
  await expect(page.getByRole("heading", { level: 1, name: "Sources" })).toBeVisible();
  await connectInOneClick(page);
  expect(state.creates).toBe(1);
});

test("project Sources: one click on Test and save closes the dialog and lists the source", async ({
  page,
}) => {
  const state = await fakeKeySourceApi(page, DONE);
  await page.goto("/projects/p-1/sources");
  const connected = page.getByRole("region", { name: "Connected to this project" });
  await expect(connected).toContainText("Nothing is connected to Snap Notes yet.");
  const catalog = page.getByRole("region", { name: "Source catalog" });
  await catalog.getByRole("button", { name: "Connect Adapty" }).click();
  const dialog = page.getByRole("dialog", { name: "Connect Adapty" });
  await dialog.getByLabel(/^API key/).fill("fixture-key");
  await dialog.getByLabel(/^Account ID/).fill("fixture-account");
  await dialog.getByRole("button", { name: "Test and save" }).click();
  await expect(dialog.getByRole("status")).toContainText("Connected · key works");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  const list = page.getByRole("list", { name: "Connected to this project" });
  await expect(list.getByRole("listitem")).toHaveCount(1);
  await expect(list).toContainText("Adapty");
  expect(state.creates).toBe(1);
});
