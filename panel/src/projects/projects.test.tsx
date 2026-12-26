// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/app";
import {
  type AppInfo,
  type AppUpdate,
  type BindingInfo,
  type ConnectionInfo,
  type ConnectionSummary,
  createApiClient,
  type CvSchemaCreate,
  type CvSchemaInfo,
  getCsrfToken,
  type GitHubConnectionInfo,
  type ProjectDetail,
  type WarehousePublish,
  type ProjectInfo,
  type ProjectRepoCreate,
  type ProjectRepoInfo,
  setCsrfToken,
} from "@/api/client";
import { assignedParts, partsSummary } from "@/projects/shared";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";
import { adsCard, connection as cardConnection, revenueCard } from "@/test/sources";
import { PUBLISH_FAILING, PUBLISHING_OK } from "@/test/warehouse";

/** An in-memory stand-in for the P2.04 projects API (one shared account connection, one project-level). */
class FakeProjects {
  projects: ProjectInfo[] = [];
  warehouse: WarehousePublish = PUBLISHING_OK;
  bindings = new Map<string, BindingInfo[]>();
  connections: (ConnectionInfo & { owner: string | null })[] = [
    {
      connection_id: "conn-meta",
      source: "meta_ads",
      level: "account",
      display_name: "Meta",
      status: "active",
      owner: null,
    },
    {
      connection_id: "conn-rc",
      source: "revenuecat",
      level: "project",
      display_name: "RevenueCat",
      status: "active",
      owner: "p-1",
    },
  ];
  requests: string[] = [];
  patches: AppUpdate[] = [];
  /** Changes to every connection's sync state (P11.54). */
  syncChange: Partial<ConnectionSummary["sync"]> = {};
  github: GitHubConnectionInfo[] = [
    {
      connection_id: "github-1",
      display_name: "Acme org",
      status: "active",
      expires_at: "2027-01-31T00:00:00Z",
      credential_set: true,
    },
  ];
  repos = new Map<string, ProjectRepoInfo[]>();
  schemas = new Map<string, CvSchemaInfo[]>();
  /** P24.34: GET paths that answer 500, and GET paths that never answer. */
  broken = new Set<string>();
  stalled = new Set<string>();
  /** P24.58: connections whose OAuth sign-in is missing, and the oauth/start bodies received. */
  signIn = new Set<string>();
  oauthStarts: { path: string; body: unknown }[] = [];

  add(name: string, aliases: string[] = []): ProjectInfo {
    const project: ProjectInfo = {
      project_id: `p-${String(this.projects.length + 1)}`,
      name,
      aliases: [...aliases].sort(),
      description: null,
      reporting_currency_hint: null,
      created_at: "2026-10-31T12:00:00Z",
      apps: [],
    };
    this.projects.push(project);
    this.bindings.set(project.project_id, []);
    return project;
  }

  detail(id: string): ProjectDetail {
    const project = this.projects.find((p) => p.project_id === id);
    if (project === undefined) throw new Error(`no project ${id}`);
    return {
      project,
      bindings: this.bindings.get(id) ?? [],
      connections: this.connections
        .filter((c) => c.level === "account" || c.owner === id)
        .map((c) => ({
          connection_id: c.connection_id,
          source: c.source,
          level: c.level,
          display_name: c.display_name,
          status: c.status,
        })),
      warehouse: this.warehouse,
    };
  }

  /** `GET /api/connections`: each connection with the projects its parts are bound to (P13.20). */
  summaries(): ConnectionSummary[] {
    return this.connections.map((c) => ({
      connection_id: c.connection_id,
      source: c.source,
      display_name: c.display_name,
      level: c.level,
      owner_project_id: c.owner,
      status: c.status,
      credential_set: true,
      needs_sign_in: this.signIn.has(c.connection_id),
      demo: false,
      demo_data: false,
      expires_at: null,
      last_sync_at: null,
      writes_available: false,
      writes_enabled: false,
      available_in_this_version: true,
      streams_on: 1,
      streams_total: 1,
      sync_every: "3h",
      history_paused: false,
      history_depth_max: 0,
      projects: this.projects
        .map((p) => ({
          project_id: p.project_id,
          name: p.name,
          parts: (this.bindings.get(p.project_id) ?? []).filter(
            (b) => b.connection_id === c.connection_id,
          ).length,
        }))
        .filter((p) => p.parts > 0),
      sync: {
        activity: "idle",
        has_data: false,
        feeds_total: 1,
        feeds_done: 0,
        feeds_failed: 0,
        feeds_retrying: 0,
        feeds_attention: 0,
        awaiting_publish: false,
        next_run_at: null,
        covered_through: null,
        can_sync_now: true,
        ...this.syncChange,
      },
      warehouse: PUBLISHING_OK,
    }));
  }

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const parts = url.pathname.split("/").filter(Boolean); // api, projects, id, ...
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    this.requests.push(`${request.method} ${url.pathname}`);
    if (request.method === "GET" && this.broken.has(url.pathname)) {
      return json({ detail: "the server failed" }, 500);
    }
    if (request.method === "GET" && this.stalled.has(url.pathname)) {
      return new Promise<Response>(() => undefined);
    }
    if (url.pathname === "/api/actions") return json({ proposals: [], pending_approval: 0 });
    if (url.pathname === "/api/unassigned") {
      return json({
        generation: null,
        published_at: null,
        campaigns: [],
        store_apps: [],
        ad_units: [],
        truncated: false,
        projects: [],
      });
    }
    if (url.pathname === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (url.pathname === "/api/setup") return json({ completed: true });
    if (url.pathname === "/api/connections") return json(this.summaries());
    if (parts[1] === "connections" && parts[3] === "oauth" && request.method === "POST") {
      this.oauthStarts.push({ path: url.pathname, body });
      return json({ authorization_url: "https://accounts.google.com/o/oauth2/v2/auth?state=s" });
    }
    if (url.pathname === "/api/sources") {
      // the project's catalog (U-09): the shared Meta card and the project's own RevenueCat card
      return json([
        {
          ...adsCard([cardConnection({ connection_id: "conn-meta", display_name: "Meta" })]),
          source: "meta_ads",
          display_name: "Meta Ads",
        },
        revenueCard([
          cardConnection({
            connection_id: "conn-rc",
            display_name: "RevenueCat",
            level: "project",
            owner_project_id: "p-1",
          }),
        ]),
      ]);
    }
    if (url.pathname === "/api/github/connections") return json(this.github);
    if (url.pathname === "/api/github/connections/github-1/repos") {
      return json(
        ["acme/mono", "acme/notes-ios"].map((full_name) => ({
          full_name,
          default_branch: "main",
          private: true,
          archived: false,
          projects: [],
        })),
      );
    }
    if (url.pathname === "/api/projects") {
      if (request.method === "GET") return json(this.projects);
      const { name, aliases } = body as { name: string; aliases: string[] };
      return json(this.detail(this.add(name, aliases).project_id), 201);
    }
    const id = parts[2] ?? "";
    const project = this.projects.find((p) => p.project_id === id);
    if (project === undefined) return json({ detail: `project ${id} does not exist` }, 404);
    if (parts.length === 3 && request.method === "GET") return json(this.detail(id));
    if (parts.length === 3 && request.method === "DELETE") {
      this.projects = this.projects.filter((p) => p.project_id !== id);
      const own = this.connections.filter((c) => c.owner === id).map((c) => c.connection_id);
      this.connections = this.connections.filter((c) => c.owner !== id);
      return json({ project_id: id, deleted_connections: own, revoked_tokens: [] });
    }
    if (parts.length === 3 && request.method === "PATCH") {
      Object.assign(project, body);
      return json(this.detail(id));
    }
    if (parts[3] === "apps" && request.method === "POST") {
      const app = body as Partial<AppInfo> & Pick<AppInfo, "name" | "platform">;
      if (this.projects.some((p) => p.apps.some((a) => a.bundle_id === app.bundle_id))) {
        return json({ detail: "this app is already registered for another project" }, 409);
      }
      project.apps.push({
        app_id: `a-${String(project.apps.length + 1)}`,
        bundle_id: null,
        package_name: null,
        apple_adam_id: null,
        connection_id: null,
        ...app,
      });
      return json(this.detail(id), 201);
    }
    if (parts[3] === "apps" && request.method === "PATCH") {
      const app = project.apps.find((a) => a.app_id === parts[4]);
      if (app === undefined) return json({ detail: `app ${parts[4] ?? ""} does not exist` }, 404);
      const change = body as AppUpdate;
      if (change.name !== undefined && change.name !== null) app.name = change.name;
      if (change.store_key !== undefined && change.store_key !== null) {
        if (app.platform === "ios") app.bundle_id = change.store_key;
        else app.package_name = change.store_key;
      }
      if (change.apple_adam_id !== undefined) app.apple_adam_id = change.apple_adam_id;
      this.patches.push(change);
      return json(this.detail(id));
    }
    if (parts[3] === "apps" && request.method === "DELETE") {
      project.apps = project.apps.filter((a) => a.app_id !== parts[4]);
      return json(this.detail(id));
    }
    if (parts[3] === "repos") {
      const list = this.repos.get(id) ?? [];
      if (request.method === "POST") {
        const r = body as ProjectRepoCreate;
        if (r.paths?.some((p) => p.includes(".."))) {
          return json({ detail: `a path cannot leave the repository: ${r.paths.join(",")}` }, 422);
        }
        list.push({
          repo: r.repo,
          connection_id: r.connection_id,
          connection_name: "Acme org",
          default_branch: "main",
          paths: r.paths ?? [],
          role: r.role,
          created_at: "2026-10-31T12:00:00Z",
        });
        this.repos.set(id, list);
        return json(list, 201);
      }
      if (request.method === "DELETE") {
        const left = list.filter((r) => r.repo !== `${parts[4] ?? ""}/${parts[5] ?? ""}`);
        this.repos.set(id, left);
        return json(left);
      }
      return json(list);
    }
    if (parts[3] === "cv-schemas") {
      let list = this.schemas.get(id) ?? [];
      if (request.method === "POST") {
        const v = body as CvSchemaCreate;
        list = [
          ...list,
          {
            schema_id: `s-${String(list.length + 1)}`,
            app_id: v.app_id,
            valid_from: `${v.valid_from}T00:00:00Z`,
            valid_to: null,
            note: v.note ?? null,
            entries: v.entries,
            created_at: "2026-11-02T12:00:00Z",
          },
        ];
      }
      if (request.method === "DELETE") list = list.filter((v) => v.schema_id !== parts[4]);
      this.schemas.set(id, list);
      return json(list, request.method === "POST" ? 201 : 200);
    }
    if (parts[3] === "bindings" && request.method === "POST") {
      const b = body as Omit<BindingInfo, "source" | "method">;
      const source =
        this.connections.find((c) => c.connection_id === b.connection_id)?.source ?? "";
      this.bindings.get(id)?.push({ ...b, source, method: "manual" });
      return json(this.detail(id), 201);
    }
    if (parts[3] === "bindings" && request.method === "DELETE") {
      const value = url.searchParams.get("selector_value");
      this.bindings.set(
        id,
        (this.bindings.get(id) ?? []).filter((b) => b.selector_value !== value),
      );
      return json(this.detail(id));
    }
    return json({ detail: `unexpected ${request.method} ${url.pathname}` }, 500);
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeProjects, path: string) {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  render(<App router={createAppRouter({ initialPath: path })} client={client} />);
}

function type(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

/** Open a project tab: each tab is a link with its own URL (P13.04); Repositories and SKAN are sections
 * of Apps & code (P24.05, X-05), each with its own URL too. */
async function openTab(name: string) {
  if (name === "Repositories" || name === "SKAN") {
    await openTab("Apps & code");
    const sections = await screen.findByRole("navigation", { name: "Apps & code sections" });
    fireEvent.click(within(sections).getByRole("link", { name }));
    await waitFor(() => {
      expect(within(sections).getByRole("link", { name })).toHaveAttribute("aria-current", "page");
    });
    return;
  }
  const tabs = await screen.findByRole("navigation", { name: "Project sections" });
  fireEvent.click(within(tabs).getByRole("link", { name }));
  await waitFor(() => {
    expect(within(tabs).getByRole("link", { name })).toHaveAttribute("aria-current", "page");
  });
}

function click(name: string | RegExp, inside?: "dialog") {
  const scope = inside === undefined ? screen : within(screen.getByRole(inside));
  fireEvent.click(scope.getByRole("button", { name }));
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("projects", () => {
  it("lists the projects and creates a new one with aliases", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes", ["notes"]).apps.push({
      app_id: "a-1",
      name: "Snap Notes",
      platform: "ios",
      bundle_id: "com.example.snap",
      package_name: null,
      apple_adam_id: null,
      connection_id: null,
    });
    renderPanel(server, "/projects");

    await screen.findByRole("heading", { level: 1, name: "Projects" });
    const cards = await screen.findByRole("list", { name: "Projects" });
    expect(within(cards).getByRole("link", { name: "Snap Notes" })).toBeInTheDocument();
    const apps = within(cards).getByRole("list", { name: "Apps of Snap Notes" });
    expect(within(apps).getByText("Snap Notes")).toBeInTheDocument();
    expect(within(apps).getByText("iOS")).toBeInTheDocument();
    expect(within(cards).getByText("Also called: notes")).toBeInTheDocument();
    // V-40: the whole card opens the project, with a chevron; U-35: "New project" is a dialog
    const card = within(cards).getAllByRole("listitem")[0] as HTMLElement;
    expect(card.className).toContain("hover:shadow-md");
    expect(card.querySelector("svg.lucide-chevron-right")).not.toBeNull();
    expect(within(card).getByRole("link", { name: "Snap Notes" }).className).toContain(
      "after:inset-0",
    );
    expect(screen.queryByRole("form", { name: "New project" })).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "New project" }));
    const dialog = await screen.findByRole("dialog", { name: "New project" });
    expect(within(dialog).getByRole("form", { name: "New project" })).toBeInTheDocument();

    type("Project name", "Example Habits");
    type("Other project names (optional)", "habits, hh");
    click("Create project");
    await screen.findByRole("heading", { level: 1, name: "Example Habits" });
    expect(screen.getByText("Also called: habits, hh")).toBeInTheDocument();
    await openTab("Apps & code");
    // no store account yet: the dialog says what connecting one brings and offers no dropdown (U-20)
    click("Add app");
    expect(await screen.findByText(/Once you connect App Store Connect/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Store account")).toBeNull();
  });

  it("adds and removes apps, binds sources and binds repositories", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes");
    server.bindings.set("p-1", [
      {
        connection_id: "conn-meta",
        source: "meta_ads",
        selector_type: "ad_account",
        selector_value: "act_123",
        method: "manual",
        name: "Snap Notes Meta",
      },
      {
        connection_id: "conn-meta",
        source: "meta_ads",
        selector_type: "store_app",
        selector_value: "com.example.notes",
        method: "auto",
      },
    ]);
    renderPanel(server, "/projects/p-1");

    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    const tabs = screen.getByRole("navigation", { name: "Project sections" });
    expect(
      within(tabs)
        .getAllByRole("link")
        .map((t) => t.textContent),
    ).toEqual(["Overview", "Memory", "Sources", "Apps & code", "Settings"]); // P24.05 (X-05)
    expect(within(tabs).getByRole("link", { name: "Overview" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await openTab("Apps & code");

    // Apps: the dialog opens empty; an empty key is caught before the request; then an iOS app
    click("Add app");
    await screen.findByRole("dialog", { name: "Add app" });
    expect(screen.getByLabelText("App name")).toHaveValue("");
    type("App name", "Snap Notes");
    click("Add app", "dialog");
    expect(await screen.findByRole("alert")).toHaveTextContent("bundle ID");
    type("Bundle ID", "com.example.snap");
    click("Add app", "dialog");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    const apps = await screen.findByRole("list", { name: "Apps" });
    expect(within(apps).getByText("com.example.snap")).toBeInTheDocument();
    // the same bundle ID again is refused by the server and the reason is shown in the dialog
    click("Add app");
    await screen.findByRole("dialog", { name: "Add app" });
    type("App name", "Snap Notes");
    type("Bundle ID", "com.example.snap");
    click("Add app", "dialog");
    expect(await screen.findByRole("alert")).toHaveTextContent("already registered");
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    click("Remove Snap Notes (iOS)");
    await screen.findByText("No apps yet");

    // Sources (P13.20): one row per connected source in plain words, no slug, "Part" or "By you"
    await openTab("Sources");
    const listed = await screen.findByRole("list", { name: "Connected to this project" });
    const rows = within(listed).getAllByRole("listitem");
    expect(
      rows.map((r) => r.querySelector("[data-connection]")?.getAttribute("data-connection")),
    ).toEqual(["conn-meta", "conn-rc"]);
    const [meta, rc] = rows as [HTMLElement, HTMLElement];
    expect(meta).toHaveTextContent("Shared");
    expect(meta.querySelector("[data-assigned]")).toHaveTextContent(
      "Campaigns in Snap Notes Meta (act_123) · App com.example.notes", // R-27: the account by name
    );
    expect(meta.querySelector("[data-health]")).toHaveTextContent("Key verified");
    expect(meta.querySelector("[data-sync-line]")).toHaveTextContent("Waiting for first sync");
    expect(rc).toHaveTextContent("Project-only");
    expect(rc.querySelector("[data-assigned]")).toHaveTextContent(
      "Everything this key reads belongs to this project.",
    );
    const tab = screen.getByRole("heading", { name: "Connected to this project" }).closest("div");
    for (const word of [/\bPart\b/, /By you/, /meta_ads/, /\(revenuecat\)/, /Assign by ID/]) {
      expect(tab).not.toHaveTextContent(word);
    }
    // the browse grid leaves out what is listed above: only the built-in tiles stay
    const grid = await screen.findByRole("list", { name: "Sources" });
    expect(
      within(grid)
        .getAllByRole("listitem")
        .map((li) => li.querySelector("[data-source]")?.getAttribute("data-source")),
    ).toEqual(["ecb_fx", "github"]);

    // a project-only source has no "Remove from project"; Manage opens its provider dialog
    fireEvent.keyDown(within(rc).getByRole("button", { name: "More for RevenueCat" }), {
      key: "Enter",
    });
    let menu = await screen.findByRole("menu");
    expect(
      within(menu)
        .getAllByRole("menuitem")
        .map((m) => m.textContent),
    ).toEqual(["Manage", "Open connection"]);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Manage" }));
    expect(await screen.findByRole("dialog", { name: "Manage RevenueCat" })).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    // removing a shared source asks first, names the source and the project, then unbinds its parts
    fireEvent.keyDown(within(meta).getByRole("button", { name: "More for Meta" }), {
      key: "Enter",
    });
    menu = await screen.findByRole("menu");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Remove from project…" }));
    const confirm = await screen.findByRole("alertdialog", {
      name: "Remove Meta from Snap Notes?",
    });
    expect(confirm).toHaveTextContent(
      "MIA stops pulling its data into this project. Data already synced stays.",
    );
    expect(server.requests).not.toContain("DELETE /api/projects/p-1/bindings");
    fireEvent.click(within(confirm).getByRole("button", { name: "Remove from project" }));
    await waitFor(() => {
      expect(
        within(screen.getByRole("list", { name: "Connected to this project" })).getAllByRole(
          "listitem",
        ),
      ).toHaveLength(1);
    });
    expect(server.requests.filter((r) => r === "DELETE /api/projects/p-1/bindings")).toHaveLength(
      2,
    );
    expect(server.bindings.get("p-1")).toEqual([]);

    // Repos (P8.01): the GitHub tokens with their expiry; a repository with its role and monorepo paths
    await openTab("Repositories");
    expect(await screen.findByText(/No repository is connected/)).toBeInTheDocument();
    expect(await screen.findByRole("list", { name: "GitHub tokens" })).toHaveTextContent(
      "Acme org · expires 2027-01-31",
    );
    // U-37, U-47: one clear sentence, a read-only badge, and "Name (optional)" above "Token"
    const tokenForm = screen.getByRole("form", { name: "Connect GitHub token" });
    expect(tokenForm).toHaveTextContent(
      "Each token covers one GitHub user or organization; add one per organization.",
    );
    expect(tokenForm).toHaveTextContent("Read-only: MIA never writes to your repositories");
    const labels = within(tokenForm)
      .getAllByRole("textbox")
      .map((el) => el.id);
    expect(labels).toHaveLength(1); // the token is a password field
    const name = within(tokenForm).getByLabelText("Name (optional)");
    const token = within(tokenForm).getByLabelText("Token");
    expect(name.compareDocumentPosition(token) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    type("Repository", "acme/mono");
    type("Paths", "../outside");
    click("Add repository");
    expect(await screen.findByRole("alert")).toHaveTextContent("cannot leave the repository");
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "shared" } });
    type("Paths", "apps/ios, packages/ui");
    click("Add repository");
    const repos = await screen.findByRole("table", { name: "Repositories of this project" });
    expect(within(repos).getByText("acme/mono")).toBeInTheDocument();
    expect(within(repos).getByText("Shared package")).toBeInTheDocument();
    expect(within(repos).getByText("apps/ios, packages/ui")).toBeInTheDocument();
    click("Remove acme/mono");
    expect(await screen.findByText(/No repository is connected/)).toBeInTheDocument();
    expect(server.requests).toContain("DELETE /api/projects/p-1/repos/acme/mono");
  });

  it("enters and removes a SKAN conversion value schema of an iOS app (P6.11)", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes").apps.push({
      app_id: "a-1",
      name: "Snap Notes",
      platform: "ios",
      bundle_id: "com.example.snap",
      package_name: null,
      apple_adam_id: null,
      connection_id: null,
    });
    renderPanel(server, "/projects/p-1");
    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    await openTab("SKAN");
    expect(await screen.findByText("No schemas yet")).toBeInTheDocument();
    click("Save schema");
    expect(await screen.findByRole("alert")).toHaveTextContent("first day");
    type("Start date", "2026-01-01");
    type("Values", "2, 24, high, Purchase");
    click("Save schema");
    expect(await screen.findByRole("alert")).toHaveTextContent("only in window 1");
    type("Values", "1, 24, high, Purchase 0.99-4.99\n2, , medium, Second session");
    type("Note", "v3.2");
    click("Save schema");
    const list = await screen.findByRole("list", { name: "Conversion value schemas" });
    expect(within(list).getByText(/from 2026-01-01/)).toBeInTheDocument();
    expect(
      within(list).getByText("Window 1 · fine 24, coarse high: Purchase 0.99-4.99"),
    ).toBeInTheDocument();
    expect(within(list).getByText("Window 2 · coarse medium: Second session")).toBeInTheDocument();
    expect(server.requests).toContain("POST /api/projects/p-1/cv-schemas");
    click(/Remove schema for Snap Notes/);
    expect(await screen.findByText("No schemas yet")).toBeInTheDocument();
  });

  it("edits the name and aliases", async () => {
    const server = new FakeProjects();
    server.add("Snap", ["s"]);
    renderPanel(server, "/projects/p-1");
    await screen.findByRole("heading", { level: 1, name: "Snap" });
    await openTab("Settings");
    // V-39: a plain heading and a description that says what it is for; P13.32: the heading matches
    // the section's fields (name, other names, description)
    expect(
      screen.getByRole("heading", { level: 2, name: "Name and description" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Description (optional)")).toHaveAccessibleDescription(
      "A sentence your agent sees about this project.",
    );
    type("Project name", "Snap Notes");
    type("Other project names (optional)", "notes, snap");
    click("Save project");
    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    expect(await screen.findByRole("status")).toHaveTextContent("Saved.");
    expect(server.projects[0]?.aliases).toEqual(["notes", "snap"]);
  });

  it("deletes a project only after its name is typed (P12.17)", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes");
    server.add("Run Club");
    renderPanel(server, "/projects/p-1");
    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    await openTab("Settings");
    const zone = screen.getByRole("region", { name: "Danger zone" });
    expect(zone).toHaveTextContent("its own connections (RevenueCat) with their saved keys");
    fireEvent.click(within(zone).getByRole("button", { name: "Delete project" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Delete Snap Notes?" });
    const confirm = within(dialog).getByRole("button", { name: "Delete project" });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Type the project's name"), {
      target: { value: "Snap" },
    });
    expect(confirm).toBeDisabled();
    expect(server.requests).not.toContain("DELETE /api/projects/p-1");
    fireEvent.change(within(dialog).getByLabelText("Type the project's name"), {
      target: { value: "Snap Notes" },
    });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    await screen.findByRole("list", { name: "Projects" });
    expect(server.requests).toContain("DELETE /api/projects/p-1");
    await waitFor(() => {
      expect(screen.queryByText("Snap Notes")).not.toBeInTheDocument();
    });
    expect(screen.getByText("Run Club")).toBeInTheDocument();
  });

  it("shows a missing project as an error", async () => {
    renderPanel(new FakeProjects(), "/projects/p-9");
    expect(await screen.findByRole("alert")).toHaveTextContent("project p-9 does not exist");
  });
});

describe("stable sync health on Projects (P11.54)", () => {
  it("a failed feed stays Sync failed on the project card while another feed's backfill runs", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes").apps.push({
      app_id: "a-1",
      name: "Snap Notes",
      platform: "ios",
      bundle_id: "com.example.snap",
      package_name: null,
      apple_adam_id: null,
      connection_id: null,
    });
    server.syncChange = { has_data: true, feeds_done: 1, feeds_failed: 1, activity: "running" };
    renderPanel(server, "/projects");
    const cards = await screen.findByRole("list", { name: "Projects" });
    await waitFor(() => {
      expect(cards).toHaveTextContent("RevenueCat: sync failed");
    });
    // the failed feed's own pull runs again: Retrying, still a problem to look at
    cleanup();
    server.syncChange = { ...server.syncChange, feeds_retrying: 1 };
    renderPanel(server, "/projects");
    const again = await screen.findByRole("list", { name: "Projects" });
    await waitFor(() => {
      expect(again).toHaveTextContent("RevenueCat: retrying");
    });
  });
});

describe("the calm line waits for every read it sums up (P24.34)", () => {
  const CALM = "All good: nothing needs your attention.";

  function quiet(): FakeProjects {
    const server = new FakeProjects();
    server.connections = [];
    return server;
  }

  it("says projects were not checked when /api/projects fails, never All good", async () => {
    const server = quiet();
    server.broken.add("/api/projects");
    renderPanel(server, "/projects");
    expect(await screen.findByText("Not checked: projects did not load.")).toBeInTheDocument();
    expect(screen.queryByText(/All good/)).toBeNull();
    expect(document.querySelector('[data-attention="unknown"]')).not.toBeNull();
  });

  it("says approvals were not checked when /api/actions fails, never All good", async () => {
    const server = quiet();
    server.broken.add("/api/actions");
    renderPanel(server, "/projects");
    expect(await screen.findByText("Not checked: approvals did not load.")).toBeInTheDocument();
    expect(screen.queryByText(/All good/)).toBeNull();
  });

  it("shows no calm line while approvals are still loading", async () => {
    const server = quiet();
    server.stalled.add("/api/actions");
    renderPanel(server, "/projects");
    expect(await screen.findByText("Create your first project")).toBeInTheDocument();
    await waitFor(() => {
      expect(server.requests).toContain("GET /api/unassigned");
    });
    expect(screen.queryByText(/All good/)).toBeNull();
    expect(screen.queryByText(/Not checked/)).toBeNull();
    expect(document.querySelector("[data-attention]")).toBeNull();
  });

  it("still says All good once every read has loaded and nothing needs fixing", async () => {
    renderPanel(quiet(), "/projects");
    expect(await screen.findByText(CALM)).toBeInTheDocument();
    expect(screen.queryByText(/Not checked/)).toBeNull();
  });
});

describe("warehouse publish banner on Overview (P11.50)", () => {
  it("shows the time and the reason while publishing fails, and nothing after a publish", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes", ["notes"]);
    server.warehouse = PUBLISH_FAILING;
    renderPanel(server, "/projects/p-1");
    const banner = await screen.findByTestId("publish-banner");
    expect(banner).toHaveTextContent("New data has not been published since");
    expect(banner).toHaveTextContent("too many open files");
    expect(banner.querySelector("time")?.getAttribute("datetime")).toBe("2026-11-26T00:40:31Z");
    await expectAccessible();
    cleanup();

    server.warehouse = PUBLISHING_OK;
    renderPanel(server, "/projects/p-1");
    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    expect(screen.queryByTestId("publish-banner")).toBeNull();
  });
});

describe("projects accessibility (P2.10)", () => {
  it("has no critical or serious axe findings on the list and a project page", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes", ["notes"]);
    renderPanel(server, "/projects");
    await screen.findByRole("list", { name: "Projects" });
    await expectAccessible();
    cleanup();

    renderPanel(server, "/projects/p-1");
    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    await expectAccessible();
    for (const tab of ["Sources", "Apps & code", "Settings"]) {
      await openTab(tab);
      await expectAccessible();
    }
  });
});

describe("apps dialog (P13.09)", () => {
  function withStoreAccounts(server: FakeProjects) {
    server.connections.push(
      {
        connection_id: "conn-asc",
        source: "app_store_connect",
        level: "account",
        display_name: "Acme App Store",
        status: "active",
        owner: null,
      },
      {
        connection_id: "conn-play",
        source: "google_play",
        level: "account",
        display_name: "Acme Play",
        status: "active",
        owner: null,
      },
    );
  }

  it("fills the IDs from a pasted store link and lists only the platform's store accounts", async () => {
    const server = new FakeProjects();
    withStoreAccounts(server);
    server.add("Snap Notes");
    renderPanel(server, "/projects/p-1/apps");

    fireEvent.click(await screen.findByRole("button", { name: "Add app" }));
    const dialog = await screen.findByRole("dialog", { name: "Add app" });
    // platform cards: iOS first and chosen; only App Store Connect accounts are offered for iOS
    expect(within(dialog).getByRole("radio", { name: /iOS/ })).toBeChecked();
    const accounts = () => within(dialog).getByLabelText("Store account");
    expect(
      within(accounts())
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["No store account: enter details manually", "Acme App Store"]);

    // P13.22 (V-31): one store field; a Google Play link switches to Android and fills the package name
    expect(screen.queryByLabelText(/^App Store ID/)).toBeNull();
    type(
      "Store link or App Store ID (optional)",
      "https://play.google.com/store/apps/details?id=com.acme.snap&hl=en",
    );
    expect(within(dialog).getByRole("radio", { name: /Android/ })).toBeChecked();
    expect(screen.getByLabelText("Package name")).toHaveValue("com.acme.snap");
    expect(
      within(accounts())
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["No store account: enter details manually", "Acme Play"]);

    // an App Store link switches back and fills the App Store ID; the bundle ID is typed
    type("Store link (optional)", "apps.apple.com/us/app/snap-notes/id6450000001");
    expect(within(dialog).getByRole("radio", { name: /iOS/ })).toBeChecked();
    expect(within(dialog).getByRole("status")).toHaveTextContent(
      "Filled in the App Store ID 6450000001",
    );
    expect(within(dialog).getByRole("status")).toHaveTextContent("Enter the bundle ID");
    type("Store link or App Store ID (optional)", "https://example.com/app/id1");
    expect(within(dialog).getByRole("status")).toHaveTextContent("not an App Store or Google Play");

    // through a store account the App Store ID is required; the bare number works as well as the link
    fireEvent.change(accounts(), { target: { value: "conn-asc" } });
    type("Store link or App Store ID", "");
    type("App name", "Snap Notes");
    type("Bundle ID", "com.acme.snap");
    click("Add app", "dialog");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("App Store ID");
    type("Store link or App Store ID", "6450000001");
    expect(within(dialog).queryByRole("status")).toBeNull();
    click("Add app", "dialog");
    const apps = await screen.findByRole("list", { name: "Apps" });
    expect(within(apps).getByText(/from Acme App Store/)).toBeInTheDocument();
    expect(server.projects[0]?.apps[0]).toMatchObject({
      platform: "ios",
      name: "Snap Notes",
      bundle_id: "com.acme.snap",
      apple_adam_id: "6450000001",
      connection_id: "conn-asc",
    });
  });

  it("edits an app in the dialog, sending only what changed, and keeps the platform", async () => {
    const server = new FakeProjects();
    const project = server.add("Snap Notes");
    project.apps.push({
      app_id: "a-1",
      name: "Snap",
      platform: "android",
      bundle_id: null,
      package_name: "com.acme.snap",
      apple_adam_id: null,
      connection_id: null,
    });
    renderPanel(server, "/projects/p-1/apps");

    const apps = await screen.findByRole("list", { name: "Apps" });
    // the row shows a monogram until the icon endpoint answers with an icon
    expect(apps.querySelector("[data-app-monogram]")).toHaveTextContent("SN");
    expect(apps.querySelector("img[data-app-icon]")).toHaveAttribute(
      "src",
      "/api/projects/p-1/apps/a-1/icon",
    );
    click("Edit Snap (Android)");
    const dialog = await screen.findByRole("dialog", { name: "Edit Snap" });
    // P13.22 (V-31): the platform is a read-only chip, not cards that look clickable
    expect(within(dialog).queryByRole("radio")).toBeNull();
    expect(within(dialog).getByText("Android · Google Play")).toBeInTheDocument();
    expect(
      within(dialog).getByText(
        "To change the platform or the store account, remove this app and add it again.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("App name")).toHaveValue("Snap");
    expect(screen.getByLabelText("Package name")).toHaveValue("com.acme.snap");
    expect(screen.queryByLabelText(/App Store ID/)).toBeNull();
    // a link of the other platform is refused, not applied
    type("Store link (optional)", "https://apps.apple.com/app/id12");
    expect(within(dialog).getByRole("status")).toHaveTextContent("this app is Android");
    type("App name", "Snap Notes");
    // a refused link blocks Save until it is fixed or cleared
    click("Save", "dialog");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("this app is Android");
    type("Store link (optional)", "");
    click("Save", "dialog");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(server.patches).toEqual([{ name: "Snap Notes" }]);
    expect(within(apps).getByText("Snap Notes")).toBeInTheDocument();
  });
});

describe("a source that needs sign-in on the Sources tab (P24.58, INDIE-03)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    cleanup();
  });

  it("shows a primary 'Sign in with Google' button in the Sync now slot and starts the read sign-in", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes", []);
    server.connections.push({
      connection_id: "conn-gads",
      source: "google_ads",
      level: "project",
      display_name: "Google Ads",
      status: "untested",
      owner: "p-1",
    });
    server.signIn.add("conn-gads");
    const assign = vi.fn();
    vi.stubGlobal("location", { origin: "http://127.0.0.1:8484", assign });
    renderPanel(server, "/projects/p-1/sources");

    const listed = await screen.findByRole("list", { name: "Connected to this project" });
    const row = (await within(listed).findByText("Google Ads")).closest("[data-connection]");
    expect(row).not.toBeNull();
    const gads = row as HTMLElement;
    expect(gads.querySelector("[data-health]")).toHaveTextContent("Needs sign-in");
    const signIn = within(gads).getByRole("button", { name: "Sign in with Google" });
    expect(signIn).toHaveAttribute("data-variant", "default");
    // the sign-in takes the slot of Sync now: nothing syncs before it
    expect(within(gads).queryByRole("button", { name: /Sync now/ })).toBeNull();
    // a connection that does not need a sign-in has no such button
    const rc = listed.querySelector('[data-connection="conn-rc"]') as HTMLElement;
    expect(within(rc).queryByRole("button", { name: /Sign in/ })).toBeNull();
    await expectAccessible(document.body);

    fireEvent.click(signIn);
    await waitFor(() => {
      expect(assign).toHaveBeenCalledWith("https://accounts.google.com/o/oauth2/v2/auth?state=s");
    });
    expect(server.oauthStarts).toEqual([
      {
        path: "/api/connections/conn-gads/oauth/start",
        body: { redirect_uri: "http://127.0.0.1:8484/oauth/callback", purpose: "read" },
      },
    ]);
  });
});

describe("assigned parts on a source row (P24.05, X-06)", () => {
  it("collapses more than two parts into a count with the IDs in a disclosure", () => {
    const campaign = (id: string) => ({ selector_type: "campaign", selector_value: id });
    expect(partsSummary(assignedParts([campaign("1"), campaign("2"), campaign("3")]))).toBe(
      "3 campaigns",
    );
    expect(
      partsSummary(
        assignedParts([
          campaign("1"),
          { selector_type: "store_app", selector_value: "a" },
          campaign("2"),
        ]),
      ),
    ).toBe("3 parts");
    expect(partsSummary(assignedParts([campaign("1"), campaign("2")]))).toBeNull();
    expect(partsSummary([])).toBeNull();
  });
});

/** Rejects requests to `path` with the browser's network TypeError while `fail(n)` holds; counts them. */
function abortWhile(server: FakeProjects, path: string, fail: (n: number) => boolean) {
  const seen = { count: 0 };
  const inner = server.fetch;
  server.fetch = async (input: RequestInfo | URL) => {
    const request = input instanceof Request ? input : new Request(input);
    if (request.method === "GET" && new URL(request.url).pathname === path) {
      seen.count += 1;
      if (fail(seen.count)) throw new TypeError("Failed to fetch");
    }
    return inner(input);
  };
  return seen;
}

describe("a project read hit by a one-off network abort (P24.48)", () => {
  // OPS-06, XF-04: the project page showed the browser's 'Failed to fetch' after one cancelled request
  it("retries a network rejection, so the project renders", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes", []);
    const seen = abortWhile(server, "/api/projects/p-1", (n) => n === 1);
    renderPanel(server, "/projects/p-1");
    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    expect(seen.count).toBe(2);
    expect(document.body).not.toHaveTextContent("Failed to fetch");
  });

  it("a read the network rejects every time says the server did not answer, never 'Failed to fetch'", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes", []);
    abortWhile(server, "/api/projects/p-1", () => true);
    renderPanel(server, "/projects/p-1");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Couldn't load the project");
    expect(alert).toHaveTextContent("The MIA server did not answer.");
    expect(alert).not.toHaveTextContent("Failed to fetch");
    expect(alert.querySelector("time")).not.toBeNull();
    expect(within(alert).getByRole("link", { name: "Server logs (errors)" })).toHaveAttribute(
      "href",
      "/settings/logs?level=ERROR",
    );
  });

  it("a missing project errors after one request", async () => {
    const server = new FakeProjects();
    const seen = abortWhile(server, "/api/projects/p-9", () => false);
    renderPanel(server, "/projects/p-9");
    expect(await screen.findByRole("alert")).toHaveTextContent("project p-9 does not exist");
    expect(seen.count).toBe(1);
  });
});
