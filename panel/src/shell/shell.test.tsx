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

  client() {
    return createApiClient({
      baseUrl: "http://panel.test",
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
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
    if (path === "/api/actions") return json({ pending_approval: this.pending, proposals: [] });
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
  { path: "/", crumbs: ["Projects"], active: "Projects" },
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
    active: "Needs assignment (3)",
  },
  { path: "/connections/conn-ads", crumbs: ["Connections", "conn-ads"], active: "Connections" },
  { path: "/data", crumbs: ["Data"], active: "Data" },
  { path: "/actions", crumbs: ["Approvals"], active: "Approvals" },
  {
    path: "/actions/prop_1",
    crumbs: ["Approvals", "Suggested change prop_1"],
    active: "Approvals",
  },
  { path: "/actions/guardrails", crumbs: ["Approvals", "Guardrails"], active: "Approvals" },
  { path: "/agents", crumbs: ["Agents"], active: "Agents" },
  { path: "/settings/general", crumbs: ["Settings", "General"], active: "Settings" },
  { path: "/settings/security", crumbs: ["Settings", "Security"], active: "Settings" },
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
  it("shows the sidebar groups in order with the Agents and Approvals labels on their old paths", async () => {
    renderAt(new FakePanel(), "/");
    const nav = await sidebarNav();
    await within(nav).findByRole("link", { name: "Needs assignment (3)" });
    const groups = within(nav).getAllByRole("list");
    expect(
      groups.map(
        (g) => document.getElementById(g.getAttribute("aria-labelledby") ?? "")?.textContent,
      ),
    ).toEqual(["Work", "Setup", "System"]);
    expect(
      groups.map((g) =>
        within(g)
          .getAllByRole("link")
          .map((l) => l.textContent),
      ),
    ).toEqual([
      ["Projects", "Approvals", "Data"],
      ["Connections", "Needs assignment (3)", "Agents"],
      ["Settings"],
    ]);
    const hrefs = Object.fromEntries(
      within(nav)
        .getAllByRole("link")
        .map((link) => [link.textContent, link.getAttribute("href")]),
    );
    expect(hrefs).toEqual({
      Projects: "/",
      Approvals: "/actions",
      Data: "/data",
      Connections: "/connections",
      "Needs assignment (3)": "/connections/unassigned",
      Agents: "/agents",
      Settings: "/settings/general",
    });
    expect(within(nav).queryByRole("link", { name: "MCP" })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "Actions" })).toBeNull();
  });

  it("shows the square mark in the sidebar header (P23.01)", async () => {
    renderAt(new FakePanel(), "/");
    await sidebarNav();
    const logo = screen.getByRole("img", { name: "MIA" });
    expect(logo).toHaveAttribute("src", "/brand/mia-mark.svg");
    expect(logo.closest("a")).toHaveAttribute("href", "/");
  });

  it("badges pending approvals and items that need a project", async () => {
    renderAt(new FakePanel(), "/");
    const nav = await sidebarNav();
    const approvals = within(nav).getByRole("link", { name: "Approvals" }).closest("li");
    await waitFor(() => {
      expect(approvals).toHaveTextContent("2 waiting for approval");
    });
    // V-28: the count is part of the item's label
    expect(await within(nav).findByRole("link", { name: "Needs assignment (3)" })).toHaveAttribute(
      "href",
      "/connections/unassigned",
    );
  });

  it("shows no badge when nothing waits", async () => {
    const panel = new FakePanel();
    panel.pending = 0;
    panel.unassigned = 0;
    renderAt(panel, "/");
    const nav = await sidebarNav();
    await waitFor(() => {
      expect(panel.calls).toContain("GET /api/unassigned");
    });
    expect(nav).not.toHaveTextContent("waiting for approval");
    expect(nav).not.toHaveTextContent("without a project");
    // V-28: an empty "Needs assignment" is not in the sidebar at all
    expect(nav).not.toHaveTextContent("Needs assignment");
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
    ).toHaveAttribute("href", "/");
  });

  it("links each breadcrumb ancestor to its page", async () => {
    renderAt(new FakePanel(), "/projects/p-1/repos");
    const crumbs = await screen.findByRole("navigation", { name: "Breadcrumb" });
    await within(crumbs).findByRole("link", { name: "Snap Notes" });
    expect(within(crumbs).getByRole("link", { name: "Projects" })).toHaveAttribute("href", "/");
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
      ["Data", "/data"],
      ["Connections", "/connections"],
      ["Needs assignment (3)", "/connections/unassigned"],
      ["Agents", "/agents"],
      ["Settings", "/settings/general"],
      ["Projects", "/"],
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
      expect(router.state.location.pathname).toBe("/");
    });
  });

  it("opens the New project form from the switcher", async () => {
    const router = renderAt(new FakePanel(), "/projects/p-1/apps");
    const menu = await openMenu(/^Project Snap Notes/);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "New project" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/");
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
      ["Overview", "/projects/p-1/overview"],
      ["Sources", "/projects/p-1/sources"],
      ["Apps", "/projects/p-1/apps"],
      ["Repositories", "/projects/p-1/repos"],
      ["SKAN", "/projects/p-1/skan"],
      ["Memory", "/projects/p-1/memory"],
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
    expect(card).toHaveTextContent(
      "Forgot your password? Reset it on the server: docker exec -it mia mia reset-password",
    );
    expect(within(card).getByText("docker exec -it mia mia reset-password").tagName).toBe("CODE");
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
    expect(activeNav("/")).toBe("projects");
    expect(activeNav("/projects/p-1/apps")).toBe("projects");
    expect(activeNav("/actions/prop_1")).toBe("approvals");
    expect(activeNav("/connections/unassigned")).toBe("unassigned");
    expect(activeNav("/connections/c-1")).toBe("connections");
    expect(activeNav("/oauth/callback")).toBe("connections");
    expect(activeNav("/agents")).toBe("agents");
    expect(activeNav("/actions/guardrails")).toBe("approvals");
    expect(activeNav("/settings/security")).toBe("settings");
    expect(activeNav("/nope")).toBeNull();
  });
});
