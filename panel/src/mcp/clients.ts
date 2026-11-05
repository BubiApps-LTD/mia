// SPDX-License-Identifier: AGPL-3.0-only

import { lastSyncText } from "@/connections/state";

/** Where the agent runs (P13.21): the first question of the connect flow. */
export type AgentPlace = "server" | "remote";

export const PLACES: readonly { id: AgentPlace; label: string; hint: string }[] = [
  { id: "server", label: "On this server", hint: "The same machine MIA runs on." },
  {
    id: "remote",
    label: "On another computer",
    hint: "Your laptop, or a web app such as ChatGPT. Needs a public HTTPS address.",
  },
];

/** The clients of the Agents page's "Connect your agent" tab (P13.11), in tab order. */
export const CLIENTS = [
  { id: "claude_desktop", label: "Claude Desktop" },
  { id: "claude_code", label: "Claude Code" },
  { id: "chatgpt", label: "ChatGPT" },
  { id: "cursor", label: "Cursor" },
  { id: "other", label: "Other" },
] as const;

export type ClientId = (typeof CLIENTS)[number]["id"];

/** ChatGPT connects from the internet, so it is offered only for an agent on another computer. */
export function clientsFor(place: AgentPlace): (typeof CLIENTS)[number][] {
  return CLIENTS.filter((c) => place === "remote" || c.id !== "chatgpt");
}

/** ChatGPT signs in with OAuth; every other client takes a scoped token. */
export function usesToken(client: ClientId): boolean {
  return client !== "chatgpt";
}

/** The token name the create form starts with: the client and where it runs (U-28, V-02). */
export function defaultTokenName(client: ClientId, place: AgentPlace): string {
  const label = CLIENTS.find((c) => c.id === client)?.label ?? "Agent";
  return place === "server" ? `${label} on this server` : `${label} on my computer`;
}

/** The panel route that serves the same `mia.mcpb` as `mia mcp-bundle` (P13.21). */
export const BUNDLE_URL = "/api/mcp/bundle";
export const BUNDLE_FILE_NAME = "mia.mcpb";

/** Stands in for the token in the steps until a new token is created on this page. */
export const TOKEN_PLACEHOLDER = "YOUR_MIA_TOKEN";

/** A block that still carries the placeholder must not be copied: pasted, it fails without a reason (V-07). */
export function hasPlaceholder(text: string): boolean {
  return text.includes(TOKEN_PLACEHOLDER);
}

/** A code block of a step: exactly the text the Copy button copies (never a `$` prompt). */
export interface StepCode {
  label: string;
  text: string;
}

export interface ClientStep {
  title: string;
  text?: string;
  /** A file the panel serves, offered as a download button. */
  download?: { href: string; fileName: string; label: string };
  code?: StepCode[];
  /** A closed "more" disclosure under the step, for the command-line alternative. */
  more?: { summary: string; text: string; code: StepCode[] };
  /** The last step of every client: how to see that MIA is connected. */
  check?: boolean;
}

export interface ClientContext {
  endpoint: string;
  /** The token created on this page; null before one exists (the steps show `TOKEN_PLACEHOLDER`). */
  token: string | null;
}

const SAFE_SHELL = /^[A-Za-z0-9_@%+=:,./-]+$/;

/** POSIX shell quoting, like Python's `shlex.quote` (the backend's `client_snippets`). */
export function shellQuote(value: string): string {
  if (value !== "" && SAFE_SHELL.test(value)) return value;
  return `'${value.replace(/'/g, `'"'"'`)}'`;
}

/** The numbered steps for one client, with the real endpoint and the token where the client takes one. */
export function clientSteps(client: ClientId, ctx: ClientContext): ClientStep[] {
  const token = ctx.token ?? TOKEN_PLACEHOLDER;
  const header = `Authorization: Bearer ${token}`;
  switch (client) {
    case "claude_desktop":
      return [
        {
          title: "Download MIA extension",
          text: "Save mia.mcpb on the computer with Claude Desktop. The file holds no token.",
          download: {
            href: BUNDLE_URL,
            fileName: BUNDLE_FILE_NAME,
            label: "Download mia.mcpb",
          },
          more: {
            summary: "Prefer the command line?",
            text: "Run this on the MIA server, then copy mia.mcpb out of the data folder.",
            code: [
              {
                label: "Claude Desktop extension command",
                text: "docker exec mia mia mcp-bundle --out /data/mia.mcpb",
              },
            ],
          },
        },
        {
          title: "Install it in Claude Desktop",
          text: "Open mia.mcpb with Claude Desktop and choose Install. Fill in the two settings below.",
          code: [
            { label: "MIA MCP URL", text: ctx.endpoint },
            { label: "MIA MCP token", text: token },
          ],
        },
        {
          title: "Check the connection",
          text: "In Claude Desktop, open Settings → Extensions and see MIA enabled. Then start a chat and ask: Which projects does MIA have?",
          check: true,
        },
      ];
    case "claude_code":
      return [
        {
          title: "Add MIA to Claude Code",
          text: "Run this in a terminal.",
          code: [
            {
              label: "Claude Code command",
              text: `claude mcp add --transport http mia ${shellQuote(ctx.endpoint)} --header ${shellQuote(header)}`,
            },
          ],
        },
        {
          title: "Check the connection",
          text: "Start Claude Code, run /mcp and see mia connected.",
          code: [{ label: "Claude Code check command", text: "/mcp" }],
          check: true,
        },
      ];
    case "chatgpt":
      return [
        {
          title: "Turn on developer mode",
          text: "ChatGPT connects from the internet with OAuth, so it needs MIA's public HTTPS address and no token. In ChatGPT, open Settings → Apps and Connectors → Advanced settings and turn on Developer mode.",
        },
        {
          title: "Add MIA as a connector",
          text: "Choose Create, name it MIA, paste this URL as the MCP server URL and choose OAuth as the authentication.",
          code: [{ label: "ChatGPT connector URL", text: ctx.endpoint }],
        },
        {
          title: "Allow access",
          text: "ChatGPT opens the MIA panel. Sign in and allow access.",
        },
        {
          title: "Check the connection",
          text: "In a new chat, turn on MIA under Developer mode and ask: Which projects does MIA have?",
          check: true,
        },
      ];
    case "cursor":
      return [
        {
          title: "Add MIA to Cursor",
          text: "Paste this into .cursor/mcp.json in your project, or into ~/.cursor/mcp.json for every project.",
          code: [
            {
              label: "Cursor configuration",
              text: JSON.stringify(
                {
                  mcpServers: {
                    mia: { url: ctx.endpoint, headers: { Authorization: `Bearer ${token}` } },
                  },
                },
                null,
                2,
              ),
            },
          ],
        },
        {
          title: "Check the connection",
          text: "Open Cursor Settings → MCP and see mia with a green dot and its tools listed.",
          check: true,
        },
      ];
    case "other":
      return [
        {
          title: "Add MIA as an MCP server",
          text: "Use the Streamable HTTP transport with this URL.",
          code: [{ label: "MCP server URL", text: ctx.endpoint }],
        },
        {
          title: "Send the token",
          text: "Send this header with every request.",
          code: [{ label: "Authorization header", text: header }],
        },
        {
          title: "Only stdio?",
          text: "If your client runs only local commands, use this bridge as its command.",
          code: [
            {
              label: "Stdio bridge command",
              text: `docker exec -i -e MIA_MCP_TOKEN=${shellQuote(token)} mia mia mcp-stdio`,
            },
          ],
        },
        {
          title: "Check the connection",
          text: "Ask your agent which tools MIA has. It lists tools such as projects_list and sql_query.",
          check: true,
        },
      ];
  }
}

/** "Waiting for first call…" until the call log has a call, then "Last call 12 min ago". */
export function lastCallText(at: string | null, now: Date = new Date()): string {
  if (at === null) return "Waiting for first call…";
  const when = lastSyncText(at, now);
  if (when === "Just now") return "Last call just now";
  return when.endsWith(" ago") ? `Last call ${when}` : `Last call on ${when}`;
}

/** Questions to try; the agent does the math on MIA's raw data (U-01). */
export const TRY_ASKING = [
  "Which MIA projects do I have, and which sources feed each one?",
  "Using MIA, compare ad spend with revenue after refunds per campaign for the last 30 days.",
  "Using MIA, how did installs and trial starts move per country last week?",
  "Using MIA, list the newest one- and two-star App Store reviews.",
] as const;
