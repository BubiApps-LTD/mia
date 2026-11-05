// SPDX-License-Identifier: AGPL-3.0-only

import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { getConfig } from "@testing-library/react";
import { describe, expect, it } from "vitest";

// vite.config.ts uses import.meta.url, which jsdom cannot import, so its test block is read as text.
const VITE_CONFIG = readFileSync(join(import.meta.dirname, "..", "..", "vite.config.ts"), "utf8");

function setting(name: string): string | undefined {
  return new RegExp(`\\b${name}:\\s*([^,\\n]+)`).exec(VITE_CONFIG)?.[1]?.trim();
}

// P11 review r2: the K2 batch runs the panel suite on a shared, loaded host. With the defaults (1 s for
// findBy*/waitFor, 5 s per test) the first render of a lazy route timed out there and failed tests that pass
// on an idle machine. The budgets only cap how long a passing assertion may take; a wrong page still fails.
describe("test timing budget", () => {
  it("gives findBy* and waitFor room for a loaded host", () => {
    expect(getConfig().asyncUtilTimeout).toBeGreaterThanOrEqual(10_000);
  });

  it("gives each test and hook room for a loaded host and caps the worker count", () => {
    expect(Number(setting("testTimeout")?.replaceAll("_", ""))).toBeGreaterThanOrEqual(30_000);
    expect(Number(setting("hookTimeout")?.replaceAll("_", ""))).toBeGreaterThanOrEqual(30_000);
    expect(setting("maxWorkers")).toBe('"50%"');
  });

  it("has no per-call or per-test override below the suite budget", () => {
    // an override below the global budget brings the loaded-host timeout back for that one test
    const src = join(import.meta.dirname, "..");
    const low: string[] = [];
    for (const file of readdirSync(src, { recursive: true, encoding: "utf8" })) {
      if (!/\.test\.tsx?$/.test(file)) continue;
      const text = readFileSync(join(src, file), "utf8");
      for (const m of text.matchAll(/\{ timeout: ([\d_]+) \}/g)) {
        if (Number(m[1]?.replaceAll("_", "")) < 10_000) low.push(`${file}: ${m[0]}`);
      }
      for (const m of text.matchAll(/^\s*\}, ([\d_]+)\);/gm)) {
        if (Number(m[1]?.replaceAll("_", "")) < 30_000) low.push(`${file}: ${m[0].trim()}`);
      }
    }
    expect(low).toEqual([]);
  });
});
