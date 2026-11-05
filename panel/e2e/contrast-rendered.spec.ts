// SPDX-License-Identifier: AGPL-3.0-only

import { expect, test, type Browser, type Page } from "@playwright/test";

import {
  BUTTON_BASE_CLASS,
  BUTTON_SIZE_CLASSES,
  BUTTON_VARIANT_CLASSES,
  INPUT_CLASS,
  SELECT_CLASS,
  SWITCH_CLASS,
} from "../src/theme/controls";
import { decodePng, pixelContrast, type Image } from "./png";

// Rendered contrast (P13.01, ADR-0035, regression for O-01). Token math holds for flat fills but
// not for thin strokes: at fractional display scales a 1 px border is smeared over two device pixels
// and falls below 3:1 (docs/research/panel-ux-2026-11/followup/rendered-contrast.md). This spec loads
// the built panel CSS, draws a token specimen with the shared control class strings at sub-pixel
// offsets on every surface, takes a screenshot at DPR 1, 1.25 and 2 in both themes and measures the
// drawn pixels: every control boundary and the focus ring ≥ 3:1 against the surface outside and the
// fill inside (WCAG 1.4.11), every text pair ≥ 4.5:1 (1.4.3) as rendered swatches.

const DPRS = [1, 1.25, 2] as const;
const THEMES = ["light", "dark"] as const;
const SURFACES = ["background", "card", "popover"] as const;
const OFFSETS = [0, 0.25, 0.5, 0.75];

const TEXT_PAIRS: [string, string][] = [
  ...["background", "card", "muted", "popover"].map((bg): [string, string] => ["foreground", bg]),
  ["card-foreground", "card"],
  ["popover-foreground", "popover"],
  ...["background", "card", "muted", "popover"].map((bg): [string, string] => [
    "muted-foreground",
    bg,
  ]),
  ["primary-foreground", "primary"],
  ["primary", "background"],
  ["primary", "card"],
  ["secondary-foreground", "secondary"],
  ["accent-foreground", "accent"],
  ["destructive", "background"],
  ["destructive", "card"],
  ["destructive", "destructive-soft"],
  ["destructive-foreground", "destructive"],
  // P13.28 (R-17)
  ["muted-foreground", "accent"],
  ["muted-foreground", "secondary"],
  ["muted-foreground", "segment-active"],
  ["destructive-solid-foreground", "destructive-solid"],
  ...["success", "warning", "info"].flatMap((s): [string, string][] => [
    [s, "background"],
    [s, "card"],
    [s, `${s}-soft`],
  ]),
  ["sidebar-foreground", "sidebar"],
  ["sidebar-accent-foreground", "sidebar-accent"],
  ["sidebar-primary-foreground", "sidebar-primary"],
];

const BUTTON_OUTLINE = `${BUTTON_BASE_CLASS} ${BUTTON_VARIANT_CLASSES.outline} ${BUTTON_SIZE_CLASSES.default}`;

/** [name, markup]; `data-round` probes only edge midpoints, `data-outside-only` skips the fill. */
const CONTROLS: [string, string][] = [
  ["input", `<input class="${INPUT_CLASS}" style="width:160px" aria-label="Input">`],
  [
    "select",
    `<select class="${SELECT_CLASS}" style="width:160px" aria-label="Select"><option>One</option></select>`,
  ],
  ["outline button", `<button type="button" class="${BUTTON_OUTLINE}">Cancel</button>`],
  [
    "switch",
    `<button type="button" role="switch" aria-checked="false" data-state="unchecked" data-round class="${SWITCH_CLASS}" aria-label="Switch"></button>`,
  ],
  ["checkbox", `<input type="checkbox" aria-label="Checkbox">`],
  ["checked checkbox", `<input type="checkbox" checked data-outside-only aria-label="Checked">`],
  ["radio", `<input type="radio" data-round aria-label="Radio">`],
  [
    "focus ring",
    `<div role="presentation" style="width:64px;height:24px;border-radius:6px;box-shadow:0 0 0 2px var(--ring)"></div>`,
  ],
];

function specimen(): string {
  const surfaces = SURFACES.map((surface) => {
    const rows = OFFSETS.map((offset) => {
      const cells = CONTROLS.map(
        ([name, markup]) =>
          `<div data-probe="${name}" data-surface="${surface}" data-offset="${String(offset)}">${markup}</div>`,
      ).join("");
      return `<div style="padding-top:${String(offset)}px;height:46px;display:flex;gap:24px;align-items:flex-start">${cells}</div>`;
    }).join("");
    return `<section style="background:var(--${surface});padding:16px 24px">${rows}</section>`;
  }).join("");
  const swatches = TEXT_PAIRS.map(
    ([fg, bg]) =>
      `<div data-swatch="${fg} on ${bg}" style="width:32px;height:32px;padding:8px;background:var(--${bg})"><div style="width:16px;height:16px;background:var(--${fg})"></div></div>`,
  ).join("");
  return `<div id="specimen" style="position:fixed;inset:0;z-index:2147483647;background:var(--background);overflow:hidden">${surfaces}<div style="display:flex;flex-wrap:wrap;gap:8px;padding:16px 24px">${swatches}</div></div>`;
}

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** Worst drawn ratio over every side and probe position of one control; null when none drawn. */
function boundaryRatio(img: Image, dpr: number, box: Box, round: boolean, inside: boolean): number {
  const positions = round ? [0.5] : [0.3, 0.5, 0.7];
  let worst = Infinity;
  // side: a point on the edge as a function of (along 0..1, normal offset in CSS px; + = inward)
  const sides: ((t: number, n: number) => [number, number])[] = [
    (t, n) => [box.x + t * box.width, box.y + n],
    (t, n) => [box.x + t * box.width, box.y + box.height - n],
    (t, n) => [box.x + n, box.y + t * box.height],
    (t, n) => [box.x + box.width - n, box.y + t * box.height],
  ];
  for (const side of sides) {
    for (const t of positions) {
      const at = (n: number) => {
        const [x, y] = side(t, n);
        return img.pixel(x * dpr - 0.5, y * dpr - 0.5);
      };
      const outer = at(-4);
      const inner = at(5);
      let best = 0;
      // the strongest drawn pixel in the band across the edge (ring outside, border inside)
      for (let n = -2.5; n <= 3.5; n += 0.25) {
        const px = at(n);
        const ratio = Math.min(
          pixelContrast(px, outer),
          inside ? pixelContrast(px, inner) : Infinity,
        );
        best = Math.max(best, ratio);
      }
      worst = Math.min(worst, best);
    }
  }
  return worst;
}

async function open(browser: Browser, theme: "light" | "dark", dpr: number): Promise<Page> {
  const context = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
    colorScheme: theme,
    deviceScaleFactor: dpr,
    viewport: { width: 1280, height: 900 },
  });
  return context.newPage();
}

async function render(page: Page, theme: string): Promise<void> {
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
  await page.evaluate(
    `document.body.insertAdjacentHTML("beforeend", ${JSON.stringify(specimen())}); document.fonts.ready`,
  );
  await expect(page.locator("#specimen [data-probe]")).toHaveCount(
    SURFACES.length * OFFSETS.length * CONTROLS.length,
  );
}

for (const theme of THEMES) {
  for (const dpr of DPRS) {
    test(`controls and text hold their contrast as drawn: ${theme}, DPR ${String(dpr)}`, async ({
      browser,
    }) => {
      const page = await open(browser, theme, dpr);
      await render(page, theme);
      const img = decodePng(await page.screenshot({ animations: "disabled", caret: "hide" }));
      expect(img.width).toBe(Math.round(1280 * dpr));

      const failures: string[] = [];
      for (const probe of await page.locator("#specimen [data-probe]").all()) {
        const control = probe.locator(":scope > *");
        const box = await control.boundingBox();
        expect(box).not.toBeNull();
        if (box === null) continue;
        const round = (await control.getAttribute("data-round")) !== null;
        const inside = (await control.getAttribute("data-outside-only")) === null;
        const ratio = boundaryRatio(img, dpr, box, round, inside);
        if (ratio < 3) {
          const [name, surface, offset] = await Promise.all(
            ["data-probe", "data-surface", "data-offset"].map((a) => probe.getAttribute(a)),
          );
          failures.push(
            `${String(name)} on ${String(surface)} +${String(offset)}px: ${ratio.toFixed(2)} < 3`,
          );
        }
      }
      for (const swatch of await page.locator("#specimen [data-swatch]").all()) {
        const box = await swatch.boundingBox();
        if (box === null) continue;
        const fg = img.pixel((box.x + 16) * dpr, (box.y + 16) * dpr);
        const bg = img.pixel((box.x + 3) * dpr, (box.y + 3) * dpr);
        const ratio = pixelContrast(fg, bg);
        if (ratio < 4.5) {
          failures.push(
            `${String(await swatch.getAttribute("data-swatch"))}: ${ratio.toFixed(2)} < 4.5`,
          );
        }
      }
      expect(failures).toEqual([]);
      await page.context().close();
    });
  }
}

test("the probe catches a 1 px boundary at DPR 1.25 (the measurement is live)", async ({
  browser,
}) => {
  const page = await open(browser, "light", 1.25);
  await render(page, "light");
  // the pre-P13 light control: 1 px #8c8c8c on white (3.36:1 as a token pair)
  await page.evaluate(
    `document.getElementById("specimen").insertAdjacentHTML("afterbegin", '<div style="background:var(--card);padding:16px">' + [0, 0.2, 0.4, 0.6, 0.8].map((o) => '<div style="padding-top:' + o + 'px;height:44px"><div data-thin style="width:160px;height:36px;border:1px solid oklch(0.64 0 0);background:var(--card)"></div></div>').join("") + "</div>")`,
  );
  const img = decodePng(await page.screenshot({ animations: "disabled" }));
  let worst = Infinity;
  for (const thin of await page.locator("[data-thin]").all()) {
    const box = await thin.boundingBox();
    if (box !== null) worst = Math.min(worst, boundaryRatio(img, 1.25, box, false, true));
  }
  expect(worst).toBeLessThan(3);
  await page.context().close();
});
