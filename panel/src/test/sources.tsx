// SPDX-License-Identifier: AGPL-3.0-only

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect } from "vitest";

import {
  type ConnectionSummary,
  type ConnectionTestResult,
  createApiClient,
  type DiscoveredPartInfo,
  type OutboundSource,
  type SourceCard,
} from "@/api/client";
import { ApiContext } from "@/api/context";

// A synthetic stand-in for the P2.06 source card API, shared by the catalog and provider dialog tests.

export const GUIDE = "https://developers.example.com/docs/api-tokens";

type CardConnection = SourceCard["connections"][number];

export function connection(patch: Partial<CardConnection> = {}): CardConnection {
  return {
    connection_id: "conn-new",
    display_name: "Studio ads",
    level: "account",
    owner_project_id: null,
    status: "active",
    credential_set: true,
    needs_sign_in: false,
    expires_at: null,
    ...patch,
  };
}

export function adsCard(connections: CardConnection[] = []): SourceCard {
  return {
    source: "example_ads",
    display_name: "Example Ads",
    category: "ads",
    connection_level: "account",
    verification: "account",
    syncs: true,
    auth_type: "api_key",
    notice: "Example Ads accepts company accounts only.",
    setup_minutes: 2,
    guide: [
      { text: "Open the developer console and sign in.", url: "https://console.example.com/" },
      { text: "Create an API token with the ads_read permission.", url: null },
    ],
    guides: [{ title: "Example docs: API tokens", url: GUIDE }],
    credential_fields: [
      {
        name: "token",
        title: "API token",
        description: null,
        required: true,
        multiline: false,
        secret: true,
        options: null,
      },
      {
        name: "region",
        title: "Region",
        description: "Where the account lives.",
        required: true,
        multiline: false,
        secret: false,
        options: ["eu", "us"],
      },
      {
        name: "key_file",
        title: "Key file",
        description: null,
        required: false,
        multiline: true,
        secret: true,
        options: null,
      },
    ],
    connections,
  };
}

export function revenueCard(connections: CardConnection[] = []): SourceCard {
  return {
    ...adsCard(connections),
    source: "revenuecat",
    display_name: "RevenueCat",
    category: "revenue",
    connection_level: "project",
    notice: null,
    setup_minutes: 2,
    credential_fields: [
      {
        name: "api_key",
        title: "Secret API key",
        description: null,
        required: true,
        multiline: false,
        secret: true,
        options: null,
      },
      {
        name: "export_prefix",
        title: "Folder inside the bucket",
        description: null,
        required: false,
        multiline: false,
        secret: false,
        options: null,
      },
    ],
  };
}

export class FakeSources {
  cards: SourceCard[] = [adsCard()];
  /** `GET /api/connections`: the connection summaries (P14.06: the built-in ECB connection). */
  summaries: ConnectionSummary[] = [];
  /** `GET /api/settings`'s Outbound calls rows (P24.55: the ECB tile's reason); `null` answers 500. */
  outbound: OutboundSource[] | null = null;
  projectId: string | null = "p-snap";
  projects = [{ project_id: "p-snap", name: "Snap Notes", apps: [] as unknown[] }];
  requests: { route: string; body: unknown }[] = [];
  tests: ConnectionTestResult[] = [
    {
      ok: false,
      message: null,
      error: {
        kind: "PermissionMissing",
        reason: "The credential works, but it lacks the permission ads_read.",
        fix_url: GUIDE,
      },
      status: "auth_error",
    },
  ];
  parts: DiscoveredPartInfo[] = [
    {
      selector_type: "ad_account",
      selector_value: "act_1",
      label: "Snap Notes ads",
      project_id: null,
      project_name: null,
    },
    {
      selector_type: "ad_account",
      selector_value: "act_2",
      label: "Run Club ads",
      project_id: "p-run",
      project_name: "Run Club",
    },
  ];

  /**
   * P11.57: the connection's "Sync every" that Manage reads from `GET /api/connections/conn-new` and
   * saves with `PATCH`; `null` leaves that route unanswered (500), as before.
   */
  syncEvery: string | null = null;

  /** A route held until its promise settles (P11.17: the busy states of "Test and save"). */
  holds = new Map<string, Promise<void>>();

  /**
   * Routes that fail (P11.17-P11.18 review r2): a status answers with it (a 5xx in plain text, like the
   * server's own error page; a 4xx with its `detail`), `"network"` gets no answer at all.
   */
  failures = new Map<string, { status: number; detail?: unknown } | "network">();

  /** Holds `route`'s answers until the returned release is called. */
  hold(route: string): () => void {
    let release = () => {};
    this.holds.set(
      route,
      new Promise<void>((resolve) => {
        release = resolve;
      }),
    );
    return () => {
      this.holds.delete(route);
      release();
    };
  }

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const route = `${request.method} ${url.pathname}`;
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    this.requests.push({ route, body });
    await this.holds.get(route);
    const failure = this.failures.get(route);
    if (failure === "network") throw new TypeError("Failed to fetch");
    if (failure !== undefined) {
      return failure.status >= 500
        ? new Response("Internal Server Error", {
            status: failure.status,
            headers: { "Content-Type": "text/plain" },
          })
        : json({ detail: failure.detail ?? "refused" }, failure.status);
    }
    if (this.syncEvery !== null && url.pathname === "/api/connections/conn-new") {
      if (request.method === "PATCH") {
        const sent = (body as { sync_every: string }).sync_every;
        this.syncEvery = sent === "24h" ? "1d" : sent;
      }
      // only the part Manage reads; the rest of the detail is not used there
      return json({
        connection: {
          connection_id: "conn-new",
          sync_every: this.syncEvery,
          sync: { activity: "idle" },
        },
      });
    }
    switch (route) {
      case "GET /api/sources":
        // U-09: a project's catalog asks for that project's connections only
        expect(url.searchParams.get("project_id")).toBe(this.projectId);
        return json(this.cards);
      case "GET /api/connections":
        return json(this.summaries);
      case "GET /api/settings":
        // only the part the ECB tile reads
        return this.outbound === null
          ? json({ detail: "unexpected" }, 500)
          : json({ outbound: this.outbound });
      case "GET /api/projects":
        return json(this.projects);
      case "POST /api/sources/example_ads/connections":
        // the saved card keeps its other fields (an OAuth variant stays OAuth)
        this.cards = this.cards.map((c) =>
          c.source === "example_ads"
            ? { ...c, connections: [connection({ status: "untested" })] }
            : c,
        );
        return json({ connection: { connection_id: "conn-new" } }, 201);
      case "POST /api/sources/revenuecat/connections":
        this.cards = this.cards.map((c) =>
          c.source === "revenuecat"
            ? {
                ...c,
                connections: [
                  connection({
                    connection_id: "conn-rc",
                    display_name: "RevenueCat",
                    level: "project",
                    owner_project_id: "p-snap",
                    status: "untested",
                  }),
                ],
              }
            : c,
        );
        return json({ connection: { connection_id: "conn-rc" } }, 201);
      case "POST /api/sources/example_ads/connect":
      case "POST /api/sources/google_ads/connect":
      case "POST /api/sources/revenuecat/connect":
        return json(this.testAndSave(url.pathname.split("/")[3] ?? "", body));
      case "PUT /api/connections/conn-new/credential":
        return json({ connection: { connection_id: "conn-new" } });
      case "PUT /api/connections/conn-rc/credential":
        return json({ connection: { connection_id: "conn-rc" } });
      case "POST /api/connections/conn-new/test":
      case "POST /api/connections/conn-rc/test": {
        const result = this.tests.length > 1 ? this.tests.shift() : this.tests[0];
        // like the API, the tested connection takes the test's status
        const id = url.pathname.split("/")[3];
        this.cards = this.cards.map((c) => ({
          ...c,
          connections: c.connections.map((k) =>
            k.connection_id === id && result !== undefined ? { ...k, status: result.status } : k,
          ),
        }));
        return json(result);
      }
      case "POST /api/connections/conn-new/discover":
        return json({ ok: true, parts: this.parts, error: null });
      case "POST /api/projects/p-snap/bindings":
        return json({ project: { project_id: "p-snap", name: "Snap Notes" } }, 201);
      default:
        return json({ detail: `unexpected ${route}` }, 500);
    }
  };

  /**
   * `POST /api/sources/{source}/connect` (P11.17 review): the next test result; like the API, a failed key
   * saves nothing, and a working one is saved as a new connection or over the named one.
   */
  private testAndSave(source: string, body: unknown) {
    const result = this.tests.length > 1 ? this.tests.shift() : this.tests[0];
    const sent = body as { connection_id?: string; display_name?: string; project_id?: string };
    if (result === undefined || !result.ok) {
      return { ok: false, message: null, error: result?.error ?? null, connection_id: null };
    }
    const id = sent.connection_id ?? (source === "revenuecat" ? "conn-rc" : "conn-new");
    this.cards = this.cards.map((c) => {
      if (c.source !== source) return c;
      if (sent.connection_id !== undefined) {
        return {
          ...c,
          connections: c.connections.map((k) =>
            k.connection_id === id ? { ...k, status: "active" } : k,
          ),
        };
      }
      const made =
        source === "revenuecat"
          ? connection({
              connection_id: id,
              display_name: sent.display_name ?? "RevenueCat",
              level: "project",
              owner_project_id: sent.project_id ?? null,
            })
          : connection({ connection_id: id, display_name: sent.display_name ?? "Example Ads" });
      return { ...c, connections: [...c.connections, made] };
    });
    return { ok: true, message: result.message, error: null, connection_id: id };
  }

  posts(): { route: string; body: unknown }[] {
    return this.requests.filter((r) => !r.route.startsWith("GET"));
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Render a node with the API client, a query client and a router (the dialogs link to a connection). */
export function renderWithApi(fake: FakeSources, node: ReactNode) {
  const client = createApiClient({ baseUrl: "http://panel.test", fetch: fake.fetch });
  const root = createRootRoute({ component: () => node });
  const connectionRoute = createRoute({
    getParentRoute: () => root,
    path: "/connections/$connectionId",
  });
  const router = createRouter({
    routeTree: root.addChildren([connectionRoute]),
    history: createMemoryHistory({ initialEntries: ["/"] }),
  });
  return render(
    <ApiContext.Provider value={client}>
      <QueryClientProvider client={new QueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </ApiContext.Provider>,
  );
}
