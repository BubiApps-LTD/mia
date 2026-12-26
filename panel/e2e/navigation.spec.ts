// SPDX-License-Identifier: AGPL-3.0-only

import { existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, type Locator, type Page, test } from "@playwright/test";

import { blockingFindings } from "./axe";
import { primaryMarksOutsideActions } from "./primary-fill";

// P13.04: the app shell in a real browser. The panel API is answered by page.route with a small
// signed-in fixture, so the spec runs on the static build and on the smoke container alike. From
// every signed-in page each sidebar item is followed and the browser's Back returns; axe (colour
// contrast included) audits every page in both themes; below 1024 px the sidebar is a drawer.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: ["notes"],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [
    {
      app_id: "a-1",
      name: "Snap Notes",
      platform: "ios",
      bundle_id: "com.example.snap",
      package_name: null,
      apple_adam_id: null,
      connection_id: null,
    },
  ],
};

// P13.08: one connected source with a rejected key, so the Projects page shows a card with its mark,
// the "Finish setting up" checklist and a "Needs your attention" row in both themes.
const CONNECTION = {
  connection_id: "conn-rc",
  source: "revenuecat",
  display_name: "RevenueCat",
  level: "project",
  owner_project_id: "p-1",
  status: "auth_error",
  expires_at: null,
  credential_set: true,
  needs_sign_in: false,
  demo: false,
  writes_available: false,
  writes_enabled: false,
  projects: [],
  streams_on: 1,
  streams_total: 1,
  // P11.45/P11.55: the connection's "Sync every" and history import controls
  sync_every: "3h",
  history_paused: false,
  history_depth_days: null,
  history_depth_max: 730,
  last_sync_at: null,
  sync: {
    activity: "idle",
    has_data: false,
    feeds_total: 1,
    feeds_done: 0,
    feeds_failed: 0,
    feeds_retrying: 0,
    feeds_attention: 0,
    awaiting_publish: false,
    next_run_at: null,
    covered_through: null,
    can_sync_now: false,
  },
  // P11.50: the warehouse publish state while publishing works (no banner)
  warehouse: {
    failing: false,
    last_attempt_at: null,
    last_success_at: null,
    publish_failing_since: null,
    reason: null,
    error: null,
    generation: null,
    published_at: null,
  },
};

const API: Record<string, unknown> = {
  "/api/auth/status": {
    setup_required: false,
    authenticated: true,
    totp_enabled: false,
    csrf_token: "csrf-e2e",
  },
  "/api/system": { name: "MIA", version: "0.0.0-e2e" },
  // P24.09: the System & security page's installation report
  "/api/system/doctor": {
    version: "0.0.0-e2e",
    build: "e2e",
    checked_at: "2026-12-23T09:41:07Z",
    result: "ok",
    checks: [{ name: "backups", status: "info", detail: "No backup yet" }],
  },
  "/api/setup": {
    completed: true,
    completed_at: "2026-10-31T12:05:00Z",
    starter_questions: [],
    mode: "connect",
    project_id: "p-1",
    demo: { status: "idle", error: null },
    master_key: {
      key_id: "mk_e2e",
      generated: true,
      served_at: "2026-10-31T12:00:00Z",
      downloadable: false,
      downloaded_at: "2026-10-31T12:01:00Z",
    },
  },
  "/api/connections": [CONNECTION],
  // P13.10: the detail page of that connection, with one stream and one recent error
  "/api/connections/conn-rc": {
    connection: CONNECTION,
    connector_available: true,
    user_oauth: false,
    credential_fields: [],
    bindings: [],
    streams: [
      {
        name: "subscriptions",
        enabled: true,
        every: "6h",
        declared_every: "6h",
        // P11.54/P11.57: the feed's health, and its effective interval with the reason for it
        min_every: "6h",
        effective_every: "6h",
        interval_reason: "freshness_floor",
        activity: "idle",
        health: "failed",
        overridden: false,
        restatement_days: 7,
        backfill_depth_days: 730,
        retention_window_days: null,
        last_success_at: null,
        backfill: { total: 0, done: 0, failed: 0, pending: 0 },
      },
    ],
    errors: [
      {
        stream: "subscriptions",
        kind: "pull",
        window_start: null,
        window_end: null,
        failed_at: "2026-10-31T12:00:00Z",
        error: "401 key rejected",
        // P15.05: the API names the kind of error and when a later success resolved it (still open)
        error_kind: "auth",
        resolved_at: null,
      },
    ],
  },
  "/api/mcp": {
    endpoint: "http://127.0.0.1/mcp",
    public_url: null,
    projects: [],
    tokens: [],
    presets: [],
    default_preset: "setup",
  },
  // P13.11: an empty call log, so the Agents page's check step waits for the first call
  "/api/mcp/calls": { calls: [], limit: 50 },
  "/api/projects": [PROJECT],
  "/api/projects/p-1": { project: PROJECT, bindings: [], connections: [] },
  "/api/projects/p-1/repos": [],
  "/api/projects/p-1/cv-schemas": [],
  "/api/projects/p-1/memory": {
    provenance: "provenance: test",
    project_id: "p-1",
    brief: "",
    notes: [],
    archived: [],
    usage: { notes: 0, note_limit: 30, bytes_used: 0, bytes_limit: 80000, pending_review: 0 },
  },
  "/api/actions": { pending_approval: 2, proposals: [] },
  // P24.02: Home reads the activity stream, the held memory edits and the open key pages
  "/api/activity": { events: [], next_cursor: null },
  "/api/projects/p-1/memory/proposals": { provenance: "e2e", project_id: "p-1", proposals: [] },
  "/api/human-links/open": { requests: [] },
  // P13.12: the guardrails with one connected platform and one not connected
  "/api/actions/settings": {
    master_switch: false,
    platforms: [
      {
        platform: "meta_ads",
        constraints: ["At most 4 budget changes per ad set per hour."],
        actions: [
          {
            action_type: "set_status",
            entity_kinds: ["campaign"],
            description: "Pause or start an entity.",
            supported: true,
            enabled: false,
          },
        ],
        accounts: [
          {
            connection_id: "conn-meta",
            display_name: "Meta",
            daily_budget_increase_limit: null,
            campaigns: [],
          },
        ],
      },
      { platform: "google_ads", constraints: [], actions: [], accounts: [] },
    ],
    limits: [
      {
        name: "budget_increase_per_action",
        value: 30,
        default: 30,
        min: 1,
        max: 1000,
        percent: true,
      },
    ],
    ceilings: [],
    events: [],
    switch_history: [],
    reauthentication:
      "MIA asks for your password again, and your authenticator code when two-factor sign-in is on, before a budget increase, adding countries or starting a paused campaign, and before any change you approve from a link your agent sends.",
    notice: "Undo does not bring back money already spent.",
  },
  // P13.12: the Settings sub-pages
  "/api/settings": {
    public_url: {
      public_url: null,
      mcp_endpoint: "http://127.0.0.1/mcp",
      local_url: "http://127.0.0.1:8790",
    },
    backups: {
      keep: 7,
      max_keep: 90,
      directory: "/data/backups",
      files: [
        {
          name: "mia-backup-20261104T211522Z.tar",
          size_bytes: 389120,
          modified_at: "2026-11-04T21:15:22Z",
        },
      ],
      schedule: "daily",
      next_after: "2026-11-05T21:15:22Z",
    },
    retention: { deep_mode_months: 25, max_deep_mode_months: 120, compaction: true },
    security: {
      totp_enabled: false,
      master_key: {
        key_id: "mk_e2e",
        source: "file",
        path: "/run/secrets/mia_master_key",
        rotation: "ready",
        rotate_command: "docker exec mia mia rotate-key",
      },
    },
    update_check: { enabled: false },
    // P24.85: the connection page reads a built-in source's off reason from the Outbound calls rows
    outbound: [],
    about: {
      name: "MIA",
      version: "0.0.0-e2e",
      license: "AGPL-3.0-only",
      data_dir: "/data",
      state_revision: "0018",
      generation: null,
      published_at: null,
      lake_format_version: 1,
      last_upgrade: null,
    },
  },
  "/api/settings/logs": {
    records: [
      {
        seq: 1,
        time: "2026-11-04T21:15:22.000000Z",
        level: "INFO",
        logger: "mia.backup",
        message: "backup written",
      },
    ],
    capacity: 1000,
  },
  "/api/auth/sessions": [
    {
      session_id: "s-me",
      created_at: "2026-11-04T20:00:00Z",
      last_seen_at: "2026-11-04T21:00:00Z",
      expires_at: "2026-11-11T20:00:00Z",
      user_agent: "Chromium",
      current: true,
    },
  ],
  "/api/github/read-deny": { built_in: [".env", "*.pem"], extra: [] },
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

const PAGES: { path: string; crumb: string; active: string | null }[] = [
  { path: "/", crumb: "Home", active: "Home" },
  { path: "/projects", crumb: "Projects", active: "Projects" },
  { path: "/activity", crumb: "Activity", active: "Activity" },
  { path: "/projects/p-1/overview", crumb: "Overview", active: "Projects" },
  { path: "/projects/p-1/sources", crumb: "Sources", active: "Projects" },
  { path: "/projects/p-1/apps", crumb: "Apps", active: "Projects" },
  { path: "/projects/p-1/repos", crumb: "Repositories", active: "Projects" },
  { path: "/projects/p-1/skan", crumb: "SKAN", active: "Projects" },
  { path: "/projects/p-1/memory", crumb: "Memory", active: "Projects" },
  { path: "/projects/p-1/settings", crumb: "Settings", active: "Projects" },
  { path: "/connections", crumb: "Connections", active: "Connections" },
  {
    path: "/connections/unassigned",
    crumb: "Needs project assignment",
    // P24.01 (ADR-0060): not a sidebar item; it belongs to Connections
    active: "Connections",
  },
  { path: "/connections/conn-x", crumb: "conn-x", active: "Connections" },
  { path: "/data", crumb: "Data", active: "Data" },
  { path: "/actions", crumb: "Approvals", active: "Approvals" },
  { path: "/actions/prop_1", crumb: "Suggested change", active: "Approvals" },
  { path: "/actions/guardrails", crumb: "Guardrails", active: "Approvals" },
  { path: "/agents", crumb: "Agents & access", active: "Agents & access" },
  { path: "/settings/general", crumb: "General", active: "Settings" },
  { path: "/settings/system", crumb: "System & security", active: "Settings" },
  { path: "/settings/security", crumb: "Password & sign-in", active: "Settings" },
  { path: "/settings/backups", crumb: "Backups", active: "Settings" },
  { path: "/settings/repos", crumb: "Repositories", active: "Settings" },
  { path: "/settings/logs", crumb: "Logs", active: "Settings" },
  { path: "/settings/about", crumb: "About", active: "Settings" },
  { path: "/does-not-exist", crumb: "Page not found", active: null },
];

const SIDEBAR: [string, string][] = [
  ["Home", "/"],
  ["Approvals", "/actions"],
  ["Activity", "/activity"],
  ["Projects", "/projects"],
  ["Data", "/data"],
  ["Connections", "/connections"],
  ["Agents & access", "/agents"],
  ["Settings", "/settings/general"],
];

async function fakeApi(page: Page): Promise<void> {
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = API[path];
    await route.fulfill({
      status: body === undefined ? 404 : 200,
      contentType: "application/json",
      body: JSON.stringify(body ?? { detail: `not in the e2e fixture: ${path}` }),
    });
  });
}

async function openAt(page: Page, path: string): Promise<void> {
  await page.goto(path);
  await expectShell(page, path);
}

async function expectShell(page: Page, path: string): Promise<void> {
  const want = PAGES.find((p) => p.path === path);
  const crumbs = page.getByRole("navigation", { name: "Breadcrumb" });
  await expect(crumbs.getByRole("listitem").last()).toHaveText(want?.crumb ?? /./);
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav).toBeVisible();
  if (want?.active) {
    await expect(nav.getByRole("link", { name: want.active, exact: true })).toHaveAttribute(
      "aria-current",
      /page|true/,
    );
  }
}

test.beforeEach(async ({ page }) => {
  await fakeApi(page);
});

test("the Projects page shows the card, the setup checklist and the problem to fix", async ({
  page,
}) => {
  await openAt(page, "/projects");
  const card = page.getByRole("list", { name: "Projects" }).getByRole("listitem").first();
  await expect(card.getByRole("img", { name: "RevenueCat" })).toBeVisible();
  await expect(card.getByText("1 source needs attention")).toBeVisible();
  const checklist = page.getByRole("region", { name: "Finish setting up" });
  await expect(checklist.getByRole("link", { name: "Create token" })).toBeVisible();
  const problems = page.getByRole("list", { name: "Problems to fix" });
  await expect(problems.getByRole("link", { name: "Reconnect" })).toHaveAttribute(
    "href",
    "/connections/conn-rc",
  );
});

test("every sidebar item is reachable from every signed-in page, and Back returns", async ({
  page,
}) => {
  test.setTimeout(180_000);
  for (const { path } of PAGES) {
    await openAt(page, path);
    for (const [label, target] of SIDEBAR) {
      await page
        .getByRole("navigation", { name: "Main" })
        .getByRole("link", { name: label, exact: true })
        .click();
      await expect(page).toHaveURL((url) => url.pathname === target);
      await expectShell(page, target);
      if (target === path) continue; // the current page's own item adds no history entry
      await page.goBack();
      await expect(page).toHaveURL((url) => url.pathname === path);
    }
  }
});

test("project tabs, the breadcrumb and the redirects move through the URL", async ({ page }) => {
  await page.goto("/projects/p-1");
  await expect(page).toHaveURL(/\/projects\/p-1\/overview$/);
  const tabs = page.getByRole("navigation", { name: "Project sections" });
  // P24.05 (X-05): Overview · Memory · Sources · Apps & code · Settings; Repositories and SKAN are
  // sections of Apps & code, each with its own URL
  for (const [label, tab] of [
    ["Sources", "sources"],
    ["Apps & code", "apps"],
    ["Memory", "memory"],
    ["Settings", "settings"],
    ["Overview", "overview"],
  ] as const) {
    await tabs.getByRole("link", { name: label, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`/projects/p-1/${tab}$`));
    await expect(tabs.getByRole("link", { name: label, exact: true })).toHaveAttribute(
      "aria-current",
      "page",
    );
  }
  await tabs.getByRole("link", { name: "Apps & code", exact: true }).click();
  const sections = page.getByRole("navigation", { name: "Apps & code sections" });
  for (const [label, tab] of [
    ["Repositories", "repos"],
    ["SKAN", "skan"],
    ["Apps", "apps"],
  ] as const) {
    await sections.getByRole("link", { name: label, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`/projects/p-1/${tab}$`));
    await expect(tabs.getByRole("link", { name: "Apps & code", exact: true })).toHaveAttribute(
      "aria-current",
      "page",
    );
  }
  await page.goto("/projects/p-1/repos");
  await page
    .getByRole("navigation", { name: "Breadcrumb" })
    .getByRole("link", { name: "Snap Notes" })
    .click();
  await expect(page).toHaveURL(/\/projects\/p-1\/overview$/);
  await expect(page).toHaveTitle("Overview · Snap Notes · MIA");

  await page.goto("/unassigned");
  await expect(page).toHaveURL(/\/connections\/unassigned$/);

  // the project switcher
  await page.getByRole("button", { name: /^Project / }).click();
  await page.getByRole("menuitem", { name: "Snap Notes" }).click();
  await expect(page).toHaveURL(/\/projects\/p-1\/overview$/);
});

test("the keyboard reaches the skip link first and the page content through it", async ({
  page,
}) => {
  await openAt(page, "/data");
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to main content" });
  await expect(skip).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("main")).toBeFocused();
  // Tab from the top walks the sidebar before the page: logo, switcher, then the first nav item.
  await page.goto("/data");
  await expectShell(page, "/data");
  for (let i = 0; i < 4; i += 1) await page.keyboard.press("Tab");
  await expect(
    page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Home" }),
  ).toBeFocused();
});

test("Connections lists the mark, kind, status, last sync and projects (P13.10)", async ({
  page,
}) => {
  await openAt(page, "/connections");
  const table = page.getByRole("table", { name: "Saved connections" });
  // P24.05: the list is grouped by state; the rejected key sits under Failing, after its group header
  await expect(table.getByRole("rowgroup", { name: "Failing (1)" })).toBeVisible();
  const row = table.getByRole("row", { name: /^RevenueCat/ });
  await expect(row.locator("[data-mark-tone]")).toBeVisible();
  await expect(row).toContainText("Project-only");
  await expect(row).toContainText("Needs attention");
  // P13.25: a rejected key says why nothing syncs, never "Never" or "Not syncing"
  await expect(row).toContainText("Waits for a working key");
  // R-03: a project-only connection shows its owner project, never "Not assigned"
  await expect(row.getByRole("list", { name: "Projects of RevenueCat" })).toHaveText("Snap Notes");
  await expect(row).not.toContainText("Not assigned");
  await row.getByRole("link", { name: "RevenueCat" }).click();
  await expect(page).toHaveURL(/\/connections\/conn-rc$/);
  // P13.19: sync errors at the top, the feeds, then Assignments, Credential and the danger zone;
  // P24.05: Recent runs after the feeds, and the open auth error's one action in Fix it
  await expect(page.getByRole("heading", { level: 2 })).toHaveText([
    "Sync errors",
    "Data feeds",
    "Recent runs",
    "Assignments",
    "Credential",
    "Danger zone",
  ]);
  await expect(page.getByRole("table", { name: "Data feeds" })).toContainText("Subscriptions");
  await expect(page.getByRole("link", { name: "Replace key" }).first()).toBeVisible();
  await expect(page.getByRole("group", { name: "Fix it" })).toContainText("Replace key");
  // P13.20: a project-only connection belongs to its project; there is nothing to assign
  await expect(page.getByText(/Everything this key reads goes to that project/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Assign to a project" })).toHaveCount(0);
});

test("an app row keeps its monogram when the icon endpoint answers 404 (P13.09)", async ({
  page,
}) => {
  const icon = page.waitForResponse((r) => r.url().endsWith("/api/projects/p-1/apps/a-1/icon"));
  await openAt(page, "/projects/p-1/apps");
  expect((await icon).status()).toBe(404);
  const row = page.getByRole("list", { name: "Apps" }).getByRole("listitem").first();
  await expect(row.locator("[data-app-monogram]")).toHaveText("SN");
  await expect(row.locator("img[data-app-icon]")).toHaveCount(0);
  // a pasted Play link switches the dialog to Android and fills the package name
  await page.getByRole("button", { name: "Add app" }).click();
  const dialog = page.getByRole("dialog", { name: "Add app" });
  await dialog
    .getByLabel("Store link or App Store ID (optional)")
    .fill("https://play.google.com/store/apps/details?id=com.example.notes");
  await expect(dialog.getByRole("radio", { name: /Android/ })).toBeChecked();
  await expect(dialog.getByLabel("Package name")).toHaveValue("com.example.notes");
});

test("Agents connects a client with numbered steps and waits for the first call (P13.11)", async ({
  page,
}) => {
  await openAt(page, "/agents");
  // P24.06: what agents did moved to Activity, so Agents & access keeps two tabs
  await expect(page.getByRole("tablist", { name: "Agents sections" }).getByRole("tab")).toHaveText([
    "Connect your agent",
    "Access tokens",
  ]);
  // P24.94: Agents & access preselects no client, so nothing past the client choice shows yet
  const clients = page.getByRole("group", { name: "Client" });
  await expect(clients.getByRole("radio", { checked: true })).toHaveCount(0);
  await expect(
    page.getByText("Pick the client you want to connect; its steps follow here."),
  ).toBeVisible();
  await expect(page.getByRole("radio", { name: /^On this computer/ })).toHaveCount(0);
  // P20.04 (X-26): the client comes first and the place follows it
  await clients.getByText("Claude Code", { exact: true }).click();
  await expect(page.getByRole("radio", { name: /^On this computer/ })).toBeChecked();
  const steps = page.getByRole("list", { name: "Claude Code steps" });
  await expect(steps.getByRole("heading", { level: 3 })).toHaveText([
    "4a. Add MIA to Claude Code",
    "4b. Check the connection",
  ]);
  await expect(steps.getByRole("region", { name: "Claude Code command" })).toHaveText(
    "claude mcp add --transport http mia http://127.0.0.1/mcp --header 'Authorization: Bearer YOUR_MIA_TOKEN'",
  );
  await expect(steps.getByRole("button", { name: "Copy Claude Code command" })).toBeDisabled();
  await expect(steps.getByText("Waiting for first call…")).toBeVisible();
  await expect(page.getByText("MIA stores the data; your agent does the math.")).toBeVisible();
  // P24.70: a mouse click shows only the underline; the keyboard still draws the focus ring. Tailwind
  // composes box-shadow from transparent layers, so "no ring" is every layer transparent (or none).
  type Styles = { getComputedStyle: (el: unknown) => { boxShadow: string } };
  const ringShown = async (tab: Locator): Promise<boolean> => {
    const shadow = await tab.evaluate(
      (el) => (globalThis as unknown as Styles).getComputedStyle(el).boxShadow,
    );
    return shadow
      .split(/,(?![^(]*\))/)
      .some((layer) => layer.trim() !== "none" && !/rgba\(0, 0, 0, 0\)/.test(layer));
  };
  // Chromium keeps the keyboard modality after a key press, so Radix's focus() on mousedown would match
  // :focus-visible: press a key first, then click.
  const tokensTab = page.getByRole("tab", { name: "Access tokens" });
  await page.getByRole("tab", { name: "Connect your agent" }).focus();
  await page.keyboard.press("Shift");
  await tokensTab.click();
  await expect(tokensTab).toHaveAttribute("aria-selected", "true");
  await expect(tokensTab).toBeFocused();
  // the transition has settled before the click result is judged
  await page.waitForTimeout(400);
  expect(await ringShown(tokensTab)).toBe(false);
  await page.keyboard.press("ArrowLeft");
  const connectTab = page.getByRole("tab", { name: "Connect your agent" });
  await expect(connectTab).toBeFocused();
  await expect.poll(() => ringShown(connectTab)).toBe(true);
});

test("Guardrails turns writes on only through the confirm dialog; Settings has sub-pages (P13.12)", async ({
  page,
}) => {
  await openAt(page, "/actions");
  await page.getByRole("link", { name: "Guardrails" }).click();
  await expect(page).toHaveURL(/\/actions\/guardrails$/);
  await expectShell(page, "/actions/guardrails");
  const writes: unknown[] = [];
  await page.route("**/api/actions/settings/master-switch", async (route) => {
    writes.push(route.request().postDataJSON());
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({ ...(API["/api/actions/settings"] as object), master_switch: true }),
    });
  });
  await page.getByRole("switch", { name: /Allow ad account changes/ }).click();
  const dialog = page.getByRole("alertdialog", { name: "Allow ad account changes?" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toHaveCount(0);
  expect(writes).toEqual([]);
  await page.getByRole("switch", { name: /Allow ad account changes/ }).click();
  await page.getByRole("button", { name: "Turn on" }).click();
  await expect(
    page.getByRole("heading", { level: 2, name: "Ad account changes" }).locator(".."),
  ).toContainText("On");
  expect(writes).toEqual([{ on: true }]);

  await page.goto("/settings");
  await expect(page).toHaveURL(/\/settings\/general$/);
  const sections = page.getByRole("navigation", { name: "Settings sections" });
  // P24.09 added "System & security"; P24.38 named the password, sign-in and sessions tab exactly
  await sections.getByRole("link", { name: "Password & sign-in", exact: true }).click();
  await expect(page).toHaveURL(/\/settings\/security$/);
  await expect(page.getByRole("region", { name: "Encryption key" })).toContainText(
    "/run/secrets/mia_master_key",
  );
  await page.goBack();
  await expect(page).toHaveURL(/\/settings\/general$/);
});

for (const theme of ["light", "dark"] as const) {
  test(`no critical or serious axe finding on any signed-in page (${theme})`, async ({ page }) => {
    test.setTimeout(180_000);
    await page.addInitScript((value) => {
      // This file is type-checked without the DOM library: reach the page's storage through globalThis.
      (
        globalThis as unknown as { localStorage: { setItem: (k: string, v: string) => void } }
      ).localStorage.setItem("mia.theme", value);
    }, theme);
    for (const { path } of PAGES) {
      await openAt(page, path);
      expect(await blockingFindings(page), `axe on ${path} (${theme})`).toEqual([]);
    }
    // P13.11: the Agents page's client steps with their terminal blocks
    await openAt(page, "/agents");
    await page
      .getByRole("group", { name: "Client" })
      .getByText("Claude Code", { exact: true })
      .click();
    await expect(page.getByRole("region", { name: "Claude Code command" })).toBeVisible();
    expect(await blockingFindings(page), `axe on the client steps (${theme})`).toEqual([]);
    // P13.12: the write master switch's confirm dialog
    await openAt(page, "/actions/guardrails");
    await page.getByRole("switch", { name: /Allow ad account changes/ }).click();
    await expect(
      page.getByRole("alertdialog", { name: "Allow ad account changes?" }),
    ).toBeVisible();
    expect(await blockingFindings(page), `axe with the guardrails dialog open (${theme})`).toEqual(
      [],
    );
    await page.keyboard.press("Escape");
    // P13.10: a connection's detail page with its status header and actions
    await openAt(page, "/connections/conn-rc");
    await expect(page.getByRole("group", { name: "Connection actions" })).toBeVisible();
    expect(await blockingFindings(page), `axe on a connection (${theme})`).toEqual([]);
    // P13.09: the app dialog open over the Apps tab
    await openAt(page, "/projects/p-1/apps");
    await page.getByRole("button", { name: "Add app" }).click();
    await expect(page.getByRole("dialog", { name: "Add app" })).toBeVisible();
    expect(await blockingFindings(page), `axe with the app dialog open (${theme})`).toEqual([]);
    await page.keyboard.press("Escape");
    // the account menu open, over the page
    await page.getByRole("button", { name: /^Account/ }).click();
    await expect(page.getByRole("menu")).toBeVisible();
    expect(await blockingFindings(page), `axe with the account menu open (${theme})`).toEqual([]);
  });
}

test("below 1024 px the sidebar is a drawer opened from the top bar", async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 900 });
  await page.goto("/data");
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
  await page.getByRole("button", { name: "Toggle sidebar" }).click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.getByRole("navigation", { name: "Main" })).toBeVisible();
  expect(await blockingFindings(page), "axe with the drawer open").toEqual([]);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  // following a link closes the drawer
  await page.getByRole("button", { name: "Toggle sidebar" }).click();
  await page.getByRole("dialog").getByRole("link", { name: "Agents & access" }).click();
  await expect(page).toHaveURL(/\/agents$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("login renders outside the shell", async ({ page }) => {
  await page.route("**/api/auth/status", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        setup_required: false,
        authenticated: false,
        totp_enabled: false,
        csrf_token: null,
      }),
    }),
  );
  await page.goto("/data");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { level: 1, name: "Sign in to MIA" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
  expect(await blockingFindings(page), "axe on the sign-in page").toEqual([]);
});

// P24.02 (G-VISUAL): Home's five states (mockups 01, 01e, 01l, 02a, 02b) in both themes, written to
// captures/p2402/<theme>/ (or MIA_HOME_CAPTURE_DIR), each loaded state audited by axe.
const HOME_OUT =
  process.env["MIA_HOME_CAPTURE_DIR"] ||
  join(dirname(fileURLToPath(import.meta.url)), "..", "captures", "p2402");

const AGENT_SESSION = {
  event_id: "session:1",
  at: "2026-12-21T14:00:00Z",
  first_at: "2026-12-21T13:48:00Z",
  kind: "agent",
  actor_kind: "agent",
  actor: "Claude Code",
  token_id: "t-1",
  projects: [{ project_id: "p-1", name: "Snap Notes" }],
  summary: "14 calls: project_overview, sql_query, memory_log",
  detail: null,
  error: false,
  call_count: 14,
  error_count: 0,
  calls: [],
};

const PENDING_PROPOSAL = {
  proposal_id: "P-7Q2K",
  project_id: "p-1",
  project_name: "Snap Notes",
  proposed_by: "Claude Code",
  created_at: "2026-12-21T14:00:00Z",
  expires_at: "2026-12-22T14:00:00Z",
  statuses: { pending_approval: 1 },
  actions: [
    {
      action_id: "a-1",
      action_type: "set_budget",
      entity: "Snap Notes ios us",
      source: "google_ads",
      connection_id: "conn-google",
      campaign_id: "",
      status: "pending_approval",
    },
  ],
};

// P24.67 (ADR-0057): in the dark theme brass fills only primary actions; a count, a selected card, a
// pressed filter chip or a status is drawn in neutral or status tokens on every signed-in page.
test("solid primary marks only primary actions on every page (dark, P24.67)", async ({ page }) => {
  test.setTimeout(180_000);
  await page.addInitScript(() => {
    (
      globalThis as unknown as { localStorage: { setItem: (k: string, v: string) => void } }
    ).localStorage.setItem("mia.theme", "dark");
  });
  await page.route(
    (url) => url.pathname === "/api/actions",
    async (route) => {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ pending_approval: 1, proposals: [PENDING_PROPOSAL] }),
      });
    },
  );
  for (const { path } of PAGES) {
    await openAt(page, path);
    await page.waitForTimeout(400); // past the 300 ms skeleton delay
    expect(await primaryMarksOutsideActions(page), `primary marks on ${path}`).toEqual([]);
  }
  // a selected inbox card
  await page.goto("/actions?item=a-1");
  await expect(page.locator('a[aria-current][href*="item=a-1"]')).toBeVisible();
  expect(await primaryMarksOutsideActions(page), "primary marks on /actions?item=a-1").toEqual([]);
});

const HOME_STATES: {
  name: string;
  heading: RegExp;
  api: Record<string, unknown>;
  hold?: string[];
}[] = [
  {
    name: "home",
    heading: /items? needs? you\./,
    api: {
      "/api/actions": { pending_approval: 1, proposals: [PENDING_PROPOSAL] },
      "/api/activity?kind=agent": { events: [AGENT_SESSION], next_cursor: null },
    },
  },
  {
    name: "home-empty",
    heading: /Nothing needs you\./,
    api: {
      "/api/actions": { pending_approval: 0, proposals: [] },
      "/api/connections": [],
      "/api/unassigned": {
        ...(API["/api/unassigned"] as object),
        campaigns: [],
        store_apps: [],
        ad_units: [],
      },
      "/api/activity?kind=agent": { events: [AGENT_SESSION], next_cursor: null },
    },
  },
  {
    name: "home-loading",
    heading: /Checking what needs you/,
    api: {},
    hold: ["/api/actions", "/api/activity", "/api/connections"],
  },
  { name: "first-run", heading: /Connect your agent/, api: {} },
  {
    name: "first-run-demo",
    heading: /Demo data: /,
    api: {
      "/api/setup": {
        ...(API["/api/setup"] as object),
        mode: "demo",
        demo: { status: "done", error: null, window_start: "2025-10-01", window_end: "2026-09-30" },
        starter_questions: [
          {
            text: "Which Snap Notes campaigns brought the most installs in September 2026?",
            needs: "all_projects",
          },
          { text: "Compare refunds for Snap Notes on iOS and Android in 2026.", needs: "project" },
        ],
      },
    },
  },
];

for (const theme of ["light", "dark"] as const) {
  for (const state of HOME_STATES) {
    test(`Home ${state.name} (${theme}) is captured and passes axe`, async ({ page }) => {
      await page.addInitScript((value) => {
        (
          globalThis as unknown as { localStorage: { setItem: (k: string, v: string) => void } }
        ).localStorage.setItem("mia.theme", value);
      }, theme);
      await page.route("**/api/**", async (route) => {
        const url = new URL(route.request().url());
        if (state.hold?.includes(url.pathname) === true) return; // never answered
        const kind = url.searchParams.get("kind");
        const keyed = kind === null ? undefined : state.api[`${url.pathname}?kind=${kind}`];
        const body = keyed ?? state.api[url.pathname] ?? API[url.pathname];
        await route.fulfill({
          status: body === undefined ? 404 : 200,
          contentType: "application/json",
          body: JSON.stringify(body ?? { detail: `not in the e2e fixture: ${url.pathname}` }),
        });
      });
      await page.goto("/");
      await expect(page.getByText(state.heading).first()).toBeVisible();
      await page.waitForTimeout(400); // past the 300 ms skeleton delay
      // the loading skeleton pulses forever, so the axe helper's wait for animations never ends there
      if (state.hold === undefined) {
        expect(await blockingFindings(page), `axe on Home ${state.name} (${theme})`).toEqual([]);
      }
      const folder = join(HOME_OUT, theme);
      mkdirSync(folder, { recursive: true });
      await page.screenshot({ path: join(folder, `${state.name}.png`), fullPage: true });
    });
  }
}

// P24.05 (G-VISUAL): the project dossier, Connections with Fix it and Recent runs, the Memory views and the
// compact conflict diff in both themes, written to captures/p2405/after/<theme>/ (or MIA_P2405_CAPTURE_DIR),
// each audited by axe. The "before" set is the pre-P24.05 build of the same fixture in captures/p2405/before.
const P2405_OUT =
  process.env["MIA_P2405_CAPTURE_DIR"] ||
  join(dirname(fileURLToPath(import.meta.url)), "..", "captures", "p2405", "after");

function memoryNote(
  slug: string,
  kind: string,
  title: string,
  extra: Record<string, unknown> = {},
) {
  return {
    slug,
    kind,
    status: "active",
    title,
    summary: `What the ${title} note holds for Snap Notes`,
    updated: "2026-12-21",
    flags: [],
    body_bytes: 420,
    author_kind: "agent",
    client_name: "Claude Desktop",
    revision: 2,
    confirmed_revision: 1,
    ...extra,
  };
}

function noteView(slug: string, kind: string, title: string, body: string) {
  return {
    ...memoryNote(slug, kind, title),
    body,
    links: [],
    backlinks: [],
    as_of: null,
    supersedes: null,
    verified_at: null,
    review_by: null,
    confirmed: false,
    updated_at: "2026-12-21T14:02:00Z",
    created_at: "2026-12-01T09:00:00Z",
    stale: false,
    linked_from: null,
  };
}

const MEMORY_EVENTS = [
  {
    event_id: "memory:000000000012",
    at: "2026-12-21T14:02:00Z",
    kind: "memory",
    actor_kind: "agent",
    actor: "Claude Desktop",
    projects: [{ project_id: "p-1", name: "Snap Notes" }],
    summary: "edited ads (revision 2)",
    detail: null,
    error: false,
  },
  {
    event_id: "memory:000000000011",
    at: "2026-12-20T09:30:00Z",
    kind: "memory",
    actor_kind: "admin",
    actor: "Admin",
    projects: [{ project_id: "p-1", name: "Snap Notes" }],
    summary: "created overview (revision 1)",
    detail: null,
    error: false,
  },
];

const P2405_API: Record<string, unknown> = {
  "/api/projects/p-1/memory": {
    provenance: "provenance: e2e",
    project_id: "p-1",
    brief:
      "# Memory of Snap Notes\n\n- Overview: a note app for iOS.\n- Ads: Meta and Google Ads.\n",
    notes: [
      memoryNote("overview", "overview", "Overview", { author_kind: "owner", client_name: null }),
      memoryNote("ads", "ads", "Ads"),
      memoryNote("runlog", "runlog", "Runlog", { author_kind: "system", client_name: null }),
    ],
    archived: [],
    usage: {
      notes: 3,
      note_limit: 30,
      bytes_used: 1260,
      bytes_limit: 80000,
      pending_review: 0,
      to_review: 0,
    },
  },
  "/api/projects/p-1/memory/notes/ads": {
    provenance: "provenance: e2e",
    project_id: "p-1",
    notes: [noteView("ads", "ads", "Ads", "# Ads\n\n- Meta and Google Ads.\n")],
  },
  "/api/projects/p-1/memory/notes/runlog": {
    provenance: "provenance: e2e",
    project_id: "p-1",
    notes: [
      noteView(
        "runlog",
        "runlog",
        "Runlog",
        "# Runlog\n\n- 2026-12-21 Claude Desktop: read the ads note and the last week of installs.\n",
      ),
    ],
  },
  "/api/activity?kind=memory": { events: MEMORY_EVENTS, next_cursor: null },
  "/api/connections/conn-rc": {
    ...(API["/api/connections/conn-rc"] as object),
    recent_runs: [
      {
        kind: "pull",
        stream: "subscriptions",
        status: "failed",
        started_at: "2026-12-21T14:00:00Z",
        finished_at: "2026-12-21T14:00:04Z",
        window_start: "2026-12-14",
        window_end: "2026-12-21",
        error: "401 key rejected",
        error_kind: "auth",
        rows: null,
      },
      {
        kind: "pull",
        stream: "subscriptions",
        status: "done",
        started_at: "2026-12-21T11:00:00Z",
        finished_at: "2026-12-21T11:00:09Z",
        window_start: "2026-12-14",
        window_end: "2026-12-21",
        error: null,
        error_kind: null,
        rows: 42,
      },
    ],
  },
};

// X-12: saving over a note an agent changed meanwhile answers memory_conflict
const CONFLICT = {
  detail: {
    code: "memory_conflict",
    message:
      "memory_conflict: note 'ads' is at revision 2 (by agent), not at revision 1; read it again and write on top of revision 2",
  },
};

const P2405_SCREENS: {
  name: string;
  path: string;
  act?: (page: Page) => Promise<void>;
  ready: (page: Page) => Promise<void>;
}[] = [
  {
    name: "project-overview",
    path: "/projects/p-1/overview",
    ready: async (page) => {
      await expect(page.getByRole("heading", { level: 1, name: "Snap Notes" })).toBeVisible();
      await expect(page.getByRole("navigation", { name: "Project sections" })).toBeVisible();
    },
  },
  {
    name: "connections",
    path: "/connections",
    ready: async (page) => {
      await expect(page.getByRole("heading", { level: 1, name: "Connections" })).toBeVisible();
      await expect(page.getByText("RevenueCat").first()).toBeVisible();
    },
  },
  {
    name: "connection-failing",
    path: "/connections/conn-rc",
    ready: async (page) => {
      await expect(page.getByRole("heading", { name: "Recent runs" })).toBeVisible();
      await expect(page.getByRole("group", { name: "Fix it" }).first()).toBeVisible();
    },
  },
  {
    name: "memory-notes",
    path: "/projects/p-1/memory?note=ads",
    ready: async (page) => {
      await expect(page.getByRole("navigation", { name: "Memory views" })).toBeVisible();
      await expect(page.getByRole("article", { name: "Ads" })).toBeVisible();
    },
  },
  {
    name: "memory-brief",
    path: "/projects/p-1/memory?view=brief",
    ready: async (page) => {
      await expect(page.getByRole("region", { name: "Brief" })).toBeVisible();
    },
  },
  {
    name: "memory-runlog",
    path: "/projects/p-1/memory?view=runlog",
    ready: async (page) => {
      await expect(page.getByRole("article", { name: "Runlog" })).toBeVisible();
    },
  },
  {
    name: "memory-conflict",
    path: "/projects/p-1/memory?note=ads&edit=true",
    act: async (page) => {
      const body = page.getByRole("textbox", { name: "Body" });
      await expect(body).toBeVisible();
      await body.fill("# Ads\n\n- Meta and Google Ads.\n- Apple Search Ads from 2027-01.\n");
      await page.getByRole("button", { name: "Save" }).click();
    },
    ready: async (page) => {
      const conflict = page.getByRole("region", { name: "The note changed while you edited it" });
      await expect(conflict).toBeVisible();
      // the changed lines with context; the two full texts wait in a closed disclosure
      await expect(conflict.getByText("Show yours and current side by side")).toBeVisible();
    },
  },
  {
    name: "memory-history",
    path: "/projects/p-1/memory?view=history",
    ready: async (page) => {
      // X-10: the project's changes across notes, each with a link to its diff; P24.19: the link opens the
      // clicked revision ("edited ads (revision 2)")
      const list = page.getByRole("list", { name: "Memory changes" });
      await expect(list.getByRole("listitem")).toHaveCount(2);
      await expect(list.getByRole("link", { name: "View diff of ads" })).toHaveAttribute(
        "href",
        "/projects/p-1/memory?note=ads&history=true&revision=2",
      );
    },
  },
];

for (const theme of ["light", "dark"] as const) {
  for (const screen of P2405_SCREENS) {
    test(`P24.05 ${screen.name} (${theme}) is captured and passes axe`, async ({ page }) => {
      await page.addInitScript((value) => {
        (
          globalThis as unknown as { localStorage: { setItem: (k: string, v: string) => void } }
        ).localStorage.setItem("mia.theme", value);
      }, theme);
      await page.route("**/api/**", async (route) => {
        const url = new URL(route.request().url());
        if (route.request().method() === "PUT" && url.pathname.includes("/memory/notes/")) {
          await route.fulfill({
            status: 409,
            contentType: "application/json",
            body: JSON.stringify(CONFLICT),
          });
          return;
        }
        const kind = url.searchParams.get("kind");
        const keyed = kind === null ? undefined : P2405_API[`${url.pathname}?kind=${kind}`];
        const body = keyed ?? P2405_API[url.pathname] ?? API[url.pathname];
        await route.fulfill({
          status: body === undefined ? 404 : 200,
          contentType: "application/json",
          body: JSON.stringify(body ?? { detail: `not in the e2e fixture: ${url.pathname}` }),
        });
      });
      await page.goto(screen.path);
      if (screen.act !== undefined) await screen.act(page);
      await screen.ready(page);
      await page.waitForTimeout(400); // past the 300 ms skeleton delay
      expect(await blockingFindings(page), `axe on ${screen.name} (${theme})`).toEqual([]);
      const folder = join(P2405_OUT, theme);
      mkdirSync(folder, { recursive: true });
      const shot = join(folder, `${screen.name}.png`);
      await page.screenshot({ path: shot, fullPage: true });
      expect(existsSync(shot), `G-VISUAL capture ${shot}`).toBe(true);
    });
  }
}

// P24.08 (G-A11Y, docs/panel/panel.md#command-palette): a keyboard-only walk through the panel. Ctrl K opens
// the palette, typing and Enter open a page, G then a letter reaches every sidebar page without a pointer,
// and the palette passes axe in both themes; its captures go to captures/p2408/<theme>/ (or
// MIA_P2408_CAPTURE_DIR) for G-VISUAL.
const P2408_OUT =
  process.env["MIA_P2408_CAPTURE_DIR"] ||
  join(dirname(fileURLToPath(import.meta.url)), "..", "captures", "p2408");

test("keyboard only: the palette and G sequences reach every sidebar page (P24.08)", async ({
  page,
}) => {
  await openAt(page, "/");
  await page.keyboard.press("Control+k");
  const palette = page.getByRole("dialog", { name: "Command palette" });
  await expect(palette).toBeVisible();
  await expect(palette.getByRole("combobox")).toBeFocused();
  await page.keyboard.type("approvals");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL((url) => url.pathname === "/actions");
  await expect(palette).toBeHidden();
  const keys: [string, string][] = [
    ["h", "/"],
    ["y", "/activity"],
    ["p", "/projects"],
    ["d", "/data"],
    ["c", "/connections"],
    ["k", "/agents"],
    ["s", "/settings/general"],
    ["a", "/actions"],
  ];
  for (const [key, target] of keys) {
    // the page area must not hold the focus in a field, where G is a letter
    await page.getByRole("main").focus();
    await page.keyboard.press("g");
    await page.keyboard.press(key);
    await expect(page).toHaveURL((url) => url.pathname === target);
    await expectShell(page, target);
  }
  // G then an unknown key stays put
  await page.getByRole("main").focus();
  await page.keyboard.press("g");
  await page.keyboard.press("x");
  await expect(page).toHaveURL((url) => url.pathname === "/actions");
  // the top bar's Search button opens the same palette, and Escape closes it
  await page.getByRole("button", { name: "Search" }).click();
  await expect(palette).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(palette).toBeHidden();
});

for (const theme of ["light", "dark"] as const) {
  test(`P24.08 the command palette (${theme}) is captured and passes axe`, async ({ page }) => {
    await page.addInitScript((value) => {
      (
        globalThis as unknown as { localStorage: { setItem: (k: string, v: string) => void } }
      ).localStorage.setItem("mia.theme", value);
    }, theme);
    await openAt(page, "/");
    await page.keyboard.press("Control+k");
    const palette = page.getByRole("dialog", { name: "Command palette" });
    await expect(palette.getByText("Go to", { exact: true })).toBeVisible();
    expect(await blockingFindings(page), `axe on the palette (${theme})`).toEqual([]);
    const folder = join(P2408_OUT, theme);
    mkdirSync(folder, { recursive: true });
    await page.screenshot({ path: join(folder, "palette.png") });
    await page.keyboard.type("snap");
    await expect(palette.getByRole("option", { name: /^Snap Notes/ }).first()).toBeVisible();
    expect(await blockingFindings(page), `axe on the palette search (${theme})`).toEqual([]);
    await page.screenshot({ path: join(folder, "palette-search.png") });
    await page.keyboard.press("Escape");
    // an empty list: the agent line first, then the next steps
    await openAt(page, "/activity");
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(folder, "activity-empty.png"), fullPage: true });
    expect(existsSync(join(folder, "palette.png")), "G-VISUAL capture").toBe(true);
  });
}
