// SPDX-License-Identifier: AGPL-3.0-only

import { readFile } from "node:fs/promises";

import { expect, type Page, test } from "@playwright/test";

import { blockingFindings } from "./axe";
import { fillSetupCode } from "./setup-code";

// P2.11: the first-launch wizard end to end in demo mode against a real MIA (docs/panel/panel.md#setup-wizard-
// first-launch). Every step is audited with axe in a real browser, so colour contrast is judged too.

const PASSWORD = "e2e-wizard-password-0001";
const DEMO_LOAD_TIMEOUT = 240_000;

// P24.36: the header counts the agent path (Welcome 1 to Done 6), not the `?step=` id
const AGENT_POSITION: Record<number, number> = { 1: 1, 2: 2, 3: 3, 4: 4, 8: 5, 9: 6 };

async function expectStep(page: Page, number: number, name: string): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  await expect(
    page.getByText(`MIA setup · Step ${String(AGENT_POSITION[number] ?? number)} of 6`),
  ).toBeVisible();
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
  await fillSetupCode(page);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Repeat the password").fill(PASSWORD);
  await page.getByRole("button", { name: "Save password" }).click();
  await expect(page.getByText("The password is saved and you are signed in.")).toBeVisible();
  // U-16: the two-factor offer has its own heading
  await expectStep(page, 2, "Secure your account");
  await page.getByRole("button", { name: "Skip for now" }).click();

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
    await expect(
      page.getByText(/MIA sent mia_master_key to your browser as a download/),
    ).toBeVisible();
    await box.check();
  } else {
    await expect(page.getByText(/You supplied the encryption key file/)).toBeVisible();
  }
  await page.getByRole("button", { name: "Continue" }).click();

  // 4. How to start comes right after the key (P13.22, V-13): demo data loads in the background while
  // the page polls, and no project of the owner's is created.
  await expectStep(page, 4, "Let your agent set up MIA");
  await page.getByRole("button", { name: "Try with demo data" }).click();
  await expect(page.getByText(/^The demo data is loaded/)).toBeVisible({
    timeout: DEMO_LOAD_TIMEOUT,
  });
  expect(await blockingFindings(page), "axe after the demo load").toEqual([]);
  await page.getByRole("button", { name: "Continue" }).click();

  // Steps 5-7 are skipped in demo mode: the demo data brings its own projects and sources.
  await expectStep(page, 8, "Keep your agent connected");
  const progress = page.getByRole("navigation", { name: "Setup progress" });
  // P13.27 (R-24): greyed with the reason, never struck through
  await expect(progress.getByText("Not needed for the demo")).toHaveCount(3);
  // Back goes to the choice and never deletes anything; browser Back stays in the wizard
  await page.getByRole("button", { name: "Back" }).click();
  await expectStep(page, 4, "Let your agent set up MIA");
  await page.goBack();
  await expectStep(page, 8, "Keep your agent connected");
  // P11.18: "Finish later" keeps the session and opens Projects; "Continue setup" returns to this step
  await page.getByRole("button", { name: "Finish later" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  // P24.02: Home is at /, Projects at /projects
  await expect(page).toHaveURL(/\/projects$/);
  const resume = page
    .getByRole("list", { name: "Setup steps" })
    .getByRole("link", { name: "Continue setup" });
  await expect(resume).toHaveAttribute("href", "/setup?step=8");
  expect(await blockingFindings(page), "axe on Projects after Finish later").toEqual([]);
  await resume.click();
  await expectStep(page, 8, "Keep your agent connected");
  await expect(page.getByRole("button", { name: "Finish setup" })).toBeDisabled();
  // P13.21, P20.04: the Agents flow: the client, where it runs, a token named after both, the steps
  await expect(page.getByLabel("Token name")).toHaveValue("Claude Desktop on this computer");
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
  await expect(checklist).toContainText("Demo data: three sample projects");
  await expect(checklist).toContainText("Token created · waiting for your agent's first call");
  await page.getByRole("link", { name: "Go to projects" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  // the cards only: each card holds its own nested lists (apps, source marks; P13.08); the three demo
  // projects and no empty one of the owner's (V-13)
  await expect(page.getByRole("list", { name: "Projects" }).locator(":scope > li")).toHaveCount(3);
  expect(await blockingFindings(page), "axe on the projects page").toEqual([]);

  // A reload of /setup resumes at the last step instead of starting over.
  await page.goto("/setup");
  await expectStep(page, 9, "Done");
});
