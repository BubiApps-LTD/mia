// SPDX-License-Identifier: AGPL-3.0-only

import { resolve } from "node:path";

import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

// P24.08 (ux-audit X-42): the lint rule that keeps one empty state and one table kit is proved red on a
// fixture holding each refused shape; the panel's own source passes the same rule (`pnpm lint`).

const PANEL = resolve(import.meta.dirname, "../..");

describe("one empty state and one table kit (X-42 lint rule)", () => {
  it("refuses raw table markup, bare Empty parts, a dashed box and a 'No … yet.' paragraph", async () => {
    const eslint = new ESLint({ cwd: PANEL, ignore: false });
    const [result] = await eslint.lintFiles(["src/test/fixtures/ad-hoc-markup.tsx"]);
    const found = (result?.messages ?? [])
      .filter((m) => m.ruleId === "no-restricted-syntax")
      .map((m) => `${String(m.line)} ${m.message}`);
    const lines = (needle: string) =>
      found.filter((f) => f.includes(needle)).map((f) => Number(f.split(" ")[0]));
    // table, tbody, tr, td
    expect(lines("Table kit")).toEqual([10, 11, 12, 13]);
    // Empty and EmptyTitle
    expect(lines("agent line first")).toEqual([22, 23]);
    // the dashed paragraph, not the figure of untrusted text
    expect(lines("dashed box")).toEqual([29]);
    expect(lines("empty list says")).toEqual([33]);
  }, 60_000);
});
