// SPDX-License-Identifier: AGPL-3.0-only

import { createRequire } from "node:module";

import type { Page } from "@playwright/test";

// axe in a real browser, so colour contrast is judged too (the unit audit in src/test/axe.ts cannot).
const AXE_PATH = createRequire(import.meta.url).resolve("axe-core");
// The WCAG 2.2 AA rule set of the unit audit (src/test/axe.ts).
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];

interface AxeFinding {
  id: string;
  impact: string | null;
  help: string;
  nodes: { html: string }[];
}

/**
 * Critical and serious axe findings on the current page, one line each. Running animations (a menu
 * fading in) finish first, so contrast is judged on the final colours. While a modal (dialog, drawer,
 * menu) is open, Radix marks everything behind it `data-aria-hidden` and traps focus in the modal;
 * that background is left out (it is audited without the modal), otherwise axe reports the hidden
 * page as `aria-hidden-focus`.
 */
export async function blockingFindings(page: Page): Promise<string[]> {
  // The page's globals are reached through globalThis: this file is type-checked without the DOM library.
  await page.evaluate(async () => {
    const doc = (
      globalThis as unknown as {
        document: { getAnimations: () => { finished: Promise<unknown> }[] };
      }
    ).document;
    // A cancelled animation (a hover or press transition reversed mid-way, P13.13) rejects `finished`
    // with an AbortError; it has stopped all the same.
    await Promise.all(doc.getAnimations().map((a) => a.finished.catch(() => undefined)));
  });
  if (!(await page.evaluate(() => "axe" in globalThis)))
    await page.addScriptTag({ path: AXE_PATH });
  const violations = await page.evaluate(async (tags) => {
    const axe = (
      globalThis as unknown as {
        axe: { run: (context: unknown, options: unknown) => Promise<unknown> };
      }
    ).axe;
    const result = (await axe.run(
      { exclude: [['[data-aria-hidden="true"]']] },
      { runOnly: { type: "tag", values: tags }, resultTypes: ["violations"] },
    )) as { violations: AxeFinding[] };
    return result.violations;
  }, TAGS);
  return violations
    .filter((v) => v.impact === "critical" || v.impact === "serious")
    .map(
      (v) => `${v.impact ?? "?"} ${v.id}: ${v.help} -> ${v.nodes.map((n) => n.html).join(" | ")}`,
    );
}
