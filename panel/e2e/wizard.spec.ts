// SPDX-License-Identifier: AGPL-3.0-only

import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";

import { expect, type Page, test } from "@playwright/test";

// P2.11: the first-launch wizard end to end in demo mode against a real MIA (docs/panel/panel.md#setup-wizard-
// first-launch). Every step is audited with axe in a real browser, so colour contrast is judged too.

const AXE_PATH = createRequire(import.meta.url).resolve("axe-core");
// The WCAG 2.2 AA rule set of the unit audit (src/test/axe.ts).
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];
const PASSWORD = "e2e-wizard-password-0001";
const DEMO_LOAD_TIMEOUT = 240_000;

interface AxeFinding {
  id: string;
  impact: string | null;
  help: string;
  nodes: { html: string }[];
}

/** Critical and serious axe findings on the current page, one line each. */
async function blockingFindings(page: Page): Promise<string[]> {
  // The page's globals are reached through globalThis: this file is type-checked without the DOM library.
  if (!(await page.evaluate(() => "axe" in globalThis)))
    await page.addScriptTag({ path: AXE_PATH });
  const violations = await page.evaluate(async (tags) => {
    const axe = (globalThis as unknown as { axe: { run: (options: unknown) => Promise<unknown> } })
      .axe;
    // Without a context argument axe audits the whole document.
    const result = (await axe.run({
      runOnly: { type: "tag", values: tags },
      resultTypes: ["violations"],
    })) as { violations: AxeFinding[] };
    return result.violations;
  }, TAGS);
  return violations
    .filter((v) => v.impact === "critical" || v.impact === "serious")
    .map(
      (v) => `${v.impact ?? "?"} ${v.id}: ${v.help} -> ${v.nodes.map((n) => n.html).join(" | ")}`,
    );
}

async function expectStep(page: Page, number: number, name: string): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  await expect(page.getByText(`MIA setup · Step ${String(number)} of 9`)).toBeVisible();
  expect(await blockingFindings(page), `axe on step ${String(number)} (${name})`).toEqual([]);
}

test("the setup wizard completes end to end in demo mode", async ({ page }) => {
  // A fresh install sends the owner to the wizard.
  await page.goto("/");
  await expect(page).toHaveURL(/\/setup$/);
  await expectStep(page, 1, "Welcome");
  await page.getByRole("button", { name: "Start setup" }).click();

  // 2. Admin password; two-factor sign-in is optional and skipped here.
  await expectStep(page, 2, "Admin password");
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Repeat the password").fill(PASSWORD);
  await page.getByRole("button", { name: "Save password" }).click();
  await expect(page.getByText("The password is saved and you are signed in.")).toBeVisible();
  expect(await blockingFindings(page), "axe on the two-factor offer").toEqual([]);
  await page.getByRole("button", { name: "Skip" }).click();

  // 3. Master key: a generated key is downloaded exactly once; a supplied one (the smoke container's
  // Docker secret) has nothing to download.
  await expectStep(page, 3, "Master key");
  const download = page.getByRole("button", { name: "Download the master key" });
  if (await download.isVisible()) {
    const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
    expect(file.suggestedFilename()).toBe("mia_master_key");
    expect((await readFile(await file.path())).length).toBe(32);
    await expect(page.getByText("This was the only download.")).toBeVisible();
    await page.getByLabel("I have stored the key file in a safe place").check();
  } else {
    await expect(page.getByText(/You supplied the master key/)).toBeVisible();
  }
  await page.getByRole("button", { name: "Continue" }).click();

  // 4. Demo data: loaded in the background while the page polls.
  await expectStep(page, 4, "Demo or source");
  await page.getByRole("button", { name: "Try with demo data" }).click();
  await expect(page.getByText(/^The demo data is loaded/)).toBeVisible({
    timeout: DEMO_LOAD_TIMEOUT,
  });
  expect(await blockingFindings(page), "axe after the demo load").toEqual([]);
  await page.getByRole("button", { name: "Continue" }).click();

  // Steps 5-7 are skipped in demo mode: the demo data brings its own projects and sources.
  await expectStep(page, 8, "Connect your agent");
  const progress = page.getByRole("navigation", { name: "Setup progress" });
  await expect(progress.getByText("(skipped in demo mode)")).toHaveCount(3);
  await page.getByRole("button", { name: "Create a token" }).click();
  await expect(
    page.getByText("The token is shown only now; MIA keeps only its hash."),
  ).toBeVisible();
  await expect(page.getByText(/^Endpoint:/)).toContainText("/mcp");
  await expect(page.getByRole("heading", { level: 4, name: "Claude Code" })).toBeVisible();
  expect(await blockingFindings(page), "axe with the agent token shown").toEqual([]);
  await page.getByRole("button", { name: "Finish setup" }).click();

  // 9. Done: the panel opens on the demo projects.
  await expectStep(page, 9, "Done");
  await page.getByRole("link", { name: "Open the panel" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  await expect(page.getByRole("list", { name: "Projects" }).getByRole("listitem")).toHaveCount(3);
  expect(await blockingFindings(page), "axe on the projects page").toEqual([]);

  // A reload of /setup resumes at the last step instead of starting over.
  await page.goto("/setup");
  await expectStep(page, 9, "Done");
});
