// SPDX-License-Identifier: AGPL-3.0-only

import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

// P13.15: the screen capture harness (e2e/capture.spec.ts) is a Playwright project of its own that never
// runs in the default `pnpm e2e`, starts its own fresh instance, captures at 1440x900 in both themes and
// writes into a git-ignored folder. `playwright test --list` reads the config without starting a server.
// P13.24: it waits for loaded content (V-42), walks Google Ads, the readiness states and the demo path.

const PANEL = join(import.meta.dirname, "..", "..");

function listed(env: Record<string, string>): string[] {
  let out: string;
  try {
    out = execFileSync(join(PANEL, "node_modules", ".bin", "playwright"), ["test", "--list"], {
      cwd: PANEL,
      env: { ...process.env, MIA_CAPTURE: "", MIA_E2E_BASE_URL: "", ...env },
      encoding: "utf8",
    });
  } catch (error) {
    // "No tests found" exits 1; the listing is still on stdout
    out = (error as { stdout?: string }).stdout ?? "";
  }
  return out
    .split("\n")
    .map((line) => /^\s*\[([^\]]+)\] › (\S+)/.exec(line))
    .filter((m): m is RegExpExecArray => m !== null)
    .map((m) => `${m[1] ?? ""} ${m[2] ?? ""}`);
}

describe("screen capture harness", () => {
  it("stays out of the default e2e run", () => {
    const tests = listed({});
    expect(tests.length).toBeGreaterThan(0);
    expect(tests.filter((t) => t.includes("capture"))).toEqual([]);
  }, 30_000);

  it("is the only project with MIA_CAPTURE=1, on its own fresh instance at 1440x900 and DPR 1", () => {
    const tests = listed({ MIA_CAPTURE: "1" });
    // the walk and the demo path (P13.24)
    expect(tests).toHaveLength(2);
    for (const t of tests) expect(t).toMatch(/^capture capture\.spec\.ts:\d+:\d+$/);
    const config = readFileSync(join(PANEL, "playwright.config.ts"), "utf8");
    expect(config).toContain("viewport: { width: 1440, height: 900 }");
    expect(config).toContain("deviceScaleFactor: 1");
    expect(config).toContain("bash scripts/e2e-server.sh 4175 node_modules/.e2e/capture-dist");
    expect(config).toContain("bash scripts/e2e-server.sh 4176 node_modules/.e2e/capture-demo-dist");
    const pkg = JSON.parse(readFileSync(join(PANEL, "package.json"), "utf8")) as {
      scripts: Record<string, string>;
    };
    expect(pkg.scripts["capture"]).toBe("MIA_CAPTURE=1 playwright test");
  }, 30_000);

  it("waits for loaded content and walks Google Ads, the readiness states and the demo path (P13.24)", () => {
    const spec = readFileSync(join(PANEL, "e2e", "capture.spec.ts"), "utf8");
    // V-42: a capture waits for a quiet API and no loading region, not only for no aria-busy; the
    // catalog dialog waits for its list
    expect(spec).toContain("async function settle(page: Page, ready?: Locator)");
    expect(spec).toContain('[aria-busy="true"], [data-state="loading"]');
    expect(spec).toContain(
      'ready: page.getByRole("dialog").getByRole("list", { name: "Sources" })',
    );
    // the Google Ads assignment path with two faked customer accounts
    expect(spec).toContain('"dialog-google-ads-two-customers"');
    expect(spec).toMatch(/GADS_CUSTOMERS = \[\s*\{[^}]+\},\s*\{[^}]+\},?\s*\]/);
    expect(spec).toContain('"project-sources-with-google-ads"');
    // the readiness states under the faked scheduler clock
    expect(spec).toContain('["queued", "running", "available"] as const');
    expect(spec).toContain("await page.clock.setFixedTime(CLOCK);");
    // P15.06: the sync errors section with an open error and the resolved ones unfolded
    expect(spec).toContain('"sync-errors-open-and-resolved"');
    expect(spec).toContain('"sync-errors-resolved-unfolded"');
    // the demo path on its own instance
    expect(spec).toContain('const DEMO_URL = "http://127.0.0.1:4176";');
    expect(spec).toContain('"Try with demo data"');
    expect(spec).toContain('test.describe.configure({ mode: "serial" });');
  });

  it("captures both themes into a git-ignored folder", () => {
    const spec = readFileSync(join(PANEL, "e2e", "capture.spec.ts"), "utf8");
    expect(spec).toContain('const SCHEMES = ["light", "dark"] as const;');
    expect(spec).toContain('join(PANEL, "captures"');
    const ignored = (file: string) =>
      readFileSync(join(PANEL, file), "utf8").split("\n").includes("captures/");
    expect(ignored(".gitignore")).toBe(true);
    expect(ignored(".prettierignore")).toBe(true);
    // git agrees, wherever the run folder is named
    const check = execFileSync("git", ["check-ignore", "captures/run/01-welcome-light.png"], {
      cwd: PANEL,
      encoding: "utf8",
    });
    expect(check.trim()).toBe("captures/run/01-welcome-light.png");
  });
});
