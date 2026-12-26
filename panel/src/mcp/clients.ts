// SPDX-License-Identifier: AGPL-3.0-only

import { ageText } from "@/lib/time";
import type { McpTab, McpTokenInfo } from "@/api/client";

/** Where the agent runs (P13.21): the first question of the connect flow. */
export type AgentPlace = "server" | "remote";

export const PLACES: readonly { id: AgentPlace; label: string; hint: string }[] = [
  {
    id: "server",
    label: "On this computer",
    hint: "The computer MIA runs on: your own computer, or the server itself.",
  },
  {
    id: "remote",
    label: "On another computer",
    hint: "A laptop that reaches MIA over the internet, or a web app such as ChatGPT. Needs a public HTTPS address.",
  },
];

/** The clients of the Agents page's "Connect your agent" tab (P13.11), in tab order. */
export const CLIENTS = [
  { id: "claude_desktop", label: "Claude Desktop" },
  { id: "claude_code", label: "Claude Code" },
  { id: "codex", label: "Codex" },
  { id: "chatgpt", label: "ChatGPT" },
  { id: "cursor", label: "Cursor" },
  { id: "vscode", label: "VS Code" },
  { id: "other", label: "Other" },
] as const;

export type ClientId = (typeof CLIENTS)[number]["id"];

/** Clients that normally run on the owner's own computer, not on the server (P13.27, R-11). */
export const DESKTOP_CLIENTS: readonly ClientId[] = ["claude_desktop", "cursor", "vscode"];

/** The places a client can run: ChatGPT connects from the internet, so only from another computer. */
export function placesFor(client: ClientId): (typeof PLACES)[number][] {
  return PLACES.filter((p) => client !== "chatgpt" || p.id === "remote");
}

/**
 * Where the chosen client most likely runs (P20.04, X-26): the place follows the client. ChatGPT is always
 * remote; a desktop client is on the owner's computer, which is MIA's own computer on a loopback install
 * and another computer once MIA has a public address; a command-line client runs beside MIA.
 */
export function placeFor(client: ClientId, publicUrl: string | null): AgentPlace {
  if (client === "chatgpt") return "remote";
  return publicUrl !== null && DESKTOP_CLIENTS.includes(client) ? "remote" : "server";
}

/** ChatGPT signs in with OAuth; every other client takes a scoped token. */
export function usesToken(client: ClientId): boolean {
  return client !== "chatgpt";
}

/** The token name the create form starts with: the client and where it runs (U-28, V-02). */
export function defaultTokenName(client: ClientId, place: AgentPlace): string {
  const label = CLIENTS.find((c) => c.id === client)?.label ?? "Agent";
  return place === "server" ? `${label} on this computer` : `${label} on another computer`;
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
  /** How the box wraps (P24.63); a command unless said otherwise. */
  kind?: "secret" | "command" | "config";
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
  /**
   * The token replaces the client's agent-header entry (P24.79, an agent that asked for Suggest ad
   * changes): Claude Code removes the `mia` server the helper added before adding it with the token.
   */
  replacesHelper?: boolean;
}

/** P24.79: the hand-over line of a token made because the agent asked to suggest ad changes. */
export const REPLACE_HELPER_TEXT = "Replace the agent-header entry of your client with this line.";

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
            { label: "MIA MCP token", text: token, kind: "secret" },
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
          text:
            ctx.replacesHelper === true
              ? `${REPLACE_HELPER_TEXT} Run it in a terminal.`
              : "Run this in a terminal.",
          code: [
            {
              label: "Claude Code command",
              text: `${ctx.replacesHelper === true ? "claude mcp remove mia && " : ""}claude mcp add --transport http mia ${shellQuote(ctx.endpoint)} --header ${shellQuote(header)}`,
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
    case "codex":
      return [
        {
          title: "Add MIA to Codex",
          text: "Run these in a terminal.",
          code: [
            { label: "Codex token variable", text: `export MIA_MCP_TOKEN=${shellQuote(token)}` },
            {
              label: "Codex command",
              text: `codex mcp add mia --url ${shellQuote(ctx.endpoint)} --bearer-token-env-var MIA_MCP_TOKEN`,
            },
          ],
        },
        {
          title: "Check the connection",
          text: "Start Codex, run /mcp and see mia listed.",
          code: [{ label: "Codex check command", text: "/mcp" }],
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
              kind: "config",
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
    case "vscode":
      // P25.16: the same `code --add-mcp` line the backend's `client_snippets` returns as `vscode`
      return [
        {
          title: "Add MIA to VS Code",
          text: "Run this in a terminal on the computer with VS Code. It adds MIA to your VS Code user profile.",
          code: [
            {
              label: "VS Code command",
              text: `code --add-mcp ${shellQuote(
                JSON.stringify({
                  name: "mia",
                  type: "http",
                  url: ctx.endpoint,
                  headers: { Authorization: `Bearer ${token}` },
                }),
              )}`,
            },
          ],
        },
        {
          title: "Check the connection",
          text: "In VS Code, run MCP: List Servers from the Command Palette and see mia running.",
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
          text: "Ask your agent what MIA can do. It answers with things like listing your projects and running a query on your data.",
          check: true,
        },
      ];
  }
}

/**
 * The hand-over prompt (P24.06): a fixed English prompt the human pastes into the agent. It names the MCP URL
 * and the client, never a token (U-08): the human puts the token into the client's settings, not the chat.
 */
export function handOverPrompt(client: ClientId, endpoint: string): string {
  const label = CLIENTS.find((c) => c.id === client)?.label ?? "Other";
  return `Connect to my MIA server at ${endpoint}.
Client: ${label}. I set up the client myself; never ask me to paste a token or a key into this chat.
First check MIA's setup status and tell me what is missing.
When a source needs a key, make a one-time key entry page and send me its link.`;
}

/** "Waiting for first call…" until the call log has a call, then "Last call 12 min ago". */
export function lastCallText(at: string | null, now: Date = new Date()): string {
  if (at === null) return "Waiting for first call…";
  const when = ageText(at, now);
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

/** The short permission names a token row and a preset card show (the checkboxes say what each allows). */
export const PERMISSION_NAMES: Record<McpTokenInfo["scopes"][number], string> = {
  read: "Read data",
  sync: "Request syncs",
  propose: "Suggest ad changes",
  memory: "Write project memory",
  configure: "Change setup",
  secrets: "Key entry pages",
  admin: "Administer",
};

/** How a token's table allowlist reads: ``null`` tables mean every table (P17.44). */
export function tableAccessText(
  tables: readonly string[] | null,
  userLevelTables: boolean,
): string {
  const listed = tables === null ? "Every table" : tables.join(", ");
  return userLevelTables ? listed : `${listed}; user-level tables refused`;
}

/** A token lifetime a create path offers (P24.42, `mia.manage.tokens.EXPIRY_DAYS`); null = never. */
export type ExpiryDays = 7 | 30 | 90 | 365;

export const EXPIRY_CHOICES: readonly { days: ExpiryDays | null; label: string }[] = [
  { days: null, label: "Never" },
  { days: 7, label: "In 7 days" },
  { days: 30, label: "In 30 days" },
  { days: 90, label: "In 90 days" },
  { days: 365, label: "In 1 year" },
];

/**
 * The lifetime a new token starts on (P24.60, OPS-03): 90 days, so a token never lasts forever by default;
 * Never stays a choice. Replaces the P24.42 "Never by default" assumption (owner decision a).
 */
export const DEFAULT_EXPIRY_DAYS: ExpiryDays = 90;

export const EXPIRY_HINT = "A token that expires stops working on that date; make a new one then.";

/** The select value of an expiry choice ("never" for null). */
export function expiryValue(days: ExpiryDays | null): string {
  return days === null ? "never" : String(days);
}

/** The expiry a select value stands for. */
export function expiryFromValue(value: string): ExpiryDays | null {
  const found = EXPIRY_CHOICES.find((c) => expiryValue(c.days) === value);
  return found === undefined ? null : found.days;
}

/**
 * The live local agent grant (P21.08), or undefined. Without it `docker exec mia agent-header` makes no
 * token, so no screen may claim the local agent needs none (P24.59, INDIE-07).
 */
export function liveGrant(tab: McpTab): McpTokenInfo | undefined {
  return tab.tokens.find((t) => t.kind === "grant" && t.active);
}

/** "Allowed: Read data, Change setup": the grant's permissions in the panel's words (P24.59). */
export function grantText(grant: McpTokenInfo): string {
  return `Allowed: ${grant.scopes.map((s) => PERMISSION_NAMES[s]).join(", ")}`;
}

/**
 * The scopes the token form starts on for a link that asked for permissions (P24.79): the live local agent
 * grant's scopes plus the ones asked for, or Read data plus them without a grant.
 */
export function askedScopes(
  tab: McpTab,
  requested: readonly McpTokenInfo["scopes"][number][],
): McpTokenInfo["scopes"][number][] {
  const base = liveGrant(tab)?.scopes ?? ["read"];
  return [...base, ...requested.filter((p) => !base.includes(p))];
}
