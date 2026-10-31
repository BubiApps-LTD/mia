// SPDX-License-Identifier: AGPL-3.0-only

import { expect, test } from "@playwright/test";

test("panel shell loads", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "MIA" })).toBeVisible();
});
