// SPDX-License-Identifier: AGPL-3.0-only
// @vitest-environment node

// P24.17 (ADR-0063): the budget reads the build manifest. The first load is the entry chunk plus every
// chunk it reaches through static imports, each counted once; a dynamic import is outside it but inside
// the total of every JavaScript file.
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import { FIRST_LOAD_LIMIT, measure, TOTAL_LIMIT } from "./bundle-budget.mjs";

const dirs = [];

afterEach(() => {
  for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

/** A stand-in for dist/: every named file exists (empty), the manifest is written unless it is null. */
function dist(manifest, files) {
  const dir = mkdtempSync(join(tmpdir(), "mia-budget-"));
  dirs.push(dir);
  mkdirSync(join(dir, "assets"), { recursive: true });
  for (const file of files) writeFileSync(join(dir, file), "");
  if (manifest !== null) {
    mkdirSync(join(dir, ".vite"));
    writeFileSync(join(dir, ".vite", "manifest.json"), JSON.stringify(manifest));
  }
  return dir;
}

/** gzip sizes by file name, so a test states the bytes it means. */
function sizes(table) {
  return (path) => {
    const name = Object.keys(table).find((file) => path.endsWith(file));
    if (name === undefined) throw new Error(`no size for ${path}`);
    return table[name];
  };
}

// index.html -> entry; entry statically imports shell and vendor; shell imports vendor too; entry loads
// the data page dynamically; the data page imports vendor and its own chart chunk.
const MANIFEST = {
  "index.html": {
    file: "assets/index-a1.js",
    isEntry: true,
    imports: ["_shell-b2.js", "_vendor-c3.js"],
    dynamicImports: ["src/data/area.ts"],
  },
  "_shell-b2.js": { file: "assets/shell-b2.js", imports: ["_vendor-c3.js"] },
  "_vendor-c3.js": { file: "assets/vendor-c3.js" },
  "src/data/area.ts": {
    file: "assets/area-d4.js",
    isDynamicEntry: true,
    imports: ["_vendor-c3.js", "_chart-e5.js"],
  },
  "_chart-e5.js": { file: "assets/chart-e5.js" },
};
const FILES = [
  "assets/index-a1.js",
  "assets/shell-b2.js",
  "assets/vendor-c3.js",
  "assets/area-d4.js",
  "assets/chart-e5.js",
];
const SIZES = {
  "index-a1.js": 10_000,
  "shell-b2.js": 20_000,
  "vendor-c3.js": 100_000,
  "area-d4.js": 30_000,
  "chart-e5.js": 40_000,
};

describe("panel bundle budget (P24.17)", () => {
  it("keeps the documented limits: first load under 300 KB, every chunk under 450 KB", () => {
    expect(FIRST_LOAD_LIMIT).toBe(300_000);
    expect(TOTAL_LIMIT).toBe(450_000);
  });

  it("sums a static import chain once per chunk, also when two chunks import the same third", () => {
    const result = measure(dist(MANIFEST, FILES), { sizeOf: sizes(SIZES) });
    // index + shell + vendor once; never the dynamic data page or its chart chunk
    expect(result.firstLoad).toBe(130_000);
    expect(result.firstLoadFiles.sort()).toEqual([
      "assets/index-a1.js",
      "assets/shell-b2.js",
      "assets/vendor-c3.js",
    ]);
    expect(result.ok).toBe(true);
  });

  it("leaves a dynamic import out of the first load but counts it in the total", () => {
    const result = measure(dist(MANIFEST, FILES), { sizeOf: sizes(SIZES) });
    expect(result.firstLoadFiles).not.toContain("assets/area-d4.js");
    expect(result.firstLoadFiles).not.toContain("assets/chart-e5.js");
    expect(result.total).toBe(200_000);
  });

  it("counts a JavaScript file the manifest does not list in the total", () => {
    const result = measure(dist(MANIFEST, [...FILES, "assets/stray-f6.js"]), {
      sizeOf: sizes({ ...SIZES, "stray-f6.js": 5_000 }),
    });
    expect(result.total).toBe(205_000);
    expect(result.firstLoad).toBe(130_000);
  });

  it("fails a first load at the limit and passes one a byte under it", () => {
    const at = measure(dist(MANIFEST, FILES), {
      sizeOf: sizes({ ...SIZES, "vendor-c3.js": 270_000, "chart-e5.js": 0, "area-d4.js": 0 }),
    });
    expect(at.firstLoad).toBe(FIRST_LOAD_LIMIT);
    expect(at.ok).toBe(false);
    expect(at.failures.join("\n")).toMatch(/first load/);
    const under = measure(dist(MANIFEST, FILES), {
      sizeOf: sizes({ ...SIZES, "vendor-c3.js": 269_999, "chart-e5.js": 0, "area-d4.js": 0 }),
    });
    expect(under.ok).toBe(true);
  });

  it("fails a total at its cap even when the first load is small", () => {
    const result = measure(dist(MANIFEST, FILES), {
      sizeOf: sizes({ ...SIZES, "chart-e5.js": 290_000 }),
    });
    expect(result.firstLoad).toBe(130_000);
    expect(result.total).toBe(TOTAL_LIMIT);
    expect(result.ok).toBe(false);
    expect(result.failures.join("\n")).toMatch(/all chunks/);
  });

  it("fails with a message when the manifest is missing", () => {
    expect(() => measure(dist(null, FILES), { sizeOf: sizes(SIZES) })).toThrow(/manifest/);
  });

  it("fails with a message when the manifest has no entry", () => {
    const noEntry = Object.fromEntries(
      Object.entries(MANIFEST).map(([key, chunk]) => [key, { ...chunk, isEntry: false }]),
    );
    expect(() => measure(dist(noEntry, FILES), { sizeOf: sizes(SIZES) })).toThrow(/entry/);
  });

  it("fails with a message when the entry's file is not in the build", () => {
    expect(() => measure(dist(MANIFEST, FILES.slice(1)), { sizeOf: sizes(SIZES) })).toThrow(
      /index-a1\.js/,
    );
  });

  it("fails with a message when a static import names a chunk the manifest lacks", () => {
    const broken = { ...MANIFEST };
    delete broken["_vendor-c3.js"];
    expect(() => measure(dist(broken, FILES), { sizeOf: sizes(SIZES) })).toThrow(/_vendor-c3\.js/);
  });

  // P24.17 review GATE-01: the gate fails closed when it measures no JavaScript at all.
  it("fails when the entry chunk is not JavaScript", () => {
    const cssEntry = { "index.html": { file: "assets/index.css", isEntry: true } };
    expect(() =>
      measure(dist(cssEntry, ["assets/index.css", ...FILES]), { sizeOf: sizes(SIZES) }),
    ).toThrow(/index\.css.*not JavaScript/);
  });

  it("counts an .mjs entry instead of measuring it as zero", () => {
    const mjsEntry = { "index.html": { file: "assets/index-a1.mjs", isEntry: true } };
    const result = measure(dist(mjsEntry, ["assets/index-a1.mjs"]), {
      sizeOf: sizes({ "index-a1.mjs": 2_000_000 }),
    });
    expect(result.firstLoad).toBe(2_000_000);
    expect(result.total).toBe(2_000_000);
    expect(result.ok).toBe(false);
  });

  // P24.17 review GATE-02: run through a symlinked path, the script still measures and reports.
  it("runs and reports when it is called through a symlinked path", () => {
    const dir = mkdtempSync(join(tmpdir(), "mia-budget-link-"));
    dirs.push(dir);
    const link = join(dir, "scripts-link");
    symlinkSync(import.meta.dirname, link, "dir");
    const run = spawnSync(process.execPath, [join(link, "bundle-budget.mjs")], {
      encoding: "utf8",
    });
    expect(`${run.stdout}${run.stderr}`).toMatch(/panel budget (PASS|FAIL)/);
  });
});
