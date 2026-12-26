// SPDX-License-Identifier: AGPL-3.0-only

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { createApiClient, getCsrfToken, setCsrfToken } from "@/api/client";
import { App } from "@/app";
import { createAppRouter } from "@/router";
import { activeNav, crumbsFor, titleFor } from "@/shell/nav";
import { expectAccessible } from "@/test/axe";
import { THEME_STORAGE_KEY } from "@/theme/theme";

// P13.04: the app shell (sidebar, breadcrumb, account menu) on every signed-in page, URL-backed
// project tabs, the redirects, and login and the setup wizard outside the shell.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: ["notes"],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [],
};

class FakePanel {
  signedIn = true;
  setupRequired = false;
  setupCompleted = true;
  pending = 2;
  unassigned = 3;
  version = "0.9.2";
  calls: string[] = [];
  /** P24.01: the connections the freshness pill counts. */
  connections: unknown[] = [];
  /** P24.60: the access tokens of GET /api/mcp; null = the path is not in this fake. */
  tokens: unknown[] | null = null;
  /** P24.35: every read but the session check rejects the way a browser does when the server is gone. */
  offline = false;
  /** P24.35: a path that answers 500 (a server-side error, not an unreachable server). */
  failing: string | null = null;

  client() {
    return createApiClient({
      baseUrl: "http://panel.test",
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        const path = new URL(request.url).pathname;
        if (this.offline && path !== "/api/auth/status") {
          return Promise.reject(new TypeError("Failed to fetch"));
        }
        if (path === this.failing) {
          this.calls.push(`${request.method} ${path}`);
          return Promise.resolve(json({ detail: "Internal Server Error" }, 500));
        }
        return Promise.resolve(this.handle(request));
      },
      csrfToken: getCsrfToken,
    });
  }

  private handle(request: Request): Response {
    const path = new URL(request.url).pathname;
    this.calls.push(`${request.method} ${path}`);
    if (path === "/api/auth/status") {
      return json({
        setup_required: this.setupRequired,
        authenticated: this.signedIn,
        totp_enabled: false,
        csrf_token: this.signedIn ? "csrf-1" : null,
      });
    }
    if (path === "/api/system") return json({ name: "MIA", version: this.version });
    if (!this.signedIn) return json({ detail: "Not signed in." }, 401);
    if (path === "/api/auth/logout") {
      this.signedIn = false;
      return new Response(null, { status: 204 });
    }
    if (path === "/api/setup")
      return json({ completed: this.setupCompleted, master_key_downloadable: false });
    if (path === "/api/projects") return json([PROJECT]);
    if (path === "/api/projects/p-1")
      return json({ project: PROJECT, bindings: [], connections: [] });
    if (path === "/api/projects/p-1/repos") return json([]);
    if (path === "/api/projects/p-1/cv-schemas") return json([]);
    if (path === "/api/projects/p-1/memory") {
      return json({
        provenance: "provenance: test",
        project_id: "p-1",
        brief: "",
        notes: [],
        archived: [],
        usage: {
          notes: 0,
          note_limit: 30,
          bytes_used: 0,
          bytes_limit: 80_000,
          pending_review: 0,
          to_review: 0,
        },
      });
    }
    if (path === "/api/actions") {
      // P24.02: the badge counts the pending actions themselves (Home's Needs you rows)
      const actions = Array.from({ length: this.pending }, (_, i) => ({
        action_id: `a-${String(i)}`,
        action_type: "set_budget",
        entity: `Campaign ${String(i)}`,
        source: "google_ads",
        status: "pending_approval",
      }));
      const proposals =
        this.pending === 0
          ? []
          : [
              {
                proposal_id: "pr-1",
                project_id: "p-1",
                project_name: "Snap Notes",
                proposed_by: "Claude Code",
                created_at: "2026-12-21T14:00:00Z",
                expires_at: "2026-12-22T14:00:00Z",
                statuses: { pending_approval: this.pending },
                actions,
              },
            ];
      return json({ pending_approval: this.pending, proposals });
    }
    if (path === "/api/projects/p-1/memory/proposals") {
      return json({ provenance: "provenance: test", project_id: "p-1", proposals: [] });
    }
    if (path === "/api/human-links/open") return json({ requests: [] });
    if (path === "/api/connections") return json(this.connections);
    if (path === "/api/mcp" && this.tokens !== null) {
      return json({
        endpoint: "http://127.0.0.1:8790/mcp",
        public_url: null,
        tokens: this.tokens,
        projects: [],
        presets: [],
        default_preset: "setup",
      });
    }
    if (path === "/api/unassigned") {
      const item = (value: string) => ({
        kind: "campaign",
        source: "google_ads",
        value,
        name: `Campaign ${value}`,
        account_id: "123",
        status: null,
        reason: "unbound",
        assigned_project_id: null,
        connections: [{ connection_id: "conn-ads", display_name: "Google Ads" }],
      });
      return json({
        campaigns: Array.from({ length: this.unassigned }, (_, i) => item(String(i))),
        store_apps: [],
        ad_units: [],
        projects: [],
        generation: 1,
        published_at: null,
        truncated: false,
      });
    }
    return json({ detail: `not in this fake: ${path}` }, 404);
  }
}

/** A connection summary with just the fields the status model reads (connections/state.ts). */
function connection(id: string, overrides: Record<string, unknown> = {}): unknown {
  return {
    connection_id: id,
    source: "revenuecat",
    display_name: `Connection ${id}`,
    owner_project_id: null,
    projects: [],
    last_sync_at: null,
    status: "active",
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    sync: {
      activity: "idle",
      has_data: true,
      feeds_total: 1,
      feeds_done: 1,
      feeds_failed: 0,
      feeds_retrying: 0,
      feeds_attention: 0,
      awaiting_publish: false,
      next_run_at: null,
      covered_through: "2026-12-20",
      can_sync_now: true,
    },
    ...overrides,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderAt(panel: FakePanel, path: string) {
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={panel.client()} />);
  return router;
}

function sidebarNav() {
  return screen.findByRole("navigation", { name: "Main" });
}

/** Radix menus open on Enter (jsdom has no pointer events). */
async function openMenu(name: RegExp) {
  fireEvent.keyDown(await screen.findByRole("button", { name }), { key: "Enter" });
  return screen.findByRole("menu");
}

// Every signed-in page, with the breadcrumb it shows and the sidebar item it marks.
const PAGES: { path: string; crumbs: string[]; active: string | null }[] = [
  { path: "/", crumbs: ["Home"], active: "Home" },
  { path: "/projects", crumbs: ["Projects"], active: "Projects" },
  { path: "/activity", crumbs: ["Activity"], active: "Activity" },
  {
    path: "/projects/p-1/overview",
    crumbs: ["Projects", "Snap Notes", "Overview"],
    active: "Projects",
  },
  {
    path: "/projects/p-1/sources",
    crumbs: ["Projects", "Snap Notes", "Sources"],
    active: "Projects",
  },
  { path: "/projects/p-1/apps", crumbs: ["Projects", "Snap Notes", "Apps"], active: "Projects" },
  {
    path: "/projects/p-1/repos",
    crumbs: ["Projects", "Snap Notes", "Repositories"],
    active: "Projects",
  },
  { path: "/projects/p-1/skan", crumbs: ["Projects", "Snap Notes", "SKAN"], active: "Projects" },
  {
    path: "/projects/p-1/memory",
    crumbs: ["Projects", "Snap Notes", "Memory"],
    active: "Projects",
  },
  {
    path: "/projects/p-1/settings",
    crumbs: ["Projects", "Snap Notes", "Settings"],
    active: "Projects",
  },
  { path: "/connections", crumbs: ["Connections"], active: "Connections" },
  {
    path: "/connections/unassigned",
    crumbs: ["Connections", "Needs project assignment"],
    active: "Connections",
  },
  { path: "/connections/conn-ads", crumbs: ["Connections", "conn-ads"], active: "Connections" },
  { path: "/data", crumbs: ["Data"], active: "Data" },
  { path: "/actions", crumbs: ["Approvals"], active: "Approvals" },
  {
    path: "/actions/prop_1",
    crumbs: ["Approvals", "Suggested change"],
    active: "Approvals",
  },
  { path: "/actions/guardrails", crumbs: ["Approvals", "Guardrails"], active: "Approvals" },
  { path: "/agents", crumbs: ["Agents & access"], active: "Agents & access" },
  { path: "/settings/general", crumbs: ["Settings", "General"], active: "Settings" },
  { path: "/settings/security", crumbs: ["Settings", "Password & sign-in"], active: "Settings" },
  { path: "/settings/backups", crumbs: ["Settings", "Backups"], active: "Settings" },
  { path: "/settings/repos", crumbs: ["Settings", "Repositories"], active: "Settings" },
  { path: "/settings/logs", crumbs: ["Settings", "Logs"], active: "Settings" },
  { path: "/settings/about", crumbs: ["Settings", "About"], active: "Settings" },
  { path: "/does-not-exist", crumbs: ["Page not found"], active: null },
];

beforeEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

afterEach(() => {
  document.title = "";
});

describe("app shell (P13.04)", () => {
  it("shows the ADR-0060 sidebar groups in order, Approvals and Agents & access on their old paths", async () => {
    renderAt(new FakePanel(), "/");
    const nav = await sidebarNav();
    const groups = within(nav).getAllByRole("list");
    expect(
      groups.map(
        (g) => document.getElementById(g.getAttribute("aria-labelledby") ?? "")?.textContent,
      ),
    ).toEqual(["Work", "Data", "Setup", "System"]);
    expect(
      groups.map((g) =>
        within(g)
          .getAllByRole("link")
          .map((l) => l.textContent),
      ),
    ).toEqual([
      ["Home", "Approvals", "Activity"],
      ["Projects", "Data"],
      ["Connections", "Agents & access"],
      ["Settings"],
    ]);
    const hrefs = Object.fromEntries(
      within(nav)
        .getAllByRole("link")
        .map((link) => [link.textContent, link.getAttribute("href")]),
    );
    expect(hrefs).toEqual({
      Home: "/",
      Approvals: "/actions",
      Activity: "/activity",
      Projects: "/projects",
      Data: "/data",
      Connections: "/connections",
      "Agents & access": "/agents",
      Settings: "/settings/general",
    });
    expect(within(nav).queryByRole("link", { name: "MCP" })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "Actions" })).toBeNull();
    // P24.01: "Needs project assignment" left the sidebar (Home lists it, P24.02)
    expect(nav).not.toHaveTextContent(/assignment/i);
  });

  it("shows the nameplate in the sidebar header (P23.01, P24.01)", async () => {
    renderAt(new FakePanel(), "/");
    await sidebarNav();
    const logo = screen.getByRole("img", { name: "MIA" });
    expect(logo).toHaveAttribute("src", "/brand/mia-logo-paper.svg");
    expect(logo.closest("a")).toHaveAttribute("href", "/");
  });

  it("badges the approvals that wait, from Home's Needs you selector (P24.02)", async () => {
    renderAt(new FakePanel(), "/");
    const nav = await sidebarNav();
    const approvals = within(nav).getByRole("link", { name: "Approvals" }).closest("li");
    await waitFor(() => {
      expect(approvals).toHaveTextContent("2 waiting for you");
    });
    // P24.67 (ADR-0057): a count is bone on the ink sidebar, never a brass fill
    const count = approvals?.querySelector('[data-sidebar="menu-badge"]') as HTMLElement;
    expect(count.className).toContain("bg-sidebar-foreground");
    expect(count.className).not.toMatch(/sidebar-primary/);
    expect(nav).not.toHaveTextContent("without a project");
  });

  it("keeps the count readable on the active item: ink on bone, never bone on bone (P24.94)", async () => {
    renderAt(new FakePanel(), "/actions");
    const nav = await sidebarNav();
    const link = within(nav).getByRole("link", { name: "Approvals" });
    await waitFor(() => {
      expect(link.closest("li")).toHaveTextContent("2 waiting for you");
    });
    expect(link).toHaveAttribute("aria-current", "page");
    const count = link.closest("li")?.querySelector('[data-sidebar="menu-badge"]') as HTMLElement;
    // the badge's own base classes turn its text bone when the button is active or hovered; the count
    // keeps the ink text on its bone fill in every state of the button
    const classes = count.className.split(/\s+/);
    expect(classes).toContain("bg-sidebar-foreground");
    expect(classes).toContain("text-sidebar");
    expect(classes).toContain("peer-data-[active=true]/menu-button:text-sidebar");
    expect(classes).toContain("peer-hover/menu-button:text-sidebar");
    expect(classes).not.toContain(
      "peer-data-[active=true]/menu-button:text-sidebar-accent-foreground",
    );
    expect(classes).not.toContain("peer-hover/menu-button:text-sidebar-accent-foreground");
  });

  it("badges Agents & access with the access tokens that end within a week (P24.60)", async () => {
    const panel = new FakePanel();
    const inDays = (d: number) =>
      new Date(Date.now() + d * 86_400_000).toISOString().replace(/\.\d{3}Z$/, "Z");
    const base = {
      scopes: ["read"],
      projects: null,
      tables: null,
      user_level_tables: true,
      created_at: "2026-10-30T08:00:00Z",
      revoked_at: null,
      active: true,
      kind: "token",
      last_call_at: null,
    };
    panel.tokens = [
      { ...base, token_id: "t-soon", name: "soon", expires_at: inDays(2) },
      { ...base, token_id: "t-later", name: "later", expires_at: inDays(30) },
      { ...base, token_id: "t-helper", name: "helper", kind: "helper", expires_at: inDays(0.2) },
    ];
    renderAt(panel, "/activity");
    const nav = await sidebarNav();
    const agents = within(nav).getByRole("link", { name: "Agents & access" }).closest("li");
    await waitFor(() => {
      expect(agents).toHaveTextContent("1 expire soon");
    });
  });

  it("shows no badge when nothing waits", async () => {
    const panel = new FakePanel();
    panel.pending = 0;
    renderAt(panel, "/");
    const nav = await sidebarNav();
    await waitFor(() => {
      expect(panel.calls).toContain("GET /api/actions");
    });
    expect(nav).not.toHaveTextContent("waiting for you");
  });

  for (const page of PAGES) {
    it(`renders ${page.path} inside the shell with its breadcrumb, title and active item`, async () => {
      renderAt(new FakePanel(), page.path);
      const nav = await sidebarNav();
      const crumbs = await screen.findByRole("navigation", { name: "Breadcrumb" });
      await waitFor(() => {
        expect(
          within(crumbs)
            .getAllByRole("listitem")
            .map((li) => li.textContent),
        ).toEqual(page.crumbs);
      });
      expect(document.title).toBe([...page.crumbs].reverse().slice(0, 2).concat("MIA").join(" · "));
      const current = within(nav)
        .getAllByRole("link")
        .filter((link) => link.hasAttribute("aria-current"))
        .map((link) => link.textContent);
      expect(current).toEqual(page.active === null ? [] : [page.active]);
      expect(screen.getByRole("main")).toHaveAttribute("id", "main");
      expect(screen.getByRole("button", { name: /^Account/ })).toBeInTheDocument();
    });
  }

  it("says what a missing page means and leads back to projects (V-36, P13.23)", async () => {
    renderAt(new FakePanel(), "/does-not-exist");
    await screen.findByRole("heading", { level: 1, name: "Page not found" });
    expect(screen.getByText("This page doesn't exist or was moved.")).toBeInTheDocument();
    expect(
      within(screen.getByRole("main")).getByRole("link", { name: "Go to projects" }),
    ).toHaveAttribute("href", "/projects");
  });

  it("links each breadcrumb ancestor to its page", async () => {
    renderAt(new FakePanel(), "/projects/p-1/repos");
    const crumbs = await screen.findByRole("navigation", { name: "Breadcrumb" });
    await within(crumbs).findByRole("link", { name: "Snap Notes" });
    expect(within(crumbs).getByRole("link", { name: "Projects" })).toHaveAttribute(
      "href",
      "/projects",
    );
    expect(within(crumbs).getByRole("link", { name: "Snap Notes" })).toHaveAttribute(
      "href",
      "/projects/p-1/overview",
    );
  });

  it("moves between pages from the sidebar", async () => {
    const router = renderAt(new FakePanel(), "/");
    const nav = await sidebarNav();
    for (const [label, path] of [
      ["Approvals", "/actions"],
      ["Activity", "/activity"],
      ["Projects", "/projects"],
      ["Data", "/data"],
      ["Connections", "/connections"],
      ["Agents & access", "/agents"],
      ["Settings", "/settings/general"],
      ["Home", "/"],
    ] as const) {
      fireEvent.click(within(nav).getByRole("link", { name: label }));
      await waitFor(() => {
        expect(router.state.location.pathname).toBe(path);
      });
      expect(within(nav).getByRole("link", { name: label })).toHaveAttribute(
        "aria-current",
        "page",
      );
    }
  });
});

describe("freshness pill (P24.01, J-16, J-21)", () => {
  function topBar() {
    const header = screen.getByRole("navigation", { name: "Breadcrumb" }).closest("header");
    expect(header).not.toBeNull();
    return header as HTMLElement;
  }

  it("counts connections by state with icon, count and word, the unit in its name", async () => {
    const panel = new FakePanel();
    panel.connections = [
      connection("a"),
      connection("b"),
      connection("c", { status: "untested" }),
      connection("d", { status: "auth_error" }),
      connection("e", { status: "auth_error" }),
      connection("f", { credential_set: false }),
      connection("g", { demo: true }),
    ];
    renderAt(panel, "/data");
    await sidebarNav();
    const pill = await within(topBar()).findByRole("link", { name: /^Freshness:/ });
    expect(pill).toHaveAccessibleName(
      "Freshness: 6 connections · 2 Fresh · 1 Quiet · 2 Failing · 1 Off · 1 Demo data",
    );
    expect(pill).toHaveAttribute("href", "/connections");
    expect(pill).toHaveAttribute(
      "title",
      "Connections by state: 6 connections · 2 fresh · 1 quiet · 2 failing · 1 off · 1 demo data",
    );
    expect(pill).toHaveAttribute("data-freshness", "failing");
    const segments = [...pill.querySelectorAll("[data-state]")].map((el) => [
      el.getAttribute("data-state"),
      el.textContent,
      el.querySelector("svg")?.getAttribute("data-icon"),
    ]);
    expect(segments).toEqual([
      ["fresh", "2 Fresh", "fresh"],
      ["quiet", "1 Quiet", "quiet"],
      ["failing", "2 Failing", "failing"],
      ["off", "1 Off", "off"],
      ["demo", "1 Demo data", "demo"],
    ]);
    // Quiet is the neutral muted colour, never the warning colour of Blocked or Failing (J-21)
    const quiet = pill.querySelector('[data-state="quiet"]');
    expect(quiet).toHaveClass("text-muted-foreground");
    expect(quiet?.className).not.toMatch(/warning|destructive/);
    expect(pill.querySelector('[data-state="failing"]')).toHaveClass("text-destructive");
  });

  // P24.58 (OPS-09): the visible word stays Failing (ADR-0060); the title says who fails and why
  it("names a connection that needs sign-in in the failing segment's title", async () => {
    const panel = new FakePanel();
    panel.connections = [
      connection("a"),
      connection("gads", {
        source: "google_ads",
        display_name: "Google Ads",
        status: "untested",
        needs_sign_in: true,
      }),
    ];
    renderAt(panel, "/data");
    await sidebarNav();
    const pill = await within(topBar()).findByRole("link", { name: /^Freshness:/ });
    expect(pill).toHaveAccessibleName("Freshness: 2 connections · 1 Fresh · 1 Failing");
    expect(pill).toHaveAttribute(
      "title",
      "Connections by state: 2 connections · 1 fresh · 1 failing (1 needs sign-in)",
    );
    const failingSegment = pill.querySelector('[data-state="failing"]');
    expect(failingSegment).toHaveTextContent("1 Failing");
    expect(failingSegment).toHaveAttribute("title", "1 failing: Google Ads (needs sign-in)");
    expect(failingSegment).toHaveClass("text-destructive");
    expect(pill.querySelector('[data-state="fresh"]')).not.toHaveAttribute("title");
  });

  it("shows only the demo segment while every connection is demo data", async () => {
    const panel = new FakePanel();
    panel.connections = [connection("g", { demo: true }), connection("h", { demo: true })];
    renderAt(panel, "/data");
    await sidebarNav();
    const pill = await within(topBar()).findByRole("link", { name: /^Freshness:/ });
    expect(pill).toHaveAccessibleName("Freshness: 2 Demo data");
    expect(pill).toHaveAttribute("data-freshness", "demo");
  });

  it("says 'No connections' without a state colour when there is none", async () => {
    renderAt(new FakePanel(), "/data");
    await sidebarNav();
    const link = await within(topBar()).findByRole("link", { name: "No connections" });
    expect(link).toHaveAttribute("data-freshness", "none");
    expect(link.className).not.toMatch(/success|destructive|warning/);
  });

  it("is on every shell page", async () => {
    const panel = new FakePanel();
    panel.connections = [connection("a")];
    for (const path of ["/", "/projects", "/settings/general", "/agents"]) {
      const { unmount } = render(
        <App router={createAppRouter({ initialPath: path })} client={panel.client()} />,
      );
      await sidebarNav();
      expect(
        await within(topBar()).findByRole("link", {
          name: "Freshness: 1 connection · 1 Fresh",
        }),
      ).toHaveAttribute("data-freshness", "fresh");
      unmount();
    }
  });
});

describe("server reachability (P24.35, OPS-17)", () => {
  function topBar() {
    const header = screen.getByRole("navigation", { name: "Breadcrumb" }).closest("header");
    expect(header).not.toBeNull();
    return header as HTMLElement;
  }

  it("says once, at shell level, that the server cannot be reached, and the pill reads 'Connections: not loaded'", async () => {
    const panel = new FakePanel();
    panel.connections = [connection("a")];
    panel.offline = true;
    renderAt(panel, "/data");
    await sidebarNav();
    const banner = await screen.findByText(/^Can't reach the MIA server since /);
    expect(banner.closest('[role="status"]')).not.toBeNull();
    expect(screen.getAllByText(/Can't reach the MIA server/)).toHaveLength(1);
    expect(banner).toHaveTextContent(
      /^Can't reach the MIA server since \d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC\. The panel tries again every 30 seconds; what you see may be out of date\.$/,
    );
    const pill = await within(topBar()).findByRole("link", { name: "Connections: not loaded" });
    expect(pill).toHaveAttribute("href", "/connections");
    expect(pill).toHaveAttribute("data-freshness", "unknown");
    expect(screen.queryByText("Failed to fetch")).toBeNull();
  });

  it("clears the banner and brings the normal pill back once the server answers and 'Try now' is clicked", async () => {
    const panel = new FakePanel();
    panel.connections = [connection("a")];
    panel.offline = true;
    renderAt(panel, "/data");
    await sidebarNav();
    await screen.findByText(/^Can't reach the MIA server/);
    panel.offline = false;
    fireEvent.click(screen.getByRole("button", { name: "Try now" }));
    await waitFor(() => {
      expect(screen.queryByText(/Can't reach the MIA server/)).toBeNull();
    });
    expect(
      await within(topBar()).findByRole("link", { name: "Freshness: 1 connection · 1 Fresh" }),
    ).toHaveAttribute("data-freshness", "fresh");
  });

  it("does not call a server-side error (HTTP 500) offline", async () => {
    const panel = new FakePanel();
    panel.connections = [connection("a")];
    panel.failing = "/api/data/catalog";
    renderAt(panel, "/data");
    await sidebarNav();
    await waitFor(() => {
      expect(panel.calls.filter((c) => c === "GET /api/data/catalog").length).toBe(2);
    });
    expect(
      await within(topBar()).findByRole("link", { name: "Freshness: 1 connection · 1 Fresh" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Can't reach the MIA server/)).toBeNull();
  });
});

describe("operator copy in the shell (P24.01, J-18)", () => {
  for (const page of PAGES) {
    it(`shows no generation number or tool name in the shell chrome or the page text of ${page.path}`, async () => {
      renderAt(new FakePanel(), page.path);
      const nav = await sidebarNav();
      await screen.findByRole("link", { name: "No connections" });
      const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
      const chrome = [nav.textContent, crumbs.closest("header")?.textContent ?? ""].join(" ");
      expect(chrome).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
      expect(document.body.textContent).not.toMatch(/\bGEN \d+/);
      expect(document.body.textContent).not.toMatch(/\bsnapshot \d+/i);
    });
  }
});

describe("project switcher and tabs (P13.04)", () => {
  it("switches to a project and back to all projects", async () => {
    const router = renderAt(new FakePanel(), "/");
    let menu = await openMenu(/^Project All projects/);
    const items = within(menu)
      .getAllByRole("menuitem")
      .map((i) => i.textContent);
    expect(items).toEqual(["All projects", "Snap Notes", "New project"]);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Snap Notes" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects/p-1/overview");
    });
    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    menu = await openMenu(/^Project Snap Notes/);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "All projects" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects");
    });
  });

  it("opens the New project form from the switcher", async () => {
    const router = renderAt(new FakePanel(), "/projects/p-1/apps");
    const menu = await openMenu(/^Project Snap Notes/);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "New project" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects");
    });
    expect(router.state.location.hash).toBe("new-project");
    expect(await screen.findByRole("form", { name: "New project" })).toHaveAttribute(
      "id",
      "new-project",
    );
  });

  it("redirects /projects/$id to the Overview tab", async () => {
    const router = renderAt(new FakePanel(), "/projects/p-1");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects/p-1/overview");
    });
    const tabs = await screen.findByRole("navigation", { name: "Project sections" });
    expect(within(tabs).getByRole("link", { name: "Overview" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("keeps every project tab in the URL, in order", async () => {
    const router = renderAt(new FakePanel(), "/projects/p-1/overview");
    const tabs = await screen.findByRole("navigation", { name: "Project sections" });
    const links = within(tabs).getAllByRole("link");
    expect(links.map((l) => [l.textContent, l.getAttribute("href")])).toEqual([
      // P24.05 (X-05): by value, Memory second; Apps, Repositories and SKAN are sections of Apps & code
      ["Overview", "/projects/p-1/overview"],
      ["Memory", "/projects/p-1/memory"],
      ["Sources", "/projects/p-1/sources"],
      ["Apps & code", "/projects/p-1/apps"],
      ["Settings", "/projects/p-1/settings"],
    ]);
    fireEvent.click(within(tabs).getByRole("link", { name: "Sources" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects/p-1/sources");
    });
    expect(within(tabs).getByRole("link", { name: "Sources" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(within(tabs).getByRole("link", { name: "Overview" })).not.toHaveAttribute(
      "aria-current",
    );
    // the browser's Back returns to the previous tab (ux-audit N-07)
    act(() => {
      router.history.back();
    });
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects/p-1/overview");
    });
  });

  it("opens a deep link to a tab directly (BUG-08)", async () => {
    renderAt(new FakePanel(), "/projects/p-1/settings");
    expect(
      await screen.findByRole("heading", { level: 2, name: "Name and description" }),
    ).toBeInTheDocument();
  });
});

describe("redirects and the frame outside the shell (P13.04)", () => {
  it("redirects /unassigned to /connections/unassigned", async () => {
    const router = renderAt(new FakePanel(), "/unassigned");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/connections/unassigned");
    });
    await sidebarNav();
  });

  it("renders the sign-in page outside the shell", async () => {
    const panel = new FakePanel();
    panel.signedIn = false;
    renderAt(panel, "/login");
    await screen.findByRole("heading", { level: 1, name: "Sign in to MIA" });
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Breadcrumb" })).toBeNull();
    // P13.22 (V-14): a centered card with the logo, a sun/moon switch instead of a native select
    const card = screen.getByRole("region", { name: "Sign in to MIA" });
    expect(card).toHaveAttribute("data-sign-in-card");
    expect(card.querySelector("img")).toHaveAttribute("src", "/brand/mia-logo.svg");
    // P25.36 (BRAND-02): the plate at the guide's 100 px minimum, where its caption reads
    expect(card.querySelector("img")).toHaveClass("h-[100px]");
    expect(card.querySelector("img")).not.toHaveClass("h-10");
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.getByRole("button", { name: /^Switch to (dark|light) theme$/ })).toBeVisible();
    // the password can be shown and hidden again
    const password = screen.getByLabelText("Password");
    expect(password).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(password).toHaveAttribute("type", "text");
    fireEvent.click(screen.getByRole("button", { name: "Hide password" }));
    expect(password).toHaveAttribute("type", "password");
    expect(screen.getByRole("button", { name: "Sign in" })).toHaveClass("w-full");
    // P13.28 (R-22), P12.16: recovery guidance under the button names the real CLI command
    expect(card).toHaveTextContent("Forgot your password? Reset it on the server:");
    // P24.63: the command sits in the shared copy box below the sentence, never broken inside a word
    const reset = within(card).getByRole("region", { name: "Reset command" });
    expect(reset.tagName).toBe("PRE");
    expect(reset.textContent).toBe("docker exec -it mia mia reset-password");
    expect(reset).not.toHaveClass("break-all");
    expect(within(card).getByRole("button", { name: "Copy Reset command" })).toBeInTheDocument();
    // the command must exist in the CLI; renaming or dropping it fails here
    const cli = readFileSync(resolve(process.cwd(), "../backend/mia/cli.py"), "utf8");
    expect(cli).toMatch(/add_parser\(\s*"reset-password"/);
    // P20.03 (X-38): the container the command names is the one compose creates
    const compose = readFileSync(resolve(process.cwd(), "../deploy/compose.yaml"), "utf8");
    const named = /^ {4}container_name:\s*(\S+)\s*$/m.exec(compose)?.[1];
    expect(named).toBeDefined();
    expect("docker exec -it mia mia reset-password".split(" ")[3]).toBe(named);
    await expectAccessible();
  });

  it("renders the setup wizard outside the shell", async () => {
    const panel = new FakePanel();
    panel.signedIn = false;
    panel.setupRequired = true;
    renderAt(panel, "/setup");
    await screen.findByRole("heading", { level: 1, name: "Welcome" });
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
  });

  it("leaves the square mark out where the page draws the plate itself (P24.65, XF-09)", async () => {
    for (const [path, heading] of [
      ["/reveal/x", "Sign in to create the token"],
      ["/review/x", /^Sign in/],
      ["/login", "Sign in to MIA"],
    ] as const) {
      const panel = new FakePanel();
      panel.signedIn = false;
      const { unmount } = render(
        <App router={createAppRouter({ initialPath: path })} client={panel.client()} />,
      );
      await screen.findByRole("heading", { level: 1, name: heading });
      expect(screen.queryByRole("img", { name: "MIA" })).toBeNull();
      expect(screen.getByRole("button", { name: /^Switch to (dark|light) theme$/ })).toBeVisible();
      unmount();
    }
    const fresh = new FakePanel();
    fresh.signedIn = false;
    fresh.setupRequired = true;
    renderAt(fresh, "/setup");
    await screen.findByRole("heading", { level: 1, name: "Welcome" });
    expect(screen.getAllByRole("img", { name: "MIA" })).toHaveLength(1);
  });

  it("sends a signed-out browser from a shell page to the sign-in page", async () => {
    const panel = new FakePanel();
    panel.signedIn = false;
    const router = renderAt(panel, "/data");
    await screen.findByRole("heading", { level: 1, name: "Sign in to MIA" });
    expect(router.state.location.pathname).toBe("/login");
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
  });
});

describe("account menu (P13.04)", () => {
  it("offers the theme, Sign out and the version", async () => {
    renderAt(new FakePanel(), "/");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Account/ })).toHaveTextContent("MIA 0.9.2");
    });
    const menu = await openMenu(/^Account/);
    expect(
      within(menu)
        .getAllByRole("menuitemradio")
        .map((i) => i.textContent),
    ).toEqual(["System", "Light", "Dark"]);
    expect(within(menu).getByRole("menuitemradio", { name: "System" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toBeInTheDocument();
    expect(menu).toHaveTextContent("Version 0.9.2");
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: "Dark" }));
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.documentElement.dataset["theme"]).toBe("dark");
  });

  it("shows no version while it is the unreleased 0.0.0 (V-28, P13.23)", async () => {
    const panel = new FakePanel();
    panel.version = "0.0.0";
    renderAt(panel, "/");
    await waitFor(() => {
      expect(panel.calls).toContain("GET /api/system");
    });
    expect(screen.getByRole("button", { name: /^Account/ })).toHaveTextContent("Theme, sign out");
    expect(screen.getByRole("button", { name: /^Account/ })).not.toHaveTextContent("0.0.0");
    const menu = await openMenu(/^Account/);
    expect(menu).not.toHaveTextContent("Version");
  });

  it("signs out from the account menu", async () => {
    const panel = new FakePanel();
    const router = renderAt(panel, "/data");
    const menu = await openMenu(/^Account/);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Sign out" }));
    await screen.findByRole("heading", { level: 1, name: "Sign in to MIA" });
    expect(router.state.location.pathname).toBe("/login");
    expect(panel.calls).toContain("POST /api/auth/logout");
  });
});

describe("keyboard and accessibility (P13.04)", () => {
  it("orders focus: skip link, sidebar (logo, switcher, nav, account), breadcrumb, then the page", async () => {
    renderAt(new FakePanel(), "/projects/p-1/overview");
    await screen.findByRole("navigation", { name: "Project sections" });
    const focusable = [
      ...document.body.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), select, input, textarea, [tabindex]:not([tabindex="-1"])',
      ),
    ];
    const names = focusable.map((el) => el.getAttribute("aria-label") ?? el.textContent.trim());
    const order = [
      "Skip to main content",
      "", // the logo link (an image named MIA)
      "Project Snap Notes",
      "Projects",
      "Settings", // the sidebar's System item, before the account menu
      "Account MIA 0.9.2",
      "Toggle sidebar",
      "Overview", // the first project tab, after the breadcrumb
    ];
    const at = order.map((name) => names.indexOf(name));
    expect(
      at.every((i) => i >= 0),
      names.join(" | "),
    ).toBe(true);
    expect([...at].sort((a, b) => a - b)).toEqual(at);
    expect(focusable[0]).toHaveTextContent("Skip to main content");
  });

  it("toggles the sidebar with the trigger", async () => {
    renderAt(new FakePanel(), "/");
    await sidebarNav();
    const wrapper = document.querySelector("[data-slot=sidebar]");
    expect(wrapper).toHaveAttribute("data-state", "expanded");
    fireEvent.click(screen.getByRole("button", { name: "Toggle sidebar" }));
    expect(wrapper).toHaveAttribute("data-state", "collapsed");
  });

  // One test per page, so each full audit has its own time budget (P13.35).
  for (const page of PAGES) {
    it(`has no critical or serious axe findings on ${page.path}`, async () => {
      renderAt(new FakePanel(), page.path);
      const crumbs = await screen.findByRole("navigation", { name: "Breadcrumb" });
      await waitFor(() => {
        expect(within(crumbs).getAllByRole("listitem")).toHaveLength(page.crumbs.length);
      });
      await expectAccessible();
    });
  }

  it("has no critical or serious axe findings with a sidebar menu open", async () => {
    renderAt(new FakePanel(), "/");
    await openMenu(/^Account/);
    await expectAccessible();
  });
});

describe("navigation model", () => {
  it("names a connection and a project in the breadcrumb when known", () => {
    expect(
      crumbsFor("/connections/c-9", {
        connection: (id) => (id === "c-9" ? "Meta main" : undefined),
      }),
    ).toEqual([{ label: "Connections", link: { to: "/connections" } }, { label: "Meta main" }]);
    expect(crumbsFor("/projects/p-1/skan", { project: () => "Snap" }).map((c) => c.label)).toEqual([
      "Projects",
      "Snap",
      "SKAN",
    ]);
    expect(titleFor(crumbsFor("/projects/p-1/sources", { project: () => "Simple Kashbok" }))).toBe(
      "Sources · Simple Kashbok · MIA",
    );
  });

  it("marks one sidebar item per path", () => {
    expect(activeNav("/")).toBe("home");
    expect(activeNav("/projects/p-1/apps")).toBe("projects");
    expect(activeNav("/actions/prop_1")).toBe("approvals");
    expect(activeNav("/connections/unassigned")).toBe("connections");
    expect(activeNav("/connections/c-1")).toBe("connections");
    expect(activeNav("/oauth/callback")).toBe("connections");
    expect(activeNav("/agents")).toBe("agents");
    expect(activeNav("/actions/guardrails")).toBe("approvals");
    expect(activeNav("/settings/security")).toBe("settings");
    expect(activeNav("/nope")).toBeNull();
  });
});

describe("Apps & code sections (P24.05, X-05)", () => {
  it("keeps Apps & code current on Repositories and SKAN, each a section with its own URL", async () => {
    renderAt(new FakePanel(), "/projects/p-1/skan");
    const tabs = await screen.findByRole("navigation", { name: "Project sections" });
    expect(within(tabs).getByRole("link", { name: "Apps & code" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    const sections = screen.getByRole("navigation", { name: "Apps & code sections" });
    expect(
      within(sections)
        .getAllByRole("link")
        .map((l) => [l.textContent, l.getAttribute("href")]),
    ).toEqual([
      ["Apps", "/projects/p-1/apps"],
      ["Repositories", "/projects/p-1/repos"],
      ["SKAN", "/projects/p-1/skan"],
    ]);
    expect(within(sections).getByRole("link", { name: "SKAN" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });
});
