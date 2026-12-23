// SPDX-License-Identifier: AGPL-3.0-only
/// <reference types="vitest/config" />
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath, URL } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin, type UserConfig } from "vite";

export type SourceMarksMode = "logos" | "text";

/** The checked-in source-marks flag (P23.03, ADR-0057): a byte-identical copy of docs/assets/brand/source-marks.json. */
export function readSourceMarksMode(): SourceMarksMode {
  const flag = JSON.parse(
    readFileSync(new URL("./src/sources/source-marks.json", import.meta.url), "utf8"),
  ) as { mode?: unknown };
  return flag.mode === "text" ? "text" : "logos";
}

const MARK_FILES = "virtual:source-mark-files";

/**
 * The vendor files of src/sources/marks/ as one module, file name -> bundled URL (P23.03). In text
 * mode the module is empty, so the build bundles no vendor file at all.
 */
export function sourceMarkFiles(mode: SourceMarksMode): Plugin {
  const resolved = `\0${MARK_FILES}`;
  return {
    name: "mia-source-mark-files",
    resolveId(id) {
      return id === MARK_FILES ? resolved : undefined;
    },
    load(id) {
      if (id !== resolved) return undefined;
      if (mode === "text") return "export default {};";
      const dir = fileURLToPath(new URL("./src/sources/marks/", import.meta.url));
      const files = readdirSync(dir)
        .filter((f) => /\.(svg|png)$/.test(f))
        .sort();
      const imports = files.map(
        (f, i) => `import m${String(i)} from ${JSON.stringify(`${dir}${f}?url`)};`,
      );
      const entries = files.map((f, i) => `${JSON.stringify(f)}: m${String(i)}`);
      return `${imports.join("\n")}\nexport default { ${entries.join(", ")} };\n`;
    },
  };
}

// The panel is a static SPA served by FastAPI on the same origin (ADR-0005); in development the
// Vite server proxies the panel API to the local backend.
export function panelConfig(mode: SourceMarksMode): UserConfig {
  return {
    plugins: [react(), tailwindcss(), sourceMarkFiles(mode)],
    resolve: {
      alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
    },
    server: {
      proxy: {
        "/api": "http://127.0.0.1:8790",
        "/healthz": "http://127.0.0.1:8790",
      },
    },
    // P24.17 (ADR-0063): the manifest (dist/.vite/manifest.json, file names only) is what the budget reads.
    build: { outDir: "dist", sourcemap: false, manifest: true },
    test: {
      environment: "jsdom",
      globals: true,
      setupFiles: ["./src/test/setup.ts"],
      include: ["src/**/*.test.{ts,tsx}", "scripts/**/*.test.mjs"],
      css: false,
      // K2 runs on a shared, loaded host: give a slow but passing test room, and leave half the cores to the
      // rest of the machine instead of one jsdom worker per core (P11 review r2).
      testTimeout: 30_000,
      hookTimeout: 30_000,
      maxWorkers: "50%",
    },
  };
}

export default defineConfig(panelConfig(readSourceMarksMode()));
