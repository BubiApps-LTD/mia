// SPDX-License-Identifier: AGPL-3.0-only

// Panel JS budget (P2.10, docs/operations/performance.md): every JavaScript file of the production
// build, gzipped, stays under 300 KB together. Counting all chunks (not only the entry) keeps the
// check honest when code splitting is added later. Run after `vite build`: `pnpm budget`.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { gzipSync } from "node:zlib";

const BUDGET_BYTES = 300 * 1000;
const dist = join(import.meta.dirname, "..", "dist");

function jsFiles(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return jsFiles(path);
    return name.endsWith(".js") ? [path] : [];
  });
}

let files;
try {
  files = jsFiles(dist);
} catch {
  console.error("panel budget: dist/ is missing; run `vite build` first");
  process.exit(1);
}
if (files.length === 0) {
  console.error("panel budget: no JavaScript in dist/");
  process.exit(1);
}

let total = 0;
for (const file of files) {
  const size = gzipSync(readFileSync(file), { level: 9 }).length;
  total += size;
  console.log(`  ${(size / 1000).toFixed(1).padStart(7)} KB gzip  ${file.slice(dist.length + 1)}`);
}
const verdict = total < BUDGET_BYTES ? "PASS" : "FAIL";
console.log(
  `panel budget ${verdict}: ${(total / 1000).toFixed(1)} KB of ${BUDGET_BYTES / 1000} KB JS (gzip)`,
);
process.exit(total < BUDGET_BYTES ? 0 : 1);
