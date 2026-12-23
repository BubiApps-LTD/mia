// SPDX-License-Identifier: AGPL-3.0-only
// Frames of the README hero in Chromium, Firefox and WebKit (P25.03): each SVG is opened as a page at its
// display width, every animation is paused at the given time, and a PNG is written; infra/scripts/
// test_readme_hero.py compares the frame at t = 0 with the static sibling. Playwright comes from panel/.
// Usage: node infra/scripts/hero_frames.mjs <out_dir> <t_seconds> <file.svg>:<css_width> [...]
// Exit 1 when an engine cannot launch (no engine is skipped).
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
import { basename, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const repo = resolve(new URL("../..", import.meta.url).pathname);
const require = createRequire(join(repo, "panel/package.json"));
const pw = require("@playwright/test");

const [out, tArg, ...jobs] = process.argv.slice(2);
if (!out || tArg === undefined || jobs.length === 0) {
  console.error("usage: hero_frames.mjs <out_dir> <t_seconds> <file.svg>:<css_width> [...]");
  process.exit(2);
}
mkdirSync(out, { recursive: true });
const t = Number(tArg);
let failed = 0;
for (const name of ["chromium", "firefox", "webkit"]) {
  let browser;
  try {
    // WebKit needs system libraries a desktop may lack; MIA_WEBKIT_PRELOAD names local copies (LD_PRELOAD).
    const preload = name === "webkit" ? process.env.MIA_WEBKIT_PRELOAD : undefined;
    browser = await pw[name].launch(preload ? { env: { ...process.env, LD_PRELOAD: preload } } : {});
  } catch (e) {
    console.error(`FAIL ${name}: cannot launch (${String(e).split("\n")[0]})`);
    failed = 1;
    continue;
  }
  for (const job of jobs) {
    const i = job.lastIndexOf(":");
    const file = resolve(job.slice(0, i));
    const width = Number(job.slice(i + 1));
    // The SVG opened as a document, so its animations can be paused at t (an <img> cannot be paused).
    const direct = await browser.newPage({ viewport: { width, height: 400 }, deviceScaleFactor: 1 });
    await direct.goto(pathToFileURL(file).href);
    await direct.evaluate((sec) => {
      const svg = document.documentElement;
      const w = Number(svg.getAttribute("width"));
      const h = Number(svg.getAttribute("height"));
      svg.setAttribute("width", String(window.innerWidth));
      svg.setAttribute("height", String((window.innerWidth * h) / w));
      for (const a of document.getAnimations()) {
        a.pause();
        a.currentTime = sec * 1000;
      }
    }, t);
    const box = await direct.evaluate(() => [window.innerWidth, Number(document.documentElement.getAttribute("height"))]);
    await direct.setViewportSize({ width: box[0], height: Math.ceil(box[1]) });
    await direct.waitForTimeout(100);
    const target = join(out, `${name}-${basename(file, ".svg")}-t${t}.png`);
    await direct.screenshot({ path: target, omitBackground: false });
    console.log(`wrote ${target}`);
    await direct.close();
  }
  await browser.close();
}
process.exit(failed);
