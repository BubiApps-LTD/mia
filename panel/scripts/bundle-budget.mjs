// SPDX-License-Identifier: AGPL-3.0-only

// Panel JS budget (P2.10, P24.17, ADR-0063, docs/operations/performance.md). Pages load on demand, so the
// budget reads the Vite build manifest (dist/.vite/manifest.json, written by vite.config.ts) and reports two
// gzip numbers:
// - first load: the entry chunk plus every chunk it reaches through static imports, each chunk counted
//   once, never a dynamic import; it must stay under 300 KB;
// - all chunks: every JavaScript file of the build together, so a lazy chunk never hides unbounded
//   weight; it must stay under 450 KB.
// It fails on a missing manifest, a manifest without an entry, an entry or import it cannot find, an entry
// that is not JavaScript, a build with no JavaScript, or either limit; it never passes a build it measured
// as empty. Run after `vite build`: `pnpm budget`.
import { existsSync, readdirSync, readFileSync, realpathSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

export const FIRST_LOAD_LIMIT = 300 * 1000;
export const TOTAL_LIMIT = 450 * 1000;
export const MANIFEST = join(".vite", "manifest.json");

const JS_EXTENSIONS = [".js", ".mjs", ".cjs"];

function isJs(name) {
  return JS_EXTENSIONS.some((extension) => name.endsWith(extension));
}

function gzipSize(path) {
  return gzipSync(readFileSync(path), { level: 9 }).length;
}

function jsFiles(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return jsFiles(path);
    return isJs(name) ? [path] : [];
  });
}

/** Both numbers for the build in `dist`; throws with a message when the build cannot be measured. */
export function measure(dist, { sizeOf = gzipSize } = {}) {
  const manifestPath = join(dist, MANIFEST);
  if (!existsSync(manifestPath)) {
    throw new Error(`no build manifest at ${manifestPath}; run \`vite build\` first`);
  }
  const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
  const entries = Object.keys(manifest).filter((key) => manifest[key].isEntry === true);
  if (entries.length === 0) throw new Error(`the build manifest ${manifestPath} names no entry`);

  // Walk the static imports from every entry; each chunk once, dynamic imports never.
  const seen = new Set();
  const firstLoadFiles = [];
  const queue = [...entries];
  while (queue.length > 0) {
    const key = queue.shift();
    if (seen.has(key)) continue;
    seen.add(key);
    const chunk = manifest[key];
    if (chunk === undefined) throw new Error(`the build manifest has no chunk ${key}`);
    if (!existsSync(join(dist, chunk.file))) {
      throw new Error(`${chunk.file} (chunk ${key}) is not in the build`);
    }
    if (isJs(chunk.file)) firstLoadFiles.push(chunk.file);
    else if (entries.includes(key)) {
      throw new Error(`the entry ${key} is ${chunk.file}, which is not JavaScript`);
    }
    queue.push(...(chunk.imports ?? []));
  }

  const firstLoad = firstLoadFiles.reduce((sum, file) => sum + sizeOf(join(dist, file)), 0);
  const all = jsFiles(dist);
  if (firstLoadFiles.length === 0 || all.length === 0) {
    throw new Error(`no JavaScript in ${dist}`);
  }
  const total = all.reduce((sum, path) => sum + sizeOf(path), 0);
  const failures = [];
  if (firstLoad >= FIRST_LOAD_LIMIT) {
    failures.push(`first load ${kb(firstLoad)} KB is not under ${kb(FIRST_LOAD_LIMIT)} KB`);
  }
  if (total >= TOTAL_LIMIT) {
    failures.push(`all chunks ${kb(total)} KB are not under ${kb(TOTAL_LIMIT)} KB`);
  }
  const files = all.map((path) => ({
    file: relative(dist, path).split(sep).join("/"),
    size: sizeOf(path),
  }));
  return { firstLoad, firstLoadFiles, total, files, failures, ok: failures.length === 0 };
}

function kb(bytes) {
  return (bytes / 1000).toFixed(1);
}

function main() {
  const dist = join(import.meta.dirname, "..", "dist");
  let result;
  try {
    result = measure(dist);
  } catch (error) {
    console.error(`panel budget FAIL: ${error instanceof Error ? error.message : String(error)}`);
    process.exit(1);
  }
  const first = new Set(result.firstLoadFiles);
  for (const { file, size } of result.files.sort((a, b) => b.size - a.size)) {
    const tag = first.has(file) ? "first load" : "on demand";
    console.log(`  ${kb(size).padStart(7)} KB gzip  ${tag.padEnd(10)}  ${file}`);
  }
  const verdict = result.ok ? "PASS" : "FAIL";
  console.log(
    `panel budget ${verdict}: first load ${kb(result.firstLoad)} KB of ${kb(FIRST_LOAD_LIMIT)} KB, ` +
      `all chunks ${kb(result.total)} KB of ${kb(TOTAL_LIMIT)} KB JS (gzip)`,
  );
  for (const failure of result.failures) console.error(`  ${failure}`);
  process.exit(result.ok ? 0 : 1);
}

/** True when Node runs this file itself; both paths are resolved, so a symlinked path still runs main(). */
function isMain() {
  const script = process.argv[1];
  if (script === undefined || !existsSync(script)) return false;
  return realpathSync(fileURLToPath(import.meta.url)) === realpathSync(script);
}

if (isMain()) main();
