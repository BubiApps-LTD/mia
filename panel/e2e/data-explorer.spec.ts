// SPDX-License-Identifier: AGPL-3.0-only

import { existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, type Page, test } from "@playwright/test";

import { blockingFindings } from "./axe";

// P20.05 (X-14, J-19): the Data page fits in two screens at 1440x900 on every tab, the sidebar keeps the
// width it has on the Projects page, and axe finds nothing serious. The panel API is answered by
// page.route with a catalog the size of a loaded demo (five layers, 160 tables, ten connections, 40 feeds,
// a 50-row preview with 60-character column names and long cells), so the spec runs on the static build
// and on the smoke container alike.

// P24.05 (G-VISUAL, ux-audit X-17): the Data page under one project scope, set by the sidebar switcher
const SCOPE_OUT =
  process.env["MIA_P2405_CAPTURE_DIR"] ||
  join(dirname(fileURLToPath(import.meta.url)), "..", "captures", "p2405", "after");

const VIEWPORT = { width: 1440, height: 900 };
const TWO_SCREENS = 2 * VIEWPORT.height;
const LONG_NAME = "a_sixty_character_column_name_that_must_never_be_cut_off_xyz";

const PROJECTS = [
  { project_id: "prj-puzzle", name: "Example Puzzle" },
  { project_id: "prj-cafe", name: "Caf\u00e9 \u00d6deme" },
];

const LAYERS = ["core", "link", "hist", "meta", "raw"] as const;
// P24.68 (XF-12): a long real name with a full UTC sync time, so the tree's wrapping is measured
const WIDE_TABLE = "core.ad_perf_campaign_country_daily";
const TABLES = [
  {
    table: WIDE_TABLE,
    layer: "core",
    description: "Ad delivery by campaign and country, one row per day.",
    grain: "one row per campaign, country and day",
    sources: ["demo/meta_ads/insights"],
    last_pull: "2026-12-24T00:00:00Z",
    restatement_window: "The last 7 days are re-pulled on every sync because the source restates.",
    in_generation: true,
  },
  ...LAYERS.flatMap((layer) =>
    Array.from({ length: 32 }, (_, i) => ({
      table: `${layer}.${layer}_table_${String(i).padStart(2, "0")}`,
      layer,
      description: `Rows of the ${layer} layer, number ${String(i)}, as the source reports them; one row per day and key.`,
      grain: "one row per day",
      sources: [`demo/revenuecat/stream_${String(i % 4)}`],
      last_pull: "2026-12-20T05:05:00Z",
      restatement_window:
        "The last 7 days are re-pulled on every sync because the source restates.",
      in_generation: true,
    })),
  ),
];

const CONNECTIONS = Array.from({ length: 10 }, (_, i) => ({
  connection_id: `conn-${String(i)}`,
  source: i % 2 === 0 ? "revenuecat" : "meta_ads",
  display_name: `${i % 2 === 0 ? "RevenueCat" : "Meta Ads"} ${String(i)}`,
  level: "project",
  owner_project_id: i < 5 ? "prj-puzzle" : "prj-cafe",
  status: "ok",
  expires_at: null,
  credential_set: true,
  needs_sign_in: false,
  demo: true,
  writes_available: false,
  writes_enabled: false,
  projects: [],
  streams_on: 4,
  streams_total: 4,
  sync_every: "3h",
  history_paused: false,
  history_depth_days: null,
  history_depth_max: 730,
  last_sync_at: "2026-12-20T05:05:00Z",
  sync: { activity: "idle", has_data: true, feeds_total: 4, feeds_done: 4 },
  warehouse: { status: "published", generation: 7, published_at: "2026-12-20T06:00:00Z" },
}));

const STREAMS = CONNECTIONS.flatMap((c) =>
  Array.from({ length: 4 }, (_, i) => ({
    connection_id: c.connection_id,
    source: c.source,
    stream: `stream_${String(i)}`,
    pulls: 12,
    last_pull: "2026-12-20T05:05:00Z",
    last_complete_pull: "2026-12-20T05:05:00Z",
    last_status: "written",
    covered_through: "2026-12-19",
    requested_through: "2026-12-20",
    truncated_pulls: 0,
    next_due: "2026-12-20T08:05:00Z",
    jobs: {},
    last_error: null,
    open_gaps: 0,
    permanent_gaps: 0,
  })),
);

const COLUMNS = [
  "event_id",
  LONG_NAME,
  ...Array.from({ length: 14 }, (_, i) => `col_${String(i)}`),
];

const API: Record<string, unknown> = {
  "/api/auth/status": {
    setup_required: false,
    authenticated: true,
    totp_enabled: false,
    csrf_token: "csrf-e2e",
  },
  "/api/system": { name: "MIA", version: "0.0.0-e2e" },
  "/api/setup": { completed: true, mode: "demo", demo: { status: "loaded", error: null } },
  "/api/projects": [],
  "/api/connections": CONNECTIONS,
  "/api/actions": { pending_approval: 0, proposals: [] },
  "/api/data/catalog": {
    generation: 7,
    published_at: "2026-12-20T06:00:00Z",
    provenance: "provenance: catalog of warehouse generation 7",
    tables: TABLES,
    projects: PROJECTS,
  },
  "/api/data/freshness": {
    provenance: "provenance: MIA project model and sync state (state.sqlite)",
    scope: "portfolio",
    streams: STREAMS,
    gaps: Array.from({ length: 12 }, (_, i) => ({
      source: "meta_ads",
      stream: "stream_0",
      source_date: `2026-11-${String(10 + i)}`,
      status: "permanent",
      reason: "the source's retention window closed",
      detected_at: "2026-12-20T05:05:00Z",
    })),
  },
  "/api/data/sql": {
    provenance: "provenance: core.core_table_00 (pulled 2026-12-20T05:05Z)",
    scope: "portfolio",
    columns: COLUMNS,
    rows: Array.from({ length: 200 }, (_, r) =>
      COLUMNS.map((_, c) => `r${String(r)}c${String(c)}`),
    ),
    row_count: 200,
    truncated: true,
  },
};

function tableDetail(name: string) {
  return {
    provenance: `provenance: ${name} (pulled 2026-12-20T05:05Z), 2 caveats`,
    table: name,
    description: "Rows as the source reports them.",
    grain: "one row per day",
    keys: ["event_id"],
    sources: ["demo/revenuecat/stream_0"],
    join_recipes: [`${name}.event_id = core.core_table_01.event_id`],
    pitfalls: ["A refund arrives up to 7 days later.", "Trials have no price."],
    caveats: [
      { text: "A refund arrives up to 7 days later.", origin: "catalog" },
      { text: "Trials have no price.", origin: "catalog" },
    ],
    restatement_window: "The last 7 days are re-pulled on every sync because the source restates.",
    last_pull: "2026-12-20T05:05:00Z",
    columns: COLUMNS.map((column) => ({
      name: column,
      type: "VARCHAR",
      description: `What ${column} holds, as the source documents it.`,
      unit: null,
      source_field: null,
      vendor_computed: false,
      additivity: null,
      pii_class: "none",
      mcp_exposure: "show",
      example: null,
    })),
  };
}

function preview(name: string) {
  return {
    provenance: `provenance: ${name} (pulled 2026-12-20T05:05Z)`,
    scope: "portfolio",
    columns: COLUMNS,
    rows: Array.from({ length: 50 }, (_, r) =>
      COLUMNS.map((_, c) =>
        c === 1
          ? `A long source text in row ${String(r)} that keeps going well past one line of the table, `.repeat(
              3,
            )
          : `r${String(r)}c${String(c)}`,
      ),
    ),
    row_count: 50,
    truncated: true,
  };
}

async function fakeApi(page: Page): Promise<void> {
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const previewMatch = /^\/api\/data\/tables\/([^/]+)\/preview$/.exec(path);
    const detailMatch = /^\/api\/data\/tables\/([^/]+)$/.exec(path);
    const body =
      previewMatch !== null
        ? preview(decodeURIComponent(previewMatch[1]))
        : detailMatch !== null
          ? tableDetail(decodeURIComponent(detailMatch[1]))
          : API[path];
    await route.fulfill({
      status: body === undefined ? 404 : 200,
      contentType: "application/json",
      body: JSON.stringify(body ?? { detail: `not in the e2e fixture: ${path}` }),
    });
  });
}

async function pageHeight(page: Page): Promise<number> {
  await page.waitForLoadState("networkidle");
  return page.evaluate(() => {
    const doc = (
      globalThis as unknown as { document: { documentElement: { scrollHeight: number } } }
    ).document;
    return doc.documentElement.scrollHeight;
  });
}

async function sidebarWidth(page: Page): Promise<number> {
  const box = await page.locator('[data-slot="sidebar-gap"]').boundingBox();
  if (box === null) throw new Error("no sidebar gap");
  return box.width;
}

test.use({ viewport: VIEWPORT, deviceScaleFactor: 1 });

test.beforeEach(async ({ page }) => {
  await fakeApi(page);
});

test("every tab fits in two screens, the sidebar keeps its width, and axe finds nothing serious", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  const projectsSidebar = await sidebarWidth(page);
  expect(projectsSidebar).toBeGreaterThan(200);

  await page.goto("/data?table=core.core_table_00&project=prj-cafe");
  const preview = page.getByRole("table", { name: "Preview of core.core_table_00" });
  await expect(preview).toBeVisible();
  await expect(page.getByRole("list", { name: "Column notes" })).toBeVisible();
  // J-19 b: the 60-character column name is shown in full, never cut
  const header = preview.getByRole("columnheader", { name: LONG_NAME });
  const fits = await header.evaluate(
    (el: { scrollWidth: number; clientWidth: number }) => el.scrollWidth <= el.clientWidth + 1,
  );
  expect(fits).toBe(true);
  // J-19 d: the scope chip is in every pane
  for (const pane of await page.getByTestId("data-pane").all()) {
    await expect(pane.getByTestId("scope-chip").first()).toHaveText("Caf\u00e9 \u00d6deme");
  }
  expect(await pageHeight(page)).toBeLessThanOrEqual(TWO_SCREENS);
  // P24.68: each last-sync time stays on one line, and the long name sits in the tree in full
  await expect(page.locator(`[data-table="${WIDE_TABLE}"]`)).toBeVisible();
  for (const field of await page.locator('[data-field="last-sync"]').all()) {
    const box = await field.boundingBox();
    if (box === null) continue;
    expect(box.height).toBeLessThanOrEqual(20);
  }
  // J-19 c: no page-only collapse
  expect(await sidebarWidth(page)).toBe(projectsSidebar);
  expect(await blockingFindings(page)).toEqual([]);
  // P24.05 (X-17): one scope, the sidebar switcher's; the page has no project select of its own
  await expect(page.getByRole("combobox", { name: "Project" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Project Caf\u00e9 \u00d6deme/ })).toBeVisible();
  mkdirSync(SCOPE_OUT, { recursive: true });
  const shot = join(SCOPE_OUT, "data-scope-light.png");
  await page.screenshot({ path: shot, fullPage: true });
  expect(existsSync(shot), `G-VISUAL capture ${shot}`).toBe(true);

  await page.getByRole("tab", { name: "Freshness" }).click();
  await expect(page.getByRole("region", { name: /^RevenueCat 0 · Example Puzzle$/ })).toBeVisible();
  expect(await pageHeight(page)).toBeLessThanOrEqual(TWO_SCREENS);
  expect(await sidebarWidth(page)).toBe(projectsSidebar);
  expect(await blockingFindings(page)).toEqual([]);

  await page.getByRole("tab", { name: "SQL" }).click();
  await page.getByRole("button", { name: "Run query" }).click();
  await expect(page.getByRole("table", { name: "Query result" })).toBeVisible();
  expect(await pageHeight(page)).toBeLessThanOrEqual(TWO_SCREENS);
  expect(await sidebarWidth(page)).toBe(projectsSidebar);
  expect(await blockingFindings(page)).toEqual([]);
});
