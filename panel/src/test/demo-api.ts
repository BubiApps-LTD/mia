// SPDX-License-Identifier: AGPL-3.0-only

// The demo fixture of the rendered-copy check and the command palette tests (P24.08): a signed-in panel
// with two projects (one named in Cyrillic and Japanese), a pending ad change, a held memory edit, a
// failing and a working connection, an open key request, memory notes and agent sessions whose calls name
// real MCP tools, so a page that prints a tool name, a generation number or an internal label is caught.
// Paths it does not know answer 404, which renders that region's error state (copy too).

import type {
  ActivityPage,
  McpCalls,
  McpTab,
  MemoryOverview,
  OpenRequests,
  ProjectInfo,
} from "@/api/client";
import { createApiClient, getCsrfToken } from "@/api/client";
import { connection, failing, held, NO_UNASSIGNED, proposal, session } from "@/home/home-fixture";

export const DEMO_PROJECTS: ProjectInfo[] = [
  {
    project_id: "p-puzzle",
    name: "Kite Notes",
    aliases: [],
    description: null,
    reporting_currency_hint: null,
    created_at: "2026-10-31T12:00:00Z",
    apps: [],
  },
  {
    project_id: "p-moscow",
    name: "Москва Maps",
    aliases: ["東京 Guide"],
    description: null,
    reporting_currency_hint: null,
    created_at: "2026-11-02T12:00:00Z",
    apps: [],
  },
];

const CONNECTIONS = [
  connection("conn-rc", {
    display_name: "RevenueCat",
    projects: [{ project_id: "p-puzzle", name: "Kite Notes" }],
  } as never),
  failing("conn-ads", {
    source: "google_ads",
    display_name: "東京 Ads account",
    projects: [{ project_id: "p-moscow", name: "Москва Maps" }],
  } as never),
];

function memory(projectId: string): MemoryOverview {
  const note = (slug: string, title: string) => ({
    slug,
    title,
    kind: "decision",
    summary: `${title}: what was decided and why.`,
    status: "active" as const,
    revision: 2,
    confirmed_revision: 2,
    author_kind: "agent",
    client_name: "Claude Code",
    body_bytes: 420,
    flags: [],
    updated: "2026-12-20T09:00:00Z",
  });
  return {
    provenance: "provenance: demo",
    project_id: projectId,
    brief: "",
    notes:
      projectId === "p-moscow"
        ? [note("tokyo-launch", "東京 launch plan"), note("moscow-pricing", "Москва pricing")]
        : [note("overview", "Overview")],
    archived: [],
    usage: {
      notes: 2,
      note_limit: 30,
      bytes_used: 840,
      bytes_limit: 80_000,
      pending_review: 0,
      to_review: 0,
    },
  };
}

const OPEN_REQUESTS: OpenRequests = {
  requests: [
    {
      purpose: "credential",
      requester: "Claude Code",
      connection_id: "conn-ads",
      connection_name: "東京 Ads account",
      project_id: "p-moscow",
      project_name: "Москва Maps",
      action_id: null,
      write_key: false,
      created_at: "2026-12-21T10:00:00Z",
      expires_at: "2026-12-22T10:00:00Z",
    },
  ],
};

const CALLS = (
  [
    ["sql_query", '{"project":"p-puzzle"}'],
    ["sync_status", null],
    ["actions_get", '{"proposal_id":"pr-1"}'],
    ["connection_credential_link", '{"connection_id":"conn-ads"}'],
    ["sql_page", null],
  ] as const
).map(([tool, args], n) => ({
  at: `2026-12-21T13:5${String(n)}:00Z`,
  tool,
  summary: tool,
  arguments: args,
  error: null,
  duration_ms: 120,
  row_count: tool === "sql_query" ? 12 : null,
}));

const ACTIVITY: ActivityPage = {
  events: [
    session("1", "t-1", 5, {
      summary: "5 calls: actions_get, connection_credential_link, sql_page, sql_query, sync_status",
      calls: CALLS,
    }),
  ],
  next_cursor: null,
};

const MCP_TAB: McpTab = {
  endpoint: "http://127.0.0.1:8790/mcp",
  public_url: null,
  tokens: [
    {
      token_id: "t-1",
      name: "Claude Code",
      scopes: ["read", "sync", "memory"],
      projects: null,
      tables: null,
      user_level_tables: true,
      created_at: "2026-12-01T08:00:00Z",
      revoked_at: null,
      active: true,
      kind: "token",
      expires_at: null,
      last_call_at: "2026-12-21T13:54:00Z",
    },
  ],
  projects: DEMO_PROJECTS.map((p) => ({ project_id: p.project_id, name: p.name })),
  presets: [{ id: "analyst", label: "Analyst", scopes: ["read", "sync", "memory"] }],
  default_preset: "analyst",
};

const MCP_CALLS: McpCalls = {
  limit: 50,
  calls: CALLS.map((c, n) => ({
    call_id: n + 1,
    called_at: c.at,
    tool: c.tool,
    arguments: c.arguments ?? "{}",
    duration_ms: 120,
    error: null,
    row_count: c.row_count,
    token_id: "t-1",
    token_name: "Claude Code",
  })),
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** The demo panel's answers by path; the second project's held edit sits in Approvals. */
export function demoBody(path: string): unknown {
  const project = /^\/api\/projects\/([^/]+)(\/.*)?$/.exec(path);
  if (project !== null) {
    const id = decodeURIComponent(project[1] ?? "");
    const rest = project[2] ?? "";
    const info = DEMO_PROJECTS.find((p) => p.project_id === id);
    if (info === undefined) return undefined;
    if (rest === "") return { project: info, bindings: [], connections: [] };
    if (rest === "/memory") return memory(id);
    if (rest === "/memory/proposals") {
      return {
        provenance: "provenance: demo",
        project_id: id,
        proposals: id === "p-moscow" ? [held("mp-1", { title: "Москва pricing" })] : [],
      };
    }
    if (rest === "/repos" || rest === "/cv-schemas") return [];
    return undefined;
  }
  switch (path) {
    case "/api/auth/status":
      return { setup_required: false, authenticated: true, totp_enabled: false, csrf_token: "c" };
    case "/api/system":
      return { name: "MIA", version: "0.9.2" };
    case "/api/setup":
      return {
        completed: true,
        completed_at: "2026-12-21T14:02:00Z",
        mode: "connect",
        project_id: null,
        master_key: { generated: true, downloaded_at: "2026-12-01T08:00:00Z" },
        demo: { status: "idle", error: null, window_start: null, window_end: null },
        starter_questions: [],
      };
    case "/api/projects":
      return DEMO_PROJECTS;
    case "/api/actions":
      return { pending_approval: 1, proposals: [proposal("pr-1")] };
    case "/api/connections":
      return CONNECTIONS;
    case "/api/human-links/open":
      return OPEN_REQUESTS;
    case "/api/unassigned":
      return NO_UNASSIGNED;
    case "/api/activity":
      return ACTIVITY;
    case "/api/mcp":
      return MCP_TAB;
    case "/api/mcp/calls":
      return MCP_CALLS;
    case "/api/auth/sessions":
      // P24.22: a signed-in session, so the time sweep reads the Sessions times
      return [
        {
          session_id: "s-demo",
          created_at: "2026-12-21T09:41:00Z",
          last_seen_at: "2026-12-21T14:00:00Z",
          expires_at: "2026-12-28T09:41:00Z",
          user_agent: "Mozilla/5.0 (X11; Linux x86_64) Firefox/133.0",
          current: true,
        },
      ];
    case "/api/github/connections":
    case "/api/sources":
      return [];
    default:
      return undefined;
  }
}

/** When the demo client last answered, so a test can wait until the page has stopped asking. */
export const demoTraffic = { last: 0 };

/** A panel API client answering from the demo fixture; `calls` records each request's method and path. */
/** The demo fixture as a client; `overrides` answers a GET path with another body (P24.60). */
export function demoClient(calls: string[] = [], overrides: Record<string, unknown> = {}) {
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const path = new URL(request.url).pathname;
      calls.push(`${request.method} ${path}`);
      demoTraffic.last = Date.now();
      const body =
        request.method !== "GET" ? undefined : path in overrides ? overrides[path] : demoBody(path);
      return Promise.resolve(
        body === undefined ? json({ detail: "Not in the demo fixture." }, 404) : json(body),
      );
    },
    csrfToken: getCsrfToken,
  });
}
