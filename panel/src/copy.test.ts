// SPDX-License-Identifier: AGPL-3.0-only

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { render, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { describe, expect, it } from "vitest";

import { App } from "@/app";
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

  for (const path of routePaths()) {
    it(`${path} renders no tool name, generation number or PROPOSED`, async () => {
      const router = createAppRouter({ initialPath: path });
      render(createElement(App, { router, client: demoClient() }));
      await settle(router);
      expect(internalWords(renderedText())).toEqual([]);
    }, 30_000);
  }
});
