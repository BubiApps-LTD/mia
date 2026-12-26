// SPDX-License-Identifier: AGPL-3.0-only

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { plainSummary, TOOL_WORDS, toolWords } from "@/lib/tool-words";

// P24.08 (J-18): every registered MCP tool has plain words, so the panel never prints a tool name.

const SCHEMAS = readFileSync(
  resolve(import.meta.dirname, "../../../docs/mcp/tool-schemas.md"),
  "utf8",
);
const TOOLS = [...SCHEMAS.matchAll(/^## ([a-z][a-z0-9_]+)$/gm)].map((m) => m[1] ?? "");

describe("tool words (P24.08)", () => {
  it("has words for exactly the registered tools", () => {
    expect(TOOLS.length).toBeGreaterThan(90);
    expect(Object.keys(TOOL_WORDS).sort()).toEqual([...TOOLS].sort());
  });

  it("never puts approve or apply first, and never names a tool in its words", () => {
    for (const [tool, words] of Object.entries(TOOL_WORDS)) {
      expect(words, tool).not.toMatch(/^(Approved|Applied)\b/);
      expect(words, tool).not.toMatch(/[a-z]_[a-z]/);
    }
  });

  it("turns a session summary into plain words", () => {
    expect(plainSummary("5 calls: actions_get, sql_query, sync_status")).toBe(
      "5 requests: read a suggested change, ran a query, read the sync status",
    );
    expect(plainSummary("1 call: sql_page")).toBe("1 request: read more query results");
    expect(plainSummary("sql_query (project p_moscow, table fact_installs)")).toBe(
      "Ran a query (project p_moscow, table fact_installs)",
    );
    expect(plainSummary("7 calls: sql_query and 2 more")).toBe(
      "7 requests: ran a query and 2 more",
    );
    // an unknown identifier is data and stays; text in another script passes through
    expect(plainSummary("Sync of fact_installs from google_ads finished")).toBe(
      "Sync of fact_installs from google_ads finished",
    );
    expect(plainSummary("Москва 東京")).toBe("Москва 東京");
    // P24.96: a tool whose every call failed keeps the server's mark, never reads as done
    expect(plainSummary("3 calls: actions_propose (failed), sql_query")).toBe(
      "3 requests: suggested an ad change (failed), ran a query",
    );
  });

  it("does not echo an unknown tool name", () => {
    expect(toolWords("evil_tool")).toBe("Another request");
    expect(toolWords("sql_query")).toBe("Ran a query");
  });
});
