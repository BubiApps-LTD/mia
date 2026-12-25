// SPDX-License-Identifier: AGPL-3.0-only

import { render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  type ActivityEvent,
  createApiClient,
  getCsrfToken,
  setCsrfToken,
  type ActionsList,
  type ConnectionSummary,
  type MemoryProposals,
  type UnassignedList,
} from "@/api/client";
import {
  connection,
  failing,
  held,
  NO_REQUESTS,
  NO_UNASSIGNED,
  proposal,
  session,
} from "@/home/home-fixture";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

// P24.02: Home at `/` (mockups 01, 01e, 01l, 02a, 02b). The server is faked with fetch; every number on
// the page comes from the one Needs you selector the sidebar badges read.

const PROJECTS = [
  { project_id: "p-puzzle", name: "Kite Notes", apps: [] },
  { project_id: "p-habit", name: "Moss Tracker", apps: [] },
];

const ENDPOINT = "http://127.0.0.1:8790/mcp";

/** The metrics:guard word list (infra/scripts/metrics_guard.py FORBIDDEN): no business metric (U-01). */
const METRIC_WORDS =
  /\b(roas|roi|ltv|arpu|arppu|arpdau|cpi|cpa|ctr|cvr|retention|churn|score|signal|forecast|predicted|prediction|projected|projection|anomaly)s?\b/i;
const CURRENCY = /[$€£¥₺]|\b(USD|EUR|GBP|JPY|TRY)\b/;

class FakeHome {
  hold = false;
  setup: Record<string, unknown> = {
    completed: true,
    completed_at: "2026-12-21T14:02:00Z",
    mode: "connect",
    project_id: null,
    master_key: { generated: false, downloaded_at: null },
    demo: { status: "idle", error: null, window_start: null, window_end: null },
    starter_questions: [],
  };
  actions: ActionsList = { pending_approval: 0, proposals: [] };
  heldWrites: Record<string, MemoryProposals["proposals"]> = {};
  connections: ConnectionSummary[] = [];
  agentEvents: ActivityEvent[] = [];
  memoryEvents: ActivityEvent[] = [];
  activityRequests: URL[] = [];
  /** P24.38: the Settings read behind Home's System line; null answers 404 like a server without it. */
  settings: {
    security: { totp_enabled: boolean };
    backups: { files: { modified_at: string }[] };
  } | null = null;
  /** P24.34: GET paths that answer 500. */
  broken = new Set<string>();
  /** P24.59: the tokens of GET /api/mcp; a live kind "grant" is the local agent's access. */
  mcpTokens: Record<string, unknown>[] = [];
  /** P24.60: the unassigned items of GET /api/unassigned. */
  unassigned: UnassignedList = NO_UNASSIGNED;

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const path = url.pathname;
    if (path === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: true,
        csrf_token: "c",
      });
    }
    if (path === "/api/system") return json({ name: "MIA", version: "0.0.0" });
    if (this.hold) return new Promise<Response>(() => undefined);
    if (this.broken.has(path)) return json({ detail: "the server failed" }, 500);
    if (path === "/api/setup") return json(this.setup);
    if (path === "/api/settings" && this.settings !== null) {
      return json({
        ...this.settings,
        backups: { keep: 7, max_keep: 90, directory: "/data/backups", ...this.settings.backups },
      });
    }
    if (path === "/api/projects") return json(PROJECTS);
    if (path === "/api/actions") return json(this.actions);
    const memory = /^\/api\/projects\/([^/]+)\/memory\/proposals$/.exec(path);
    if (memory?.[1] !== undefined) {
      return json({
        project_id: memory[1],
        provenance: "",
        proposals: this.heldWrites[memory[1]] ?? [],
      });
    }
    if (path === "/api/connections") return json(this.connections);
    if (path === "/api/human-links/open") return json(NO_REQUESTS);
    if (path === "/api/unassigned") return json(this.unassigned);
    if (path === "/api/mcp") {
      return json({
        endpoint: ENDPOINT,
        tokens: this.mcpTokens,
        projects: [],
        presets: [
          { id: "setup", label: "Set up MIA with my agent", scopes: ["read", "configure"] },
        ],
      });
    }
    if (path === "/api/activity") {
      this.activityRequests.push(url);
      const kind = url.searchParams.get("kind");
      const events =
        kind === "agent" ? this.agentEvents : kind === "memory" ? this.memoryEvents : [];
      return json({ events, next_cursor: null });
    }
    return json({ detail: `not in this fake: ${request.method} ${path}` }, 404);
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderHome(server: FakeHome, path = "/") {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  return render(<App router={createAppRouter({ initialPath: path })} client={client} />);
}

/** The install of mockup 01: three ad changes, one held memory edit, one failing key; 2 agents. */
function busyInstall(): FakeHome {
  const server = new FakeHome();
  server.actions = {
    pending_approval: 3,
    proposals: [
      proposal("p-1", { created_at: "2026-12-21T14:00:00Z" }),
      proposal("p-2", { created_at: "2026-12-21T10:40:00Z" }),
      proposal("p-3", { created_at: "2026-12-21T09:00:00Z" }),
    ],
  };
  server.heldWrites = { "p-puzzle": [held("m-1")] };
  server.connections = [
    failing("c-rc", { owner_project_id: "p-habit" }),
    connection("c-store", {
      source: "app_store",
      display_name: "App Store Connect",
      last_sync_at: "2026-12-21T14:00:00Z",
      sync: { ...connection("x").sync, covered_through: "2026-11-04" },
    }),
  ];
  server.agentEvents = [
    session("1", "t-1", 14),
    session("2", "t-2", 9, { actor: "Агент 東京 ✓" }),
    session("3", "t-1", 6),
  ];
  server.memoryEvents = [
    {
      ...session("m", "t-1", 1),
      event_id: "memory:1",
      kind: "memory",
      summary: "updated the note ads",
      call_count: null,
    },
    {
      ...session("m2", "t-1", 1),
      event_id: "memory:2",
      kind: "memory",
      actor_kind: "admin",
      actor: "Admin",
      token_id: null,
      summary: "confirmed decisions (revision 1)",
      call_count: null,
    },
  ];
  return server;
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("Home at / (P24.02)", () => {
  it("shows Needs you, agent activity, freshness and memory with counts that agree with the badges", async () => {
    const { container } = renderHome(busyInstall());
    await screen.findByRole("heading", { level: 1, name: "Home" });
    await waitFor(() => {
      expect(screen.getByTestId("home-headline")).toHaveTextContent("Five items need you.");
    });
    const rows = within(screen.getByRole("list", { name: "Needs you" })).getAllByRole("listitem");
    expect(rows).toHaveLength(5);
    // the sidebar badges come from the same rows: 4 for Approvals, 1 for Connections
    const nav = screen.getByRole("navigation", { name: "Main" });
    const approvals = within(nav).getByRole("link", { name: "Approvals" }).closest("li");
    const conns = within(nav).getByRole("link", { name: "Connections" }).closest("li");
    await waitFor(() => {
      expect(approvals).toHaveTextContent("4 waiting for you");
    });
    expect(conns).toHaveTextContent("1 need you");

    expect(await screen.findByTestId("agent-count")).toHaveTextContent("2 agents · 29 calls");
    expect(document.body).not.toHaveTextContent(/2 agents · (?!29 calls)\d+ calls/);
    const sessions = within(screen.getByRole("list", { name: "Agent sessions" })).getAllByRole(
      "listitem",
    );
    expect(sessions[1]).toHaveTextContent("Агент 東京 ✓");

    const freshness = await screen.findByRole("list", { name: "Freshness by project and source" });
    expect(freshness).toHaveTextContent("project × source");
    expect(freshness).toHaveTextContent("Failing");
    // P24.33: each source names its data-through day and last good sync, without a detour to Data
    const kiteSources = within(freshness).getByRole("list", { name: "Kite Notes sources" });
    expect(kiteSources).toHaveTextContent("Data through 2026-11-04");
    expect(kiteSources).toHaveTextContent("last good sync");
    expect(
      screen.getByText("Fresh = the last sync worked. Stores report a day or more late."),
    ).toBeInTheDocument();
    // the admin's own memory change reads "You …"
    expect(await screen.findByRole("list", { name: "Memory changes" })).toHaveTextContent(
      "You confirmed decisions (revision 1)",
    );
    expect(await screen.findByRole("list", { name: "Memory changes" })).toHaveTextContent(
      "updated the note ads",
    );
    expect(screen.getByRole("link", { name: "Settings →" })).toHaveAttribute(
      "href",
      "/settings/system",
    );
    expect(screen.queryByText("Connect your agent")).toBeNull();
    await expectAccessible(container);
  });

  it("renders a 300-character text and a non-Latin agent name whole, with the full text as tooltip", async () => {
    const server = new FakeHome();
    const long =
      "Installs flattened after 12 Dec on android us; the agent raises the daily budget. "
        .repeat(4)
        .slice(0, 300);
    server.actions = {
      pending_approval: 1,
      proposals: [
        proposal("p-1", {
          proposed_by: "Агент 東京 ✓",
          actions: [
            {
              action_id: "a",
              action_type: "set_budget",
              entity: long,
              source: "google_ads",
              connection_id: "conn-google",
              campaign_id: "",
              demo_sandbox: false,
              entity_may_have_changed: false,
              status: "pending_approval",
            },
          ],
        }),
      ],
    };
    server.agentEvents = [session("1", "t-1", 2)];
    renderHome(server);
    const list = await screen.findByRole("list", { name: "Needs you" });
    // P24.52: the row names the action (actionTitle) before the entity
    const detail = within(list).getByText(`Агент 東京 ✓ · Set budget on ${long}`);
    expect(detail).toHaveAttribute("title", `Агент 東京 ✓ · Set budget on ${long}`);
    expect(detail.className).not.toMatch(/\btruncate\b/);
    expect(detail.textContent).not.toContain("…");
  });

  it("shows skeletons and no badge while loading", async () => {
    const server = new FakeHome();
    server.hold = true;
    renderHome(server);
    await screen.findByRole("heading", { level: 1, name: "Home" }).catch(() => undefined);
    // the setup gate itself waits for /api/setup: the page shows its skeleton
    expect(await screen.findAllByRole("status")).not.toHaveLength(0);
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(nav).not.toHaveTextContent(/waiting for you|need you/);
    expect(document.body).not.toHaveTextContent(/items? needs? you\./);
  });

  // P24.59 (INDIE-07): "needs no token" only holds while the local agent is allowed; without the grant
  // agent-header makes no token and the server refuses the call.
  it("claims a token-less Claude Code only with a live local agent grant", async () => {
    const server = new FakeHome();
    renderHome(server);
    await screen.findByRole("region", { name: "Claude Code command" });
    expect(document.body).not.toHaveTextContent(/Claude Code on this computer needs no token/);
    expect(
      screen.getByText(/^Allow the agent on this machine first; then Claude Code needs no token\./),
    ).toBeInTheDocument();
    expect(screen.getByText("Allow the agent on this machine")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Allow this agent" })).toBeInTheDocument();
  });

  it("keeps the token-less Claude Code line when the local agent is allowed", async () => {
    const server = new FakeHome();
    server.mcpTokens = [
      {
        token_id: "grant_local",
        name: "Local agent (agent-header)",
        scopes: ["read"],
        projects: null,
        tables: null,
        user_level_tables: true,
        created_at: "2026-12-20T08:00:00Z",
        revoked_at: null,
        active: true,
        kind: "grant",
        expires_at: null,
        last_call_at: null,
      },
    ];
    renderHome(server);
    await screen.findByRole("region", { name: "Claude Code command" });
    expect(screen.getByText(/Claude Code on this computer needs no token/)).toBeInTheDocument();
    expect(screen.queryByText("Allow the agent on this machine")).toBeNull();
  });

  it("shows the first-run body until the first agent call, polling activity", async () => {
    const server = new FakeHome();
    renderHome(server);
    expect(await screen.findByRole("heading", { name: "Connect your agent" })).toBeInTheDocument();
    expect(screen.getByText("Waiting for the first call…")).toBeInTheDocument();
    const line = await screen.findByRole("region", { name: "Claude Code command" });
    expect(line).toHaveTextContent(ENDPOINT);
    expect(line).toHaveTextContent("agent-header");
    // P24.63: the shared copy box, with Copy in the header row above it
    expect(line).toHaveAttribute("data-copy-snippet", "command");
    const copy = screen.getByRole("button", { name: "Copy Claude Code command" });
    expect(copy.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("region", { name: "What to ask your agent" })).toHaveTextContent(
      "Set up MIA for my apps.",
    );
    expect(screen.queryByRole("list", { name: "Agent sessions" })).toBeNull();
    // the first call arrives: the console replaces the first-run body
    server.agentEvents = [session("1", "t-1", 1)];
    expect(await screen.findByTestId("agent-count", {}, { timeout: 15_000 })).toHaveTextContent(
      "1 agent · 1 call",
    );
    expect(screen.queryByRole("heading", { name: "Connect your agent" })).toBeNull();
  });

  it("names what waits above the first-run body before the first agent call (P24.60, INDIE-08)", async () => {
    const server = new FakeHome();
    const campaign = (id: string, name: string) => ({
      kind: "campaign" as const,
      name,
      account_id: id,
      assigned_project_id: null,
      connections: [],
      reason: "unbound",
      source: "google_ads",
      status: null,
      value: id,
    });
    server.unassigned = {
      ...NO_UNASSIGNED,
      campaigns: [campaign("1", "Brand us"), campaign("2", "Brand eu")],
    } as UnassignedList;
    server.connections = [
      connection("c-ads", {
        source: "google_ads",
        display_name: "Google Ads",
        needs_sign_in: true,
      }),
    ];
    renderHome(server);
    const list = await screen.findByRole("list", { name: "Needs you" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    const assign = rows.find((r) => r.textContent.includes("2 campaigns aren't in a project yet"));
    expect(
      within(assign as HTMLElement).getByRole("link", {
        name: "Assign: 2 campaigns aren't in a project yet",
      }),
    ).toHaveAttribute("href", "/connections/unassigned");
    // P24.58 (INDIE-17): a sign-in reads as "needs sign-in", never "is failing"
    const ads = rows.find((r) => r.textContent.includes("Google Ads needs sign-in"));
    expect(within(ads as HTMLElement).getByRole("link", { name: /^Sign in: / })).toHaveAttribute(
      "href",
      "/connections/c-ads",
    );
    await waitFor(() => {
      expect(screen.getByTestId("home-headline")).toHaveTextContent(
        // P24.94: the headline counts the two rows it stands above, not the three items behind them
        "Two items need you. Connect your agent; it does the rest.",
      );
    });
    expect(screen.getByRole("heading", { name: "Connect your agent" })).toBeInTheDocument();
  });

  it("shows no Needs you list before the first call when nothing waits (P24.60)", async () => {
    renderHome(new FakeHome());
    expect(await screen.findByRole("heading", { name: "Connect your agent" })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("home-headline")).toHaveTextContent(
        "MIA is running. Connect your agent; it does the rest.",
      );
    });
    expect(screen.queryByRole("list", { name: "Needs you" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Needs you" })).toBeNull();
  });

  it("says part of Needs you did not load before the first call when a read fails (P24.60)", async () => {
    const server = new FakeHome();
    server.broken.add("/api/unassigned");
    renderHome(server);
    expect(
      await screen.findByText("Part of Needs you did not load", {}, { timeout: 15_000 }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Not loaded: unassigned items\./)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Connect your agent" })).toBeInTheDocument();
  });

  it("shows the demo range and the starter questions as copy-only chips, with no business number", async () => {
    const server = busyInstall();
    server.setup = {
      ...server.setup,
      mode: "demo",
      demo: {
        status: "done",
        error: null,
        window_start: "2025-10-01",
        window_end: "2026-09-30",
      },
      starter_questions: [
        {
          text: "Which Kite Notes campaigns brought the most installs in September 2026?",
          needs: "all_projects",
        },
        { text: "Compare refunds for Moss Tracker on iOS and Android in 2026.", needs: "project" },
      ],
    };
    renderHome(server);
    expect(
      await screen.findByRole("heading", { name: "Demo data: 2025-10-01 – 2026-09-30 (UTC)" }),
    ).toBeInTheDocument();
    const ask = screen.getByRole("list", { name: "Ask your agent" });
    expect(within(ask).getAllByRole("button")).toHaveLength(2);
    expect(
      within(ask).getByRole("button", {
        name: "Copy: Compare refunds for Moss Tracker on iOS and Android in 2026.",
      }),
    ).toBeInTheDocument();
    await screen.findByTestId("agent-count");
    await screen.findByRole("list", { name: "Freshness by project and source" });
    // U-01: Home shows counts and states only, never a currency, a percentage or a metric word
    const text = document.body.textContent;
    expect(text).not.toMatch(CURRENCY);
    expect(text).not.toMatch(/%/);
    expect(text).not.toMatch(METRIC_WORDS);
  });
});

describe("Home Freshness on a demo install (P24.90)", () => {
  it("reads 'Sample data through <demo window end>' for demo sources, never a dash", async () => {
    const server = new FakeHome();
    server.setup = {
      ...server.setup,
      mode: "demo",
      demo: { status: "done", error: null, window_start: "2025-12-24", window_end: "2026-12-23" },
    };
    server.connections = [
      connection("c-demo-rc", {
        demo: true,
        demo_data: true,
        sync: { ...connection("x").sync, covered_through: null },
      }),
      connection("c-demo-store", {
        source: "app_store",
        display_name: "App Store Connect",
        demo: true,
        demo_data: true,
        sync: { ...connection("x").sync, covered_through: null },
      }),
    ];
    renderHome(server);
    const freshness = await screen.findByRole("list", { name: "Freshness by project and source" });
    const kiteSources = within(freshness).getByRole("list", { name: "Kite Notes sources" });
    await waitFor(() => {
      expect(kiteSources).toHaveTextContent("Sample data through 2026-12-23");
    });
    expect(within(kiteSources).getAllByText("Sample data through 2026-12-23")).toHaveLength(2);
    expect(kiteSources).not.toHaveTextContent("Sample data through —");
  });
});

describe("Home never says Nothing needs you before every read loaded (P24.34)", () => {
  it("names held memory edits as not loaded when the project list fails", async () => {
    const server = new FakeHome();
    server.agentEvents = [session("1", "t-1", 3)];
    server.broken.add("/api/projects");
    renderHome(server);
    expect(
      await screen.findByText(
        "Not loaded: held memory edits (the project list did not load). The rest of Home still works.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByTestId("home-headline")).not.toHaveTextContent("Nothing needs you.");
    expect(screen.getByTestId("home-headline")).toHaveTextContent("Part of Home did not load.");
    expect(screen.queryByText(/^Nothing needs you\./)).toBeNull();
  });
});

/** A backup made `hours` ago, as the Settings read lists it. */
function backupAgo(hours: number): { modified_at: string } {
  return { modified_at: new Date(Date.now() - hours * 3_600_000).toISOString() };
}

describe("Needs you keeps what loaded when one read fails (P24 review r1)", () => {
  it("still lists a pending ad change and its review link when only the token list fails", async () => {
    const server = busyInstall();
    server.broken.add("/api/mcp");
    renderHome(server);
    expect(
      await screen.findByText(
        "Not loaded: access tokens. The rest of Home still works.",
        {},
        { timeout: 15_000 },
      ),
    ).toBeInTheDocument();
    const list = await screen.findByRole("list", { name: "Needs you" });
    const ads = within(list)
      .getAllByRole("listitem")
      .filter((r) => r.textContent.includes("Ad change waits for your approval"));
    expect(ads).toHaveLength(3);
    expect(within(ads[0] as HTMLElement).getByRole("link", { name: /^Review/ })).toHaveAttribute(
      "href",
      expect.stringMatching(/^\/actions\/p-\d$/),
    );
    expect(screen.getByTestId("home-headline")).toHaveTextContent("Part of Home did not load.");
    expect(screen.queryByText(/^Nothing needs you\./)).toBeNull();
  });
});

describe("Home's System line (P24.38)", () => {
  it("names what to check: two-factor sign-in off and no local backup yet", async () => {
    const server = busyInstall();
    server.settings = { security: { totp_enabled: false }, backups: { files: [] } };
    renderHome(server);
    const line = await screen.findByRole("region", { name: "System: 2 to check" });
    const items = within(line).getAllByRole("listitem");
    expect(items.map((i) => i.textContent)).toEqual([
      expect.stringContaining("two-factor sign-in is off") as string,
      expect.stringContaining("no local backup yet") as string,
    ]);
    expect(within(line).getByRole("link", { name: "Open System & security" })).toHaveAttribute(
      "href",
      "/settings/system",
    );
    // not a Needs you item: the headline count and its rows stay as they were
    await waitFor(() => {
      expect(screen.getByTestId("home-headline")).toHaveTextContent("Five items need you.");
    });
    expect(
      within(screen.getByRole("list", { name: "Needs you" })).getAllByRole("listitem"),
    ).toHaveLength(5);
  });

  it("says the encryption key has no confirmed copy and a backup older than 2 days", async () => {
    const server = busyInstall();
    server.setup = { ...server.setup, master_key: { generated: true, downloaded_at: null } };
    server.settings = { security: { totp_enabled: true }, backups: { files: [backupAgo(72)] } };
    renderHome(server);
    const line = await screen.findByRole("region", { name: "System: 2 to check" });
    expect(line).toHaveTextContent("the encryption key has no confirmed copy");
    expect(line).toHaveTextContent("the newest local backup is older than 2 days");
  });

  it("renders nothing when every item is fine", async () => {
    const server = busyInstall();
    server.setup = {
      ...server.setup,
      master_key: { generated: true, downloaded_at: "2026-12-21T14:05:00Z" },
    };
    server.settings = { security: { totp_enabled: true }, backups: { files: [backupAgo(30)] } };
    renderHome(server);
    await waitFor(() => {
      expect(screen.getByTestId("home-headline")).toHaveTextContent("Five items need you.");
    });
    await screen.findByRole("list", { name: "Memory changes" });
    expect(screen.queryByText(/^System:/)).toBeNull();
    expect(screen.queryByRole("link", { name: "Open System & security" })).toBeNull();
  });

  it("renders nothing when the settings read fails", async () => {
    const server = busyInstall();
    server.settings = { security: { totp_enabled: false }, backups: { files: [] } };
    server.broken.add("/api/settings");
    renderHome(server);
    await waitFor(() => {
      expect(screen.getByTestId("home-headline")).toHaveTextContent("Five items need you.");
    });
    await screen.findByRole("list", { name: "Memory changes" });
    expect(screen.queryByText(/^System:/)).toBeNull();
  });
});
