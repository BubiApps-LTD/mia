// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  type AppInfo,
  type BindingInfo,
  type ConnectionInfo,
  createApiClient,
  type CvSchemaCreate,
  type CvSchemaInfo,
  getCsrfToken,
  type GitHubConnectionInfo,
  type ProjectDetail,
  type ProjectInfo,
  type ProjectRepoCreate,
  type ProjectRepoInfo,
  setCsrfToken,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

/** An in-memory stand-in for the P2.04 projects API (one shared account connection, one project-level). */
class FakeProjects {
  projects: ProjectInfo[] = [];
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
    };
  }

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const parts = url.pathname.split("/").filter(Boolean); // api, projects, id, ...
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    this.requests.push(`${request.method} ${url.pathname}`);
    if (url.pathname === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (url.pathname === "/api/setup") return json({ completed: true });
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

/** Open a project tab: each tab is a link with its own URL (P13.04). */
async function openTab(name: string) {
  const tabs = await screen.findByRole("navigation", { name: "Project sections" });
  fireEvent.click(within(tabs).getByRole("link", { name }));
  await waitFor(() => {
    expect(within(tabs).getByRole("link", { name })).toHaveAttribute("aria-current", "page");
  });
}

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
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
    renderPanel(server, "/");

    await screen.findByRole("heading", { level: 1, name: "Projects" });
    const cards = await screen.findByRole("list", { name: "Projects" });
    expect(within(cards).getByRole("link", { name: "Snap Notes" })).toBeInTheDocument();
    const apps = within(cards).getByRole("list", { name: "Apps of Snap Notes" });
    expect(within(apps).getByText("Snap Notes")).toBeInTheDocument();
    expect(within(apps).getByText("iOS")).toBeInTheDocument();
    expect(within(cards).getByText("Also called: notes")).toBeInTheDocument();

    type("Project name", "Habit Harbor");
    type("Aliases", "habits, hh");
    click("Create the project");
    await screen.findByRole("heading", { level: 1, name: "Habit Harbor" });
    expect(screen.getByText("Also called: habits, hh")).toBeInTheDocument();
    await openTab("Apps");
    // a new project is offered the account connection, not another project's project-level one
    expect(screen.getByLabelText("Store connection")).toHaveTextContent("Meta (meta_ads)");
    expect(screen.getByLabelText("Store connection")).not.toHaveTextContent("RevenueCat");
  });

  it("adds and removes apps, binds sources and binds repositories", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes");
    renderPanel(server, "/projects/p-1");

    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    const tabs = screen.getByRole("navigation", { name: "Project sections" });
    expect(
      within(tabs)
        .getAllByRole("link")
        .map((t) => t.textContent),
    ).toEqual(["Overview", "Sources", "Apps", "Repos", "SKAN", "Settings"]);
    expect(within(tabs).getByRole("link", { name: "Overview" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await openTab("Apps");

    // Apps: an empty key is caught before the request; then an iOS app by bundle ID
    click("Add the app");
    expect(await screen.findByRole("alert")).toHaveTextContent("bundle ID");
    type("Bundle ID", "com.example.snap");
    click("Add the app");
    const apps = await screen.findByRole("list", { name: "Apps" });
    expect(within(apps).getByText("com.example.snap")).toBeInTheDocument();
    // the same bundle ID in another project is refused by the server and the reason is shown
    type("Bundle ID", "com.example.snap");
    click("Add the app");
    expect(await screen.findByRole("alert")).toHaveTextContent("already registered");
    click("Remove Snap Notes (iOS)");
    await screen.findByText("No apps yet.");

    // Sources: the project's own project-level connection and the shared account connection
    await openTab("Sources");
    expect(await screen.findByText("No source is bound to this project yet.")).toBeInTheDocument();
    // P13.07: binding by ID is folded away under the catalog-first Sources tab
    expect(screen.queryByLabelText("Part ID")).toBeNull();
    click("Bind a part by its ID");
    type("Part ID", "act_1");
    click("Bind to this project");
    const table = await screen.findByRole("table");
    expect(within(table).getByText("act_1")).toBeInTheDocument();
    expect(within(table).getByText("Ad account")).toBeInTheDocument();
    click("Unbind Ad account act_1");
    await screen.findByText("No source is bound to this project yet.");
    expect(server.requests).toContain("DELETE /api/projects/p-1/bindings");

    // Repos (P8.01): the GitHub tokens with their expiry; a repository with its role and monorepo paths
    await openTab("Repos");
    expect(await screen.findByText(/No repository is connected/)).toBeInTheDocument();
    expect(await screen.findByRole("list", { name: "GitHub tokens" })).toHaveTextContent(
      "Acme org · expires 2027-01-31",
    );
    type("Repository", "acme/mono");
    type("Paths", "../outside");
    click("Add the repository");
    expect(await screen.findByRole("alert")).toHaveTextContent("cannot leave the repository");
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "shared" } });
    type("Paths", "apps/ios, packages/ui");
    click("Add the repository");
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
    expect(await screen.findByText("No schemas entered yet.")).toBeInTheDocument();
    click("Save the schema");
    expect(await screen.findByRole("alert")).toHaveTextContent("first day");
    type("Start day", "2026-01-01");
    type("Values", "2, 24, high, Purchase");
    click("Save the schema");
    expect(await screen.findByRole("alert")).toHaveTextContent("only in window 1");
    type("Values", "1, 24, high, Purchase 0.99-4.99\n2, , medium, Second session");
    type("Note", "v3.2");
    click("Save the schema");
    const list = await screen.findByRole("list", { name: "Conversion value schemas" });
    expect(within(list).getByText(/from 2026-01-01/)).toBeInTheDocument();
    expect(
      within(list).getByText("Window 1 · fine 24, coarse high: Purchase 0.99-4.99"),
    ).toBeInTheDocument();
    expect(within(list).getByText("Window 2 · coarse medium: Second session")).toBeInTheDocument();
    expect(server.requests).toContain("POST /api/projects/p-1/cv-schemas");
    click(/Remove the schema of Snap Notes/);
    expect(await screen.findByText("No schemas entered yet.")).toBeInTheDocument();
  });

  it("edits the name and aliases", async () => {
    const server = new FakeProjects();
    server.add("Snap", ["s"]);
    renderPanel(server, "/projects/p-1");
    await screen.findByRole("heading", { level: 1, name: "Snap" });
    await openTab("Settings");
    type("Project name", "Snap Notes");
    type("Aliases", "notes, snap");
    click("Save");
    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    expect(await screen.findByRole("status")).toHaveTextContent("Saved.");
    expect(server.projects[0]?.aliases).toEqual(["notes", "snap"]);
  });

  it("shows a missing project as an error", async () => {
    renderPanel(new FakeProjects(), "/projects/p-9");
    expect(await screen.findByRole("alert")).toHaveTextContent("project p-9 does not exist");
  });
});

describe("projects accessibility (P2.10)", () => {
  it("has no critical or serious axe findings on the list and a project page", async () => {
    const server = new FakeProjects();
    server.add("Snap Notes", ["notes"]);
    renderPanel(server, "/");
    await screen.findByRole("list", { name: "Projects" });
    await expectAccessible();
    cleanup();

    renderPanel(server, "/projects/p-1");
    await screen.findByRole("heading", { level: 1, name: "Snap Notes" });
    await expectAccessible();
    for (const tab of ["Sources", "Apps", "Repos", "SKAN", "Settings"]) {
      await openTab(tab);
      await expectAccessible();
    }
  });
});
