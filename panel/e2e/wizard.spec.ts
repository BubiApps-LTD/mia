// SPDX-License-Identifier: AGPL-3.0-only

import { readFile } from "node:fs/promises";

import { expect, type Page, test } from "@playwright/test";

import { blockingFindings } from "./axe";

// P2.11: the first-launch wizard end to end in demo mode against a real MIA (docs/panel/panel.md#setup-wizard-
// first-launch). Every step is audited with axe in a real browser, so colour contrast is judged too.

const PASSWORD = "e2e-wizard-password-0001";
const DEMO_LOAD_TIMEOUT = 240_000;

async function expectStep(page: Page, number: number, name: string): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  await expect(page.getByText(`MIA setup · Step ${String(number)} of 9`)).toBeVisible();
  expect(await blockingFindings(page), `axe on step ${String(number)} (${name})`).toEqual([]);
}

test("the setup wizard completes end to end in demo mode", async ({ page }) => {
  // A fresh install sends the owner to the wizard.
  await page.goto("/");
  await expect(page).toHaveURL(/\/setup(\?step=1)?$/);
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

  // 3. Encryption key (contract B, ADR-0034): a generated key is downloaded, then confirmed; a supplied one
  // (the smoke container's Docker secret) has nothing to download.
  await expectStep(page, 3, "Encryption key");
  const download = page.getByRole("button", { name: "Download key file" });
  if (await download.isVisible()) {
    const box = page.getByLabel("I saved the key file somewhere other than this server");
    await expect(box).toBeDisabled();
    await expect(page.getByRole("button", { name: "Continue" })).toBeDisabled();
    const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
    expect(file.suggestedFilename()).toBe("mia_master_key");
    expect((await readFile(await file.path())).length).toBe(32);
    await expect(page.getByText(/Your browser should have saved/)).toBeVisible();
    await box.check();
  } else {
    await expect(page.getByText(/You supplied the encryption key file/)).toBeVisible();
  }
  await page.getByRole("button", { name: "Continue" }).click();

  // 4. The first project comes before the demo-or-source choice (P13.06).
  await expectStep(page, 4, "First project");
  await page.getByLabel("Project name", { exact: true }).fill("Snap Notes");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("button", { name: "Add app" })).toBeVisible();
  await page.getByRole("button", { name: "Continue" }).click();

  // 5. Demo data: loaded in the background next to the project while the page polls.
  await expectStep(page, 5, "Demo or your data");
  await page.getByRole("button", { name: "Try with demo data" }).click();
  await expect(page.getByText(/^The demo data is loaded/)).toBeVisible({
    timeout: DEMO_LOAD_TIMEOUT,
  });
  expect(await blockingFindings(page), "axe after the demo load").toEqual([]);
  await page.getByRole("button", { name: "Continue" }).click();

  // Steps 6-7 are skipped in demo mode: the demo data brings its own projects and sources.
  await expectStep(page, 8, "Connect your agent");
  const progress = page.getByRole("navigation", { name: "Setup progress" });
  await expect(progress.getByText("(skipped in demo mode)")).toHaveCount(2);
  // Back goes to the choice and never deletes anything; browser Back stays in the wizard
  await page.getByRole("button", { name: "Back" }).click();
  await expectStep(page, 5, "Demo or your data");
  await page.goBack();
  await expectStep(page, 8, "Connect your agent");
  await expect(page.getByRole("button", { name: "Finish setup" })).toBeDisabled();
  // P13.21: the Agents flow: where the agent runs, the client, a token named after both, the steps
  await expect(page.getByLabel("Token name")).toHaveValue("Claude Desktop on this server");
  await page
    .getByRole("group", { name: "Client" })
    .getByText("Claude Code", { exact: true })
    .click();
  await expect(page.getByRole("button", { name: "Copy Claude Code command" })).toBeDisabled();
  await page.getByRole("button", { name: "Create token" }).click();
  await expect(page.getByText("Copy this token now. You can't view it again.")).toBeVisible();
  await expect(page.getByRole("region", { name: "Claude Code command" })).toContainText("/mcp");
  await expect(page.getByRole("button", { name: "Copy Claude Code command" })).toBeEnabled();
  expect(await blockingFindings(page), "axe with the agent token shown").toEqual([]);
  await page.getByRole("button", { name: "Finish setup" }).click();

  // 9. Done: one checklist; a token is not yet a connected agent. The panel opens on the demo projects.
  await expectStep(page, 9, "Done");
  const checklist = page.getByRole("region", { name: "Setup checklist" });
  await expect(checklist).toContainText("Snap Notes");
  await expect(checklist).toContainText("Token created · waiting for your agent's first call");
  await page.getByRole("link", { name: "Go to projects" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  // the cards only: each card holds its own nested lists (apps, source marks; P13.08)
  await expect(page.getByRole("list", { name: "Projects" }).locator(":scope > li")).toHaveCount(4);
  expect(await blockingFindings(page), "axe on the projects page").toEqual([]);

  // A reload of /setup resumes at the last step instead of starting over.
  await page.goto("/setup");
  await expectStep(page, 9, "Done");
});
