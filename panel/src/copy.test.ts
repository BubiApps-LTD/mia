// SPDX-License-Identifier: AGPL-3.0-only

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { render, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { App } from "@/app";
import { utcDay, utcText } from "@/lib/time";
import { createAppRouter } from "@/router";
import { demoClient, demoTraffic } from "@/test/demo-api";

// P24.08 (J-18): the operator text of every page, rendered on the demo fixture, names no MCP tool, no
// generation number and no "PROPOSED" label. Agent-facing hints say "ask your agent to …" in plain words.
// The tool list is the generated schema page (`mia dev mcp-docs`), so a new tool is checked the day it ships.

const SCHEMAS = readFileSync(
  resolve(import.meta.dirname, "../../docs/mcp/tool-schemas.md"),
  "utf8",
);
export const TOOL_NAMES = [...SCHEMAS.matchAll(/^## ([a-z][a-z0-9_]+)$/gm)].map((m) => m[1] ?? "");

/** What a route's params are filled with: the demo fixture's ids. */
const PARAMS: Record<string, string> = {
  $projectId: "p-moscow",
  $connectionId: "conn-ads",
  $proposalId: "pr-1",
  $linkId: "l1",
};

interface RouteLike {
  fullPath: string;
  options: { component?: unknown };
}

function routePaths(): string[] {
  const routes = Object.values(createAppRouter({ initialPath: "/" }).routesById) as RouteLike[];
  const paths = routes
    .filter((r) => r.options.component !== undefined && r.fullPath !== "")
    .map((r) => r.fullPath.replace(/\$[A-Za-z]+/g, (p) => PARAMS[p] ?? p))
    .map((p) => (p.length > 1 ? p.replace(/\/$/, "") : p));
  return [...new Set(paths)].sort();
}

/** The operator text of the page: its text and the names, titles and hints of its elements. */
function renderedText(): string {
  const attributes = [...document.querySelectorAll("[aria-label],[title],[placeholder],[alt]")].map(
    (el) =>
      ["aria-label", "title", "placeholder", "alt"].map((a) => el.getAttribute(a) ?? "").join(" "),
  );
  return [document.body.textContent, ...attributes].join("\n");
}

/** Every reason a text breaks J-18. */
export function internalWords(text: string): string[] {
  const found: string[] = [];
  for (const tool of TOOL_NAMES) {
    if (new RegExp(`(^|[^A-Za-z0-9_])${tool}($|[^A-Za-z0-9_])`).test(text)) found.push(tool);
  }
  const gen = /\bGEN \d+/.exec(text);
  if (gen !== null) found.push(gen[0]);
  if (text.includes("PROPOSED")) found.push("PROPOSED");
  return found;
}

/** A relative time the panel writes beside a `<time>`: an age ("12 min ago") or a planned moment. */
const RELATIVE = /^(Never|Just now|\d+ (min|h|days?) ago|any moment now)$/;

/** A span that ends at the time: "2026-12-21 13:48 UTC – 14:00 UTC" (utcRange). */
function spanEndsAt(shown: string, exact: string): boolean {
  const m = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC – (.+)$/.exec(shown);
  return m !== null && (m[1] === exact || m[1] === exact.slice(11));
}

/**
 * Every reason the page's times break the one time rule (P24.22): each `<time dateTime=X>` shows
 * `utcText(X)` (with or without seconds), `utcDay(X)`, the UTC time with how far off it is, or a relative
 * age whose title holds `utcText(X)`; the text has no AM/PM clock and no raw ISO instant.
 */
export function timeFaults(root: ParentNode, text: string): string[] {
  const found: string[] = [];
  for (const el of root.querySelectorAll("time")) {
    const value = el.getAttribute("datetime") ?? "";
    const shown = el.textContent.trim();
    const exact = utcText(value);
    const ok =
      shown === exact ||
      shown === utcText(value, { seconds: true }) ||
      shown === utcDay(value) ||
      shown.startsWith(`${exact} (in about `) ||
      spanEndsAt(shown, exact) ||
      (RELATIVE.test(shown) && (el.getAttribute("title") ?? "").includes(exact));
    if (!ok) found.push(`<time dateTime="${value}">${shown}</time>`);
  }
  for (const m of text.matchAll(/\b\d{1,2}:\d{2} ?(AM|PM)\b|\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/g)) {
    found.push(m[0]);
  }
  return found;
}

async function settle(router: ReturnType<typeof createAppRouter>) {
  await waitFor(() => {
    expect(router.state.status).toBe("idle");
  });
  // the page has stopped asking (a failed read retries once, a second later)
  await waitFor(
    () => {
      expect(Date.now() - demoTraffic.last).toBeGreaterThan(1500);
      expect(document.querySelector('[aria-busy="true"]')).toBeNull();
    },
    { timeout: 15_000, interval: 250 },
  );
}

describe("operator copy has no internal words (P24.08, J-18)", () => {
  it("reads the registered MCP tools", () => {
    expect(TOOL_NAMES.length).toBeGreaterThan(90);
    expect(TOOL_NAMES).toContain("actions_get");
    expect(TOOL_NAMES).toContain("connection_credential_link");
    expect(TOOL_NAMES).toContain("sql_page");
  });

  it("finds a tool name, a generation number and PROPOSED", () => {
    expect(internalWords("Ask your agent to call actions_get.")).toEqual(["actions_get"]);
    expect(internalWords("Published GEN 12")).toEqual(["GEN 12"]);
    expect(internalWords("Status: PROPOSED")).toEqual(["PROPOSED"]);
    expect(internalWords("Ask your agent to read the suggested change.")).toEqual([]);
    // part of a longer identifier is not the tool
    expect(internalWords("fact_sql_page_x")).toEqual([]);
  });

  it("finds a second time format", () => {
    const box = document.createElement("div");
    box.innerHTML =
      '<time datetime="2026-12-21T14:11:00Z" title="x">Dec 21, 2:11 PM</time>' +
      '<time datetime="2026-12-21T14:11:00Z" title="Your time">2026-12-21 14:11 UTC</time>' +
      '<time datetime="2026-12-21T14:11:00Z" title="2026-12-21 14:11 UTC · Your time">3 h ago</time>' +
      '<time datetime="2026-12-21T14:11:00Z" title="nothing">3 h ago</time>';
    expect(timeFaults(box, "at 4:50 AM, read 2026-12-21T14:11:00Z")).toEqual([
      '<time dateTime="2026-12-21T14:11:00Z">Dec 21, 2:11 PM</time>',
      '<time dateTime="2026-12-21T14:11:00Z">3 h ago</time>',
      "4:50 AM",
      "2026-12-21T14:11",
    ]);
  });

  // P24.22: the sweep runs in a zone far from UTC, so a local clock would show (Asia/Tokyo, UTC+9)
  let savedZone: string | undefined;
  beforeAll(() => {
    savedZone = process.env.TZ;
    process.env.TZ = "Asia/Tokyo";
  });
  afterAll(() => {
    process.env.TZ = savedZone;
  });

  for (const path of routePaths()) {
    it(`${path} renders no tool name, generation number or PROPOSED, and every time in UTC`, async () => {
      const router = createAppRouter({ initialPath: path });
      render(createElement(App, { router, client: demoClient() }));
      await settle(router);
      expect(internalWords(renderedText())).toEqual([]);
      expect(timeFaults(document, document.body.textContent)).toEqual([]);
    }, 30_000);
  }
});
