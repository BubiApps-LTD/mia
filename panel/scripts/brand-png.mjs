// SPDX-License-Identifier: AGPL-3.0-only

// PNG renders of the nameplate files that need a raster (P23.01, ADR-0057): the 460 px avatar (a
// transparent square, the ink disc inside), the 1280x640 social preview and (P25.35) the favicon frames: 16
// and 32 px from the 64-grid mark, 24 px from its own 24-unit drawing, and the 180 px touch icon. The SVGs come from
// infra/scripts/brand_build.py; this draws them in Chromium at DPR 1 and writes the PNGs beside them.
// `brand_build.py --check` checks their size. Run after the SVG build: `node scripts/brand-png.mjs`, then
// run `python3 infra/scripts/brand_build.py` again to pack mia-favicon.ico from the three frames.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { chromium } from "@playwright/test";

const brand = join(import.meta.dirname, "..", "..", "docs", "assets", "brand");
const RENDERS = [
  { svg: "mia-avatar.svg", png: "mia-avatar.png", width: 460, height: 460 },
  { svg: "mia-social.svg", png: "mia-social.png", width: 1280, height: 640 },
  { svg: "mia-mark.svg", png: "mia-favicon-16.png", width: 16, height: 16 },
  { svg: "mia-favicon-24.svg", png: "mia-favicon-24.png", width: 24, height: 24 },
  { svg: "mia-mark.svg", png: "mia-favicon-32.png", width: 32, height: 32 },
  { svg: "mia-mark.svg", png: "apple-touch-icon.png", width: 180, height: 180 },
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
