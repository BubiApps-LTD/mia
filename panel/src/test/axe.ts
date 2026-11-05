// SPDX-License-Identifier: AGPL-3.0-only

import axe from "axe-core";
import { expect } from "vitest";

// WCAG 2.2 AA rule set (P2.10). jsdom does not lay out or paint, so `color-contrast` cannot be judged
// here; the theme tokens test checks the contrast of every token pair instead.
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];

// axe-core allows one run at a time and rejects a second with "Axe is already running". A test that
// times out or fails leaves its run going, so every run starts only after the previous one settled,
// whether it resolved or rejected; one slow audit can then never fail the next test (P13.35).
let previousRun: Promise<unknown> = Promise.resolve();

function runAxe(root: Element): Promise<axe.AxeResults> {
  const run = previousRun.then(() =>
    axe.run(root, {
      runOnly: { type: "tag", values: TAGS },
      rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
      resultTypes: ["violations"],
    }),
  );
  previousRun = run.catch(() => undefined);
  return run;
}

/** Run axe over a rendered page; one line per critical or serious finding. */
export async function blockingFindings(root: Element = document.body): Promise<string[]> {
  const result = await runAxe(root);
  return result.violations
    .filter((v) => v.impact === "critical" || v.impact === "serious")
    .map(
      (v) => `${v.impact ?? "?"} ${v.id}: ${v.help} -> ${v.nodes.map((n) => n.html).join(" | ")}`,
    );
}

/** Fail on any critical or serious axe finding. */
export async function expectAccessible(root: Element = document.body): Promise<void> {
  expect(await blockingFindings(root)).toEqual([]);
}
