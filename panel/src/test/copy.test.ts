// SPDX-License-Identifier: AGPL-3.0-only

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import ts from "typescript";
import { describe, expect, it } from "vitest";

// P13.14 copy pass: every user-facing string in the panel follows the glossary and the general rules of
// the copy audit (docs/research/panel-ux-2026-11/copy-audit.md) and the persona review
// (persona-consolidated.md §3). The check reads every string literal, template text and JSX text of the
// panel source (comments and identifiers are not copy) and refuses the retired wording, so a later
// change cannot bring it back.

const sources = import.meta.glob<string>(
  ["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}", "!../api/schema.d.ts"],
  {
    query: "?raw",
    import: "default",
    eager: true,
  },
);

/** Not copy: API routes ("PATCH /api/…/streams/{stream}") and bare identifiers ("connection-streams"). */
const TECHNICAL = /\/api\/|^[a-z0-9_.:{}/-]+$/;

const EQUALITY = new Set([
  ts.SyntaxKind.EqualsEqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsEqualsToken,
  ts.SyntaxKind.EqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsToken,
]);

/** A literal compared with a value (`c.name === "master key"`) names data from the API; it is never shown. */
function compared(node: ts.Node): boolean {
  const parent = node.parent as ts.Node | undefined;
  return (
    parent !== undefined && ts.isBinaryExpression(parent) && EQUALITY.has(parent.operatorToken.kind)
  );
}

/** Every piece of copy in one file: string literals, template parts and JSX text, with its line. */
function copyOf(path: string, text: string): { line: number; value: string }[] {
  const file = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: { line: number; value: string }[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) return;
    if (ts.isStringLiteral(node) && compared(node)) return;
    if (
      ts.isStringLiteral(node) ||
      ts.isNoSubstitutionTemplateLiteral(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddle(node) ||
      ts.isTemplateTail(node) ||
      ts.isJsxText(node)
    ) {
      const value = node.text.replace(/\s+/g, " ").trim();
      if (value !== "" && !TECHNICAL.test(value)) {
        found.push({ line: file.getLineAndCharacterOfPosition(node.getStart()).line + 1, value });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
}

/** Retired wording and the rule that retired it. */
const RETIRED: [RegExp, string][] = [
  [
    /\bGEN\b|\bgeneration\b|^(published )?snapshot$/i,
    'J-18 (P24.01): "Published 2026-12-21 14:05 UTC", never an internal generation number',
  ],
  [/\bmaster key\b/i, 'glossary: "encryption key" (docs and CLI keep "master key")'],
  [/official setup guide/i, "a guide link names its destination (connector.yaml guide titles)"],
  [/\b(un)?bind(s|ing|ings)?\b|\bbound\b/i, 'glossary: "assign" / "remove assignment"'],
  [/\b(account|project)-level\b|^-level\b/i, 'no dev notation: "shared" / "project-only"'],
  [
    /\bwarehouse run\b|\bpulled\b|\bpull (every|this)\b|\b(last|next) (complete )?pull\b/i,
    'glossary: "sync"',
  ],
  [/\bmark (for|the part)\b|\bmarks? the part\b/i, 'glossary: "assign"'],
  [/\b(account|project)-level\b/i, 'glossary: "shared connection" / "project-only connection"'],
  [/\bscopes?\b/i, 'glossary: "permissions"'],
  [/\bbackfill\b/i, 'glossary: "history import"'],
  [/\brestatement\b/i, 'glossary: "recent data refresh window"'],
  [/\bstreams?\b/i, 'glossary: "data feed"'],
  [
    /\bthe connectors?\b|\bintegrations?\b/i,
    'glossary: "source" (ChatGPT and claude.ai keep "connector")',
  ],
  [/\bTOTP\b/, 'glossary: "authenticator code"'],
  [/\bgeneration\b/i, 'glossary: "published snapshot"'],
  [
    /keeps only its hash|shown only now/i,
    'one-time secret: "Copy … now. You cannot view it again …"',
  ],
  [/\(s\)/, "no dev notation: pluralize instead of (s)"],
  [/\(optional\)\s*\(optional\)/i, '"(optional)" is appended once'],
  [/\bRepos\b/, 'say "Repositories"'],
  [/\bdeny[- ]list\b/i, '"Files agents cannot access"'],
  [/Dynamic Client Registration/, '"Allow apps to register themselves (advanced)"'],
  [/^Run again$|^Back to start$|^Approve all\b/, "copy audit rewrites 30, 32 and 40"],
  [/^Open the console$|^Get the credential$/, "copy audit rewrites 11 and 12"],
  [/^Aliases$/, '"Other project names (optional)"'],
  [/^Fill in:/, 'field errors are instructions: "Enter …"'],
  // P13.23 polish round 1 (docs/research/panel-ux-2026-11/verify-round1.md)
  [/\bpropos(e|ed|al|als)\b/i, 'one term for what the agent sends: "suggested change" (V-10)'],
  [/write master switch/i, '"Allow ad account changes" (V-15)'],
  [/^No MCP call yet/, '"No requests yet. Ask your agent a question …" (V-38)'],
  [/^Name and aliases$/, 'project Settings heading "Name" (V-39)'],
  [/^Ready to rotate\.$|^Key replacement$/, '"Rotate encryption key" (V-12)'],
  [/\bTLS ends at\b/, "no ops-speak on the public URL (U-57)"],
  [/one token reaches one owner/i, '"Each token covers one GitHub user or organization" (U-37)'],
  [/^No data yet\. Items without a project/, "empty state title and body differ (V-37)"],
  [/^Nothing needs your attention\.$/, '"All good: nothing needs your attention." (V-40)'],
];

/** A short label (no sentence punctuation) that starts with a verb and then an article. */
const ARTICLE_BUTTON =
  /^(Add|Assign|Back up|Connect|Create|Delete|Disable|Download|Enable|Load|Open|Remove|Replace|Revoke|Save|Test|Turn on|Turn off) (the|a|an) [^.:;?!]*$/;
/** The glossary's own call to action ("Connect a source", persona §3.2) is the one exception. */
const GLOSSARY_ACTIONS = new Set(["Connect a source"]);

describe("panel copy (P13.14)", () => {
  const copy = Object.entries(sources).flatMap(([path, text]) =>
    copyOf(path, text).map((c) => ({
      ...c,
      where: `${path.replace(/^\.\.\//, "src/")}:${String(c.line)}`,
    })),
  );

  it("reads the panel source", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(50);
    expect(copy.some((c) => c.value === "How to get the key")).toBe(true);
  });

  it("uses the glossary and none of the retired wording", () => {
    const offending = copy.flatMap((c) =>
      RETIRED.filter(([pattern]) => pattern.test(c.value)).map(
        ([, rule]) => `${c.where} "${c.value}" → ${rule}`,
      ),
    );
    expect(offending).toEqual([]);
  });

  it("shows dates as local time, with the exact UTC time only on hover (U-55, P13.23)", () => {
    const offending = Object.entries(sources).flatMap(([path, text]) =>
      text
        .split("\n")
        .map((line, i) => ({ line, at: `${path.replace(/^\.\.\//, "src/")}:${String(i + 1)}` }))
        .filter(({ line }) => line.includes("formatUtc("))
        // P24.01 (J-18, P24 binding rule "Times are UTC in one format"): the published time of the
        // data agents read is "Published 2026-12-21 14:05 UTC", written by publishedText only
        .filter(
          ({ line }) => !/function formatUtc\(|\btitle\b|`Published \$\{formatUtc\(/.test(line),
        )
        // P24.03 (P24 binding rule "Times are UTC in one format"): the Activity stream says who did
        // what and when in UTC, the same times its export and activity_list carry
        .filter(({ at }) => !at.startsWith("src/activity/"))
        // P24.10: an open request's page stops opening at a UTC time, the same time human_requests_list
        // gives the agent
        .filter(({ at }) => !at.startsWith("src/connections/open-requests.tsx"))
        // P24.05: a connection's run history and its last successful sync are UTC, the same times
        // connection_get's recent_runs gives the agent; written by runTime only
        .filter(({ at }) => !at.startsWith("src/connections/fix.ts"))
        // P24.02: Home's agent sessions, freshness rows and memory changes are UTC, the same times
        // activity_list and the Activity page carry
        .filter(({ at }) => !at.startsWith("src/home/"))
        // P24.05 review (X-10): the Memory tab's History rows are the project's memory events of the
        // Activity stream, in the same UTC times activity_list carries
        .filter(
          ({ at, line }) =>
            !(
              at.startsWith("src/projects/memory/memory-tab.tsx") &&
              line.includes("formatUtc(e.at)")
            ),
        )
        .map(({ at, line }) => `${at}: ${line.trim()}`),
    );
    expect(offending).toEqual([]);
  });

  it("writes buttons verb first, without an article", () => {
    const offending = copy
      .filter((c) => c.value.length <= 40 && ARTICLE_BUTTON.test(c.value))
      .filter((c) => !GLOSSARY_ACTIONS.has(c.value))
      .map((c) => `${c.where} "${c.value}"`);
    expect(offending).toEqual([]);
  });

  // P24.08 (J-18): no copy names an MCP tool; agent-facing hints say "ask your agent to …" in plain words.
  // The tool words of src/lib/tool-words.ts are the one place that knows the names, as map keys.
  it("names no MCP tool", () => {
    const schemas = readFileSync(
      resolve(import.meta.dirname, "../../../docs/mcp/tool-schemas.md"),
      "utf8",
    );
    const tools = [...schemas.matchAll(/^## ([a-z][a-z0-9_]+)$/gm)].map((m) => m[1] ?? "");
    expect(tools.length).toBeGreaterThan(90);
    const pattern = new RegExp(`(^|[^A-Za-z0-9_])(${tools.join("|")})($|[^A-Za-z0-9_])`);
    const offending = copy
      // test fixtures play the server, whose summaries do name tools
      .filter((c) => !/^(\.\/|src\/test\/)|-fixture\.ts:/.test(c.where))
      .filter((c) => pattern.test(c.value))
      .map((c) => `${c.where} "${c.value}"`);
    expect(offending).toEqual([]);
  });
});
