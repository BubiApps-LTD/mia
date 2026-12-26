// SPDX-License-Identifier: AGPL-3.0-only

import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { createApiClient } from "@/api/client";

import { App } from "./app";
import { agentsSearch, createAppRouter } from "./router";

// P24.17 (ADR-0063): every page outside the first screen loads on demand, one chunk per area. The shell,
// sign-in and Home stay in the entry; every route still renders its page once its chunk has loaded.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: [],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [],
};

function fakeClient(signedIn: boolean) {
  const bodies: Record<string, unknown> = {
    "/api/auth/status": {
      setup_required: false,
      authenticated: signedIn,
      totp_enabled: false,
      csrf_token: signedIn ? "t" : null,
    },
    "/api/system": { name: "MIA", version: "0.9.2" },
    "/api/setup": { completed: true, master_key_downloadable: false },
    "/api/projects": [PROJECT],
    "/api/projects/p-1": { project: PROJECT, bindings: [], connections: [] },
    "/api/actions": { pending_approval: 0, proposals: [] },
    "/api/connections": [],
  };
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const path = new URL(request.url).pathname;
      const body = signedIn || path === "/api/auth/status" ? bodies[path] : undefined;
      return Promise.resolve(
        new Response(JSON.stringify(body ?? { detail: "not in this fake" }), {
          status: body === undefined ? 404 : 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    },
  });
}

// Each route of the tree that renders a page: the path it opens and a text only its page shows.
const PAGES: Record<string, { path: string; text: string; signedOut?: true }> = {
  "/setup": { path: "/setup", text: "Sign in to continue the setup", signedOut: true },
  "/login": { path: "/login", text: "Sign in to MIA", signedOut: true },
  "/connect/$linkId": { path: "/connect/l1", text: "This link has expired or was already used" },
  "/confirm/$linkId": { path: "/confirm/l1", text: "This link has expired or was already used" },
  "/reveal/$linkId": { path: "/reveal/l1", text: "This link has expired or was already used" },
  "/review/$linkId": { path: "/review/l1", text: "This link has expired or was already used" },
  "/admin-setup/$linkId": { path: "/admin-setup/l1", text: "Set up MIA's admin account" },
  "/": { path: "/", text: "Projects" },
  "/projects": { path: "/projects", text: "Projects" },
  "/activity": { path: "/activity", text: "Activity" },
  "/projects/$projectId": { path: "/projects/p-1/overview", text: "Snap Notes" },
  "/projects/$projectId/overview": {
    path: "/projects/p-1/overview",
    text: "All good: nothing needs your attention.",
  },
  "/projects/$projectId/sources": { path: "/projects/p-1/sources", text: "Add more sources" },
  "/projects/$projectId/apps": { path: "/projects/p-1/apps", text: "No apps yet" },
  "/projects/$projectId/repos": { path: "/projects/p-1/repos", text: "Loading repositories…" },
  "/projects/$projectId/skan": {
    path: "/projects/p-1/skan",
    text: "Add an iOS app on the Apps tab first.",
  },
  "/projects/$projectId/memory": { path: "/projects/p-1/memory", text: "Loading the memory…" },
  "/projects/$projectId/settings": { path: "/projects/p-1/settings", text: "Save project" },
  "/connections": { path: "/connections", text: "Connections" },
  "/connections/unassigned": {
    path: "/connections/unassigned",
    text: "Needs project assignment",
  },
  "/connections/$connectionId": {
    path: "/connections/conn-1",
    text: "Couldn't load the connection",
  },
  "/data": { path: "/data", text: "Data explorer" },
  "/settings": { path: "/settings/general", text: "System & security" },
  "/settings/general": { path: "/settings/general", text: "Loading the settings…" },
  "/settings/system": {
    path: "/settings/system",
    text: "Manage sessions",
  },
  "/settings/security": { path: "/settings/security", text: "Loading the settings…" },
  "/settings/backups": { path: "/settings/backups", text: "Loading the settings…" },
  "/settings/repos": { path: "/settings/repos", text: "Files agents cannot access" },
  "/settings/logs": { path: "/settings/logs", text: "Lowest level" },
  "/settings/about": { path: "/settings/about", text: "Loading the settings…" },
  "/agents": { path: "/agents", text: "Agents & access" },
  "/actions": { path: "/actions", text: "Approvals" },
  "/actions/guardrails": { path: "/actions/guardrails", text: "Guardrails" },
  "/actions/$proposalId": { path: "/actions/prop_1", text: "Suggested change" },
  "/oauth/callback": { path: "/oauth/callback", text: "Signing in" },
};

// The first screen: everything a signed-out or freshly signed-in browser needs before any click.
const ENTRY_ROUTES = new Set([
  "__root__",
  "/outside",
  "/outside/login",
  "/shell",
  "/shell/",
  "/shell/projects",
]);

interface RouteLike {
  id: string;
  fullPath: string;
  options: { component?: { preload?: unknown } };
}

function routes(): RouteLike[] {
  return Object.values(createAppRouter({ initialPath: "/" }).routesById) as RouteLike[];
}

describe("pages load on demand (P24.17)", () => {
  it("keeps the shell, sign-in and Home in the entry and loads every other page lazily", () => {
    const withPage = routes().filter((route) => route.options.component !== undefined);
    const eager = withPage
      .filter((route) => typeof route.options.component?.preload !== "function")
      .map((route) => route.id)
      .sort();
    expect(eager).toEqual([...ENTRY_ROUTES].sort());
  });

  it("has a render case for every route that renders a page", () => {
    const pages = routes()
      .filter((route) => route.options.component !== undefined && !ENTRY_ROUTES.has(route.id))
      .map((route) => route.fullPath);
    for (const fullPath of [...pages, "/login", "/", "/projects"]) {
      expect(PAGES, fullPath).toHaveProperty([fullPath]);
    }
  });

  for (const [fullPath, page] of Object.entries(PAGES)) {
    it(`renders the page of ${fullPath} after its chunk loads`, async () => {
      const router = createAppRouter({ initialPath: page.path });
      render(<App router={router} client={fakeClient(page.signedOut !== true)} />);
      expect((await screen.findAllByText(page.text)).length).toBeGreaterThan(0);
      await waitFor(() => {
        expect(router.state.status).toBe("idle");
      });
      expect(router.state.matches.map((match) => match.status)).not.toContain("error");
      expect(screen.queryByText("This page couldn't load")).toBeNull();
      expect(screen.queryByText("Loading the page…")).toBeNull();
    });
  }
});

describe("agentsSearch (P24.79)", () => {
  it("keeps only known, requestable permissions: admin and unknown ids are dropped", () => {
    expect(agentsSearch({ permissions: "propose,admin,bogus" })).toEqual({
      permissions: ["propose"],
    });
    expect(agentsSearch({ section: "connect", permissions: "propose" })).toEqual({
      section: "connect",
      permissions: ["propose"],
    });
    expect(agentsSearch({ permissions: ["propose", "admin"] })).toEqual({
      permissions: ["propose"],
    });
    expect(agentsSearch({ permissions: "admin" })).toEqual({});
    expect(agentsSearch({ section: "elsewhere" })).toEqual({});
  });
});
