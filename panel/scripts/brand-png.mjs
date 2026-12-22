// SPDX-License-Identifier: AGPL-3.0-only

// PNG renders of the nameplate files that need a raster (P23.01, ADR-0057): the 460 px avatar (a
// transparent square, the ink disc inside) and the 1280x640 social preview. The SVGs come from
// infra/scripts/brand_build.py; this draws them in Chromium at DPR 1 and writes the PNGs beside them.
// `brand_build.py --check` checks their size. Run after the SVG build: `node scripts/brand-png.mjs`.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { chromium } from "@playwright/test";

const brand = join(import.meta.dirname, "..", "..", "docs", "assets", "brand");
const RENDERS = [
  { svg: "mia-avatar.svg", png: "mia-avatar.png", width: 460, height: 460 },
  { svg: "mia-social.svg", png: "mia-social.png", width: 1280, height: 640 },
];

const browser = await chromium.launch();
try {
  for (const { svg, png, width, height } of RENDERS) {
    const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 });
    const data = readFileSync(join(brand, svg)).toString("base64");
    await page.setContent(
      `<html><body style="margin:0;background:transparent"><img alt="" width="${String(width)}" height="${String(height)}" style="display:block" src="data:image/svg+xml;base64,${data}"></body></html>`,
    );
    await page
      .locator("img")
      .evaluate((img) => (img instanceof HTMLImageElement ? img.decode() : null));
    writeFileSync(join(brand, png), await page.screenshot({ omitBackground: true }));
    await page.close();
    console.log(`wrote docs/assets/brand/${png}`);
  }
} finally {
  await browser.close();
}
