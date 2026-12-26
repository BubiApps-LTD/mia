// SPDX-License-Identifier: AGPL-3.0-only

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { decodePng, pixelContrast, type Image } from "./png";

// The nameplate as rendered pixels (P23.01, ADR-0057; judge defects J-01, J-02 and J-38 re-read for the
// nameplate). Each brand file from docs/assets/brand is drawn at device pixel ratio 1 on white and on a
// dark page ground, and the screenshot is measured: the 16 px favicon keeps both rules as separate 1 px
// lines and two 2 px stems; at a 20 px high plate both stops cover a pixel at >= 3:1 against the plate;
// the plate's outermost pixels reach >= 3:1 against white; a circular crop of the avatar loses no pixel.

const BRAND = join(import.meta.dirname, "..", "..", "docs", "assets", "brand");
const GROUNDS = ["#ffffff", "#0d1117"] as const;
const AT = 8; // every drawing sits at (8, 8) CSS px, on whole device pixels

type Rgb = [number, number, number];

function hex(value: string): Rgb {
  const h = value.replace("#", "");
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)) as Rgb;
}

function svg(name: string): string {
  return readFileSync(join(BRAND, name), "utf8");
}

/** Draws one brand file at the given CSS size on a ground and returns the screenshot. */
async function draw(
  page: Page,
  name: string,
  width: number,
  height: number,
  ground: string,
  style = "",
): Promise<Image> {
  const data = Buffer.from(svg(name)).toString("base64");
  await page.setContent(
    `<html><body style="margin:0;background:${ground}"><img alt="" style="position:absolute;left:${String(AT)}px;top:${String(AT)}px;width:${String(width)}px;height:${String(height)}px;${style}" src="data:image/svg+xml;base64,${data}"></body></html>`,
  );
  await page.waitForFunction("document.images[0].complete && document.images[0].naturalWidth > 0");
  return decodePng(await page.screenshot());
}

/** The view box and the absolute points of the paths matching a data attribute. */
function geometry(name: string, attr: string): { box: number[]; points: [number, number][][] } {
  const text = svg(name);
  const box = (/viewBox="([^"]+)"/.exec(text)?.[1] ?? "").split(" ").map(Number);
  const points = [...text.matchAll(new RegExp(`<path ${attr}[^>]* d="([^"]+)"`, "g"))].map((m) => {
    const out: [number, number][] = [];
    let [x, y] = [0, 0];
    for (const [, cmd = "", args = ""] of m[1].matchAll(/([MLHVQCZ])([^MLHVQCZ]*)/g)) {
      const v = args.trim() ? args.trim().split(/[ ,]+/).map(Number) : [];
      if (cmd === "H") v.forEach((n) => out.push([(x = n), y]));
      else if (cmd === "V") v.forEach((n) => out.push([x, (y = n)]));
      else
        for (let i = 0; i + 1 < v.length; i += 2) out.push([(x = v[i] ?? 0), (y = v[i + 1] ?? 0)]);
    }
    return out;
  });
  return { box, points };
}

test.use({ viewport: { width: 640, height: 400 }, deviceScaleFactor: 1 });

for (const ground of GROUNDS) {
  test(`the 16 px favicon keeps both rules and two 2 px stems on ${ground}`, async ({ page }) => {
    const img = await draw(page, "mia-favicon.svg", 16, 16, ground);
    const ink = hex("#0b1220");
    // every row through the M's lower half (64-unit rows 28-48 are pixel rows 7-11)
    for (let row = 7; row <= 11; row++) {
      const px = (x: number): Rgb => img.pixel(AT + x, AT + row);
      // outer rule (px 0), plate (px 1), inner rule (px 2), plate (px 3), stems (px 4-5 and 10-11)
      for (const rule of [0, 2, 13, 15]) {
        expect(
          pixelContrast(px(rule), ink),
          `row ${String(row)} rule px ${String(rule)}`,
        ).toBeGreaterThanOrEqual(3);
      }
      for (const plate of [1, 3, 12, 14]) {
        expect(
          pixelContrast(px(plate), ink),
          `row ${String(row)} plate px ${String(plate)}`,
        ).toBeLessThan(1.2);
      }
      for (const stem of [4, 5, 10, 11]) {
        expect(
          pixelContrast(px(stem), ink),
          `row ${String(row)} stem px ${String(stem)}`,
        ).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  test(`both stops stay visible at a 20 px high plate on ${ground}`, async ({ page }) => {
    for (const name of ["mia-logo-dark.svg", "mia-logo.svg"]) {
      const { box, points } = geometry(name, 'data-set="wordmark" data-glyph="\\."');
      expect(points).toHaveLength(2);
      if (name === "mia-logo.svg" && ground !== "#ffffff") continue; // the light plate is for light grounds
      const scale = 20 / (box[3] ?? 1);
      const img = await draw(page, name, (box[2] ?? 0) * scale, 20, ground);
      // the plate behind the letters: the dark plate's ink, or the page ground under the light plate
      const plate = name === "mia-logo-dark.svg" ? hex("#0b1220") : hex(ground);
      for (const stop of points) {
        const xs = stop.map(([x]) => x * scale);
        const ys = stop.map(([, y]) => y * scale);
        let covered = 0;
        for (let x = Math.ceil(Math.min(...xs)); x < Math.floor(Math.max(...xs)); x++) {
          for (let y = Math.ceil(Math.min(...ys)); y < Math.floor(Math.max(...ys)); y++) {
            if (pixelContrast(img.pixel(AT + x, AT + y), plate) >= 3) covered++;
          }
        }
        expect(covered, `${name}: a stop at 20 px`).toBeGreaterThanOrEqual(1);
      }
    }
  });
}

test("the plate's outermost pixels reach 3:1 against white", async ({ page }) => {
  const white = hex("#ffffff");
  for (const name of ["mia-logo-dark.svg", "mia-logo.svg", "mia-logo-ink.svg"]) {
    const { box } = geometry(name, "data-rule");
    const height = 120;
    const width = Math.floor(((box[2] ?? 0) / (box[3] ?? 1)) * height);
    const img = await draw(page, name, width, height, "#ffffff");
    // walk in from the middle of each side to the first drawn pixel; it, or the pixel after its
    // anti-aliased edge, reaches 3:1 against white
    const sides: [number, number, number, number][] = [
      [AT, AT + height / 2, 1, 0],
      [AT + width - 1, AT + height / 2, -1, 0],
      [AT + width / 2, AT, 0, 1],
      [AT + width / 2, AT + height - 1, 0, -1],
    ];
    for (const [x0, y0, dx, dy] of sides) {
      let step = 0;
      while (step < 20 && pixelContrast(img.pixel(x0 + dx * step, y0 + dy * step), white) < 1.05)
        step++;
      const edge = Math.max(
        pixelContrast(img.pixel(x0 + dx * step, y0 + dy * step), white),
        pixelContrast(img.pixel(x0 + dx * (step + 1), y0 + dy * (step + 1)), white),
      );
      expect(edge, `${name}: edge from ${String(x0)},${String(y0)}`).toBeGreaterThanOrEqual(3);
      if (name === "mia-logo-dark.svg")
        expect(step, "the ink plate reaches the file's edge").toBe(0);
    }
  }
});

test("a circular crop of the avatar loses no letter or rule pixel", async ({ page }) => {
  // On a magenta ground (green 0) the ink disc has green 18 and the paper drawing green 245: any pixel a
  // circular crop removes (its centre outside the inscribed circle) must hold no paper at all.
  for (const size of [20, 40, 460]) {
    const img = await draw(page, "mia-avatar.svg", size, size, "#ff00ff");
    const centre = AT + size / 2;
    let paper = 0;
    const cut: string[] = [];
    for (let x = AT; x < AT + size; x++) {
      for (let y = AT; y < AT + size; y++) {
        const green = img.pixel(x, y)[1];
        if (green > 200) paper++;
        const outside = Math.hypot(x + 0.5 - centre, y + 0.5 - centre) > size / 2;
        if (outside && green > 18) cut.push(`${String(x)},${String(y)}`);
      }
    }
    expect(cut, `${String(size)} px avatar: drawn pixels outside the circle`).toEqual([]);
    expect(paper, `${String(size)} px avatar draws its M and rules`).toBeGreaterThan(0);
  }
});
