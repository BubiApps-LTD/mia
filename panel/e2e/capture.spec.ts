// SPDX-License-Identifier: AGPL-3.0-only

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { expect, type Locator, type Page, test } from "@playwright/test";

import { blockingFindings } from "./axe";
import { DECISION_ITEM, INBOX_SELECTORS, inboxStatePath } from "./capture-inbox";
import { CAMPAIGN_NAMES, captureAccount, INBOX_STATES, inboxFixture } from "./inbox-fixture";
import { decodePng } from "./png";
import { expectOffline, fakeProviderApi } from "./provider-fake";
import type { Fake } from "./readiness";
import { fillSetupCode } from "./setup-code";

// P13.15: the screen capture harness for the persona verification tour and the G-JUDGE gate. It runs only
// with MIA_CAPTURE=1 (`pnpm capture`), on a fresh instance of its own (scripts/e2e-server.sh, a new data
// folder and key), and walks setup → first project → app → source → agent token, then every signed-in
// page and the sign-in page. Every page and dialog is captured at 1440x900 CSS pixels and DPR 1 in light
// and dark into a git-ignored folder (panel/captures/<UTC time>/, or MIA_CAPTURE_DIR), with a
// manifest.json. The source is RevenueCat: the panel saves its credential in the real backend, and the
// provider's API is faked (page.route on "Test and save", the connection test and discovery; P20.01: the
// fake of e2e/provider-fake.ts, whose tripwire aborts any other provider-bound route and any request to
// another host and fails the walk), so nothing leaves the machine.
// Captures are not assertions about the design; the walk fails only when a step it needs is missing.
//
// P13.24: a capture waits for loaded content, not only for no `aria-busy` (V-42: a skeleton appears only
// after 300 ms, so "no aria-busy" held before the data or the skeleton existed): every capture waits
// until the page's API traffic has been quiet for a moment, then for no loading region, and a dialog
// whose content loads names the element it waits for. The walk also connects Google Ads (a shared
// account, OAuth; its discovery is faked with two customer accounts) and assigns one to the project,
// captures the data readiness states of P13.18 (queued, running, available; the connection reads are
// rewritten under a fixed page clock, the faked scheduler clock), and walks the demo path on a second
// fresh instance (port 4176): the demo load is real, only the walk differs.

const SCHEMES = ["light", "dark"] as const;
const PANEL = join(import.meta.dirname, "..");
const STAMP = new Date().toISOString().replace(/[:.]/g, "-");
const OUT = process.env["MIA_CAPTURE_DIR"] || join(PANEL, "captures", STAMP);
const VIEWPORT = { width: 1440, height: 900 };
const DEMO_URL = "http://127.0.0.1:4176";
const DEMO_LOAD_TIMEOUT = 240_000;
// the faked scheduler clock of the readiness captures: the page's Date, and the times the rewritten
// connection reads carry, are set from it
const CLOCK = new Date("2026-11-05T14:00:00Z");

const PASSWORD = "capture-fixture-password-0001";
// synthetic, matches RevenueCat's key pattern; it only ever reaches the local vault of the fresh instance
const RC_KEY = "sk_capturefixture0001";
const RC_PROJECT = { id: "proj1a2b3c4d", label: "Snap Notes (RevenueCat)" };
// synthetic OAuth client of the user's own Google Cloud project; the sign-in itself is never started
const GADS = {
  clientId: "capturefixture-0001.apps.googleusercontent.com",
  clientSecret: "capture-fixture-secret-0001",
  customerId: "123-456-7890",
};
const GADS_CUSTOMERS = [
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

interface Shot {
  n: number;
  name: string;
  kind: "page" | "dialog";
  url: string;
  files: Record<(typeof SCHEMES)[number], string>;
}

const shots: Shot[] = [];

/** The page's API requests in flight and when the last one started or ended (Node's clock). */
const traffic = new WeakMap<Page, { open: number; last: number }>();

function trackApi(page: Page): void {
  const t = { open: 0, last: Date.now() };
  traffic.set(page, t);
  const api = (url: string) => new URL(url).pathname.startsWith("/api/");
  page.on("request", (r) => {
    if (!api(r.url())) return;
    t.open += 1;
    t.last = Date.now();
  });
  const done = (url: string) => {
    if (!api(url)) return;
    t.open = Math.max(0, t.open - 1);
    t.last = Date.now();
  };
  page.on("requestfinished", (r) => {
    done(r.url());
  });
  page.on("requestfailed", (r) => {
    done(r.url());
  });
}

/**
 * Loaded content (V-42): the API has been quiet for 600 ms (longer than the 300 ms skeleton delay of
 * components/states.tsx), no loading region is left, and `ready`, when given, is visible.
 */
async function settle(page: Page, ready?: Locator): Promise<void> {
  if (ready !== undefined) await expect(ready).toBeVisible();
  const t = traffic.get(page);
  if (t !== undefined) {
    await expect
      .poll(() => t.open === 0 && Date.now() - t.last >= 600, {
        message: "the page's API requests settle",
        timeout: 20_000,
        intervals: [100],
      })
      .toBe(true);
  }
  await expect(page.locator('[aria-busy="true"], [data-state="loading"]')).toHaveCount(0);
}

/**
 * Capture the current screen in both themes; a page in full length, a dialog as the viewport shows it.
 * `ready` is the content the capture waits for; `live` skips the quiet-API wait for a screen that polls
 * on purpose (the demo load).
 */
async function shoot(
  page: Page,
  name: string,
  kind: Shot["kind"] = "page",
  { ready, live = false }: { ready?: Locator; live?: boolean } = {},
): Promise<void> {
  if (kind === "dialog")
    await expect(page.getByRole("dialog").or(page.getByRole("alertdialog"))).toBeVisible();
  if (live) {
    if (ready !== undefined) await expect(ready).toBeVisible();
  } else {
    await settle(page, ready);
  }
  const n = shots.length + 1;
  const stem = `${String(n).padStart(2, "0")}-${name}`;
  const files = { light: `${stem}-light.png`, dark: `${stem}-dark.png` };
  for (const scheme of SCHEMES) {
    await page.emulateMedia({ colorScheme: scheme });
    await expect(page.locator("html")).toHaveAttribute("data-theme", scheme);
    await page.screenshot({
      path: join(OUT, files[scheme]),
      fullPage: kind === "page",
      animations: "disabled",
    });
  }
  await page.emulateMedia({ colorScheme: "light" });
  shots.push({
    n,
    name,
    kind,
    url: new URL(page.url()).pathname + new URL(page.url()).search,
    files,
  });
}

async function heading(page: Page, name: string | RegExp): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

/** Open a signed-in page, wait for its heading and its data, and capture it. */
async function visit(page: Page, path: string, name: string): Promise<void> {
  await page.goto(path);
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  await shoot(page, name);
}

/**
 * P24.04 (G-VISUAL): every state of the Approvals inbox and the reject sheet in both
 * themes. The walk's instance has no proposal or held write, so the inbox reads are routed to the
 * synthetic answers of e2e/inbox-fixture.ts for the walk's first project, then unrouted.
 */
async function captureInboxStates(page: Page): Promise<void> {
  const projects = (await (await page.request.get("/api/projects")).json()) as {
    project_id: string;
    name: string;
  }[];
  const project = projects.at(0);
  if (project === undefined) throw new Error("the walk created no project");
  const fixture = inboxFixture(project.project_id, project.name);
  const list = /\/api\/actions(\?.*)?$/;
  const review = /\/api\/actions\/proposals\/prop_inbox$/;
  const held = /\/api\/projects\/([^/]+)\/memory\/proposals$/;
  const settings = /\/api\/actions\/settings$/;
  // P24.52: the walk's own write settings, with the synthetic campaign names of `conn-capture` merged in
  await page.route(settings, async (route) => {
    const real = (await (await route.fetch()).json()) as {
      platforms: { platform: string; accounts: unknown[] }[];
    };
    const google = real.platforms.find((p) => p.platform === "google_ads");
    if (google !== undefined) google.accounts = [...google.accounts, captureAccount()];
    else {
      real.platforms.push({
        platform: "google_ads",
        constraints: [],
        actions: [],
        accounts: [captureAccount()],
        connectable: false,
        demo: false,
      } as (typeof real.platforms)[number]);
    }
    return route.fulfill({ json: real });
  });
  await page.route(list, (route) => route.fulfill({ json: fixture.list }));
  await page.route(review, (route) => route.fulfill({ json: fixture.review }));
  await page.route(held, (route) => {
    const id = held.exec(new URL(route.request().url()).pathname)?.[1] ?? "";
    const mine = decodeURIComponent(id) === project.project_id;
    return route.fulfill({
      json: {
        provenance: "provenance: capture",
        project_id: id,
        proposals: mine ? fixture.memory : [],
      },
    });
  });
  // one capture per state, named approvals-<state name>: approvals-pending, approvals-blocked-stale (a stale
  // refusal with its staleness read-back), approvals-blocked-guardrail (a guardrail refusal, P24.49),
  // approvals-expired, approvals-applied, approvals-apply-failed, approvals-read-back-mismatch,
  // approvals-unknown, approvals-partially-applied and approvals-rejected. P25.40: an open item (pending,
  // unknown) is listed under Pending only; under History its deep link showed another item
  for (const state of INBOX_STATES) {
    await visit(page, inboxStatePath(state), `approvals-${state.name}`);
  }
  const memoryItem = `memory.${project.project_id}.mp_capture`;
  await visit(
    page,
    `/actions?kind=memory&item=${encodeURIComponent(memoryItem)}`,
    "approvals-held-memory-edit",
  );
  await visit(page, `/actions?item=${DECISION_ITEM}`, "approvals-inbox");
  const { detail: region, approve, reject, rejectSheet } = INBOX_SELECTORS;
  const detail = page.getByRole(region.role, { name: region.name });
  // P24.52: the detail is titled with the synced campaign name; the inbox has no apply dialog any more
  await expect(detail.getByRole("heading", { level: 2 })).toContainText(CAMPAIGN_NAMES[0]);
  // P25.40: ad account changes are off on the walk's instance, so the primary is a disabled button
  await expect(detail.getByRole(approve.role, { name: approve.name })).toBeDisabled();
  await detail.getByRole(reject.role, { name: reject.name }).click();
  await shoot(page, "sheet-approvals-reject", "dialog");
  await closeDialog(page, page.getByRole(rejectSheet.role, { name: rejectSheet.name }));
  await page.unroute(settings);
  await page.unroute(list);
  await page.unroute(review);
  await page.unroute(held);
}

async function closeDialog(page: Page, dialog: Locator): Promise<void> {
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
}

function discovered(source: string | undefined) {
  const parts =
    source === "google_ads"
      ? GADS_CUSTOMERS.map((c) => ({
          selector_type: "ad_account",
          selector_value: c.id,
          label: c.label,
          name: c.name,
          detail: c.detail,
        }))
      : [{ selector_type: "rc_project", selector_value: RC_PROJECT.id, label: RC_PROJECT.label }];
  return {
    ok: true,
    parts: parts.map((p) => ({ ...p, project_id: null, project_name: null })),
    error: null,
  };
}

async function walkSetup(page: Page): Promise<void> {
  await page.goto("/");
  await heading(page, "Welcome");
  await shoot(page, "setup-welcome");
  await page.getByRole("button", { name: "Start setup" }).click();

  await heading(page, "Admin password");
  await shoot(page, "setup-admin-password");
  await fillSetupCode(page);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Repeat the password").fill(PASSWORD);
  await page.getByRole("button", { name: "Save password" }).click();
  await expect(page.getByText("The password is saved and you are signed in.")).toBeVisible();
  await heading(page, "Secure your account");
  await shoot(page, "setup-two-factor-offer");
  await page.getByRole("button", { name: "Skip for now" }).click();

  // the fresh instance generates its key, so the download path shows
  await heading(page, "Encryption key");
  await shoot(page, "setup-encryption-key");
  await page.getByRole("button", { name: "Skip backup…" }).click();
  await shoot(page, "dialog-skip-backup", "dialog");
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download key file" }).click(),
  ]);
  await page.getByLabel("I saved the key file somewhere other than this server").check();
  await shoot(page, "setup-encryption-key-saved");
  await page.getByRole("button", { name: "Download again" }).click();
  await shoot(page, "dialog-download-key-again", "dialog");
  await closeDialog(page, page.getByRole("dialog"));
  await page.getByRole("button", { name: "Continue" }).click();

  // P13.22 (V-13): how to start comes right after the key
  await heading(page, "Let your agent set up MIA");
  await shoot(page, "setup-demo-or-your-apps");
  await page.getByText("Set up by hand", { exact: true }).click(); // P24.11: the by-hand steps sit collapsed
  await page.getByRole("button", { name: "Set up my apps" }).click();

  await heading(page, "First project");
  await shoot(page, "setup-first-project");
  await page.getByLabel("Project name", { exact: true }).fill("Snap Notes");
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("button", { name: "Add app" }).click();
  const app = page.getByRole("dialog", { name: "Add app" });
  await shoot(page, "dialog-add-app", "dialog");
  await app.getByLabel("App name").fill("Snap Notes");
  await app.getByLabel("Bundle ID").fill("com.example.snapnotes");
  await shoot(page, "dialog-add-app-filled", "dialog");
  await app.getByRole("button", { name: "Add app" }).click();
  await expect(app).toHaveCount(0);
  await expect(page.getByText("com.example.snapnotes")).toBeVisible();
  await shoot(page, "setup-first-project-with-app");
  await page.getByRole("button", { name: "Continue" }).click();

  await heading(page, "Sources");
  await expect(page.getByRole("searchbox", { name: "Search sources" })).toBeVisible();
  await shoot(page, "setup-sources");
  await page.getByRole("button", { name: /^Connect RevenueCat/ }).click();
  const source = page.getByRole("dialog", { name: "Connect RevenueCat" });
  await shoot(page, "dialog-connect-revenuecat", "dialog");
  await source.getByRole("button", { name: /How to get the key/ }).click();
  await shoot(page, "dialog-connect-revenuecat-guide", "dialog");
  await source.getByLabel(/^Secret API key \(v2\)/).fill(RC_KEY);
  await source.getByRole("button", { name: "Test and save" }).click();
  // P13.20 (V-04): a project-only source belongs to this project, so it goes Connect → Done;
  // P11.17: "Connected · key works" shows for a second, then the dialog closes by itself
  await expect(source.getByText("Connected · key works")).toBeVisible();
  await shoot(page, "dialog-connect-revenuecat-done", "dialog");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Manage RevenueCat/ })).toBeVisible();
  // P24.30: the faked Test and save runs no discovery, so the walk marks the faked RevenueCat project for
  // Snap Notes the way the owner would; the captures then show a reachable state, never a binding wait
  await page.getByRole("button", { name: /^Manage RevenueCat/ }).click();
  const manageRc = page.getByRole("dialog", { name: "Manage RevenueCat" });
  await manageRc.getByRole("button", { name: "Find apps and campaigns" }).click();
  await manageRc.getByRole("button", { name: `Add to Snap Notes: ${RC_PROJECT.label}` }).click();
  await expect(manageRc.getByRole("row", { name: /Snap Notes \(RevenueCat\)/ })).toContainText(
    "This project",
  );
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await shoot(page, "setup-sources-connected");
  await page.getByRole("button", { name: "Continue" }).click();

  await heading(page, "GitHub");
  await shoot(page, "setup-github");
  await page.getByRole("button", { name: "Skip for now" }).click();

  await heading(page, "Keep your agent connected");
  await shoot(page, "setup-connect-your-agent");
  await page.getByRole("button", { name: "Create token" }).click();
  await expect(page.getByText("Copy this token now. You can't view it again.")).toBeVisible();
  await shoot(page, "setup-agent-token");
  await page.getByRole("button", { name: "Finish setup" }).click();

  await heading(page, "Done");
  await shoot(page, "setup-done");
}

/**
 * P13.24: connect the shared Google Ads account, then discover two customer accounts and assign one. An
 * OAuth source signs in on Done before it can discover (P13 review r1); the walk cannot leave for Google,
 * so it reopens the source in Manage, where the faked discovery stands in for the signed-in account.
 */
async function walkGoogleAds(page: Page, p: string): Promise<void> {
  const catalog = page.getByRole("region", { name: "Source catalog" });
  await catalog.getByRole("button", { name: /^Connect Google Ads/ }).click();
  const dialog = page.getByRole("dialog", { name: "Connect Google Ads" });
  await shoot(page, "dialog-connect-google-ads", "dialog");
  // the dialog opens on "Service account JSON"; the walk signs in with the OAuth client
  await dialog
    .getByRole("group", { name: "Authentication method" })
    .getByRole("button", { name: "OAuth client" })
    .click();
  await dialog.getByLabel(/^OAuth client ID/).fill(GADS.clientId);
  await dialog.getByLabel(/^OAuth client secret/).fill(GADS.clientSecret);
  await dialog.getByLabel(/^Google Ads customer ID/).fill(GADS.customerId);
  await dialog.getByRole("button", { name: "Save and continue" }).click();
  await expect(dialog.getByRole("button", { name: "Sign in with Google" })).toBeVisible();
  await shoot(page, "dialog-google-ads-done", "dialog");
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);

  await catalog.getByRole("button", { name: /^Manage Google Ads/ }).click();
  const manage = page.getByRole("dialog", { name: "Manage Google Ads" });
  await shoot(page, "dialog-google-ads-assign", "dialog");
  await manage.getByRole("button", { name: "Find apps and campaigns" }).click();
  const table = manage.getByRole("table");
  await shoot(page, "dialog-google-ads-two-customers", "dialog", {
    ready: table.getByRole("row").nth(GADS_CUSTOMERS.length),
  });
  await manage
    .getByRole("button", { name: new RegExp(`^Add to .+: ${GADS_CUSTOMERS[0]?.name ?? ""}$`) })
    .click();
  await expect(table.getByRole("row", { name: /Snap Notes Ads/ })).toContainText("This project");
  await shoot(page, "dialog-google-ads-assigned", "dialog");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page).toHaveURL(new RegExp(`${p}/sources$`));
  const connected = page.getByRole("list", { name: "Connected to this project" });
  await expect(connected).toContainText("Google Ads");
  await expect(connected).toContainText("123-456-7890");
  await shoot(page, "project-sources-with-google-ads");
}

/** P13.18's readiness states under the faked scheduler clock, on the connection page and the project. */
async function walkReadiness(page: Page, fake: Fake, p: string): Promise<void> {
  const connections = (await (await page.request.get("/api/connections")).json()) as {
    connection_id: string;
    source: string;
  }[];
  const rc = connections.find((c) => c.source === "revenuecat");
  if (rc === undefined) throw new Error("the setup connected no RevenueCat");
  await page.clock.setFixedTime(CLOCK);
  for (const readiness of ["queued", "running", "available"] as const) {
    fake.readiness = readiness;
    await visit(page, `/connections/${rc.connection_id}`, `readiness-${readiness}-connection`);
    await visit(page, `${p}/sources`, `readiness-${readiness}-project-sources`);
    await visit(page, `${p}/overview`, `readiness-${readiness}-project-overview`);
  }
  // P15.06: one open sync error in the red section, two resolved ones folded below it, then unfolded
  fake.errors = syncErrors(CLOCK);
  await visit(page, `/connections/${rc.connection_id}`, "sync-errors-open-and-resolved");
  await page.getByRole("button", { name: /^Resolved sync errors \(\d+\)$/ }).click();
  await shoot(page, "sync-errors-resolved-unfolded", "page", {
    ready: page.getByRole("list", { name: "Resolved sync errors" }),
  });
  fake.errors = null;
  fake.readiness = null;
}

/** P15.06: an open missing-day refill error and two errors a later success or test resolved. */
function syncErrors(clock: Date) {
  const at = (minutes: number) => new Date(clock.getTime() - minutes * 60_000).toISOString();
  return [
    {
      stream: "customers",
      kind: "gap_fill",
      window_start: "2026-11-01",
      window_end: "2026-11-01",
      failed_at: at(30),
      error: "500 internal error",
      error_kind: "pull",
      resolved_at: null,
    },
    {
      stream: "subscriptions",
      kind: "pull",
      window_start: null,
      window_end: null,
      failed_at: at(180),
      error: "401 token rejected",
      error_kind: "auth",
      resolved_at: at(120),
    },
    {
      stream: "customers",
      kind: "pull",
      window_start: null,
      window_end: null,
      failed_at: at(300),
      error: "503 try later",
      error_kind: "pull",
      resolved_at: at(240),
    },
  ];
}

async function walkPages(page: Page, fake: Fake): Promise<void> {
  const projects = (await (await page.request.get("/api/projects")).json()) as {
    project_id: string;
  }[];
  if (projects.length === 0) throw new Error("the setup created no project");
  const project = projects[0].project_id;
  const p = `/projects/${project}`;

  await visit(page, "/", "home");
  await visit(page, "/projects", "projects");
  await visit(page, `${p}/overview`, "project-overview");
  await visit(page, `${p}/sources`, "project-sources");
  // P13.20: a connected source is a row of "Connected to this project"; Manage is in its menu
  await page.getByRole("button", { name: "More for RevenueCat" }).click();
  await page.getByRole("menuitem", { name: "Manage" }).click();
  await shoot(page, "dialog-manage-revenuecat", "dialog");
  await closeDialog(page, page.getByRole("dialog"));
  await walkGoogleAds(page, p);
  await visit(page, `${p}/apps`, "project-apps");
  await page.getByRole("button", { name: /^Edit Snap Notes/ }).click();
  await shoot(page, "dialog-edit-app", "dialog");
  await closeDialog(page, page.getByRole("dialog"));
  await visit(page, `${p}/repos`, "project-repositories");
  await visit(page, `${p}/skan`, "project-skan");
  // P19.01: a new project's memory is empty (the "Start with…" cards)
  await visit(page, `${p}/memory`, "project-memory-empty");
  await visit(page, `${p}/settings`, "project-settings");

  await visit(page, "/connections", "connections");
  await page.getByRole("button", { name: "Connect a source" }).click();
  // V-42: the catalog's list, not only "no aria-busy"
  await shoot(page, "dialog-connect-a-source", "dialog", {
    ready: page.getByRole("dialog").getByRole("list", { name: "Sources" }),
  });
  await closeDialog(page, page.getByRole("dialog"));
  const connections = (await (await page.request.get("/api/connections")).json()) as {
    connection_id: string;
  }[];
  for (const [i, c] of connections.entries()) {
    await visit(page, `/connections/${c.connection_id}`, `connection-${String(i + 1)}`);
  }
  await visit(page, "/connections/unassigned", "needs-project-assignment");
  await visit(page, "/data", "data");

  await visit(page, "/actions", "approvals");
  await captureInboxStates(page);
  // P24.01 (ADR-0060): the Projects list's own path and the Activity page of the new sidebar
  await visit(page, "/projects", "projects-list");
  await visit(page, "/activity", "activity");
  await visit(page, "/actions/guardrails", "guardrails");
  await page.getByRole("switch", { name: /Allow ad account changes/ }).click();
  await shoot(page, "dialog-allow-ad-account-changes", "dialog");
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);

  // P24.06 (ADR-0060): two tabs (the Recent calls tab moved to Activity); token rows with expiry and last
  // call, and the revoke dialog that names who stops and the last call, Cancel focused
  await visit(page, "/agents", "agents-connect-your-agent");
  await page.getByRole("tab", { name: "Access tokens" }).click();
  await page.waitForLoadState("networkidle");
  await shoot(page, "agents-access-tokens");
  await page
    .getByRole("list", { name: "Tokens" })
    .getByRole("button", { name: /^Revoke / })
    .first()
    .click();
  await shoot(page, "dialog-revoke-token", "dialog");
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);

  for (const section of ["general", "system", "security", "backups", "repos", "logs", "about"]) {
    await visit(page, `/settings/${section}`, `settings-${section}`);
  }
  await visit(page, "/does-not-exist", "page-not-found");
  // last, so the fixed page clock touches no other capture
  await walkReadiness(page, fake, p);

  // signed out: the sign-in page
  await page.context().clearCookies();
  await page.goto("/");
  await heading(page, "Sign in to MIA");
  await shoot(page, "sign-in");
}

/** P13.24: the demo path on its own fresh instance: the demo choice, the real load, agent, projects. */
async function walkDemo(page: Page): Promise<void> {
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
  await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download key file" }).click(),
  ]);
  await page.getByLabel("I saved the key file somewhere other than this server").check();
  await page.getByRole("button", { name: "Continue" }).click();

  await heading(page, "Let your agent set up MIA");
  await page.getByRole("button", { name: "Try with demo data" }).click();
  // the load polls every second on purpose, so this one capture does not wait for a quiet API
  await shoot(page, "demo-loading", "page", {
    ready: page.getByText(/^Loading demo data/),
    live: true,
  });
  await expect(page.getByText(/^The demo data is loaded/)).toBeVisible({
    timeout: DEMO_LOAD_TIMEOUT,
  });
  await shoot(page, "demo-loaded");
  await page.getByRole("button", { name: "Continue" }).click();

  await heading(page, "Keep your agent connected");
  await shoot(page, "demo-connect-your-agent");
  await page.getByRole("button", { name: "Create token" }).click();
  await expect(page.getByText("Copy this token now. You can't view it again.")).toBeVisible();
  await shoot(page, "demo-agent-token");
  await page.getByRole("button", { name: "Finish setup" }).click();
  await heading(page, "Done");
  await shoot(page, "demo-done");

  await visit(page, "/", "demo-home");
  await visit(page, "/projects", "demo-projects");
  // P20.05 (J-19 c): the sidebar's width on the Projects page, which the Data page keeps
  const projectsSidebar = await sidebarWidth(page);
  await expect(page.getByRole("list", { name: "Projects" }).locator(":scope > li")).toHaveCount(3);
  const projects = (await (await page.request.get("/api/projects")).json()) as {
    project_id: string;
  }[];
  if (projects.length === 0) throw new Error("the demo load created no project");
  const first = projects[0].project_id;
  await visit(page, `/projects/${first}/overview`, "demo-project-overview");
  await visit(page, `/projects/${first}/sources`, "demo-project-sources");
  // P19.01: the demo seeds one project's memory (DEMO_MEMORY_PROJECT); its index, then the ads hub in the
  // reader. P22.01: the project is found through the API, so the demo names live only in mia.demo.identity.
  let seeded: string | undefined;
  for (const { project_id } of projects) {
    const memory = (await (
      await page.request.get(`/api/projects/${project_id}/memory`)
    ).json()) as { notes: unknown[] };
    if (memory.notes.length > 0) {
      seeded = project_id;
      break;
    }
  }
  if (seeded === undefined) throw new Error("the demo load seeded no project memory");
  const memoryPage = `/projects/${seeded}/memory`;
  await visit(page, memoryPage, "demo-project-memory");
  await visit(page, `${memoryPage}?note=ads`, "demo-project-memory-note");
  // P19.02: the editor of the ads hub, then a real conflict: a second tab saves the hub first
  const editing = `${memoryPage}?note=ads&edit=true`;
  await visit(page, editing, "demo-project-memory-editor");
  const body = page.getByRole("textbox", { name: "Body" });
  await body.fill(
    `${await body.inputValue()}\n- Pause the TikTok test until new creatives land.\n`,
  );
  const other = await page.context().newPage();
  await other.goto(editing);
  const otherBody = other.getByRole("textbox", { name: "Body" });
  await otherBody.fill(
    `${await otherBody.inputValue()}\n- Meta budget moved to the weekend campaigns.\n`,
  );
  await other.getByRole("button", { name: "Save" }).click();
  await expect(other.getByRole("article", { name: "Ads" })).toBeVisible();
  await other.close();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(
    page.getByRole("heading", { name: "The note changed while you edited it" }),
  ).toBeVisible();
  await shoot(page, "demo-project-memory-conflict");
  // P19.03: the ads hub's history drawer, its newest change from the other tab diffed side by side
  await page.goto(`${memoryPage}?note=ads&history=true`);
  await shoot(page, "demo-project-memory-history", "dialog", {
    ready: page.getByRole("list", { name: "Revisions" }),
  });
  // P19.04: the review queue (the demo's agent-written notes wait for a confirm)
  await visit(page, `${memoryPage}?review=true`, "demo-project-memory-review");
  await visit(page, "/connections", "demo-connections");
  // P20.05: the explorer's three tabs on the demo-loaded instance. Unlike the other captures, these
  // also assert the spec's acceptance on real demo data (data-explorer.spec.ts proves it on a fixture):
  // each tab fits in two screens at 1440x900, the sidebar is as wide as on the Projects page, and axe
  // finds nothing serious or critical.
  for (const [path, name] of [
    ["/data", "demo-data"],
    ["/data?tab=freshness", "demo-data-freshness"],
    ["/data?tab=sql", "demo-data-sql"],
  ] as const) {
    await visit(page, path, name);
    expect(await pageHeight(page), `${name}: page height`).toBeLessThanOrEqual(2 * VIEWPORT.height);
    expect(await sidebarWidth(page), `${name}: sidebar width`).toBe(projectsSidebar);
    expect(await blockingFindings(page), `${name}: axe`).toEqual([]);
  }
}

async function pageHeight(page: Page): Promise<number> {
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

/** Every capture of `from` on exists in both themes at 1440 CSS pixels wide, and the themes differ. */
function checkShots(from: number): void {
  for (const shot of shots.slice(from)) {
    const light = readFileSync(join(OUT, shot.files.light));
    const dark = readFileSync(join(OUT, shot.files.dark));
    for (const png of [light, dark]) {
      const image = decodePng(png);
      expect(image.width, shot.name).toBe(VIEWPORT.width);
      expect(image.height, shot.name).toBeGreaterThanOrEqual(VIEWPORT.height);
    }
    expect(light.equals(dark), `${shot.name}: light and dark are identical`).toBe(false);
  }
}

// one worker, in order: the shots share one numbering and one manifest
test.describe.configure({ mode: "serial" });

test.beforeAll(() => {
  mkdirSync(OUT, { recursive: true });
});

test("captures every page and dialog in light and dark", async ({ page }) => {
  trackApi(page);
  const fake = await fakeProviderApi(page, { clock: CLOCK, discovered });
  try {
    await walkSetup(page);
    await walkPages(page, fake);
  } finally {
    // P20.01: a step that would call a provider fails the walk with that step, not with its timeout
    expectOffline(fake);
  }
  checkShots(0);
});

test("captures the demo path in light and dark", async ({ browser }) => {
  const context = await browser.newContext({
    baseURL: DEMO_URL,
    viewport: VIEWPORT,
    deviceScaleFactor: 1,
    acceptDownloads: true,
  });
  context.setDefaultTimeout(30_000);
  const page = await context.newPage();
  trackApi(page);
  const fake = await fakeProviderApi(page, { clock: CLOCK, discovered });
  const from = shots.length;
  try {
    await walkDemo(page);
  } finally {
    await context.close();
    expectOffline(fake);
  }
  checkShots(from);
});

test.afterAll(() => {
  writeFileSync(
    join(OUT, "manifest.json"),
    `${JSON.stringify(
      {
        created_at: new Date().toISOString(),
        viewport: VIEWPORT,
        device_scale_factor: 1,
        schemes: SCHEMES,
        note: "Pages are full length at 1440 CSS px wide; dialogs show the 1440x900 viewport. In a full-length page the fixed sidebar covers only the first 900 px (a capture artifact). RevenueCat's Test and save, test and discovery and the Google Ads discovery answers are faked; no request reached a provider or left the machine. The readiness-* captures show RevenueCat's data readiness as rewritten by the harness under a fixed page clock (the faked scheduler clock). The demo-* captures come from a second fresh instance with the real demo load.",
        scheduler_clock: CLOCK.toISOString(),
        shots,
      },
      null,
      2,
    )}\n`,
  );
  console.log(`captures: ${String(shots.length * SCHEMES.length)} files in ${OUT}`);
});
