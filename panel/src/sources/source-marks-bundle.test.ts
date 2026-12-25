// @vitest-environment node
// SPDX-License-Identifier: AGPL-3.0-only

import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

import { build } from "vite";
import { afterAll, describe, expect, it } from "vitest";

import { panelConfig, type SourceMarksMode } from "../../vite.config";

// P23.03 (ADR-0057): the built bundle follows the one source-marks flag. In text mode no vendor file
// from src/sources/marks/ is emitted or inlined; in logos mode no Apple file exists at all.

const PANEL = process.cwd();
const MARKS = resolve(PANEL, "src/sources/marks");
const OUT = mkdtempSync(join(tmpdir(), "mia-marks-"));

afterAll(() => {
  rmSync(OUT, { recursive: true, force: true });
});

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

async function bundle(mode: SourceMarksMode): Promise<string[]> {
  const outDir = join(OUT, mode);
  const config = panelConfig(mode);
  await build({
    ...config,
    configFile: false,
    root: PANEL,
    logLevel: "silent",
    build: { ...config.build, outDir, emptyOutDir: true },
  });
  return files(outDir);
}

const markFiles = readdirSync(MARKS);
const markStems = markFiles.map((f) => f.replace(/\.(svg|png)$/, ""));

describe("source-marks flag in the built panel", () => {
  it("bundles no vendor file in text mode", async () => {
    const out = await bundle("text");
    const delivered = new Set(
      markFiles.map((f) => readFileSync(join(MARKS, f)).toString("base64")),
    );
    for (const path of out) {
      const name = path.split("/").pop() ?? "";
      expect(
        markStems.some((stem) => name.startsWith(`${stem}-`)),
        name,
      ).toBe(false);
      expect(delivered.has(readFileSync(path).toString("base64")), name).toBe(false);
      if (name.endsWith(".js"))
        expect(readFileSync(path, "utf8"), name).not.toMatch(/data:image\//);
    }
  }, 120_000);

  it("bundles the vendor files and no Apple file in logos mode", async () => {
    const out = await bundle("logos");
    const js = out
      .filter((p) => p.endsWith(".js"))
      .map((p) => readFileSync(p, "utf8"))
      .join("\n");
    const emitted = out.map((p) => p.split("/").pop() ?? "");
    // each vendor file is either emitted as an asset or inlined as a data URL
    const inlined = (js.match(/data:image\//g) ?? []).length;
    const assets = emitted.filter((n) => markStems.some((stem) => n.startsWith(`${stem}-`)));
    expect(assets.length + inlined).toBe(markFiles.length);
    // P25.36: apple-touch-icon.png is the standard file name of MIA's own 180 px mark, not an Apple file;
    // it is exempt only while it is byte-equal to docs/assets/brand/apple-touch-icon.png
    const touchIcon = out.find((p) => p.endsWith("/apple-touch-icon.png"));
    if (touchIcon !== undefined)
      expect(readFileSync(touchIcon)).toEqual(
        readFileSync(resolve(PANEL, "../docs/assets/brand/apple-touch-icon.png")),
      );
    expect(
      emitted.filter((n) => n !== "apple-touch-icon.png" && /apple|app_store/i.test(n)),
    ).toEqual([]);
    expect(markFiles.filter((n) => /apple|app_store/i.test(n))).toEqual([]);
  }, 120_000);
});
