// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  getCsrfToken,
  setCsrfToken,
  type UnassignedItem,
  type UnassignedList,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

function item(overrides: Partial<UnassignedItem>): UnassignedItem {
  return {
    kind: "campaign",
    source: "google_ads",
    account_id: "1234567890",
    value: "111",
    name: "Website traffic",
    status: "ENABLED",
    reason: "unbound",
    connections: [{ connection_id: "conn-google_ads", display_name: "Google Ads (Studio)" }],
    assigned_project_id: null,
    ...overrides,
  };
}

/** An in-memory stand-in for the P2.07 Unassigned API. */
class FakeUnassigned {
  requests: { path: string; body: unknown }[] = [];
  generation: number | null = 3;
  campaigns: UnassignedItem[] = [
    item({}),
    item({
      source: "meta_ads",
      account_id: "act_1",
      value: "222",
      name: "Spring promo",
      reason: "conflict",
      connections: [
        { connection_id: "conn-meta-a", display_name: "Meta (Studio)" },
        { connection_id: "conn-meta-b", display_name: "Meta (Agency)" },
      ],
    }),
  ];
  storeApps: UnassignedItem[] = [
    item({
      kind: "store_app",
      source: "google_play",
      account_id: "dev-1",
      value: "com.example.lost",
      name: null,
      status: null,
      connections: [],
    }),
  ];

  list(): UnassignedList {
    return {
      generation: this.generation,
      published_at: this.generation === null ? null : "2026-10-31T09:00:00Z",
      campaigns: this.generation === null ? [] : this.campaigns,
      store_apps: this.generation === null ? [] : this.storeApps,
      ad_units: [],
      truncated: false,
      projects: [
        { project_id: "p-run", name: "Run Club" },
        { project_id: "p-snap", name: "Snap Notes" },
      ],
    };
  }

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    if (url.pathname === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (url.pathname === "/api/unassigned") return json(this.list());
    if (url.pathname === "/api/unassigned/assign" && request.method === "POST") {
      this.requests.push({ path: url.pathname, body });
      const change = body as { value: string; project_id: string };
      if (change.project_id === "p-run") {
        return json({ detail: "connection conn-x belongs to another project" }, 422);
      }
      this.campaigns = this.campaigns.map((c) =>
        c.value === change.value ? { ...c, assigned_project_id: change.project_id } : c,
      );
      this.storeApps = this.storeApps.map((a) =>
        a.value === change.value ? { ...a, assigned_project_id: change.project_id } : a,
      );
      return json(this.list());
    }
    if (url.pathname === "/api/projects") return json([]);
    if (url.pathname === "/api/setup") return json({ completed: true });
    return json({ detail: `unexpected ${request.method} ${url.pathname}` }, 500);
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeUnassigned, path = "/connections/unassigned") {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  return render(<App router={createAppRouter({ initialPath: path })} client={client} />);
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("unassigned", () => {
  it("lists unassigned campaigns, store apps and ad units with why they belong to no project", async () => {
    renderPanel(new FakeUnassigned());
    await screen.findByRole("heading", { level: 1, name: "Needs project assignment" });
    const campaigns = await screen.findByRole("list", { name: "Campaigns" });
    const rows = within(campaigns).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Website traffic");
    expect(rows[0]).toHaveTextContent("google_ads · account 1234567890 · ID 111 · ENABLED");
    expect(rows[0]).toHaveTextContent("Not assigned to any project");
    expect(rows[1]).toHaveTextContent("Assigned to several projects");
    // a source with several connections asks which one
    expect(within(rows[1] as HTMLElement).getByLabelText("Through connection")).toBeInTheDocument();
    expect(within(rows[0] as HTMLElement).queryByLabelText("Through connection")).toBeNull();

    const apps = screen.getByRole("list", { name: "Store apps" });
    expect(apps).toHaveTextContent("com.example.lost");
    expect(apps).toHaveTextContent("No connection of google_play is saved");
    expect(screen.getByText("Every ad unit belongs to a project.")).toBeInTheDocument();
    // P24.01 (J-18): the published time in UTC, never the internal generation number
    expect(screen.getByText(/^Published 2026-10-31 09:00 UTC\./)).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/snapshot \d/i);
  });

  it("assigns a campaign to a project with one click", async () => {
    const server = new FakeUnassigned();
    renderPanel(server);
    const campaigns = await screen.findByRole("list", { name: "Campaigns" });
    const row = within(campaigns).getAllByRole("listitem")[0] as HTMLElement;

    fireEvent.click(within(row).getByRole("button", { name: "Assign Website traffic" }));
    expect(await within(row).findByRole("alert")).toHaveTextContent("Choose the project");

    fireEvent.change(within(row).getByLabelText("Project for Website traffic"), {
      target: { value: "p-snap" },
    });
    fireEvent.click(within(row).getByRole("button", { name: "Assign Website traffic" }));
    await within(row).findByText(/Assigned to Snap Notes; it moves there with the next sync/);
    expect(server.requests).toEqual([
      {
        path: "/api/unassigned/assign",
        body: {
          kind: "campaign",
          connection_id: "conn-google_ads",
          value: "111",
          project_id: "p-snap",
        },
      },
    ]);
  });

  it("shows why an assignment was refused", async () => {
    renderPanel(new FakeUnassigned());
    const campaigns = await screen.findByRole("list", { name: "Campaigns" });
    const row = within(campaigns).getAllByRole("listitem")[1] as HTMLElement;
    fireEvent.change(within(row).getByLabelText("Through connection"), {
      target: { value: "conn-meta-b" },
    });
    fireEvent.change(within(row).getByLabelText("Project for Spring promo"), {
      target: { value: "p-run" },
    });
    fireEvent.click(within(row).getByRole("button", { name: "Assign Spring promo" }));
    expect(await within(row).findByRole("alert")).toHaveTextContent("belongs to another project");
  });

  it("says why the automatic assignment left a campaign out (P7.01)", async () => {
    const server = new FakeUnassigned();
    server.campaigns = [
      item({ value: "1", name: "Site", reason: "no_app" }),
      item({
        value: "2",
        name: "Other app",
        reason: "unmatched",
        promoted_app_ref: "com.example.other",
      }),
      item({
        value: "3",
        name: "Maps brand",
        reason: "unsupported",
        promoted_app_ref: "8800000001",
      }),
    ];
    renderPanel(server);
    const campaigns = await screen.findByRole("list", { name: "Campaigns" });
    const rows = within(campaigns).getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("It promotes no app");
    expect(rows[0]).not.toHaveTextContent("Promoted app as reported");
    expect(rows[1]).toHaveTextContent("not registered in any project");
    expect(rows[1]).toHaveTextContent("Promoted app as reported: com.example.other");
    expect(rows[2]).toHaveTextContent("cannot assign this promotion type automatically");
  });

  it("suggests a discovered store app's project and confirms it with one click (P7.02)", async () => {
    const server = new FakeUnassigned();
    server.storeApps = [
      item({
        kind: "store_app",
        source: "app_store_connect",
        account_id: "vendor-1",
        value: "1500000001",
        name: "Snap Notes",
        status: null,
        reason: "candidate",
        suggested_project_id: "p-snap",
        suggested_app_id: "a-snap-ios",
        connections: [{ connection_id: "conn-asc", display_name: "App Store Connect" }],
      }),
      item({
        kind: "store_app",
        source: "google_play",
        account_id: "dev-1",
        value: "com.example.other",
        name: null,
        status: null,
        reason: "unmatched",
        connections: [{ connection_id: "conn-play", display_name: "Play" }],
      }),
    ];
    renderPanel(server);
    const apps = await screen.findByRole("list", { name: "Store apps" });
    const rows = within(apps).getAllByRole("listitem");
    const candidate = rows[0] as HTMLElement;
    expect(candidate).toHaveTextContent("Snap Notes (1500000001)");
    expect(candidate).toHaveTextContent("A registered app of Snap Notes has the store key");
    expect(rows[1]).toHaveTextContent("No registered app has its store key");
    expect(within(rows[1] as HTMLElement).getByRole("button", { name: /^Assign / })).toBeVisible();

    fireEvent.click(
      within(candidate).getByRole("button", { name: "Confirm Snap Notes (1500000001)" }),
    );
    await within(candidate).findByText(/Assigned to Snap Notes/);
    expect(server.requests).toEqual([
      {
        path: "/api/unassigned/assign",
        body: {
          kind: "store_app",
          connection_id: "conn-asc",
          value: "1500000001",
          project_id: "p-snap",
        },
      },
    ]);
  });

  it("says when nothing has reached the warehouse yet", async () => {
    const server = new FakeUnassigned();
    server.generation = null;
    renderPanel(server);
    // V-37: a title and a body that say different things
    expect(await screen.findByText("Nothing to assign")).toBeInTheDocument();
    expect(
      screen.getByText("Campaigns and apps that aren't in a project show up here after a sync."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/No data yet/)).toBeNull();
    // P13.10: the empty state has an action
    expect(screen.getByRole("link", { name: "Go to connections" })).toHaveAttribute(
      "href",
      "/connections",
    );
  });

  it("says everything is in a project, with a way back to Connections (P13.10)", async () => {
    const server = new FakeUnassigned();
    server.campaigns = [];
    server.storeApps = [];
    renderPanel(server);
    await screen.findByText("Everything is in a project");
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
    expect(screen.getByRole("link", { name: "Go to connections" })).toHaveAttribute(
      "href",
      "/connections",
    );
  });

  it("links an item without a saved connection to Connections, not a dead end (P13.10)", async () => {
    renderPanel(new FakeUnassigned());
    const apps = await screen.findByRole("list", { name: "Store apps" });
    expect(within(apps).getByRole("link", { name: "Connect it on Connections" })).toHaveAttribute(
      "href",
      "/connections",
    );
  });

  // P24.01 (ADR-0060): no longer a sidebar item (Home lists it from P24.02); Connections links it
  it("is linked from Connections, not from the sidebar", async () => {
    renderPanel(new FakeUnassigned(), "/connections");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const region = await screen.findByRole("region", { name: "Needs project assignment" });
    expect(within(region).getByRole("link", { name: "Review" })).toHaveAttribute(
      "href",
      "/connections/unassigned",
    );
    expect(nav).not.toHaveTextContent(/assignment/i);
  });
});

describe("unassigned accessibility (P2.10)", () => {
  it("has no critical or serious axe findings", async () => {
    renderPanel(new FakeUnassigned());
    await screen.findByRole("list", { name: "Campaigns" });
    await expectAccessible();
  });
});
