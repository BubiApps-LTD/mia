// SPDX-License-Identifier: AGPL-3.0-only

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { expect, type Locator, type Page, test } from "@playwright/test";

import { decodePng } from "./png";

// P13.15: the screen capture harness for the persona verification tour and the G-JUDGE gate. It runs only
// with MIA_CAPTURE=1 (`pnpm capture`), on a fresh instance of its own (scripts/e2e-server.sh, a new data
// folder and key), and walks setup → first project → app → source → agent token, then every signed-in
// page and the sign-in page. Every page and dialog is captured at 1440x900 CSS pixels and DPR 1 in light
// and dark into a git-ignored folder (panel/captures/<UTC time>/, or MIA_CAPTURE_DIR), with a
// manifest.json. The source is RevenueCat: the panel saves its credential in the real backend, and the
// provider's API is faked (page.route on the connection test and discovery), so nothing leaves the machine.
// Captures are not assertions about the design; the walk fails only when a step it needs is missing.

const SCHEMES = ["light", "dark"] as const;
const PANEL = join(import.meta.dirname, "..");
const STAMP = new Date().toISOString().replace(/[:.]/g, "-");
const OUT = process.env["MIA_CAPTURE_DIR"] || join(PANEL, "captures", STAMP);
const VIEWPORT = { width: 1440, height: 900 };

const PASSWORD = "capture-fixture-password-0001";
// synthetic, matches RevenueCat's key pattern; it only ever reaches the local vault of the fresh instance
const RC_KEY = "sk_capturefixture0001";
const RC_PROJECT = { id: "proj1a2b3c4d", label: "Snap Notes (RevenueCat)" };

interface Shot {
  n: number;
  name: string;
  kind: "page" | "dialog";
  url: string;
  files: Record<(typeof SCHEMES)[number], string>;
}

const shots: Shot[] = [];

/** Capture the current screen in both themes; a page in full length, a dialog as the viewport shows it. */
async function shoot(page: Page, name: string, kind: Shot["kind"] = "page"): Promise<void> {
  if (kind === "dialog")
    await expect(page.getByRole("dialog").or(page.getByRole("alertdialog"))).toBeVisible();
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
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

async function closeDialog(page: Page, dialog: Locator): Promise<void> {
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
}

/** A JSON value with every tested connection's "untested" status shown as the fake test left it. */
function mirrorTests(value: unknown, tested: Set<string>): unknown {
  if (Array.isArray(value)) return value.map((v) => mirrorTests(v, tested));
  if (value === null || typeof value !== "object") return value;
  const entries = Object.entries(value).map(([k, v]) => [k, mirrorTests(v, tested)] as const);
  const object = Object.fromEntries(entries) as Record<string, unknown>;
  const id = object["connection_id"];
  if (typeof id === "string" && tested.has(id) && object["status"] === "untested") {
    object["status"] = "active";
  }
  return object;
}

/**
 * The provider's side of the connection: a passing test and one RevenueCat project to assign. The backend
 * never saw that test, so its reads still say "untested"; they are shown with the status the test gave.
 */
async function fakeProviderApi(page: Page): Promise<void> {
  const tested = new Set<string>();
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const call = /^\/api\/connections\/([^/]+)\/(test|discover)$/.exec(url.pathname);
    if (request.method() === "POST" && call !== null) {
      const [, id = "", kind] = call;
      tested.add(id);
      const body =
        kind === "test"
          ? { ok: true, message: "Reached 1 RevenueCat project.", error: null, status: "active" }
          : {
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
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
      return;
    }
    if (request.method() !== "GET" || tested.size === 0) {
      await route.continue();
      return;
    }
    const response = await route.fetch();
    const type = response.headers()["content-type"] ?? "";
    if (!type.includes("application/json")) {
      await route.fulfill({ response });
      return;
    }
    await route.fulfill({
      response,
      body: JSON.stringify(mirrorTests(await response.json(), tested)),
    });
  });
}

async function walkSetup(page: Page): Promise<void> {
  await page.goto("/");
  await heading(page, "Welcome");
  await shoot(page, "setup-welcome");
  await page.getByRole("button", { name: "Start setup" }).click();

  await heading(page, "Admin password");
  await shoot(page, "setup-admin-password");
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Repeat the password").fill(PASSWORD);
  await page.getByRole("button", { name: "Save password" }).click();
  await expect(page.getByText("The password is saved and you are signed in.")).toBeVisible();
  await shoot(page, "setup-two-factor-offer");
  await page.getByRole("button", { name: "Skip" }).click();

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

  await heading(page, "Demo or your data");
  await shoot(page, "setup-demo-or-your-data");
  await page.getByRole("button", { name: "Connect a source" }).click();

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
  await expect(source.getByText(/Assign what belongs to this project/)).toBeVisible();
  await shoot(page, "dialog-connect-revenuecat-tested", "dialog");
  await source.getByRole("button", { name: "Discover accounts and apps" }).click();
  const assign = source.getByRole("button", { name: `Assign ${RC_PROJECT.label} to this project` });
  await expect(assign).toBeVisible();
  await shoot(page, "dialog-connect-revenuecat-discovered", "dialog");
  await assign.click();
  await expect(source.getByRole("cell", { name: "This project", exact: true })).toBeVisible();
  await shoot(page, "dialog-connect-revenuecat-assigned", "dialog");
  await source.getByRole("button", { name: "Continue" }).click();
  await expect(source.getByText(/RevenueCat is connected/)).toBeVisible();
  await shoot(page, "dialog-connect-revenuecat-done", "dialog");
  await source.getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("button", { name: /^Manage RevenueCat/ })).toBeVisible();
  await shoot(page, "setup-sources-connected");
  await page.getByRole("button", { name: "Continue" }).click();

  await heading(page, "GitHub");
  await shoot(page, "setup-github");
  await page.getByRole("button", { name: "Skip for now" }).click();

  await heading(page, "Connect your agent");
  await shoot(page, "setup-connect-your-agent");
  await page.getByRole("button", { name: "Create token" }).click();
  await expect(
    page.getByText("Copy this token now. You cannot view it again after leaving this screen."),
  ).toBeVisible();
  await shoot(page, "setup-agent-token");
  await page.getByRole("button", { name: "Finish setup" }).click();

  await heading(page, "Done");
  await shoot(page, "setup-done");
}

async function walkPages(page: Page): Promise<void> {
  const projects = (await (await page.request.get("/api/projects")).json()) as {
    project_id: string;
  }[];
  if (projects.length === 0) throw new Error("the setup created no project");
  const project = projects[0].project_id;
  const p = `/projects/${project}`;

  await visit(page, "/", "projects");
  await visit(page, `${p}/overview`, "project-overview");
  await visit(page, `${p}/sources`, "project-sources");
  await page.getByRole("button", { name: /^Manage RevenueCat/ }).click();
  await shoot(page, "dialog-manage-revenuecat", "dialog");
  await closeDialog(page, page.getByRole("dialog"));
  await visit(page, `${p}/apps`, "project-apps");
  await page.getByRole("button", { name: /^Edit Snap Notes/ }).click();
  await shoot(page, "dialog-edit-app", "dialog");
  await closeDialog(page, page.getByRole("dialog"));
  await visit(page, `${p}/repos`, "project-repositories");
  await visit(page, `${p}/skan`, "project-skan");
  await visit(page, `${p}/settings`, "project-settings");

  await visit(page, "/connections", "connections");
  await page.getByRole("button", { name: "Connect a source" }).click();
  await shoot(page, "dialog-connect-a-source", "dialog");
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
  await visit(page, "/actions/guardrails", "guardrails");
  await page
    .getByRole("switch", { name: /Write master switch: allow approved changes to ad accounts/ })
    .click();
  await shoot(page, "dialog-allow-ad-account-changes", "dialog");
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);

  await visit(page, "/agents", "agents-connect-your-agent");
  for (const [tab, name] of [
    ["Access tokens", "agents-access-tokens"],
    ["Recent calls", "agents-recent-calls"],
  ] as const) {
    await page.getByRole("tab", { name: tab }).click();
    await page.waitForLoadState("networkidle");
    await shoot(page, name);
  }

  for (const section of ["general", "security", "backups", "repos", "logs", "about"]) {
    await visit(page, `/settings/${section}`, `settings-${section}`);
  }
  await visit(page, "/does-not-exist", "page-not-found");

  // signed out: the sign-in page
  await page.context().clearCookies();
  await page.goto("/");
  await heading(page, "Sign in to MIA");
  await shoot(page, "sign-in");
}

test("captures every page and dialog in light and dark", async ({ page }) => {
  mkdirSync(OUT, { recursive: true });
  await fakeProviderApi(page);
  await walkSetup(page);
  await walkPages(page);

  // every capture exists in both themes at 1440 CSS pixels wide, and the themes really differ
  for (const shot of shots) {
    const light = readFileSync(join(OUT, shot.files.light));
    const dark = readFileSync(join(OUT, shot.files.dark));
    for (const png of [light, dark]) {
      const image = decodePng(png);
      expect(image.width, shot.name).toBe(VIEWPORT.width);
      expect(image.height, shot.name).toBeGreaterThanOrEqual(VIEWPORT.height);
    }
    expect(light.equals(dark), `${shot.name}: light and dark are identical`).toBe(false);
  }
  writeFileSync(
    join(OUT, "manifest.json"),
    `${JSON.stringify(
      {
        created_at: new Date().toISOString(),
        viewport: VIEWPORT,
        device_scale_factor: 1,
        schemes: SCHEMES,
        note: "Pages are full length at 1440 CSS px wide; dialogs show the 1440x900 viewport. In a full-length page the fixed sidebar covers only the first 900 px (a capture artifact). The RevenueCat test and discovery answers are faked.",
        shots,
      },
      null,
      2,
    )}\n`,
  );
  console.log(`captures: ${String(shots.length * SCHEMES.length)} files in ${OUT}`);
});
